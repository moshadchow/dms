# Spec: Download Directory as ZIP

## Overview

This feature adds a secure "Download Directory as ZIP" capability to the DMS. Users with VIEW access to a directory can download its entire contents (documents and subdirectories) as a single ZIP archive. The archive preserves the directory tree structure. This complements the existing single-document download and company-wide backup features, enabling ad-hoc directory exports for offline review, migration, or compliance.

## Depends on

- Spec 28 (subdirectory-level access) — directory access controls are in place
- Spec 29 (parent directory navigation) — traversal rules for ancestor chains
- Spec 35 (company-wise folder backup) — ZIP creation patterns and path resolution

## Routes

- `GET /api/v1/directories/{directory_id}/download-zip` — stream a ZIP archive of the directory tree — access level: logged-in (requires VIEW on the directory via direct grant or navigation access to an accessible descendant)

## Database changes

No database changes required.

## Templates

No Jinja2 templates — frontend is React/Vite SPA.

## Files to change

| File | Reason |
|------|--------|
| `backend/middleware/rbac.py` | Add new route to `ROUTE_PERMISSION_MAP` with `PermissionAction.VIEW` |
| `backend/directories/router.py` | Add new download-zip endpoint |
| `backend/directories/service.py` | Implement `download_directory_zip` service method |
| `backend/directories/schemas.py` | Add any request/response models if needed |
| `dms-app/src/api/directories.api.ts` | Add `downloadZip` function |
| `dms-app/src/pages/DocumentsPage.tsx` | Add download button in directory header (when `resolvedDirId` is set) |

## Files to create

None.

## New dependencies

No new dependencies. Uses Python's built-in `zipfile` module (already used in `backups/service.py`).

## Rules for implementation

- Use FastAPI + SQLModel only
- Use existing project architecture (backend modules: `directories/`, `documents/`, `audit/`)
- Each backend module follows: `models.py` (SQLModel + Pydantic read schemas), `schemas.py` (request/response schemas), `service.py` (business logic, class-based, takes Session), `router.py` (FastAPI router)
- Keep routers thin; business logic belongs in services
- Use `CurrentUser` from `core/dependencies.py` for user injection
- Add new endpoint to `ROUTE_PERMISSION_MAP` in `middleware/rbac.py` with `PermissionAction.VIEW`
- Use SQLModel / parameterized queries only
- Use JWT access + refresh token auth (core/security.py)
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

1. **Access validation**: The endpoint must use `ensure_directory_read_access` (same as directory tree/get) so:
   - Users with category grant can download any directory in that category
   - Users with directory grant can download that directory and its descendants
   - Users with navigation-only access (ancestors of granted subdirectory) CANNOT download the ancestor — they only see it for traversal. Only directories with `has_directory_content_access == true` are downloadable.

2. **Path traversal safety**: Use `storage_service.resolve_path_with_fallback` for each document file. Never construct paths manually.

3. **Archive structure**: The ZIP must preserve the relative directory tree under the requested directory. Example:
   ```
   requested_dir/
     file1.pdf
     subdir/
       file2.docx
       subsubdir/
         file3.xlsx
   ```

4. **File inclusion**: Include all documents with status `ACTIVE` and `ARCHIVED` (not `DELETED`) in the directory and all descendant directories the user has content access to.

5. **Large directories**: Stream the ZIP to the response — do not hold the entire archive in memory. Use `zipfile.ZipFile` with a streaming response pattern similar to `FileResponse` but writing to a `BytesIO` buffer in chunks, or write to a temporary file and stream it.

6. **Rate limiting**: The endpoint falls under the default rate limit rule (600 req/window). No special rule needed.

7. **Audit logging**: Log `AuditAction.DOWNLOAD_DIRECTORY_ZIP` with `module=AuditModule.DIRECTORIES`, include `directory_id`, `directory_name`, `file_count`, `total_bytes`.

8. **Empty directories**: If the directory (and accessible subdirectories) contains no documents, return 404 with "No downloadable documents in this directory".

## Definition of done

1. Backend endpoint `GET /api/v1/directories/{directory_id}/download-zip` returns a streaming ZIP response with correct `Content-Disposition: attachment; filename="<dir_name>.zip"` header.

2. Access control enforced: users can only download directories they have content access to (not navigation-only). Cross-company access blocked.

3. ZIP contains all active/archived documents in the directory tree, preserving folder structure relative to the requested directory.

4. Path traversal impossible — all file paths resolved through `storage_service.resolve_path_with_fallback`.

5. Audit log entry created on successful download.

6. Frontend: "Download as ZIP" button appears in the document panel header when a directory is selected (not in global search mode). Clicking it triggers the download.

7. Tests pass:
   - `test_directory_zip_download_success` — admin downloads own directory
   - `test_directory_zip_access_control` — user with directory grant can download granted dir; user with category grant can download any dir in category; navigation-only user gets 404; cross-company gets 404
   - `test_directory_zip_empty` — empty directory returns 404
   - `test_directory_zip_structure` — unzipped archive matches expected tree
   - `test_directory_zip_audit` — audit log written with correct fields
   - `test_directory_zip_superadmin` — superadmin cannot download (403, mutation denial pattern)