"""Refuse anything that could leave this machine: loopback names and EPICS only."""

import os
import socket

for var, want in (("EPICS_CA_AUTO_ADDR_LIST", "NO"), ("EPICS_PVA_AUTO_ADDR_LIST", "NO")):
    if os.environ.get(var) != want:
        raise RuntimeError(f"{var} must be {want} (source hex_sim scripts/env.sh)")
for var in ("EPICS_CA_ADDR_LIST", "EPICS_PVA_ADDR_LIST"):
    hosts = {entry.split(":")[0] for entry in os.environ.get(var, "").split()}
    if not hosts or hosts - {"127.0.0.1"}:
        raise RuntimeError(f"{var} must list only 127.0.0.1, got {os.environ.get(var)!r}")

_getaddrinfo = socket.getaddrinfo


def _loopback_only(host, *args, **kwargs):
    if host not in (None, "", "localhost", "127.0.0.1", "::1") and not str(host).startswith("127."):
        raise OSError(f"qs-hex151 guard: refusing to resolve {host!r} (sim test is loopback only)")
    return _getaddrinfo(host, *args, **kwargs)


socket.getaddrinfo = _loopback_only
