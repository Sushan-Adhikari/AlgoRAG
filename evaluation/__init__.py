"""The v1 evaluation code under audit.

`metrics` holds the v1 scoring functions (BLEU, ROUGE and the "pedagogical quality" heuristic), with the
measurement fixes the audit applied; `replay` recomputes the archived v1 outputs (see docs/RUN_EVALUATION.md).
The study's own pipeline is the `algorag` package.
"""

from .metrics import EvaluationMetrics, quick_evaluate

__all__ = ["EvaluationMetrics", "quick_evaluate"]
