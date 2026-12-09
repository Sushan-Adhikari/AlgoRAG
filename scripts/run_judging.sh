#!/usr/bin/env bash
# Run every remaining generation and judging stage of the study, unattended, then the analysis.
#
#   generators: DeepSeek-V4.1-Flash (API), Gemma 4 E2B (local, Ollama), Mistral Small 3.2 (OpenRouter)
#   judges:     gpt-5-mini (primary), DeepSeek-V4.1-Flash, Claude Haiku 5.5 (OpenRouter)
#
# A judge never grades answers from its own model family (enforced in algorag.pipeline). Each stage
# resumes from the request cache, so the script can be stopped and restarted at any point, and a
# stage whose provider reports an exhausted balance or quota waits and retries.
set -u
cd "$(dirname "$0")/.."
log() { echo "[$(date -u +%FT%TZ)] $*"; }
run() { log "$1"; shift; scripts/run_until_complete.sh "$@"; }
status() { .venv/bin/python -m algorag.pipeline status 2>/dev/null | awk -v k="$1" '$0 ~ "^"k" " {print ($(NF-2) == $NF)}'; }
export PAUSE_SECONDS="${PAUSE_SECONDS:-600}" MAX_PASSES="${MAX_PASSES:-100}"

until [ "$(status 'generate gemma')" = "1" ]; do log "waiting for Gemma generation"; sleep 300; done
.venv/bin/python -m algorag.pipeline environment --tag after_generation

run "1. primary judge (gpt-5-mini): Gemma answers" judge-answers --judge openai --generators gemma --workers 6
run "2. second judge (DeepSeek): Gemma answers" judge-answers --judge deepseek --generators gemma --workers 4

until grep -q '^OPENROUTER_KEY=..' .env; do log "waiting for OPENROUTER_KEY in .env"; sleep 120; done
run "3. Mistral Small 3.2: all seven conditions" generate --generator mistral --workers 4
until [ "$(status 'generate mistral')" = "1" ]; do log "Mistral generation incomplete; retrying"; sleep 600;
  scripts/run_until_complete.sh generate --generator mistral --workers 4; done

run "4. primary judge (gpt-5-mini): Mistral answers" judge-answers --judge openai --generators mistral --workers 6
run "5. second judge (DeepSeek): Mistral answers" judge-answers --judge deepseek --generators mistral --workers 4
run "6. third judge (Claude Haiku 5.5): all passages" judge-passages --judge haiku --workers 4
run "7. third judge (Claude Haiku 5.5): all answers" judge-answers --judge haiku --workers 4
run "8. primary judge re-run, reshuffled answer order (test-retest), seeded sample" \
  judge-answers --judge openai_reshuffled --sample 60 --workers 6

log "9. analysis"
.venv/bin/python -m algorag.pipeline status
.venv/bin/python -m algorag.analysis
log "done"
