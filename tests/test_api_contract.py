"""ver:http-api-contract, ver:finch-openapi-compat, ver:device-progress-stream (websocket leg).

Drives the FastAPI app with a real RunEngine on the engine thread, simulated devices, and a
SQLite queue. No IOCs.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import time
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from qs.api import (
    AuthenticationError,
    Authenticator,
    Credential,
    EventBroadcaster,
    LogStream,
    Principal,
    Services,
    SingleKeyAuthenticator,
    create_app,
)
from qs.engine import EventBus, EventKind
from qs.runtime import Application, build_application, load_config
from qs.sources import IPythonProfileSource

PROFILE = Path(__file__).parent / "profiles" / "minimal" / "startup"
FINCH_OPS = json.loads((Path(__file__).parent / "data" / "finch_httpserver_operations.json").read_text())
API_KEY = "test-key-0123456789"


def wait_for(predicate, timeout: float = 15.0, interval: float = 0.02) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting for condition")
        time.sleep(interval)


@pytest.fixture(scope="module")
def application(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Application]:
    tmp = tmp_path_factory.mktemp("api")
    config = load_config(
        env={"QSERVER_HTTP_SERVER_SINGLE_USER_API_KEY": API_KEY, "QS_STREAM_DEVICE_PROGRESS": "1"},
        overrides={"database.url": f"sqlite:///{tmp / 'qs.sqlite'}", "engine.capture_console": True},
    )
    app = build_application(config, source=IPythonProfileSource(PROFILE))
    try:
        yield app
    finally:
        app.close()


@pytest.fixture
def client(application: Application) -> Iterator[TestClient]:
    with TestClient(application.app, headers={"Authorization": f"Apikey {API_KEY}"}) as c:
        # Start every test from an empty, stopped queue and an idle engine.
        c.post("/api/queue/clear")
        c.post("/api/history/clear")
        yield c


def status(client: TestClient) -> dict:
    return client.get("/api/status").json()


# ---- authentication ----------------------------------------------------------------


def test_an_authenticator_turns_credentials_into_principals() -> None:
    auth: Authenticator = SingleKeyAuthenticator("k")
    assert auth.mode == "SINGLE_USER_API_KEY"
    header = Credential.from_headers_and_query({"Authorization": "ApiKey k"}, {})
    assert header == Credential("apikey", "k")
    assert Credential.from_headers_and_query({}, {"api_key": "k"}) == Credential("query", "k")
    who = auth.authenticate(header)
    assert isinstance(who, Principal) and not who.is_anonymous
    with pytest.raises(AuthenticationError) as refused:
        auth.authenticate(Credential.none())
    assert refused.value.status_code == 401
    assert SingleKeyAuthenticator(None, allow_anonymous=True).authenticate(Credential.none()).is_anonymous
    with pytest.raises(ValueError):
        SingleKeyAuthenticator(None)
    made = SingleKeyAuthenticator.from_environment({})
    assert made.generated and len(made.api_key) == 64, "no key and no anonymous access: one is made"


def test_create_app_serves_the_services_it_is_given(application: Application) -> None:
    services: Services = application.services
    app = create_app(services, allow_origins=["http://finch.test"], smoke_page=False)
    with TestClient(app, headers={"Authorization": f"Apikey {API_KEY}"}) as c:
        reply = c.get("/api/status", headers={"Origin": "http://finch.test"})
        assert reply.json()["items_in_queue"] == len(services.queue)
        assert reply.headers["access-control-allow-origin"] == "http://finch.test"
        assert c.get("/").status_code == 404, "smoke_page=False leaves the smoke page out"


def test_the_broadcaster_hands_filtered_events_to_asyncio_and_drops_the_oldest() -> None:
    bus = EventBus()
    broadcaster = EventBroadcaster(bus, max_queue=2)

    async def scenario() -> list[int]:
        async with broadcaster.subscribe(lambda e: e.kind is EventKind.QUEUE_STATE) as queue:
            bus.emit(EventKind.ITEM_STARTED, item_uid="x")  # filtered out
            for n in range(3):
                bus.emit(EventKind.QUEUE_STATE, n=n)
            await asyncio.sleep(0.05)
            return [queue.get_nowait().payload["n"] for _ in range(queue.qsize())]

    assert asyncio.run(scenario()) == [1, 2]


def test_auth_header_query_and_refusal(application: Application) -> None:
    with TestClient(application.app) as c:
        assert c.get("/api/status").status_code == 401
        assert c.get("/api/status", headers={"Authorization": "Apikey wrong"}).status_code == 401
        assert c.get("/api/status", headers={"Authorization": f"Apikey {API_KEY}"}).status_code == 200
        assert c.get("/api/status", headers={"Authorization": f"ApiKey {API_KEY}"}).status_code == 200
        assert c.get("/api/status", headers={"Authorization": f"Bearer {API_KEY}"}).status_code == 200
        assert c.get(f"/api/status?api_key={API_KEY}").status_code == 200
        assert c.get("/api/ping").status_code == 200, "ping needs no credential"
        who = c.get("/api/auth/whoami", headers={"Authorization": f"Apikey {API_KEY}"}).json()
        assert who["uuid"] == "single_user" and who["api_keys"][0]["first_eight"] == API_KEY[:8]
        scopes = c.get("/api/auth/scopes", headers={"Authorization": f"Apikey {API_KEY}"}).json()["scopes"]
        assert "write:queue" in scopes


# ---- contract coverage -----------------------------------------------------------------


def test_every_finch_operation_exists(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    served = {(m.upper(), p) for p, ops in spec["paths"].items() for m in ops if m.upper() != "HEAD"}
    missing = [
        (o["method"], o["path"]) for o in FINCH_OPS["operations"] if (o["method"], o["path"]) not in served
    ]
    assert not missing, f"routes finch's client calls but qs does not serve: {missing}"


def test_status_document_has_finch_fields(client: TestClient) -> None:
    s = status(client)
    for key in (
        "msg", "items_in_queue", "items_in_history", "running_item_uid", "manager_state",
        "queue_stop_pending", "queue_autostart_enabled", "worker_environment_exists",
        "worker_environment_state", "worker_background_tasks", "re_state", "ip_kernel_state",
        "ip_kernel_captured", "pause_pending", "run_list_uid", "plan_queue_uid", "plan_history_uid",
        "devices_existing_uid", "plans_existing_uid", "devices_allowed_uid", "plans_allowed_uid",
        "plan_queue_mode", "task_results_uid", "lock_info_uid", "lock",
    ):  # fmt: skip
        assert key in s, key
    assert s["manager_state"] == "idle" and s["re_state"] == "idle" and s["worker_environment_exists"] is True
    assert s["plan_queue_mode"] == {"loop": False, "ignore_failures": False}
    assert s["lock"] == {"environment": False, "queue": False}
    # The profile's own subscribers are visible, and the service added none (dec:no-service-document-consumers).
    subs = s["qs"]["engine_subscribers"]
    assert "start" in subs and subs["start"], subs
    assert all(not n.startswith("qs.") for names in subs.values() for n in names)


def test_plans_and_devices_allowed(client: TestClient) -> None:
    plans = client.get("/api/plans/allowed").json()
    assert plans["success"] and "count" in plans["plans_allowed"] and "slow_plan" in plans["plans_allowed"]
    slow = plans["plans_allowed"]["slow_plan"]
    assert slow["properties"]["is_generator"] is True
    assert [p["name"] for p in slow["parameters"]] == ["mot", "n", "dwell"]
    assert slow["parameters"][1]["default"] == "3"
    devices = client.get("/api/devices/allowed").json()
    motor = devices["devices_allowed"]["motor"]
    assert motor["is_movable"] and motor["is_readable"] and motor["classname"] == "SynAxis"
    assert "readback" in motor["components"]
    assert client.get("/api/plans/existing").json()["plans_existing"].keys() == plans["plans_allowed"].keys()
    assert client.get("/api/permissions/get").json()["success"]


# ---- queue operations --------------------------------------------------------------------


def test_queue_add_get_move_remove(client: TestClient) -> None:
    r = client.post(
        "/api/queue/item/add", json={"item": {"item_type": "plan", "name": "count", "args": [["det"]]}}
    ).json()
    assert r["success"] and r["qsize"] == 1 and r["item"]["user"] == "single_user" and r["item"]["item_uid"]
    a = r["item"]["item_uid"]
    r = client.post(
        "/api/queue/item/add", json={"item": {"name": "count", "args": [["det"]]}, "pos": "front"}
    ).json()
    b = r["item"]["item_uid"]
    q = client.get("/api/queue/get").json()
    assert [i["item_uid"] for i in q["items"]] == [b, a] and q["running_item"] == {}
    assert client.request("GET", "/api/queue/item/get", json={"uid": a}).json()["item"]["item_uid"] == a
    # finch main fetches single items by path (not in httpserver's spec); honoured as an alias.
    assert client.get(f"/api/queue/item/{a}").json()["item"]["item_uid"] == a
    assert client.get("/api/queue/item/no-such-uid").json()["success"] is False
    r = client.post("/api/queue/item/move", json={"uid": b, "pos_dest": "back"}).json()
    assert r["success"] and [i["item_uid"] for i in client.get("/api/queue/get").json()["items"]] == [a, b]
    r = client.post(
        "/api/queue/item/update",
        json={"item": {"item_uid": a, "name": "count", "args": [["det"]], "kwargs": {"num": 7}}},
    ).json()
    assert r["success"] and r["item"]["kwargs"] == {"num": 7}
    r = client.post("/api/queue/item/remove", json={"uid": b}).json()
    assert r["success"] and r["qsize"] == 1 and r["item"]["item_uid"] == b
    bad = client.post("/api/queue/item/add", json={"item": {"name": "no_such_plan"}}).json()
    assert bad["success"] is False and "Unknown plan" in bad["msg"]
    batch = client.post(
        "/api/queue/item/add/batch",
        json={
            "items": [
                {"name": "count", "args": [["det"]]},
                # Was {"name": "count"} until 2026-09-11, which bp.count cannot run — it requires
                # detectors. qs accepted it then and failed at execution; it is refused now.
                {"name": "count", "args": [["det"]], "kwargs": {"num": 3}},
            ]
        },
    ).json()
    assert batch["success"] and batch["qsize"] == 3
    uids = [i["item_uid"] for i in batch["items"]]
    r = client.post("/api/queue/item/remove/batch", json={"uids": uids}).json()
    assert r["success"] and r["qsize"] == 1
    assert client.post("/api/queue/clear").json()["success"] and status(client)["items_in_queue"] == 0


def test_run_lists_follow_bluesky_queueserver(client: TestClient) -> None:
    """'active' is every run of the current plan, open or closed; each names its plan."""
    client.post(
        "/api/queue/item/add", json={"item": {"name": "count", "args": [["det"]], "item_type": "plan"}}
    )
    client.post("/api/queue/start")
    wait_for(lambda: status(client)["items_in_history"] == 1 and status(client)["manager_state"] == "idle")
    active = client.get("/api/re/runs/active").json()["run_list"]
    assert [(r["plan_name"], r["is_open"]) for r in active] == [("count", False)]
    assert client.get("/api/re/runs/closed").json()["run_list"] == active
    assert client.get("/api/re/runs/open").json()["run_list"] == []
    assert client.post("/api/re/runs", json={"option": "active"}).json()["run_list"] == active


def test_run_list_uid_changes_whenever_the_run_list_does(client: TestClient) -> None:
    """bluesky-queueserver-api reloads /re/runs only when status run_list_uid changes, so the uid
    must move when a run opens and when it closes, not only when the plan ends."""
    seen: list[tuple[str, list]] = []
    client.post(
        "/api/queue/item/add",
        json={"item": {"name": "count", "args": [["det"]], "kwargs": {"num": 6, "delay": 0.2}}},
    )
    client.post("/api/queue/start")
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        uid = status(client)["run_list_uid"]
        runs = client.get("/api/re/runs/active").json()["run_list"]
        if not seen or seen[-1][0] != uid:
            seen.append((uid, [(r.get("plan_name"), r["is_open"]) for r in runs]))
        if status(client)["items_in_history"] == 1 and status(client)["manager_state"] == "idle":
            break
        time.sleep(0.05)
    assert [("count", True)] in [lists for _, lists in seen], seen
    assert seen[-1][1] == [("count", False)], seen


def test_re_metadata_is_filtered_by_the_permitted_keys(application: Application) -> None:
    """bluesky-queueserver 0cd5365/c9d0f1e: the keys filter what is RETURNED; default /scan_id,
    /versions; nested values stay JSON; an empty list is refused. 're_metadata' is upstream's
    key, 'metadata' finch's."""
    md = application.services.host.engine.md
    md["operator"], md["detector"] = "night shift", {"gain": 2, "mode": "fast"}

    def get(keys: list[str] | None) -> dict:
        services = application.services
        if keys is not None:
            engine = {**services.config["engine"], "permitted_re_metadata_keys": keys}
            services = dataclasses.replace(services, config={**services.config, "engine": engine})
        with TestClient(create_app(services), headers={"Authorization": f"Apikey {API_KEY}"}) as c:
            return c.get("/api/re/metadata").json()

    try:
        default = get(None)
        assert default["success"] and default["metadata"] == default["re_metadata"]
        assert set(default["re_metadata"]) <= {"scan_id", "versions"}
        assert isinstance(default["re_metadata"]["versions"], dict), "nested values are not stringified"
        everything = get(["/"])["re_metadata"]
        assert everything["operator"] == "night shift" and everything["detector"] == {
            "gain": 2,
            "mode": "fast",
        }
        assert get(["/detector/gain"])["re_metadata"] == {"detector": {"gain": 2}}
        refused = get([])
        assert refused["success"] is False and "not set" in refused["msg"]
    finally:
        del md["operator"], md["detector"]


def test_items_run_only_after_start_and_stop_on_failure(client: TestClient) -> None:
    client.post(
        "/api/queue/item/add", json={"item": {"name": "count", "args": [["det"]], "kwargs": {"num": 2}}}
    )
    client.post("/api/queue/item/add", json={"item": {"name": "failing_plan"}})
    client.post("/api/queue/item/add", json={"item": {"name": "count", "args": [["det"]]}})
    time.sleep(0.3)
    assert status(client)["items_in_history"] == 0, "nothing runs before queue/start"
    assert client.post("/api/queue/start").json()["success"]
    wait_for(lambda: status(client)["items_in_history"] == 2)
    wait_for(lambda: status(client)["manager_state"] == "idle")
    hist = client.get("/api/history/get").json()["items"]
    assert hist[0]["result"]["exit_status"] == "success" and len(hist[0]["result"]["run_uids"]) == 1
    assert hist[1]["result"]["exit_status"] == "fail" and "always fails" in hist[1]["result"]["msg"]
    s = status(client)
    assert s["items_in_queue"] == 1 and s["qs"]["last_error"]
    assert client.post("/api/queue/stop").json()["success"] is False, "queue is already stopped"
    assert client.post("/api/queue/start").json()["success"]
    wait_for(lambda: status(client)["items_in_history"] == 3)


def test_pause_resume_abort_over_http(client: TestClient) -> None:
    # scan opens a run (slow_plan does not), so /api/re/runs has something to report while paused.
    client.post("/api/queue/item/add", json={"item": {"name": "scan", "args": [["det"], "motor", -1, 1, 40]}})
    client.post("/api/queue/start")
    wait_for(lambda: status(client)["re_state"] == "running")
    time.sleep(0.5)
    assert client.post("/api/re/pause", json={"option": "immediate"}).json()["success"]
    wait_for(lambda: status(client)["manager_state"] == "paused")
    assert status(client)["re_state"] == "paused"
    runs = client.post("/api/re/runs", json={"option": "active"}).json()
    assert runs["success"] and len(runs["run_list"]) == 1 and runs["run_list"][0]["is_open"]
    run_uid = runs["run_list"][0]["uid"]
    assert isinstance(run_uid, str) and len(run_uid) >= 32, "active run must report its start uid"
    assert client.post("/api/re/resume").json()["success"]
    wait_for(lambda: status(client)["re_state"] == "running")
    assert client.post("/api/re/abort", json={"reason": "test"}).json()["success"]
    wait_for(lambda: status(client)["items_in_history"] == 1)
    assert client.get("/api/history/get").json()["items"][0]["result"]["exit_status"] == "abort"
    wait_for(lambda: status(client)["manager_state"] == "idle")
    assert client.post("/api/re/resume").json()["success"] is False, "nothing to resume"


def test_execute_now_and_autostart(client: TestClient) -> None:
    r = client.post("/api/queue/item/execute", json={"item": {"name": "count", "args": [["det"]]}}).json()
    assert r["success"]
    wait_for(lambda: status(client)["items_in_history"] == 1)
    assert client.post("/api/queue/autostart", json={"enable": True}).json()["success"]
    client.post("/api/queue/item/add", json={"item": {"name": "count", "args": [["det"]]}})
    wait_for(lambda: status(client)["items_in_history"] == 2)
    assert status(client)["queue_autostart_enabled"] is True
    client.post("/api/queue/autostart", json={"enable": False})
    client.post("/api/queue/stop")


# ---- tolerated and unsupported groups ------------------------------------------------------


def test_tolerated_and_unsupported_routes_answer_honestly(client: TestClient) -> None:
    env = client.post("/api/environment/open").json()
    assert env["success"] and "task_uid" in env
    assert client.post("/api/environment/close").json()["success"] is False
    lock = client.post("/api/lock", json={"lock_key": "k", "environment": True}).json()
    assert lock["success"] is False and lock["lock_info"]["queue"] is False
    assert client.get("/api/lock/info").json()["success"]
    fn = client.post("/api/function/execute", json={"item": {"name": "f"}}).json()
    assert fn["success"] is False and "plans only" in fn["msg"]
    assert client.post("/api/script/upload", json={"script": "x=1"}).json()["success"] is False
    task = client.request("GET", "/api/task/status", json={"task_uid": "abc"}).json()
    assert task["success"] and task["status"] == "completed"
    assert client.post("/api/kernel/interrupt").json()["success"] is False
    assert (
        client.post("/api/queue/mode/set", json={"mode": {"ignore_failures": True}}).json()["success"]
        is False
    )
    assert client.post("/api/queue/mode/set", json={"mode": {"loop": False}}).json()["success"]
    assert client.get("/api/config/get").json()["config"]["http"]["port"] == 60610


# ---- console -------------------------------------------------------------------------------


def test_console_output_captures_prints(client: TestClient, application: Application) -> None:
    # pytest replaces sys.stdout per test, so exercise the capture's own entry point here;
    # the stdout tee itself is covered by test_console_tee_wraps_stdout.
    application.services.console.feed("smoke-console-marker\n")
    wait_for(lambda: "smoke-console-marker" in client.get("/api/console_output").json()["text"])
    uid = client.get("/api/console_output/uid").json()["console_output_uid"]
    upd = client.request("GET", "/api/console_output_update", json={"last_msg_uid": "x"}).json()
    assert upd["last_msg_uid"] == uid and any(
        "smoke-console-marker" in m["msg"] for m in upd["console_output_msgs"]
    )


# ---- websockets ----------------------------------------------------------------------------


def test_status_websocket_streams_status(client: TestClient) -> None:
    with client.websocket_connect(f"/api/status/ws?api_key={API_KEY}") as ws:
        first = ws.receive_json()
        assert first["manager_state"] in {"idle", "executing_queue"} and "plan_queue_uid" in first


def test_websocket_auth_modes(application: Application) -> None:
    from starlette.websockets import WebSocketDisconnect

    with TestClient(application.app) as c:
        with c.websocket_connect("/api/status/ws") as ws:  # 'message' mode
            ws.send_text(json.dumps({"type": "auth", "api_key": API_KEY}))
            assert "manager_state" in ws.receive_json()
        with (
            pytest.raises(WebSocketDisconnect) as info,
            c.websocket_connect("/api/status/ws?api_key=wrong") as ws,
        ):
            ws.receive_json()
        assert info.value.code == 4401


def test_info_websocket_streams_device_progress(client: TestClient) -> None:
    with client.websocket_connect(f"/api/info/ws?api_key={API_KEY}") as ws:
        first = ws.receive_json()
        assert "status" in first["msg"] and "time" in first
        client.post(
            "/api/queue/item/execute",
            json={"item": {"name": "slow_plan", "args": ["motor"], "kwargs": {"n": 2, "dwell": 0.05}}},
        )
        progress: list[dict] = []
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            m = ws.receive_json()
            if "device_progress" in m["msg"]:
                progress.append(m["msg"]["device_progress"])
                # Stop only when BOTH have been seen: a status reporting itself done, and the
                # completed message that closes the wait. They arrive in that order and the
                # assertions below want both, so breaking on either one alone loses the other.
                saw_done = any(e.get("done") for p in progress for e in p.get("statuses", {}).values())
                if saw_done and any(p.get("completed") for p in progress):
                    break
        updates = [p for p in progress if not p.get("completed")]
        assert updates, progress
        entries = [entry for p in updates for entry in p["statuses"].values()]
        assert entries and any(e.get("done") for e in entries), progress
        assert {"name", "current", "target", "fraction", "time_elapsed", "time_remaining", "done"} <= set(
            entries[0]
        )
        assert "motor" in {name for p in updates for name in p["statuses"]}, (
            "the map is keyed by device name, which is the point of carrying it"
        )
        assert any(p.get("completed") for p in progress)
    wait_for(lambda: status(client)["items_in_history"] == 1)


def test_log_records_stream_on_the_info_websocket(client: TestClient, application: Application) -> None:
    """bluesky-queueserver c0366e5/c6e1754: records under 'log_message', with levelno to filter on;
    credentials masked; the transport's own records never streamed (they would feed themselves)."""
    stream = LogStream(application.services.events)
    stream.install()
    try:
        with client.websocket_connect(f"/api/info/ws?api_key={API_KEY}") as ws:
            ws.receive_json()
            logging.getLogger("uvicorn.error").warning("transport line")
            logging.getLogger("bluesky.test").warning("detector cold, key=%s", "?api_key=leaky")
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                m = ws.receive_json()["msg"]
                if "log_message" in m:
                    break
            record = m["log_message"]
    finally:
        stream.uninstall()
    assert record["name"] == "bluesky.test", "the transport's line must not come first, or at all"
    assert record["level"] == "WARNING" and record["levelno"] == logging.WARNING
    assert record["message"] == "detector cold, key=?api_key=*******"
    assert {"time", "module", "lineno"} <= set(record)


@pytest.fixture
def watched(application: Application) -> Iterator[tuple]:
    """An ophyd-async signal and one derived from it, registered as a device definition would be."""
    from ophyd_async.core import derived_signal_r, soft_signal_rw

    host, registry = application.services.host, application.services.registry
    eres = soft_signal_rw(float, 0.005, name="eres", units="deg")

    def per_rev(eres: float) -> int:
        return round(360 / eres)

    counts = derived_signal_r(per_rev, derived_units="counts", eres=eres)
    counts.set_name("counts_per_rev")
    for signal in (eres, counts):
        host.run_on_engine_loop(signal.connect(), timeout=10)
        registry.add_device(signal.name, signal)

    def put(value: float) -> None:
        async def setting() -> None:
            await eres.set(value)

        host.run_on_engine_loop(setting(), timeout=10)

    def value() -> float:
        return host.run_on_engine_loop(eres.get_value(), timeout=10)

    try:
        yield eres, counts, put, value
    finally:
        for signal in (eres, counts):
            registry.remove_device(signal.name)


def _next(ws, key: str, deadline: float = 10.0) -> dict:
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        msg = ws.receive_json()["msg"]
        if key in msg:
            return msg
    raise AssertionError(f"no {key!r} message")


def test_readings_websocket_watches_and_never_writes(client: TestClient, watched) -> None:
    """req:qs-read-only-device-readings: hextools #151's subscribe_reading/fetch_units over HTTP."""
    eres, counts, put, value = watched
    with client.websocket_connect(f"/api/qs/readings/ws?api_key={API_KEY}") as ws:
        ws.send_json({"subscribe": "eres"})
        assert _next(ws, "subscribed") == {"subscribed": "eres", "units": "deg"}
        ws.send_json({"subscribe": "counts_per_rev"})
        assert _next(ws, "subscribed")["units"] == "counts"
        latest: dict = {}
        while set(latest) != {"eres", "counts_per_rev"}:
            latest.update(_next(ws, "readings")["readings"])
        assert latest["eres"]["value"] == 0.005 and latest["counts_per_rev"]["value"] == 72000
        put(0.01)
        while latest["counts_per_rev"]["value"] != 36000:
            latest.update(_next(ws, "readings")["readings"])

        for attempt in (
            {"set": "eres", "value": 1.0},
            {"put": {"eres": 1.0}},
            {"subscribe": "eres", "value": 2},
        ):
            ws.send_json(attempt)
            assert "only" in _next(ws, "error")["error"]
        ws.send_json({"subscribe": "no_such_device"})
        assert "no_such_device" in _next(ws, "error")["error"]
        ws.send_json({"subscribe": "motor"})  # a sync ophyd SynAxis
        assert "cannot be watched" in _next(ws, "error")["error"]
        ws.send_json({"unsubscribe": "eres"})
        assert _next(ws, "unsubscribed") == {"unsubscribed": "eres"}
    assert value() == 0.01, "nothing on the channel wrote to the device"
    units = client.get("/api/qs/readings/units", params={"name": "counts_per_rev"}).json()
    assert units["success"] and units["units"] == "counts"
    assert client.get("/api/qs/readings/units", params={"name": "nope"}).json()["success"] is False


def test_an_array_reading_arrives_as_numbers(client: TestClient, application: Application) -> None:
    """hextools #151 watches spectra (GERM_MCA): an array must reach the client as a list."""
    import numpy as np
    from ophyd_async.core import Array1D, soft_signal_rw

    host, registry = application.services.host, application.services.registry
    mca = soft_signal_rw(Array1D[np.float64], np.array([1.0, 2.5, 4.0]), name="mca")
    host.run_on_engine_loop(mca.connect(), timeout=10)
    registry.add_device("mca", mca)
    try:
        with client.websocket_connect(f"/api/qs/readings/ws?api_key={API_KEY}") as ws:
            ws.send_json({"subscribe": "mca"})
            _next(ws, "subscribed")
            assert _next(ws, "readings")["readings"]["mca"]["value"] == [1.0, 2.5, 4.0]
    finally:
        registry.remove_device("mca")


# ---- device actions through the queue (req:qs-device-actions-through-queue) ---------------


def _history(client: TestClient) -> list[dict]:
    return client.get("/api/history/get").json()["items"]


def test_set_value_runs_once_as_a_plan_and_is_recorded(client: TestClient, application: Application) -> None:
    assert "qs_set_value" in client.get("/api/plans/allowed").json()["plans_allowed"]
    reply = client.post("/api/qs/actions/set_value", json={"name": "motor", "value": 2.5}).json()
    assert reply["success"], reply
    wait_for(lambda: len(_history(client)) == 1 and status(client)["manager_state"] == "idle")
    (entry,) = _history(client)
    assert (entry["name"], entry["item_uid"]) == ("qs_set_value", reply["item"]["item_uid"])
    assert entry["result"]["exit_status"] == "success"
    assert application.services.registry.get_device("motor").readback.get() == 2.5
    assert status(client)["items_in_queue"] == 0, "it never entered the queue"


def test_set_value_is_refused_while_anything_runs(client: TestClient) -> None:
    client.post(
        "/api/queue/item/add",
        json={"item": {"name": "slow_plan", "args": ["motor"], "kwargs": {"n": 3, "dwell": 0.3}}},
    )
    client.post("/api/queue/start")
    wait_for(lambda: status(client)["re_state"] == "running")
    refused = client.post("/api/qs/actions/set_value", json={"name": "motor", "value": 9}).json()
    assert refused["success"] is False and refused["code"] == "QS-ENGINE-BUSY"
    wait_for(lambda: status(client)["manager_state"] == "idle" and len(_history(client)) == 1)
    assert [h["name"] for h in _history(client)] == ["slow_plan"], "nothing was set behind the plan's back"


class _Brake:
    name = "brake"

    def __init__(self) -> None:
        self.stops: list[bool] = []

    def stop(self, success: bool = False) -> None:
        self.stops.append(success)


def test_stop_device_is_allowed_even_while_a_plan_runs(client: TestClient, application: Application) -> None:
    brake, registry = _Brake(), application.services.registry
    registry.add_device("brake", brake)
    try:
        client.post(
            "/api/queue/item/add",
            json={"item": {"name": "slow_plan", "args": ["motor"], "kwargs": {"n": 3, "dwell": 0.3}}},
        )
        client.post("/api/queue/start")
        wait_for(lambda: status(client)["re_state"] == "running")
        assert client.post("/api/qs/actions/stop_device", json={"name": "brake"}).json()["success"]
        assert brake.stops == [True], "stop(success=True), as the RunEngine stops devices when it pauses"
        wait_for(lambda: status(client)["manager_state"] == "idle")
    finally:
        registry.remove_device("brake")


def test_actions_refuse_what_cannot_be_set_or_stopped(client: TestClient, application: Application) -> None:
    registry = application.services.registry
    registry.add_device("brake", _Brake())  # stops, but has no set()
    registry.add_device("plaque", object())  # neither
    try:
        for name, why in (("no_such_device", "no_such_device"), ("brake", "cannot be set")):
            reply = client.post("/api/qs/actions/set_value", json={"name": name, "value": 1}).json()
            assert reply["success"] is False and why in reply["msg"], reply
        reply = client.post("/api/qs/actions/stop_device", json={"name": "plaque"}).json()
        assert reply["success"] is False and "cannot be stopped" in reply["msg"], reply
        assert _history(client) == [], "nothing refused ever reached the engine"
    finally:
        registry.remove_device("brake")
        registry.remove_device("plaque")


def test_console_websocket(client: TestClient, application: Application) -> None:
    with client.websocket_connect(f"/api/console_output/ws?api_key={API_KEY}") as ws:
        application.services.console.feed("ws-console-marker\n")
        for _ in range(20):
            m = ws.receive_json()
            if "ws-console-marker" in m["msg"]:
                break
        else:
            raise AssertionError("console line not streamed")


def test_console_tee_wraps_stdout() -> None:
    import io
    import sys

    from qs.api import ConsoleCapture
    from qs.engine import EventBus

    fake = io.StringIO()
    saved = sys.stdout
    sys.stdout = fake
    try:
        capture = ConsoleCapture(EventBus())
        capture.install()
        print("tee-marker")
        capture.uninstall()
    finally:
        sys.stdout = saved
    assert "tee-marker" in fake.getvalue(), "original stream still receives output"
    assert "tee-marker" in capture.text()


# ---- device definitions (qs extension) ------------------------------------------------------


def test_device_definition_crud_and_use_in_plan(client: TestClient) -> None:
    r = client.post(
        "/api/qs/devices",
        json={"name": "m2", "class_path": "ophyd.sim.SynAxis", "kwargs": {"delay": 0}, "instantiate": True},
    ).json()
    assert r["success"], r
    assert r["definition"]["instantiated"] and r["definition"]["device"]["classname"] == "SynAxis"
    assert "m2" in client.get("/api/devices/allowed").json()["devices_allowed"]
    listed = client.get("/api/qs/devices").json()
    assert [d["name"] for d in listed["definitions"]] == ["m2"] and "motor" in listed["profile_devices"]
    # Use it in a plan through the queue.
    r = client.post(
        "/api/queue/item/execute",
        json={"item": {"name": "slow_plan", "args": ["m2"], "kwargs": {"n": 1, "dwell": 0.01}}},
    ).json()
    assert r["success"]
    wait_for(lambda: status(client)["items_in_history"] == 1)
    assert client.get("/api/history/get").json()["items"][0]["result"]["exit_status"] == "success"
    # Profile devices are read-only; bad classes are refused honestly.
    assert (
        client.post("/api/qs/devices", json={"name": "motor", "class_path": "ophyd.sim.SynAxis"}).json()[
            "success"
        ]
        is False
    )
    assert (
        client.post("/api/qs/devices", json={"name": "x", "class_path": "nope.Nope"}).json()["success"]
        is False
    )
    r = client.put(
        "/api/qs/devices/m2", json={"class_path": "ophyd.sim.SynAxis", "kwargs": {"delay": 0.01}}
    ).json()
    assert r["success"] and r["definition"]["kwargs"] == {"delay": 0.01} and r["definition"]["instantiated"]
    assert client.post("/api/qs/devices/m2/remove").json()["definition"]["instantiated"] is False
    assert "m2" not in client.get("/api/devices/allowed").json()["devices_allowed"]
    assert client.delete("/api/qs/devices/m2").json()["success"]
    assert client.get("/api/qs/devices/m2").json()["success"] is False


def test_status_shows_the_synced_experiment(client: TestClient, application: Application) -> None:
    # nslsii sync-experiment writes these keys into the profile's RE.md; qs shows them read-only.
    host = application.services.host

    class RedisLikeMapping(Mapping):  # what redis_json_dict hands back for nested values
        def __init__(self, data: dict) -> None:
            self._data = data

        def __getitem__(self, key: str):
            return self._data[key]

        def __iter__(self):
            return iter(self._data)

        def __len__(self) -> int:
            return len(self._data)

    proposal = RedisLikeMapping({"pi_name": "A. Sligar"})
    host.call(
        lambda: host.engine.md.update(
            {"data_session": "pass-314159", "cycle": "2026-3", "proposal": proposal}
        )
    )
    qs_section = status(client)["qs"]
    assert qs_section["experiment"]["data_session"] == "pass-314159"
    assert qs_section["experiment"]["proposal"] == {"pi_name": "A. Sligar"}  # serialised as a plain dict
    assert qs_section["require_synced_experiment"] is False
    host.call(lambda: [host.engine.md.pop(k, None) for k in ("data_session", "cycle", "proposal")])


# ---- the stall alarm: it says so, it never acts ----------------------------------------


def _reporter(host, *, stall_after: float, now):
    from qs.api import StatusReporter
    from qs.persistence import InMemoryQueueRepository
    from qs.queue import QueueService
    from qs.registry import Registry
    from qs.sequencer import Sequencer

    registry = Registry()
    queue = QueueService(InMemoryQueueRepository(), registry)
    sequencer = Sequencer(queue=queue, registry=registry, host=host, events=host._events)  # noqa: SLF001
    return StatusReporter(
        host=host,
        queue=queue,
        sequencer=sequencer,
        registry=registry,
        stall_after=stall_after,
        clock=now,
    )


class _FakeHost:
    """Only what StatusReporter reads of a host, so the clock is the thing under test."""

    def __init__(self) -> None:
        from qs.engine import EngineState, EventBus

        self._events = EventBus()
        self.state = EngineState.RUNNING
        self._total = 0

    def collected_events(self):
        return {"runs": [], "total": self._total}

    def collect(self, n: int = 1) -> None:
        self._total += n


def test_a_running_plan_that_collects_nothing_is_called_stalled(caplog) -> None:
    """req:stalled-plan-is-noticed. The alarm says so; nothing is aborted."""
    import logging

    clock = [1000.0]
    host = _FakeHost()
    reporter = _reporter(host, stall_after=60.0, now=lambda: clock[0])

    assert reporter._progress_and_stall()["plan_stalled"] is False  # noqa: SLF001
    clock[0] += 59
    assert reporter._progress_and_stall()["plan_stalled"] is False, "59 s is not yet a stall"  # noqa: SLF001
    clock[0] += 2
    with caplog.at_level(logging.WARNING, logger="qs.api.status"):
        progress = reporter._progress_and_stall()  # noqa: SLF001
    assert progress["plan_stalled"] is True
    assert progress["seconds_since_progress"] >= 60
    assert any("not stopping it" in r.getMessage() for r in caplog.records), (
        "the log line must say qs is not acting, so nobody waits for it to"
    )


def test_the_alarm_clears_and_re_arms_when_data_starts_arriving_again(caplog) -> None:
    import logging

    clock = [1000.0]
    host = _FakeHost()
    reporter = _reporter(host, stall_after=60.0, now=lambda: clock[0])
    clock[0] += 61
    assert reporter._progress_and_stall()["plan_stalled"] is True  # noqa: SLF001

    host.collect()
    assert reporter._progress_and_stall()["plan_stalled"] is False  # noqa: SLF001
    clock[0] += 61
    caplog.clear()  # count only the SECOND episode's lines
    with caplog.at_level(logging.WARNING, logger="qs.api.status"):
        for _ in range(4):  # a websocket rebuilds status about once a second
            assert reporter._progress_and_stall()["plan_stalled"] is True  # noqa: SLF001
    lines = [r for r in caplog.records if "not stopping it" in r.getMessage()]
    assert len(lines) == 1, "one line per stall episode, not one per status poll"


def test_an_idle_engine_is_never_stalled() -> None:
    """A queue with nothing running has not stopped making progress; it has nothing to make."""
    from qs.engine import EngineState

    clock = [1000.0]
    host = _FakeHost()
    host.state = EngineState.IDLE
    reporter = _reporter(host, stall_after=1.0, now=lambda: clock[0])
    clock[0] += 3600
    progress = reporter._progress_and_stall()  # noqa: SLF001
    assert progress["plan_stalled"] is False
    assert progress["seconds_since_progress"] is None


# ---- the configured device tree depth reaches the route ------------------------------


def test_the_running_service_passes_its_configured_depth_through(tmp_path: Path) -> None:
    """The value has to survive the trip from config to the route, not just exist in both."""
    from qs.runtime import build_application, load_config

    config = load_config(
        env={"QS_STARTUP_DIR": str(PROFILE), "QS_DATABASE_URL": f"sqlite:///{tmp_path}/q.db"}
    )
    config.startup.device_max_depth = 5
    app = build_application(config)
    try:
        assert app.services.device_max_depth == 5
    finally:
        app.close()


# ---- a client's death changes nothing (req:qs-outlives-its-gui) ----------------------------

_DOOMED_CLIENT = """
import json, sys, time
import httpx, websockets.sync.client as ws
url, key = sys.argv[1], sys.argv[2]
socks = [ws.connect(url.replace("http", "ws") + f"/api/{p}/ws?api_key={key}") for p in ("status", "info", "console_output")]
h = {"Authorization": f"ApiKey {key}"}
httpx.post(url + "/api/queue/item/add", headers=h,
           json={"item": {"name": "slow_plan", "args": ["motor"], "kwargs": {"n": 6, "dwell": 0.3}}})
httpx.post(url + "/api/queue/start", headers=h)
print("started", flush=True)
while True:
    for s in socks:
        try:
            s.recv(timeout=0.05)
        except TimeoutError:
            pass
"""


def test_a_client_killed_mid_plan_changes_nothing(tmp_path: Path) -> None:
    """A GUI that dies hard (SIGKILL: no close frames, no goodbyes) while a plan runs: the plan
    still finishes with its cleanup, and the next client to attach sees how it ended."""
    import signal
    import subprocess
    import sys

    import httpx

    from tests._live_server import live_server

    with live_server(tmp_path, api_key=API_KEY) as (application, url):
        doomed = subprocess.Popen(
            [sys.executable, "-c", _DOOMED_CLIENT, url, API_KEY], stdout=subprocess.PIPE, text=True
        )
        try:
            assert doomed.stdout.readline().strip() == "started"
            wait_for(lambda: application.services.host.state.value == "running")
            doomed.send_signal(signal.SIGKILL)
            doomed.wait(10)
        finally:
            if doomed.poll() is None:
                doomed.kill()
        assert application.services.host.state.value == "running", "the plan did not notice"
        wait_for(lambda: application.services.host.state.value == "idle", timeout=30)
        headers = {"Authorization": f"Apikey {API_KEY}"}
        (entry,) = httpx.get(f"{url}/api/history/get", headers=headers).json()["items"]
        assert (entry["name"], entry["result"]["exit_status"]) == ("slow_plan", "success")
        with TestClient(application.app, headers=headers) as fresh:
            assert fresh.get("/api/status").json()["manager_state"] == "idle"
            with fresh.websocket_connect(f"/api/status/ws?api_key={API_KEY}") as ws:
                assert ws.receive_json()["items_in_history"] == 1
