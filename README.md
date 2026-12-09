# qs

A Bluesky queue service and the replacement for `bluesky-queueserver` at NSLS-II.

It loads a beamline profile (NSLS-II IPython-style profile-collection, APS BITS
instrument, or a happi device database), keeps the plans and ophyd / ophyd-async devices
the profile defines, and runs a SQL-backed queue of plans **one at a time** through a
**single RunEngine** that lives on its own thread. Everything is controlled over HTTP
using the `bluesky-httpserver` API shape, so `finch` and `bluesky-adaptive` (formerly `blop`) work unchanged.

Design principles, from the design record in `.reflow2/`:

- **Reliability first.** Nothing the engine needs to run a plan passes through the HTTP
  layer or the database. A fault there never touches the running plan.
- **The queue is the lock.** All hardware control happens inside plans on the RunEngine.
- **HTTP only.** No ZMQ. TLS is terminated at a reverse proxy in production.
- **Adopt the profile's engine.** If the profile creates a RunEngine (as `nslsii.configure_base`
  does), the service uses that engine, keeping every callback the profile subscribed.
- Typed `Protocol` seams, composition over inheritance, dependency injection at the
  composition root.

## Layout

```
src/qs/
  engine/     Engine Host: the engine thread, command channel, event stream, progress watcher
  sources/    ProfileSource protocol and the IPython / BITS / happi implementations
  registry/   In-memory catalogue of plans and devices
  ...         (queue, sequencer, persistence, api, runtime follow)
tests/
```

## Configuration

Everything can be set three ways; later entries win:

1. a YAML file named by `--config` or `QSERVER_CONFIG` (sections `startup`, `database`,
   `http`, `engine`, `tiled`; see `tools/qs-hex-sim.example.yml`). A bluesky-queueserver config
   file also loads: `storage.sqlite_path` sets the database (`storage.backend: redis` is refused,
   since qs keeps its queue in SQL), `network.zmq_stream_logs` and
   `worker.permitted_re_metadata_keys` set the settings below, and every key qs does not use is
   named in a startup warning. qs's own sections win.
2. environment variables (`QSERVER_*` names carried over from bluesky-queueserver /
   bluesky-httpserver where the concern survives, `QS_*` for the rest),
3. flags on the `qs` command (`qs --help`).

| setting | YAML | environment | flag |
|---|---|---|---|
| HTTP port (default 60610, finch's default) | `http.port` | `QS_HTTP_PORT` | `--port` |
| bind address (default 127.0.0.1; TLS at a reverse proxy) | `http.host` | `QS_HTTP_HOST` | `--host` |
| single-user API key | `http.api_key` | `QSERVER_HTTP_SERVER_SINGLE_USER_API_KEY` | `--api-key` |
| CORS origins (finch dev server) | `http.allow_origins` | `QSERVER_HTTP_SERVER_ALLOW_ORIGINS` | |
| profile startup directory | `startup.startup_dir` | `QS_STARTUP_DIR` | `--startup-dir` |
| queue database (any SQLAlchemy URL) | `database.url` | `QS_DATABASE_URL` | `--database-url` |
| stream device progress on the info websocket | `engine.stream_device_progress` | `QS_STREAM_DEVICE_PROGRESS` | |
| stream log records on the info websocket (`log_message`, with `levelno`) | `engine.stream_logs` | `QS_STREAM_LOGS` | |
| RE.md keys `/api/re/metadata` returns (default `/scan_id`, `/versions`; `/` for all) | `engine.permitted_re_metadata_keys` | `QSERVER_PERMITTED_RE_METADATA_KEYS` (`:`-separated) | |
| refuse to run until an experiment is synced | `engine.require_synced_experiment` | `QS_REQUIRE_SYNCED_EXPERIMENT` | |

The profile runs in-process and inherits the service's environment unchanged, so beamline
variables it needs (`BEAMLINE_ACRONYM` / `ENDSTATION_ACRONYM` for `nslsii`'s path providers,
Redis, Tiled and Kafka settings) are set on the service, exactly as for an IPython session.

### Deployment

qs needs the profile's own environment, so it runs inside it: for a pixi-managed profile,
`pixi run -e <env> qs --config /etc/qs/qs.yml`. `docs/deploy/qs.service` is a systemd unit
that does exactly that, with the API key and beamline variables in an environment file and
the port set there. Python 3.12 or newer. Logs go to the journal: `journalctl -fu qs.service`.
API keys never reach the log, including the `?api_key=` a browser puts on a websocket URL;
`/api/config/get` shows them as `*******`.

SIGTERM, SIGINT and `POST /api/manager/stop` all stop qs the same way: the server shuts down,
the queue and engine are closed, the profile's `atexit` handlers run (bluesky's
`BufferingWrapper` flushes its held documents there) and qs exits 0.

Before serving, `qs --config ... --list-plans` loads the profile the way the service would and
prints its devices and plans, which is the quickest check that a deployment will start.

### GUIs, live plots and mock mode

qs is the long-lived process and a GUI is one of its clients: run qs as the service above and
point the GUI at its HTTP API. The queue, the RunEngine and a running plan belong to qs, so a GUI
that crashes or is killed mid-plan changes nothing; start it again and it reattaches.

Live plots come from Tiled, not from qs: the GUI streams the run's rows from the profile's Tiled
(`bluesky_tiled_plugins.streaming.TiledBestEffortStreamer`, as hextools #151's GUI does). Rows
arrive while the plan runs; a profile that wraps its `TiledWriter` in `BufferingWrapper` delays
them by its buffer. The table holds a run's scalar hinted fields, so a camera-only count has no
rows to plot. qs keeps matplotlib on `agg`, because profiles run off the main thread.

For GUI work without a beamline, serve the profile's mock mode. For hextools:
`HEXTOOLS_RUNNING_IN_CI=YES BEAMLINE_ACRONYM=HEX qs --startup-module hextools.profiles.collection`
loads every device as an ophyd-async mock, with a local Tiled; readings, set and stop behave as
on the beamline (a shutter's status follows an open). `tools/acceptance.sh hextools-mock` checks
it. hextools' library code finds default devices through IPython's `get_ipython()`, which qs does
not provide, so its device-settings snapshot plans see no devices under qs.

### Driving qs from a terminal

`qsctl` is the operator command line (`qserver` cannot talk to qs: it speaks ZeroMQ). It reads
`QS_URL` (default http://localhost:60610) and `QS_API_KEY`, or `--url` / `--api-key`.

```
qsctl status                    qsctl watch
qsctl plans   |  qsctl devices  |  qsctl experiment
qsctl queue add count '[["det"]]' --kwargs '{"num": 3}' [--pos front]
qsctl queue get | start | stop | stop-cancel | autostart on|off | clear
qsctl queue remove <uid> | move <uid> front|back|<index>
qsctl re pause [--immediate] | resume | abort | stop | halt
qsctl history [--clear]
```

Every command prints a short summary (`--json` for the server's reply) and exits 1 when qs
refuses or cannot be reached.

### The synced experiment

At NSLS-II `sync-experiment` (from `nslsii`) writes the proposal into the Redis-backed
`RE.md` the profile shares with every process on the beamline. qs does not run it; it shows
the result read-only in `/api/status` under `qs.experiment` (`data_session`, `cycle`,
`proposal`, `username`, `start_datetime`) and, with `engine.require_synced_experiment`,
refuses `queue/start` and autostart until `data_session` is set.

### Watching devices

`/api/qs/readings/ws` streams live readings of any device or signal the profile defines,
derived signals included, and cannot change anything: after authenticating, a client sends
`{"subscribe": "rot_motor.user_readback"}` (or `{"unsubscribe": ...}`; paths as hextools
writes them, `panda1.pulse[1].width`), gets `{"subscribed": name, "units": ...}`, then batches
`{"readings": {name: {"value", "timestamp", ...}}}` with the latest reading of each name at most
every 0.1 s. Any other message is refused. `GET /api/qs/readings/units?name=...` returns one
signal's units. Only ophyd-async devices and signals publish readings; sync ophyd ones are
refused by name.

### Setting and stopping devices

Every device write goes through the queue, which is the lock: `POST /api/qs/actions/set_value`
with `{"name": "rot_motor", "value": 10, "wait": true}` runs qs's built-in plan
`qs_set_value` (`bps.abs_set`, no run opened) once, outside the queue, exactly like
`queue/item/execute`: it is refused with `QS-ENGINE-BUSY` while the queue runs or a plan is in
progress, and its outcome is in the history. With `"wait": false` the plan ends once the set has
started (a camera's continuous `Acquire`). `POST /api/qs/actions/stop_device` with
`{"name": ...}` calls the device's `stop(success=True)` at any time, a plan running or not,
since stopping only ever stops motion. `queue/item/execute` itself runs an item once and leaves
the queue alone, as bluesky-queueserver does.

### Reading the logs

`journalctl -fu qs.service` is meant to tell the story without the code. Every fault is one
line: a code from `docs/errors.md`, the layer in brackets, the item, the root cause and what qs
did, for example

```
ERROR qs.sequencer.sequencer: [QS-PLAN-FAIL] tomo_dark_flat 80930add fail after 6.1 s: AttributeError: 'HEXKinetixDetector' object has no attribute '_writer' (at 85-fly-plans.py:133 in tomo_dark_flat); queue stopped, waiting for a human
ERROR qs.sequencer.sequencer: [QS-PLAN-FAIL] count 43dbda96 fail after 23.9 s: TimeoutError: ca://XF:27ID1-BI{Kinetix-Det:1}HDF1:Capture; queue stopped, waiting for a human
```

The root cause is the innermost exception (through bluesky's `FailedStatus` into the device
status), and `at file:line in function` names the deepest frame inside the profile. State
changes get one INFO line each (`[queue] started: 3 item(s) to run`, `[engine] idle -> running`,
`[queue] empty, idle`). Tracebacks, from qs and from every library, are kept out of INFO and
above and shown only with `--log-level DEBUG`; the full traceback of a failed item is always in
its history entry over HTTP. The same code appears in `qs.last_error` and in the `code` field of
HTTP failure bodies; `docs/errors.md` (generated from `src/qs/errors.py`) explains each code and
its remedy.

### When the database goes away

A plan that is running is never touched. If the queue database is unreachable when an item
finishes, its outcome is held in memory, the queue stops, and status shows
`qs.database_ok: false` with the error and the number of held entries. The next `queue/start`
writes the held entries first and refuses to run until that succeeds. `/api/status` keeps
answering throughout, with the last known counts.

## Testing

```
uv run pytest                       # unit + integration; UI and acceptance tests skip themselves
uv run playwright install chromium  # once, for tests/ui (or an installed Chrome is used)
```

- **Every box is a black box with a written contract.** Each package in `src/qs` (and the loose
  `errors` and `diagnostics` modules) publishes its names in `__all__` and describes, in the
  `Contract` section of its docstring, what it accepts, returns, raises and emits, with every
  published name and public method. `tests/test_<box>_contract.py` tests the box only through
  that contract, so its internals can be rewritten freely as long as that test passes.
  `tests/test_conventions.py` fails the build when a contract is incomplete or disagrees with the
  code's signatures, when a box or its contract test lacks one, or when anything reaches past
  another box's published names (rule:qs-package-black-box-contracts).
- `tests/` — engine host, queue, sequencer, HTTP API, bluesky-queueserver-api client, finch
  call replay (`tools/finch_client_check.mjs`, needs Node), the Playwright smoke-page test,
  `qsctl` and `--list-plans`, the BITS demo instrument and a happi database (dev extra), and
  the recorded conventions (no ZeroMQ, Python floor).
- `tests/acceptance/` — successful plans and failure drills against the simulated HEX
  beamline ([hex_sim](https://github.com/sligara7/hex_sim), referenced, never vendored), run by
  hand with `tools/acceptance.sh` (brings the sim up, boots hex-profile-collection with
  `HEX_SIM=1` under qs, runs `pytest -m acceptance`, cleans up). `tools/acceptance.sh hextools`
  does the same for the hextools trial profile with a count/mv smoke, and
  `tools/acceptance.sh hextools-mock` serves hextools' own profile in mock mode, no sim needed.
  `tools/hex_sim_fault_tests.sh` is the shell form of the fault drills.
- `tests/test_finch_spec_is_current.py` fails when finch's client spec (a live checkout,
  `$FINCH_DIR`) differs from qs's copy in `tests/data`; refresh it with `tools/refresh_finch_ops.py`.
- `.github/workflows/ci.yml` runs lint and the suite per pull request. There is no nightly sim
  job: the sim's AD IOC images are built locally, and the one that existed never ran.
- `tools/finch_playwright_check.py` drives finch's dev app against qs with Playwright
  (`docs/finch-queue-server-on-qs.png` is its output); `tools/hextools-sim-profile/` is the
  hextools trial profile.

## Development

```
uv sync --extra dev
uv run pytest
```
