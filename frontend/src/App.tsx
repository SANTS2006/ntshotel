import { lazy, Suspense, useEffect, type ComponentType } from "react";
import { Navigate, Outlet, Route, Routes, useLocation, useParams } from "react-router-dom";
import { Layout } from "./components/Layout";
import { ResourcePage } from "./components/ResourcePage";
import { ConfirmHost, Spinner } from "./components/ui";
import { isCustomer, useAuth } from "./lib/auth";
import { Loader } from "./components/Loader";
import { markPrivate } from "./lib/seo";
import { RESOURCES } from "./modules";
import { Account } from "./pages/Account";
import { Activate, ChangePassword, ForgotPassword, Login, ResetPassword } from "./pages/Auth";
import { HotelSite, MyBookings, PaymentReturn, QrPortal } from "./pages/Public";
import { GuestPrivacy } from "./pages/GuestPrivacy";
import { PlatformLegal, PlatformPagesEditor } from "./pages/PlatformPages";
import { About, Contact, Faq, Gallery, HotelShell, Policy, RoomDetail, Rooms } from "./pages/HotelPages";
import { Platform } from "./pages/Platform";

/** Staff screens are downloaded when first opened, so that public visitors do not wait for them. */
function page<M extends Record<K, ComponentType>, K extends string>(load: () => Promise<M>, name: K) {
  return lazy(() => load().then((m) => ({ default: m[name] as ComponentType })));
}
const Dashboard = page(() => import("./pages/Dashboard"), "Dashboard");
const Reports = page(() => import("./pages/Office"), "Reports");
const Shifts = page(() => import("./pages/Office"), "Shifts");
const AuditLog = page(() => import("./pages/AuditLog"), "AuditLog");
const Groups = page(() => import("./pages/Groups"), "Groups");
const Reservations = page(() => import("./pages/Reservations"), "Reservations");
const MyWork = page(() => import("./pages/MyWork"), "MyWork");
const Settings = page(() => import("./pages/Settings"), "Settings");
const Website = page(() => import("./pages/Website"), "Website");
const GuestHome = page(() => import("./pages/GuestSpace"), "GuestHome");
const GuestBookings = page(() => import("./pages/GuestSpace"), "GuestBookings");
const GuestReceipts = page(() => import("./pages/GuestSpace"), "GuestReceipts");
const GuestRequests = page(() => import("./pages/GuestSpace"), "GuestRequests");
const PlatformWithdrawals = page(() => import("./pages/PlatformWithdrawals"), "PlatformWithdrawals");
const HotelOverview = page(() => import("./pages/HotelOverview"), "HotelOverview");
const GlobalData = page(() => import("./pages/GlobalData"), "GlobalData");
const PlanSubscribers = page(() => import("./pages/PlanSubscribers"), "PlanSubscribers");
const PlanMigration = page(() => import("./pages/PlanMigration"), "PlanMigration");
const Analytics = page(() => import("./pages/Analytics"), "Analytics");
const HotelBilling = page(() => import("./pages/Billing"), "HotelBilling");
const SystemHealth = page(() => import("./pages/Health"), "SystemHealth");
const Withdrawals = page(() => import("./pages/Withdrawals"), "Withdrawals");

/** Anyone signed in. Staff, platform administrators and guests each get their own screens inside. */
function SignedIn() {
  const { me, loading, exit } = useAuth();
  const { pathname, search } = useLocation();
  if (loading) return <Loader text="Opening your workspace" />;
  // signing in again brings them back to the screen they were on
  if (!me && exit) return <Navigate to={exit} replace />; // they have just signed out
  if (!me) return <Navigate to={pathname === "/app" ? "/login" : `/login?next=${encodeURIComponent(pathname + search)}`} replace />;
  if (me.must_change_password) return <ChangePassword />;
  if (me.two_step_required && !me.mfa_enabled) return <Navigate to="/account" replace />;
  return <Outlet />;
}

function Module() {
  const { module } = useParams();
  const resource = RESOURCES.find((r) => r.slug === module);
  // key: each module gets fresh page/dialog state
  return resource ? <ResourcePage key={resource.slug} resource={resource} /> : <p>Page not found.</p>;
}

function Home() {
  const { me } = useAuth();
  return isCustomer(me) ? <GuestHome /> : <Dashboard />;
}

/** The link emailed to staff: {site}/dashboard */
function HotelDashboardLink() {
  const { slug } = useParams();
  const { me } = useAuth();
  return <Navigate to={me ? "/app" : `/login?hotel=${slug}`} replace />;
}

export function App() {
  const { pathname } = useLocation();
  useEffect(() => markPrivate(pathname), [pathname]);
  return (
    <>
    <ConfirmHost />
    <Routes>
      <Route path="/" element={<Platform />} />
      <Route path="/privacy" element={<PlatformLegal key="privacy" page="privacy" />} />
      <Route path="/terms" element={<PlatformLegal key="terms" page="terms" />} />
      <Route path="/login" element={<Login />} />
      <Route path="/platform-login" element={<Login />} />
      <Route path="/register" element={<Login />} />
      <Route path="/activate" element={<Activate />} />
      <Route path="/forgot-password" element={<ForgotPassword />} />
      <Route path="/reset-password" element={<ResetPassword />} />
      <Route path="/account" element={<Account />} />
      <Route path="/hotels/:slug" element={<HotelShell />}>
        <Route index element={<HotelSite />} />
        <Route path="rooms" element={<Rooms />} />
        <Route path="rooms/:room" element={<RoomDetail />} />
        <Route path="about" element={<About />} />
        <Route path="gallery" element={<Gallery />} />
        <Route path="faq" element={<Faq />} />
        <Route path="contact" element={<Contact />} />
        <Route path="policies/:policy" element={<Policy />} />
      </Route>
      <Route path="/hotels/:slug/dashboard" element={<HotelDashboardLink />} />
      <Route path="/hotels/:slug/my-bookings" element={<MyBookings />} />
      <Route path="/hotels/:slug/payment/:reference" element={<PaymentReturn />} />
      <Route path="/q/:token" element={<QrPortal />} />
      <Route path="/app" element={<SignedIn />}>
        <Route element={<Layout />}>
          <Route index element={<Home />} />
          <Route path="my-bookings" element={<GuestBookings />} />
          <Route path="my-receipts" element={<GuestReceipts />} />
          <Route path="my-requests" element={<GuestRequests />} />
          <Route path="reservations" element={<Reservations />} />
          <Route path="groups" element={<Groups />} />
          <Route path="privacy" element={<GuestPrivacy />} />
          <Route path="audit" element={<AuditLog />} />
          <Route path="platform-pages" element={<PlatformPagesEditor />} />
          <Route path="shifts" element={<Shifts />} />
          <Route path="health" element={<SystemHealth />} />
          <Route path="billing" element={<HotelBilling />} />
          <Route path="analytics" element={<Analytics />} />
          <Route path="global-data" element={<GlobalData />} />
          <Route path="hotel-overview/:id" element={<HotelOverview />} />
          <Route path="platform-withdrawals" element={<PlatformWithdrawals />} />
          <Route path="plan-migration" element={<PlanMigration />} />
          <Route path="plan-subscribers/:id" element={<PlanSubscribers />} />
          <Route path="withdrawals" element={<Withdrawals />} />
          <Route path="reports" element={<Reports />} />
          <Route path="settings" element={<Settings />} />
          <Route path="my-work" element={<MyWork />} />
          <Route path="website" element={<Website />} />
          <Route path=":module" element={<Module />} />
        </Route>
      </Route>
      <Route path="*" element={
        <main className="flex min-h-screen flex-col items-center justify-center gap-3 p-6 text-center">
          <p className="eyebrow">Error 404</p>
          <h1 className="text-2xl font-semibold">Page not found.</h1>
          <a className="link" href="/">Back to the home page</a>
        </main>
      } />
    </Routes>
    </>
  );
}
