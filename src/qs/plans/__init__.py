"""Built-in plans: what qs offers beside the profile's plans (``req:qs-device-actions-through-queue``).

Every device write a client asks for runs as one of these, through the queue and its lock
(``dec:queue-as-lock``), so it is serialised with the profile's plans and kept in the history.

Contract
--------
Accepts: devices (already resolved from their names by the registry) and values.
Returns: bluesky plans; the RunEngine runs them like any other.
Raises: what the device's ``set`` raises, at run time.
Emits: no documents: these plans open no run.

``BUILTIN_PLANS``  ``{name: plan}`` for every built-in plan; the composition root adds them to the
    registry beside the profile's, and a built-in wins a name clash.
``with_builtin_plans(plans) -> dict[str, Any]``  ``plans`` (the profile's) plus ``BUILTIN_PLANS``;
    a built-in wins a clash, and the shadowed name is logged as a warning.
``qs_set_value(device, value, wait) -> Generator[Any, Any, None]``  ``bps.abs_set(device, value)``,
    waiting for the set to finish unless ``wait`` is False (then it ends once the set has started).
"""

from qs.plans.builtin import qs_set_value, with_builtin_plans

BUILTIN_PLANS = with_builtin_plans({})

__all__ = ["BUILTIN_PLANS", "qs_set_value", "with_builtin_plans"]
