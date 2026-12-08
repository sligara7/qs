"""Live readings of devices and signals, read-only (``req:qs-read-only-device-readings``).

What hextools #151's ``RunEngineClient.subscribe_reading`` / ``fetch_units`` need, over HTTP:

* ``/api/qs/readings/ws`` — after authenticating as the other sockets do, the client sends
  ``{"subscribe": <name>}`` or ``{"unsubscribe": <name>}``; ``<name>`` is a registry path
  (``rot_motor.user_readback``, ``panda1.pulse[1].width``). qs answers ``{"subscribed", "units"}``
  or ``{"unsubscribed"}``; after a name's ``subscribed`` (never before it, so units come first) it
  sends ``{"readings": {<name>: <reading>, ...}}``, starting with the current one: the latest reading
  of each name at most every ``MIN_PERIOD`` seconds, so a fast signal (an MCA spectrum) cannot
  flood a client. Any other message is refused with ``{"error"}`` and does nothing.
* ``GET /api/qs/readings/units?name=<name>`` — the units of that reading, or ``null``.

Read-only by construction: the only calls this module makes on a device are the engine host's
``subscribe_reading`` (subscribe and clear_sub) and ``fetch_units`` (describe). Nothing here can
write, so nothing here needs the queue's lock.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect

from qs.api.deps import Services, get_services, require_scope
from qs.api.responses import fail, ok
from qs.api.routers.ws import _authenticate
from qs.api.streams import json_safe
from qs.engine import EngineHostError
from qs.registry import RegistryError

router = APIRouter(tags=["qs readings"])

MIN_PERIOD = 0.1  # seconds between batches sent to one client

_VERBS = {"subscribe", "unsubscribe"}
_ONLY = "this channel is read-only: send only {'subscribe': name} or {'unsubscribe': name}"


@router.get("/qs/readings/units", dependencies=[Depends(require_scope("read:resources"))])
async def reading_units(name: str, services: Services = Depends(get_services)) -> dict[str, Any]:
    try:
        obj = services.registry.get_device(name)
    except RegistryError as exc:
        return fail(str(exc))
    return ok("", name=name, units=await asyncio.to_thread(services.host.fetch_units, obj))


@router.websocket("/qs/readings/ws")
async def readings_ws(ws: WebSocket) -> None:
    services: Services = ws.app.state.services
    await ws.accept()
    if not await _authenticate(ws, services):
        return
    loop = asyncio.get_running_loop()
    latest: dict[str, Any] = {}
    pending = asyncio.Event()
    stops: dict[str, Callable[[], None]] = {}
    watching: set[str] = set()  # set BEFORE subscribing: the current reading arrives during the call
    acked: set[str] = set()  # a name's readings are held until its 'subscribed' has gone out

    def arrived(name: str, reading: dict[str, Any]) -> None:  # on this socket's loop
        if name in watching:
            latest[name] = reading
            pending.set()

    async def send(msg: dict[str, Any]) -> None:
        await ws.send_text(json.dumps({"time": time.time(), "msg": json_safe(msg)}))

    async def sender() -> None:
        while True:
            await pending.wait()
            pending.clear()
            batch = {name: latest.pop(name) for name in list(latest) if name in acked}
            if batch:
                await send({"readings": batch})
            await asyncio.sleep(MIN_PERIOD)

    async def subscribe(name: str) -> None:
        obj = obj_of(name)
        if name not in stops:
            watching.add(name)

            def on_reading(reading: dict[str, Any]) -> None:  # on the RunEngine's loop: hand it on only
                loop.call_soon_threadsafe(arrived, name, reading)

            try:
                stops[name] = await asyncio.to_thread(services.host.subscribe_reading, obj, on_reading)
            except BaseException:
                watching.discard(name)
                raise
        await send({"subscribed": name, "units": await asyncio.to_thread(services.host.fetch_units, obj)})
        acked.add(name)
        pending.set()  # release what arrived meanwhile, the current reading among it

    def obj_of(name: str) -> Any:
        return services.registry.get_device(name)

    async def unsubscribe(name: str) -> None:
        stop = stops.pop(name, None)
        watching.discard(name)
        acked.discard(name)
        latest.pop(name, None)
        if stop is not None:
            await asyncio.to_thread(stop)
        await send({"unsubscribed": name})

    sending = asyncio.create_task(sender())
    try:
        while True:
            try:
                request = json.loads(await ws.receive_text())
            except json.JSONDecodeError:
                await send({"error": _ONLY})
                continue
            if not (isinstance(request, dict) and len(request) == 1 and set(request) <= _VERBS):
                await send({"error": _ONLY, "request": request})
                continue
            ((verb, name),) = request.items()
            try:
                await (subscribe(str(name)) if verb == "subscribe" else unsubscribe(str(name)))
            except (RegistryError, EngineHostError) as exc:
                await send({"error": str(exc), "request": request})
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        sending.cancel()
        for stop in list(stops.values()):
            await asyncio.to_thread(stop)
