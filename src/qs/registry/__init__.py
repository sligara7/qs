"""The Registry: in-memory catalogue of plans and devices (``cmp:registry``).

Contract
--------
Accepts: a profile's ``LoadResult`` (qs.sources), and devices that Device Definitions create at
    runtime.
Returns: plans and devices by name, and plan factories with device names resolved to objects.
Raises: ``RegistryError`` for an unknown plan, device or component, and for any change to a device
    the profile defined.
Emits: nothing. Every method is thread-safe.

``DeviceEntry(name, device, origin)``  One registered device; ``origin`` is ``"profile"`` or
    ``"definition"`` (created from a stored Device Definition).
``Registry()``  An empty catalogue.
    ``.load_from(result) -> None``  Replace the profile's plans and devices with ``result``'s;
        devices from definitions are kept.
    ``.plans() -> Mapping[str, PlanFactory]``  A copy of every plan, by name.
    ``.devices() -> Mapping[str, DeviceEntry]``  A copy of every device entry, by name.
    ``.get_plan(name) -> PlanFactory``  The plan called ``name``; RegistryError if unknown.
    ``.get_device(name) -> Any``  The device called ``name``; a path walks into it as hextools
        #151 writes one: ``.attr`` for a component, ``[n]`` for a DeviceVector child, ``['key']``
        for a DeviceMap child (``panda1.pulse[1].width``). RegistryError if the device or a step
        is unknown or the path is malformed.
    ``.has_device(name) -> bool``  Whether ``get_device(name)`` would succeed.
    ``.add_device(name, device) -> None``  Register a definition-made device, replacing one of the
        same origin; RegistryError if the profile defines ``name``.
    ``.remove_device(name) -> Any``  Unregister a definition-made device and return it;
        RegistryError if unknown or defined by the profile.
    ``.resolve(plan_name, args, kwargs) -> Callable[[], Generator[Any, Any, Any]]``  A zero-argument
        factory for the plan generator. Every string in ``args``/``kwargs`` (recursively through
        lists, tuples and dicts) naming a device or component is replaced by that object, as
        bluesky-queueserver does. RegistryError if the plan is unknown.
``RegistryError``  Raised as above; its message is fit to return to a caller.
"""

from qs.registry.registry import DeviceEntry, Registry, RegistryError

__all__ = ["DeviceEntry", "Registry", "RegistryError"]
