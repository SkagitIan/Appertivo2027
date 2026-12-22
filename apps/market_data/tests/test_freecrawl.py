from unittest import mock

from django.test import SimpleTestCase, TestCase, override_settings

from apps.market_data.services import freecrawl

MENU_HTML = """<html><head><title>Menu</title><script>var x=1;</script></head><body><h1>Dinner Menu</h1>
<ul><li>Ribeye steak - $48</li><li>Roast chicken - $28</li><li>Caesar salad - $14</li><li>Fries - $9</li><li>Crab cake - $19</li></ul>
<p>%s</p><img src="/m.jpg" alt="menu photo"></body></html>""" % ("Fresh local ingredients every day. " * 12)
HOME_HTML = '<html><head><title>Home</title></head><body><h1>Welcome</h1><p>%s</p><a href="/menu">Our Menu</a><a href="https://facebook.com/x">fb</a></body></html>' % ("We cook honest food. " * 60)
SHELL_HTML = '<html><head><title>x</title><script>%s</script></head><body><div id="root"></div><noscript>Please enable JavaScript</noscript></body></html>' % ("a" * 5000)


class FakeResponse:
    def __init__(self, status, body, ctype="text/html", headers=None):
        self.status_code, self.headers = status, {"Content-Type": ctype, **(headers or {})}
        self.raw = mock.Mock()
        self.raw.read = lambda n, decode_content=True: body.encode() if isinstance(body, str) else body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeSession:
    def __init__(self, routes):
        self.routes, self.headers, self.asked = routes, {}, []

    def get(self, url, **kw):
        self.asked.append(url)
        path = "/" + url.split("//", 1)[1].split("/", 1)[-1] if "/" in url.split("//", 1)[1] else "/"
        return FakeResponse(*self.routes.get(path, (404, "")))


class FreeCrawlTests(SimpleTestCase):
    def run_crawl(self, routes, start="https://bistro.example/"):
        session = FakeSession(routes)
        with mock.patch.object(freecrawl, "_public", return_value=True), mock.patch.object(freecrawl.time, "sleep"):
            return freecrawl.crawl(start, session=session), session

    def test_static_site_with_a_menu_page_is_accepted_without_firecrawl(self):
        result, session = self.run_crawl({"/": (200, HOME_HTML), "/menu": (200, MENU_HTML), "/robots.txt": (200, "User-agent: *\nAllow: /")})
        self.assertTrue(result["accepted"], result["reason"])
        urls = [p["metadata"]["sourceURL"] for p in result["pages"]]
        self.assertIn("https://bistro.example/menu", urls)
        self.assertNotIn("facebook", " ".join(session.asked))  # social links are not followed
        menu = next(p for p in result["pages"] if p["metadata"]["sourceURL"].endswith("/menu"))
        self.assertIn("Ribeye steak - $48", menu["markdown"])
        self.assertIn("![menu photo](https://bistro.example/m.jpg)", menu["markdown"])

    def test_javascript_shell_is_rejected_with_a_reason(self):
        result, _ = self.run_crawl({"/": (200, SHELL_HTML)})
        self.assertFalse(result["accepted"])
        self.assertIn("JavaScript", result["reason"])
        self.assertTrue(result["pages"][0]["metadata"]["needs_javascript"])

    def test_site_with_text_but_no_menu_is_rejected(self):
        result, _ = self.run_crawl({"/": (200, HOME_HTML.replace('<a href="/menu">Our Menu</a>', ""))})
        self.assertFalse(result["accepted"])
        self.assertIn("no menu", result["reason"])

    def test_robots_disallow_is_respected(self):
        result, session = self.run_crawl({"/": (200, HOME_HTML), "/robots.txt": (200, "User-agent: *\nDisallow: /")})
        self.assertEqual(result["fetched"], 0)
        self.assertFalse(result["accepted"])

    def test_private_hosts_are_never_fetched(self):
        session = FakeSession({"/": (200, HOME_HTML)})
        with mock.patch.object(freecrawl, "_public", return_value=False):
            result = freecrawl.crawl("http://10.0.0.5/", session=session)
        self.assertEqual((result["fetched"], session.asked), (0, []))

    def test_redirect_to_another_site_is_refused(self):
        session = FakeSession({"/": (302, "", "text/html", {"Location": "https://evil.example/"})})
        with mock.patch.object(freecrawl, "_public", return_value=True), mock.patch.object(freecrawl.time, "sleep"):
            result = freecrawl.crawl("https://bistro.example/", session=session)
        self.assertEqual(result["fetched"], 0)


class RunLevelTests(TestCase):
    def setUp(self):
        from apps.market_data.models import AcquisitionRun, AcquisitionTask, Venue
        from apps.accounts.models import Organization
        from apps.restaurants.models import Restaurant

        org = Organization.objects.create(name="Org")
        self.venue = Venue.objects.create(google_place_id="p1", name="Bistro", website="https://bistro.example/")
        restaurant = Restaurant.objects.create(organization=org, name="Bistro")
        run = AcquisitionRun.objects.create(organization=org, restaurant=restaurant, subject=self.venue)
        self.task = AcquisitionTask.objects.create(run=run, kind="crawl", venue=self.venue)

    def pages(self):
        return [{"markdown": MENU_HTML, "metadata": {"sourceURL": "https://bistro.example/menu", "title": "Menu", "statusCode": 200}, "links": []}]

    def test_accepted_free_fetch_saves_pages_and_skips_firecrawl(self):
        from apps.market_data.services import crawl

        with mock.patch.object(crawl.freecrawl, "crawl", return_value={"pages": self.pages(), "accepted": True, "reason": "menu page found", "fetched": 1}):
            done, note = crawl._try_free_crawl(self.task, self.venue, "https://bistro.example/")
        self.assertIn("free fetch", done.detail)
        from apps.market_data.models import WebPage

        self.assertEqual(WebPage.objects.filter(venue=self.venue).count(), 1)
        self.assertEqual(self.venue.crawls.get().status, "completed")

    def test_rejected_free_fetch_hands_over_to_firecrawl_with_the_reason(self):
        from apps.market_data.services import crawl

        with mock.patch.object(crawl.freecrawl, "crawl", return_value={"pages": [], "accepted": False, "reason": "the site is a JavaScript app (needs rendering)", "fetched": 1}):
            done, note = crawl._try_free_crawl(self.task, self.venue, "https://bistro.example/")
        self.assertIsNone(done)
        self.assertIn("JavaScript app", note)

    def test_a_crash_in_the_free_path_falls_back_instead_of_failing(self):
        from apps.market_data.services import crawl

        with mock.patch.object(crawl.freecrawl, "crawl", side_effect=RuntimeError("boom")):
            done, note = crawl._try_free_crawl(self.task, self.venue, "https://bistro.example/")
        self.assertEqual((done, note), (None, " (free fetch failed)"))


class OutageTests(TestCase):
    def setUp(self):
        RunLevelTests.setUp(self)

    def test_firecrawl_outage_makes_a_partial_run_not_a_blocked_one(self):
        from apps.market_data.models import AcquisitionTask
        from apps.market_data.services import runner

        run = self.task.run
        run.blocked_providers, run.blocked_reason = ["firecrawl"], "out of credits"
        run.save()
        self.task.status = AcquisitionTask.Status.BLOCKED
        self.task.save()
        with mock.patch.object(runner, "_queue_report_chain", return_value=False), mock.patch.object(runner, "notify_owner"):
            runner.refresh_run(run)
        run.refresh_from_db()
        self.assertEqual(run.status, "partial")

    def test_another_blocked_provider_still_blocks_the_run(self):
        from apps.market_data.models import AcquisitionTask
        from apps.market_data.services import runner

        run = self.task.run
        run.blocked_providers = ["outscraper"]
        run.save()
        self.task.status = AcquisitionTask.Status.BLOCKED
        self.task.save()
        with mock.patch.object(runner, "notify_owner"):
            runner.refresh_run(run)
        run.refresh_from_db()
        self.assertEqual(run.status, "blocked")

    @override_settings(MARKET_DATA={**__import__("django.conf", fromlist=["settings"]).settings.MARKET_DATA, "FREE_CRAWL": True})
    def test_crawl_is_skipped_cleanly_when_free_fetch_is_not_enough_and_firecrawl_is_down(self):
        from apps.market_data.services import crawl

        run = self.task.run
        run.blocked_providers = ["firecrawl"]
        run.save()
        self.task.refresh_from_db()
        with mock.patch.object(crawl.freecrawl, "crawl", return_value={"pages": [], "accepted": False, "reason": "needs JS", "fetched": 1}), \
                mock.patch.object(crawl, "require_provider_permission"):
            done = crawl.run_crawl(self.task)
        self.assertEqual(done.status, "skipped")
        self.assertIn("Firecrawl is unavailable", done.detail)

    def test_pricegap_abandons_a_site_after_two_site_specific_blocks(self):
        from apps.market_data.models import AcquisitionRun, AcquisitionTask, CompetitorEntry, CompetitorSet
        from apps.market_data.services import crawl
        from apps.accounts.models import Organization
        from apps.restaurants.models import Restaurant

        org = Organization.objects.create(name="PriceGap Org")
        subject = Venue.objects.create(google_place_id="subject", name="Subject", website="https://subject.example/")
        rival = Venue.objects.create(google_place_id="rival", name="Rival", website="https://rival.example/")
        restaurant = Restaurant.objects.create(organization=org, name="Subject", venue=subject)
        error = ProviderError("firecrawl crawl start failed (403): site is not supported", provider="firecrawl", status_code=403, blocking=True)
        settings_now = __import__("django.conf", fromlist=["settings"]).settings.MARKET_DATA
        with override_settings(MARKET_DATA={**settings_now, "FREE_CRAWL": False}), \
                mock.patch.object(crawl, "require_provider_permission"), \
                mock.patch.object(crawl.FirecrawlService, "start_crawl", side_effect=error):
            for _ in range(2):
                run = AcquisitionRun.objects.create(organization=org, restaurant=restaurant, subject=subject, kind=AcquisitionRun.Kind.PRICE)
                task = AcquisitionTask.objects.create(run=run, kind="crawl", venue=rival)
                set_ = CompetitorSet.objects.create(subject=subject, status="resolved")
                run.competitor_set = set_
                run.save(update_fields=["competitor_set"])
                CompetitorEntry.objects.create(competitor_set=set_, rank=1, ai_name="Rival", match_status="matched", venue=rival)
                with self.assertRaises(crawl.SiteBlockedError):
                    crawl.run_crawl(task)
        rival.refresh_from_db()
        self.assertTrue(rival.pricegap_site_blocked)
        self.assertEqual(rival.pricegap_site_failures, 2)
        self.assertEqual(CompetitorEntry.objects.filter(venue=rival).values_list("match_status", flat=True).distinct().get(), "website_blocked")
