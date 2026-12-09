"""The Sequencer: runs the queue while it is started (``cmp:sequencer``).

Contract
--------
Accepts: the ``EngineHost`` and ``EventBus`` (qs.engine), the ``QueueService`` (qs.queue) and the
    ``Registry`` (qs.registry); start, stop and autostart requests.
Returns: the queue's run state (running, stop pending, autostart, loop mode, the running item, the
    last error) and history entries written through the ``QueueService``.
Raises: ``SequencerError`` for a refused request; its ``code`` is an ``ErrorCode`` (qs.errors):
    ``QS-QUEUE-EMPTY``, ``QS-EXPERIMENT-UNSYNCED``, ``QS-DB-UNAVAILABLE`` or ``QS-QUEUE-REFUSED``.
Emits: on the ``EventBus``: ``queue_state`` on every change of run state (with ``running``,
    ``stop_pending``, ``autostart`` and, when it stopped by itself, ``reason``); ``item_started``
    and ``item_finished`` (with ``exit_status``) around each item.
Behaviour: while started (or with autostart on and items queued) and the engine is idle, it takes
    the front item, resolves it through the registry, runs it on the engine with the item's
    ``meta`` plus ``queue_server.queue_item_uid`` as start-document metadata (a ``queue_server``
    dict in ``meta`` is kept beside the uid), and records a history entry. A failed, aborted,
    stopped or halted item, or one that cannot be resolved, stops the queue until someone starts it
    again. An empty queue goes idle. A history entry that cannot be written is held in memory and
    the queue stops. Its loop runs on its own thread.

``Sequencer(host, queue, registry, events, poll_interval, require_synced_experiment)``  Keyword-only
    arguments. With ``require_synced_experiment``, starting needs a ``data_session`` in the
    profile's ``RE.md``.
    ``.start_thread() -> None``  Start the loop thread; SequencerError if already started.
    ``.close(timeout) -> None``  Ask the loop to end and wait up to ``timeout`` for it; a running
        plan is not interrupted.
    ``.queue_running -> bool``  Whether the queue is started.
    ``.stop_pending -> bool``  Whether it will stop after the current item.
    ``.autostart -> bool``  Whether arriving items start the queue by themselves.
    ``.loop_mode -> bool``  Whether a succeeded item is queued again at the back.
    ``.running_item -> QueueItem | None``  The item running now.
    ``.last_error -> str | None``  The headline of the last failure that stopped the queue.
    ``.require_synced_experiment -> bool``  As constructed.
    ``.pending_history -> tuple[HistoryEntry, ...]``  Entries held because the database failed.
    ``.database_error -> str | None``  The last database failure, until a write succeeds.
    ``.flush_pending_history() -> bool``  Write held entries; True when none are left.
    ``.queue_start() -> None``  Start the queue. SequencerError if no experiment is synced (when
        required), held history cannot be written, no profile is loaded, or the queue is empty.
    ``.queue_stop() -> None``  Stop after the current item; SequencerError if not running.
    ``.queue_stop_cancel() -> None``  Withdraw a pending stop.
    ``.set_autostart(enable) -> None``  Turn autostart on or off; turning it on needs a synced
        experiment when required (SequencerError).
    ``.set_loop_mode(enable) -> None``  Turn loop mode on or off.
    ``.execute_now(item) -> None``  Run ``item`` once, outside the queue, as bluesky-queueserver's
        ``queue/item/execute`` does: it is never enqueued, the queue is not started, loop mode does
        not re-add it, and its outcome goes to the history. SequencerError ``QS-ENGINE-BUSY``
        unless nothing runs (queue stopped, engine idle, no other executed item); SequencerError if
        no profile is loaded or, when required, no experiment is synced.
``SequencerError``  A refused request; a ``RuntimeError`` whose ``code`` attribute names the
    catalogue entry.
"""

from qs.sequencer.sequencer import Sequencer, SequencerError

__all__ = ["Sequencer", "SequencerError"]
