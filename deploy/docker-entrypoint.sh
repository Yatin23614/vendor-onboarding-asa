#!/bin/sh
# Prepares the data folder, then runs the command (the web server by default).
set -e
mkdir -p "$VO_VAR_DIR"
# Seed the LLM cache with the recorded readings of the sample documents, so a demo with an API key
# makes almost no LLM calls (free-tier keys allow only a few a minute). The app imports this file into
# its database cache on first use and never replaces an answer already stored there.
if [ ! -f "$VO_VAR_DIR/extract_cache.json" ] && [ -f tests/fixtures/llm_answers.json ]; then
  cp tests/fixtures/llm_answers.json "$VO_VAR_DIR/extract_cache.json"
fi
exec "$@"
