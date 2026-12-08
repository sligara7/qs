# hextools trial profile (development only)

A qs startup directory that builds **hextools'** HEX devices and plans, with hextools' own classes, at the PV
prefixes served by the simulated HEX beamline ([hex_sim](https://github.com/sligara7/hex_sim)). It targets the
package layout of hextools PR #151 (`hextools.devices.*`, `hextools.plans.*`); it is NOT a beamline profile.

| file | what it does |
|---|---|
| `00-guard.py` | refuses to start unless EPICS CA/PVA search only `127.0.0.1`, and refuses to resolve any non-loopback host name, so nothing in the session can reach a beamline host |
| `05-engine.py` | RunEngine with sim metadata, writing to the sim's Tiled (`http://127.0.0.1:8000`, `hex/raw`) |
| `10-devices.py` | PandA, Kinetix-Det:1, rotation stage ry2 on real CA to the sim; the two PPS shutters **mocked** (the sim serves their PVs untyped, hex_sim issue) |
| `20-plans.py` | bluesky's `count`/`mv`/`sleep`, hextools' `take_radiograph`, `tomo_dark_flat`, `tomo_flyscan` |

Run it with `tools/acceptance.sh hextools` (brings the sim up, installs qs into hextools' pixi `dev` env, runs a
count/mv smoke through qs, cleans up). By hand:

    source ~/git_projects/hex_sim/scripts/env.sh
    export EPICS_PVA_AUTO_ADDR_LIST=NO EPICS_PVA_ADDR_LIST=127.0.0.1 QSERVER_HTTP_SERVER_SINGLE_USER_API_KEY=hexsim
    cd <hextools> && pixi run -e dev python -m qs.runtime.main --config <qs>/tools/qs-hextools-sim.example.yml

Always start it through `pixi run`: the env's python run directly skips conda activation, leaves
`EPICS_HOST_ARCH` unset, and libca is then looked for under `epics/lib/perl/` (2026-12-08).

Known sim gaps (2026-12-08, hub task `hex-sim-camera-trigger-and-pps-shutters`): the sim Kinetix free-runs in
Edge trigger mode, so `tomo_flyscan` fails at kickoff; the PPS shutters are untyped.
