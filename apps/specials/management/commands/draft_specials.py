from django.core.management.base import BaseCommand, CommandError

from apps.restaurants.models import Restaurant
from apps.specials.services import SpecialsRefused, generate_specials, preview


class Command(BaseCommand):
    help = "Preview (default) or run (--run, one paid AI call) special ideas for a restaurant."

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
                          f"planned AI calls: {info['ai_calls']}, used today {info['used_today']}/{info['daily_cap']}, already answered: {info['cached']}")
        if not options["run"]:
            return
        try:
            record, reused = generate_specials(restaurant, options["ingredients"], options["notes"])
        except SpecialsRefused as refusal:
            raise CommandError(str(refusal))
        for idea in record.ideas:
            self.stdout.write(f"- {idea['name']} ${idea['price'] or '?'}: {idea['description']}")
