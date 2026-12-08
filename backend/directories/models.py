from datetime import datetime
from enum import Enum
from typing import List, Optional

import sqlalchemy as sa
from pydantic import EmailStr
from sqlmodel import Field, Relationship, SQLModel, JSON, Column


class DirectoryBase(SQLModel):
    name:        str           = Field(max_length=255, index=True)
    description: Optional[str] = Field(default=None, max_length=500)


class Directory(DirectoryBase, table=True):
    """
    Hierarchical folder node.

    Tree structure
    ──────────────
    Category
    └── Directory          (parent_id = NULL  →  root of category)
        └── Subdirectory   (parent_id = Directory.id)
            └── ...        (unlimited nesting depth)

    Self-referencing via parent_id enables dynamic nested subdirectories.
    """

    __tablename__ = "directories"

    id:          Optional[int] = Field(default=None, primary_key=True)
    category_id: int           = Field(foreign_key="categories.id", index=True)
    parent_id:   Optional[int] = Field(default=None, foreign_key="directories.id", index=True)
    created_by:  int           = Field(foreign_key="users.id")
    created_at:  datetime      = Field(default_factory=datetime.utcnow)
    updated_at:  datetime      = Field(default_factory=datetime.utcnow)

    # ── Relationships ─────────────────────────
    # Plain string forward-refs — no Optional[] wrapper on Relationship().
    # SQLModel resolves these by class name at mapper init time.

    category: "Category" = Relationship(back_populates="directories")  # type: ignore[assignment]

    # Self-referencing children — queried explicitly in service layer
    children: List["Directory"] = Relationship(
        sa_relationship_kwargs={
            "primaryjoin": "Directory.id == foreign(Directory.parent_id)",
            "lazy": "selectin",
        }
    )

    # Creator user — no back_populates needed on User side
    created_by_user: "User" = Relationship(  # type: ignore[assignment]
        sa_relationship_kwargs={
            "lazy": "selectin",
            "foreign_keys": "[Directory.created_by]",
        }
    )

    # Documents housed in this directory
    documents: List["Document"] = Relationship(back_populates="directory")


# ── Pydantic schemas ──────────────────────────

class DirectoryCreate(DirectoryBase):
    category_id: int
    parent_id:   Optional[int] = None


class DirectoryUpdate(SQLModel):
    name:        Optional[str] = None
    description: Optional[str] = None


class DirectoryRead(DirectoryBase):
    id:          int
    category_id: int
    parent_id:   Optional[int]
    created_by:  int
    created_at:  datetime
    updated_at:  datetime
    # True when the caller may traverse but not manage this directory
    # (ancestor of a granted subtree, no direct grant/category access).
    navigation_only: bool = False

    model_config = {"from_attributes": True}


class DirectoryNode(DirectoryRead):
    """Recursive tree node — children are fully populated DirectoryNodes."""
    children: List["DirectoryNode"] = []

    model_config = {"from_attributes": True}


DirectoryNode.model_rebuild()


class DirectoryReadWithDocCount(DirectoryRead):
    """Directory with document count for dashboard display."""
    document_count: int = 0
    children_count: int = 0


# ═══════════════════════════════════════════════════════════════════════
# Share Link Models
# ═══════════════════════════════════════════════════════════════════════

class ShareLinkAction(str, Enum):
    VIEW = "view"
    DOWNLOAD = "download"
    DOWNLOAD_ZIP = "download-zip"


class ShareLink(SQLModel, table=True):
    """
    Secure share link for a directory.

    Provides time-limited, revocable access to directory contents
    without requiring a DMS account.
    """

    __tablename__ = "share_links"

    id: int = Field(default=None, primary_key=True)
    directory_id: int = Field(
        sa_column=sa.Column(sa.Integer, sa.ForeignKey("directories.id", ondelete="CASCADE"), index=True, nullable=False)
    )
    company_id: int = Field(
        sa_column=sa.Column(sa.Integer, sa.ForeignKey("companies.id", ondelete="CASCADE"), index=True, nullable=False)
    )
    created_by: int = Field(
        sa_column=sa.Column(sa.Integer, sa.ForeignKey("users.id"), index=True, nullable=False)
    )

    # 43-char URL-safe token (secrets.token_urlsafe(32))
    token: str = Field(max_length=64, unique=True, index=True)

    # Optional bcrypt password hash (cost 12)
    password_hash: Optional[str] = Field(default=None, max_length=128)

    # Expiration timestamp (nullable = no expiry)
    expires_at: Optional[datetime] = Field(default=None, index=True)

    # Download limit (nullable = unlimited)
    max_downloads: Optional[int] = Field(default=None)

    # Counter for downloads
    download_count: int = Field(default=0)

    # Active flag for manual revocation
    is_active: bool = Field(default=True, index=True)

    # Optional user-friendly label
    label: Optional[str] = Field(default=None, max_length=255)

    # Allowed actions as JSON array: ["view", "download", "download-zip"]
    allowed_actions: List[ShareLinkAction] = Field(
        default_factory=lambda: [ShareLinkAction.VIEW, ShareLinkAction.DOWNLOAD, ShareLinkAction.DOWNLOAD_ZIP],
        sa_column=Column(JSON),
    )

    created_at: datetime = Field(default_factory=datetime.utcnow, index=True)
    updated_at: datetime = Field(default_factory=datetime.utcnow)

    # ── Email notification fields (Spec 40 Addendum) ────────────
    email_sent_at: Optional[datetime] = Field(default=None, index=True)
    email_sent_by: Optional[int] = Field(default=None, foreign_key="users.id")
    email_recipient_count: int = Field(default=0)

    # ── Relationships ─────────────────────────
    directory: "Directory" = Relationship()  # type: ignore[assignment]
    company: "Company" = Relationship()  # type: ignore[assignment]
    creator: "User" = Relationship(  # type: ignore[assignment]
        sa_relationship_kwargs={
            "lazy": "selectin",
            "foreign_keys": "[ShareLink.created_by]",
        }
    )
    email_sender: Optional["User"] = Relationship(  # type: ignore[assignment]
        sa_relationship_kwargs={
            "lazy": "selectin",
            "foreign_keys": "[ShareLink.email_sent_by]",
        }
    )


class ShareLinkAccessLog(SQLModel, table=True):
    """Audit trail for public share link access."""

    __tablename__ = "share_link_access_log"

    id: int = Field(default=None, primary_key=True)
    share_link_id: int = Field(
        sa_column=sa.Column(sa.Integer, sa.ForeignKey("share_links.id", ondelete="CASCADE"), index=True, nullable=False)
    )
    accessed_at: datetime = Field(default_factory=datetime.utcnow, index=True)
    ip_address: Optional[str] = Field(default=None, max_length=45)
    user_agent: Optional[str] = Field(default=None, max_length=500)
    action: str = Field(max_length=32, index=True)  # ShareLinkAction value
    success: bool = Field(default=True, index=True)
    failure_reason: Optional[str] = Field(default=None, max_length=255)

    # ── Relationships ─────────────────────────
    share_link: "ShareLink" = Relationship()  # type: ignore[assignment]


# ═══════════════════════════════════════════════════════════════════════
# Share Link Email Log Model (Spec 40 Addendum)
# ═══════════════════════════════════════════════════════════════════════

class ShareLinkEmailLog(SQLModel, table=True):
    """Audit log for share link email delivery attempts."""

    __tablename__ = "share_link_email_log"

    id: int = Field(default=None, primary_key=True)
    share_link_id: int = Field(
        sa_column=sa.Column(sa.Integer, sa.ForeignKey("share_links.id", ondelete="CASCADE"), index=True, nullable=False)
    )
    sent_by: int = Field(sa_column=sa.Column(sa.Integer, sa.ForeignKey("users.id"), nullable=False, index=True))
    recipient_email: str = Field(max_length=255, index=True)
    sent_at: datetime = Field(default_factory=datetime.utcnow, index=True)
    success: bool = Field(default=True, index=True)
    failure_reason: Optional[str] = Field(default=None, max_length=500)
    message_subject: str = Field(max_length=255)
    ip_address: Optional[str] = Field(default=None, max_length=45)

    # ── Relationships ─────────────────────────
    share_link: "ShareLink" = Relationship()  # type: ignore[assignment]
    sender: "User" = Relationship()  # type: ignore[assignment]


class ShareLinkEmailLogRead(SQLModel):
    """Response schema for share link email log."""

    id: int
    share_link_id: int
    sent_by: int
    recipient_email: str
    sent_at: datetime
    success: bool
    failure_reason: Optional[str] = None
    message_subject: str
    ip_address: Optional[str] = None

    model_config = {"from_attributes": True}


# ── Pydantic Schemas for Share Links ──────────

class ShareLinkCreate(SQLModel):
    """Request body for creating a share link (Spec 40 original + email fields)."""

    expires_at: Optional[datetime] = Field(default=None, description="ISO 8601 expiry timestamp (nullable = no expiry)")
    max_downloads: Optional[int] = Field(default=None, ge=1, description="Max downloads allowed (nullable = unlimited)")
    password: Optional[str] = Field(default=None, min_length=4, max_length=128, description="Optional password for the link")
    label: Optional[str] = Field(default=None, max_length=255, description="User-friendly label")
    allowed_actions: List[ShareLinkAction] = Field(
        default=[ShareLinkAction.VIEW, ShareLinkAction.DOWNLOAD, ShareLinkAction.DOWNLOAD_ZIP],
        description="Allowed actions: view, download, download-zip",
    )
    # Email notification fields (Spec 40 Addendum)
    recipient_emails: Optional[List[str]] = Field(default=None, description="Email addresses to send the share link to")
    email_message: Optional[str] = Field(default=None, max_length=1000, description="Personal message to include in the email")
    send_email: bool = Field(default=False, description="Whether to send email after creating the link")


class ShareLinkUpdate(SQLModel):
    """Request body for updating a share link."""

    expires_at: Optional[datetime] = Field(default=None, description="New expiry timestamp (nullable = no expiry)")
    max_downloads: Optional[int] = Field(default=None, ge=1, description="New max downloads (nullable = unlimited)")
    password: Optional[str] = Field(default=None, min_length=4, max_length=128, description="New password (omit to keep current, empty string to remove)")
    label: Optional[str] = Field(default=None, max_length=255, description="New label")
    allowed_actions: Optional[List[ShareLinkAction]] = Field(default=None, description="New allowed actions")
    is_active: Optional[bool] = Field(default=None, description="Activate/deactivate the link")


class ShareLinkRead(SQLModel):
    """Response schema for a share link (token masked except last 8 chars)."""

    id: int
    directory_id: int
    company_id: int
    created_by: int
    token_preview: str  # last 8 chars only
    expires_at: Optional[datetime]
    max_downloads: Optional[int]
    download_count: int
    is_active: bool
    label: Optional[str]
    allowed_actions: List[ShareLinkAction]
    created_at: datetime
    updated_at: datetime
    # Email notification fields (Spec 40 Addendum)
    email_sent_at: Optional[datetime] = None
    email_sent_by: Optional[int] = None
    email_recipient_count: int = 0

    model_config = {"from_attributes": True}


class ShareLinkReadWithToken(ShareLinkRead):
    """Response schema for creation — includes full token."""

    token: str


class ShareLinkAccessRequest(SQLModel):
    """Query params for public access endpoints."""

    password: Optional[str] = Field(default=None, description="Password if link is protected")


class ShareLinkTreeNode(SQLModel):
    """Directory tree node for public share link access."""

    id: int
    name: str
    description: Optional[str] = None
    children: List["ShareLinkTreeNode"] = []
    documents: List["ShareLinkDocumentRef"] = []

    model_config = {"from_attributes": True}


class ShareLinkDocumentRef(SQLModel):
    """Document reference for share link tree."""

    id: int
    title: str
    file_name: str
    file_type: str
    mime_type: str
    file_size: int
    status: str
    created_at: datetime

    model_config = {"from_attributes": True}


class ShareLinkAccessResponse(SQLModel):
    """Public share link access response — directory tree + metadata."""

    share_link: ShareLinkRead
    tree: List[ShareLinkTreeNode]
    total_documents: int
    total_size: int