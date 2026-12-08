"""Contract test for qs.diagnostics: one actionable line per fault (dec:open-logging-and-errors)."""

from __future__ import annotations

import io
import logging
from pathlib import Path

import pytest

from qs.diagnostics import CredentialMask, ExceptionSummary, TracebackPolicy, configure_logging, summarize
from qs.sources import IPythonProfileSource


def test_summarize_finds_the_root_cause_and_the_profile_frame(tmp_path: Path) -> None:
    profile = tmp_path / "startup"
    profile.mkdir()
    (profile / "00-engine.py").write_text("from bluesky.run_engine import RunEngine\nRE = RunEngine({})\n")
    (profile / "10-plans.py").write_text(
        "def helper():\n    raise TimeoutError('ca://XF:TEST{Det:1}HDF1:Capture')\n\n"
        "def broken_plan():\n    try:\n        helper()\n    except Exception as exc:\n"
        "        raise RuntimeError('wrapped by the plan') from exc\n    yield None\n"
    )
    ns = IPythonProfileSource(profile).load().namespace
    with pytest.raises(RuntimeError) as info:
        list(ns["broken_plan"]())
    summary = summarize(info.value)
    assert isinstance(summary, ExceptionSummary)
    assert summary.headline == f"{summary.root} (at {summary.where})"
    assert summary.root == "TimeoutError: ca://XF:TEST{Det:1}HDF1:Capture"
    assert summary.where == "10-plans.py:2 in helper"
    assert "Traceback" in summary.traceback


def test_traceback_policy_keeps_the_journal_to_one_line_per_fault() -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    handler.addFilter(TracebackPolicy(keep_tracebacks=False))
    log = logging.getLogger("qs.test.policy")
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False
    try:
        try:
            raise ValueError("bad PV name")
        except ValueError:
            log.exception("Run aborted")  # what bluesky does on every failed plan
    finally:
        log.removeHandler(handler)
    text = stream.getvalue()
    assert text.count("\n") == 1, text
    # the test module itself counts as "user code", so the frame is named too
    assert text.startswith("ERROR Run aborted — ValueError: bad PV name (at test_diagnostics_contract.py:")

    debug_stream = io.StringIO()
    configure_logging("DEBUG", stream=debug_stream)
    try:
        try:
            raise ValueError("bad PV name")
        except ValueError:
            logging.getLogger("qs.test.policy2").exception("Run aborted")
    finally:
        configure_logging("WARNING", stream=io.StringIO())  # leave the root quiet for other tests
    assert "Traceback (most recent call last)" in debug_stream.getvalue()


def test_credentials_in_urls_and_headers_never_reach_the_record() -> None:
    record = logging.LogRecord(
        "uvicorn.error", logging.INFO, __file__, 1,
        '%s - "WebSocket /api/status/ws?api_key=%s&x=1" [accepted] Authorization: ApiKey %s',
        ("127.0.0.1:5", "s3cret-key", "other-key"), None,
    )  # fmt: skip
    assert CredentialMask().filter(record) is True
    text = record.getMessage()
    assert "s3cret-key" not in text and "other-key" not in text
    assert "api_key=*******&x=1" in text and "ApiKey *******" in text
