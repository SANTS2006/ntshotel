"""Permission codenames and default system roles seeded for every tenant."""
PERMISSIONS = {
    "branches.manage", "staff.manage", "roles.manage", "rooms.view", "rooms.manage", "rooms.set_status",
    "reservations.view", "reservations.manage", "checkin.manage", "payments.view_own", "payments.view_all",
    "payments.record_cash", "payments.refund", "shifts.manage", "accounting.view", "reports.view_branch",
    "reports.view_all", "payroll.view_all", "payroll.manage", "payroll.view_own", "housekeeping.manage",
    "housekeeping.work", "maintenance.manage", "maintenance.work", "maintenance.report", "restaurant.manage",
    "orders.manage", "inventory.manage", "inventory.request", "events.manage", "audit.view", "settings.manage",
    "website.manage", "payments.withdraw",
}
_ALL = set(PERMISSIONS)

# code -> (display name, permissions)
SYSTEM_ROLES = {
    "tenant_admin": ("Hotel Owner / Tenant Administrator", _ALL),
    "general_manager": ("General Manager", _ALL - {"roles.manage", "payments.withdraw"}),
    "branch_manager": ("Branch Manager", {
        "staff.manage", "rooms.view", "rooms.manage", "rooms.set_status", "reservations.view", "reservations.manage",
        "checkin.manage", "payments.view_all", "payments.record_cash", "shifts.manage", "reports.view_branch",
        "housekeeping.manage", "maintenance.manage", "orders.manage", "inventory.manage", "events.manage",
        "payroll.view_own", "audit.view"}),
    "assistant_manager": ("Assistant Manager", {
        "rooms.view", "rooms.set_status", "reservations.view", "reservations.manage", "checkin.manage",
        "payments.view_own", "housekeeping.manage", "maintenance.report", "payroll.view_own"}),
    "receptionist": ("Receptionist / Front Desk Officer", {
        "rooms.view", "reservations.view", "reservations.manage", "checkin.manage", "payments.view_own",
        "payments.record_cash", "shifts.manage", "maintenance.report", "orders.manage", "payroll.view_own"}),
    "cashier": ("Cashier", {"payments.view_own", "payments.record_cash", "shifts.manage", "reservations.view", "payroll.view_own"}),
    "accountant": ("Accountant", {"accounting.view", "payments.view_all", "reports.view_all", "payroll.view_own", "inventory.request"}),
    "hr_manager": ("Human Resources Manager", {"staff.manage", "payroll.view_all", "payroll.manage", "payroll.view_own"}),
    "housekeeping_manager": ("Housekeeping Manager", {"rooms.view", "rooms.set_status", "housekeeping.manage", "maintenance.report", "inventory.request", "payroll.view_own"}),
    "housekeeping_staff": ("Housekeeping Staff", {"housekeeping.work", "maintenance.report", "payroll.view_own"}),
    "maintenance_manager": ("Maintenance Manager", {"rooms.view", "maintenance.manage", "inventory.request", "payroll.view_own"}),
    "maintenance_staff": ("Maintenance Staff", {"maintenance.work", "maintenance.report", "payroll.view_own"}),
    "restaurant_manager": ("Restaurant Manager", {"restaurant.manage", "orders.manage", "inventory.request", "payroll.view_own"}),
    "restaurant_staff": ("Restaurant Staff", {"orders.manage", "payroll.view_own"}),
    "kitchen_staff": ("Kitchen Staff", {"orders.manage", "payroll.view_own"}),
    "storekeeper": ("Storekeeper / Inventory Manager", {"inventory.manage", "payroll.view_own"}),
    "security_officer": ("Security Officer", {"rooms.view", "payroll.view_own"}),
    "event_manager": ("Event Manager", {"events.manage", "reservations.view", "payroll.view_own"}),
}
