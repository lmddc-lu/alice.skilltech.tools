"""Admin panel: index migration, the error timeline and reindex schedules.

Importing the sub-modules attaches their routes to the shared router.
"""

import app.api_v2.routes.admin.errors
import app.api_v2.routes.admin.index_migration
import app.api_v2.routes.admin.schedules  # noqa: F401
from app.api_v2.routes.admin.router import router

__all__ = ["router"]
