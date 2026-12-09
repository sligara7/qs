"""The Engine Host: the reliability core.

Owns the dedicated engine thread and the single RunEngine (adopted from the profile source
or created). Everything else in the service talks to it through
:class:`qs.engine.host.EngineHost` (the command side) and :class:`qs.engine.events.EventBus`
(the event side). This package imports neither FastAPI nor SQLAlchemy, by design.

Contract
--------
Accepts: a profile source (qs.sources) to load; plan factories (zero-argument callables returning a
    plan generator) with an item uid and start-document metadata; pause, resume, abort, stop and
    halt requests; functions and coroutines to run on the engine's thread or event loop.
Returns: a ``Future[PlanOutcome]`` per plan; the engine's state; read-only views of the RunEngine
    (``RE.md``, open runs, per-stream event counts, subscribed callbacks); live readings and units
    of devices, read without writing.
Raises: ``EngineHostError`` for misuse: no engine yet, the wrong state for the request, or a host
    that is not running. Errors from functions run on the engine thread come back through their
    future or ``call``; a failing plan never raises, it becomes a ``PlanOutcome``.
Emits: ``EngineEvent``s on the ``EventBus``: ``state`` (host state), ``re_state`` (bluesky's),
    ``source_loaded`` (with device and plan counts, whether the engine was adopted),
    ``plan_started`` and ``plan_finished`` (with the outcome), and ``device_progress`` while a plan
    waits on devices (when progress is enabled). ``EventKind`` also names the kinds other boxes emit
    on the same bus: ``queue_state``, ``item_started``, ``item_finished`` (qs.sequencer),
    ``console_output`` and ``log_message`` (qs.api).

``EngineHost(events, engine_factory, progress_enabled, progress_min_update_period, thread_name)``
    One engine thread and one RunEngine. Keyword-only arguments. ``engine_factory`` builds the
    RunEngine when the profile made none (default: ``RunEngine({})``).
    ``.start() -> None``  Start the engine thread; EngineHostError if already started.
    ``.shutdown(timeout) -> None``  Stop taking commands and join the thread (up to ``timeout``);
        a running plan is not aborted. State becomes ``closed``.
    ``.engine_thread -> threading.Thread | None``  The engine thread, once started.
    ``.on_engine_thread() -> bool``  Whether the caller is on the engine thread.
    ``.state -> EngineState``  The host's state.
    ``.engine -> RunEngine | None``  The RunEngine, once a source is loaded.
    ``.engine_adopted -> bool``  Whether that RunEngine came from the profile.
    ``.load_result -> LoadResult | None``  What the loaded source produced.
    ``.current_item_uid -> str | None``  The uid of the plan running now.
    ``.last_outcome -> PlanOutcome | None``  The outcome of the last plan.
    ``.last_error -> str | None``  What made the last plan fail, or None after a success.
    ``.experiment_metadata() -> dict[str, Any]``  The sync-experiment keys (``data_session``,
        ``cycle``, ``proposal``, ``username``, ``start_datetime``) present in ``RE.md``, as plain
        JSON values. Read off the engine thread; a failure to read comes back as ``{"error": ...}``.
    ``.engine_metadata() -> dict[str, Any]``  All of ``RE.md`` as plain JSON, nested values kept
        (a value JSON cannot carry becomes its ``str``); a failure to read comes back as
        ``{"error": ...}``.
    ``.open_runs() -> list[dict[str, Any]]``  ``{"uid", "is_open", "scan_id", "plan_name"}`` per
        open run; ``plan_name`` is the start document's, as text, and absent when it has none.
    ``.run_list() -> list[dict[str, Any]]``  Every run the current (or last) plan opened, open or
        closed, in the order opened, entries as ``open_runs`` with ``is_open`` set. Each run is
        noted when its ``open_run`` returns (the plan is wrapped with bluesky's
        ``plan_mutator``); nothing subscribes to documents.
    ``.closed_runs() -> list[dict[str, Any]]``  The closed entries of ``run_list``.
    ``.collected_events() -> dict[str, Any]``  Events collected so far per stream of each open
        run, and their ``total``; read without subscribing to documents.
    ``.subscribers() -> dict[str, list[str]]``  The names of the RunEngine's callbacks, per
        document type.
    ``.re_state -> str | None``  bluesky's state string, or None before an engine exists.
    ``.submit(fn) -> Future[Any]``  Run ``fn`` on the engine thread; EngineHostError if the host
        is not running.
    ``.call(fn, timeout) -> Any``  ``submit`` and wait for the result, raising what ``fn`` raised.
    ``.run_on_engine_loop(coro, timeout) -> Any``  Run ``coro`` on the RunEngine's event loop
        from any thread and return its result; EngineHostError if that loop is not running.
    ``.load_source(source, timeout) -> LoadResult``  Load ``source`` on the engine thread and use
        the RunEngine it made, or build one; raises what the source raised. First sets
        ``_QSERVER_RE_WORKER_ACTIVE=1`` and ``_QSERVER_RUNNING_IPYTHON_KERNEL=0``, so a profile's
        ``is_re_worker_active()`` answers as under bluesky-queueserver's worker, and puts
        matplotlib on ``agg`` (no interactive backend works off the main thread).
    ``.run_plan(plan_factory, item_uid, metadata) -> Future[PlanOutcome]``  Run one plan on the
        engine thread (the generator is made there; ``metadata`` goes to the RunEngine for the
        start document). EngineHostError unless the engine exists and is idle. The future resolves
        when the plan is over, however it ended; a pause keeps it pending.
    ``.subscribe_reading(obj, callback) -> Callable[[], None]``  Call ``callback`` with each new
        reading of ``obj`` (its own reading: ``value``, ``timestamp`` ...), the current one first;
        returns the function that stops it. Only an object that publishes readings can be watched:
        bluesky's ``subscribe_reading`` (bluesky >= 1.16) or an ophyd-async object's older
        ``subscribe``; anything else (sync ophyd) raises EngineHostError, as does having no
        engine. The subscription is made on the RunEngine's loop and ``callback`` runs there, so it
        must only hand the reading on. Nothing is written to ``obj``.
    ``.stop_device(obj) -> None``  Call ``obj.stop(success=True)`` on the RunEngine's loop, as the
        RunEngine does when it pauses; allowed whether or not a plan runs, and logged as a warning.
        EngineHostError if there is no engine or ``obj`` has no ``stop``; raises what ``stop`` raises.
    ``.fetch_units(obj) -> str | None``  The units ``obj``'s own reading is described with, read
        on the RunEngine's loop; None when there are none or describing fails (never raises).
    ``.request_pause(defer) -> None``  Ask the RunEngine to pause, now or (``defer``) at the next
        checkpoint. EngineHostError if no engine.
    ``.resume() -> None``  Resume a paused plan and return at once; EngineHostError unless paused.
    ``.abort(reason) -> None``  Abort a running or paused plan; EngineHostError otherwise.
    ``.stop() -> None``  Stop a running or paused plan (exit status ``stop``); as ``abort``.
    ``.halt() -> None``  Halt a running or paused plan, without cleanup; as ``abort``.
``EngineHostError``  Host misuse, as above (a ``RuntimeError``).
``EngineState``  ``starting``, ``no_engine`` (thread up, nothing loaded), ``idle``, ``running``,
    ``paused``, ``closed`` (a ``StrEnum``).
``PlanOutcome(item_uid, exit_status, run_uids, reason, exception, traceback, plan_result, extra,
root_cause, where)``  How one plan ended: ``exit_status`` is ``success``, ``fail``, ``abort``,
    ``stop`` or ``halt``; ``root_cause`` is the innermost exception and ``where`` the profile frame
    (qs.diagnostics). Frozen.
    ``.succeeded -> bool``  Whether ``exit_status`` is ``success``.
``EngineThreadHost``  The protocol of the two ``EngineHost`` methods Device Definitions need, so
    they can be given a fake.
    ``.call(fn, timeout) -> Any``  As ``EngineHost.call``.
    ``.run_on_engine_loop(coro, timeout) -> Any``  As ``EngineHost.run_on_engine_loop``.
``EventBus()``  Thread-safe fan-out of events; a subscriber that raises is logged and the others
    still get the event.
    ``.subscribe(callback) -> Callable[[], None]``  Add ``callback(event)``; returns the function
        that removes it.
    ``.publish(event) -> None``  Deliver ``event`` to every subscriber, on the caller's thread.
    ``.emit(kind, payload) -> None``  Publish ``EngineEvent(kind, payload)``; ``payload`` is keyword
        arguments.
``EngineEvent(kind, payload, time)``  One event: its kind, a payload mapping, and when. Frozen.
``EventKind``  The one vocabulary of event kinds (a ``StrEnum``); see Emits.
``STATUS_CHANGE_KINDS``  The kinds after which the status document has changed: ``state``,
    ``re_state``, ``queue_state``, ``plan_started``, ``plan_finished``, ``item_started``,
    ``item_finished``.
"""

from qs.engine.events import STATUS_CHANGE_KINDS, EngineEvent, EventBus, EventKind
from qs.engine.host import EngineHost, EngineHostError, EngineState, PlanOutcome
from qs.engine.protocol import EngineThreadHost

__all__ = [
    "STATUS_CHANGE_KINDS",
    "EngineEvent",
    "EngineHost",
    "EngineHostError",
    "EngineState",
    "EngineThreadHost",
    "EventBus",
    "EventKind",
    "PlanOutcome",
]
