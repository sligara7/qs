"""The Queue: domain model, repository protocol, and the queue service (``cmp:queue``).

Knows nothing about SQL specifically; Persistence implements :class:`QueueRepository`.

Contract
--------
Accepts: queue items (``QueueItem``, or the httpserver item dict through ``QueueItem.from_dict``), a
    ``QueueRepository`` to keep them in, and the ``Registry`` (qs.registry) to check them against.
Returns: the stored items, their positions, the executed-item history, and a revision number that
    changes on every change.
Raises: ``QueueError`` for any refused operation, with a message fit to return to a caller.
    ``QueueRepository`` implementations raise ``ValueError``/``KeyError`` as noted per method.
Emits: nothing. ``QueueService`` is thread-safe.

``QueueItem(name, item_type, args, kwargs, meta, item_uid, user, user_group, created_at)``  One item:
    the plan name, its ``args``/``kwargs`` (devices named by string), metadata, a uid (new if not
    given) and who submitted it. Frozen.
    ``.to_dict() -> dict[str, Any]``  The httpserver item dict (no ``created_at``).
    ``.from_dict(data, user, user_group) -> QueueItem``  Classmethod: an item from an httpserver
        item dict; a missing uid gets a new one, a missing user the given ``user``/``user_group``.
    ``.with_new_uid() -> QueueItem``  A copy with a new uid and creation time.
``HistoryEntry(item, state, exit_status, run_uids, time_start, time_stop, msg, traceback)``  An
    executed item and its result. Frozen.
    ``.to_dict() -> dict[str, Any]``  The httpserver history dict: the item dict plus ``result``.
``ItemState``  ``queued``, ``running``, ``completed``, ``failed``, ``aborted``, ``stopped``,
    ``halted`` (a ``StrEnum``).
``new_item_uid() -> str``  A new random item uid (UUID4 text).
``QueueRepository``  The storage protocol Persistence implements: queued items in order, plus the
    history.
    ``.list_items() -> Sequence[QueueItem]``  Every queued item, front first.
    ``.get_item(item_uid) -> QueueItem | None``  The item with that uid, or None.
    ``.insert(item, index) -> None``  Insert at ``index`` (None: the back); ValueError on a
        duplicate uid.
    ``.replace(item) -> None``  Replace the item with the same uid in place; KeyError if absent.
    ``.remove(item_uid) -> QueueItem``  Remove and return it; KeyError if absent.
    ``.move(item_uid, index) -> None``  Move it to ``index``; KeyError if absent.
    ``.clear() -> int``  Remove every queued item; returns how many.
    ``.pop_front() -> QueueItem | None``  Atomically remove and return the first item, or None.
    ``.append_history(entry) -> None``  Record an executed item.
    ``.list_history() -> Sequence[HistoryEntry]``  Every history entry, in the order recorded.
    ``.clear_history() -> int``  Remove every history entry; returns how many.
``QueueService(repository, registry)``  The queue's rules over a repository. ``len(service)`` is the
    number of queued items.
    ``.revision -> int``  Goes up by one on every change (reported as ``plan_queue_uid``).
    ``.items() -> Sequence[QueueItem]``  Every queued item, front first.
    ``.get(item_uid) -> QueueItem``  The queued item; QueueError if absent.
    ``.history() -> Sequence[HistoryEntry]``  The history, in the order recorded.
    ``.validate(item) -> None``  QueueError unless ``item`` is a ``plan`` the registry knows,
        ``args`` is a list, ``kwargs`` a dict, and they bind to the plan's signature. Device
        names are not checked here; the registry resolves them at run time.
    ``.add(item, pos, before_uid, after_uid) -> tuple[QueueItem, int]``  Validate and insert;
        returns the stored item (new uid if the uid is already queued) and its index. Position:
        at most one of ``pos`` (``"front"``, ``"back"`` (default) or an int; negative counts from
        the back), ``before_uid``, ``after_uid``; QueueError otherwise.
    ``.add_batch(items, kwargs) -> list[tuple[QueueItem, int]]``  Validate every item first (none
        added if one fails), then ``add`` each with the same position ``kwargs``.
    ``.update(item, replace_uid) -> QueueItem``  Validate and replace the queued item with the same
        uid, in place; with ``replace_uid`` the replacement gets a new uid. QueueError if absent.
    ``.remove(item_uid) -> QueueItem``  Remove and return it; QueueError if absent.
    ``.remove_batch(uids, ignore_missing) -> list[QueueItem]``  Remove each; a missing uid is
        skipped, or raises QueueError when ``ignore_missing`` is False.
    ``.move(item_uid, pos, before_uid, after_uid) -> int``  Move it (positions as in ``add``);
        returns the new index. QueueError if absent, if moved relative to itself, or on a bad
        position (the queue is left unchanged).
    ``.clear() -> int``  Remove every queued item; returns how many.
    ``.pop_front() -> QueueItem | None``  Remove and return the first item, or None if empty.
    ``.push_front(item) -> None``  Put ``item`` at the front without validating it (a returned
        item).
    ``.record_history(entry) -> None``  Append to the history.
    ``.clear_history() -> int``  Remove every history entry; returns how many.
``QueueError``  A refused queue operation; its message is fit to return to a caller.
"""

from qs.queue.models import HistoryEntry, ItemState, QueueItem, new_item_uid
from qs.queue.repository import QueueRepository
from qs.queue.service import QueueError, QueueService

__all__ = [
    "HistoryEntry",
    "ItemState",
    "QueueError",
    "QueueItem",
    "QueueRepository",
    "QueueService",
    "new_item_uid",
]
