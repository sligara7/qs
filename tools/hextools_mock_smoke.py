"""The hextools profile in mock mode served by qs, for GUI work without a beamline or a sim.

Used by tools/acceptance.sh hextools-mock (qs increment 4, req:qs-mock-profile-for-gui-work). Exits
non-zero unless /api/qs/readings/ws showed sim_x's readback following a set_value and the photon
shutter's status and derived is_open following an open and a close, each run as a plan in the
history, and, with the front-end shutter opened the same way, hextools' tomo_dark_flat on the mock kinetix1 finished with its runs in the history.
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

URL = os.environ.get("QS_URL", "http://127.0.0.1:60610")
KEY = os.environ["QS_API_KEY"]
WATCH = ("sim_x.user_readback", "photon_shutter.status", "photon_shutter.is_open")
readings: dict[str, list] = {name: [] for name in WATCH}
watching = threading.Event()


def watch() -> None:
    with websockets.sync.client.connect(
        f"{URL.replace('http', 'ws', 1)}/api/qs/readings/ws?api_key={KEY}"
    ) as ws:
        for name in WATCH:
            ws.send(json.dumps({"subscribe": name}))
        acked = 0
        while True:
            try:
                msg = json.loads(ws.recv(timeout=1))["msg"]
            except TimeoutError:
                continue
            if "subscribed" in msg:
                acked += 1
                if acked == len(WATCH):
                    watching.set()
            for name, reading in msg.get("readings", {}).items():
                if name in readings:
                    readings[name].append(reading["value"])


threading.Thread(target=watch, daemon=True).start()
assert watching.wait(30), "the readings websocket never acknowledged the subscriptions"

api = httpx.Client(base_url=f"{URL}/api", headers={"Authorization": f"Apikey {KEY}"}, timeout=30)
RM = REManagerAPI(http_server_uri=URL, http_auth_provider=None)
RM.set_authorization_key(api_key=KEY)
RM.queue_clear()
RM.history_clear()


def settle(entries: int, timeout: float = 60) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        history = RM.history_get()["items"]
        if len(history) >= entries and RM.status()["manager_state"] == "idle":
            return history[-1]
        time.sleep(0.2)
    raise AssertionError(f"history never reached {entries} entries")


def acted(name: str, value: object, entries: int) -> bool:
    reply = api.post("/qs/actions/set_value", json={"name": name, "value": value}).json()
    entry = settle(entries)
    status = entry["result"]["exit_status"]
    print(f"set_value {name}={value!r}: {reply['success']} -> history {entry['name']} {status}")
    return reply["success"] and entry["name"] == "qs_set_value" and status == "success"


ok = acted("sim_x", 2.5, 1)
time.sleep(0.5)
ok &= acted("photon_shutter", "Open", 2)
time.sleep(0.5)
opened = list(readings["photon_shutter.status"]), list(readings["photon_shutter.is_open"])
ok &= acted("photon_shutter", "Close", 3)
time.sleep(0.5)
print(f"sim_x readback: {readings['sim_x.user_readback'][:1]} .. {readings['sim_x.user_readback'][-1:]}")
print(
    f"photon_shutter status {readings['photon_shutter.status']}, is_open {readings['photon_shutter.is_open']}"
)
ok &= bool(readings["sim_x.user_readback"]) and abs(readings["sim_x.user_readback"][-1] - 2.5) < 1e-6
ok &= "Open" in opened[0] and True in opened[1]
ok &= readings["photon_shutter.status"][-1] != "Open" and readings["photon_shutter.is_open"][-1] is False

# hextools plans never open the front-end (PPS) shutter themselves; the operator does.
ok &= acted("fe_shutter", "Open", 4)
plan = BPlan(
    "tomo_dark_flat", ["kinetix1"], 0.01, num_dark_images=2, num_flat_images=2, restart_preview=False
)
assert RM.item_add(plan)["success"]
RM.queue_start()
entry = settle(5, timeout=180)
runs = entry["result"].get("run_uids", [])
print(f"tomo_dark_flat kinetix1: {entry['result']['exit_status']}, runs {runs}")
if entry["result"]["exit_status"] != "success":
    print(entry["result"].get("msg"), entry["result"].get("traceback", "")[-1500:])
ok &= entry["result"]["exit_status"] == "success" and len(runs) >= 1

print("hextools-mock smoke:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
