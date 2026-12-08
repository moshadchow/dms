from datetime import datetime, timedelta
import secrets
from typing import List, Optional, Tuple

from fastapi import HTTPException, Request, status
from sqlmodel import Session, select

from core.access import (
    ensure_category_access,
    ensure_directory_access,
    ensure_directory_read_access,
    get_effective_directory_ids,
    get_user_category_ids,
    get_user_directory_grant_ids,
    has_directory_content_access,
)
from audit.models import AuditAction, AuditModule
from audit.service import AuditService
from directories.models import (
    Directory,
    DirectoryCreate,
    DirectoryNode,
    DirectoryRead,
    DirectoryUpdate,
    ShareLink,
    ShareLinkAction,
    ShareLinkRead,
    ShareLinkTreeNode,
    ShareLinkDocumentRef,
    ShareLinkEmailLog,
)
from documents.models import Document, DocumentStatus, DocumentUserLevelLink
from users.models import User, RoleName


class DirectoryService:
    def __init__(self, session: Session):
        self.session = session

    # ──────────────────────────────────────────
    # Queries
    # ──────────────────────────────────────────

    def get_directory(self, directory_id: int, current_user: User) -> DirectoryRead:
        """Read access: direct, or navigation via an accessible descendant."""
        directory = ensure_directory_read_access(
            self.session, current_user, directory_id
        )
        return DirectoryRead(
            **directory.model_dump(),
            navigation_only=not has_directory_content_access(
                self.session, current_user, directory
            ),
        )

    def list_by_category(
        self, category_id: int, current_user: User
    ) -> List[DirectoryRead]:
        """Return root-level directories (parent_id IS NULL) for a category.

        Partial-access users see only granted roots (or roots that are
        ancestors of a granted subtree).
        """
        try:
            ensure_category_access(self.session, current_user, category_id)
            roots = self.session.exec(
                select(Directory)
                .where(
                    Directory.category_id == category_id,
                    Directory.parent_id == None,  # noqa: E711
                )
                .order_by(Directory.name)
            ).all()
            return [DirectoryRead(**d.model_dump()) for d in roots]
        except HTTPException:
            if current_user.is_admin():
                raise
        effective = get_effective_directory_ids(self.session, current_user, category_id)
        if not effective:
            raise HTTPException(status_code=404, detail="Category not found")
        all_dirs = list(
            self.session.exec(
                select(Directory).where(Directory.category_id == category_id)
            ).all()
        )
        visible_roots = [
            d
            for d in all_dirs
            if d.parent_id is None and self._subtree_has(d, all_dirs, effective)
        ]
        visible_roots = sorted(visible_roots, key=lambda d: d.name)
        return [
            DirectoryRead(**d.model_dump(), navigation_only=d.id not in effective)
            for d in visible_roots
        ]

    def get_tree(self, category_id: int, current_user: User) -> List[DirectoryNode]:
        """Return the nested directory tree for a category.

        Full-tree for category-granted users; pruned to granted subtrees
        (keeping ancestor path nodes) for directory-only grants.
        """
        try:
            ensure_category_access(self.session, current_user, category_id)
            all_dirs = self.session.exec(
                select(Directory).where(Directory.category_id == category_id)
            ).all()
            return self._build_tree(all_dirs, parent_id=None)
        except HTTPException:
            if current_user.is_admin():
                raise
        effective = get_effective_directory_ids(self.session, current_user, category_id)
        if not effective:
            raise HTTPException(status_code=404, detail="Category not found")
        all_dirs = self.session.exec(
            select(Directory).where(Directory.category_id == category_id)
        ).all()
        return self._build_pruned_tree(all_dirs, parent_id=None, effective=effective)

    def _subtree_has(
        self, root: Directory, all_dirs: List[Directory], effective: set
    ) -> bool:
        if root.id in effective:
            return True
        return any(
            d.id in effective
            for d in all_dirs
            if self._is_descendant(d, root.id, {x.id: x.parent_id for x in all_dirs})
        )

    @staticmethod
    def _is_descendant(node: Directory, ancestor_id: int, parent_of: dict) -> bool:
        current = node.parent_id
        seen = set()
        while current is not None and current not in seen:
            if current == ancestor_id:
                return True
            seen.add(current)
            current = parent_of.get(current)
        return False

    def _build_pruned_tree(
        self, all_dirs: List[Directory], parent_id: Optional[int], effective: set
    ) -> List[DirectoryNode]:
        nodes = []
        for d in all_dirs:
            if d.parent_id == parent_id and self._subtree_has(d, all_dirs, effective):
                node = DirectoryNode(
                    **d.model_dump(),
                    navigation_only=d.id not in effective,
                    children=self._build_pruned_tree(
                        all_dirs, parent_id=d.id, effective=effective
                    ),
                )
                nodes.append(node)
        return sorted(nodes, key=lambda n: n.name)

    def list_all(self, current_user: User) -> List[Directory]:
        """Return all directories the user has category or directory access to."""
        if current_user.is_admin():
            dirs = list(
                self.session.exec(select(Directory).order_by(Directory.name)).all()
            )
        else:
            accessible_cat_ids = list(
                get_user_category_ids(self.session, current_user.id)
            )
            grant_ids = get_user_directory_grant_ids(self.session, current_user.id)
            conditions = []
            if accessible_cat_ids:
                conditions.append(Directory.category_id.in_(accessible_cat_ids))
            effective: set = set()
            if grant_ids:
                all_dirs = list(self.session.exec(select(Directory)).all())
                from core.access import expand_descendant_ids

                effective = expand_descendant_ids(all_dirs, set(grant_ids))
            if effective:
                conditions.append(Directory.id.in_(sorted(effective)))
            if not conditions:
                return []
            query = select(Directory).order_by(Directory.name)
            if len(conditions) == 1:
                query = query.where(conditions[0])
            else:
                query = query.where(conditions[0] | conditions[1])
            dirs = list(self.session.exec(query).all())
        return dirs

    def _build_tree(
        self, all_dirs: List[Directory], parent_id: Optional[int]
    ) -> List[DirectoryNode]:
        nodes = []
        for d in all_dirs:
            if d.parent_id == parent_id:
                node = DirectoryNode(
                    **d.model_dump(),
                    children=self._build_tree(all_dirs, parent_id=d.id),
                )
                nodes.append(node)
        return sorted(nodes, key=lambda n: n.name)

    # ──────────────────────────────────────────
    # Mutations
    # ──────────────────────────────────────────

    def create_directory(
        self, data: DirectoryCreate, created_by: int, current_user: User
    ) -> Directory:
        ensure_category_access(self.session, current_user, data.category_id)

        # Treat parent_id=0 the same as null — means root-level directory
        if data.parent_id == 0:
            data = data.model_copy(update={"parent_id": None})

        if data.parent_id is not None:
            parent = self.session.get(Directory, data.parent_id)
            if not parent:
                raise HTTPException(
                    status_code=404,
                    detail=(
                        f"Parent directory {data.parent_id} not found. "
                        "To create a root-level directory, omit parent_id or set it to null."
                    ),
                )
            if parent.category_id != data.category_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Parent directory does not belong to the specified category",
                )

        # Duplicate name check within the same parent
        exists = self.session.exec(
            select(Directory).where(
                Directory.name == data.name,
                Directory.category_id == data.category_id,
                Directory.parent_id == data.parent_id,
            )
        ).first()
        if exists:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"A directory named '{data.name}' already exists here",
            )

        directory = Directory(
            **data.model_dump(),
            created_by=created_by,
        )
        self.session.add(directory)
        self.session.commit()
        self.session.refresh(directory)

        # Log audit event
        AuditService(self.session).log_event(
            action=AuditAction.CREATE_DIRECTORY,
            module=AuditModule.DIRECTORIES,
            company_id=current_user.company_id,
            entity_name="directory",
            entity_id=str(directory.id),
            new_value={"name": data.name, "category_id": data.category_id},
            description=f"Created directory '{data.name}'",
            is_success=True,
            user=current_user,
        )

        return directory

    def update_directory(
        self, directory_id: int, data: DirectoryUpdate, current_user: User
    ) -> Directory:
        directory = ensure_directory_access(self.session, current_user, directory_id)
        old_values = {"name": directory.name}
        updates = data.model_dump(exclude_unset=True)
        for field, value in updates.items():
            setattr(directory, field, value)
        directory.updated_at = datetime.utcnow()
        self.session.add(directory)
        self.session.commit()
        self.session.refresh(directory)

        # Log audit event
        AuditService(self.session).log_event(
            action=AuditAction.RENAME_DIRECTORY,
            module=AuditModule.DIRECTORIES,
            company_id=current_user.company_id,
            entity_name="directory",
            entity_id=str(directory_id),
            old_value=old_values,
            new_value=updates,
            description=f"Updated directory {directory_id}",
            is_success=True,
            user=current_user,
        )

        return directory

    def delete_directory(self, directory_id: int, current_user: User) -> None:
        directory = ensure_directory_access(self.session, current_user, directory_id)

        # Block delete if subdirectories exist
        children = self.session.exec(
            select(Directory).where(Directory.parent_id == directory_id).limit(1)
        ).first()
        if children:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Remove all subdirectories before deleting this directory.",
            )

        # Block delete if any active or archived documents exist
        active_docs = self.session.exec(
            select(Document)
            .where(
                Document.directory_id == directory_id,
                Document.status != DocumentStatus.DELETED,
            )
            .limit(1)
        ).first()
        if active_docs:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Remove or delete all documents in this directory before deleting it.",
            )

        # Hard-delete any soft-deleted (status=deleted) documents so FK constraint
        # is not violated when the directory row is removed from the database.
        soft_deleted_docs = self.session.exec(
            select(Document).where(
                Document.directory_id == directory_id,
                Document.status == DocumentStatus.DELETED,
            )
        ).all()
        for doc in soft_deleted_docs:
            self.session.delete(doc)

        self.session.flush()  # remove orphaned docs before deleting directory

        dir_name = directory.name
        self.session.delete(directory)
        self.session.commit()

        # Log audit event
        AuditService(self.session).log_event(
            action=AuditAction.DELETE_DIRECTORY,
            module=AuditModule.DIRECTORIES,
            company_id=current_user.company_id,
            entity_name="directory",
            entity_id=str(directory_id),
            old_value={"name": dir_name},
            description=f"Deleted directory '{dir_name}'",
            is_success=True,
            user=current_user,
        )

    def move_directory(
        self,
        directory_id: int,
        new_parent_id: Optional[int],
        current_user: User,
    ) -> Directory:
        """
        Move a directory to a new parent (or root if new_parent_id is None).
        Validates access, prevents cycles, handles cross-category moves.
        """
        # Block SuperAdmin mutations
        from users.models import RoleName

        if any(r.name == RoleName.SUPERADMIN for r in current_user.roles):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Super Admin cannot modify directories",
            )

        # Source directory - requires direct write access
        directory = ensure_directory_access(self.session, current_user, directory_id)

        # Validate destination
        old_parent_id = directory.parent_id
        old_category_id = directory.category_id

        if new_parent_id is not None:
            # Moving under a new parent
            new_parent = ensure_directory_access(
                self.session, current_user, new_parent_id
            )
            new_category_id = new_parent.category_id

            # Prevent cycle: check if new_parent is a descendant of directory
            current = new_parent_id
            seen = set()
            while current is not None and current not in seen:
                if current == directory_id:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Cannot move a directory into its own subtree",
                    )
                seen.add(current)
                parent = self.session.get(Directory, current)
                current = parent.parent_id if parent else None

            # Check for sibling name conflict
            sibling = self.session.exec(
                select(Directory).where(
                    Directory.name == directory.name,
                    Directory.category_id == new_category_id,
                    Directory.parent_id == new_parent_id,
                    Directory.id != directory_id,
                )
            ).first()
            if sibling:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"A directory named '{directory.name}' already exists in the destination",
                )
        else:
            # Moving to root of current category
            new_category_id = directory.category_id
            ensure_category_access(self.session, current_user, new_category_id)

            # Check for sibling name conflict at root level
            sibling = self.session.exec(
                select(Directory).where(
                    Directory.name == directory.name,
                    Directory.category_id == new_category_id,
                    Directory.parent_id == None,  # noqa: E711
                    Directory.id != directory_id,
                )
            ).first()
            if sibling:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"A directory named '{directory.name}' already exists at the root level",
                )

        # Cross-category move: update category_id for directory and all descendants
        if new_category_id != old_category_id:
            # Get all descendants
            all_dirs = list(
                self.session.exec(
                    select(Directory).where(Directory.category_id == old_category_id)
                ).all()
            )
            children_of = {}
            for d in all_dirs:
                children_of.setdefault(d.parent_id, []).append(d.id)

            # Collect all IDs in subtree
            subtree_ids = [directory_id]
            stack = [directory_id]
            while stack:
                current = stack.pop()
                for child_id in children_of.get(current, []):
                    subtree_ids.append(child_id)
                    stack.append(child_id)

            # Update category_id for all directories in subtree
            for sub_id in subtree_ids:
                sub_dir = self.session.get(Directory, sub_id)
                if sub_dir:
                    sub_dir.category_id = new_category_id
                    sub_dir.updated_at = datetime.utcnow()
                    self.session.add(sub_dir)

        # Perform the move
        directory.parent_id = new_parent_id
        directory.updated_at = datetime.utcnow()
        self.session.add(directory)
        self.session.commit()
        self.session.refresh(directory)

        # Log audit event
        AuditService(self.session).log_event(
            action=AuditAction.MOVE_DIRECTORY,
            module=AuditModule.DIRECTORIES,
            company_id=current_user.company_id,
            entity_name="directory",
            entity_id=str(directory_id),
            old_value={"parent_id": old_parent_id, "category_id": old_category_id},
            new_value={"parent_id": new_parent_id, "category_id": new_category_id},
            description=f"Moved directory '{directory.name}'",
            is_success=True,
            user=current_user,
        )

        return directory

    def download_directory_zip(self, directory_id: int, current_user: User):
        """
        Create ZIP archive of directory contents and return (buffer, filename, file_count, total_bytes).

        Raises:
            HTTPException 404: No downloadable documents
            HTTPException 403: No content access (navigation-only)
        """
        from collections import defaultdict
        import io
        import zipfile
        from pathlib import Path

        from core.access import (
            ensure_directory_read_access,
            has_directory_content_access,
            get_effective_directory_ids,
        )
        from documents.models import Document, DocumentStatus, DocumentUserLevelLink
        from documents.utils import resolve_storage_path

        # 1. Validate directory access with CONTENT access (not navigation-only)
        directory = ensure_directory_read_access(self.session, current_user, directory_id)
        if not has_directory_content_access(self.session, current_user, directory):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No downloadable documents in this directory")

        # 2. Get all descendant directory IDs (subtree)
        category_id = directory.category_id
        all_dirs = self.session.exec(
            select(Directory).where(Directory.category_id == category_id)
        ).all()
        children_of = defaultdict(list)
        for d in all_dirs:
            children_of[d.parent_id].append(d.id)

        # Collect subtree directory IDs
        subtree_ids = [directory_id]
        stack = [directory_id]
        while stack:
            curr = stack.pop()
            for child_id in children_of.get(curr, []):
                subtree_ids.append(child_id)
                stack.append(child_id)

        # 3. Get accessible documents in subtree (ACTIVE + ARCHIVED)
        # Admin users have access to all directories in their company
        if current_user.is_admin():
            accessible_subtree_ids = subtree_ids
        else:
            effective_dir_ids = get_effective_directory_ids(self.session, current_user, category_id)
            accessible_subtree_ids = [d for d in subtree_ids if d in effective_dir_ids]

        if not accessible_subtree_ids:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No downloadable documents in this directory")

        # Query documents with User Level filtering
        query = (
            select(Document)
            .join(Directory, Document.directory_id == Directory.id)
            .where(
                Document.directory_id.in_(accessible_subtree_ids),
                Document.status.in_([DocumentStatus.ACTIVE, DocumentStatus.ARCHIVED]),
            )
        )

        # User Level visibility
        if not current_user.is_admin():
            permitted_doc_ids = [
                link.document_id
                for link in self.session.exec(
                    select(DocumentUserLevelLink).where(
                        DocumentUserLevelLink.user_level_id == current_user.user_level_id
                    )
                ).all()
            ]
            query = query.where(Document.id.in_(permitted_doc_ids))

        documents = self.session.exec(query).all()
        if not documents:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No downloadable documents in this directory")

        # 4. Build directory path mapping for ZIP structure
        dir_id_to_obj = {d.id: d for d in all_dirs}

        def build_path(directory_obj, root_id):
            parts = []
            curr = directory_obj
            while curr and curr.id != root_id:
                parts.append(curr.name)
                curr = dir_id_to_obj.get(curr.parent_id) if curr.parent_id else None
            parts.reverse()
            return Path(*parts) if parts else Path(".")

        # 5. Create ZIP in memory using BytesIO (streaming pattern)
        buffer = io.BytesIO()
        file_count = 0
        total_bytes = 0

        company = directory.category.company

        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for doc in documents:
                try:
                    # Resolve absolute path safely
                    abs_path = resolve_storage_path(doc.storage_path, company)

                    # Compute relative path in archive: dir_tree/file.ext
                    dir_path = build_path(doc.directory, directory_id)
                    archive_path = dir_path / doc.file_name

                    # Write to ZIP (streams in chunks)
                    zf.write(abs_path, archive_path.as_posix())
                    file_count += 1
                    total_bytes += doc.file_size
                except HTTPException:
                    # Skip files that can't be resolved (should not happen with valid docs)
                    continue

        buffer.seek(0)
        filename = f"{directory.name}.zip"
        return buffer, filename, file_count, total_bytes

    # ════════════════════════════════════════════════════════════════════════
    # Share Link Service Methods
    # ════════════════════════════════════════════════════════════════════════

    def create_share_link(
        self,
        directory_id: int,
        current_user: User,
        expires_at: Optional[datetime] = None,
        max_downloads: Optional[int] = None,
        password: Optional[str] = None,
        label: Optional[str] = None,
        allowed_actions: Optional[List[ShareLinkAction]] = None,
    ) -> "ShareLinkReadWithToken":
        """
        Create a new secure share link for a directory.

        Requires CREATE permission on the directory.
        Token is 43-char URL-safe string generated via secrets.token_urlsafe(32).
        Password is bcrypt-hashed (cost 12).

        Returns ShareLinkReadWithToken with full token on creation only.
        """

        from directories.models import ShareLinkReadWithToken

        # Block SuperAdmin mutations (company-scoped operation)
        if any(r.name == RoleName.SUPERADMIN for r in current_user.roles):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Super Admin cannot create share links",
            )

        # Creation is a content operation; navigation-only ancestor access is
        # intentionally insufficient.
        directory = ensure_directory_access(self.session, current_user, directory_id)

        # Hash password if provided
        password_hash = None
        if password:
            import bcrypt
            password_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")

        # Generate secure 43-char URL-safe token
        token = secrets.token_urlsafe(32)  # 43 chars

        # Set default allowed actions if not provided
        if allowed_actions is None:
            allowed_actions = [
                ShareLinkAction.VIEW,
                ShareLinkAction.DOWNLOAD,
                ShareLinkAction.DOWNLOAD_ZIP,
            ]

        # Create the share link
        share_link = ShareLink(
            directory_id=directory_id,
            company_id=directory.category.company_id,
            created_by=current_user.id,
            token=token,
            password_hash=password_hash,
            expires_at=expires_at,
            max_downloads=max_downloads,
            label=label,
            allowed_actions=allowed_actions,
        )

        self.session.add(share_link)
        self.session.commit()
        self.session.refresh(share_link)

        # Log audit event
        AuditService(self.session).log_event(
            action=AuditAction.CREATE_SHARE_LINK,
            module=AuditModule.DIRECTORIES,
            company_id=current_user.company_id,
            entity_name="share_link",
            entity_id=str(share_link.id),
            new_value={
                "token_preview": token[-8:],
                "directory_id": directory_id,
                "expires_at": str(expires_at) if expires_at else None,
                "max_downloads": max_downloads,
                "label": label,
            },
            description=f"Created share link for directory '{directory.name}'",
            is_success=True,
        )

        # Return response model with full token (only on creation)
        return ShareLinkReadWithToken(
            id=share_link.id,
            directory_id=share_link.directory_id,
            company_id=share_link.company_id,
            created_by=share_link.created_by,
            token_preview=token[-8:] if token else "",
            expires_at=share_link.expires_at,
            max_downloads=share_link.max_downloads,
            download_count=share_link.download_count,
            is_active=share_link.is_active,
            label=share_link.label,
            allowed_actions=share_link.allowed_actions if hasattr(share_link, "allowed_actions") else [
                ShareLinkAction.VIEW,
                ShareLinkAction.DOWNLOAD,
                ShareLinkAction.DOWNLOAD_ZIP,
            ],
            created_at=share_link.created_at,
            updated_at=share_link.updated_at,
            token=token,
        )

    def list_share_links(
        self,
        directory_id: int,
        current_user: User,
    ) -> List[ShareLinkRead]:
        """
        List share links for a directory.

        Requires VIEW permission on the directory.
        Returns links with token masked (last 8 chars only).
        """
        # Verify directory access - user must have VIEW permission
        directory = ensure_directory_read_access(self.session, current_user, directory_id)

        links = self.session.exec(
            select(ShareLink).where(ShareLink.directory_id == directory_id).order_by(ShareLink.created_at.desc())
        ).all()

        return [
            ShareLinkRead(
                id=link.id,
                directory_id=link.directory_id,
                company_id=link.company_id,
                created_by=link.created_by,
                token_preview=link.token[-8:] if link.token else "",
                expires_at=link.expires_at,
                max_downloads=link.max_downloads,
                download_count=link.download_count,
                is_active=link.is_active,
                label=link.label,
                allowed_actions=link.allowed_actions if hasattr(link, "allowed_actions") else [
                    ShareLinkAction.VIEW,
                    ShareLinkAction.DOWNLOAD,
                    ShareLinkAction.DOWNLOAD_ZIP,
                ],
                created_at=link.created_at,
                updated_at=link.updated_at,
            )
            for link in links
        ]

    def get_share_link(
        self,
        share_link_id: int,
        current_user: User,
        password: Optional[str] = None,
    ) -> Optional[ShareLink]:
        """
        Get a share link by ID with optional password verification.

        Used for public access endpoints.
        """
        link = self.session.get(ShareLink, share_link_id)
        if not link or not link.is_active:
            return None

        # Check expiry
        if link.expires_at and link.expires_at < datetime.utcnow():
            return None

        # Verify password if link has one
        if link.password_hash and password:
            import bcrypt
            if not bcrypt.checkpw(password.encode("utf-8"), link.password_hash.encode("utf-8")):
                return None
        elif link.password_hash and not password:
            return None  # Password required but not provided

        return link

    def update_share_link(
        self,
        share_link_id: int,
        current_user: User,
        expires_at: Optional[datetime] = None,
        max_downloads: Optional[int] = None,
        password: Optional[str] = None,
        label: Optional[str] = None,
        allowed_actions: Optional[List[ShareLinkAction]] = None,
        is_active: Optional[bool] = None,
    ) -> ShareLinkRead:
        """
        Update a share link's settings.

        Requires UPDATE permission on the directory.
        """

        if any(r.name == RoleName.SUPERADMIN for r in current_user.roles):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Super Admin cannot modify share links")

        # Managers may extend an expired link, so do not apply public token
        # validation here.
        link = self.session.get(ShareLink, share_link_id)
        if not link:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Share link not found",
            )

        # Updating a link requires direct access, never navigation-only access.
        directory = ensure_directory_access(self.session, current_user, link.directory_id)

        # Update fields
        if expires_at is not None:
            link.expires_at = expires_at
        if max_downloads is not None:
            link.max_downloads = max_downloads
        if password is not None:
            if password:
                import bcrypt
                link.password_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")
            else:
                link.password_hash = None  # Clear password
        if label is not None:
            link.label = label
        if allowed_actions is not None:
            link.allowed_actions = allowed_actions
        if is_active is not None:
            link.is_active = is_active

        link.updated_at = datetime.utcnow()
        self.session.add(link)
        self.session.commit()
        self.session.refresh(link)

        # Log audit event
        AuditService(self.session).log_event(
            action=AuditAction.UPDATE_SHARE_LINK,
            module=AuditModule.DIRECTORIES,
            company_id=current_user.company_id,
            entity_name="share_link",
            entity_id=str(link.id),
            new_value={
                "is_active": link.is_active,
                "expires_at": str(link.expires_at) if link.expires_at else None,
                "max_downloads": link.max_downloads,
                "label": link.label,
            },
            description=f"{'Revoked' if not link.is_active else 'Updated'} share link for directory '{directory.name}'",
            is_success=True,
        )

        return ShareLinkRead(
            id=link.id,
            directory_id=link.directory_id,
            company_id=link.company_id,
            created_by=link.created_by,
            token_preview=link.token[-8:] if link.token else "",
            expires_at=link.expires_at,
            max_downloads=link.max_downloads,
            download_count=link.download_count,
            is_active=link.is_active,
            label=link.label,
            allowed_actions=link.allowed_actions if hasattr(link, "allowed_actions") else [
                ShareLinkAction.VIEW,
                ShareLinkAction.DOWNLOAD,
                ShareLinkAction.DOWNLOAD_ZIP,
            ],
            created_at=link.created_at,
            updated_at=link.updated_at,
        )

    def revoke_share_link(self, share_link_id: int, current_user: User) -> bool:
        """
        Revoke (deactivate) a share link.

        Requires DELETE permission on the directory.
        Setting is_active=false immediately invalidates the link.
        """
        if any(r.name == RoleName.SUPERADMIN for r in current_user.roles):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Super Admin cannot revoke share links")

        link = self.session.get(ShareLink, share_link_id)
        if not link:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Share link not found",
            )

        # Revocation is a content operation and requires direct access.
        directory = ensure_directory_access(self.session, current_user, link.directory_id)

        # Set to inactive instead of deleting (soft revocation)
        link.is_active = False
        link.updated_at = datetime.utcnow()
        self.session.add(link)
        self.session.commit()

        # Log audit event
        AuditService(self.session).log_event(
            action=AuditAction.REVOKE_SHARE_LINK,
            module=AuditModule.DIRECTORIES,
            company_id=current_user.company_id,
            entity_name="share_link",
            entity_id=str(link.id),
            new_value={"is_active": False},
            description=f"Revoked share link for directory '{directory.name}'",
            is_success=True,
        )

        return True

    def validate_share_link_token(self, token: str) -> Optional[ShareLink]:
        """
        Validate a share link token (public access, no user auth).

        Returns the share link if valid, None otherwise.
        Used by public endpoints /share-links/{token} and /share-links/{token}/download-zip.
        """
        link = self.session.exec(
            select(ShareLink).where(ShareLink.token == token, ShareLink.is_active == True)
        ).first()

        if not link:
            return None

        # Check expiry
        if link.expires_at and link.expires_at < datetime.utcnow():
            return None

        # Increment download counter if this is a download-related validation
        # (callers should handle this after successful access)
        # Note: We don't increment here to avoid double-counting for view-only access

        return link

    def increment_download_counter(self, share_link_id: int) -> bool:
        """Reserve one download slot, returning False when the limit is reached."""
        link = self.session.get(ShareLink, share_link_id)
        if not link or not link.is_active or (
            link.max_downloads is not None and link.download_count >= link.max_downloads
        ):
            return False
        link.download_count += 1
        self.session.add(link)
        self.session.commit()
        return True

    def share_link_documents(self, share_link: ShareLink) -> List[Document]:
        """Return only documents that were visible to the link creator.

        A public URL must never widen the creator's category, directory, or
        user-level visibility.  This is evaluated from the creator's current
        grants so revoking a grant also revokes the shared content.
        """
        directory = self.session.get(Directory, share_link.directory_id)
        creator = self.session.get(User, share_link.created_by)
        if not directory or not creator:
            return []

        all_dirs = self.session.exec(
            select(Directory).where(Directory.category_id == directory.category_id)
        ).all()
        children_of: dict[int | None, list[int]] = {}
        for item in all_dirs:
            children_of.setdefault(item.parent_id, []).append(item.id)
        subtree_ids = {directory.id}
        stack = [directory.id]
        while stack:
            node_id = stack.pop()
            for child_id in children_of.get(node_id, []):
                if child_id not in subtree_ids:
                    subtree_ids.add(child_id)
                    stack.append(child_id)

        if not creator.is_admin():
            subtree_ids &= get_effective_directory_ids(self.session, creator, directory.category_id)
        if not subtree_ids:
            return []

        query = select(Document).where(
            Document.directory_id.in_(subtree_ids),
            Document.status.in_([DocumentStatus.ACTIVE, DocumentStatus.ARCHIVED]),
        )
        if not creator.is_admin():
            visible_document_ids = self.session.exec(
                select(DocumentUserLevelLink.document_id).where(
                    DocumentUserLevelLink.user_level_id == creator.user_level_id
                )
            ).all()
            query = query.where(Document.id.in_(visible_document_ids))
        return list(self.session.exec(query).all())

    def _build_share_link_tree(
        self,
        share_link: ShareLink,
        current_user: User,
    ) -> Tuple[List[ShareLinkTreeNode], int, int]:
        """
        Build the directory tree for a share link access.

        Returns (tree_nodes, total_documents, total_size).
        Respects the link's allowed_actions and user level restrictions.
        """
        from directories.models import Directory
        from documents.models import Document, DocumentStatus

        directory = self.session.get(Directory, share_link.directory_id)
        if not directory:
            return [], 0, 0
        all_docs = self.share_link_documents(share_link)

        # Build tree structure
        # Get all directories in the category
        all_dirs = self.session.exec(
            select(Directory).where(Directory.category_id == directory.category_id)
        ).all()

        # Build parent-child mapping
        children_of: dict = {}
        for d in all_dirs:
            children_of.setdefault(d.parent_id, []).append(d)

        # Recursive function to build tree node
        def build_tree_node(dir_id: int, depth: int = 0) -> Optional[ShareLinkTreeNode]:
            dir_obj = next((d for d in all_dirs if d.id == dir_id), None)
            if not dir_obj:
                return None

            # Get documents in this directory
            dir_docs = [doc for doc in all_docs if doc.directory_id == dir_id]

            # Filter documents based on allowed actions
            node_docs = []
            for doc in dir_docs:
                # Check if document is accessible based on user level
                if current_user and not current_user.is_admin():
                    # Check user level links
                    permitted_ids = self.session.exec(
                        select(DocumentUserLevelLink.document_id).where(
                            DocumentUserLevelLink.user_level_id == current_user.user_level_id
                        )
                    ).all()
                    if doc.id not in permitted_ids:
                        continue  # Skip documents user can't access

                doc_ref = ShareLinkDocumentRef(
                    id=doc.id,
                    title=doc.title,
                    file_name=doc.file_name,
                    file_type=doc.file_type,
                    mime_type=doc.mime_type,
                    file_size=doc.file_size,
                    status=doc.status.value,
                    created_at=doc.created_at,
                )
                node_docs.append(doc_ref)

            # Get children directories
            children = children_of.get(dir_id, [])
            child_nodes = []
            for child in children:
                child_node = build_tree_node(child.id, depth + 1)
                if child_node is not None:
                    child_nodes.append(child_node)

            return ShareLinkTreeNode(
                id=dir_obj.id,
                name=dir_obj.name,
                description=dir_obj.description,
                children=child_nodes,
                documents=node_docs,
            )

        # Build the tree starting from the root directory
        tree_root = build_tree_node(directory.id)
        if tree_root is None:
            return [], 0, 0

        return [tree_root], len(all_docs), sum(doc.file_size for doc in all_docs)

    # ═══════════════════════════════════════════════════════════════════════
    # Share Link Email Methods (Spec 40 Addendum)
    # ═══════════════════════════════════════════════════════════════════════

    def send_share_link_email(
        self,
        share_link_id: int,
        current_user: User,
        recipient_emails: List[str],
        email_message: Optional[str] = None,
        request: Optional[Request] = None,
    ) -> Tuple[bool, int, Optional[str]]:
        """
        Send a share link by email to recipients.

        Returns (success, sent_count, error_message).
        Email delivery failures are logged but do NOT invalidate the share link.
        """
        from datetime import datetime

        from fastapi import Request
        from pydantic import EmailStr, ValidationError
        from notifications.templates import build_share_link_email
        from notifications.service import EmailService

        if any(r.name == RoleName.SUPERADMIN for r in current_user.roles):
            raise HTTPException(
                status_code=403,
                detail="Super Admin cannot send share link emails"
            )

        # Get the share link
        share_link = self.session.get(ShareLink, share_link_id)
        if not share_link or not share_link.is_active:
            raise HTTPException(status_code=404, detail="Share link not found or inactive")

        # Verify directory access
        directory = self.session.get(Directory, share_link.directory_id)
        if not directory:
            raise HTTPException(status_code=404, detail="Share link directory not found")

        # Need CREATE permission on directory
        from core.access import ensure_directory_access
        try:
            ensure_directory_access(self.session, current_user, share_link.directory_id)
        except HTTPException:
            raise HTTPException(
                status_code=403,
                detail="Permission denied: CREATE permission required to email this share link"
            )

        # Validate emails with Pydantic
        from pydantic import TypeAdapter

        email_adapter = TypeAdapter(EmailStr)
        for email in recipient_emails:
            try:
                email_adapter.validate_python(email)
            except ValidationError as e:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid email address: {email}",
                )

        # Rate limiting: 20 emails per hour per user
        from datetime import timedelta
        one_hour_ago = datetime.utcnow() - timedelta(hours=1)
        recent_emails = self.session.exec(
            select(ShareLinkEmailLog)
            .where(
                ShareLinkEmailLog.sent_by == current_user.id,
                ShareLinkEmailLog.sent_at > one_hour_ago,
                ShareLinkEmailLog.success == True
            )
        ).all()

        if len(recent_emails) >= 20:
            raise HTTPException(
                status_code=429,
                detail="Rate limit exceeded: maximum 20 emails per hour. Please try again later."
            )

        # Get company name safely - fetch from database if not loaded
        from company_profile.models import Company
        from core.config import settings
        company_name = settings.APP_NAME
        if current_user.company_id:
            company_obj = self.session.get(Company, current_user.company_id)
            if company_obj:
                company_name = company_obj.short_name

        # Build share URL
        share_url = f"{settings.FRONTEND_URL}/share/{share_link.token}"

        # Build email content
        subject, html_body, text_body = build_share_link_email(
            directory_name=directory.name,
            share_url=share_url,
            sender_name=current_user.full_name,
            sender_company=company_name,
            expires_at=share_link.expires_at,
            max_downloads=share_link.max_downloads,
            is_password_protected=bool(share_link.password_hash),
            email_message=email_message,
        )

        # Send emails
        email_service = EmailService(self.session)
        sent_count = 0
        error_messages = []

        for recipient_email in recipient_emails:
            success = email_service._send_smtp(
                to_email=recipient_email,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
            )

            # Log the delivery attempt
            email_log = ShareLinkEmailLog(
                share_link_id=share_link_id,
                sent_by=current_user.id,
                recipient_email=recipient_email,
                sent_at=datetime.utcnow(),
                success=success,
                message_subject=subject,
                ip_address=request.headers.get("x-forwarded-for") or request.client.host if request and request.client else None,
            )
            self.session.add(email_log)

            if success:
                sent_count += 1
            else:
                error_messages.append(f"Failed to deliver to {recipient_email}")

        # Update share link email tracking
        share_link.email_recipient_count = sent_count
        if sent_count > 0:
            share_link.email_sent_at = datetime.utcnow()
            share_link.email_sent_by = current_user.id

        self.session.commit()

        # Log audit events
        AuditService(self.session).log_event(
            action=AuditAction.EMAIL_SENT,
            module=AuditModule.DIRECTORIES,
            company_id=current_user.company_id,
            entity_name="share_link_email",
            entity_id=str(share_link.id),
            user=current_user,
            description=f"Sent share link email to {sent_count} recipient(s) for link {share_link.token[-8:]}",
            is_success=(sent_count == len(recipient_emails)),
        )

        # If some deliveries failed, log that
        if sent_count < len(recipient_emails):
            AuditService(self.session).log_event(
                action=AuditAction.EMAIL_FAILED,
                module=AuditModule.DIRECTORIES,
                company_id=current_user.company_id,
                entity_name="share_link_email",
                entity_id=str(share_link.id),
                user=current_user,
                description=f"Partial delivery failure: {'; '.join(error_messages)}. Link still valid.",
                is_success=False,
                failure_reason="; ".join(error_messages),
            )

        return sent_count > 0, sent_count, "; ".join(error_messages) if error_messages else None

    def create_share_link_with_email(
        self,
        directory_id: int,
        current_user: User,
        expires_at: Optional[datetime] = None,
        max_downloads: Optional[int] = None,
        password: Optional[str] = None,
        label: Optional[str] = None,
        allowed_actions: Optional[List[ShareLinkAction]] = None,
        recipient_emails: Optional[List[str]] = None,
        email_message: Optional[str] = None,
        send_email: bool = False,
    ) -> Tuple["ShareLinkReadWithToken", bool, int, Optional[str]]:
        """
        Create a share link, optionally sending email immediately.

        Returns (share_link, email_sent, email_sent_count, email_error).
        """
        # Create the share link first
        from directories.models import ShareLinkReadWithToken

        result = self.create_share_link(
            directory_id=directory_id,
            current_user=current_user,
            expires_at=expires_at,
            max_downloads=max_downloads,
            password=password,
            label=label,
            allowed_actions=allowed_actions,
        )

        # Send email if requested
        if send_email and recipient_emails:
            from fastapi import Request

            # Create a mock request object for the sender IP
            class MockRequest:
                client = None
                headers = {}

            request = MockRequest()

            success, sent_count, error = self.send_share_link_email(
                share_link_id=result.id,
                current_user=current_user,
                recipient_emails=recipient_emails,
                email_message=email_message,
                request=request,
            )
            return result, success, sent_count, error

        return result, False, 0, None

    # ──────────────────────────────────────────
    # Helpers
    # ──────────────────────────────────────────
