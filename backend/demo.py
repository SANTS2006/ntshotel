"""Local demo only: a throwaway SQLite database with sample data, with every external service switched off.

    python demo.py seed      create demo.sqlite3 (does nothing if it already holds the demo hotel)
    python demo.py run       serve the API and WebSockets on http://127.0.0.1:8011

Email is not sent. It is written to demo_outbox.html (fake demo accounts only) so activation links and
verification codes can be tried.

It never reads the Neon, Redis, Brevo, Cloudinary, Monime, R2 or Google settings from .env.
The passwords below are test values for this local database only. Never use them anywhere else.
"""
import os
import sys
from datetime import date, timedelta
from decimal import Decimal

PLATFORM_LOGIN = ("platform@demo.test", "Demo-Platform-2026!")
OWNER_LOGIN = ("owner@demo.test", "Demo-Owner-2026!")
GUEST_LOGIN = ("guest@demo.test", "Demo-Guest-2026!")
# Accounts added by hand while trying the screens (not created by `seed`)
TRIED_STAFF_LOGIN = ("rita@demo.test", "Demo-Staff-Pass-2026!")
TRIED_VISITOR_LOGIN = ("nia@demo.test", "Demo-Visitor-Reset-2026!")  # two-step sign-in was turned on
SLUG = "demo-hotel"
PORT = 8011

OFF = ("DATABASE_URL DIRECT_DATABASE_URL REDIS_URL BREVO_API_KEY BREVO_SMS_SENDER BREVO_WHATSAPP_SENDER BREVO_WHATSAPP_TEMPLATE_ID CLOUDINARY_CLOUD_NAME CLOUDINARY_API_KEY "
       "CLOUDINARY_API_SECRET MONIME_ACCESS_TOKEN MONIME_SPACE_ID MONIME_WEBHOOK_SECRET R2_ACCOUNT_ID "
       "R2_ACCESS_KEY_ID R2_SECRET_ACCESS_KEY GOOGLE_CLIENT_ID GOOGLE_OAUTH_CLIENT_ID").split()


def configure():
    for name in OFF:
        os.environ[name] = "0" if name.endswith("_ID") and "TEMPLATE" in name else ""  # set (not removed), so .env cannot fill them back in
    os.environ["DEBUG"] = "True"
    os.environ["SQLITE_NAME"] = "demo.sqlite3"
    os.environ["FRONTEND_URL"] = "http://localhost:5183"
    os.environ["ALLOWED_HOSTS"] = "localhost,127.0.0.1"
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")


def capture_email():
    import django
    django.setup()
    from apps.notifications import email

    def to_file(to, subject, html, sender_name=None, reply_to=None):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo_outbox.html"), "a", encoding="utf-8") as outbox:
            print(f"<hr><p>To: {to}<br>Subject: {subject}</p>", html, file=outbox)

    email.send_email_task.delay = to_file


def seed():
    import django
    django.setup()
    from django.conf import settings
    from django.core.management import call_command

    assert settings.DATABASES["default"]["NAME"].name == "demo.sqlite3", "Refusing to seed anything but the demo database."
    call_command("migrate", verbosity=0)

    from apps.accounts.models import User
    from apps.cashiering.models import CashierShift
    from apps.frontdesk import services as desk
    from apps.marketing.models import Package, PackageItem, RateRule
    from apps.operations.models import Service
    from apps.payments import services as payments
    from apps.reservations import services as booking
    from apps.reservations.models import Guest
    from apps.restaurant.models import MenuItem
    from apps.rooms.models import Room, RoomCategory
    from apps.tenants.models import Branch, Tenant
    from apps.tenants.services import onboard_tenant

    if Tenant.objects.filter(slug=SLUG).exists():
        print("Demo data already present.")
        return
    User.objects.create_superuser(*PLATFORM_LOGIN, full_name="Demo Platform Admin")
    hotel, owner = onboard_tenant(
        data={"name": "Demo Palm Hotel", "slug": SLUG, "country": "Sierra Leone", "city": "Freetown",
              "address": "1 Beach Road", "currency": "SLE", "timezone": "UTC",
              "description": "A sample hotel for trying the system locally."},
        admin_name="Demo Owner", admin_email=OWNER_LOGIN[0])
    owner.set_password(OWNER_LOGIN[1])
    owner.is_active, owner.must_change_password, owner.temp_password_expires_at = True, False, None
    owner.save()
    hotel.settings = {**hotel.settings, "tax_rate_percent": 15, "restaurant_enabled": True,
                      "cancellation_policy": {"free_days": 3, "fee_percent": "25", "no_show_fee_percent": "100"}}
    hotel.save()
    main = Branch.objects.get(tenant=hotel, is_main=True)

    standard = RoomCategory.objects.create(tenant=hotel, name="Standard", base_price="450.00", max_occupancy=2)
    suite = RoomCategory.objects.create(tenant=hotel, name="Suite", base_price="900.00", max_occupancy=4)
    rooms = [Room.objects.create(tenant=hotel, branch=main, category=suite if n >= 201 else standard, number=str(n),
                                 max_adults=2) for n in (101, 102, 103, 104, 105, 201, 202)]
    breakfast = Service.objects.create(tenant=hotel, name="Breakfast", category="food", price="60.00")
    MenuItem.objects.create(tenant=hotel, category="Mains", name="Jollof rice", price="85.00")
    RateRule.objects.create(tenant=hotel, name="Weekend", kind="weekend", weekdays=[4, 5], adjustment="percent", value=20)
    package = Package.objects.create(tenant=hotel, name="Bed and breakfast", price="120.00", min_nights=2,
                                     description="Breakfast for the stay.")
    PackageItem.objects.create(package=package, service=breakfast, quantity=2)

    guest_user = User.objects.create_user(*GUEST_LOGIN, tenant=hotel, full_name="Demo Guest", is_customer=True,
                                          email_verified=True)
    names = ["Aminata Kamara", "John Sesay", "Fatu Conteh", "Demo Guest"]
    guests = [Guest.objects.create(tenant=hotel, branch=main, full_name=n, phone="+232 76 000000",
                                   user=guest_user if n == "Demo Guest" else None) for n in names]
    CashierShift.objects.create(tenant=hotel, branch=main, cashier=owner, opening_balance=Decimal("500.00"))
    today = date.today()

    def book(guest, room, start, nights):
        return booking.create_reservation(
            tenant=hotel, branch=main, guest=guest, items=[{"room": room}], check_in=today + timedelta(days=start),
            check_out=today + timedelta(days=start + nights), adults=1, source="walk_in", user=owner)

    staying = book(guests[0], rooms[0], 0, 2)
    payments.record_manual_payment(staying, Decimal("500"), "cash", user=owner)
    desk.check_in(staying, user=owner)
    arriving = book(guests[1], rooms[1], 0, 3)
    payments.record_manual_payment(arriving, Decimal("400"), "mobile_money", user=owner, external_reference="DEMO-1")
    later = book(guests[2], rooms[5], 10, 2)
    payments.record_manual_payment(later, Decimal("300"), "cash", user=owner)
    book(guests[3], rooms[2], 1, 2)
    print("Demo database ready.")


def main():
    configure()
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "seed":
        seed()
    elif command == "run":
        capture_email()
        from django.core.management import execute_from_command_line
        execute_from_command_line(["demo.py", "runserver", f"127.0.0.1:{PORT}", "--noreload"])
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
