"""Profile sources: where plans, devices and (optionally) a RunEngine come from.

Every source implements :class:`qs.sources.protocol.ProfileSource` and returns a
:class:`qs.sources.protocol.LoadResult`. Loading always happens on the engine thread.

Contract
--------
Accepts: where a profile lives - a startup directory, a BITS ``startup`` module name, or a happi
    database path or URI. Nothing is read until ``load()``.
Returns: a ``LoadResult``: devices, plans, the RunEngine the profile created (or None), and the
    namespace it built.
Raises: ``FileNotFoundError`` (startup directory missing or empty) and ``RuntimeError`` (a startup
    file, a BITS module or happi failed), each naming what failed. A happi entry that fails is
    logged and skipped.
Emits: nothing. Call ``load()`` on the engine thread, so a RunEngine it creates is born there.

``ProfileSource``  The protocol every source implements (runtime-checkable).
    ``.description -> str``  What will be loaded (path, module or URI), for people.
    ``.load() -> LoadResult``  Load the profile once and return what it defined; raises on failure.
``LoadResult(devices, plans, engine, namespace, source_description)``  What a source produced:
    ``devices`` and ``plans`` are what the registry exposes, ``engine`` the RunEngine the profile
    made (None if it made none), ``namespace`` everything it defined. Frozen.
``PlanFactory``  Any callable that returns a plan generator when called with the plan's arguments.
``IPythonProfileSource(startup_dir, extra_namespace, add_to_sys_path, exec_fn)``  An NSLS-II style
    profile-collection: runs ``startup_dir``'s ``.py`` files in name order into one namespace, as
    IPython does. ``extra_namespace`` is pre-seeded; ``add_to_sys_path`` puts the directory on
    ``sys.path``; ``exec_fn`` replaces ``exec`` (tests).
    Implements ``ProfileSource``
    ``.startup_dir -> Path``  The resolved startup directory.
``BitsInstrumentSource(startup_module)``  An APS BITS instrument: imports ``startup_module``
    and reads its RE, devices and plans from the module namespace.
    Implements ``ProfileSource``
``HappiDatabaseSource(path_or_uri, extra_plans)``  Every active device in a happi database. It
    supplies no RunEngine; its plans are ``extra_plans`` (default: bluesky's standard plans).
    Implements ``ProfileSource``
"""

from qs.sources.bits_instrument import BitsInstrumentSource
from qs.sources.happi_database import HappiDatabaseSource
from qs.sources.ipython_profile import IPythonProfileSource
from qs.sources.protocol import LoadResult, PlanFactory, ProfileSource

__all__ = [
    "BitsInstrumentSource",
    "HappiDatabaseSource",
    "IPythonProfileSource",
    "LoadResult",
    "PlanFactory",
    "ProfileSource",
]
