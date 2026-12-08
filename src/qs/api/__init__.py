"""The HTTP API: a bluesky-httpserver-compatible FastAPI application (``cmp:http-api``).

Thin by design: every route translates HTTP into calls on the services it receives through
:class:`qs.api.deps.Services`, and formats the answer the way bluesky-httpserver does
(``{"success": bool, "msg": str, ...}``), so finch and bluesky-adaptive work unchanged.
"""

from qs.api.app import create_app
from qs.api.auth import Authenticator, SingleKeyAuthenticator
from qs.api.console import ConsoleCapture
from qs.api.deps import Services
from qs.api.status import StatusReporter
from qs.api.streams import EventBroadcaster

__all__ = [
    "Authenticator",
    "ConsoleCapture",
    "EventBroadcaster",
    "Services",
    "SingleKeyAuthenticator",
    "StatusReporter",
    "create_app",
]
