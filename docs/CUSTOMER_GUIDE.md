# Customer Booking Guide

## Purpose and scope

This guide describes the customer-facing booking and account workflows available in an AetherSchedule V4 deployment. The business operating the booking page controls the service configuration, booking policy, and enabled communication channels.

## 1. Creating a booking

1. Open the booking URL provided by the business, scan its QR code, or use the embedded booking widget on the business website.
2. Select an event type or service and choose an available time.
3. Enter the requested contact information and answer any booking questions configured by the business.
4. Complete the anti-abuse challenge when it is presented, then submit the booking request.
5. Review the confirmation page and retain the booking-management link and calendar file where provided.

A booking may require host approval or payment-related processing depending on the event type and deployment configuration. The confirmation response indicates the state returned by the application; it should not be interpreted as provider-side payment settlement.

## 2. Managing a booking

The booking-management page can expose details, cancellation, and rescheduling actions according to the business's policy. The booking URL may contain a signed management token. Treat that URL as a credential: anyone who obtains it may be able to access the actions authorized by that token. Do not forward it to an untrusted recipient.

Rescheduling is limited to available times and remains subject to the event type's minimum-notice, capacity, and cancellation rules. If the requested slot is unavailable, select another offered time or contact the business.

## 3. Waitlists and calendar files

Where the business has enabled a waitlist, a customer may join when the selected slot is unavailable. If a slot becomes available, the system may issue a time-limited offer with a claim link. Offers expire; follow the instructions in the notification and use the same contact channel associated with the waitlist entry.

An iCalendar (`.ics`) file may be provided with a confirmation or management page. Some hosts also publish a calendar subscription feed. Calendar applications may refresh subscribed feeds according to their own schedule.

## 4. Notifications

Confirmation, reminder, cancellation, and rescheduling messages depend on the business configuration and the availability of its email, SMS, or messaging providers. A notification may be delayed or fail when an external provider is unavailable. The business remains the primary contact for questions about a booking.

## 5. Customer accounts

Account registration is optional unless the business requires it for a particular workflow. Authenticated account features may include booking history, account preferences, and data-management actions. Features visible in the application are authoritative for the deployed release.

## 6. Feedback features

Review, rating, loyalty, and referral workflows are not part of the current delivered customer workflow unless a deployment adds them separately. Their presence in planning documents does not indicate that the corresponding functionality is available.

## 7. Privacy and data requests

Booking data is processed to provide the service requested from the business. The business is the appropriate first contact for questions about the booking, retention, or the legal basis for processing. Account-level export or deletion requests can be initiated through the account interface where available. Deletion and erasure operations may retain limited records where required for security, audit, dispute, or legal obligations.

The platform's technical security controls and known limitations are documented in `SECURITY.md`.
