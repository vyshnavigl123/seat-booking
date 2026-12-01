from django.core.management.base import BaseCommand
from django.utils import timezone

from booking.services import expire_stale_holds


class Command(BaseCommand):
    help = "Mark holds whose TTL has passed as EXPIRED (seat counts already ignore them; this is tidy-up)."

    def handle(self, *args, **options):
        count = expire_stale_holds(timezone.now())
        self.stdout.write(f"expired {count} hold(s)")
