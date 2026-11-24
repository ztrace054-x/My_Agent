#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 4 ]]; then
  echo 'Usage: run_parrot_acceptance.sh TRUSTED_VENV BRANCH RELEASE_COMMIT FRESH_FIXTURE_JSON' >&2
  exit 2
fi
source /etc/os-release
[[ ${ID:-} == parrot && $EUID == 0 ]] || { echo 'Requires an authorized administrator on Parrot Linux' >&2; exit 2; }
repo=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
cd "$repo"
sha256sum --quiet --check SHA256SUMS.txt
bash verification/preflight.sh "$repo" "$2" "$1" "$3" >&2
"$1/bin/python" -I - "$repo" "$1" "$4" <<'PY'
import json, sys
from pathlib import Path
project, venv, fixture = map(Path, sys.argv[1:])
mapping = json.loads(fixture.read_bytes())
if Path(mapping['project']) != project or Path(mapping['venv']) != venv:
    raise SystemExit('Fixture must identify the preflighted checkout and environment')
PY
exec "$1/bin/python" -B -m verification.acceptance --fixture "$4" --with-expiry
