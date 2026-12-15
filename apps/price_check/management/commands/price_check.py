from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.price_check import services
from apps.restaurants.models import Restaurant
from apps.workspace.services import RestaurantAlreadyClaimed


class Command(BaseCommand):
    help = ("Menu price check. Without --run it only prints what would be done and spent at most (no calls). "
            "--run queues the collection (competitor search, menus) for the worker. --show prints the comparison from stored data.")

    def add_arguments(self, parser):
        parser.add_argument("--restaurant", type=int, help="Restaurant id.")
        parser.add_argument("--place", help="Google place id: makes a restaurant record for a place we're checking by hand (one Place Details call, only with --run).")
        parser.add_argument("--name", help="Name for --place.")
        parser.add_argument("--user", help="Staff email that owns the record made for --place (default: first superuser).")
        parser.add_argument("--run", action="store_true")
        parser.add_argument("--show", action="store_true")

    def handle(self, *args, restaurant, place, name, user, run, show, **options):
        if place:
            if not name:
                raise CommandError("--place needs --name.")
            if not run:
                self.stdout.write(f"Dry run: would create a restaurant record for place {place} ({name}) with one Google Place Details call, then plan the check. Add --run.")
                return
            owner = get_user_model().objects.filter(email=user).first() if user else get_user_model().objects.filter(is_superuser=True).order_by("pk").first()
            if owner is None:
                raise CommandError("No staff user found; pass --user.")
            try:
                record = services.prospect_restaurant(owner, place, name)
            except RestaurantAlreadyClaimed:
                raise CommandError("That place already belongs to an account; use --restaurant.")
        elif restaurant:
            try:
                record = Restaurant.objects.get(pk=restaurant)
            except Restaurant.DoesNotExist:
                raise CommandError("No such restaurant.")
        else:
            raise CommandError("Pass --restaurant or --place.")
        if show:
            data = services.comparison(record)
            if data is None:
                raise CommandError("That restaurant has no venue yet.")
            for row in data["result"]["dishes"]:
                self.stdout.write(f"{row['name']} ${row['price']}: {row['status']}" + (f", peers median ${row['median']} ({row['peers_with_match']} peers) {row['position']}" if row["median"] else f" ({row['peers_with_match']} peers with a match)"))
            return
        for key, value in services.plan(record).items():
            self.stdout.write(f"{key}: {value}")
        if run:
            started = services.start(record)
            self.stdout.write(f"Run {started.pk} {started.status}; the worker does the rest.")
        else:
            self.stdout.write("Dry run only. Add --run to queue it.")
