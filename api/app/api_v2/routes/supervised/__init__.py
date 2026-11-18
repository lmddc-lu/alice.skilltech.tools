"""Supervised sessions: teacher-supervised classroom runs of a chatbot.

Importing the sub-modules attaches their routes to the shared router.
"""

import app.api_v2.routes.supervised.events
import app.api_v2.routes.supervised.rooms_student
import app.api_v2.routes.supervised.rooms_teacher
import app.api_v2.routes.supervised.sessions  # noqa: F401
from app.api_v2.routes.supervised.router import router

__all__ = ["router"]
