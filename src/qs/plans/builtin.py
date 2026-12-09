"""The plans qs itself offers, beside the profile's."""

from __future__ import annotations

import logging
from collections.abc import Generator, Mapping
from typing import Any

import bluesky.plan_stubs as bps


def qs_set_value(device: Any, value: Any, wait: bool = True) -> Generator[Any, Any, None]:
    """Set ``device`` to ``value`` through the RunEngine; no run is opened.

    With ``wait`` False the plan ends once the set has started: for a set whose completion is
    not the point, such as a camera's ``Acquire`` in continuous mode.
    """
    yield from bps.abs_set(device, value, wait=wait)


logger = logging.getLogger(__name__)


def with_builtin_plans(plans: Mapping[str, Any]) -> dict[str, Any]:
    """The profile's ``plans`` plus qs's built-in ones; a built-in wins a clash, which is logged."""
    builtins = {"qs_set_value": qs_set_value}
    for name in sorted(set(plans) & set(builtins)):
        logger.warning("[startup] the profile's plan %r is shadowed by qs's built-in plan of that name", name)
    return {**plans, **builtins}
