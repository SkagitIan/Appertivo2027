from django.core.management.base import BaseCommand, CommandError

from apps.restaurants.models import Restaurant
from apps.specials.services import SpecialsRefused, generate_specials, preview


class Command(BaseCommand):
    help = "Preview (default) or run (--run, two paid AI calls) special ideas for a restaurant."

    def add_arguments(self, parser):
        parser.add_argument("--restaurant", type=int, required=True)
        parser.add_argument("--ingredients", required=True)
        parser.add_argument("--notes", default="")
        parser.add_argument("--run", action="store_true")

    def handle(self, *args, **options):
        restaurant = Restaurant.objects.filter(pk=options["restaurant"]).first()
        if restaurant is None:
            raise CommandError("No such restaurant.")
        info = preview(restaurant, options["ingredients"], options["notes"])
        self.stdout.write(f"Menu source: {info['menu_source'] or 'none'} ({info['menu_items']} items), prompt {info['prompt_chars']} chars, "
                          f"planned AI calls: {info['ai_calls']}, used this week {info['used_this_week']}/{info['weekly_cap']}, already answered: {info['cached']}")
        if not options["run"]:
            return
        try:
            record, reused = generate_specials(restaurant, options["ingredients"], options["notes"])
        except SpecialsRefused as refusal:
            raise CommandError(str(refusal))
        if record.status != "complete":
            raise CommandError(f"Failed: {record.error}")
        for idea in record.ideas[:1]:
            self.stdout.write(f"{'*' if idea.get('recommended') else '-'} {idea['name']} ${idea['price'] or '?'} (score {idea.get('total', '?')}): {idea['description']}")
        self.stdout.write(f"Verdict: {record.judge.get('verdict', '')} Watch out: {record.judge.get('watch_out', '')}")
