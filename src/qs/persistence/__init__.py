"""Persistence: SQLAlchemy models and repositories (``cmp:persistence``).

The operator chooses the database engine; this package only needs a SQLAlchemy URL.


Contract
--------
Accepts: a SQLAlchemy URL (SQLite gets WAL and foreign keys), and the items, history entries and
    device definitions of qs.queue and qs.devices.
Returns: implementations of ``qs.queue.QueueRepository`` and ``qs.devices.DeviceDefinitionRepository``,
    in SQL or in memory (for tests and for running without a database).
Raises: what the repository protocols specify (``ValueError``, ``KeyError``); SQLAlchemy errors pass
    through when the database fails.
Emits: nothing.

``Database(url, echo)``  Owns one SQLAlchemy engine and hands out sessions; ``echo`` logs SQL.
    ``.url -> str``  The URL it was given.
    ``.engine -> Engine``  The SQLAlchemy engine.
    ``.create_all() -> None``  Create every table qs needs, if missing.
    ``.session() -> Iterator[Session]``  A context-managed transaction: commits on success, rolls
        back on any error.
    ``.dispose() -> None``  Close every pooled connection.
``SqlQueueRepository(db)``  Queue and history in ``db``; positions are dense and renumbered on
    change.
    Implements ``qs.queue.QueueRepository``
``InMemoryQueueRepository()``  The same, in memory.
    Implements ``qs.queue.QueueRepository``
``SqlDeviceDefinitionRepository(db)``  Device definitions in ``db``.
    Implements ``qs.devices.DeviceDefinitionRepository``
``InMemoryDeviceDefinitionRepository()``  The same, in memory.
    Implements ``qs.devices.DeviceDefinitionRepository``
"""

from qs.persistence.database import Database
from qs.persistence.device_repository import InMemoryDeviceDefinitionRepository, SqlDeviceDefinitionRepository
from qs.persistence.memory import InMemoryQueueRepository
from qs.persistence.queue_repository import SqlQueueRepository

__all__ = [
    "Database",
    "InMemoryDeviceDefinitionRepository",
    "InMemoryQueueRepository",
    "SqlDeviceDefinitionRepository",
    "SqlQueueRepository",
]
