#!/bin/sh
# Prepares the data folder, then runs the command (the web server by default).
set -e
mkdir -p "$VO_VAR_DIR"
# Seed the LLM cache with the recorded readings of the sample documents, so a demo with an API key
# makes almost no LLM calls (free-tier keys allow only a few a minute). The app imports this file into
# its database cache when the file changes and never replaces an answer already stored there.
# Merged on every start, not copied once: newly recorded answers (new samples) reach an existing volume,
# and answers already in the file are kept.
if [ -f tests/fixtures/llm_answers.json ]; then
  python - "$VO_VAR_DIR/extract_cache.json" tests/fixtures/llm_answers.json <<'PY'
import json, os, sys
target, recorded = sys.argv[1], sys.argv[2]
have = {}
if os.path.exists(target):
    with open(target, encoding="utf-8") as f:
        have = json.load(f)
with open(recorded, encoding="utf-8") as f:
    new = {k: v for k, v in json.load(f).items() if k not in have}
if new or not os.path.exists(target):
    have.update(new)
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(have, f)
    os.replace(tmp, target)
    print(f"recorded LLM answers: {len(new)} added to {target}")
PY
fi
exec "$@"
