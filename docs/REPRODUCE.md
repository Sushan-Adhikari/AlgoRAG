# Reproducing the AlgoRAG experiments

The study has three reproducibility levels. Each one is checked by a command below.

| Level | What it reproduces | Needs | Exact? |
|---|---|---|---|
| **A. Re-analysis** | Every number, table and figure in the paper from the archived raw outputs | Python only | Bit-for-bit |
| **B. Retrieval** | Corpus, chunks, embeddings and all retriever rankings | Internet (to download three openly licensed books), CPU | Bit-for-bit corpus; rankings verified against the archive |
| **C. Re-generation** | New model answers and judgments | Ollama (local model) and/or API keys | Local model: same seed/settings; APIs: comparable, not identical |

All parameters are frozen in `experiments/config.json`.

## Environment

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest tests.test_core tests.test_stats tests.test_replay -v
```

## A. Re-analysis (no network, no models)

```bash
.venv/bin/python -m algorag.analysis
```

This reads `experiments/{questions,retrieval}.jsonl`, `generations/*.jsonl` and `judgments/*.jsonl`, then writes
`experiments/analysis/results.json` and `paper/generated/` (LaTeX macros, tables and figures). It also
records the SHA-256 of each input it read in `results.json → inputs`. Only records whose request hash
matches the request implied by the current config and retrieval are used, so an answer or judgment made
from an older corpus, prompt or setting can never enter the analysis. Embedding-cosine scores use the
archived `experiments/analysis/answer_embeddings.npz` (keyed by text hash), so no model is loaded.

`python -m algorag.pipeline status` prints, for every stage, how many expected requests have a current,
successful record.

## B. Corpus and retrieval

```bash
.venv/bin/python -m algorag.pipeline questions   # 179 rows -> 170 distinct questions
.venv/bin/python -m algorag.pipeline corpus      # downloads + verifies SHA-256 of all three books, extracts, chunks
.venv/bin/python -m algorag.pipeline index       # all-mpnet-base-v2 @ pinned revision, exact (no ANN)
.venv/bin/python -m algorag.pipeline retrieve
```

`corpus` refuses any download whose SHA-256 differs from the pin in `algorag/corpus.py`. The resulting
`experiments/corpus/chunks.jsonl` must match `chunks_jsonl_sha256` in `corpus/manifest.json`.

### Corpus sources and licences

| Source | Licence | URL |
|---|---|---|
| Jeff Erickson, *Algorithms* (1st ed., 2019) | CC BY 4.0 | https://jeffe.cs.illinois.edu/teaching/algorithms/ |
| Lehman, Leighton, Meyer, *Mathematics for Computer Science* (rev. 18 May 2015) | CC BY-NC-SA 3.0 | MIT OpenCourseWare 6.042J Spring 2015 |
| Dinneen, Gimel'farb, Wilson, *Introduction to Algorithms and Data Structures* (4th ed., 2016) | CC BY-NC 3.0 | https://www.cs.auckland.ac.nz/textbookCS220/ |

V1's knowledge base contained copyrighted textbooks and course slides that cannot be redistributed. The study therefore
uses only these openly licensed books (the DGW text is the open 4th edition of a book whose
2nd edition was in the V1 corpus). `experiments/corpus/chunks.jsonl` is derived text from them and is
distributed under the same terms (attribution, non-commercial; MCS-derived text is also share-alike).

## C. Re-generation and judging

API keys are read from `.env`, which is never committed: `DEEPSEEK_KEY`, `OPENAI_KEY`, `OPENROUTER_KEY`
(see `.env.example`).

| Role | Model | Family | Scope |
|---|---|---|---|
| Generator | DeepSeek-V4.1-Flash (`deepseek-flash`, thinking disabled) | deepseek | 7 conditions × 170 questions |
| Generator | Mistral Small 3.2 24B (OpenRouter, DeepInfra FP8 only, no fallback) | mistral | 7 conditions × 170 |
| Generator | Gemma 4 E2B (`gemma4:e2b-it-qat`, Ollama, digest in `experiments/environment/`) | google | 4 core conditions × 170 |
| Primary judge | OpenAI `gpt-5-mini` (snapshot 2025-08-07, low reasoning effort) | openai | all answers, all passage pools |
| Test-retest | the same judge, items in a new random order (`openai_reshuffled`) | openai | seeded samples |
| Second judge | DeepSeek-V4.1-Flash | deepseek | Gemma's and Mistral's answers, all passage pools |
| Third judge | Claude Haiku 5.5 (OpenRouter, Anthropic endpoint only, low reasoning effort) | anthropic | all answers, all passage pools |

A judge never grades answers from its own family. The rule is enforced in code (`judgeable_generators`,
`answer_judge_requests`) and covered by `tests/test_core.py`.

```bash
.venv/bin/python -m algorag.pipeline generate --generator deepseek --workers 4
.venv/bin/python -m algorag.pipeline generate --generator gemma        # local; one request at a time
scripts/run_judging.sh                                                # everything else, then the analysis
.venv/bin/python -m algorag.pipeline status                           # done / expected for every stage
```

`scripts/run_judging.sh` runs the remaining stages in order through `scripts/run_until_complete.sh`, which
re-runs a stage until a full pass has no failed request (rate-limited requests are retried on the next pass).
A stage stops at once when a provider reports an exhausted balance or quota, and the driver waits and retries.

```bash
.venv/bin/python -m algorag.provenance   # asks OpenRouter which provider served each archived request
```

The answers are archived in `experiments/environment/openrouter_generations.jsonl` and summarized in
`results.json` (`openrouter_provenance`), so the paper's provider claims are checked against
OpenRouter's own records, not only the request settings.

Every request is hashed. Its full request body and response are appended to `experiments/generations/*.jsonl`
or `experiments/judgments/*.jsonl`, so reruns skip completed calls and never mix old and new requests.
Hosted models change over time, and the judges accept only their default temperature, so re-running them
yields new evidence, not the archived bytes. Level A remains exact. Run logs are in `experiments/logs/`.

## Human validation

The design is fixed in `algorag/human.py`: 40 answers per generator, stratified by the primary judge's grade,
no question repeated within a generator, dealt into 3 balanced sets of 40; each set is graded by at least two
raters who never see the system, condition or any judge's grade.

```bash
.venv/bin/python -m algorag.human packet
# writes experiments/human/items.json, key.json (never shown to raters), rater_guide.txt and create_forms.gs
```

Open https://script.google.com, create a project, paste `experiments/human/create_forms.gs`, run `createNextPart` (repeat until the log says all sets are complete)
and copy the three form links from the execution log. When the raters are done, download each response
sheet as CSV (File > Download > CSV) and import them:

```bash
.venv/bin/python -m algorag.human import set1.csv set2.csv set3.csv
.venv/bin/python -m algorag.analysis   # adds Krippendorff's alpha and judge-vs-human agreement
```
