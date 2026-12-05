"""Last resort for an owner or platform administrator who lost both their authenticator and recovery codes."""
from django.core.management.base import BaseCommand, CommandError

from apps.accounts import mfa
from apps.accounts.models import User
from apps.accounts.security import revoke_sessions
from apps.audit_logs.service import log_action


class Command(BaseCommand):
    help = "Turn off two-step sign-in for one account. Check the person's identity first."

    def add_arguments(self, parser):
        parser.add_argument("email")
        parser.add_argument("--hotel", default="", help="Hotel code; leave out for a platform administrator.")

    def handle(self, *args, **options):
        slug = options["hotel"]
        lookup = {"tenant__slug": slug} if slug else {"tenant__isnull": True}
        user = User.objects.filter(email=options["email"].lower(), **lookup).first()
        if user is None:
            raise CommandError("No such account.")
        mfa.clear(user)
        revoke_sessions(user)
        log_action("auth.mfa_reset_by_operator", user=None, tenant=user.tenant, resource=user)
        self.stdout.write("Two-step sign-in is off and refresh tokens are revoked.")
