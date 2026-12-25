import * as React from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { MaintenanceOverlay, useConfigPropagation } from "@/lib/configStatus";

import { SocialCallback, AuthLayoutRoute, Login, Register, ForgotPassword, ResetPassword, VerifyEmail, TwoFactorChallenge } from "@/features/auth/pages";
import { Home, Features, Legal } from "@/features/public/pages";
import { PublicBooking, BookingConfirmation, ManageBooking, RescheduleBooking, WaitlistJoin } from "@/features/booking/pages";
import { DashboardLayoutRoute, Overview, CalendarPage, BookingsPage, EventTypesPage, EventTypeEdit, AvailabilityPage, CustomersPage, TeamsPage, ResourcesPage, AnalyticsPage, SettingsPage, SecurityPage, NotificationsPage } from "@/features/dashboard/pages";
import { AetherXWorkspace, AetherXAutonomous } from "@/features/aether/pages";
import { IntegrationsHub } from "@/features/integrations/pages";
import { DevOverviewPage, DevKeysPage, DevWebhooksPage, DevConnectorsPage, DevUsagePage, DevAppsPage, DevDocsPage } from "@/features/developers/pages";
import { PollsAdmin, PublicPollVote } from "@/features/polls/pages";
import { StaffWorkspace } from "@/features/staff/pages";
import { OrgLayoutRoute, OrgOverview, OrgMembers, OrgInvitations, OrgTeams, OrgCalendar, OrgBranding, OrgSettings, OrgAudit, OrgExport, BusinessNew, InviteAccept } from "@/features/org/pages";
/* The operator console is a SEPARATE application (../console) served on
   admin.aetherschedule.com — it must never be bundled or linked here. */
import { NotFound } from "@/features/public/NotFound";
import { BillingCallback, Pricing } from "@/features/public/Pricing";
import { AiUsagePage } from "@/features/dashboard/AiUsage";

/* Route prefixes that must never be indexed: SPA auth, booking and every
   authenticated surface. The effect keeps the <meta name="robots"> tag in
   sync with the current route (index.html ships an indexable default;
   robots.txt governs crawl rules for the whole host). */
const NOINDEX_ROUTES = /^\/(dashboard|org\/|book\/|booking\/|login|register|forgot|reset-password|verify-email|2fa|invite\/|poll\/|auth\/)/;

function useRouteNoIndex() {
  const location = useLocation();
  React.useEffect(() => {
    let meta = document.querySelector('meta[name="robots"]');
    if (!meta) {
      meta = document.createElement("meta");
      meta.setAttribute("name", "robots");
      document.head.appendChild(meta);
    }
    const noindex = NOINDEX_ROUTES.test(location.pathname);
    meta.setAttribute("content", noindex ? "noindex, nofollow" : "index, follow");
  }, [location.pathname]);
}

export default function App() {
  // v3.0: live config propagation — surfaces close/open instantly, master
  // kill shows the maintenance overlay, rotation triggers silent re-auth.
  useConfigPropagation();
  useRouteNoIndex();
  const location = useLocation();
  return (
    <>
    <MaintenanceOverlay pathname={location.pathname} />
    <Routes>
      {/* public site */}
      <Route path="/" element={<Home />} />
      <Route path="/features" element={<Features />} />
      <Route path="/pricing" element={<Pricing />} />
      <Route path="/billing/callback" element={<BillingCallback />} />
      <Route path="/marketplace/callback" element={<BillingCallback />} />
      <Route path="/legal/:slug" element={<Legal />} />

      {/* auth */}
      <Route element={<AuthLayoutRoute />}>
        <Route path="/login" element={<Login />} />
        <Route path="/register" element={<Register />} />
        <Route path="/forgot" element={<ForgotPassword />} />
        <Route path="/reset-password" element={<ResetPassword />} />
        <Route path="/verify-email" element={<VerifyEmail />} />
        <Route path="/2fa" element={<TwoFactorChallenge />} />
        <Route path="/auth/social/callback" element={<SocialCallback />} />
      </Route>

      {/* public booking */}
      <Route path="/book/:orgSlug" element={<PublicBooking />} />
      <Route path="/book/:orgSlug/:userSlug" element={<PublicBooking />} />
      <Route path="/book/:orgSlug/:userSlug/:eventSlug" element={<PublicBooking />} />
      <Route path="/booking/:bookingId/confirmation" element={<BookingConfirmation />} />
      <Route path="/booking/:bookingId/manage" element={<ManageBooking />} />
      <Route path="/booking/:bookingId/reschedule" element={<RescheduleBooking />} />
      <Route path="/booking/:bookingId/waitlist" element={<WaitlistJoin />} />

      {/* invitations */}
      <Route path="/invite/accept" element={<InviteAccept />} />

      {/* user dashboard */}
      <Route element={<DashboardLayoutRoute />}>
        <Route path="/dashboard" element={<Overview />} />
        <Route path="/dashboard/ai-usage" element={<AiUsagePage />} />
        {/* Business workspace onboarding. */}
        <Route path="/dashboard/business/new" element={<BusinessNew />} />
        <Route path="/dashboard/calendar" element={<CalendarPage />} />
        <Route path="/dashboard/bookings" element={<BookingsPage />} />
        <Route path="/dashboard/event-types" element={<EventTypesPage />} />
        <Route path="/dashboard/event-types/:id/edit" element={<EventTypeEdit />} />
        <Route path="/dashboard/availability" element={<AvailabilityPage />} />
        <Route path="/dashboard/customers" element={<CustomersPage />} />
        <Route path="/dashboard/teams" element={<TeamsPage />} />
        <Route path="/dashboard/resources" element={<ResourcesPage />} />
        <Route path="/dashboard/staff" element={<StaffWorkspace />} />
        <Route path="/dashboard/analytics" element={<AnalyticsPage />} />
        <Route path="/dashboard/settings" element={<SettingsPage />} />
        <Route path="/dashboard/security" element={<SecurityPage />} />
        <Route path="/dashboard/notifications" element={<NotificationsPage />} />
        <Route path="/dashboard/aether-x" element={<AetherXWorkspace />} />
        <Route path="/dashboard/aether-x/autonomous" element={<AetherXAutonomous />} />
        <Route path="/dashboard/integrations" element={<IntegrationsHub />} />
        <Route path="/dashboard/polls" element={<PollsAdmin />} />
        <Route path="/dashboard/developers" element={<DevOverviewPage />} />
        <Route path="/dashboard/developers/keys" element={<DevKeysPage />} />
        <Route path="/dashboard/developers/webhooks" element={<DevWebhooksPage />} />
        <Route path="/dashboard/developers/connectors" element={<DevConnectorsPage />} />
        <Route path="/dashboard/developers/usage" element={<DevUsagePage />} />
        <Route path="/dashboard/developers/apps" element={<DevAppsPage />} />
        <Route path="/dashboard/developers/docs" element={<DevDocsPage />} />
      </Route>

      {/* magic-link group poll (public) */}
      <Route path="/poll/:token" element={<PublicPollVote />} />

      {/* org dashboard */}
      <Route element={<OrgLayoutRoute />}>
        <Route path="/org/:orgSlug" element={<OrgOverview />} />
        <Route path="/org/:orgSlug/members" element={<OrgMembers />} />
        <Route path="/org/:orgSlug/invitations" element={<OrgInvitations />} />
        <Route path="/org/:orgSlug/teams" element={<OrgTeams />} />
        <Route path="/org/:orgSlug/calendar" element={<OrgCalendar />} />
        <Route path="/org/:orgSlug/branding" element={<OrgBranding />} />
        <Route path="/org/:orgSlug/settings" element={<OrgSettings />} />
        <Route path="/org/:orgSlug/audit" element={<OrgAudit />} />
        <Route path="/org/:orgSlug/export" element={<OrgExport />} />
        {/* Organization billing routes are not exposed by this application. */}
      </Route>

      {/* admin routes intentionally absent — see the operator console app */}

      <Route path="/500" element={<NotFound />} />
      <Route path="*" element={<Navigate to="/404" replace />} />
      <Route path="/404" element={<NotFound />} />
    </Routes>
    </>
  );
}
