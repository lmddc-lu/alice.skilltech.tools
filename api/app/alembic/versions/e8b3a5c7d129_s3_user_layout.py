"""s3 user layout

Moves every stored object to the id-based, user-rooted S3 layout:

- {namespace}/users/{user_id}/library/{file_id}{ext}: library files
- {namespace}/users/{user_id}/chatbots/{chatbot_id}/avatar/... and
  .../header-logo/...: chatbot assets

Tracked objects (UploadedFile rows, chatbot avatar/header-logo columns)
are server-side copied to their new key and the rows updated. The old
layouts ({email}/{namespace}/... and instance/branding/...) are then
deleted wholesale: Moodle/NextCloud sync caches are rebuilt by the
worker on the next sync, so they are dropped rather than copied.

Revision ID: e8b3a5c7d129
Revises: d7e5f2c8a914
Create Date: 2026-08-26

"""
import logging

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = 'e8b3a5c7d129'
down_revision = 'd7e5f2c8a914'
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def _file_extension(filename: str) -> str:
    if "." not in filename:
        return ""
    return "." + filename.rsplit(".", 1)[-1].lower()


def _move_object(storage, old_path: str, new_path: str) -> None:
    """Server-side copy old_path to new_path; old objects are deleted
    in the final cleanup pass. A missing source is only warned about:
    the object was already gone before the migration."""
    if not old_path:
        logger.warning("No previous storage path recorded for %s", new_path)
        return
    if not storage.file_exists(old_path):
        logger.warning("Source object missing, skipping copy: %s", old_path)
        return
    if not storage.copy_file(old_path, new_path):
        raise RuntimeError(f"Failed to copy S3 object {old_path} to {new_path}")


def upgrade():
    bind = op.get_bind()

    files = bind.execute(
        sa.text(
            "SELECT uf.id, uf.storage_path, uf.original_filename, ds.owner_id "
            "FROM uploadedfile uf JOIN datasource ds ON uf.datasource_id = ds.id"
        )
    ).fetchall()

    chatbots = bind.execute(
        sa.text(
            "SELECT id, owner_id, avatar_storage_path, header_logo_storage_path "
            "FROM chatbot WHERE avatar_storage_path IS NOT NULL "
            "OR header_logo_storage_path IS NOT NULL"
        )
    ).fetchall()

    if not files and not chatbots:
        # fresh database: nothing stored under the old layout, and no
        # object store may be reachable (tests) - skip S3 work entirely
        return

    from app.core.config import settings
    from app.core.storage import (
        StorageManager,
        get_chatbot_avatar_path,
        get_chatbot_header_logo_path,
        get_library_file_path,
    )

    storage = StorageManager()
    namespace = settings.APP_S3_NAMESPACE
    new_root = f"{namespace}/users/"

    for file_id, storage_path, original_filename, owner_id in files:
        extension = _file_extension(original_filename)
        new_path = get_library_file_path(owner_id, file_id, extension)
        if storage_path == new_path:
            continue
        _move_object(storage, storage_path, new_path)
        bind.execute(
            sa.text(
                "UPDATE uploadedfile SET storage_path = :new_path, "
                "stored_filename = :stored_filename WHERE id = :file_id"
            ),
            {
                "new_path": new_path,
                "stored_filename": f"{file_id}{extension}",
                "file_id": file_id,
            },
        )

    for chatbot_id, owner_id, avatar_path, logo_path in chatbots:
        if avatar_path:
            new_path = get_chatbot_avatar_path(
                owner_id, chatbot_id, avatar_path.rsplit("/", 1)[-1]
            )
            if avatar_path != new_path:
                _move_object(storage, avatar_path, new_path)
                bind.execute(
                    sa.text(
                        "UPDATE chatbot SET avatar_storage_path = :new_path "
                        "WHERE id = :chatbot_id"
                    ),
                    {"new_path": new_path, "chatbot_id": chatbot_id},
                )
        if logo_path:
            new_path = get_chatbot_header_logo_path(
                owner_id, chatbot_id, logo_path.rsplit("/", 1)[-1]
            )
            if logo_path != new_path:
                _move_object(storage, logo_path, new_path)
                bind.execute(
                    sa.text(
                        "UPDATE chatbot SET header_logo_storage_path = :new_path "
                        "WHERE id = :chatbot_id"
                    ),
                    {"new_path": new_path, "chatbot_id": chatbot_id},
                )

    # drop every old-layout object: {email}/{namespace}/... (second path
    # segment is the namespace) and instance/branding/... Sync caches
    # under the old prefixes are rebuilt by the worker on the next sync.
    deleted = 0
    for object_name in storage.list_files(prefix="", recursive=True):
        if object_name.startswith(new_root):
            continue
        parts = object_name.split("/")
        is_old_user_layout = len(parts) > 2 and parts[1] == namespace
        is_old_branding = object_name.startswith("instance/branding/")
        if is_old_user_layout or is_old_branding:
            if not storage.delete_file(object_name):
                raise RuntimeError(
                    f"Failed to delete old-layout S3 object {object_name}"
                )
            deleted += 1
    logger.info("Deleted %d old-layout S3 objects", deleted)


def downgrade():
    # the S3 object moves and old-prefix cleanup are not reversible
    pass
