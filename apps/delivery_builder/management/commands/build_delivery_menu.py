from django.core.management.base import BaseCommand, CommandError

from apps.delivery_builder.services import build as service
from apps.restaurants.models import Restaurant


class Command(BaseCommand):
    help = "Delivery menu builder. Without --run it only previews size, calls left today and whether the same build already exists (no AI call)."

    def add_arguments(self, parser):
        parser.add_argument("--restaurant", type=int, required=True)
        parser.add_argument("--run", action="store_true", help="Make the one capped AI call (runs here, not queued).")

    def handle(self, *args, restaurant, run, **options):
        try:
            record = Restaurant.objects.get(pk=restaurant)
            info = service.estimate(record)
        except (Restaurant.DoesNotExist, service.BuildRefused) as exc:
            raise CommandError(str(exc))
        self.stdout.write(f"{record.name}: about {info['approx_input_tokens']:,} tokens (cap {info['token_cap']:,}); {info['competitors']} competitors; "
                          f"menu from {info['menu_source']}; builds left today {info['builds_left_today']}; planned AI calls {info['planned_ai_calls']}")
        if not run:
            return
        build = service.create_build(record)
        if build.status != build.Status.COMPLETE:
            build = service.execute(build.pk)
        self.stdout.write(f"{build.status}" + (f": {build.error}" if build.error else f": {len(build.result.get('menu', []))} on, {len(build.result.get('ideas', []))} ideas"))
