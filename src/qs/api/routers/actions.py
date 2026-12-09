"""Device actions a client asks for (``req:qs-device-actions-through-queue``).

What hextools #151's ``RunEngineClient.set_value`` / ``stop_device`` need, without breaking the
queue's lock (``dec:queue-as-lock``; AJ chose 2026-12-09):

* ``POST /api/qs/actions/set_value`` ``{"name", "value", "wait"=true}`` runs the built-in plan
  ``qs_set_value`` once through the sequencer's execute path: only when nothing runs (refused with
  ``QS-ENGINE-BUSY`` otherwise), never enqueued, recorded in the history. The reply carries the
  item; its history entry says how the set ended. As with every queued item, a string value that
  names a device is passed as that device.
* ``POST /api/qs/actions/stop_device`` ``{"name"}`` calls the device's ``stop(success=True)`` at
  any time, a plan running or not: stopping only ever stops motion, as pause and abort do.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Request

from qs.api.auth import Principal
from qs.api.deps import Services, get_principal, get_services, require_scope
from qs.api.payload import read_payload
from qs.api.responses import fail, fail_from, ok
from qs.engine import EngineHostError
from qs.queue import QueueError, QueueItem
from qs.registry import RegistryError
from qs.sequencer import SequencerError

router = APIRouter(tags=["qs device actions"])


@router.post("/qs/actions/set_value", dependencies=[Depends(require_scope("write:execute"))])
async def set_value(
    request: Request,
    services: Services = Depends(get_services),
    principal: Principal = Depends(get_principal),
) -> dict[str, Any]:
    payload = await read_payload(request)
    name, wait = payload.get("name"), payload.get("wait", True)
    if not isinstance(name, str) or "value" not in payload or not isinstance(wait, bool):
        return fail("Payload must be {'name': str, 'value': ..., 'wait': bool (optional)}")
    try:
        device = services.registry.get_device(name)
    except RegistryError as exc:
        return fail(str(exc))
    if not callable(getattr(device, "set", None)):
        return fail(f"{name!r} cannot be set: it has no set()")
    item = QueueItem(
        name="qs_set_value",
        args=[name, payload["value"]],
        kwargs={"wait": wait},
        user=principal.name,
        user_group=principal.user_group,
    )
    try:
        services.queue.validate(item)
        services.sequencer.execute_now(item)
    except (QueueError, SequencerError) as exc:
        return fail_from(exc)
    return ok("", item=item.to_dict())


@router.post("/qs/actions/stop_device", dependencies=[Depends(require_scope("write:execute"))])
async def stop_device(request: Request, services: Services = Depends(get_services)) -> dict[str, Any]:
    payload = await read_payload(request)
    name = payload.get("name")
    if not isinstance(name, str):
        return fail("Payload must be {'name': str}")
    try:
        device = services.registry.get_device(name)
        await asyncio.to_thread(services.host.stop_device, device)
    except (RegistryError, EngineHostError) as exc:
        return fail(str(exc))
    except Exception as exc:  # noqa: BLE001 - the device's own stop failed; say so
        return fail_from(exc)
    return ok("", name=name)
