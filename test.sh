#!/bin/bash
# Run every local test of pm-hub against Hermes v1.1.1:  ./test.sh
#
# Needs the Hermes v1.1.1 source in .hermes-src (or HERMES_SOURCE) and a Python that has Hermes's
# packages. By default that is the one inside the installed Mac app; set HERMES_PYTHON and
# HERMES_SITE to use another. Everything runs in a temporary home: ~/.hermes is never touched.
set -u
cd "$(dirname "$0")" || exit 2

tag=v1.1.1
commit=4f19896848cf7d09d934ec99c12f1c2e6c7de6ec
app="/Applications/Hermes Agent.app/Contents/Resources/agent-payload"
source_dir="$(cd "${HERMES_SOURCE:-.hermes-src}" 2>/dev/null && pwd)"
if [ "$(git -C "${source_dir:-/nonexistent}" rev-parse HEAD 2>/dev/null)" != "$commit" ]; then
  echo "The Hermes $tag source is missing. Get it with:" >&2
  echo "  git clone --depth 1 --branch $tag https://github.com/NousResearch/hermes-agent.git .hermes-src" >&2
  exit 2
fi
python="${HERMES_PYTHON:-$(ls "$app"/tools/python-3.14*/bin/python3 2>/dev/null | head -1)}"
site="${HERMES_SITE:-$app/venv/lib/python3.14/site-packages}"
[ -x "$python" ] || { echo "No Python for Hermes found. Set HERMES_PYTHON and HERMES_SITE." >&2; exit 2; }

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
export HERMES_TEST_PYTHON="$python" PYTHONPATH="$source_dir:$site" PYTHONDONTWRITEBYTECODE=1

names=()
pids=()
check() { # check <name> <command...>: start it in the background, with a home of its own
  local name="$1"
  shift
  mkdir -p "$work/$name/.hermes"
  HOME="$work/$name" HERMES_HOME="$work/$name/.hermes" "$@" >"$work/$name.log" 2>&1 &
  names+=("$name")
  pids+=("$!")
}

hermes=("$python" -m hermes_cli.main)
check manifest "${hermes[@]}" plugins manifest pm-hub --check
check validate "${hermes[@]}" plugins validate pm-hub --require-sdk
check doctor "${hermes[@]}" plugins doctor pm-hub --ci
check python "$python" tests/test_plugin.py -v
check wall "$python" tests/test_wall.py -v
check page node --test tests/page.test.mjs
check gateway "$python" tests/test_gateway.py -v
check channels "$python" tests/test_channels.py -v
check update "$python" tests/test_update.py -v
check setup "$python" tests/test_setup.py -v
check work "$python" tests/test_work.py -v
check vault "$python" tests/test_vault.py -v
check deletion "$python" tests/test_deletion.py -v
check employees "$python" tests/test_employees.py -v
check employee-channels "$python" tests/test_employee_channels.py -v
check hiring "$python" tests/test_hiring.py -v

failed=0
for i in "${!names[@]}"; do
  if wait "${pids[$i]}"; then
    echo "PASS  ${names[$i]}"
  else
    echo "FAIL  ${names[$i]}"
    sed 's/^/      /' "$work/${names[$i]}.log"
    failed=1
  fi
done
exit "$failed"
