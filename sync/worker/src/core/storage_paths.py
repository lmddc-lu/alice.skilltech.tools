"""S3 path helpers shared by the worker and source adapters.

Single source of truth for user data layout in the object store,
mirroring app.core.storage in the API:

- {namespace}/users/{user_id}/library/{file_id}{ext}: library files
- {namespace}/users/{user_id}/connections/{datasource_id}/...: sync caches
- {namespace}/users/{user_id}/connections/{datasource_id}/urls/{url_id}/...:
  markdown and manifest of one library web page

The worker only ever writes sync caches, so only the connection paths are
built here; library file paths always arrive resolved in the message.
"""

from __future__ import annotations

APP_NAMESPACE = "alice"


def get_user_base_path(owner_id: str) -> str:
    return f"{APP_NAMESPACE}/users/{owner_id}"


def get_connection_path(owner_id: str, datasource_id: str) -> str:
    return f"{get_user_base_path(owner_id)}/connections/{datasource_id}"


def get_datasource_path(user_email: str, datasource_id: str) -> str:
    return f"{get_user_base_path(user_email)}/datasources/{datasource_id}"


def get_datasource_uploads_path(user_email: str, datasource_id: str) -> str:
    return f"{get_datasource_path(user_email, datasource_id)}/uploads"


def get_knowledgebase_path(user_email: str, knowledgebase_id: str) -> str:
    return f"{get_user_base_path(user_email)}/knowledgebases/{knowledgebase_id}"
