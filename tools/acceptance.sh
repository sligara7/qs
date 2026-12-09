#!/usr/bin/env bash
# Acceptance of qs against the simulated HEX beamline, run by hand (replaces the nightly workflow,
# which never ran: it checked out a repository that did not exist, 2026-09-05..2026-11-11).
#
#   tools/acceptance.sh [hex-profile|hextools|hextools-mock]
#
#   hex-profile (default) boots hex-profile-collection with HEX_SIM=1 under qs and runs
#                         tests/acceptance (pytest -m acceptance), fault drills included.
#   hextools              loads tools/hextools-sim-profile (hextools #151 layout) and runs a
#                         count/mv smoke through bluesky-queueserver-api (tools/hextools_smoke.py).
#   hextools-mock         no sim: serves hextools.profiles.collection itself in its mock mode
#                         (HEXTOOLS_RUNNING_IN_CI=YES) for GUI work, and checks readings, set_value
#                         and a mock tomo_dark_flat (tools/hextools_mock_smoke.py).
#
# Env: HEX_SIM_DIR (~/git_projects/hex_sim), HEX_PROFILE_DIR (~/git_projects/hex-profile-collection),
#      HEXTOOLS_DIR (~/git_projects/hextools, a checkout with the #151 layout), QS_API_KEY (hexsim).
# qs is installed (editable, no deps) into that profile's pixi env. Everything stays on loopback:
# the sim's env.sh limits Channel Access to 127.0.0.1 and PVA is limited here too. On exit the qs
# process, the sim's containers and its host-side IOC processes are stopped.
set -euo pipefail

mode="${1:-hex-profile}"
qs="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
sim="${HEX_SIM_DIR:-$HOME/git_projects/hex_sim}"
work="$(mktemp -d /tmp/qs-acceptance.XXXXXX)"
export QS_API_KEY="${QS_API_KEY:-hexsim}" QSERVER_HTTP_SERVER_SINGLE_USER_API_KEY="${QS_API_KEY:-hexsim}"

case "$mode" in
  hex-profile) manifest="${HEX_PROFILE_DIR:-$HOME/git_projects/hex-profile-collection}/pixi.toml"; env=terminal
               startup="$(dirname "$manifest")/startup"; export HEX_SIM=1 ;;
  hextools)    manifest="${HEXTOOLS_DIR:-$HOME/git_projects/hextools}/pixi.toml"; env=dev
               startup="$qs/tools/hextools-sim-profile/startup" ;;
  hextools-mock) manifest="${HEXTOOLS_DIR:-$HOME/git_projects/hextools}/pixi.toml"; env=dev
               export HEXTOOLS_RUNNING_IN_CI=YES BEAMLINE_ACRONYM=HEX ;;
  *) echo "usage: $0 [hex-profile|hextools|hextools-mock]" >&2; exit 2 ;;
esac

cleanup() {
  # `pixi run` does not pass SIGTERM on to qs, so stop everything started with this run's config.
  for pid in $(pgrep -f "qs.runtime.main --config $work/qs.yml" || true); do kill "$pid" 2>/dev/null || true; done
  if [ "$mode" != hextools-mock ]; then
    "$sim/scripts/down.sh" >/dev/null 2>&1 || true
    docker ps -aq --filter label=hxm.sim=true | xargs -r docker rm -f >/dev/null 2>&1 || true
    for pid in $(pgrep -f "$sim/iocs/" || true); do kill "$pid" 2>/dev/null || true; done
  fi
  [ -n "${made_dets:-}" ] && rm -rf /tmp/hextools_dets /tmp/bluesky-docs
  rm -rf "$work"
}
trap cleanup EXIT

if [ "$mode" = hextools-mock ]; then
  # Mock devices open no Channel Access or PVA connection; keep both on loopback regardless.
  export EPICS_CA_AUTO_ADDR_LIST=NO EPICS_CA_ADDR_LIST=127.0.0.1
  # The mock Kinetix creates directories as its IOC's snapshot allows (create_directory -2), so the
  # levels above <year>/<month>/<day> must exist already, as the proposal directories do at HEX.
  [ -d /tmp/hextools_dets ] || made_dets=1
  mkdir -p "/tmp/hextools_dets/kinetix-det1/$(date +%Y)"
else
  echo "[acceptance] sim up..."
  "$sim/scripts/up_all.sh" >"$work/up_all.log" 2>&1 || { tail -20 "$work/up_all.log"; exit 1; }
  # shellcheck disable=SC1091
  source "$sim/scripts/env.sh"
fi
export EPICS_PVA_AUTO_ADDR_LIST=NO EPICS_PVA_ADDR_LIST=127.0.0.1

run() { pixi run --manifest-path "$manifest" -e "$env" "$@"; }   # activated env, never its python directly
echo "[acceptance] installing qs into $(dirname "$manifest") ($env)..."
run python -m pip install -q --no-deps -e "$qs"
run python -m pip install -q "fastapi>=0.110" "uvicorn[standard]>=0.29" "sqlalchemy>=2.0" websockets httpx \
  bluesky-queueserver-api pytest

if [ "$mode" = hextools-mock ]; then
  startup_line="startup: {kind: bits, startup_module: hextools.profiles.collection}"
else
  startup_line="startup: {kind: ipython, startup_dir: $startup}"
fi
cat >"$work/qs.yml" <<YML
$startup_line
database: {url: "sqlite:///$work/qs.sqlite"}
http: {host: 127.0.0.1, port: 60610}
engine: {stream_device_progress: true, capture_console: true, stream_logs: true}
YML
echo "[acceptance] starting qs ($mode)..."
run python -m qs.runtime.main --config "$work/qs.yml" >"$work/qs.log" 2>&1 &
qs_pid=$!
for _ in $(seq 1 90); do
  curl -sf -H "Authorization: Apikey $QS_API_KEY" http://127.0.0.1:60610/api/status >/dev/null && break
  kill -0 "$qs_pid" 2>/dev/null || { tail -20 "$work/qs.log"; exit 1; }
  sleep 2
done
grep -E "Profile loaded" "$work/qs.log" || { tail -20 "$work/qs.log"; exit 1; }

export QS_URL=http://127.0.0.1:60610 QS_HEX_SIM_URL=http://127.0.0.1:60610 HEX_SIM_DIR="$sim"
if [ "$mode" = hex-profile ]; then
  (cd "$qs" && run python -m pytest -m acceptance -p no:cacheprovider tests/acceptance)
elif [ "$mode" = hextools-mock ]; then
  run python "$qs/tools/hextools_mock_smoke.py"
else
  run python "$qs/tools/hextools_smoke.py"
fi
echo "[acceptance] $mode: PASS"
