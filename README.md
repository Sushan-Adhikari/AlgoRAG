# AlgoRAG

Code and data for **Does Retrieval Help Language Models Answer Theoretical Computer Science Questions?
A Controlled Evaluation** ([arXiv:2609.14572](https://arxiv.org/abs/2609.14572)): a controlled, fully
reproducible evaluation of retrieval-augmented generation (RAG) for theoretical computer science
questions (algorithm analysis, recurrences, dynamic programming, graph algorithms, NP-completeness).

> **Version 2 (December 2026)** replaces the evaluation in arXiv:2609.14572v1. The v1 evaluation had
> no baselines, did not measure correctness, and described metrics that differed from the code. See the
> paper's "Changes from Version 1" section and [audit/ERRATA.md](audit/ERRATA.md).

## What the study does

```mermaid
flowchart LR
    Q[Question] --> N[Math<br/>normalization]
    N --> B[BM25]
    N --> D["Dense<br/>(MPNet)"]
    C[("Open corpus<br/>3 books, 3,129 chunks")] -. index .-> B
    C -. index .-> D
    B --> R[RRF fusion]
    D --> R
    R --> P[Pedagogical<br/>rerank]
    P -- top 4 --> G["Generator<br/>(fixed prompt)"]
    Q --> G
    G --> J["Blind LLM judge<br/>(other family)"]
    J -. agreement .-> J2[Two more<br/>LLM judges]
```

Each retrieval stage can be switched off on its own, which gives the ablations; the closed-book and
random-passage conditions bypass retrieval altogether.

- **Corpus**: three openly licensed textbooks (Erickson, *Algorithms*; Lehman, Leighton & Meyer,
  *Mathematics for Computer Science*; Dinneen, Gimel'farb & Wilson, *Introduction to Algorithms and
  Data Structures*), fetched from official URLs and verified by SHA-256.
- **Retrievers**: BM25, dense (all-mpnet-base-v2), hybrid (RRF), each with and without mathematical
  notation normalization, plus pedagogical reranking (AlgoRAG) and a random-passage control.
- **Generation**: the same prompt with and without retrieved passages, for three open-weight models of
  very different size: DeepSeek-V4.1-Flash (API), Mistral Small 3.2 24B (OpenRouter, one pinned
  provider) and Gemma 4 E2B (4-bit, local through Ollama). Conditions: closed book, 3-shot, random
  passages, BM25, dense, hybrid + math, AlgoRAG (the two larger models get all seven).
- **Judging**: a blinded LLM judge (gpt-5-mini, a family distinct from every generator) grades
  mathematical correctness (0/1/2), a six-criterion presentation rubric and passage usefulness. Two more
  judges (DeepSeek-V4.1-Flash and Claude Haiku 5.5) re-grade under a rule, enforced in code, that no
  judge grades its own family's answers; a test-retest re-run measures consistency. A blinded
  human-grading study (`algorag/human.py`) is prepared, and its results will be added when grading is
  complete.
- **Statistics**: paired bootstrap confidence intervals over questions, exact McNemar tests,
  Holm correction for the pre-specified contrasts, Krippendorff's alpha for agreement.

## Main findings

All numbers are from `experiments/analysis/results.json`; intervals and tests are in the paper.

- **Retrieval works.** The full AlgoRAG pipeline has the highest nDCG@4 (0.744) under all three judges, and
  mathematical normalization improves lexical retrieval (BM25 +0.053, hybrid +0.046 nDCG@4).

  <img src="docs/figures/fig_retrieval.png" alt="nDCG@4 of each retriever under the three judges, with 95% bootstrap intervals" width="520">
- **Answers do not improve.** No retrieval condition significantly raises any generator's fully-correct
  rate under any judge. DeepSeek-V4.1-Flash is near the ceiling without retrieval (95.9%).
- **Retrieval hurts the smallest model.** Gemma 4 E2B drops from 81.2% closed book to 68.2% with dense
  passages (Holm-adjusted p = 0.007), and the drop replicates under the DeepSeek and Claude judges, after
  removing answers that mention the passages, and when the passages are judged relevant. Mistral Small 3.2,
  which answers fewer questions correctly without retrieval (76.5%), is not harmed.

  <img src="docs/figures/fig_retrieval_effect.png" alt="Change in the fully-correct rate relative to closed book, per condition and generator, with 95% intervals" width="520">

  *Change in the fully-correct rate relative to closed book under the primary judge; hollow markers are
  the controls (few-shot, random passages); filled markers are retrieved passages. Intervals left of zero
  mean the condition lowered accuracy. Paired bootstrap 95% intervals over questions.*
- **Lexical scores do not measure correctness.** BLEU, ROUGE, chrF and embedding similarity reach AUROC
  0.52 to 0.62 for separating correct answers; a text-structure heuristic is at chance (0.47).

  <img src="docs/figures/fig_validity.png" alt="AUROC of each automatic score for separating fully correct answers from the rest" width="520">
- **Benchmark references need checking.** 6 of the 170 reference answers contain a substantive error.

## Reproduce

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests
.venv/bin/python -m algorag.analysis          # every number, table and figure, from archived outputs
cd paper && latexmk -pdf main.tex
```

The analysis needs no API key and no network: every model request and response is archived under
[experiments/](experiments). Rebuilding the corpus, index and retrieval, and re-running generation and
judging, are described in [docs/REPRODUCE.md](docs/REPRODUCE.md).

## Layout

| Path | Contents |
|---|---|
| [algorag/](algorag) | corpus extraction, math normalization, retrievers, prompts, LLM cache, pipeline, statistics, analysis |
| [experiments/](experiments) | frozen config, questions, corpus chunks and manifest, retrieval results, all generations and judgments |
| [paper/](paper) | LaTeX source (`main.tex`); `generated/` is written by the analysis |
| [docs/](docs) | reproduction guides; `figures/` holds the README figures, written by the analysis |
| [tests/](tests) | unit tests |
| [evaluation/](evaluation), [run_paper_evaluation.py](run_paper_evaluation.py) | v1's scoring code (under audit) and the replay of the archived v1 outputs |
| [audit/](audit) | v1 errata, the replayed v1 results, and superseded drafts |
| [scripts/](scripts) | `run_judging.sh` and `run_until_complete.sh`, the batch drivers for generation and judging |

The v1 demo application (FastAPI backend and React frontend) is no longer on this branch; it is preserved
at the [`v1.0`](https://github.com/Sushan-Adhikari/AlgoRAG/tree/v1.0) tag.

`paper/main.tex` has three switches: `\arxivtrue` builds the arXiv version, which includes the changes from
v1; `\arxivfalse` builds the stand-alone manuscript for journal or conference submission; `\anontrue`
builds that manuscript without author, affiliation or repository link, for double-blind review;
`\humanfalse` describes the human grading as planned, and `\humantrue` will report it once the grades are in.

## Licences

Code: MIT ([LICENSE](LICENSE)). `experiments/corpus/chunks.jsonl` is derived from the three textbooks and
is distributed under their licences (CC BY 4.0; CC BY-NC-SA 3.0; CC BY-NC 3.0); the PDFs themselves are
downloaded from their authors' sites, not redistributed here.

## Citation

See [CITATION.cff](CITATION.cff).
