# Spec: Secure Share Link

## Overview

This feature adds a secure "Share Link" capability for directories and subdirectories in the DMS. Users with appropriate permissions can generate time-limited, revocable share links that allow external or internal recipients to access specific directory contents without requiring a DMS account. The links provide controlled, auditable access to directory trees (documents and subdirectories) with configurable expiration, download limits, and optional password protection. This enables secure collaboration with external partners, clients, or auditors while maintaining the DMS's security and compliance posture.

## Depends on

- Spec 28 (subdirectory-level access) — directory access controls are in place
- Spec 29 (parent directory navigation) — traversal rules for ancestor chains
- Spec 35 (company-wise folder backup) — ZIP creation patterns and path resolution
- Spec 39 (download directory as ZIP) — streaming ZIP download infrastructure

## Routes

- `POST /api/v1/directories/{directory_id}/share-links` — Create a new share link — access level: logged-in (requires CREATE permission on directory)
- `GET /api/v1/directories/{directory_id}/share-links` — List share links for a directory — access level: logged-in (requires VIEW permission)
- `GET /api/v1/share-links/{token}` — Public endpoint to access shared content (no auth required) — access level: public
- `GET /api/v1/share-links/{token}/download-zip` — Download shared directory as ZIP — access level: public (validates token)
- `DELETE /api/v1/directories/{directory_id}/share-links/{link_id}` — Revoke a share link — access level: logged-in (requires DELETE permission)
- `PATCH /api/v1/directories/{directory_id}/share-links/{link_id}` — Update share link settings (extend expiry, toggle password) — access level: logged-in (requires UPDATE permission)

## Database changes

New table: `share_links` (directory-share links)
- `id` (PK)
- `directory_id` (FK → directories.id, CASCADE)
- `company_id` (FK → companies.id, CASCADE) — for scoping and audit
- `created_by` (FK → users.id)
- `token` (unique, indexed, 32-char URL-safe string)
- `password_hash` (nullable, bcrypt hash for optional password protection)
- `expires_at` (nullable, timestamp for auto-expiry)
- `max_downloads` (nullable, integer for download limit)
- `download_count` (default 0, integer counter)
- `is_active` (boolean, default true, for manual revocation)
- `label` (optional user-friendly name/description)
- `allowed_actions` (JSON array: ["view", "download", "download-zip"])
- `created_at`, `updated_at`

New table: `share_link_access_log` (audit trail for public access)
- `id` (PK)
- `share_link_id` (FK → share_links.id)
- `accessed_at` (timestamp)
- `ip_address`
- `user_agent`
- `action` (enum: "view", "download", "download-zip")
- `success` (boolean)
- `failure_reason` (nullable)

## Templates

No Jinja2 templates — frontend is React/Vite SPA.

## Files to change

| File | Reason |
|------|--------|
| `backend/middleware/rbac.py` | Add new routes to `ROUTE_PERMISSION_MAP` with appropriate `PermissionAction` |
| `backend/directories/models.py` | Add `ShareLink`, `ShareLinkRead`, `ShareLinkCreate`, `ShareLinkUpdate`, `ShareLinkAccessLog` SQLModel classes |
| `backend/directories/schemas.py` | Add request/response schemas for share link CRUD |
| `backend/directories/service.py` | Add `ShareLinkService` class with create, list, get, update, delete, validate, log_access methods |
| `backend/directories/router.py` | Add share link CRUD endpoints + public access endpoints |
| `backend/audit/models.py` | Add `AuditAction.CREATE_SHARE_LINK`, `REVOKE_SHARE_LINK`, `ACCESS_SHARE_LINK` |
| `backend/audit/service.py` | Ensure audit logging works for share link operations |
| `dms-app/src/api/directories.api.ts` | Add share link API functions |
| `dms-app/src/components/directories/DirectoryTree.tsx` | Add "Create Share Link" to context menu |
| `dms-app/src/pages/DocumentsPage.tsx` | Add share link management UI (list, create, revoke) |
| `dms-app/src/pages/ShareLinkAccessPage.tsx` | New page for public share link access (view/download) |

## Files to create

| File | Reason |
|------|--------|
| `backend/directories/share_service.py` | Optional: dedicated service for share link token generation, validation, ZIP streaming |
| `dms-app/src/pages/ShareLinkAccessPage.tsx` | Public-facing page for accessing shared directories |

## New dependencies

- `secrets` (stdlib) — for secure token generation
- No new external pip/npm packages required

## Rules for implementation

- Use FastAPI + SQLModel only
- Use existing project architecture (backend modules: `directories/`, `documents/`, `audit/`)
- Each backend module follows: `models.py` (SQLModel + Pydantic read schemas), `schemas.py` (request/response schemas), `service.py` (business logic, class-based, takes Session), `router.py` (FastAPI router)
- Keep routers thin; business logic belongs in services
- Use `CurrentUser` from `core/dependencies.py` for user injection
- Use `AdminUser` for admin-only endpoints
- Add new endpoints to `ROUTE_PERMISSION_MAP` in `middleware/rbac.py`
- Use SQLModel / parameterized queries only
- Use JWT access + refresh token auth (core/security.py)
- Hash passwords with bcrypt 4.0.1 (do not upgrade)
- Python: 4-space indent, `snake_case`
- TypeScript: 2-space indent, `PascalCase` components, `camelCase` hooks/stores
- Frontend API files import `apiClient` from `./client`, not `apiRoot` from `./base`
- Never expose secrets or sensitive data in logs
- Use `.env` for configuration only (never commit `.env`)
- Maintain audit trail via `AuditService.log_event()` (audit/service.py)
- Audit logs are immutable (no PUT/PATCH/DELETE endpoints)
- Tests use SQLite in-memory; patch `engine` in `core.database`, `middleware.rbac`, `middleware.audit`
- No new dependencies unless explicitly approved
- Add/update tests for every implemented feature

### Security & Access Control Requirements

1. **Token Generation**: Use `secrets.token_urlsafe(32)` for cryptographically secure, URL-safe tokens (43 chars). Store only the token (not reversible).

2. **Access Validation**: Public endpoints must validate:
   - Token exists and `is_active == true`
   - Not expired (`expires_at` is null or > now)
   - Download count < `max_downloads` (if set)
   - Password verification (if `password_hash` set)

3. **Scope Enforcement**: Share links inherit the directory's access rules at creation time. The link provides access to:
   - All documents in the directory and subdirectories (ACTIVE + ARCHIVED)
   - Subject to User Level restrictions of the link creator
   - Cannot exceed the creator's own permissions

4. **Path Traversal Safety**: Use existing `storage_service.resolve_path_with_fallback` for all file access.

5. **Rate Limiting**: Public endpoints (`/share-links/{token}*`) should have a separate rate limit rule (e.g., 30 req/min per IP) to prevent enumeration attacks.

6. **Audit Logging**: 
   - Creation/revocation: `AuditAction.CREATE_SHARE_LINK` / `REVOKE_SHARE_LINK` with `module=AuditModule.DIRECTORIES`
   - Public access: Log to `share_link_access_log` table AND `AuditAction.ACCESS_SHARE_LINK` with `is_success` flag
   - Include `directory_id`, `token` (last 8 chars only), `action`, `download_count`

7. **Password Protection**: Optional bcrypt hash (cost 12). If set, require `password` query param on public endpoints.

8. **Company Scoping**: Links are company-scoped via `company_id`. Admins only manage links in their company. SuperAdmin cannot create/modify (mutation denial pattern).

9. **Revocation**: Setting `is_active=false` immediately invalidates the link. Soft delete preferred.

10. **Download Limits**: Increment `download_count` atomically on successful download. Reject when limit reached.

## Definition of done

1. Backend endpoints work:
   - `POST /api/v1/directories/{id}/share-links` creates link with token, returns `ShareLinkRead` (including full token only on create)
   - `GET /api/v1/directories/{id}/share-links` lists links (token masked except last 8 chars)
   - `GET /api/v1/share-links/{token}` returns directory tree JSON (name, children, documents with metadata)
   - `GET /api/v1/share-links/{token}/download-zip` streams ZIP (same as Spec 39 but token-authenticated)
   - `DELETE` and `PATCH` properly revoke/update links

2. Access control enforced:
   - Only users with CREATE/VIEW/UPDATE/DELETE on directory can manage links
   - Public access validates token, expiry, download limit, password
   - Cross-company access blocked

3. ZIP download preserves directory tree structure, includes ACTIVE+ARCHIVED docs, respects User Level

4. Path traversal impossible — all file access via `storage_service.resolve_path_with_fallback`

5. Audit logs created for all operations (creation, revocation, public access)

6. Frontend:
   - "Create Share Link" in directory context menu (opens modal with expiry, password, download limit, allowed actions)
   - Share link list view in directory header (shows active/expired/revoked, copy token button, revoke button)
   - Public access page (`/share/{token}`) shows browsable directory tree with view/download buttons
   - Password prompt modal if link is password-protected

7. Tests pass:
   - `test_share_link_create_success` — admin creates link with various options
   - `test_share_link_access_control` — only authorized users can create/manage; public access works with valid token
   - `test_share_link_expiry` — expired links return 404/410
   - `test_share_link_download_limit` — limit enforced, counter increments
   - `test_share_link_password` — password required when set
   - `test_share_link_revocation` — revoked links immediately invalid
   - `test_share_link_scope` — cannot access outside creator's permissions
   - `test_share_link_audit` — audit logs for create, revoke, public access
   - `test_share_link_zip_download` — ZIP downloads correctly with tree structure
   - `test_share_link_superadmin_denied` — SuperAdmin cannot create/modify (403)