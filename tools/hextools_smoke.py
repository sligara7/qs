"""count and mv through qs on the simulated HEX beamline, with bluesky-queueserver-api's own client.

Used by tools/acceptance.sh hextools. Exits non-zero unless both items succeed, run one at a time,
and count's run is in the sim's Tiled.
"""

import os
import sys
import time

from bluesky_queueserver_api import BPlan
from bluesky_queueserver_api.http import REManagerAPI
from tiled.client import from_uri

RM = REManagerAPI(http_server_uri=os.environ.get("QS_URL", "http://127.0.0.1:60610"), http_auth_provider=None)
RM.set_authorization_key(api_key=os.environ["QS_API_KEY"])
RM.queue_clear()
RM.history_clear()
for item in (BPlan("count", ["kinetix1"], num=3), BPlan("mv", "rot_motor", 5)):
    assert RM.item_add(item)["success"], item
RM.queue_start()
deadline = time.time() + 300
while (s := RM.status())["items_in_queue"] or s["manager_state"] != "idle":
    if time.time() > deadline:
        sys.exit(f"timed out waiting for the queue: {s}")
    time.sleep(1)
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
count_uid = history[0]["result"]["run_uids"][0]
ok &= runs[count_uid].metadata["stop"]["exit_status"] == "success"
print("count run in Tiled:", count_uid[:8])
sys.exit(0 if ok and len(history) == 2 else 1)
