"""Command lines: ``qs`` starts the service (``qs.runtime.main``); ``qsctl`` drives one over HTTP.

Contract
--------
Accepts: ``qsctl`` arguments (``status``, ``queue …``, ``re …``, ``history``, ``plans``, ``devices``,
    ``experiment``, ``watch``), the server URL (``--url`` / ``QS_URL``, default
    http://localhost:60610) and an API key (``--api-key`` / ``QS_API_KEY``).
Returns: an exit status: 0 when the server answered ``success`` (or had no ``success`` field), 1
    when it answered ``success: false`` or could not be reached.
Raises: ``SystemExit`` from argparse on bad arguments (status 2).
Emits: the server's reply on stdout (``--json``: verbatim; otherwise a short summary); an
    unreachable server on stderr. It talks to qs only through its HTTP API.

``main(argv) -> int``  Run one ``qsctl`` command (``argv`` defaults to ``sys.argv[1:]``); the
    ``qsctl`` console script.
"""

from qs.cli.qsctl import main

__all__ = ["main"]
