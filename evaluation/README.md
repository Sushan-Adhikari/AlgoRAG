# evaluation/

The scoring code of the first version of AlgoRAG, kept because the study audits it.

| File | Contents |
|---|---|
| `metrics.py` | v1's BLEU, ROUGE and "pedagogical quality" heuristic, with the measurement fixes listed in [audit/ERRATA.md](../audit/ERRATA.md). The study reports the heuristic under the name "structure heuristic". |
| `replay.py` | Recomputes every score from the archived v1 outputs; run it through `run_paper_evaluation.py` ([docs/RUN_EVALUATION.md](../docs/RUN_EVALUATION.md)). |
| `test_datasets/exam_questions/` | The v1 question set with reference answers (179 rows; the study uses the 170 unique questions). |

The v1 demo application (FastAPI backend, React frontend, experiment runner) is at the `v1.0` tag.
The study's pipeline is the [`algorag`](../algorag) package; see [docs/REPRODUCE.md](../docs/REPRODUCE.md).
