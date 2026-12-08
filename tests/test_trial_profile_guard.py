"""The hextools trial profile refuses anything that could reach a beamline host.

tools/hextools-sim-profile/startup/00-guard.py runs first in the trial profile. It must refuse a
non-loopback EPICS search list and refuse to resolve any non-loopback host name, so a profile that
hard-codes production names (hextools' Redis/Tiled hosts) cannot leave the machine.
"""

import subprocess
import sys
from pathlib import Path

GUARD = Path(__file__).parent.parent / "tools" / "hextools-sim-profile" / "startup" / "00-guard.py"
LOOPBACK = {
    "EPICS_CA_AUTO_ADDR_LIST": "NO",
    "EPICS_CA_ADDR_LIST": "127.0.0.1:5064 127.0.0.1:5075",
    "EPICS_PVA_AUTO_ADDR_LIST": "NO",
    "EPICS_PVA_ADDR_LIST": "127.0.0.1",
}


def run_guard(env: dict[str, str], then: str = "") -> subprocess.CompletedProcess[str]:
    code = f"import runpy; runpy.run_path({str(GUARD)!r});\n{then}"
    return subprocess.run(
        [sys.executable, "-c", code],
        env={"PATH": "/usr/bin:/bin", **env},
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_guard_refuses_a_non_loopback_host_name() -> None:
    r = run_guard(LOOPBACK, "import socket; socket.getaddrinfo('xf27id1-hex-redis1.nsls2.bnl.gov', 6380)")
    assert r.returncode != 0 and "refusing to resolve" in r.stderr


def test_guard_allows_loopback() -> None:
    r = run_guard(
        LOOPBACK,
        "import socket; socket.getaddrinfo('127.0.0.1', 8000); socket.getaddrinfo('localhost', 8000)",
    )
    assert r.returncode == 0, r.stderr


def test_guard_refuses_epics_search_beyond_loopback() -> None:
    r = run_guard({**LOOPBACK, "EPICS_CA_ADDR_LIST": "127.0.0.1:5064 192.0.2.255"})
    assert r.returncode != 0 and "EPICS_CA_ADDR_LIST" in r.stderr
    r = run_guard({**LOOPBACK, "EPICS_CA_AUTO_ADDR_LIST": "YES"})
    assert r.returncode != 0 and "EPICS_CA_AUTO_ADDR_LIST" in r.stderr
