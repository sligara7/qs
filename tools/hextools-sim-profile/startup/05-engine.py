"""RunEngine for the sim, writing documents to the sim's Tiled."""

import os

from bluesky.run_engine import RunEngine
from bluesky_tiled_plugins import TiledWriter
from tiled.client import from_uri

RE = RunEngine(
    {
        "facility": "NSLS-II",
        "group": "HEX",
        "beamline_id": "27-ID-1",
        "data_session": "pass-000000",
        "cycle": "2026-3",
    }
)
tiled_writing_client = from_uri(
    "http://127.0.0.1:8000", api_key=os.environ["TILED_BLUESKY_WRITING_API_KEY_HEX"]
)["hex"]["raw"]
RE.subscribe(TiledWriter(tiled_writing_client, batch_size=1))
