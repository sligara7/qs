"""ver:engine-thread-affinity and ver:device-progress-stream (engine side).

Loads a minimal IPython-style profile that creates its own RunEngine on the engine thread,
adopts it, and drives plans through it from that thread while control arrives from the
test (main) thread. Every subscribed callback must receive every document, only one
RunEngine may exist, and no thread-affinity or event-loop errors may occur.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from qs.engine import (
    STATUS_CHANGE_KINDS,
    EngineEvent,
    EngineHost,
    EngineHostError,
    EngineState,
    EngineThreadHost,
    EventBus,
    EventKind,
    PlanOutcome,
)
from qs.registry import Registry
from qs.sources import IPythonProfileSource

PROFILE = Path(__file__).parent / "profiles" / "minimal" / "startup"


def wait_for(predicate, timeout: float = 10.0, interval: float = 0.02) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting for condition")
        time.sleep(interval)


@pytest.fixture
def events() -> EventBus:
    return EventBus()


@pytest.fixture
def host(events: EventBus) -> Iterator[EngineHost]:
    host = EngineHost(events=events, progress_enabled=True, progress_min_update_period=0.05)
    host.start()
    try:
        yield host
    finally:
        host.shutdown()


@pytest.fixture
def loaded(host: EngineHost) -> tuple[EngineHost, Registry]:
    result = host.load_source(IPythonProfileSource(PROFILE), timeout=60)
    registry = Registry()
    registry.load_from(result)
    return host, registry


class Recorder:
    def __init__(self, events: EventBus) -> None:
        self.events: list[EngineEvent] = []
        events.subscribe(self.events.append)

    def of(self, kind: EventKind) -> list[EngineEvent]:
        return [e for e in self.events if e.kind == kind]


# ---- misuse is refused, not ignored -------------------------------------------------


def test_requests_that_do_not_fit_the_state_raise_engine_host_error(host: EngineHost) -> None:
    assert isinstance(host, EngineThreadHost), "Device Definitions rely on this protocol"
    with pytest.raises(EngineHostError, match="No RunEngine"):
        host.run_plan(lambda: iter(()), item_uid="too-early")
    with pytest.raises(EngineHostError):
        host.request_pause()
    with pytest.raises(EngineHostError, match="already started"):
        host.start()


# ---- loading and adoption ------------------------------------------------------------


def test_profile_engine_is_adopted_and_born_on_engine_thread(host: EngineHost) -> None:
    result = host.load_source(IPythonProfileSource(PROFILE), timeout=60)
    ns = result.namespace
    assert host.engine is ns["RE"], "the profile's RunEngine must be the host's engine"
    assert host.engine_adopted is True
    assert host.engine_thread is not None
    assert ns["created_thread_ident"] == host.engine_thread.ident, (
        "engine must be created on the engine thread"
    )
    assert host.state is EngineState.IDLE
    # Only one RunEngine object exists in the profile namespace.
    from bluesky.run_engine import RunEngine

    assert sum(isinstance(v, RunEngine) for v in ns.values()) == 1


def test_a_profile_loads_when_matplotlib_picked_a_qt_backend(
    host: EngineHost, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # On a desktop, matplotlib picks QtAgg from DISPLAY. A RunEngine built off the main thread
    # with a Qt backend refuses to start (bluesky's DefaultDuringTask), so qs runs headless.
    import matplotlib

    monkeypatch.setitem(matplotlib.rcParams, "backend", "qtagg")
    monkeypatch.setenv("MPLBACKEND", "qtagg")
    startup = tmp_path / "startup"
    startup.mkdir()
    (startup / "00-re.py").write_text(
        "import matplotlib\nfrom bluesky import RunEngine\n"
        "RE = RunEngine({})\nbackend = matplotlib.get_backend()\n"
    )
    result = host.load_source(IPythonProfileSource(startup), timeout=60)
    assert result.namespace["backend"].lower() == "agg"


def test_profile_contents_are_collected(loaded: tuple[EngineHost, Registry]) -> None:
    host, registry = loaded
    assert {"motor", "det", "noisy_det"} <= set(registry.devices())
    assert {"count", "scan", "slow_plan", "failing_plan"} <= set(registry.plans())
    assert "not_a_plan" not in registry.plans()
    assert all(entry.origin == "profile" for entry in registry.devices().values())


def test_worker_active_flag_and_ipython_patching(loaded: tuple[EngineHost, Registry]) -> None:
    host, _ = loaded
    assert os.environ.get("_QSERVER_RE_WORKER_ACTIVE") == "1", "profiles' is_re_worker_active() must be true"
    ns = host.load_result.namespace
    assert ns["ipython_marker"] == "set-by-profile", "get_ipython().user_ns must be the profile namespace"


# ---- running plans -------------------------------------------------------------------


def test_plan_runs_on_engine_thread_and_documents_reach_subscribers(
    loaded: tuple[EngineHost, Registry], events: EventBus
) -> None:
    host, registry = loaded
    rec = Recorder(events)
    ns = host.load_result.namespace
    ns["docs"].clear()
    factory_thread: list[int] = []

    plan = registry.resolve("count", [["det"]], {"num": 3})

    def factory():
        factory_thread.append(threading.get_ident())
        return plan()

    outcome = host.run_plan(factory, item_uid="item-1").result(timeout=30)
    assert isinstance(outcome, PlanOutcome) and outcome.succeeded, outcome
    assert len(outcome.run_uids) == 1
    assert factory_thread == [host.engine_thread.ident]
    names = [n for n, _ in ns["docs"]]
    assert names.count("start") == 1 and names.count("stop") == 1 and names.count("event") == 3
    assert [e.payload["item_uid"] for e in rec.of(EventKind.PLAN_STARTED)] == ["item-1"]
    assert rec.of(EventKind.PLAN_FINISHED)[0].payload["outcome"].succeeded
    assert host.state is EngineState.IDLE
    # every kind a plan run emits, bar progress, changes the status document
    assert {e.kind for e in rec.events} - {EventKind.DEVICE_PROGRESS} <= STATUS_CHANGE_KINDS


def test_pause_from_another_thread_then_resume(loaded: tuple[EngineHost, Registry]) -> None:
    host, registry = loaded
    fut = host.run_plan(registry.resolve("slow_plan", ["motor"], {"n": 4, "dwell": 0.3}), item_uid="item-2")
    wait_for(lambda: host.state is EngineState.RUNNING)
    time.sleep(0.2)
    host.request_pause(defer=False)
    wait_for(lambda: host.state is EngineState.PAUSED)
    assert host.re_state == "paused"
    assert not fut.done()
    host.resume()
    outcome = fut.result(timeout=30)
    assert outcome.succeeded, outcome
    assert host.state is EngineState.IDLE


def test_pause_then_abort_marks_outcome_abort(loaded: tuple[EngineHost, Registry]) -> None:
    host, registry = loaded
    fut = host.run_plan(registry.resolve("slow_plan", ["motor"], {"n": 10, "dwell": 0.3}), item_uid="item-3")
    wait_for(lambda: host.state is EngineState.RUNNING)
    time.sleep(0.2)
    host.request_pause()
    wait_for(lambda: host.state is EngineState.PAUSED)
    host.abort(reason="operator abort")
    outcome = fut.result(timeout=30)
    assert outcome.exit_status == "abort", outcome
    assert host.state is EngineState.IDLE
    assert host.re_state == "idle"


def test_abort_while_running_from_another_thread(loaded: tuple[EngineHost, Registry]) -> None:
    host, registry = loaded
    fut = host.run_plan(registry.resolve("slow_plan", ["motor"], {"n": 10, "dwell": 0.3}), item_uid="item-4")
    wait_for(lambda: host.state is EngineState.RUNNING)
    time.sleep(0.2)
    host.abort(reason="mid-run abort")
    outcome = fut.result(timeout=30)
    assert outcome.exit_status == "abort", outcome
    assert host.state is EngineState.IDLE


def test_failing_plan_is_an_outcome_not_a_crash(loaded: tuple[EngineHost, Registry]) -> None:
    host, registry = loaded
    outcome = host.run_plan(registry.resolve("failing_plan"), item_uid="item-5").result(timeout=30)
    assert outcome.exit_status == "fail"
    assert "this plan always fails" in outcome.exception
    assert host.last_error and "always fails" in host.last_error
    assert host.state is EngineState.IDLE
    # The engine is usable afterwards.
    again = host.run_plan(registry.resolve("count", [["det"]]), item_uid="item-6").result(timeout=30)
    assert again.succeeded


def test_subscriber_fault_does_not_touch_the_plan(
    loaded: tuple[EngineHost, Registry], events: EventBus
) -> None:
    host, registry = loaded

    def bad_subscriber(event: EngineEvent) -> None:
        raise RuntimeError("API-side fault")

    events.subscribe(bad_subscriber)
    outcome = host.run_plan(registry.resolve("count", [["det"]], {"num": 2}), item_uid="item-7").result(
        timeout=30
    )
    assert outcome.succeeded


def test_run_refused_while_busy(loaded: tuple[EngineHost, Registry]) -> None:
    host, registry = loaded
    fut = host.run_plan(registry.resolve("slow_plan", ["motor"], {"n": 3, "dwell": 0.3}), item_uid="item-8")
    wait_for(lambda: host.state is EngineState.RUNNING)
    with pytest.raises(EngineHostError, match="cannot start a plan"):
        host.run_plan(registry.resolve("count", [["det"]]), item_uid="item-9")
    assert fut.result(timeout=30).succeeded


# ---- run lists (bluesky-queueserver 4a730e3, 39bb61f) -------------------------------------


def test_run_lists_name_the_plan_and_the_scan_open_and_closed(loaded: tuple[EngineHost, Registry]) -> None:
    host, registry = loaded
    fut = host.run_plan(registry.resolve("count", [["det"]], {"num": 8, "delay": 0.2}), item_uid="runs-1")
    wait_for(lambda: host.open_runs() != [])
    (run,) = host.open_runs()
    assert run["plan_name"] == "count" and isinstance(run["scan_id"], int) and run["is_open"] is True
    assert fut.result(timeout=30).succeeded
    assert host.open_runs() == []
    assert host.closed_runs() == [
        {"uid": run["uid"], "is_open": False, "scan_id": run["scan_id"], "plan_name": "count"}
    ]


@pytest.mark.parametrize(("given", "listed"), [(5, "5"), (None, None)])
def test_a_plan_name_is_listed_as_text_or_left_out(
    loaded: tuple[EngineHost, Registry], given, listed
) -> None:
    host, registry = loaded
    plan = registry.resolve("count", [["det"]], {"md": {"plan_name": given}})
    assert host.run_plan(plan, item_uid="runs-2").result(timeout=30).succeeded
    (closed,) = host.closed_runs()
    assert closed.get("plan_name", None) == listed and ("plan_name" in closed) is (listed is not None)


# ---- live readings, read-only (req:qs-read-only-device-readings) ----------------------------


def test_readings_of_a_signal_and_a_derived_one_arrive_with_units(
    loaded: tuple[EngineHost, Registry],
) -> None:
    from ophyd_async.core import derived_signal_r, soft_signal_rw

    host, _ = loaded
    eres = soft_signal_rw(float, 0.005, name="eres", units="deg")

    def per_rev(eres: float) -> int:
        return round(360 / eres)

    counts = derived_signal_r(per_rev, derived_units="counts", eres=eres)
    counts.set_name("counts_per_rev")
    for signal in (eres, counts):
        host.run_on_engine_loop(signal.connect(), timeout=10)

    def put(value: float) -> None:  # a set() starts at once, so it is made on the engine's loop
        async def setting() -> None:
            await eres.set(value)

        host.run_on_engine_loop(setting(), timeout=10)

    seen, derived = [], []
    stop = host.subscribe_reading(eres, seen.append)
    host.subscribe_reading(counts, derived.append)
    wait_for(lambda: seen and derived)
    assert seen[-1]["value"] == 0.005 and "timestamp" in seen[-1], "the current reading comes first"
    assert derived[-1]["value"] == 72000
    put(0.01)
    wait_for(lambda: seen[-1]["value"] == 0.01 and derived[-1]["value"] == 36000)
    stop()
    time.sleep(0.2)
    before = len(seen)
    put(0.02)
    time.sleep(0.3)
    assert len(seen) == before, "nothing arrives after unsubscribing"
    assert (host.fetch_units(eres), host.fetch_units(counts)) == ("deg", "counts")


def test_only_objects_that_publish_readings_can_be_watched(loaded: tuple[EngineHost, Registry]) -> None:
    host_, registry = loaded
    with pytest.raises(EngineHostError, match="cannot be watched"):
        host_.subscribe_reading(registry.get_device("motor"), lambda reading: None)  # a sync ophyd SynAxis
    assert host_.fetch_units(object()) is None, "fetch_units answers None rather than raising"


def test_watching_needs_an_engine(host: EngineHost) -> None:
    with pytest.raises(EngineHostError, match="No RunEngine"):
        host.subscribe_reading(object(), lambda reading: None)


# ---- device progress (waiting hook) ---------------------------------------------------


def test_device_progress_streams_and_profile_hook_is_chained(
    loaded: tuple[EngineHost, Registry], events: EventBus
) -> None:
    host, registry = loaded
    rec = Recorder(events)
    ns = host.load_result.namespace
    ns["hook_calls"].clear()
    outcome = host.run_plan(
        registry.resolve("slow_plan", ["motor"], {"n": 2, "dwell": 0.05}), item_uid="item-10"
    ).result(timeout=30)
    assert outcome.succeeded
    progress = [e.payload for e in rec.of(EventKind.DEVICE_PROGRESS)]
    assert progress, "expected device_progress events during a motor move"
    completed = [p for p in progress if p.get("completed")]
    updates = [p for p in progress if not p.get("completed")]
    assert completed, "a completed message must follow each wait"
    assert updates, "expected at least one watcher update"
    required = {
        "name",
        "current",
        "initial",
        "target",
        "unit",
        "precision",
        "fraction",
        "time_elapsed",
        "time_remaining",
        "done",
    }
    # Since 2026-09-11 each update carries a keyed map of EVERY status in flight, not one
    # merged payload (dec:open-progress-as-a-map-of-concurrent-statuses).
    assert all("statuses" in p for p in updates)
    entries = [entry for p in updates for entry in p["statuses"].values()]
    assert entries, "expected at least one status inside the map"
    assert all(required <= set(entry) for entry in entries)
    assert all(name == entry["name"] for p in updates for name, entry in p["statuses"].items()), (
        "the map key must be the device name the entry reports"
    )
    assert any(entry["done"] for entry in entries), "the final update for a status must say done"
    assert all(p["statuses"] == {} for p in completed), "the completed message closes the picture"
    # The profile's own waiting hook kept receiving calls (both with statuses and with None).
    assert True in ns["hook_calls"] and False in ns["hook_calls"]


# ---- registry resolution ---------------------------------------------------------------


def test_registry_resolves_device_names_and_dotted_components(loaded: tuple[EngineHost, Registry]) -> None:
    _, registry = loaded
    motor = registry.get_device("motor")
    assert registry.get_device("motor.readback") is motor.readback
    factory = registry.resolve("scan", [["det"], "motor", -1, 1, 3])
    gen = factory()
    assert hasattr(gen, "send")
    gen.close()


# ---- reading the engine's metadata ----------------------------------------------------


def test_engine_metadata_reports_a_failing_md_instead_of_raising(loaded: tuple[EngineHost, Registry]) -> None:
    """At NSLS-II RE.md is Redis-backed and shared, so reading it is a network operation.

    When it fails, /re/metadata must still answer and say why. Before 2026-09-11 the read was
    unguarded and an unreachable Redis produced a bare 500.
    """
    host, _ = loaded

    class Unreachable:
        """A mapping that fails the way a network-backed RE.md fails.

        Not a dict subclass: dict(x) copies one of those directly without asking it anything,
        so a subclass could not reproduce the failure at all.
        """

        def keys(self):
            raise ConnectionError("redis://beamline:6379 is unreachable")

        def __getitem__(self, key):
            raise ConnectionError("redis://beamline:6379 is unreachable")

        def get(self, key, default=None):
            raise ConnectionError("redis://beamline:6379 is unreachable")

    original = host.engine.md
    host.engine.md = Unreachable()
    try:
        assert host.engine_metadata() == {"error": "ConnectionError: redis://beamline:6379 is unreachable"}
        assert host.experiment_metadata()["error"].startswith("ConnectionError"), (
            "its sibling has always behaved this way; they must not diverge"
        )
    finally:
        host.engine.md = original


def test_engine_metadata_returns_what_the_profile_set(loaded: tuple[EngineHost, Registry]) -> None:
    host, _ = loaded
    host.engine.md["operator"] = "night shift"
    try:
        assert host.engine_metadata()["operator"] == "night shift"
    finally:
        del host.engine.md["operator"]


def test_engine_metadata_is_empty_before_a_profile_is_loaded(host: EngineHost) -> None:
    assert host.engine_metadata() == {}
    assert host.open_runs() == []


# ---- plan-level progress, polled from the engine ---------------------------------------


def test_collected_events_counts_what_each_open_run_has_taken(
    loaded: tuple[EngineHost, Registry],
) -> None:
    """req:plan-progress-is-visible-while-it-runs, polled rather than subscribed.

    The count is read from bluesky's run bundlers while the run is open. Nothing subscribes to
    the document stream, so dec:no-service-document-consumers stands and no callback of ours
    runs inside a plan.
    """
    host, registry = loaded
    seen: list[int] = []

    def observe(_name: str, doc: dict) -> None:
        if _name == "event":
            seen.append(host.collected_events()["total"])

    token = host.engine.subscribe(observe)
    try:
        outcome = host.run_plan(
            registry.resolve("count", [["det"]], {"num": 3}), item_uid="item-counted"
        ).result(timeout=30)
    finally:
        host.engine.unsubscribe(token)
    assert outcome.succeeded

    # The counter holds the NEXT seq_num, so collected is counter - 1. Measured against a real
    # RunEngine on 2026-09-11: after the first event it reads 2. If bluesky ever changes that,
    # this is the test that says so rather than a progress display quietly lying by one.
    assert seen == [1, 2, 3], f"expected one more collected event each time, got {seen}"


def test_collected_events_is_empty_between_runs(loaded: tuple[EngineHost, Registry]) -> None:
    """Bundlers are discarded when a run closes, so this signal is live-only and says so."""
    host, _ = loaded
    assert host.collected_events() == {"runs": [], "total": 0}


def test_collected_events_answers_before_a_profile_is_loaded(host: EngineHost) -> None:
    assert host.collected_events() == {"runs": [], "total": 0}
