# Organization Administration Guide

## Purpose and scope

This guide describes organization-level configuration and operating workflows in the AetherSchedule V1 web application. Available actions are determined by the caller's organization membership, assigned permissions, deployment configuration, and the credentials available for external providers.

The primary audience is organization owners, organization administrators, and team managers. API-level contracts are documented in `API_DOCUMENTATION.md` and `CONTRACTS.md`.

## 1. Workspace provisioning

Create an organization from `/dashboard/business/new`. The setup flow collects organization details, branding, and initial team invitations. After creation, the application exposes organization and personal booking pages using the configured site host:

- Organization page: `https://<site-host>/book/<org-slug>`
- Personal host page: `https://<site-host>/book/<org-slug>/<user-slug>`
- Embedded booking: the page provides the supported widget configuration; the widget loads the corresponding public booking page.

Use a production hostname and TLS configuration before distributing public booking URLs.

## 2. Event types and availability

Manage event types at `/dashboard/event-types`. Event-type configuration includes duration options, buffers, capacity, booking mode, approval requirements, visibility, custom questions, cancellation policy, location, and supported video-provider settings.

The available booking modes are single-host, round-robin, and collective. Video-room provisioning requires a connected provider account and valid provider permissions. Provider failures must be handled as integration failures; a booking should not be represented as having a provisioned meeting room unless the provider confirms it.

Manage host availability at `/dashboard/availability`. Availability rules define bookable windows. Date overrides and blocked dates modify those windows. Approved staff leave creates blocked-date records in the workspace timezone; see `STAFF_GUIDE.md` for the corresponding workflow.

## 3. Booking operations

Use `/dashboard/bookings` to review and manage bookings. Supported operations include approval, completion, no-show recording, rescheduling, cancellation, reassignment, internal notes, attendee management, and confirmation re-delivery where enabled.

Rescheduling and cancellation are routed through the scheduling engine. The engine validates availability and applies booking concurrency controls. Organization-wide calendar visibility requires the `bookings.view_all` permission; otherwise, users are limited to records authorized for their role.

The calendar at `/dashboard/calendar` provides month, week, and day views. Treat the booking record and its event history as the authoritative operational record; external calendar synchronization is an integration layer and may be delayed or unavailable.

## 4. Teams and resources

Teams are managed at `/dashboard/teams`. Team configuration supports membership, team managers, and round-robin distribution settings. A team manager must be an active member of the organization.

Resources are managed at `/dashboard/resources`. A resource represents a capacity-constrained asset such as a room or item of equipment. Resource availability and booking compatibility are validated by backend logic; do not rely on client-side calendar state as the concurrency authority.

## 5. Staff operations

The Staff workspace at `/dashboard/staff` provides shift schedules, leave requests, task assignments, and handover notes. Permissions are separated between `staff.view` and `staff.manage`. Members are restricted to their own records unless their role grants broader access. Refer to `STAFF_GUIDE.md` for state transitions and access rules.

## 6. Customer records and privacy requests

The customer view at `/dashboard/customers` aggregates attendee activity from booking records. Access to customer information is permission-controlled. User data export and account deletion are available through the account workflows; organization-level export and erasure operations are separately authorized. Confirm the applicable retention and legal requirements before processing a request.

## 7. Payment-related data

The repository contains event-type price metadata, payment-related records, provider configuration, and selected payment integration paths. These components do not, by themselves, establish a complete payment acceptance, reconciliation, refund, or settlement system.

The current V1 package does not provide a payment-collection workflow. Event types and database models retain payment-related fields for compatibility, but the booking engine does not initiate payment collection based on `requires_payment`. The integration API does not expose checkout or payment-ledger routes, and the outbox consumer does not process `payment.required` events. Do not use these fields to communicate a payment obligation or enable payment-required event types in production. A stored payment status is not evidence of provider-side settlement.

## 8. Group scheduling and routing

The Polls workspace at `/dashboard/polls` supports group scheduling through invitation links and voting. Where configured, the poll workflow can select a winning slot and initiate booking. Routing forms evaluate configured answers and select an eligible event type according to the routing rules.

## 9. External integrations

The Integrations workspace at `/dashboard/integrations` exposes supported calendar, video, CRM, messaging, and connector workflows. Examples include Google Calendar, Microsoft 365, CalDAV, Zoom, Slack, Nango, and supported import or notification providers.

Each provider requires its own credentials, scopes, webhook configuration, and availability. Calendar synchronization can contribute external busy intervals to scheduling decisions. Notification delivery depends on the provider response and must be monitored through delivery status and retry records. Configure provider credentials through the runtime configuration control plane or the documented process for the deployment.

## 10. Security and access governance

Organization owners and administrators should review the following controls:

- Require multi-factor authentication where the organization policy demands it.
- Configure IP allowlists and session-duration limits when required by the organization's access policy.
- Assign custom roles using the minimum permission set required for each role.
- Review audit records and export them according to the organization's retention policy.
- Revoke credentials when staff or integrations no longer require access.

The security policy is available through the organization settings interface and `GET/PATCH /api/v1/orgs/<org-slug>/security`.

## 11. Entitlements and legacy plan fields

The current entitlement resolver reports the `Standard` access profile and usage counters. Historical organization and developer-plan identifiers remain in the schema for compatibility with existing records; they are not an active public pricing catalogue. Entitlement behavior is defined in `backend/core/entitlements.py` and `backend/apps/devplatform/plans.py`.

Do not infer commercial terms, service guarantees, or payment obligations from a persisted legacy plan identifier. Deployment-specific commercial terms must be defined outside this technical guide.
