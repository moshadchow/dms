from datetime import datetime
from typing import List, Optional

from sqlmodel import SQLModel

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlmodel import Session, select

from core.database import get_session
from core.dependencies import CurrentUser, require_permission
from directories.models import (
    Directory,
    DirectoryCreate,
    DirectoryNode,
    DirectoryRead,
    DirectoryUpdate,
    ShareLink,
    ShareLinkCreate,
    ShareLinkRead,
    ShareLinkReadWithToken,
    ShareLinkUpdate,
    ShareLinkAction,
    ShareLinkEmailLog,
)
from directories.schemas import DirectoryMoveRequest, ShareLinkEmailRequest
from directories.service import DirectoryService
from users.models import PermissionAction, User
from audit.models import AuditAction, AuditModule
from audit.service import AuditService

router = APIRouter()


@router.get(
    "",
    response_model=List[DirectoryRead],
    summary="List all directories the user has access to",
)
def list_all_directories(
    current_user: CurrentUser,
    session: Session = Depends(get_session),
):
    """Flat list of all directories across categories the user can access."""
    return DirectoryService(session).list_all(current_user)


@router.get(
    "/category/{category_id}",
    response_model=List[DirectoryRead],
    summary="List root directories for a category",
)
def list_directories(
    category_id: int,
    current_user: CurrentUser,
    session: Session = Depends(get_session),
):
    """Returns only top-level (root) directories. Use /tree for the full hierarchy."""
    return DirectoryService(session).list_by_category(category_id, current_user)


@router.get(
    "/category/{category_id}/tree",
    response_model=List[DirectoryNode],
    summary="Full nested directory tree for a category",
)
def get_tree(
    category_id: int,
    current_user: CurrentUser,
    session: Session = Depends(get_session),
):
    """
    Returns the complete recursive directory tree.
    Each node includes its children, enabling the frontend to render a collapsible tree.
    """
    return DirectoryService(session).get_tree(category_id, current_user)


@router.post(
    "",
    response_model=DirectoryRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create directory or subdirectory",
    dependencies=[Depends(require_permission(PermissionAction.CREATE))],
)
def create_directory(
    payload: DirectoryCreate,
    current_user: CurrentUser,
    session: Session = Depends(get_session),
):
    """
    Create a directory (or subdirectory by setting parent_id).
    Requires CREATE permission.
    """
    return DirectoryService(session).create_directory(
        payload,
        created_by=current_user.id,
        current_user=current_user,
    )


@router.get("/{directory_id}", response_model=DirectoryRead, summary="Get directory by ID")
def get_directory(
    directory_id: int,
    current_user: CurrentUser,
    session: Session = Depends(get_session),
):
    return DirectoryService(session).get_directory(directory_id, current_user)


@router.patch(
    "/{directory_id}",
    response_model=DirectoryRead,
    summary="Rename or update directory",
    dependencies=[Depends(require_permission(PermissionAction.UPDATE))],
)
def update_directory(
    directory_id: int,
    payload: DirectoryUpdate,
    current_user: CurrentUser,
    session: Session = Depends(get_session),
):
    return DirectoryService(session).update_directory(directory_id, payload, current_user)


@router.patch(
    "/{directory_id}/move",
    response_model=DirectoryRead,
    summary="Move directory to a new parent",
    dependencies=[Depends(require_permission(PermissionAction.UPDATE))],
)
def move_directory(
    directory_id: int,
    payload: DirectoryMoveRequest,
    current_user: CurrentUser,
    session: Session = Depends(get_session),
):
    """
    Move a directory to a new parent (or root if new_parent_id is null).
    Requires UPDATE permission.
    """
    return DirectoryService(session).move_directory(
        directory_id,
        payload.new_parent_id,
        current_user,
    )


@router.delete(
    "/{directory_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete directory (must be empty)",
    dependencies=[Depends(require_permission(PermissionAction.DELETE))],
)
def delete_directory(
    directory_id: int,
    current_user: CurrentUser,
    session: Session = Depends(get_session),
):
    """Directory must have no subdirectories and no active documents."""
    DirectoryService(session).delete_directory(directory_id, current_user)


# ════════════════════════════════════════════════════════════════════════
# Share Link Endpoints
# ════════════════════════════════════════════════════════════════════════


@router.post(
    "/{directory_id}/share-links",
    response_model=ShareLinkReadWithToken,
    status_code=status.HTTP_201_CREATED,
    summary="Create a secure share link for a directory",
    dependencies=[Depends(require_permission(PermissionAction.CREATE))],
)
def create_share_link(
    directory_id: int,
    payload: ShareLinkCreate,
    current_user: CurrentUser,
    session: Session = Depends(get_session),
):
    """
    Create a new secure share link for a directory.

    Requires CREATE permission on the directory.
    Returns the full share link including the token (only on creation).

    - `expires_at`: ISO 8601 timestamp (nullable = no expiry)
    - `max_downloads`: Max downloads allowed (nullable = unlimited)
    - `password`: Optional password protection (bcrypt cost 12)
    - `label`: User-friendly label
    - `allowed_actions`: Allowed actions (view, download, download-zip)
    """
    result = DirectoryService(session).create_share_link(
        directory_id=directory_id,
        current_user=current_user,
        expires_at=payload.expires_at,
        max_downloads=payload.max_downloads,
        password=payload.password,
        label=payload.label,
        allowed_actions=payload.allowed_actions,
    )
    return result


@router.get(
    "/{directory_id}/share-links",
    response_model=List[ShareLinkRead],
    summary="List share links for a directory",
    dependencies=[Depends(require_permission(PermissionAction.VIEW))],
)
def list_share_links(
    directory_id: int,
    current_user: CurrentUser,
    session: Session = Depends(get_session),
):
    """
    List share links for a directory.

    Requires VIEW permission on the directory.
    Returns links with token masked (last 8 chars only).
    """
    result = DirectoryService(session).list_share_links(directory_id=directory_id, current_user=current_user)
    return result


@router.patch(
    "/{directory_id}/share-links/{link_id}",
    response_model=ShareLinkRead,
    summary="Update share link settings",
    dependencies=[Depends(require_permission(PermissionAction.UPDATE))],
)
def update_share_link(
    directory_id: int,
    link_id: int,
    payload: ShareLinkUpdate,
    current_user: CurrentUser,
    session: Session = Depends(get_session),
):
    """
    Update share link settings (extend expiry, toggle password, change allowed actions).

    Requires UPDATE permission on the directory.
    """
    link = session.get(ShareLink, link_id)
    if not link or link.directory_id != directory_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Share link not found")
    result = DirectoryService(session).update_share_link(
        share_link_id=link_id,
        current_user=current_user,
        expires_at=payload.expires_at,
        max_downloads=payload.max_downloads,
        password=payload.password,
        label=payload.label,
        allowed_actions=payload.allowed_actions,
        is_active=payload.is_active,
    )
    return result


@router.delete(
    "/{directory_id}/share-links/{link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke a share link",
    dependencies=[Depends(require_permission(PermissionAction.DELETE))],
)
def revoke_share_link(
    directory_id: int,
    link_id: int,
    current_user: CurrentUser,
    session: Session = Depends(get_session),
):
    """
    Revoke (deactivate) a share link.

    Requires DELETE permission on the directory.
    Setting is_active=false immediately invalidates the link.
    """
    link = session.get(ShareLink, link_id)
    if not link or link.directory_id != directory_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Share link not found")
    DirectoryService(session).revoke_share_link(share_link_id=link_id, current_user=current_user)


@router.get(
    "/{directory_id}/download-zip",
    summary="Download directory contents as ZIP",
    dependencies=[Depends(require_permission(PermissionAction.VIEW))],
)
def download_directory_zip(
    directory_id: int,
    current_user: CurrentUser = None,
    session: Session = Depends(get_session),
):
    """
    Stream a ZIP archive of all documents in the directory and its subdirectories.
    Requires VIEW permission and content access (not navigation-only).
    """
    buffer, filename, file_count, total_bytes = DirectoryService(session).download_directory_zip(
        directory_id, current_user
    )

    # Audit log
    if current_user:
        AuditService(session).log_event(
            action=AuditAction.DOWNLOAD_DIRECTORY_ZIP,
            module=AuditModule.DIRECTORIES,
            company_id=current_user.company_id,
            user_id=current_user.id,
            entity_name="directory",
            entity_id=str(directory_id),
            new_value={"file_count": file_count, "total_bytes": total_bytes},
            description=f"Downloaded directory as ZIP ({file_count} files, {total_bytes} bytes)",
        )

    return StreamingResponse(
        buffer,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-File-Count": str(file_count),
            "X-Total-Bytes": str(total_bytes),
        },
    )


# ═══════════════════════════════════════════════════════════════════════
# Share Link Email Endpoints (Spec 40 Addendum)
# ═══════════════════════════════════════════════════════════════════════


class ShareLinkEmailResponse(SQLModel):
    """Response for share link email sending."""
    success: bool
    sent_count: int
    total_recipients: int
    failure_reason: Optional[str] = None
    message: Optional[str] = None

    model_config = {"from_attributes": True}


@router.post(
    "/{directory_id}/share-links/{link_id}/send-email",
    response_model=ShareLinkEmailResponse,
    summary="Send a share link by email",
    dependencies=[Depends(require_permission(PermissionAction.CREATE))],
)
def send_share_link_email_endpoint(
    directory_id: int,
    link_id: int,
    payload: ShareLinkEmailRequest,
    current_user: CurrentUser,
    session: Session = Depends(get_session),
    request: Request = None,
):
    """
    Send a share link by email to recipients.

    Requires CREATE permission on the directory.
    Returns delivery status for each recipient.

    Email delivery failures do NOT invalidate the share link.
    """
    # Verify the link belongs to this directory
    link = session.get(ShareLink, link_id)
    if not link or link.directory_id != directory_id:
        raise HTTPException(status_code=404, detail="Share link not found")

    success, sent_count, error = DirectoryService(session).send_share_link_email(
        share_link_id=link_id,
        current_user=current_user,
        recipient_emails=payload.recipient_emails,
        email_message=payload.message,
        request=request,
    )

    return ShareLinkEmailResponse(
        success=success,
        sent_count=sent_count,
        total_recipients=len(payload.recipient_emails),
        failure_reason=error,
        message=f"Successfully sent to {sent_count} of {len(payload.recipient_emails)} recipients" if sent_count > 0 else error,
    )
