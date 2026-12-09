"""Runtime: configuration, the composition root, and the entry point (``cmp:runtime``).

Contract
--------
Accepts: configuration from a YAML file (``--config`` or ``QSERVER_CONFIG``), then the
    bluesky-queueserver/httpserver environment variables, then command-line overrides, in rising
    precedence; optionally a ready-made profile source. The file may be a bluesky-queueserver one:
    ``storage.sqlite_path`` sets the SQLite database, ``network.zmq_stream_logs`` and
    ``worker.permitted_re_metadata_keys`` set qs's own settings, ``startup.startup_module`` implies a
    BITS profile, and every other key of its sections is reported, never silently dropped; qs's
    own sections win.
Returns: a ``Config``, and an ``Application`` with every box built and wired: the profile loaded
    on the engine thread, the registry filled, the SQL queue, the sequencer thread running, stored
    device definitions instantiated, and the FastAPI app. The registry holds the profile's plans plus
    qs's built-in ones (qs.plans; a built-in wins a name clash).
Raises: ``FileNotFoundError`` for a missing config file; ``ValueError`` for an unknown override, an
    unknown key in a qs section, ``storage.backend: redis``, or a startup kind without its path;
    whatever the profile source raises while loading.
Emits: log lines on startup (each ignored config key and environment variable named); ``main``
    serves HTTP until stopped.

``Config(startup, database, http, engine, tiled, config_path, ignored_environment, ignored_config)``
    The effective
    configuration. Sections: ``startup`` (``kind`` ``ipython``/``bits``/``happi``, ``startup_dir``,
    ``startup_module``, ``happi_path``, ``device_max_depth``), ``database`` (``url``), ``http``
    (``host``, ``port``, ``api_key``, ``allow_anonymous``, ``allow_origins``,
    ``response_bytesize_limit``, ``smoke_page``), ``engine`` (``stream_device_progress``,
    ``progress_min_update_period``, ``permitted_re_metadata_keys`` (default ``/scan_id``,
    ``/versions``), ``capture_console``, ``stream_logs`` (default off; env ``QS_STREAM_LOGS``),
    ``stall_after``, ``require_synced_experiment``), ``tiled`` (``uri``, ``api_key_env``,
    ``api_key``). ``ignored_environment`` names predecessor variables qs does not use,
    ``ignored_config`` the bluesky-queueserver config keys it does not use.
    ``.to_dict(redact) -> dict[str, Any]``  Every setting as plain data; with ``redact`` (default)
        the API keys become ``*******`` and the database password is hidden.
``load_config(config_path, env, overrides) -> Config``  Build the effective configuration from
    the file, ``env`` (default ``os.environ``) and ``overrides`` (``{"section.key": value}``; a None
    value is skipped). Writes it to ``QSERVER_SETTINGS_SAVE_TO_FILE`` when that is set.
``build_application(config, source, shutdown_callback) -> Application``  Build and start
    everything as described above; ``source`` defaults to the one ``config.startup`` names, and
    ``shutdown_callback`` is what the API calls to stop the server.
``Application(config, services, app, database)``  The built service: its config, the
    ``qs.api.Services`` it wired, the FastAPI ``app`` and the ``Database``.
    ``.close() -> None``  Stop the sequencer and the engine thread, uninstall console capture and
        the log stream, and close the database.
``list_plans(config, out) -> int``  Load the profile as the service would and print its devices
    and plans to ``out`` (default stdout), without serving; 1 if the profile fails to load.
``main(argv) -> int``  The ``qs`` console script: parse arguments, configure logging, then serve
    over HTTP, or ``--list-plans``; 1 if the profile fails to load. Stopped by SIGTERM, SIGINT or
    ``/api/manager/stop``, it shuts the server down, closes the application, lets the profile's
    atexit handlers run and returns 0, with no traceback. uvicorn logs through qs's handler.
"""

from qs.runtime.compose import Application, build_application
from qs.runtime.config import Config, load_config
from qs.runtime.main import list_plans, main

__all__ = ["Application", "Config", "build_application", "list_plans", "load_config", "main"]
