"""hextools #151 devices, built with the classes its profile uses, at the sim's PVs."""

from pathlib import Path

from hextools.devices.detectors.kinetix import kinetix_factory
from hextools.devices.motors import RotationMotor
from nslsii.ophyd_async.devices import PPSShutter, Shutter
from ophyd_async.core import StaticPathProvider, UUIDFilenameProvider, init_devices
from ophyd_async.fastcs.panda import HDFPanda

_data_dir = Path("/tmp/hex-sim-data")  # mounted into the sim's IOC containers
path_provider = StaticPathProvider(UUIDFilenameProvider(), _data_dir)

# Mocked: the sim's blackhole serves PPS shutter PVs untyped (hex-sim
# fact:blackhole-untyped-pps-shutters-fail-nslsii-2026-12-08). Plans run with use_shutter=False.
with init_devices(mock=True):
    fe_shutter = PPSShutter("XF:27IDA-PPS{Sh:FE}", name="front-end-shutter")
    photon_shutter = Shutter("XF:27IDA-PPS{L1-S1}", name="photon-shutter")

with init_devices(timeout=5):
    panda1 = HDFPanda("XF:27ID1-ES{PANDA:1}:", path_provider, name="panda1")
    kinetix1 = kinetix_factory(1, path_provider, name="kinetix-det1")
    rot_motor = RotationMotor("XF:27IDF-OP:1{MC:5-Ax:4}Mtr", name="ry2")
