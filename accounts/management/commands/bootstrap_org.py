from django.core.management.base import BaseCommand

from accounts.models import APIKey, Membership, Organization, User


class Command(BaseCommand):
    help = "Create an organisation, an admin user and an API key (prints the key once)."

    def add_arguments(self, parser):
        parser.add_argument("--name", required=True)
        parser.add_argument("--slug", required=True)
        parser.add_argument("--admin-email", required=True)
        parser.add_argument("--password", required=True)
        parser.add_argument(
            "--superuser",
            action="store_true",
            help="also make the user a Django admin (staff + superuser) and reset their password",
        )

    def handle(self, *args, **opts):
        org, _ = Organization.objects.get_or_create(slug=opts["slug"], defaults={"name": opts["name"]})
        user, created = User.objects.get_or_create(
            email=opts["admin_email"], defaults={"username": opts["admin_email"]}
        )
        if created:
            user.set_password(opts["password"])
            user.save()
        if opts["superuser"]:
            user.is_staff = user.is_superuser = True
            user.set_password(opts["password"])
            user.save()
        Membership.objects.get_or_create(user=user, org=org, defaults={"role": Membership.Role.ADMIN})
        _, raw = APIKey.issue(org, "bootstrap", created_by=user)
        self.stdout.write(f"org={org.slug} admin={user.email}")
        self.stdout.write(f"API key (shown once): {raw}")
