"""Full production-ready legal copy for the seeded LegalPage entries.

Pages are markdown-ish (headings #/##/###, bullet lists, paragraphs) and are
editable later from the staff admin or the operator console. The copy is
written to be deployable as-is: it refers to "AetherSchedule" as the service
and "the Operator" as the legal entity running this instance, so no page
ships with placeholder text.
"""

LEGAL_PAGES = [
    ("privacy", "Privacy Policy", """# Privacy Policy

Effective date: January 1, 2026. This policy explains how your data is handled when you use AetherSchedule ("the Service"), the appointment scheduling platform operated by the Operator of this instance ("we", "us").

## 1. Who we are

We operate the AetherSchedule scheduling Service. When you book an appointment with a business that uses AetherSchedule, that business is the "Host" and acts as the data controller for your booking data; we process that data on their instructions. If you have an account as a Host, team member or platform visitor, this policy also applies to the account data we process for you.

## 2. Data we process

### 2.1 Booking and account data
- For visitors who book appointments: your name, email address, optional phone number, timezone, answers to the Host's booking questions, and the meeting details (date, time, location or video link).
- For registered users (Hosts): your email address, name, password (hashed), profile details you choose to add, timezone and language preferences, and your organization's settings.

### 2.2 Technical data
- IP address, user-agent and request IDs are logged briefly for security, rate limiting and abuse prevention.
- Login history (time, IP, device class) so you can review sessions in Security.
- Audit-log entries for administrative actions performed on the platform.

### 2.3 Email and notifications
We send transactional email (confirmations, reminders, reschedules, invitations) on behalf of Hosts. Reminder preferences are visible on every event type.

## 3. What we do NOT do

- We do not sell your personal data.
- We do not run advertising trackers or third-party ad networks.
- We do not read your external calendars beyond the explicit sync authorisation you (or your Host) grant, and we only use free/busy information to block unavailable times.

## 4. Human verification

Public forms (registration, password reset, public booking) are protected by ALTCHA, an open-source, proof-of-work human check. ALTCHA runs without cookies, without fingerprinting and without sending your data to a third party; the verification happens between your browser and this server only.

## 5. Legal bases (GDPR)

- **Contract (Art. 6(1)(b))**: providing accounts, bookings, reminders and calendar feeds.
- **Legitimate interests (Art. 6(1)(f))**: security logging, rate limiting, abuse prevention, service diagnostics.
- **Consent (Art. 6(1)(a))**: optional marketing communication and non-essential cookies, where enabled.
- **Legal obligation (Art. 6(1)(c))**: records the Operator must keep under applicable law.

## 6. Retention

- Booking records: kept while your account is active; deleted or anonymised within 90 days after account deletion, except where the Host's retention duties require longer.
- Security and audit logs: kept for up to 12 months.
- Outbox email records: delivery metadata for up to 12 months.

## 7. Your rights

Depending on your jurisdiction (GDPR, UK GDPR, CCPA/CPRA and similar), you can request access, correction, deletion, restriction, portability and objection to processing. Registered users can export their data directly from **Settings → Data export** and delete their account from **Settings**. Otherwise, contact the Operator (for Host customers) or the Host (for booking attendees) — we support Hosts in fulfilling attendee requests.

## 8. Data location and processors

The Service runs on infrastructure chosen by the Operator (PostgreSQL database, Redis cache, mail relay). Data can be hosted self-managed by the Operator. Sub-processors are limited to what the Operator configured; no analytics, advertising or profiling sub-processors exist in the core product.

## 9. Security

Transport security (TLS at the edge), hashed passwords (argon2), encrypted 2FA secrets, signed and rotating tokens, database-enforced booking integrity, granular kill-switches, and audit trails for privileged actions. No system is perfectly secure; we follow industry practice to minimise risk.

## 10. Changes

Material changes to this policy are announced on the site at least 14 days before they take effect.

## 11. Contact

Questions about this policy: use the contact details published by the Operator of this instance."""),
    ("terms", "Terms of Service", """# Terms of Service

Effective date: January 1, 2026. These terms govern use of the AetherSchedule scheduling Service operated by the Operator of this instance ("we", "us"). By creating an account, booking an appointment, or embedding the widget, you accept them.

## 1. Accounts

- You must provide a valid email address and a strong password. You are responsible for activity under your account.
- Enable two-factor authentication where offered; the platform supports TOTP.
- You must be legally able to form a contract to register for and use the Service.

## 2. Acceptable use

You agree NOT to:
- use the Service to book, coordinate or promote anything unlawful or infringing;
- circumvent the human-verification (captcha), rate limits or authentication mechanisms;
- scrape, overload, reverse-engineer or attempt to gain unauthorised access to the platform;
- send spam or misleading invitations through the reminder/email features;
- resell the Service without a written agreement with the Operator.

## 3. Bookings and Host responsibilities

- Hosts control their availability, event types, cancellation rules and attendee questions. A Host is responsible for honouring confirmed bookings and for the accuracy of their booking pages.
- The platform prevents double-booking through enforced database constraints, but the ultimate responsibility for calendar accuracy (including externally synced calendars) sits with the Host.

## 4. Payments

The platform provides booking and scheduling workflows. Hosts remain responsible for any fees, deposits, cancellation charges, or refund terms they communicate to attendees. Any payment collection must be handled only through a payment integration that is enabled and configured for the deployment.

## 5. Commercial terms and service limits

Access to features, service limits, and any applicable commercial terms are governed by the deployment operator and the agreements presented to the customer. We may change or remove features; material changes will be communicated in accordance with the applicable terms. Data export availability is subject to account permissions and retention requirements.

## 6. Availability, changes and support

We aim for high availability but the Service is provided "as is" without warranty of uninterrupted operation. We may add, change or remove features; material changes will be communicated in accordance with the applicable terms. Support channels and service commitments are defined by the deployment operator.

## 7. Data protection

Processing of personal data is described in the Privacy Policy. Where GDPR applies and the Operator acts as processor for Host data, the Data Processing Agreement applies.

## 8. Limitation of liability

To the maximum extent permitted by law, we are not liable for indirect, incidental, special or consequential damages, or lost profits or data, arising from use of the Service. Aggregate liability is limited to the fees you paid in the 12 months preceding the claim (or, where no fees were paid, to EUR/USD 100).

## 9. Termination

You can stop using the Service and delete your account at any time. We may suspend or terminate accounts that breach these terms, create security risk, or remain inactive beyond the Operator's published policy — with notice where practicable.

## 10. Governing law

These terms are governed by the law applicable at the Operator's principal place of business, without prejudice to mandatory consumer protections in your country of residence."""),
    ("cookies", "Cookie Policy", """# Cookie Policy

AetherSchedule is designed to work with as few cookies and as little client-side storage as possible.

## Strictly necessary items

| Item | Purpose | Duration |
| --- | --- | --- |
| Session cookies (staff admin, operator console) | Keep back-office and console sessions secure | Session / per login |
| Refresh-token cookie (operator console) | Silent session renewal for operators | 8 hours |
| Trust-device cookie (2FA) | Optional "remember this device" for two-factor login | 30 days |
| Local storage tokens (host app) | Keep you signed in to the dashboard | Until logout |

We do not use advertising cookies, analytics trackers, social-media pixels or fingerprinting. The embeddable booking widget sets no cookies and stores nothing on the visitor's device.

## Third parties

- Payment sessions (if enabled) are hosted by the payment provider; their cookie practices apply during checkout.
- No captcha provider is used — the human check is ALTCHA, which is cookie-free and runs between your browser and this server.

## Managing cookies

You can clear or block cookies in your browser settings. Blocking strictly-necessary storage will break login and booking flows."""),
    ("acceptable-use", "Acceptable Use Policy", """# Acceptable Use Policy

This policy is part of the Terms of Service. It applies to every user of this AetherSchedule instance: Hosts, attendees, visitors and embedded-widget publishers.

## Prohibited content and activity

- **Illegal content**: anything unlawful under applicable law, including sanctions, export-control and child-safety violations.
- **Spam and abuse**: bulk unsolicited invitations, reminder abuse, automated mass booking of Hosts' slots, or scripting public endpoints outside the documented API.
- **Verification circumvention**: attempts to bypass the ALTCHA human check, rate limits, or to automate account/booking creation at scale.
- **Attacks**: scanning, brute-forcing, SQL/NoSQL injection attempts, denial-of-service, or interference with the scheduling engine's concurrency locks.
- **Impersonation and fraud**: pretending to be another person or business in booking flows, fake bookings intended to harm Hosts, chargeback fraud.
- **Infringement**: using brand assets or provider logos in ways that violate their trademark policies.

## Enforcement

1. First violations usually trigger rate limits or a warning.
2. Serious or repeated violations lead to account suspension and, where necessary, data deletion.
3. Suspected attacks can trigger the platform's kill-switches (temporary full or partial shutdown) by the Operator; this is logged in the audit trail.

## Reporting

Report abuse through the Operator's published contact channel. Include timestamps, URLs and, if possible, booking identifiers. We aim to acknowledge abuse reports within two business days."""),
    ("dpa", "Data Processing Agreement (Summary)", """# Data Processing Agreement (Summary)

Where the Operator processes personal data on behalf of a Host (the controller), this summary forms the framework of the data processing agreement ("DPA"). The full DPA can be requested from the Operator.

## Roles

- **Controller**: the Host — decides why and how booking data is processed.
- **Processor**: the Operator — processes booking data to provide the scheduling Service (availability, booking, reminders, analytics for the Host).

## Subject matter and duration

Processing covers scheduling data submitted by attendees and Hosts, for the duration of the Host's subscription plus the retention periods in the Privacy Policy.

## Nature and purpose

Hosting, storage, retrieval, transmission of booking data strictly to operate scheduling features: slot search, confirmation, reminders, calendar feeds, two-way calendar sync, waitlists and reports.

## Data subjects and categories

Attendees and Host users: identity data (name, email, phone), scheduling data (event, time, answers), technical data (IP, device, timezone).

## Processor obligations

1. Process only on documented Host instructions (including the product features the Host enables).
2. Ensure persons authorised to process are bound by confidentiality.
3. Apply the security measures described in the Privacy Policy (encryption in transit, hashed credentials, access control, audit logging).
4. Assist the Controller with data-subject requests (access, deletion, portability) — the product's export and erasure endpoints provide this self-service.
5. Notify the Controller without undue delay after becoming aware of a personal-data breach.
6. Delete or return data at the end of the service relationship, per retention rules.
7. Maintain a record of sub-processors (database, cache, email relay, payment provider where enabled) and give the Controller the opportunity to object to new ones.
8. Transfer data internationally only with appropriate safeguards (e.g. Standard Contractual Clauses or equivalent).

## Sub-processors in the core product

- PostgreSQL database (storage) — Operator-managed infrastructure.
- Redis (caching, rate limiting, queues) — Operator-managed infrastructure.
- SMTP relay configured by the Operator for transactional email.
- Payment provider, ONLY when payment features are enabled by the Operator.

No advertising, analytics or AI-training sub-processors exist. The Aether X assistant processes org data at runtime on the Operator's infrastructure and does not train external models."""),
]
