# Staff Workspace Guide

## Purpose and access model

The Staff workspace is available at `/dashboard/staff`. It provides organization staff with shift schedules, leave requests, assigned tasks, and handover notes.

Access is controlled by two principal permissions:

- `staff.view` grants organization-level visibility for staff records covered by the workspace.
- `staff.manage` permits management operations, including shift creation, task assignment, and leave decisions.

Owners, organization administrators, and team managers receive the default permission assignments defined by the role matrix. Custom roles may be configured with these permissions. Members without organization-level permissions are restricted to their own records.

## 1. Shift schedules

The Shifts tab displays assigned shifts, with the default view covering the next seven days. Authorized managers can create a shift for an active organization member by specifying the start and end times and, optionally, a note. The API validates that the end time is later than the start time.

A shift is an operational staffing record; it does not replace the member's availability rules. Bookable time continues to be determined by the availability configuration and applicable blocked-date records.

## 2. Leave requests

Members can submit leave requests with a leave category, start date, end date, and optional reason. The application rejects a request that overlaps another pending or approved leave request for the same member (`409 leave_overlap`).

A manager with `staff.manage` can approve or reject a request and may include a review note. Approval creates blocked-date records for the requested range using the organization's timezone. These records are applied to scheduling availability.

A member may cancel a leave request while its state permits cancellation. When an approved request is cancelled, the system removes the blocked-date records created by that request. Do not manually delete related blocked dates unless the relationship to the leave request has been verified.

## 3. Tasks

Managers can create tasks with a title, description, assignee, priority, due date, and optional booking reference. Assignees may advance task status through the supported workflow: `todo`, `in_progress`, `done`, and, where authorized, `cancelled`.

Assignees are restricted to status changes. Editing the task title, assignee, or other management fields requires the manager permission. Use the Assigned to me filter to review tasks assigned to the current member.

## 4. Handover notes

Handover notes record operational information for the next shift. Notes are append-only in the staff workflow: corrections should be submitted as a new note rather than altering the original record. Users with `staff.view` can review the organization-level notes; other members are restricted according to the API's ownership checks.

Do not include passwords, API keys, authentication tokens, payment-card data, or other secrets in handover notes.

## 5. Calendar and booking operations

The personal calendar at `/dashboard/calendar` displays bookings hosted by the current member. Booking lifecycle operations are available from `/dashboard/bookings`, subject to the member's booking permissions. Approved leave is represented as blocked time in the member's availability.

## 6. Privacy and audit

Members are not authorized to view other members' private leave reasons, tasks, or handover notes unless their role grants the relevant organization-level permission. Mutating staff operations generate audit records. Organization owners and authorized administrators can review or export audit history according to the organization's permissions and retention settings.
