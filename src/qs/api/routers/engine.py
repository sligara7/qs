"""Run-engine and environment groups."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request

from qs.api.deps import Services, get_services, require_scope
from qs.api.payload import read_payload
from qs.api.responses import fail, fail_from, ok
from qs.engine import EngineHostError, EngineState
from qs.errors import ErrorCode

router = APIRouter(tags=["run engine"])


@router.post("/re/pause", dependencies=[Depends(require_scope("write:execute"))])
async def re_pause(request: Request, services: Services = Depends(get_services)) -> dict[str, Any]:
    payload = await read_payload(request)
    option = str(payload.get("option", "deferred"))
    if option not in {"deferred", "immediate"}:
        return fail(f"Invalid pause option {option!r}: use 'deferred' or 'immediate'")
    try:
        services.host.request_pause(defer=(option == "deferred"))
        return ok("")
    except Exception as exc:  # noqa: BLE001 - bluesky TransitionError etc.
        return fail_from(exc)


@router.post("/re/resume", dependencies=[Depends(require_scope("write:execute"))])
async def re_resume(services: Services = Depends(get_services)) -> dict[str, Any]:
    try:
        services.host.resume()
        return ok("")
    except EngineHostError as exc:
        return fail_from(exc)


@router.post("/re/abort", dependencies=[Depends(require_scope("write:execute"))])
async def re_abort(request: Request, services: Services = Depends(get_services)) -> dict[str, Any]:
    payload = await read_payload(request)
    try:
        services.host.abort(reason=str(payload.get("reason", "aborted over HTTP")))
        return ok("")
    except Exception as exc:  # noqa: BLE001
        return fail_from(exc)


@router.post("/re/stop", dependencies=[Depends(require_scope("write:execute"))])
async def re_stop(services: Services = Depends(get_services)) -> dict[str, Any]:
    try:
        services.host.stop()
        return ok("")
    except Exception as exc:  # noqa: BLE001
        return fail_from(exc)


@router.post("/re/halt", dependencies=[Depends(require_scope("write:execute"))])
async def re_halt(services: Services = Depends(get_services)) -> dict[str, Any]:
    try:
        services.host.halt()
        return ok("")
    except Exception as exc:  # noqa: BLE001
        return fail_from(exc)


@router.get("/re/metadata", dependencies=[Depends(require_scope("read:status"))])
async def re_metadata(services: Services = Depends(get_services)) -> dict[str, Any]:
    """RE.md filtered by the permitted keys, as bluesky-queueserver returns it (0cd5365, c9d0f1e).

    Answered under 're_metadata' (upstream's key) and 'metadata' (finch's client reads that)."""
    keys = list(services.config.get("engine", {}).get("permitted_re_metadata_keys") or [])
    if not keys:
        return fail("Permitted RE metadata keys are not set", re_metadata={}, metadata={})
    md = _filter_by_keys(services.host.engine_metadata(), keys)
    return ok("", re_metadata=md, metadata=md)


def _filter_by_keys(md: dict[str, Any], keys: list[str]) -> dict[str, Any]:
    """Keep what an absolute key path ('/versions', '/versions/bluesky') names; '/' keeps all."""
    if "/" in keys:
        return md
    wanted = {k.rstrip("/") for k in keys}

    def walk(d: dict[str, Any], prefix: str) -> dict[str, Any]:
        kept: dict[str, Any] = {}
        for key, value in d.items():
            path = f"{prefix}/{key}"
            if path in wanted:
                kept[key] = value
            elif isinstance(value, dict) and (inner := walk(value, path)):
                kept[key] = inner
        return kept

    return walk(md, "")


def _run_list(services: Services, option: str) -> list[dict[str, Any]]:
    """bluesky-queueserver's options: 'active' is every run of the current plan."""
    runs = services.host.run_list()
    if option == "open":
        return [r for r in runs if r["is_open"]]
    if option == "closed":
        return [r for r in runs if not r["is_open"]]
    return runs


@router.post("/re/runs", dependencies=[Depends(require_scope("read:status"))])
async def re_runs(request: Request, services: Services = Depends(get_services)) -> dict[str, Any]:
    payload = await read_payload(request)
    option = str(payload.get("option", "active"))
    if option not in {"active", "open", "closed"}:
        return fail(f"Invalid option {option!r}")
    return ok(
        "", run_list=_run_list(services, option), run_list_uid=services.status.snapshot()["run_list_uid"]
    )


@router.get("/re/runs/active", dependencies=[Depends(require_scope("read:status"))])
async def re_runs_active(services: Services = Depends(get_services)) -> dict[str, Any]:
    return ok(
        "", run_list=_run_list(services, "active"), run_list_uid=services.status.snapshot()["run_list_uid"]
    )


@router.get("/re/runs/open", dependencies=[Depends(require_scope("read:status"))])
async def re_runs_open(services: Services = Depends(get_services)) -> dict[str, Any]:
    return ok(
        "", run_list=_run_list(services, "open"), run_list_uid=services.status.snapshot()["run_list_uid"]
    )


@router.get("/re/runs/closed", dependencies=[Depends(require_scope("read:status"))])
async def re_runs_closed(services: Services = Depends(get_services)) -> dict[str, Any]:
    return ok(
        "", run_list=_run_list(services, "closed"), run_list_uid=services.status.snapshot()["run_list_uid"]
    )


# ---- environment (tolerated: the profile is loaded at startup) ----


@router.post("/environment/open", dependencies=[Depends(require_scope("write:execute"))])
async def environment_open(services: Services = Depends(get_services)) -> dict[str, Any]:
    if services.host.state in (EngineState.NO_ENGINE, EngineState.STARTING):
        return fail("No profile is loaded; qs loads its profile at startup", task_uid=None)
    return ok(
        "The RE environment already exists (qs loads the profile at startup).", task_uid=str(uuid.uuid4())
    )


@router.post("/environment/close", dependencies=[Depends(require_scope("write:execute"))])
@router.post("/environment/destroy", dependencies=[Depends(require_scope("write:execute"))])
async def environment_close(services: Services = Depends(get_services)) -> dict[str, Any]:
    if services.host.state in (EngineState.RUNNING, EngineState.PAUSED):
        return fail("A plan is running; the environment cannot be closed")
    return fail(
        "Closing the RE environment is not supported: qs keeps the profile loaded for the life of the "
        "process",
        code=ErrorCode.UNSUPPORTED,
    )


@router.post("/environment/update", dependencies=[Depends(require_scope("write:execute"))])
async def environment_update(services: Services = Depends(get_services)) -> dict[str, Any]:
    return fail(
        "Reloading the profile at runtime is not supported yet; restart the service",
        code=ErrorCode.UNSUPPORTED,
        task_uid=None,
    )
