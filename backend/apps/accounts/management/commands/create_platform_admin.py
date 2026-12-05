"""Create the first platform administrator. The password is typed at a prompt, never given on the command line."""
from getpass import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import User
from apps.audit_logs.service import log_action


class Command(BaseCommand):
    help = "Create a platform administrator (an account that belongs to no hotel)."

    def add_arguments(self, parser):
        parser.add_argument("email")
        parser.add_argument("--name", default="")

    def handle(self, email, name, **options):
        email = email.strip().lower()
        if User.objects.filter(email=email, tenant__isnull=True).exists():
            raise CommandError("There is already a platform account with this email.")
        password = getpass("Password: ")
        if password != getpass("Password again: "):
            raise CommandError("The passwords did not match. Nothing was created.")
        try:
            validate_password(password, User(email=email, full_name=name))
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from exc
        user = User.objects.create_superuser(email, password, full_name=name)
        log_action("platform.admin_created", user=user, resource=user, new={"email": email})
        self.stdout.write(self.style.SUCCESS(f"Platform administrator {email} created."))
