from unittest import mock

import pytest
from django.core.management import CommandError, call_command

from apps.accounts.models import User

pytestmark = pytest.mark.django_db
PROMPT = "apps.accounts.management.commands.create_platform_admin.getpass"


def test_creates_a_platform_admin_with_a_typed_password():
    with mock.patch(PROMPT, return_value="A-Long-Typed-Passw0rd!"):
        call_command("create_platform_admin", "Boss@Example.test")
    user = User.objects.get()
    assert user.email == "boss@example.test" and user.is_platform_admin and user.tenant_id is None
    with mock.patch(PROMPT, return_value="A-Long-Typed-Passw0rd!"), pytest.raises(CommandError):
        call_command("create_platform_admin", "boss@example.test")


@pytest.mark.parametrize("typed", [["short", "short"], ["A-Long-Typed-Passw0rd!", "something else"]])
def test_refuses_weak_or_mistyped_passwords(typed):
    with mock.patch(PROMPT, side_effect=typed), pytest.raises(CommandError):
        call_command("create_platform_admin", "a@b.test")
    assert not User.objects.exists()
