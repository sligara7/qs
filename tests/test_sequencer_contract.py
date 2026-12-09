"""Contract test for qs.sequencer: start/stop/autostart, stop-and-wait, history, on a real engine."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from qs.engine import EngineHost, EngineState, EventBus
from qs.persistence import Database, InMemoryQueueRepository, SqlQueueRepository
from qs.queue import ItemState, QueueItem, QueueService
from qs.registry import Registry
from qs.sequencer import Sequencer, SequencerError
from qs.sources import IPythonProfileSource, LoadResult

PROFILE = Path(__file__).parent / "profiles" / "minimal" / "startup"


def wait_for(predicate, timeout: float = 15.0, interval: float = 0.02) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting for condition")
        time.sleep(interval)


# ---- sequencer with the real engine ---------------------------------------------------


@pytest.fixture
def stack(tmp_path: Path) -> Iterator[tuple[EngineHost, QueueService, Sequencer, EventBus]]:
    events = EventBus()
    host = EngineHost(events=events)
    host.start()
    result = host.load_source(IPythonProfileSource(PROFILE), timeout=60)
    registry = Registry()
    registry.load_from(result)
    db = Database(f"sqlite:///{tmp_path / 'qs.sqlite'}")
    db.create_all()
    queue = QueueService(SqlQueueRepository(db), registry)
    seq = Sequencer(host=host, queue=queue, registry=registry, events=events, poll_interval=0.05)
    seq.start_thread()
    try:
        yield host, queue, seq, events
    finally:
        seq.close()
        host.shutdown()
        db.dispose()


def test_the_start_document_says_which_queue_item_made_the_run(stack) -> None:
    """bluesky-queueserver 3bc41d4/2b561aa: the item uid goes under 'queue_server', and a
    'queue_server' dict the submitter supplied is kept beside it."""
    host, queue, seq, _ = stack
    docs = host.load_result.namespace["docs"]
    docs.clear()
    item, _ = queue.add(
        QueueItem(name="count", args=[["det"]], meta={"queue_server": {"origin": "finch"}, "operator": "aj"})
    )
    seq.queue_start()
    wait_for(lambda: len(queue.history()) == 1)
    (start,) = [doc for name, doc in docs if name == "start"]
    assert start["queue_server"] == {"origin": "finch", "queue_item_uid": item.item_uid}
    assert start["operator"] == "aj"


def test_items_do_not_run_until_queue_started_then_run_in_order(stack) -> None:
    host, queue, seq, _ = stack
    a, _ = queue.add(QueueItem(name="count", args=[["det"]], kwargs={"num": 1}))
    b, _ = queue.add(QueueItem(name="count", args=[["det"]], kwargs={"num": 2}))
    time.sleep(0.3)
    assert len(queue) == 2 and not seq.queue_running and host.state is EngineState.IDLE
    seq.queue_start()
    wait_for(lambda: len(queue.history()) == 2)
    hist = queue.history()
    assert [h.item.item_uid for h in hist] == [a.item_uid, b.item_uid]
    assert all(h.state is ItemState.COMPLETED and h.exit_status == "success" for h in hist)
    assert all(len(h.run_uids) == 1 and h.time_stop >= h.time_start for h in hist)
    assert len(queue) == 0
    wait_for(lambda: not seq.queue_running)
    # queueserver semantics: the queue goes idle when it runs empty, and starting an empty
    # queue is refused with queueserver's message.
    with pytest.raises(SequencerError, match="Queue is empty"):
        seq.queue_start()


def test_failure_stops_the_queue_and_waits_for_a_human(stack) -> None:
    host, queue, seq, events = stack
    bad, _ = queue.add(QueueItem(name="failing_plan"))
    good, _ = queue.add(QueueItem(name="count", args=[["det"]]))
    seq.queue_start()
    wait_for(lambda: len(queue.history()) == 1)
    wait_for(lambda: not seq.queue_running)
    entry = queue.history()[0]
    assert entry.item.item_uid == bad.item_uid and entry.state is ItemState.FAILED
    assert "always fails" in entry.msg and entry.traceback
    assert seq.last_error and "always fails" in seq.last_error
    time.sleep(0.4)
    assert len(queue) == 1 and queue.items()[0].item_uid == good.item_uid, "the next item must not run"
    assert host.state is EngineState.IDLE
    # A human starts the queue again; the remaining item runs.
    seq.queue_start()
    wait_for(lambda: len(queue.history()) == 2)
    assert queue.history()[1].state is ItemState.COMPLETED


def test_stop_finishes_current_item_then_stops_and_cancel_withdraws(stack) -> None:
    host, queue, seq, _ = stack
    queue.add(QueueItem(name="slow_plan", args=["motor"], kwargs={"n": 3, "dwell": 0.3}))
    queue.add(QueueItem(name="count", args=[["det"]]))
    seq.queue_start()
    wait_for(lambda: seq.running_item is not None)
    seq.queue_stop()
    assert seq.stop_pending
    seq.queue_stop_cancel()
    assert not seq.stop_pending
    seq.queue_stop()
    wait_for(lambda: len(queue.history()) == 1)
    wait_for(lambda: not seq.queue_running)
    assert queue.history()[0].state is ItemState.COMPLETED
    time.sleep(0.3)
    assert len(queue) == 1, "the second item waits for the next start"
    with pytest.raises(SequencerError):
        seq.queue_stop()


def test_abort_of_running_item_stops_queue(stack) -> None:
    host, queue, seq, _ = stack
    queue.add(QueueItem(name="slow_plan", args=["motor"], kwargs={"n": 10, "dwell": 0.3}))
    queue.add(QueueItem(name="count", args=[["det"]]))
    seq.queue_start()
    wait_for(lambda: host.state is EngineState.RUNNING)
    time.sleep(0.2)
    host.abort("operator")
    wait_for(lambda: len(queue.history()) == 1)
    wait_for(lambda: not seq.queue_running)
    assert queue.history()[0].state is ItemState.ABORTED
    assert len(queue) == 1


def test_autostart_runs_items_as_they_arrive(stack) -> None:
    host, queue, seq, _ = stack
    seq.set_autostart(True)
    queue.add(QueueItem(name="count", args=[["det"]]))
    wait_for(lambda: len(queue.history()) == 1)
    queue.add(QueueItem(name="count", args=[["det"]]))
    wait_for(lambda: len(queue.history()) == 2)
    assert all(h.state is ItemState.COMPLETED for h in queue.history())


def test_execute_now_runs_the_item_once_and_leaves_the_queue_alone(stack) -> None:
    """bluesky-queueserver's queue/item/execute: run once, never enqueued, the queue not started."""
    host, queue, seq, _ = stack
    waiting, _ = queue.add(QueueItem(name="count", args=[["det"]]))
    revision = queue.revision
    seq.execute_now(QueueItem(name="count", args=[["det"]], kwargs={"num": 2}))
    wait_for(lambda: len(queue.history()) == 1 and host.state is EngineState.IDLE)
    time.sleep(0.5)
    assert [h.item.kwargs for h in queue.history()] == [{"num": 2}]
    assert [i.item_uid for i in queue.items()] == [waiting.item_uid] and not seq.queue_running
    assert queue.revision == revision + 1, "only the history entry changed the queue"


def test_execute_now_is_refused_unless_nothing_runs(stack) -> None:
    host, queue, seq, _ = stack
    queue.add(QueueItem(name="slow_plan", args=["motor"], kwargs={"n": 3, "dwell": 0.3}))
    seq.queue_start()
    wait_for(lambda: host.state is EngineState.RUNNING)
    with pytest.raises(SequencerError) as refused:
        seq.execute_now(QueueItem(name="count", args=[["det"]]))
    assert refused.value.code == "QS-ENGINE-BUSY"
    wait_for(lambda: not seq.queue_running and host.state is EngineState.IDLE)
    assert [h.item.name for h in queue.history()] == ["slow_plan"]


def test_queue_persists_across_service_restart(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'persist.sqlite'}"
    reg = Registry()

    reg.load_from(LoadResult(devices={}, plans={"count": lambda *a, **k: iter(())}))
    db = Database(url)
    db.create_all()
    q = QueueService(SqlQueueRepository(db), reg)
    a, _ = q.add(QueueItem(name="count", kwargs={"num": 5}))
    db.dispose()

    db2 = Database(url)
    db2.create_all()
    q2 = QueueService(SqlQueueRepository(db2), reg)
    assert [i.item_uid for i in q2.items()] == [a.item_uid]
    assert q2.items()[0].kwargs == {"num": 5}
    db2.dispose()


def test_require_synced_experiment_guards_start_and_autostart(tmp_path: Path) -> None:
    # dec:open-nslsii-sync-experiment-and-providers: sync-experiment writes data_session into the
    # shared RE.md; with the flag on, qs refuses to run anything until it is there.
    events = EventBus()
    host = EngineHost(events=events)
    host.start()
    try:
        load = host.load_source(IPythonProfileSource(PROFILE))
        registry = Registry()
        registry.load_from(load)
        queue = QueueService(InMemoryQueueRepository(), registry)
        seq = Sequencer(
            host=host,
            queue=queue,
            registry=registry,
            events=events,
            poll_interval=0.05,
            require_synced_experiment=True,
        )
        seq.start_thread()
        queue.add(QueueItem(name="count", args=[["det"]], kwargs={"num": 1}))
        with pytest.raises(SequencerError, match="No experiment synced"):
            seq.queue_start()
        with pytest.raises(SequencerError, match="No experiment synced"):
            seq.set_autostart(True)
        assert host.experiment_metadata() == {}

        host.call(lambda: host.engine.md.update({"data_session": "pass-123456", "cycle": "2026-3"}))
        assert host.experiment_metadata() == {"data_session": "pass-123456", "cycle": "2026-3"}
        seq.queue_start()
        wait_for(lambda: len(queue.history()) == 1)
        assert queue.history()[0].exit_status == "success"
        seq.close()
    finally:
        host.shutdown()


class _FlakyRepository(InMemoryQueueRepository):
    """An in-memory repository whose history writes can be made to fail like a lost database."""

    def __init__(self) -> None:
        super().__init__()
        self.down = False

    def append_history(self, entry) -> None:  # noqa: ANN001
        if self.down:
            raise ConnectionError("database unreachable")
        super().append_history(entry)

    def list_history(self):  # noqa: ANN201
        if self.down:
            raise ConnectionError("database unreachable")
        return super().list_history()


def test_database_unreachable_after_plan_holds_history_and_stops_queue(tmp_path: Path) -> None:
    # Decided 2026-09-04: the running plan is never touched; its outcome is held in memory,
    # the queue stops with the error in status, and the entry is written when the database returns.
    from qs.api import StatusReporter

    events = EventBus()
    host = EngineHost(events=events)
    host.start()
    try:
        load = host.load_source(IPythonProfileSource(PROFILE))
        registry = Registry()
        registry.load_from(load)
        repo = _FlakyRepository()
        queue = QueueService(repo, registry)
        seq = Sequencer(host=host, queue=queue, registry=registry, events=events, poll_interval=0.05)
        status = StatusReporter(host=host, queue=queue, sequencer=seq, registry=registry)
        seq.start_thread()
        queue.add(QueueItem(name="count", args=[["det"]], kwargs={"num": 1}))
        assert status.snapshot()["qs"]["database_ok"] is True

        repo.down = True  # the database vanishes while the plan runs
        seq.queue_start()
        wait_for(lambda: len(seq.pending_history) == 1)
        wait_for(lambda: not seq.queue_running)
        assert seq.pending_history[0].exit_status == "success"
        assert "QS-DB-UNAVAILABLE" in (seq.last_error or "")
        snap = status.snapshot()  # status keeps answering
        assert snap["qs"]["database_ok"] is False and snap["qs"]["pending_history"] == 1
        assert snap["items_in_history"] == 1 and snap["manager_state"] == "idle"
        queue.add(QueueItem(name="count", args=[["det"]], kwargs={"num": 1}))
        with pytest.raises(SequencerError, match="Database unavailable"):
            seq.queue_start()

        repo.down = False  # the database is back: the held outcome is written, the queue runs again
        seq.queue_start()
        wait_for(lambda: len(queue.history()) == 2)
        assert seq.pending_history == () and seq.database_error is None
        assert status.snapshot()["qs"]["database_ok"] is True
        seq.close()
    finally:
        host.shutdown()
