"""Configuration at the Runtime box's boundary (``cmp:runtime``, ``cap:qserver-env``).

``load_config`` is the whole reason an operator can move from bluesky-queueserver without
relearning how to configure anything, so the part worth pinning is the PRECEDENCE — file,
then environment, then command line — and the promise that the variables qs cannot honour
are reported rather than silently ignored (``dec:replaces-queueserver``).

``env`` is always passed explicitly: a test that read the real environment would pass or fail
depending on whose shell ran it.
"""

from __future__ import annotations

import io
import json
import logging
import signal
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from qs.runtime import Application, Config, build_application, list_plans, load_config, main

PROFILE = Path(__file__).parent / "profiles" / "minimal" / "startup"


def write_config(tmp_path, text: str) -> str:
    path = tmp_path / "qs.yml"
    path.write_text(text)
    return str(path)


def test_the_defaults_are_what_the_docs_say() -> None:
    config = load_config(env={})
    assert config.startup.kind == "ipython"
    assert config.database.url == "sqlite:///qs.sqlite"
    assert (config.http.host, config.http.port) == ("127.0.0.1", 60610)
    assert config.http.allow_anonymous is False
    assert config.engine.stream_device_progress is False
    assert config.config_path is None


# ---- the file -------------------------------------------------------------------------


def test_a_yaml_file_is_applied_and_recorded(tmp_path) -> None:
    path = write_config(
        tmp_path,
        """
        startup:
          kind: bits
          startup_module: my_instrument.startup
        http:
          port: 8080
          allow_origins: ["https://finch.example"]
        engine:
          stream_device_progress: true
        """,
    )
    config = load_config(config_path=path, env={})
    assert config.startup.kind == "bits"
    assert config.startup.startup_module == "my_instrument.startup"
    assert config.http.port == 8080
    assert config.http.allow_origins == ["https://finch.example"]
    assert config.engine.stream_device_progress is True
    assert config.config_path == path


def test_the_file_may_also_be_named_by_QSERVER_CONFIG(tmp_path) -> None:
    path = write_config(tmp_path, "http:\n  port: 9999\n")
    assert load_config(env={"QSERVER_CONFIG": path}).http.port == 9999


def test_a_config_file_that_is_not_there_is_reported(tmp_path) -> None:
    with pytest.raises(FileNotFoundError, match="Config file not found"):
        load_config(config_path=str(tmp_path / "absent.yml"), env={})


def test_an_unknown_key_is_refused_rather_than_ignored(tmp_path) -> None:
    """A typo in a config file must not read as a default."""
    path = write_config(tmp_path, "http:\n  prot: 8080\n")
    with pytest.raises(ValueError, match="Unknown config key http.prot"):
        load_config(config_path=path, env={})


def test_a_section_that_is_not_a_mapping_is_refused(tmp_path) -> None:
    path = write_config(tmp_path, "http: 8080\n")
    with pytest.raises(ValueError, match="must be a mapping"):
        load_config(config_path=path, env={})


def test_an_empty_file_leaves_the_defaults_standing(tmp_path) -> None:
    assert load_config(config_path=write_config(tmp_path, ""), env={}).http.port == 60610


# ---- the environment -------------------------------------------------------------------


def test_the_queueserver_variables_an_operator_already_has_are_honoured() -> None:
    config = load_config(
        env={
            "QSERVER_HTTP_SERVER_SINGLE_USER_API_KEY": "secret-key-value",
            "QSERVER_HTTP_SERVER_ALLOW_ANONYMOUS_ACCESS": "yes",
            "QSERVER_HTTP_SERVER_ALLOW_ORIGINS": "https://a.example https://b.example",
            "QSERVER_HTTP_SERVER_RESPONSE_BYTESIZE_LIMIT": "1000",
            "QSERVER_PERMITTED_RE_METADATA_KEYS": "proposal:cycle",
        }
    )
    assert config.http.api_key == "secret-key-value"
    assert config.http.allow_anonymous is True
    assert config.http.allow_origins == ["https://a.example", "https://b.example"]
    assert config.http.response_bytesize_limit == 1000
    assert config.engine.permitted_re_metadata_keys == ["proposal", "cycle"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1", True), ("true", True), ("YES", True), ("on", True), ("0", False), ("no", False), ("", False)],
)
def test_a_boolean_variable_reads_the_spellings_operators_actually_type(value: str, expected: bool) -> None:
    config = load_config(env={"QS_STREAM_DEVICE_PROGRESS": value})
    assert config.engine.stream_device_progress is expected


def test_naming_a_startup_directory_or_module_also_picks_the_kind() -> None:
    assert load_config(env={"QS_STARTUP_DIR": "/srv/profile"}).startup.kind == "ipython"
    assert load_config(env={"QS_STARTUP_MODULE": "inst.startup"}).startup.kind == "bits"


def test_the_variables_qs_cannot_honour_are_reported_not_dropped() -> None:
    """HTTP only, and the queue is the lock — so these have nowhere to go. Say so."""
    config = load_config(
        env={
            "QSERVER_ZMQ_CONTROL_ADDRESS": "tcp://localhost:60615",
            "QSERVER_IPYTHON_KERNEL_IP": "auto",
            "QSERVER_EMERGENCY_LOCK_KEY_FOR_SERVER": "unused",
            "QSERVER_USE_IPYTHON_KERNEL": "1",
            "QS_HTTP_PORT": "1234",
        }
    )
    assert config.ignored_environment == [
        "QSERVER_EMERGENCY_LOCK_KEY_FOR_SERVER",
        "QSERVER_IPYTHON_KERNEL_IP",
        "QSERVER_USE_IPYTHON_KERNEL",
        "QSERVER_ZMQ_CONTROL_ADDRESS",
    ]
    assert config.http.port == 1234, "an unhonoured variable does not stop the rest being read"


# ---- precedence -------------------------------------------------------------------------


def test_environment_beats_file_and_the_command_line_beats_both(tmp_path) -> None:
    path = write_config(tmp_path, "http:\n  port: 1111\n  host: from-file\n")
    config = load_config(
        config_path=path,
        env={"QS_HTTP_PORT": "2222"},
        overrides={"http.port": 3333},
    )
    assert config.http.port == 3333
    assert config.http.host == "from-file", "an override touches only what it names"


def test_an_override_of_none_is_not_an_override(tmp_path) -> None:
    """Click and argparse hand through None for a flag nobody typed."""
    path = write_config(tmp_path, "http:\n  port: 1111\n")
    assert load_config(config_path=path, env={}, overrides={"http.port": None}).http.port == 1111


def test_an_override_that_names_nothing_is_refused() -> None:
    with pytest.raises(ValueError, match="Unknown override 'http.prot'"):
        load_config(env={}, overrides={"http.prot": 8080})


# ---- reporting the effective settings -----------------------------------------------------


def test_to_dict_redacts_the_secrets_by_default() -> None:
    config = load_config(env={"QSERVER_HTTP_SERVER_SINGLE_USER_API_KEY": "0123456789abcdef"})
    config.tiled.api_key = "tiled-secret"
    config.database.url = "postgresql://qs:hunter2@db.example/qs"

    redacted = config.to_dict()
    assert "hunter2" not in redacted["database"]["url"] and "db.example/qs" in redacted["database"]["url"]
    assert redacted["http"]["api_key"] == "*******", "masked whole, as bluesky-httpserver does"
    assert redacted["tiled"]["api_key"] == "*******"

    assert config.to_dict(redact=False)["http"]["api_key"] == "0123456789abcdef"


def test_the_effective_settings_can_be_dumped_where_queueserver_dumped_them(tmp_path) -> None:
    target = tmp_path / "settings.json"
    load_config(env={"QSERVER_SETTINGS_SAVE_TO_FILE": str(target), "QS_HTTP_PORT": "4321"})
    assert json.loads(target.read_text())["http"]["port"] == 4321


def test_an_unwritable_dump_target_does_not_stop_the_service_starting(tmp_path) -> None:
    """Reporting settings is a convenience; failing to report them is not fatal."""
    config = load_config(env={"QSERVER_SETTINGS_SAVE_TO_FILE": str(tmp_path / "no" / "such" / "dir.json")})
    assert isinstance(config, Config)


# ---- a bluesky-queueserver config file -----------------------------------------------------


UPSTREAM_CONFIG = """
network:
  zmq_control_addr: tcp://*:60615
  zmq_stream_logs: true
storage:
  backend: sqlite
  sqlite_path: {path}
  name_prefix: qserver
worker:
  use_ipython_kernel: false
  permitted_re_metadata_keys: ["/scan_id", "/proposal"]
startup:
  startup_module: apsbits.demo_instrument.startup
  ignore_invalid_plans: true
operation:
  emergency_lock_key: secret
"""


def test_a_bluesky_queueserver_config_file_loads_and_says_what_it_did_not_use(tmp_path) -> None:
    path = write_config(tmp_path, UPSTREAM_CONFIG.format(path=tmp_path / "queue.sqlite"))
    config = load_config(config_path=path, env={})
    assert config.database.url == f"sqlite:///{tmp_path / 'queue.sqlite'}"
    assert config.engine.stream_logs is True
    assert config.engine.permitted_re_metadata_keys == ["/scan_id", "/proposal"]
    assert (config.startup.kind, config.startup.startup_module) == ("bits", "apsbits.demo_instrument.startup")
    assert config.ignored_config == [
        "network.zmq_control_addr",
        "operation.emergency_lock_key",
        "startup.ignore_invalid_plans",
        "storage.name_prefix",
        "worker.use_ipython_kernel",
    ]


def test_qs_sections_win_over_the_upstream_ones(tmp_path) -> None:
    text = UPSTREAM_CONFIG.format(path=tmp_path / "queue.sqlite") + "database:\n  url: sqlite:///own.sqlite\n"
    assert (
        load_config(config_path=write_config(tmp_path, text), env={}).database.url == "sqlite:///own.sqlite"
    )


def test_a_redis_queue_is_refused_with_the_way_out(tmp_path) -> None:
    with pytest.raises(ValueError, match="database.url"):
        load_config(config_path=write_config(tmp_path, "storage:\n  backend: redis\n"), env={})


# ---- building, listing and starting ---------------------------------------------------


def test_list_plans_prints_the_profile_without_serving(tmp_path: Path) -> None:
    config = load_config(
        overrides={"startup.startup_dir": str(PROFILE), "database.url": f"sqlite:///{tmp_path}/x.sqlite"}
    )
    out = io.StringIO()
    assert list_plans(config, out=out) == 0
    text = out.getvalue()
    assert "engine: adopted from profile" in text
    assert "motor" in text and "SynAxis" in text
    assert "count" in text and "scan" in text


def test_build_application_wires_every_box_and_close_releases_them(tmp_path: Path) -> None:
    config = load_config(
        env={},
        overrides={
            "startup.startup_dir": str(PROFILE),  # no source passed: the one config names is made
            "database.url": f"sqlite:///{tmp_path}/q.sqlite",
            "http.allow_anonymous": True,
            "engine.capture_console": False,
        },
    )
    application = build_application(config)
    try:
        assert isinstance(application, Application) and application.config is config
        status = TestClient(application.app).get("/api/status").json()
        assert status["worker_environment_exists"] is True and status["items_in_queue"] == 0
        assert application.services.host.engine_adopted, "the profile's own RunEngine is used"
    finally:
        application.close()
    assert application.services.host.state.value == "closed"


@pytest.mark.parametrize("env", [{}, {"QS_STREAM_LOGS": "1"}], ids=["off", "QS_STREAM_LOGS=1"])
def test_log_streaming_is_off_unless_asked_and_close_removes_it(tmp_path: Path, env: dict[str, str]) -> None:
    config = load_config(
        env=env,
        overrides={
            "startup.startup_dir": str(PROFILE),
            "database.url": f"sqlite:///{tmp_path}/q.sqlite",
            "http.allow_anonymous": True,
            "engine.capture_console": False,
        },
    )
    assert config.engine.stream_logs is bool(env)
    application = build_application(config)
    stream = application.services.log_stream
    try:
        assert (stream is not None) is bool(env)
        assert (stream in logging.getLogger().handlers) is bool(env)
    finally:
        application.close()
    assert stream is None or stream not in logging.getLogger().handlers


@pytest.fixture
def root_logging() -> Iterator[None]:
    """``main`` configures the root logger; put it back so later tests see what they expect."""
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


def test_main_lists_plans_and_exits_1_when_the_profile_will_not_load(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], root_logging: None
) -> None:
    assert main(["--list-plans", "--startup-dir", str(PROFILE)]) == 0
    assert "count" in capsys.readouterr().out
    assert main(["--list-plans", "--startup-dir", str(tmp_path)]) == 1  # no startup files there


# ---- a stopped service closes cleanly and keeps its key out of the log -------------------


def _free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.parametrize("stop", [signal.SIGTERM, signal.SIGINT], ids=["SIGTERM", "SIGINT"])
def test_a_stop_signal_closes_qs_runs_atexit_and_never_logs_the_key(tmp_path: Path, stop: int) -> None:
    """req:qs-runs-atexit-on-env-close and req:qs-no-secrets-in-logs, on a real process.

    uvicorn re-raises the signal it caught once it has shut down; left to Python's default, a
    SIGTERM then ended qs on the spot, skipping application.close() and every atexit handler a
    profile registered (bluesky's BufferingWrapper flushes there), and a SIGINT ended it with a
    traceback. The key leaked through uvicorn's own websocket-accept log line.
    """
    import shutil
    import subprocess
    import sys
    import time
    import urllib.request

    import websockets.sync.client

    startup = tmp_path / "startup"
    shutil.copytree(PROFILE, startup)
    flag = tmp_path / "atexit-ran"
    (startup / "99-atexit.py").write_text(
        f"import atexit\natexit.register(lambda: open({str(flag)!r}, 'w').write('yes'))\n"
    )
    key, port = "SECRET-0123456789abcdef", _free_port()
    log = tmp_path / "qs.log"
    with log.open("w") as err:
        proc = subprocess.Popen(
            [sys.executable, "-c", "import sys; from qs.runtime import main; sys.exit(main())",
             "--startup-dir", str(startup), "--api-key", key, "--port", str(port), "--host", "127.0.0.1",
             "--database-url", f"sqlite:///{tmp_path}/q.sqlite"],
            stdout=subprocess.DEVNULL, stderr=err,
        )  # fmt: skip
        try:
            base = f"http://127.0.0.1:{port}/api"
            for _ in range(240):
                try:
                    urllib.request.urlopen(f"{base}/status", timeout=1)
                except urllib.error.HTTPError:
                    break  # 401: it is up
                except OSError:
                    time.sleep(0.25)
            with websockets.sync.client.connect(f"ws://127.0.0.1:{port}/api/status/ws?api_key={key}") as ws:
                ws.recv(timeout=10)
            request = urllib.request.Request(f"{base}/config/get", headers={"Authorization": f"ApiKey {key}"})
            shown = json.load(urllib.request.urlopen(request, timeout=5))["config"]["http"]["api_key"]
            proc.send_signal(stop)
            returncode = proc.wait(timeout=60)
        finally:
            if proc.poll() is None:
                proc.kill()
    text = log.read_text()
    assert shown == "*******", "the key is masked whole, as bluesky-httpserver does"
    assert returncode == 0, text[-2000:]
    assert flag.exists(), "the profile's atexit handler must run"
    assert "Traceback" not in text, text[-2000:]
    assert key not in text and key[:8] not in text, "no part of the key may reach the log"
