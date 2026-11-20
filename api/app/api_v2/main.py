from fastapi import APIRouter

# Imported for their side effects: the route modules attach their routes to
# their package router, and workers registers the broker subscribers.
import app.api_v2.routes.chatbots.archive
import app.api_v2.routes.chatbots.avatar
import app.api_v2.routes.chatbots.branding
import app.api_v2.routes.chatbots.chat
import app.api_v2.routes.chatbots.creation
import app.api_v2.routes.chatbots.files
import app.api_v2.routes.chatbots.jobs
import app.api_v2.routes.chatbots.lifecycle
import app.api_v2.routes.chatbots.listing
import app.api_v2.routes.chatbots.moodle
import app.api_v2.routes.chatbots.ordering
import app.api_v2.routes.chatbots.sources
import app.api_v2.routes.library.files
import app.api_v2.routes.library.moodle
import app.api_v2.routes.library.urls
import app.api_v2.routes.workers  # noqa: F401
from app.api_v2.routes import monitoring, moodle, oauth, utils
from app.api_v2.routes.admin import router as admin_router
from app.api_v2.routes.chatbots.router import router as chatbots_router
from app.api_v2.routes.library.router import router as library_router
from app.api_v2.routes.supervised import router as supervised_router

api_v2_router = APIRouter()
api_v2_router.include_router(chatbots_router)
api_v2_router.include_router(library_router)
api_v2_router.include_router(supervised_router)
api_v2_router.include_router(moodle.router)
api_v2_router.include_router(utils.router)
api_v2_router.include_router(oauth.router)
api_v2_router.include_router(monitoring.router)
api_v2_router.include_router(admin_router)
