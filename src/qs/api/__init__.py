"""The HTTP API: a bluesky-httpserver-compatible FastAPI application (``cmp:http-api``).

Thin by design: every route translates HTTP into calls on the services it receives through
:class:`qs.api.deps.Services`, and formats the answer the way bluesky-httpserver does
(``{"success": bool, "msg": str, ...}``), so finch and bluesky-adaptive work unchanged.

Contract
--------
Accepts: a ``Services`` bundle of the other boxes; HTTP requests and websocket connections under
    ``/api`` (``ifc:http-api``, ``ifc:monitor-ws``) carrying a credential as
    ``Authorization: Apikey|Bearer <key>``, ``?api_key=`` or ``?access_token=``.
Returns: a FastAPI app whose replies have bluesky-httpserver's shape (``{"success", "msg", ...}``,
    failures with a ``code`` from qs.errors); the status document; console text; event streams.
Raises: ``AuthenticationError`` from an ``Authenticator`` (answered as HTTP 401); ``ValueError``
    from ``SingleKeyAuthenticator`` built with neither a key nor anonymous access. Errors of the
    services are answered as ``success: false``, never raised to the caller.
Emits: ``console_output`` on the ``EventBus`` for each line printed while ``ConsoleCapture`` is
    installed, and ``log_message`` for each log record while ``LogStream`` is installed; websocket
    messages to connected clients (``/api/info/ws`` carries ``status``, ``device_progress`` and
    ``log_message``). ``/api/re/runs`` lists the engine's ``run_list`` (``active``: all runs of the
    current plan), and ``/api/re/metadata`` returns ``RE.md`` filtered by
    ``engine.permitted_re_metadata_keys``, under ``re_metadata`` and ``metadata``.
    ``/api/qs/readings/ws`` is read-only: a client sends ``{"subscribe": name}`` or
    ``{"unsubscribe": name}`` (``name`` a registry path) and gets ``{"subscribed", "units"}``, then
    ``{"readings": {name: reading}}`` with the latest reading of each name at most every 0.1 s;
    anything else is refused with ``{"error"}``. ``GET /api/qs/readings/units?name=`` gives one
    reading's units. Arrays arrive as lists. ``POST /api/qs/actions/set_value`` ``{name, value,
    wait}`` runs the built-in plan ``qs_set_value`` (qs.plans) once through
    ``Sequencer.execute_now``: refused unless nothing runs, recorded in the history.
    ``POST /api/qs/actions/stop_device`` ``{name}`` stops a device at any time
    (``EngineHost.stop_device``). ``POST /api/queue/item/execute`` follows the same execute path.

``create_app(services, allow_origins, smoke_page) -> FastAPI``  The HTTP and websocket API over
    ``services``, with CORS for ``allow_origins`` and, if ``smoke_page``, the smoke page.
``Services(host, registry, queue, sequencer, events, authenticator, status, console, broadcaster,
devices, device_max_depth, config, shutdown_callback, log_stream)``  What the routes call: the engine
    host, registry, queue service, sequencer, event bus, authenticator, status reporter, console
    capture, broadcaster, device definitions (optional), how deep devices are described, the
    redacted config shown by ``/api/config/get``, what ``/api/manager/stop`` calls, and the
    ``LogStream`` when one is installed.
``Authenticator``  The protocol that turns a credential into a principal.
    ``.mode -> str``  The mode reported by ``/api/config/get`` and logs.
    ``.authenticate(credential) -> Principal``  The principal; AuthenticationError if refused.
``SingleKeyAuthenticator(api_key, allow_anonymous, generated)``  One shared API key; with
    ``allow_anonymous`` everyone is the anonymous principal. ``generated`` records that qs made the
    key. ValueError if neither a key nor anonymous access is given.
    Implements ``Authenticator``
    ``.api_key -> str``  The key (empty when anonymous).
    ``.from_environment(environ) -> SingleKeyAuthenticator``  Classmethod: from
        ``QSERVER_HTTP_SERVER_SINGLE_USER_API_KEY`` and ``..._ALLOW_ANONYMOUS_ACCESS``; generates a
        key when neither is set.
``Credential(scheme, value)``  What a request presented: ``scheme`` is ``apikey``, ``bearer``,
    ``query``, ``message`` or ``""``. Frozen.
    ``.none() -> Credential``  Classmethod: no credential.
    ``.from_headers_and_query(headers, query) -> Credential``  Classmethod: read the
        ``Authorization`` header, else ``api_key`` or ``access_token`` in the query.
``Principal(name, user_group, scopes, identities)``  Who a request is; all scopes by default.
    Frozen.
    ``.is_anonymous -> bool``  Whether it is the anonymous principal.
``AuthenticationError``  A refused credential; ``status_code`` (default 401) is the HTTP status.
``StatusReporter(host, queue, sequencer, registry, stall_after, clock)``  Builds the status
    document. Keyword-only arguments. ``stall_after`` is the seconds without a new event before a
    running plan is reported stalled; ``clock`` is injectable for tests.
    ``.bump_registry() -> None``  Note that plans or devices changed (a new ``registry_uid``).
    ``.registry_uid -> str``  Changes whenever plans or devices change.
    ``.manager_state() -> str``  ``paused``, ``executing_queue`` or ``idle``.
    ``.running_item() -> dict[str, Any]``  The running item as an httpserver item dict, or ``{}``.
    ``.snapshot() -> dict[str, Any]``  The full bluesky-queueserver ``status`` document plus a
        ``qs`` section (engine state, last error, subscribers, experiment, database health, held
        history, progress and stall); answers from the last counts it
        had when the database is down.
``ConsoleCapture(events, max_messages)``  Copies everything printed to stdout and stderr, line by
    line, into the last ``max_messages`` messages ``{"time", "msg"}``.
    ``.install() -> None``  Start copying stdout and stderr (they still print).
    ``.uninstall() -> None``  Stop copying; restores the original streams.
    ``.feed(text) -> None``  Add text as if printed; complete lines become messages.
    ``.uid -> str``  Changes whenever a message is added.
    ``.text(nlines) -> str``  The last ``nlines`` messages as one string.
    ``.messages() -> list[dict[str, Any]]``  Every kept message.
``LogStream(events)``  A ``logging.Handler`` that puts each record reaching the root logger on the
    bus as ``log_message`` ``{name, level, levelno, message, time, module, lineno}``, credentials
    masked (bluesky-queueserver c0366e5, c6e1754). Records of the HTTP/websocket transport
    (uvicorn, websockets, starlette, fastapi, httpx, httpcore, asyncio) are skipped, and a record
    logged while one is being streamed on the same thread is dropped, so streaming cannot feed
    itself.
    ``.install() -> None``  Attach to the root logger; logger levels are not changed.
    ``.uninstall() -> None``  Detach.
    ``.filter(record) -> bool``  False for the transport's records; masks credentials otherwise.
    ``.emit(record) -> None``  Publish the record; never raises into the caller.
``EventBroadcaster(events, max_queue)``  Bridges the thread-side ``EventBus`` to asyncio clients.
    ``.subscribe(predicate) -> AsyncIterator[asyncio.Queue[EngineEvent]]``  Async context manager:
        a queue receiving each event that passes ``predicate``, until exit. When ``max_queue`` is
        full the oldest event is dropped.
"""

from qs.api.app import create_app
from qs.api.auth import AuthenticationError, Authenticator, Credential, Principal, SingleKeyAuthenticator
from qs.api.console import ConsoleCapture
from qs.api.deps import Services
from qs.api.logstream import LogStream
from qs.api.status import StatusReporter
from qs.api.streams import EventBroadcaster

__all__ = [
    "AuthenticationError",
    "Authenticator",
    "ConsoleCapture",
    "Credential",
    "EventBroadcaster",
    "LogStream",
    "Principal",
    "Services",
    "SingleKeyAuthenticator",
    "StatusReporter",
    "create_app",
]
