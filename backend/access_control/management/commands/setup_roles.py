from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand


ROLE_NAMES = ("sales", "inventory", "finance", "support", "manager")


class Command(BaseCommand):
    help = "Create the standard Business Operations Platform role groups."

    def handle(self, *args, **options):
        for name in ROLE_NAMES:
            _group, created = Group.objects.get_or_create(name=name)
            result = "created" if created else "already exists"
            self.stdout.write(f"Role group '{name}': {result}.")
        self.stdout.write(self.style.SUCCESS("Role groups are ready."))
