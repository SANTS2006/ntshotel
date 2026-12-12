"""Request and response shapes for the OpenAPI document, for views that build them by hand.

Imported once from config.urls. Kept here so view code stays about behaviour. `apps/core/tests/test_schema.py` fails
if a new view is added without a description it can be generated from.
"""
from drf_spectacular.types import OpenApiTypes as T
from drf_spectacular.utils import (OpenApiParameter, extend_schema, extend_schema_field, extend_schema_serializer,
                                   extend_schema_view, inline_serializer)
from rest_framework import serializers as s

from apps.accounts import customer_views as customer
from apps.accounts import security
from apps.accounts import views as auth
from apps.backups import views as backups
from apps.cashiering import views as till
from apps.events import views as events
from apps.frontdesk import views as desk
from apps.guestcare import views as care
from apps.hr import views as hr
from apps.inventory import views as stock
from apps.marketing import views as marketing
from apps.notifications import views as notices
from apps.operations import serializers as ops_serializers
from apps.operations import views as ops
from apps.payments import serializers as payment_serializers
from apps.payments import views as payments
from apps.payroll import views as payroll
from apps.reports import expenses
from apps.reports import views as reports
from apps.reservations import online, serializers as booking_serializers
from apps.reservations import views as bookings
from apps.restaurant import views as restaurant
from apps.rooms import views as rooms
from apps.tenants import serializers as tenant_serializers
from apps.tenants import views as tenants
from apps.tenants import website


def obj(component, /, many_=False, **fields):
    return inline_serializer(component, fields, many=many_)


def text(**kw):
    return s.CharField(**kw)


def money(**kw):
    return s.DecimalField(max_digits=12, decimal_places=2, **kw)


NOTHING = None
DETAIL = obj("Detail", detail=text())
PDF = (200, "application/pdf")


def doc(view, name, response, request=None, status=200, parameters=None, methods=None):
    """name = an HTTP method (APIView) or an action (ViewSet)."""
    kwargs = {"responses": {PDF: T.BINARY} if response is PDF else {status: response}}
    if parameters:
        kwargs["parameters"] = parameters
    if methods or name not in ("get",):
        kwargs["request"] = request
    if methods:  # one function serving several HTTP methods
        extend_schema(methods=methods, **kwargs)(view.__dict__[name])
    else:
        extend_schema_view(**{name: extend_schema(**kwargs)})(view)


# ------------------------------------------------------------------ authentication and customers
doc(auth.LoginView, "post", obj("Tokens", access=text(), must_change_password=s.BooleanField()),
    auth.LoginSerializer)
doc(auth.RefreshView, "post", obj("RefreshedTokens", access=text()), None)
doc(auth.LogoutView, "post", NOTHING, None, status=204)
doc(auth.ChangePasswordView, "post", DETAIL, auth.ChangePasswordSerializer)
doc(auth.ActivateView, "post", DETAIL, obj("ActivateInput", token=text()))
ME = obj(
    "Me", id=s.UUIDField(), email=s.EmailField(), full_name=text(), phone=text(allow_blank=True), tenant=text(allow_null=True),
    branch=s.UUIDField(allow_null=True), role=text(allow_null=True), permissions=s.ListField(child=text()),
    is_platform_admin=s.BooleanField(), must_change_password=s.BooleanField(), mfa_enabled=s.BooleanField(), two_step_required=s.BooleanField())
doc(auth.MeView, "get", ME)
doc(auth.MeView, "patch", ME, auth.ProfileInput)
doc(security.PasswordResetRequestView, "post", DETAIL, security.ResetRequestInput, status=202)
doc(security.PasswordResetConfirmView, "post", DETAIL, security.ResetConfirmInput)
doc(security.LogoutAllView, "post", DETAIL, NOTHING)
doc(security.MfaSetupView, "post", obj("MfaSetup", secret=text(), uri=text(), qr_svg=text()), security.PasswordInput)
doc(security.MfaEnableView, "post", obj("RecoveryCodes", recovery_codes=s.ListField(child=text())), security.CodeInput)
doc(security.MfaDisableView, "post", DETAIL, security.DisableInput)
doc(customer.CustomerRegisterView, "post", DETAIL, customer.RegisterSerializer, status=202)
doc(customer.VerifyEmailView, "post", DETAIL, obj("VerifyEmailInput", tenant=s.SlugField(), email=s.EmailField(), code=text()))
doc(customer.ResendCodeView, "post", DETAIL, obj("ResendCodeInput", tenant=s.SlugField(), email=s.EmailField()), status=202)

# ------------------------------------------------------------------ platform and hotel
tv = tenants.TenantViewSet
doc(tv, "create", tenant_serializers.TenantSerializer, tenant_serializers.TenantOnboardSerializer, status=201)
for name in ("activate", "deactivate"):
    doc(tv, name, tenant_serializers.TenantSerializer)
doc(tenants.PublicTenantView, "get", tenant_serializers.PublicTenantSerializer)
POLICY = obj("CancellationPolicy", free_days=s.IntegerField(), fee_percent=money(), no_show_fee_percent=money())
doc(tenants.HotelPolicyView, "get", POLICY)
doc(tenants.HotelPolicyView, "put", POLICY, tenants.CancellationPolicyInput)
doc(backups.BackupViewSet, "create", backups.BackupSerializer, backups.CreateInput, status=202)
doc(backups.BackupViewSet, "verify", backups.BackupSerializer)

# ------------------------------------------------------------------ rooms
doc(rooms.RoomViewSet, "images", rooms.RoomImageSerializer, rooms.RoomImageSerializer, status=201)
doc(rooms.RoomViewSet, "set_status", rooms.RoomSerializer, rooms.RoomStatusSerializer)

# ------------------------------------------------------------------ reservations
R = booking_serializers.ReservationSerializer
QUOTE = obj("CancellationQuote", fee=money(), paid=money(), refundable=money(), still_owed=money(), currency=text(),
            free_days=s.IntegerField())
rv = bookings.ReservationViewSet
doc(rv, "create", R, booking_serializers.ReservationCreateSerializer, status=201)
doc(rv, "cancel", R, booking_serializers.CancelSerializer)
doc(rv, "no_show", R, booking_serializers.CancelSerializer)
doc(rv, "activity", booking_serializers.ActivitySerializer(many=True))
doc(rv, "cancellation_quote", QUOTE, parameters=[OpenApiParameter("no_show", T.BOOL)])
doc(rv, "refunds", obj("RefundList", refundable=money(),
                       refunds=payment_serializers.BookingRefundSerializer(many=True)), methods=["GET"])
doc(rv, "refunds", payment_serializers.BookingRefundSerializer, payment_serializers.RefundInput, status=201,
    methods=["POST"])

ROOM_OFFER = {"id": s.UUIDField(), "number": text(), "name": text(), "category": text(), "branch": s.UUIDField(),
              "price_per_night": money(), "stay_price": money(), "nights": s.IntegerField(),
              "max_adults": s.IntegerField(), "max_children": s.IntegerField()}
FREE_BED = obj("FreeBed", many_=True, id=s.UUIDField(), label=text(), bed_type=text(), stay_price=money())
doc(bookings.PublicAvailabilityView, "get", obj(
    "Availability", currency=text(), rooms=obj("RoomOffer", many_=True, **ROOM_OFFER),
    shared_rooms=obj("SharedRoomOffer", many_=True, free_beds=FREE_BED, **ROOM_OFFER)),
    parameters=[booking_serializers.AvailabilityQuerySerializer])
doc(online.OnlineBookingView, "post", R, booking_serializers.OnlineBookingSerializer, status=201)
doc(online.MyBookingsView, "get", R(many=True))
doc(online.MyBookingCancelView, "get", QUOTE)
doc(online.MyBookingCancelView, "post", R)

# ------------------------------------------------------------------ front desk and folios
STAY_ROW = {"id": s.UUIDField(), "reference": text(), "guest": text(), "check_in": s.DateField(),
            "check_out": s.DateField()}
doc(desk.TodayView, "get", obj("Today", date=s.DateField(), arrivals=obj("ArrivalRow", many_=True, **STAY_ROW),
                               departures=obj("DepartureRow", many_=True, **STAY_ROW), in_house_count=s.IntegerField(),
                               outstanding_folios=s.IntegerField()))
sv = desk.StayViewSet
for name, body in (("check_in", desk.CheckInSerializer), ("check_out", desk.CheckOutSerializer),
                   ("extend", desk.ExtendSerializer), ("transfer", desk.TransferSerializer)):
    doc(sv, name, R, body)
for name, body in (("charges", desk.ChargeSerializer), ("payments", desk.PaymentSerializer),
                   ("reverse", desk.ReverseSerializer)):
    doc(desk.FolioViewSet, name, desk.FolioSerializer, body, status=201)

# ------------------------------------------------------------------ payments
pv = payments.PaymentViewSet
doc(pv, "create", payments.PaymentSerializer, payments.ManualPaymentSerializer, status=201)
doc(pv, "receipt", PDF)
doc(payments.PayMyBookingView, "post", obj("CheckoutStarted", reference=text(), amount=money(), currency=text(),
                                           checkout_url=s.URLField()), status=201)
doc(payments.MyReceiptView, "get", PDF)
doc(payments.MonimeReturnView, "get", NOTHING, status=303, methods=["GET", "POST"])
doc(payments.MonimeWebhookView, "post", obj("WebhookAck", status=text()), obj(
    "MonimeEvent", event=s.DictField(), object=s.DictField()))
doc(payments.HotelMonimeWebhookView, "post", obj("HotelWebhookAck", status=text()), obj(
    "HotelMonimeEvent", event=s.DictField(), object=s.DictField()))

# ------------------------------------------------------------------ operations and QR portal
H, K, Q = ops_serializers.HousekeepingTaskSerializer, ops_serializers.TicketSerializer, ops_serializers.ServiceRequestSerializer
hk = ops.HousekeepingViewSet
doc(hk, "assign", H, ops_serializers.AssignSerializer)
doc(hk, "start", H)
doc(hk, "complete", H, ops_serializers.NotesSerializer)
doc(hk, "inspect", H, ops_serializers.InspectSerializer)
mv = ops.MaintenanceViewSet
doc(mv, "start", K)
doc(mv, "close", K, ops_serializers.TicketCloseSerializer)
doc(mv, "update_ticket", K, ops_serializers.TicketUpdateSerializer)
doc(ops.ServiceRequestViewSet, "create", Q, ops_serializers.RequestInputSerializer, status=201)
doc(ops.ServiceRequestViewSet, "set_status", Q, ops_serializers.StatusSerializer)
doc(ops.QRCodeViewSet, "printable", T.OBJECT)
doc(ops.QRPortalView, "get", obj("QrPortal", hotel=s.DictField(), branch=text(), label=text(),
                                 room_number=text(allow_null=True), currency=text(),
                                 services=s.ListField(child=s.DictField())))
QR_STATE = obj("QrRequestState", id=s.UUIDField(), status=text())
doc(ops.QRRequestView, "post", QR_STATE, ops_serializers.RequestInputSerializer, status=201)
doc(ops.QRRequestStatusView, "get", QR_STATE)

# ------------------------------------------------------------------ restaurant and events
ov = restaurant.OrderViewSet
doc(ov, "create", restaurant.OrderSerializer, restaurant.OrderInput, status=201)
doc(ov, "set_status", restaurant.OrderSerializer, restaurant.StatusInput)
doc(ov, "pay", restaurant.OrderSerializer, restaurant.PayInput)
doc(ov, "charge_to_room", restaurant.OrderSerializer)
doc(events.InquiryViewSet, "quote", events.InquirySerializer, events.QuoteInput)
ev = events.EventViewSet
doc(ev, "create", events.EventSerializer, events.EventInput, status=201)
doc(ev, "set_status", events.EventSerializer, events.StatusInput)
doc(ev, "payments", events.EventSerializer, events.PaymentInput, status=201)
doc(events.PublicVenuesView, "get", obj("PublicVenue", many_=True, id=s.UUIDField(), name=text(), description=text(),
                                        capacity=s.IntegerField()))
doc(events.PublicInquiryView, "post", DETAIL, events.PublicInquiryInput, status=201)

# ------------------------------------------------------------------ cashiering
cv = till.ShiftViewSet
doc(cv, "create", till.ShiftSerializer, till.OpenSerializer, status=201)
doc(cv, "close", till.ShiftSerializer, till.CloseSerializer)
doc(cv, "approve", till.ShiftSerializer)
doc(cv, "movements", till.ShiftSerializer, till.MovementInput, status=201)
sp = till.SalePaymentViewSet
doc(sp, "receipt", PDF)
doc(sp, "reverse", till.SalePaymentSerializer, till.ReverseInput, status=201)
doc(sp, "refund", till.SalePaymentSerializer, till.RefundInput, status=201)

# ------------------------------------------------------------------ guest care
doc(care.LostItemViewSet, "update_item", care.LostItemSerializer, care.LostUpdate)
doc(care.ComplaintViewSet, "create", care.ComplaintSerializer, care.ComplaintInput, status=201)
doc(care.ComplaintViewSet, "update_complaint", care.ComplaintSerializer, care.ComplaintUpdate)
doc(care.MyComplaintsView, "get", care.ComplaintSerializer(many=True))
doc(care.MyComplaintsView, "post", care.ComplaintSerializer, care.ComplaintInput, status=201)
STATE = obj(
    "NotificationPreferences",
    categories=obj("NotificationCategory", many_=True, key=text(), label=text()),
    channels=obj("NotificationChannel", many_=True, key=text(), available=s.BooleanField(), reason=text(allow_blank=True)),
    preferences=s.DictField(child=s.ListField(child=text())), phone=text(allow_blank=True),
    phone_confirmed=s.BooleanField())
doc(notices.PreferencesView, "get", STATE)
doc(notices.PreferencesView, "put", STATE, notices.PreferenceInput)
doc(notices.PhoneCodeView, "post", DETAIL, None)
doc(notices.PhoneVerifyView, "post", STATE, notices.PhoneCodeInput)
nv = care.NotificationViewSet
doc(nv, "read", care.NotificationSerializer)
doc(nv, "read_all", obj("ReadAll", updated=s.IntegerField()))
doc(nv, "unread_count", obj("Unread", unread=s.IntegerField()))
doc(nv, "ws_ticket", obj("SocketTicket", ticket=text(), expires_in=s.IntegerField(), path=text()))

# ------------------------------------------------------------------ staff, leave and payroll
doc(hr.StaffViewSet, "create", hr.StaffSerializer, hr.StaffInput, status=201)
for name in ("deactivate", "reactivate", "resend_invitation", "reset_two_step"):
    doc(hr.StaffViewSet, name, hr.StaffSerializer)
doc(hr.LeaveViewSet, "decide", hr.LeaveSerializer, hr.DecisionInput)
doc(hr.ClockView, "post", hr.AttendanceSerializer)
BALANCE = obj("LeaveBalance", many_=True, kind=text(), year=s.IntegerField(), entitlement=s.IntegerField(allow_null=True),
              used=s.IntegerField(), pending=s.IntegerField(), remaining=s.IntegerField(allow_null=True))
doc(hr.MyLeaveBalanceView, "get", BALANCE)
doc(hr.EmployeeViewSet, "leave_balance", BALANCE)
doc(hr.MyRosterView, "get", hr.RosterSerializer(many=True))
doc(hr.MyReviewsView, "get", hr.AppraisalSerializer(many=True))
doc(hr.MyReviewAcknowledgeView, "post", hr.AppraisalSerializer, hr.AcknowledgeInput)
doc(hr.ReviewViewSet, "create", hr.AppraisalSerializer, hr.AppraisalInput, status=201)
doc(hr.ReviewViewSet, "destroy", None, status=204)
doc(payments.InvoiceViewSet, "download", PDF)
doc(payments.InvoiceViewSet, "credit", payments.InvoiceSerializer, payments.CreditNoteInput, status=201)
doc(payments.InvoiceViewSet, "debit", payments.InvoiceSerializer, payments.CreditNoteInput, status=201)
doc(payments.InvoiceViewSet, "refund", payments.BookingRefundSerializer, payments.RefundInput, status=201)
doc(payments.InvoiceViewSet, "fiscal_reference", payments.InvoiceSerializer, payments.FiscalReferenceInput)
doc(payments.InvoiceViewSet, "reissue", payments.InvoiceSerializer, status=201)
doc(hr.RosterViewSet, "create", hr.RosterSerializer, hr.RosterInput, status=201)
doc(hr.RosterViewSet, "list", hr.RosterSerializer(many=True), parameters=[hr.RosterRange])
doc(payments.PaymentViewSet, "resolve_review", payments.PaymentSerializer, payments.ResolutionInput)
doc(payments.InvoiceView, "get", PDF)
doc(payments.MyInvoiceView, "get", PDF)
doc(hr.MyLeaveView, "get", hr.LeaveSerializer(many=True))
doc(hr.MyLeaveView, "post", hr.LeaveSerializer, hr.LeaveInput, status=201)
doc(hr.MyLeaveCancelView, "post", hr.LeaveSerializer)
doc(payroll.SalaryViewSet, "create", payroll.SalarySerializer, payroll.SalaryInput, status=201)
per = payroll.PeriodViewSet
doc(per, "create", payroll.PeriodSerializer, payroll.PeriodInput, status=201)
doc(per, "regenerate", payroll.PeriodSerializer)
doc(per, "submit", payroll.PeriodSerializer)
doc(per, "adjustments", payroll.PeriodSerializer, payroll.AdjustmentInput)
doc(per, "decide", payroll.PeriodSerializer, payroll.DecisionInput)
doc(payroll.PayslipViewSet, "pay", payroll.PayslipSerializer, payroll.PayInput)
doc(payroll.PayslipViewSet, "pdf", PDF)
doc(payroll.MySalaryView, "get", obj("MySalary", structure=payroll.SalarySerializer(allow_null=True),
                                     payslips=payroll.PayslipSerializer(many=True)))
doc(payroll.MyPayslipPdfView, "get", PDF)

# ------------------------------------------------------------------ inventory
iv = stock.ItemViewSet
doc(iv, "movements", stock.MovementSerializer(many=True), methods=["GET"])
doc(iv, "movements", stock.ItemSerializer, stock.MovementInput, status=201, methods=["POST"])
po = stock.PurchaseViewSet
doc(po, "create", stock.OrderSerializer, stock.OrderInput, status=201)
doc(po, "decide", stock.OrderSerializer, stock.DecisionInput)
doc(po, "receive", stock.OrderSerializer, stock.ReceiveInput)
doc(po, "pay", stock.OrderSerializer, stock.PayInput)

# ------------------------------------------------------------------ offers and reviews
doc(marketing.MyReviewsView, "get", marketing.ReviewSerializer(many=True))
doc(marketing.MyReviewsView, "post", marketing.ReviewSerializer, marketing.ReviewInput, status=201)
doc(marketing.ReviewViewSet, "moderate", marketing.ReviewSerializer, marketing.ModerationInput)
doc(marketing.PublicOffersView, "get", obj(
    "PublicOffer", many_=True, name=text(), description=text(), code=text(), kind=text(), value=money(),
    valid_to=s.DateField(), min_nights=s.IntegerField()))
doc(marketing.PublicPackagesView, "get", obj(
    "PublicPackage", many_=True, id=s.UUIDField(), name=text(), description=text(), price=money(),
    room_discount_percent=money(), min_nights=s.IntegerField(), categories=s.ListField(child=text()),
    includes=s.ListField(child=text())))
doc(marketing.PublicReviewsView, "get", obj("PublicReviews", summary=s.DictField(),
                                            reviews=s.ListField(child=s.DictField())))
doc(marketing.ReportReviewView, "post", DETAIL, status=202)

# ------------------------------------------------------------------ reports and dashboards
doc(expenses.ExpenseViewSet, "void", expenses.ExpenseSerializer, expenses.VoidInput)
doc(reports.DashboardView, "get", obj(
    "Dashboard", kind=s.ChoiceField(choices=["staff", "platform", "customer"]), date=s.DateField(required=False),
    currency=text(required=False), cards=s.ListField(child=s.DictField()), lists=s.DictField(required=False),
    trends=s.DictField(required=False), room_status=s.DictField(required=False)))
doc(reports.ReportListView, "get", obj("ReportEntry", many_=True, report=text(), title=text()))
doc(reports.ReportView, "get", obj(
    "Report", report=text(), title=text(), hotel=text(), **{"from": s.DateField()}, to=s.DateField(),
    columns=s.ListField(child=text()), rows=s.ListField(child=s.ListField()), summary=s.DictField()),
    parameters=[reports.Query])

# ------------------------------------------------------------------ names and computed fields
extend_schema_serializer(component_name="PurchaseOrder")(stock.OrderSerializer)
extend_schema_serializer(component_name="RestaurantOrder")(restaurant.OrderSerializer)
extend_schema_serializer(component_name="InventoryItem")(stock.ItemSerializer)
extend_schema_serializer(component_name="ServiceRequestItem")(ops_serializers.ItemSerializer)
for method, kind in ((till.ShiftSerializer.get_live_totals, T.OBJECT), (stock.SupplierSerializer.get_balance, T.DECIMAL),
                     (stock.ItemSerializer.get_low_stock, T.BOOL), (marketing.PromotionSerializer.get_times_used, T.INT)):
    extend_schema_field(kind)(method)

# Components that share a class name across apps
for component, serializer in (
        ("LeaveDecision", hr.DecisionInput), ("PurchaseDecision", stock.DecisionInput), ("PayrollDecision", payroll.DecisionInput),
        ("DrawerMovement", till.MovementSerializer), ("StockMovement", stock.MovementSerializer),
        ("DrawerMovementInput", till.MovementInput), ("StockMovementInput", stock.MovementInput),
        ("PurchaseOrderInput", stock.OrderInput), ("RestaurantOrderInput", restaurant.OrderInput),
        ("SupplierPayInput", stock.PayInput), ("RestaurantPayInput", restaurant.PayInput), ("SalaryPayInput", payroll.PayInput),
        ("BookingPayment", payments.PaymentSerializer), ("FolioPaymentInput", desk.PaymentSerializer),
        ("SaleRefundInput", till.RefundInput), ("BookingRefundInput", payment_serializers.RefundInput),
        ("OrderStatusInput", restaurant.StatusInput), ("EventStatusInput", events.StatusInput)):
    extend_schema_serializer(component_name=component)(serializer)


def _typed_ids(view):
    """These querysets depend on who is asking; give the schema generator an empty one so it can type `{id}`."""
    original, model = view.get_queryset, view.serializer_class.Meta.model

    def get_queryset(self):
        return model.objects.none() if getattr(self, "swagger_fake_view", False) else original(self)

    view.get_queryset = get_queryset


for viewset in (hr.EmployeeViewSet, hr.HolidayViewSet, hr.ReviewViewSet, payments.InvoiceViewSet, hr.LeaveViewSet, hr.RosterViewSet, hr.StaffViewSet, ops.HousekeepingViewSet, ops.MaintenanceViewSet,
                care.NotificationViewSet, website.HotelPhotoViewSet, payments.PaymentViewSet, payroll.PayslipViewSet, payroll.PeriodViewSet,
                stock.PurchaseViewSet, till.SalePaymentViewSet, till.ShiftViewSet):
    _typed_ids(viewset)
extend_schema_serializer(component_name="PurchaseLineInput")(stock.LineInput)
extend_schema_serializer(component_name="OrderLineInput")(restaurant.LineInput)
extend_schema_serializer(component_name="RoomStatusInput")(rooms.RoomStatusSerializer)

from apps.tenants.settings_api import HotelSettingsSerializer, HotelSettingsView  # noqa: E402

doc(expenses.AssetViewSet, "dispose", expenses.AssetSerializer, expenses.DisposeInput)
doc(HotelSettingsView, "get", HotelSettingsSerializer)
doc(HotelSettingsView, "patch", HotelSettingsSerializer, HotelSettingsSerializer)

from apps.payments import payout_views  # noqa: E402

doc(payout_views.RefundPayoutViewSet, "create", payout_views.RefundPayoutSerializer, payout_views.RefundPayoutInput,
    status=201)
for _name in ("approve", "cancel", "sync"):
    doc(payout_views.RefundPayoutViewSet, _name, payout_views.RefundPayoutSerializer)
doc(payout_views.RefundPayoutViewSet, "link", payout_views.RefundPayoutSerializer, payout_views.LinkInput)

from apps.accounts import google, roles  # noqa: E402

doc(roles.RoleViewSet, "two_step", roles.RoleSerializer, roles.TwoStepInput)
doc(roles.PermissionListView, "get", {"type": "array", "items": {"type": "string"}})
doc(google.GoogleConfigView, "get", obj("GoogleConfig", client_id=text()))
doc(google.GoogleLoginView, "post", obj("GoogleTokens", access=text(), must_change_password=s.BooleanField()),
    google.GoogleInput)
doc(payments.MyReceiptListView, "get", payments.MyReceiptSerializer(many=True))

# ------------------------------------------------------------------ public websites
PHOTO = obj("SitePhoto", many_=True, url=text(), caption=text(allow_blank=True))
ROOM_FIELDS = dict(
    id=s.UUIDField(), number=text(), name=text(allow_blank=True), category=text(), category_id=s.UUIDField(), shared=s.BooleanField(),
    description=text(allow_blank=True), price_per_night=money(), max_adults=s.IntegerField(),
    max_children=s.IntegerField(), beds_count=s.IntegerField(), bed_configuration=text(allow_blank=True),
    size_sqm=money(), floor=text(allow_blank=True), smoking_allowed=s.BooleanField(), extra_bed_price=money(),
    child_policy=text(allow_blank=True), amenities=s.ListField(child=text()),
    images=obj("SiteRoomImage", many_=True, url=text(), caption=text(allow_blank=True)), branch=text(),
    available_to_book=s.BooleanField())
SITE_ROOM = obj("SiteRoom", **ROOM_FIELDS)
doc(website.WebsiteContentView, "get", website.WebsiteContentSerializer)
doc(website.WebsiteContentView, "patch", website.WebsiteContentSerializer, website.WebsiteContentSerializer)
doc(website.PublicWebsiteView, "get", obj(
    "SiteContent", check_out_time=text(), restaurant=s.BooleanField(), cancellation=s.DictField(child=text()),
    services=obj("SiteService", many_=True, name=text(), category=text(), description=text(), price=money()),
    photos=PHOTO, **{name: text(allow_blank=True) for name in website.CONTENT}))
doc(website.PublicRoomsView, "get", obj("SiteRoomRow", many_=True, **ROOM_FIELDS))
doc(website.PublicRoomView, "get", obj(
    "SiteRoomDetail", calendar_from=s.DateField(), calendar_days=s.IntegerField(),
    unavailable=s.ListField(child=s.DateField()), similar=obj("SiteSimilarRoom", many_=True, **ROOM_FIELDS),
    **ROOM_FIELDS))
doc(website.PublicPlatformView, "get", obj(
    "PlatformInfo", name=text(), contact_email=text(allow_blank=True), contact_phone=text(allow_blank=True),
    whatsapp=text(allow_blank=True), pricing=text(allow_blank=True)))

from apps.reservations import groups  # noqa: E402

GROUP = groups.GroupDetailSerializer
doc(groups.GroupViewSet, "create", GROUP, groups.GroupCreateInput, status=201)
doc(groups.GroupViewSet, "add_rooms", GROUP, groups.GroupRoomsInput)
doc(groups.GroupViewSet, "assign_guest", GROUP, groups.GroupGuestInput)
doc(groups.GroupViewSet, "payments", GROUP, groups.GroupPaymentInput, status=201)
doc(groups.GroupViewSet, "cancel", GROUP, groups.GroupCancelInput)
doc(groups.GroupViewSet, "rooming_list", T.STR)
_typed_ids(groups.GroupViewSet)

from apps.guestcare import privacy  # noqa: E402

doc(privacy.ErasureViewSet, "create", privacy.ErasureSerializer, privacy.ErasureInput, status=201)
doc(privacy.ErasureViewSet, "approve", privacy.ErasureSerializer, privacy.DecisionInput)
doc(privacy.ErasureViewSet, "refuse", privacy.ErasureSerializer, privacy.DecisionInput)
doc(privacy.GuestDataView, "get", T.OBJECT)
doc(privacy.MyDataView, "get", T.OBJECT)
doc(privacy.RetentionPreviewView, "get", obj("RetentionPreview", months=s.IntegerField(), guests=s.IntegerField()),
    parameters=[OpenApiParameter("months", T.INT)])
doc(privacy.MyErasureView, "get", privacy.MyErasureStatus)
doc(privacy.MyErasureView, "post", privacy.MyErasureStatus, privacy.MyErasureInput, status=201)
_typed_ids(privacy.ErasureViewSet)

doc(website.PublicPlatformPageView, "get", website.PlatformPageSerializer)
doc(website.PlatformPageView, "put", website.PlatformPageSerializer, website.PlatformPageSerializer)

from apps.audit_logs.views import AuditLogViewSet  # noqa: E402

CHANGE_QUOTE = obj("ChangeQuote", currency=text(), old_total=money(), new_total=money(), difference=money(),
                   discount=money(), tax=money(), paid=money(), balance=money(), to_refund=money(),
                   note=text(allow_blank=True))
doc(bookings.ReservationViewSet, "change_quote", CHANGE_QUOTE, booking_serializers.ChangeSerializer)
doc(bookings.ReservationViewSet, "change", R, booking_serializers.ChangeSerializer)
doc(bookings.ReservationViewSet, "swap_room", R, booking_serializers.SwapRoomSerializer)
SWAP_CHOICE = obj("SwapChoice", many_=True, room=s.UUIDField(), bed=s.UUIDField(allow_null=True), title=text())
doc(bookings.ReservationViewSet, "swap_options",
    obj("SwapOptions", many_=True, allocation=s.UUIDField(), title=text(), choices=SWAP_CHOICE))
doc(online.MyBookingChangeQuoteView, "get", obj(
    "GuestChangeRules", allowed=s.BooleanField(), reason=text(allow_blank=True), check_in=s.DateField(),
    check_out=s.DateField(), adults=s.IntegerField(), children=s.IntegerField()))
doc(online.MyBookingChangeQuoteView, "post", CHANGE_QUOTE, booking_serializers.ChangeSerializer)
doc(online.MyBookingChangeView, "post", R, booking_serializers.GuestChangeSerializer)
doc(online.OnlineQuoteView, "post", obj(
    "BookingQuote", currency=text(), nights=s.IntegerField(),
    rooms=obj("QuoteRoom", many_=True, title=text(), amount=money(),
              nights=obj("QuoteNight", many_=True, date=s.DateField(), rate=money())),
    package=obj("QuotePackage", allow_null=True, name=text(), amount=money()), discount=money(), tax_rate=text(),
    tax=money(), total=money(), pay_now=text(allow_null=True),
    terms=obj("BookingTerms", version=text(), sections=obj("TermsSection", many_=True, title=text(), text=text()))),
    booking_serializers.QuoteSerializer)
_typed_ids(AuditLogViewSet)

from apps.payments import withdrawal_views  # noqa: E402

_typed_ids(withdrawal_views.WithdrawalViewSet)
doc(withdrawal_views.WithdrawalViewSet, "summary", obj(
    "WithdrawalSummary", enabled=s.BooleanField(), reason=text(allow_blank=True), two_step=s.BooleanField(),
    currency=text(required=False), received=money(required=False), refunds=money(required=False),
    withdrawn=money(required=False), owed_to_guests=money(required=False), available=money(required=False)))
doc(withdrawal_views.WithdrawalViewSet, "create", withdrawal_views.WithdrawalSerializer,
    withdrawal_views.WithdrawalInput, status=201)
doc(withdrawal_views.WithdrawalViewSet, "sync", withdrawal_views.WithdrawalSerializer)
doc(withdrawal_views.WithdrawalViewSet, "link", withdrawal_views.WithdrawalSerializer,
    withdrawal_views.WithdrawalLinkInput)
doc(tenants.TenantViewSet, "payment_account", tenant_serializers.TenantSerializer,
    tenant_serializers.PaymentAccountInput)


from drf_spectacular.extensions import OpenApiAuthenticationExtension  # noqa: E402


class PlatformAwareJWTScheme(OpenApiAuthenticationExtension):
    """Same bearer token as before; platform accounts additionally send the secret address in X-Platform-Access."""
    target_class = "apps.accounts.platform_access.PlatformAwareJWT"
    name = "jwtAuth"

    def get_security_definition(self, auto_schema):
        return {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}
