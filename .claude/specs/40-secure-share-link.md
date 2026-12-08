# Spec Addendum: Share Link Email Notifications

## Overview

Extend Secure Share Links so authorized users can optionally email a newly created or updated share link to one or more recipients. Emails include the share URL, directory name, expiry details, download restrictions, and an optional sender message. Passwords must never be included in emails.

## New routes

- `POST /api/v1/directories/{directory_id}/share-links/{link_id}/send-email` — Send an existing share link by email; requires `CREATE` permission on the directory.

## Database changes

Add these nullable fields to `share_links`:

- `email_sent_at` — timestamp of most recent successful delivery
- `email_sent_by` — FK to `users.id`, nullable
- `email_recipient_count` — integer, default `0`

New table: `share_link_email_log`

- `id` (PK)
- `share_link_id` (FK → `share_links.id`, CASCADE)
- `sent_by` (FK → `users.id`)
- `recipient_email`
- `sent_at`
- `success`
- `failure_reason` (nullable)
- `message_subject`
- `ip_address` (nullable)

## Request schemas

### Create or update share link

Add optional email fields:

- `recipient_emails: list[EmailStr] | null`
- `email_message: str | null` — maximum 1,000 characters
- `send_email: bool = false`

When `send_email=true`, at least one recipient email is required.

### Send email request

```json
{
  "recipient_emails": ["partner@example.com"],
  "message": "Please review these files before Friday."
}
```

## Email content

Subject:

```text
Shared directory: {directory_name}
```

Body includes:

- Sender’s name and company
- Shared directory name
- Share URL
- Expiration date, if present
- Download limit, if present
- Whether a password is required
- Optional personal message
- Security notice: recipients must not forward the link

Never include:

- Share-link password
- Full token in audit records
- Internal storage paths
- Internal user identifiers

## Backend implementation

Update:

- `backend/directories/models.py`
- `backend/directories/schemas.py`
- `backend/directories/service.py`
- `backend/directories/router.py`
- `backend/notifications/service.py`
- `backend/audit/models.py`
- `backend/migrations/versions/...`

Add service methods:

- `send_share_link_email(...)`
- `log_share_link_email(...)`
- `build_share_link_email(...)`

Use the existing notification/email delivery infrastructure. Email delivery failures must not revoke or invalidate an already-created link.

## Security rules

1. Only users with directory `CREATE` permission may email a share link.
2. SuperAdmin cannot create, modify, revoke, or email company-scoped share links.
3. Validate recipient emails with Pydantic email validation.
4. Rate-limit email delivery separately, for example 20 emails per hour per user.
5. Log every attempted recipient delivery in `share_link_email_log`.
6. Create immutable audit events for successful and failed delivery.
7. Password-protected links must state “password required” without transmitting the password.
8. Recipient addresses are visible only to users authorized to manage the link.

## Frontend changes

In the Share Link Manager:

- Add recipient email entry with multiple-address support.
- Add optional message field.
- Add “Send email after creating” checkbox.
- Add “Send by email” action for existing links.
- Display delivery status, last sent time, and recipient count.
- Show clear feedback for partial delivery failures.

## Tests

Add coverage for:

- Successful email send after link creation
- Sending an existing link by email
- Invalid recipient rejection
- Password is never present in email content
- Email delivery failure is logged but does not revoke the link
- Unauthorized and SuperAdmin email-send denial
- Audit and `share_link_email_log` creation
- Rate-limit enforcement