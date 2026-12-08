"""White-box tests of qs.api internals; the box's contract is tests/test_api_contract.py."""

from __future__ import annotations

from pathlib import Path


def test_device_max_depth_from_config_reaches_the_device_listing(tmp_path: Path) -> None:
    """A configured depth must change what a client sees, or the setting is a lie.

    It decides whether a client can see the signals INSIDE a detector or only its first rung,
    which is the first thing any device-configuration UI needs. Until 2026-09-11 the value was
    declared in config, named in cap:qserver-env, and read by nothing.
    """
    from ophyd import Component as Cpt
    from ophyd import Device, Signal

    from qs.api.describe import describe_devices
    from qs.registry import DeviceEntry

    class Inner(Device):
        leaf = Cpt(Signal, value=0)

    class Middle(Device):
        inner = Cpt(Inner, "")

    class Outer(Device):
        middle = Cpt(Middle, "")

    devices = {"det": DeviceEntry("det", Outer(name="det"), "profile")}

    # max_depth counts RUNGS OF COMPONENTS below the device, measured 2026-09-11 rather than
    # assumed: 0 publishes none, 1 publishes the children, 2 the grandchildren, and so on.
    assert "components" not in describe_devices(devices, max_depth=0)["det"]

    one = describe_devices(devices, max_depth=1)["det"]
    assert set(one["components"]) == {"middle"}
    assert "components" not in one["components"]["middle"], "depth 1 is one rung"

    three = describe_devices(devices, max_depth=3)["det"]
    assert "leaf" in three["components"]["middle"]["components"]["inner"]["components"], (
        "a raised depth must actually reach further into the tree"
    )
