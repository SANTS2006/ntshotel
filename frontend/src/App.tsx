import { lazy, Suspense, useEffect, type ComponentType } from "react";
import { Navigate, Outlet, Route, Routes, useLocation, useParams } from "react-router-dom";
import { Layout } from "./components/Layout";
import { ResourcePage } from "./components/ResourcePage";
import { Spinner } from "./components/ui";
import { useAuth } from "./lib/auth";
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
const Withdrawals = page(() => import("./pages/Withdrawals"), "Withdrawals");

/** Signed-in staff and platform administrators only. Guests belong on their hotel's pages. */
function StaffOnly() {
  const { me, loading } = useAuth();
  if (loading) return <Spinner />;
  if (!me) return <Navigate to="/login" replace />;
  if (me.must_change_password) return <ChangePassword />;
  if (me.two_step_required && !me.mfa_enabled) return <Navigate to="/account" replace />;
  if (!me.role && !me.is_platform_admin) return <Navigate to={`/hotels/${me.tenant}`} replace />;
  return <Outlet />;
}

function Module() {
  const { module } = useParams();
  const resource = RESOURCES.find((r) => r.slug === module);
  // key: each module gets fresh page/dialog state
  return resource ? <ResourcePage key={resource.slug} resource={resource} /> : <p>Page not found.</p>;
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
    <Routes>
      <Route path="/" element={<Platform />} />
      <Route path="/privacy" element={<PlatformLegal key="privacy" page="privacy" />} />
      <Route path="/terms" element={<PlatformLegal key="terms" page="terms" />} />
      <Route path="/login" element={<Login />} />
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
      <Route path="/app" element={<StaffOnly />}>
        <Route element={<Layout />}>
          <Route index element={<Dashboard />} />
          <Route path="reservations" element={<Reservations />} />
          <Route path="groups" element={<Groups />} />
          <Route path="privacy" element={<GuestPrivacy />} />
          <Route path="audit" element={<AuditLog />} />
          <Route path="platform-pages" element={<PlatformPagesEditor />} />
          <Route path="shifts" element={<Shifts />} />
          <Route path="withdrawals" element={<Withdrawals />} />
          <Route path="reports" element={<Reports />} />
          <Route path="settings" element={<Settings />} />
          <Route path="my-work" element={<MyWork />} />
          <Route path="website" element={<Website />} />
          <Route path=":module" element={<Module />} />
        </Route>
      </Route>
      <Route path="*" element={<p className="p-6">Page not found.</p>} />
    </Routes>
  );
}
