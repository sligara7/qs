"""The finch operation list qs is tested against matches finch's live client spec.

tests/data/finch_httpserver_operations.json is a copy of the routes finch's queue-server client is
generated from. A copy is only useful while it matches finch: on 2026-12-08 qs's finch checks still
pointed at a finch file finch had deleted two months earlier (qs fact:qs-compat-checks-pinned-to-snapshots).
This test reads the live finch checkout ($FINCH_DIR, default ~/git_projects/finch) and fails when the
copy differs. Refresh with tools/refresh_finch_ops.py.
"""

import json
import os
from pathlib import Path

import pytest

FINCH = Path(os.environ.get("FINCH_DIR", "~/git_projects/finch")).expanduser()
SPEC = FINCH / "src" / "api" / "qServer" / "openapi.json"
COPY = Path(__file__).parent / "data" / "finch_httpserver_operations.json"


@pytest.mark.skipif(not SPEC.exists(), reason=f"no finch checkout at {FINCH} (set FINCH_DIR)")
def test_vendored_finch_operations_match_live_finch() -> None:
    spec = json.loads(SPEC.read_text())
    live = {
        (m.upper(), p)
        for p, v in spec["paths"].items()
        for m in v
        if m in ("get", "post", "put", "delete", "patch")
    }
    copy = {(o["method"], o["path"]) for o in json.loads(COPY.read_text())["operations"]}
    assert copy == live, (
        f"finch's client spec moved: only in finch {sorted(live - copy)}, only in qs's copy {sorted(copy - live)}; "
        "run tools/refresh_finch_ops.py, then make qs serve what is new"
    )
