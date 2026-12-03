from datetime import datetime
from enum import Enum
from typing import Optional

from sqlmodel import Field, SQLModel


# ──────────────────────────────────────────────
# Enums
# ──────────────────────────────────────────────

class AuditAction(str, Enum):
    # Authentication
    LOGIN = "login"
    LOGOUT = "logout"
    FAILED_LOGIN = "failed_login"
    PASSWORD_CHANGED = "password_changed"
    TOKEN_REFRESH = "token_refresh"

    # User Management
    CREATE_USER = "create_user"
    UPDATE_USER = "update_user"
    DELETE_USER = "delete_user"
    DEACTIVATE_USER = "deactivate_user"
    ACTIVATE_USER = "activate_user"
    ASSIGN_ROLE = "assign_role"
    REMOVE_ROLE = "remove_role"
    ASSIGN_USER_LEVEL = "assign_user_level"
    REMOVE_USER_LEVEL = "remove_user_level"
    GRANT_DIRECTORY_ACCESS = "grant_directory_access"
    REVOKE_DIRECTORY_ACCESS = "revoke_directory_access"

    # Document Management
    UPLOAD_DOCUMENT = "upload_document"
    UPDATE_DOCUMENT = "update_document"
    DELETE_DOCUMENT = "delete_document"
    DOWNLOAD_DOCUMENT = "download_document"
    PREVIEW_DOCUMENT = "preview_document"
    VIEW_DOCUMENT = "view_document"
    MOVE_DOCUMENT = "move_document"
    RENAME_DOCUMENT = "rename_document"
    ARCHIVE_DOCUMENT = "archive_document"
    RESTORE_DOCUMENT = "restore_document"
    SCAN_DOCUMENT = "scan_document"
    SCAN_FAILED = "scan_failed"
    SCAN_INFECTED = "scan_infected"

    # Folder Management
    CREATE_DIRECTORY = "create_directory"
    RENAME_DIRECTORY = "rename_directory"
    DELETE_DIRECTORY = "delete_directory"
    MOVE_DIRECTORY = "move_directory"
    DOWNLOAD_DIRECTORY_ZIP = "download_directory_zip"
    CREATE_SHARE_LINK = "create_share_link"
    UPDATE_SHARE_LINK = "update_share_link"
    REVOKE_SHARE_LINK = "revoke_share_link"
    ACCESS_SHARE_LINK = "access_share_link"

    # Administration
    CREATE_CATEGORY = "create_category"
    UPDATE_CATEGORY = "update_category"
    DELETE_CATEGORY = "delete_category"
    CREATE_USER_LEVEL = "create_user_level"
    UPDATE_USER_LEVEL = "update_user_level"
    DELETE_USER_LEVEL = "delete_user_level"
    CREATE_ROLE = "create_role"

    # Security
    UNAUTHORIZED_ACCESS = "unauthorized_access"
    PERMISSION_DENIED = "permission_denied"
    PASSWORD_RESET = "password_reset"

    # Workflow
    CREATE_WORKFLOW = "create_workflow"
    UPDATE_WORKFLOW = "update_workflow"
    DELETE_WORKFLOW = "delete_workflow"
    ACTIVATE_WORKFLOW = "activate_workflow"
    SUBMIT_WORKFLOW = "submit_workflow"
    APPROVE_WORKFLOW = "approve_workflow"
    REJECT_WORKFLOW = "reject_workflow"
    RETURN_WORKFLOW = "return_workflow"
    CANCEL_WORKFLOW = "cancel_workflow"

    # Memos
    CREATE_MEMO = "create_memo"
    UPDATE_MEMO = "update_memo"
    SUBMIT_MEMO = "submit_memo"
    DOWNLOAD_FINAL_DRAFT = "download_final_draft"

    # Notifications
    EMAIL_SENT = "email_sent"
    EMAIL_FAILED = "email_failed"

    # Company Profile
    CREATE_COMPANY = "create_company"
    UPDATE_COMPANY = "update_company"
    ACTIVATE_COMPANY = "activate_company"
    DEACTIVATE_COMPANY = "deactivate_company"

    # Correspondence
    CREATE_CORRESPONDENCE = "create_correspondence"
    UPDATE_CORRESPONDENCE = "update_correspondence"
    SUBMIT_CORRESPONDENCE = "submit_correspondence"
    ASSIGN_CORRESPONDENCE = "assign_correspondence"
    FORWARD_CORRESPONDENCE = "forward_correspondence"
    DISPATCH_CORRESPONDENCE = "dispatch_correspondence"
    DELIVER_CORRESPONDENCE = "deliver_correspondence"
    ACKNOWLEDGE_CORRESPONDENCE = "acknowledge_correspondence"
    DOWNLOAD_CORRESPONDENCE = "download_correspondence"
    DOWNLOAD_FINAL_CORRESPONDENCE = "download_final_correspondence"
    COMPLETE_CORRESPONDENCE = "complete_correspondence"
    ARCHIVE_CORRESPONDENCE = "archive_correspondence"

    # Backups (spec 35)
    CREATE_BACKUP = "create_backup"
    BACKUP_FAILED = "backup_failed"
    DOWNLOAD_BACKUP = "download_backup"
    UPDATE_BACKUP_SETTINGS = "update_backup_settings"

    # Database backups (spec 36)
    CREATE_DB_BACKUP = "create_db_backup"
    DB_BACKUP_FAILED = "db_backup_failed"
    DOWNLOAD_DB_BACKUP = "download_db_backup"
    UPDATE_DB_BACKUP_SETTINGS = "update_db_backup_settings"


class AuditModule(str, Enum):
    AUTH = "auth"
    USERS = "users"
    DOCUMENTS = "documents"
    DIRECTORIES = "directories"
    CATEGORIES = "categories"
    USER_LEVELS = "user_levels"
    SECURITY = "security"
    WORKFLOW = "workflow"
    COMPANIES = "companies"
    CORRESPONDENCE = "correspondence"
    BACKUPS = "backups"
    DB_BACKUPS = "db_backups"


# ──────────────────────────────────────────────
# Database Table
# ──────────────────────────────────────────────

class AuditLog(SQLModel, table=True):
    __tablename__ = "audit_logs"

    id: Optional[int] = Field(default=None, primary_key=True)
    timestamp: datetime = Field(default_factory=datetime.utcnow, index=True)
    company_id: Optional[int] = Field(default=None, foreign_key="companies.id", index=True)
    user_id: Optional[int] = Field(default=None, index=True)
    username: Optional[str] = Field(default=None, max_length=255)
    full_name: Optional[str] = Field(default=None, max_length=150)
    auth_provider: Optional[str] = Field(default=None, max_length=20)
    role: Optional[str] = Field(default=None, max_length=50)
    user_level: Optional[str] = Field(default=None, max_length=50)
    module: str = Field(max_length=50, index=True)
    entity_name: Optional[str] = Field(default=None, max_length=100, index=True)
    entity_id: Optional[str] = Field(default=None, max_length=50)
    action: str = Field(max_length=50, index=True)
    old_value: Optional[str] = Field(default=None)
    new_value: Optional[str] = Field(default=None)
    description: Optional[str] = Field(default=None, max_length=500)
    ip_address: Optional[str] = Field(default=None, max_length=45)
    browser: Optional[str] = Field(default=None, max_length=100)
    operating_system: Optional[str] = Field(default=None, max_length=100)
    device: Optional[str] = Field(default=None, max_length=100)
    request_url: Optional[str] = Field(default=None, max_length=500)
    http_method: Optional[str] = Field(default=None, max_length=10)
    http_status: Optional[int] = Field(default=None)
    session_id: Optional[str] = Field(default=None, max_length=100)
    correlation_id: Optional[str] = Field(default=None, max_length=100)
    is_success: bool = Field(default=True, index=True)
    failure_reason: Optional[str] = Field(default=None, max_length=500)
    created_at: datetime = Field(default_factory=datetime.utcnow)


# ──────────────────────────────────────────────
# Pydantic Schemas
# ──────────────────────────────────────────────

class AuditLogRead(SQLModel):
    id: int
    timestamp: datetime
    company_id: Optional[int] = None
    user_id: Optional[int] = None
    username: Optional[str] = None
    full_name: Optional[str] = None
    auth_provider: Optional[str] = None
    role: Optional[str] = None
    user_level: Optional[str] = None
    module: str
    entity_name: Optional[str] = None
    entity_id: Optional[str] = None
    action: str
    old_value: Optional[str] = None
    new_value: Optional[str] = None
    description: Optional[str] = None
    ip_address: Optional[str] = None
    browser: Optional[str] = None
    operating_system: Optional[str] = None
    device: Optional[str] = None
    request_url: Optional[str] = None
    http_method: Optional[str] = None
    http_status: Optional[int] = None
    session_id: Optional[str] = None
    correlation_id: Optional[str] = None
    is_success: bool
    failure_reason: Optional[str] = None
    created_at: datetime
    model_config = {"from_attributes": True}


class AuditLogListResponse(SQLModel):
    total: int
    page: int
    limit: int
    items: list[AuditLogRead]
