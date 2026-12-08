"""Device Definitions (``cmp:device-definitions``): stored definitions and their live instances.

Contract
--------
Accepts: device definitions (a name, a ``package.module.Class`` path, an optional EPICS prefix,
    constructor kwargs, enabled or not), a ``DeviceDefinitionRepository`` to keep them in, the
    ``Registry`` (qs.registry) that live devices join, and an ``EngineThreadHost`` (qs.engine) to
    build them on the engine thread.
Returns: stored definitions, and live devices built from them and registered by name.
Raises: ``DeviceDefinitionError`` (a ``ValueError``) for a bad name or class path, a duplicate or
    unknown definition, a disabled definition, a clash with a profile device, or an ophyd-async
    device that cannot connect. Errors raised by the device class itself pass through.
Emits: calls ``on_change()`` after every change to a definition or a live device.

``DeviceDefinition(name, class_path, prefix, kwargs, enabled, created_at, updated_at)``  One stored
    definition. Frozen.
    ``.to_dict() -> dict[str, Any]``  Every field, as JSON-ready values.
    ``.from_dict(data) -> DeviceDefinition``  Classmethod: a definition from a dict; times are new.
    ``.touched() -> DeviceDefinition``  A copy with ``updated_at`` set to now.
``DeviceDefinitionRepository``  The storage protocol Persistence implements.
    ``.list_definitions() -> Sequence[DeviceDefinition]``  Every stored definition.
    ``.get_definition(name) -> DeviceDefinition | None``  The definition called ``name``, or None.
    ``.save_definition(definition) -> None``  Insert, or replace the one with the same name.
    ``.delete_definition(name) -> bool``  Delete it; returns whether one existed.
``DeviceDefinitionService(repository, registry, host, on_change, connect_timeout)``  Stored
    definitions and their live instances. Keyword-only arguments.
    ``.list() -> Sequence[DeviceDefinition]``  Every stored definition.
    ``.get(name) -> DeviceDefinition``  The definition; DeviceDefinitionError if unknown.
    ``.create(definition) -> DeviceDefinition``  Validate and store a new definition; it is not
        instantiated. DeviceDefinitionError if the name is taken or invalid, the profile defines
        it, or its class cannot be imported.
    ``.update(definition) -> DeviceDefinition``  Validate and replace the stored one, keeping its
        ``created_at``; a live instance is not rebuilt. DeviceDefinitionError if unknown or
        invalid.
    ``.delete(name) -> None``  Remove the live instance, if any, then the definition;
        DeviceDefinitionError if unknown.
    ``.is_instantiated(name) -> bool``  Whether a live device from a definition is registered as
        ``name``.
    ``.instantiate(name, timeout) -> Any``  Build the device on the engine thread (connecting an
        ophyd-async one within ``connect_timeout``), register it and return it.
        DeviceDefinitionError if unknown, disabled, or registration is refused.
    ``.remove_instance(name) -> None``  Unregister the live device; DeviceDefinitionError if it is
        not a definition-made device.
    ``.instantiate_all_enabled() -> dict[str, str]``  Instantiate every enabled definition (at
        startup); returns name to error text for those that failed, and never raises for one.
``DeviceDefinitionError``  Raised as above; a ``ValueError`` whose message is fit for a caller.
"""

from qs.devices.models import DeviceDefinition
from qs.devices.repository import DeviceDefinitionRepository
from qs.devices.service import DeviceDefinitionError, DeviceDefinitionService

__all__ = [
    "DeviceDefinition",
    "DeviceDefinitionError",
    "DeviceDefinitionRepository",
    "DeviceDefinitionService",
]
