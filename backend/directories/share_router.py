"""
Share Link Public Endpoints (Spec 40).

These endpoints are mounted at /api/v1/share-links and bypass authentication.
They validate tokens and provide access to shared directory contents.
"""

from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlmodel import Session, select

from core.database import get_session
from directories.models import (
    Directory,
    ShareLink,
    ShareLinkAction,
    ShareLinkRead,
    ShareLinkAccessLog,
)
from documents.models import Document, DocumentStatus
from directories.service import DirectoryService
from audit.models import AuditAction, AuditModule
from audit.service import AuditService

router = APIRouter()


def _log_share_link_access(session: Session, share_link: Optional[ShareLink], action: str, success: bool, failure_reason: Optional[str] = None, request: Optional[Request] = None):
    """Log access to a share link in the access log table."""
    ip_address = None
    user_agent = None
    if request:
        ip_address = request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip") or request.client.host if request.client else None
        user_agent = request.headers.get("user-agent")

    # There is no link id to retain for an unknown token; do not create an
    # invalid foreign-key row just to log an enumeration attempt.
    if share_link is None:
        return
    access_log = ShareLinkAccessLog(
        share_link_id=share_link.id,
        ip_address=ip_address,
        user_agent=user_agent,
        action=action,
        success=success,
        failure_reason=failure_reason,
    )
    session.add(access_log)
    session.commit()


@router.get(
    "/{token}",
    summary="Public endpoint to access shared directory content",
)
def public_access_share_link(
    token: str,
    password: Optional[str] = None,
    session: Session = Depends(get_session),
    request: Request = None,
):
    """
    Public endpoint to access shared directory content.

    No authentication required. Validates the share link token,
    expiry, download limit, and optional password.

    Returns directory tree JSON with documents accessible via the link.
    """
    link = DirectoryService(session).validate_share_link_token(token)
    if not link:
        _log_share_link_access(session, None, "view", False, "Link not found, expired, or inactive", request)
        raise HTTPException(
            status_code=404,
            detail="Share link not found, expired, or inactive",
        )

    # Verify password if link has one
    verified_link = DirectoryService(session).get_share_link(link.id, current_user=None, password=password)
    if not verified_link:
        _log_share_link_access(session, link, "view", False, "Invalid password or password required", request)
        raise HTTPException(
            status_code=403,
            detail="Invalid password or password required",
        )

    if ShareLinkAction.VIEW not in verified_link.allowed_actions:
        _log_share_link_access(session, verified_link, "view", False, "Viewing is not allowed", request)
        raise HTTPException(status_code=403, detail="Viewing is not allowed for this share link")

    # Opening a downloadable link consumes a download slot.  This preserves
    # the link's maximum-access guarantee even when a recipient only browses
    # the shared tree instead of requesting its ZIP archive.
    if (
        verified_link.max_downloads is not None
        and (ShareLinkAction.DOWNLOAD in verified_link.allowed_actions
             or ShareLinkAction.DOWNLOAD_ZIP in verified_link.allowed_actions)
        and not DirectoryService(session).increment_download_counter(verified_link.id)
    ):
        _log_share_link_access(session, verified_link, "view", False, "Download limit reached", request)
        raise HTTPException(status_code=403, detail="Download limit reached for this share link")

    # Log successful access
    _log_share_link_access(session, verified_link, "view", True, request=request)
    AuditService(session).log_event(
        action=AuditAction.ACCESS_SHARE_LINK, module=AuditModule.DIRECTORIES,
        company_id=verified_link.company_id, entity_name="share_link",
        entity_id=str(verified_link.id), new_value={"directory_id": verified_link.directory_id, "token_preview": verified_link.token[-8:], "action": "view", "download_count": verified_link.download_count},
        description="Viewed shared directory", is_success=True,
    )

    # The service applies the creator's current directory and user-level scope.
    tree, total_docs, total_size = DirectoryService(session)._build_share_link_tree(verified_link, current_user=None)

    return {
        "share_link": ShareLinkRead(
            id=verified_link.id,
            directory_id=verified_link.directory_id,
            company_id=verified_link.company_id,
            created_by=verified_link.created_by,
            token_preview=verified_link.token[-8:] if verified_link.token else "",
            expires_at=verified_link.expires_at,
            max_downloads=verified_link.max_downloads,
            download_count=verified_link.download_count,
            is_active=verified_link.is_active,
            label=verified_link.label,
            allowed_actions=verified_link.allowed_actions if hasattr(verified_link, "allowed_actions") else [
                ShareLinkAction.VIEW,
                ShareLinkAction.DOWNLOAD,
                ShareLinkAction.DOWNLOAD_ZIP,
            ],
            created_at=verified_link.created_at,
            updated_at=verified_link.updated_at,
        ),
        "tree": tree,
        "total_documents": total_docs,
        "total_size": total_size,
    }


@router.get(
    "/{token}/download-zip",
    summary="Download shared directory as ZIP",
)
def public_download_share_zip(
    token: str,
    password: Optional[str] = None,
    session: Session = Depends(get_session),
    request: Request = None,
):
    """
    Download shared directory as ZIP.

    No authentication required. Validates the share link token,
    expiry, download limit, and optional password.

    Streams ZIP archive of all documents in the shared directory.
    """
    import io
    import zipfile
    from pathlib import Path
    from collections import defaultdict

    from documents.utils import resolve_storage_path

    link = DirectoryService(session).validate_share_link_token(token)
    if not link:
        _log_share_link_access(session, None, "download-zip", False, "Link not found, expired, or inactive", request)
        raise HTTPException(
            status_code=404,
            detail="Share link not found, expired, or inactive",
        )

    # Verify password if link has one
    verified_link = DirectoryService(session).get_share_link(link.id, current_user=None, password=password)
    if not verified_link:
        _log_share_link_access(session, link, "download-zip", False, "Invalid password or password required", request)
        raise HTTPException(
            status_code=403,
            detail="Invalid password or password required",
        )

    if ShareLinkAction.DOWNLOAD_ZIP not in verified_link.allowed_actions:
        _log_share_link_access(session, verified_link, "download-zip", False, "ZIP downloading is not allowed", request)
        raise HTTPException(status_code=403, detail="ZIP downloading is not allowed for this share link")

    # Check download limit
    if verified_link.max_downloads is not None and verified_link.download_count >= verified_link.max_downloads:
        _log_share_link_access(session, verified_link, "download-zip", False, "Download limit reached", request)
        raise HTTPException(
            status_code=403,
            detail="Download limit reached for this share link",
        )

    # Get directory and validate access
    directory = session.get(Directory, verified_link.directory_id)
    if not directory:
        _log_share_link_access(session, verified_link, "download-zip", False, "Directory not found", request)
        raise HTTPException(status_code=404, detail="Directory not found")

    service = DirectoryService(session)

    # Create ZIP in memory
    buffer = io.BytesIO()
    file_count = 0
    total_bytes = 0

    # Get all directories in the category
    all_dirs = session.exec(
        select(Directory).where(Directory.category_id == verified_link.directory.category_id)
    ).all()

    # Build parent-child mapping
    children_of = defaultdict(list)
    for d in all_dirs:
        children_of[d.parent_id].append(d.id)

    # Collect all descendant directory IDs
    subtree_ids = [verified_link.directory_id]
    stack = [verified_link.directory_id]
    while stack:
        curr = stack.pop()
        for child_id in children_of.get(curr, []):
            subtree_ids.append(child_id)
            stack.append(child_id)

    # Always use the creator-scoped document set, never merely the subtree.
    all_docs = service.share_link_documents(verified_link)

    # Build directory path mapping
    dir_id_to_obj = {d.id: d for d in all_dirs}

    def build_path(directory_obj, root_id):
        parts = []
        curr = directory_obj
        while curr and curr.id != root_id:
            parts.append(curr.name)
            curr = dir_id_to_obj.get(curr.parent_id) if curr.parent_id else None
        parts.reverse()
        return Path(*parts) if parts else Path(".")

    company = directory.category.company

    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for doc in all_docs:
            try:
                # Resolve absolute path safely
                abs_path = resolve_storage_path(doc.storage_path, company)

                # Compute relative path in archive: dir_tree/file.ext
                dir_path = build_path(doc.directory, verified_link.directory_id)
                archive_path = dir_path / doc.file_name

                # Write to ZIP
                zf.write(abs_path, archive_path.as_posix())
                file_count += 1
                total_bytes += doc.file_size
            except Exception:
                # Skip files that can't be resolved
                continue

    buffer.seek(0)

    # Reserve a download atomically immediately before returning the stream.
    if not service.increment_download_counter(verified_link.id):
        _log_share_link_access(session, verified_link, "download-zip", False, "Download limit reached", request)
        raise HTTPException(status_code=403, detail="Download limit reached for this share link")

    # Log successful access
    _log_share_link_access(session, verified_link, "download-zip", True, request=request)

    # Log audit event
    AuditService(session).log_event(
        action=AuditAction.ACCESS_SHARE_LINK,
        module=AuditModule.DIRECTORIES,
        company_id=verified_link.company_id,
        entity_name="share_link",
        entity_id=str(verified_link.id),
        new_value={"directory_id": verified_link.directory_id, "token_preview": verified_link.token[-8:], "file_count": file_count, "total_bytes": total_bytes, "action": "download-zip", "download_count": verified_link.download_count},
        description=f"Downloaded shared directory as ZIP via link {verified_link.token[-8:]}",
        is_success=True,
    )

    return StreamingResponse(
        buffer,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{verified_link.directory.name}.zip"',
            "X-File-Count": str(file_count),
            "X-Total-Bytes": str(total_bytes),
            "X-Share-Link-Token": verified_link.token[-8:],  # last 8 chars only
        },
    )
