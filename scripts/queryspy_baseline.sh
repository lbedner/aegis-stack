#!/bin/bash
# Regenerate tests/fixtures/queryspy-baseline.json: generate every database
# stack from the working-tree templates, record its findings, merge.
#
# Entries key on (kind, label, file, function) with paths relative to the
# generated project, so one file serves the whole matrix. The label of a
# repeated_statement is the statement's shape, its SQL with the selected
# columns collapsed (queryspy keys it so itself), so a column
# added to a model changes no entry and needs no sweep. A new WHERE, join,
# DISTINCT or a call site in another function is a new entry, which is
# what a sweep is for. (queryspy leaves line numbers out, so the same
# statement at another line of one function never was.)
#
# Each stack's findings land in tests/fixtures/queryspy/<stack>.json and
# the shipped baseline is their union, so sweeping one stack can never
# touch another's rows.
#
#   make queryspy-baseline               # all database stacks (~40 min)
#   make queryspy-baseline STACKS=finance,finance_auth,everything
set -u
REPO="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${QUERYSPY_SWEEP_DIR:-$(mktemp -d /tmp/queryspy-sweep.XXXXXX)}"
ONLY="${STACKS:-}"
mkdir -p "$OUT/baselines" "$REPO/tests/fixtures/queryspy"
cd "$REPO" || exit 1

uv run python - > "$OUT/stacks.txt" <<'PY'
from tests.cli.test_stack_generation import STACK_COMBINATIONS as S
for c in S:
    print(c.name)
PY

while read -r name; do
  [ -z "$name" ] && continue
  if [ -n "$ONLY" ] && ! grep -qx "$name" <<<"${ONLY//,/$'\n'}"; then continue; fi
  proj="$OUT/${name//_/-}"; rm -rf "$proj"
  "$REPO/scripts/generate_stack.sh" "$name" "$OUT" > "$OUT/$name.gen.log" 2>&1 || { echo "$name: GENERATE FAILED ($OUT/$name.gen.log)"; continue; }
  grep -q queryspy "$proj/pyproject.toml" 2>/dev/null || { echo "$name: no database, skipped"; continue; }
  ( cd "$proj" && uv sync > "$OUT/$name.sync.log" 2>&1 ) || { echo "$name: SYNC FAILED"; continue; }
  # Under the project's own xdist addopts: queryspy's workers hand their
  # findings to the controller, which writes the baseline from the whole run.
  ( cd "$proj" && uv run pytest -q --queryspy-baseline="$OUT/baselines/$name.json" --queryspy-baseline-update > "$OUT/$name.qs.log" 2>&1 )
  echo "$name: $(grep -oE '[0-9]+ (passed|failed)' "$OUT/$name.qs.log" | tr '\n' ' ')"
done < "$OUT/stacks.txt"

# Each stack owns its own file under tests/fixtures/queryspy/, so a
# partial sweep rewrites only the stacks it ran. The shipped baseline is
# the union of all of them. Merging into one file used to lose that
# ownership: the union kept old rows only when their FILE appeared in no
# fresh baseline, so sweeping a broad stack like ``everything`` replaced
# the rows of every service it covers and silently narrowed the narrow
# stacks that also touch those files.
for f in "$OUT"/baselines/*.json; do
  [ -e "$f" ] || continue
  cp "$f" "$REPO/tests/fixtures/queryspy/$(basename "$f")"
done

uv run python - "$REPO/tests/fixtures/queryspy" "$REPO/tests/fixtures/queryspy-baseline.json" <<'PY'
import json, sys, glob, pathlib
src, dst = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
key = lambda e: (e["kind"], e["label"], e["file"], e["function"])
merged, versions = {}, set()
for f in sorted(glob.glob(f"{src}/*.json")):
    doc = json.load(open(f))
    versions.add(doc["version"])
    for e in doc["entries"]:
        merged[key(e)] = e
newest = max(versions, key=lambda v: [int(n) for n in v.split(".")])
doc = {"tool": "queryspy", "version": newest,
       "entries": sorted(merged.values(), key=lambda e: (e["kind"], e["label"], e["file"] or "", e["function"] or ""))}
dst.write_text(json.dumps(doc, indent=2) + "\n")
# Generated projects ship the same file so their CI gate starts from the
# template's known debt instead of failing on it.
shipped = dst.parents[2] / "aegis/templates/copier-aegis-project/{{ project_slug }}/.queryspy-baseline.json"
shipped.write_text(dst.read_text())
stacks = len(glob.glob(f"{src}/*.json"))
print(f"wrote {dst}: {len(doc['entries'])} entries from {stacks} stacks")
PY
