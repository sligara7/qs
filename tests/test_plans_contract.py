"""Contract test for qs.plans: the plans qs offers beside the profile's (req:qs-device-actions-through-queue)."""

from __future__ import annotations

import time

from bluesky import RunEngine
from ophyd.sim import SynAxis

from qs.plans import BUILTIN_PLANS, qs_set_value, with_builtin_plans


def test_the_built_in_plans_are_offered_by_name() -> None:
    assert BUILTIN_PLANS == {"qs_set_value": qs_set_value}


def test_qs_set_value_sets_a_device_and_opens_no_run() -> None:
    engine, documents = RunEngine({}), []
    engine.subscribe(lambda name, doc: documents.append(name))
    motor = SynAxis(name="m")
    engine(qs_set_value(motor, 3.0))
    assert motor.readback.get() == 3.0
    assert documents == [], "a setting is not a measurement: no run, no documents"


def test_without_waiting_it_ends_once_the_set_has_started() -> None:
    engine, motor = RunEngine({}), SynAxis(name="slow", delay=1.0)
    started = time.monotonic()
    engine(qs_set_value(motor, 2.0, wait=False))
    assert time.monotonic() - started < 0.8, "it must not wait for a set that may never complete"
    deadline = time.monotonic() + 5
    while motor.readback.get() != 2.0 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert motor.readback.get() == 2.0


def test_built_ins_join_the_profile_plans_and_win_a_clash() -> None:
    def scan() -> None: ...

    def qs_set_value_imposter() -> None: ...

    merged = with_builtin_plans({"scan": scan, "qs_set_value": qs_set_value_imposter})
    assert merged == {"scan": scan, "qs_set_value": qs_set_value}
