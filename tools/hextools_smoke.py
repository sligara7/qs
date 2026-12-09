"""count and mv through qs on the simulated HEX beamline, with bluesky-queueserver-api's own client.

Used by tools/acceptance.sh hextools. Exits non-zero unless both items succeed, run one at a time,
count's run is in the sim's Tiled with queue_server.queue_item_uid in its start document, the run
list named the plan while it ran, and /api/info/ws streamed log records with levelno
(bluesky-queueserver parity, qs increment 1); and /api/qs/readings/ws showed the rotation stage's
readback following the move and its derived counts per revolution, with units, while refusing a
write (read-only device view, qs increment 2); and set_value moved the stage as a plan in the
history, was refused while another set held the lock, and stop_device stopped a long move part-way
(device actions through the queue, qs increment 3).
"""

import json
import os
import sys
import threading
import time

import httpx
import websockets.sync.client
from bluesky_queueserver_api import BPlan
from bluesky_queueserver_api.http import REManagerAPI
from tiled.client import from_uri

RM = REManagerAPI(http_server_uri=os.environ.get("QS_URL", "http://127.0.0.1:60610"), http_auth_provider=None)
RM.set_authorization_key(api_key=os.environ["QS_API_KEY"])
RM.queue_clear()
RM.history_clear()
for item in (BPlan("mv", "rot_motor", 5), BPlan("count", ["kinetix1", "rot_motor"], num=5, delay=0.2)):
    assert RM.item_add(item)["success"], item
log_records: list[dict] = []
listening = threading.Event()


def listen() -> None:
    url = os.environ.get("QS_URL", "http://127.0.0.1:60610").replace("http", "ws", 1)
    with websockets.sync.client.connect(f"{url}/api/info/ws?api_key={os.environ['QS_API_KEY']}") as ws:
        listening.set()
        while True:
            try:
                msg = json.loads(ws.recv(timeout=1))["msg"]
            except TimeoutError:
                continue
            if "log_message" in msg:
                log_records.append(msg["log_message"])


units: dict[str, str | None] = {}
readings: dict[str, list] = {}
refusals: list[str] = []
watching = threading.Event()
WATCH = ("rot_motor.user_readback", "rot_motor.encoder_counts_per_rev")


def watch() -> None:
    url = os.environ.get("QS_URL", "http://127.0.0.1:60610").replace("http", "ws", 1)
    with websockets.sync.client.connect(f"{url}/api/qs/readings/ws?api_key={os.environ['QS_API_KEY']}") as ws:
        for name in WATCH:
            ws.send(json.dumps({"subscribe": name}))
        ws.send(json.dumps({"set": "rot_motor.user_setpoint", "value": 99}))  # must be refused
        while True:
            try:
                msg = json.loads(ws.recv(timeout=1))["msg"]
            except TimeoutError:
                continue
            if "subscribed" in msg:
                units[msg["subscribed"]] = msg["units"]
                if len(units) == len(WATCH):
                    watching.set()
            for name, reading in msg.get("readings", {}).items():
                readings.setdefault(name, []).append(reading["value"])
            if "error" in msg:
                refusals.append(msg["error"])


# ---- increment 4: live rows streamed from Tiled, as hextools #151's live plots get them ------
live_rows: list[tuple[float, str]] = []
streamer, stream_error = None, None
try:
    from bluesky_tiled_plugins.streaming import TiledBestEffortStreamer

    container = from_uri(
        os.environ.get("TILED_URI", "http://127.0.0.1:8000"),
        api_key=os.environ.get("TILED_API_KEY", "secret"),
    )["hex"]["raw"]
    streamer = TiledBestEffortStreamer(container, out=lambda text: live_rows.append((time.time(), text)))
    streamer.disable_plots()
    streamer.start()
except Exception as exc:  # noqa: BLE001 - the measurement is whether this works at all
    stream_error = f"{type(exc).__name__}: {exc}"

threading.Thread(target=listen, daemon=True).start()
threading.Thread(target=watch, daemon=True).start()
listening.wait(10)
watching.wait(20)
RM.queue_start()
plan_names_seen: set[str] = set()
polls: list[float] = []
deadline = time.time() + 300
while (s := RM.status())["items_in_queue"] or s["manager_state"] != "idle":
    if time.time() > deadline:
        sys.exit(f"timed out waiting for the queue: {s}")
    plan_names_seen |= {r["plan_name"] for r in RM.re_runs("active")["run_list"] if "plan_name" in r}
    polls.append(time.time())
    if streamer is not None:
        streamer.process_events()
    time.sleep(0.1)
history = RM.history_get()["items"]
ok = True
previous_stop = None
for h in history:
    r = h["result"]
    overlap = previous_stop is not None and r["time_start"] < previous_stop
    print(
        f"{h['name']:6s} {r['exit_status']:8s} uids={r.get('run_uids', [])} "
        f"overlaps_previous={overlap} {r.get('msg', '')}"
    )
    ok &= r["exit_status"] == "success" and not overlap
    previous_stop = r["time_stop"]
runs = from_uri(
    os.environ.get("TILED_URI", "http://127.0.0.1:8000"), api_key=os.environ.get("TILED_API_KEY", "secret")
)["hex"]["raw"]
count = next(h for h in history if h["name"] == "count")
count_uid = count["result"]["run_uids"][0]
ok &= runs[count_uid].metadata["stop"]["exit_status"] == "success"
print("count run in Tiled:", count_uid[:8])
queue_server = runs[count_uid].metadata["start"].get("queue_server")
print("start doc queue_server:", queue_server, "| item uid:", count["item_uid"])
ok &= queue_server == {"queue_item_uid": count["item_uid"]}
gaps = [b - a for a, b in zip(polls, polls[1:], strict=False)]
print(
    f"count ran {count['result']['time_stop'] - count['result']['time_start']:.3f} s; "
    f"run list polled every {sum(gaps) / max(len(gaps), 1):.3f} s; "
    f"names seen while running: {sorted(plan_names_seen)}"
)
ok &= "count" in plan_names_seen  # the client reloads only when status run_list_uid moves
closed = RM.re_runs("closed")["run_list"]
print("/re/runs closed after the queue (last plan: count):", closed)
ok &= [(r.get("plan_name"), r["uid"]) for r in closed] == [("count", count_uid)]
print(f"log records on /api/info/ws: {len(log_records)}; e.g. {log_records[:1]}")
ok &= bool(log_records) and all(isinstance(r.get("levelno"), int) for r in log_records)
time.sleep(1)  # the last readings of the move
readback, per_rev = readings.get(WATCH[0], []), readings.get(WATCH[1], [])
print(f"units {units}; readback {len(readback)} readings, last {readback[-1:]}; counts/rev {per_rev[-1:]}")
print(f"write attempts refused: {len(refusals)} ({refusals[:1]})")
ok &= units == {WATCH[0]: "deg", WATCH[1]: "counts"}  # the stage's real .EGU, served by hex_sim
ok &= bool(readback) and abs(readback[-1] - 5) < 0.05 and not any(abs(v - 99) < 1 for v in readback)
ok &= per_rev[-1:] == [72000]
ok &= len(refusals) == 1 and "read-only" in refusals[0]

# ---- increment 3: device actions through the queue ---------------------------------------
api = httpx.Client(
    base_url=os.environ.get("QS_URL", "http://127.0.0.1:60610") + "/api",
    headers={"Authorization": f"ApiKey {os.environ['QS_API_KEY']}"},
    timeout=30,
)


def settle(entries: int) -> dict:
    deadline = time.time() + 60
    while len(api.get("/history/get").json()["items"]) < entries or RM.status()["manager_state"] != "idle":
        if time.time() > deadline:
            sys.exit("timed out waiting for a device action")
        time.sleep(0.2)
    return api.get("/history/get").json()["items"][-1]


reply = api.post("/qs/actions/set_value", json={"name": "rot_motor", "value": 10}).json()
entry = settle(len(history) + 1)
print(f"set_value 10: {reply['success']} -> history {entry['name']} {entry['result']['exit_status']}")
ok &= reply["success"] and entry["name"] == "qs_set_value" and entry["result"]["exit_status"] == "success"
time.sleep(0.5)
ok &= abs(readback[-1] - 10) < 0.05 if (readback := readings.get(WATCH[0], [])) else False

reply = api.post("/qs/actions/set_value", json={"name": "rot_motor", "value": 300}).json()
while RM.status()["re_state"] != "running":
    time.sleep(0.05)
time.sleep(1.0)
busy = api.post("/qs/actions/set_value", json={"name": "rot_motor", "value": 0}).json()
stopped = api.post("/qs/actions/stop_device", json={"name": "rot_motor"}).json()
entry = settle(len(history) + 2)
time.sleep(0.5)
where = readings[WATCH[0]][-1]
print(
    f"second set while moving: {busy.get('code')}; stop_device: {stopped['success']}; "
    f"stopped at {where:.2f} deg; "
    f"history {entry['name']} {entry['result']['exit_status']}"
)
ok &= reply["success"] and busy["success"] is False and busy.get("code") == "QS-ENGINE-BUSY"
ok &= stopped["success"] and 10 < where < 299 and entry["name"] == "qs_set_value"

if streamer is not None:
    streamer.process_events()
    streamer.disconnect()
during = [text for at, text in live_rows if at <= count["result"]["time_stop"] + 0.5]
print(f"live from Tiled: error={stream_error}; {len(live_rows)} lines, {len(during)} before count ended")
for _, text in live_rows[:14]:
    print("   |", text.rstrip()[:150])
ok &= stream_error is None and bool(during)
sys.exit(0 if ok and len(history) == 2 else 1)
