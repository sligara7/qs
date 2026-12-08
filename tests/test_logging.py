"""Logging an operator can read from journalctl (dec:open-logging-and-errors, options A, C, E, B)."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from qs.engine import EngineHost, EventBus
from qs.persistence import InMemoryQueueRepository
from qs.queue import QueueItem, QueueService
from qs.registry import Registry
from qs.runtime import build_application, load_config
from qs.sequencer import Sequencer
from qs.sources import IPythonProfileSource

ROOT = Path(__file__).resolve().parent.parent
PROFILE = ROOT / "tests" / "profiles" / "minimal" / "startup"


def wait_for(predicate, timeout: float = 20.0) -> None:  # noqa: ANN001
    import time

    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        time.sleep(0.02)


def test_failed_plan_logs_one_actionable_headline(caplog: pytest.LogCaptureFixture) -> None:
    events = EventBus()
    host = EngineHost(events=events)
    host.start()
    try:
        load = host.load_source(IPythonProfileSource(PROFILE))
        registry = Registry()
        registry.load_from(load)
        queue = QueueService(InMemoryQueueRepository(), registry)
        seq = Sequencer(host=host, queue=queue, registry=registry, events=events, poll_interval=0.05)
        seq.start_thread()
        queue.add(QueueItem(name="failing_plan"))
        with caplog.at_level(logging.INFO, logger="qs"):
            seq.queue_start()
            wait_for(lambda: len(queue.history()) == 1 and not seq.queue_running)
        seq.close()
    finally:
        host.shutdown()

    errors = [r for r in caplog.records if r.levelno >= logging.ERROR and r.name == "qs.sequencer.sequencer"]
    assert len(errors) == 1, [r.getMessage() for r in errors]
    line = errors[0].getMessage()
    assert line.startswith("[QS-PLAN-FAIL] failing_plan ")
    assert "ValueError: this plan always fails" in line
    assert "(at 20-plans.py:21 in failing_plan)" in line
    assert line.endswith("; queue stopped, waiting for a human")
    assert errors[0].exc_info is None, "the traceback belongs at DEBUG, not in the headline"
    assert seq.last_error and seq.last_error.startswith("[QS-PLAN-FAIL]")
    infos = [r.getMessage() for r in caplog.records if r.name.startswith("qs.")]
    assert any(m.startswith("[queue] started") for m in infos)
    assert any(m.startswith("[engine] idle -> running") for m in infos)


def test_error_codes_reach_http_bodies(tmp_path: Path) -> None:
    config = load_config(
        env={"QSERVER_HTTP_SERVER_SINGLE_USER_API_KEY": "k"},
        overrides={
            "startup.startup_dir": str(PROFILE),
            "database.url": f"sqlite:///{tmp_path}/q.sqlite",
            "engine.capture_console": False,
        },
    )
    app = build_application(config, source=IPythonProfileSource(PROFILE))
    try:
        client = TestClient(app.app, headers={"Authorization": "ApiKey k"})
        body = client.post("/api/queue/start", json={}).json()
        assert (
            body["success"] is False and body["code"] == "QS-QUEUE-EMPTY" and body["msg"] == "Queue is empty."
        )
        body = client.post("/api/re/resume", json={}).json()
        assert body["success"] is False and body["code"] == "QS-ENGINE-BUSY"
        body = client.post("/api/lock", json={"lock_key": "k", "environment": True}).json()
        assert body["code"] == "QS-UNSUPPORTED"
        assert client.get("/api/status", headers={"Authorization": "ApiKey wrong"}).status_code == 401
    finally:
        app.close()
