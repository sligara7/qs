"""Contract test for qs.queue: items, history, positions and validation, through ``qs.queue`` only.

Every case runs against both repositories qs ships (``qs.persistence``), so the queue's rules are
shown not to depend on how items are stored.
"""

from __future__ import annotations

from pathlib import Path

import bluesky.plans as bp
import pytest
from ophyd.sim import SynAxis

from qs.persistence import Database, InMemoryQueueRepository, SqlQueueRepository
from qs.queue import (
    HistoryEntry,
    ItemState,
    QueueError,
    QueueItem,
    QueueRepository,
    QueueService,
    new_item_uid,
)
from qs.registry import Registry
from qs.sources import LoadResult


@pytest.fixture(params=["memory", "sqlite"])
def repository(request, tmp_path: Path):
    if request.param == "memory":
        yield InMemoryQueueRepository()
    else:
        db = Database(f"sqlite:///{tmp_path / 'qs.sqlite'}")
        db.create_all()
        yield SqlQueueRepository(db)
        db.dispose()


@pytest.fixture
def registry_only() -> Registry:
    """A registry with plan names but no engine, for pure queue-service tests."""
    reg = Registry()
    from qs.sources import LoadResult

    reg.load_from(
        LoadResult(devices={}, plans={"count": lambda *a, **k: iter(()), "scan": lambda *a, **k: iter(())})
    )
    return reg


# ---- queue service over both repositories --------------------------------------------


def test_add_get_move_remove_and_positions(repository, registry_only: Registry) -> None:
    q = QueueService(repository, registry_only)
    a, ia = q.add(QueueItem(name="count"))
    b, ib = q.add(QueueItem(name="count"))
    c, ic = q.add(QueueItem(name="scan"), pos="front")
    assert (ia, ib, ic) == (0, 1, 0)
    assert [i.item_uid for i in q.items()] == [c.item_uid, a.item_uid, b.item_uid]
    d, idx = q.add(QueueItem(name="count"), after_uid=a.item_uid)
    assert idx == 2
    assert q.move(c.item_uid, pos="back") == 3
    assert q.move(b.item_uid, before_uid=a.item_uid) == 0
    assert [i.item_uid for i in q.items()] == [b.item_uid, a.item_uid, d.item_uid, c.item_uid]
    q.remove(a.item_uid)
    assert len(q) == 3
    with pytest.raises(QueueError):
        q.remove(a.item_uid)
    assert q.get(b.item_uid).name == "count"
    rev = q.revision
    assert q.clear() == 3 and q.revision > rev


def test_validation_refuses_unknown_plan_and_non_plan_items(repository, registry_only: Registry) -> None:
    q = QueueService(repository, registry_only)
    with pytest.raises(QueueError, match="Unknown plan"):
        q.add(QueueItem(name="nope"))
    with pytest.raises(QueueError, match="Bluesky plans only"):
        q.add(QueueItem(name="count", item_type="function"))
    assert len(q) == 0


def test_update_keeps_position_and_can_replace_uid(repository, registry_only: Registry) -> None:
    q = QueueService(repository, registry_only)
    a, _ = q.add(QueueItem(name="count"))
    b, _ = q.add(QueueItem(name="count"))
    updated = q.update(QueueItem(name="scan", item_uid=a.item_uid, kwargs={"num": 2}))
    assert updated.item_uid == a.item_uid and q.items()[0].name == "scan"
    replaced = q.update(QueueItem(name="scan", item_uid=a.item_uid), replace_uid=True)
    assert replaced.item_uid != a.item_uid and q.items()[0].item_uid == replaced.item_uid
    assert q.items()[1].item_uid == b.item_uid


def test_item_dict_round_trip() -> None:
    item = QueueItem.from_dict(
        {"name": "count", "args": [["det"]], "kwargs": {"num": 2}, "meta": {"purpose": "t"}},
        user="u",
        user_group="g",
    )
    d = item.to_dict()
    assert d["item_type"] == "plan" and d["user"] == "u" and d["user_group"] == "g" and d["item_uid"]
    assert QueueItem.from_dict(d).to_dict() == d


def test_both_repositories_honour_the_protocol(repository) -> None:
    assert isinstance(repository, QueueRepository)


def test_a_queued_uid_is_never_reused_by_a_second_add(repository, registry_only: Registry) -> None:
    assert new_item_uid() != new_item_uid()
    q = QueueService(repository, registry_only)
    first, _ = q.add(QueueItem(name="count", item_uid="same"))
    second, _ = q.add(QueueItem(name="count", item_uid="same"))
    assert first.item_uid == "same" and second.item_uid not in ("same", "")


def test_pop_push_and_history(repository, registry_only: Registry) -> None:
    q = QueueService(repository, registry_only)
    a, _ = q.add(QueueItem(name="count", args=[["det"]]))
    b, _ = q.add(QueueItem(name="scan"))
    popped = q.pop_front()
    assert popped is not None and popped.item_uid == a.item_uid
    assert [i.item_uid for i in q.items()] == [b.item_uid]
    q.push_front(popped)
    assert [i.item_uid for i in q.items()] == [a.item_uid, b.item_uid]

    q.record_history(HistoryEntry(item=a, state=ItemState.COMPLETED, exit_status="success", run_uids=("r1",)))
    (entry,) = q.history()
    assert entry.state is ItemState.COMPLETED
    result = entry.to_dict()["result"]
    assert entry.to_dict()["item_uid"] == a.item_uid
    assert result["exit_status"] == "success" and result["run_uids"] == ["r1"]
    assert q.clear_history() == 1 and list(q.history()) == []
    q.clear()
    assert q.pop_front() is None


# ---- parameters are bound to the plan before an item is accepted -----------------------


def _queue_service() -> QueueService:
    registry = Registry()
    registry.load_from(
        LoadResult(devices={"det": SynAxis(name="det")}, plans={"count": bp.count, "scan": bp.scan})
    )
    return QueueService(InMemoryQueueRepository(), registry)


@pytest.mark.parametrize(
    ("args", "kwargs", "because"),
    [
        ([], {}, "missing a required argument"),  # bp.count needs detectors
        ([["det"], 1, 0.0, "extra"], {}, "too many positional arguments"),
        ([["det"]], {"nmu": 3}, "unexpected keyword argument"),  # 'num' misspelled
    ],
)
def test_an_item_that_cannot_call_its_plan_is_refused_at_submit(args, kwargs, because) -> None:
    """req:queue-item-parameters-checked-at-submit, the mistakes that actually reach a queue."""
    service = _queue_service()
    with pytest.raises(QueueError, match="does not fit plan 'count'"):
        service.add(QueueItem(name="count", args=args, kwargs=kwargs))
    assert len(service) == 0, "a refused item must not be left on the queue"


def test_the_refusal_names_the_plan_and_repeats_pythons_reason() -> None:
    """An operator has to be able to act on this without reading the plan's source."""
    service = _queue_service()
    with pytest.raises(QueueError) as caught:
        service.add(QueueItem(name="count", args=[["det"]], kwargs={"nmu": 3}))
    assert "count" in str(caught.value)
    assert "nmu" in str(caught.value), "say which keyword was wrong, not just that one was"


def test_a_batch_is_refused_whole_when_one_item_does_not_fit() -> None:
    """add_batch validates every item before adding any, as httpserver does."""
    service = _queue_service()
    good = QueueItem(name="count", args=[["det"]])
    with pytest.raises(QueueError, match="does not fit plan"):
        service.add_batch([good, QueueItem(name="count")])
    assert len(service) == 0, "the good item must not survive a refused batch"


def test_device_names_are_not_judged_here() -> None:
    """Values are the Registry's business at run time; this checks only that the call is possible."""
    service = _queue_service()
    service.add(QueueItem(name="count", args=[["no_such_device"]]))
    assert len(service) == 1


def test_a_plan_taking_star_args_accepts_anything() -> None:
    """bp.scan has *args, so binding cannot refuse it — and must not pretend otherwise."""
    service = _queue_service()
    service.add(QueueItem(name="scan", args=[["det"], "det", -1, 1, 11]))
    assert len(service) == 1


def test_a_plan_that_cannot_be_introspected_is_still_accepted() -> None:
    """Some callables have no signature. Execution is then the only place that can know."""
    registry = Registry()
    registry.load_from(LoadResult(devices={}, plans={"opaque": print}))
    service = QueueService(InMemoryQueueRepository(), registry)
    service.add(QueueItem(name="opaque", args=["anything", "at", "all"]))
    assert len(service) == 1
