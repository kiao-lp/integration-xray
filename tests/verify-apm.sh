#!/bin/sh
# Exercise each projection from an isolated consumer of the exact candidate tree.
set -eu
repo=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
name=managed-xray
apm=${APM:-apm}
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
mkdir "$scratch/$name" "$scratch/consumer"
git -C "$repo" archive HEAD > "$scratch/tree.tar"
tar -xf "$scratch/tree.tar" -C "$scratch/$name"
cd "$scratch/consumer"
cat > apm.yml <<EOF
name: test-$name
version: 0.0.0
targets: [codex, claude]
dependencies:
  apm:
    - path: ../$name
EOF
"$apm" install --target codex,claude
"$apm" install --frozen --target codex,claude
for projection in .agents .claude; do
  package="$projection/skills/$name"
  for file in SKILL.md agents/openai.yaml scripts/client.py openapi.json kiao-broker.json operations.json; do
    cmp "$scratch/$name/$file" "$package/$file"
  done
  for tree in scripts contracts examples; do
    diff -qr --exclude=__pycache__ "$scratch/$name/$tree" "$package/$tree"
  done
  python3 "$package/scripts/client.py" list > "$scratch/list.json"
  python3 - "$scratch/list.json" "$repo/operations.json" <<'PY'
import json,sys
assert set(json.load(open(sys.argv[1]))) == set(json.load(open(sys.argv[2])))
PY
done
printf '%s\n' "$name: individually installed, frozen, Codex and Claude clients executed"
