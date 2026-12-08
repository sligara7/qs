"""Regenerate tests/data/finch_httpserver_operations.json from a finch checkout.

    python tools/refresh_finch_ops.py [FINCH_DIR]   # default $FINCH_DIR or ~/git_projects/finch

Reads finch's src/api/qServer/openapi.json (the bluesky-httpserver API finch's client is generated
from) and records which finch commit it came from, so the copy qs tests against names its source.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

finch = Path(
    sys.argv[1] if len(sys.argv) > 1 else os.environ.get("FINCH_DIR", "~/git_projects/finch")
).expanduser()
spec = json.loads((finch / "src/api/qServer/openapi.json").read_text())
sha, date = subprocess.run(
    ["git", "-C", str(finch), "log", "-1", "--format=%h %ad", "--date=short"],
    capture_output=True,
    text=True,
    check=True,
).stdout.split()
ops = sorted(
    (
        {"method": m.upper(), "path": p}
        for p, v in spec["paths"].items()
        for m in v
        if m in ("get", "post", "put", "delete", "patch")
    ),
    key=lambda o: (o["path"], o["method"]),
)
out = {
    "source": (
        f"finch src/api/qServer/openapi.json @ {sha} ({date}), "
        f"title {spec['info']['title']} {spec['info'].get('version', '')}"
    ).strip(),
    "operations": ops,
    "websockets": ["/api/status/ws", "/api/info/ws", "/api/console_output/ws"],
}
target = Path(__file__).parent.parent / "tests" / "data" / "finch_httpserver_operations.json"
target.write_text(json.dumps(out, indent=2) + "\n")
print(f"{len(ops)} operations from {out['source']} -> {target}")
