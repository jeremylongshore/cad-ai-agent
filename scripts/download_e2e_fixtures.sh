#!/usr/bin/env bash
# Download DXF fixtures from public MIT-licensed repos for E2E testing.
# See tests/fixtures/e2e_sourced/SOURCES.md for license attribution.
#
# Usage: bash scripts/download_e2e_fixtures.sh
set -euo pipefail

# Use .venv python if available (has ezdxf), otherwise system python
PYTHON="${VIRTUAL_ENV:-$(dirname "$0")/../.venv}/bin/python"
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="python3"
fi

DEST="tests/fixtures/e2e_sourced"
mkdir -p "$DEST"

# ── Source definitions ───────────────────────────────────────────────
# Format: local_name|repo_owner/repo_name|path_in_repo
FILES=(
  "jscad-texts.dxf|jscad/sample-files|dxf/dxf-parser/texts.dxf"
  "jscad-blocks1.dxf|jscad/sample-files|dxf/dxf-parser/blocks1.dxf"
  "jscad-blocks2.dxf|jscad/sample-files|dxf/dxf-parser/blocks2.dxf"
  "jscad-floorplan.dxf|jscad/sample-files|dxf/dxf-parser/floorplan.dxf"
  "jscad-CustomBlocks.dxf|jscad/sample-files|dxf/ezdxf/CustomBlocks.dxf"
  "gds-mtext-test.dxf|gdsestimating/dxf-parser|test/data/mtext-test.dxf"
  "gds-blocks.dxf|gdsestimating/dxf-parser|test/data/blocks.dxf"
  "gds-api-cw750.dxf|gdsestimating/dxf-parser|samples/data/api-cw750-details.dxf"
)

validate_fixture() {
  local path=$1
  if [[ "${path##*/}" == "gds-blocks.dxf" ]]; then
    # This exact upstream drawing is the malformed VIEWPORT regression case.
    "$PYTHON" - "$path" <<'PYTHON'
import hashlib
import sys
from pathlib import Path

digest = hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest()
sys.exit(digest != "53a5ed8bc6be044c5e97d4ff6a90597e68a9bd73b6de871006a0a9608f53f71a")
PYTHON
  else
    "$PYTHON" -c 'import ezdxf, sys; ezdxf.readfile(sys.argv[1])' "$path"
  fi
}

OK=0
SKIP=0
FAIL=0

for entry in "${FILES[@]}"; do
  IFS='|' read -r local_name repo path <<< "$entry"
  target="$DEST/$local_name"

  cached=0
  if [[ -f "$target" ]]; then
    cached=1
  else
    ref=main
    if [[ "$local_name" == "gds-blocks.dxf" ]]; then
      ref=30cdd1d24297e31b40cf32813e734a5331d3aef9
    fi
    url="https://raw.githubusercontent.com/$repo/$ref/$path"
    echo -n "GET   $local_name ... "
    if ! curl -fsSL -o "$target" "$url" 2>/dev/null; then
      if [[ "$ref" != main ]] || ! curl -fsSL -o "$target" "https://raw.githubusercontent.com/$repo/master/$path" 2>/dev/null; then
        echo "FAIL (could not download fixture)"
        FAIL=$((FAIL + 1))
        rm -f "$target"
        continue
      fi
    fi
  fi

  if ! validate_fixture "$target" 2>/dev/null; then
    echo "FAIL ($local_name did not validate)"
    FAIL=$((FAIL + 1))
    if [[ "$cached" == 0 ]]; then rm -f "$target"; fi
  elif [[ "$cached" == 1 ]]; then
    echo "OK    $local_name (verified cache)"
    SKIP=$((SKIP + 1))
  else
    echo "OK"
    OK=$((OK + 1))
  fi

done

echo ""
echo "Done: $OK downloaded, $SKIP skipped, $FAIL failed"
[[ $FAIL -eq 0 ]] || exit 1
