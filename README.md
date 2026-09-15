# AlgoRAG

AlgoRAG is a retrieval-augmented generation system for teaching theoretical computer science, built to answer proof, complexity-analysis, and algorithm-design questions with pedagogically structured, citation-grounded explanations.

## Paper

Sushan Adhikari, "AlgoRAG: Retrieval-Augmented Generation for Theoretical Computer Science Education," arXiv:2609.14572, 2026. https://arxiv.org/abs/2609.14572

## Overview

Teaching algorithm analysis and complexity theory is difficult because students need formal proofs and asymptotic reasoning explained on demand, which conventional textbooks and static problem sets do not provide. AlgoRAG couples a large language model with a curated, domain-specific knowledge base and a retrieval pipeline tuned for mathematical notation rather than general text.

The knowledge base combines two canonical textbooks (CLRS and Sipser) with 847 lecture slides, 312 practice problems with solutions, 156 worked proof templates, and 89 complexity worksheets. The pipeline adds mathematical entity recognition (distinguishing `O(n)` notation from the variable `O`), notation-aware retrieval, and a pedagogical re-ranking stage that scores retrieved passages on step granularity, worked-example presence, and difficulty match before generation with DeepSeek V3.

The system was evaluated on 179 curated exam-style questions spanning seven TCS topics, reaching a 100% success rate, a pedagogical quality score of 0.7620, and a mean response time of 38.0 seconds. See the paper for the full methodology and discussion.

## Repository structure

```
AlgoRAG/
├── backend/               # RAG implementation and FastAPI server
│   ├── app.py              # API entrypoint (uvicorn app:app)
│   ├── config.py           # Backend, embedding, and retrieval configuration
│   └── rag/
│       ├── embeddings.py    # Embedding backends (local / Gemini / OpenAI)
│       ├── retriever.py     # ChromaDB retrieval + pedagogical re-ranking
│       ├── generator.py     # Generation backends (DeepSeek / Gemini / OpenAI / Ollama)
│       ├── preprocessing.py # Math entity recognition and topic extraction
│       └── ingest.py        # Document parsing and chunking
├── frontend/               # React web client (optional)
├── data/
│   ├── knowledge_base/      # Source textbooks, slides, problems, proofs, worksheets
│   └── vector_db/           # ChromaDB persistent storage
├── evaluation/
│   ├── metrics.py           # BLEU, ROUGE, pedagogical quality metrics
│   ├── experiment_runner.py # Batch experiment orchestration, baseline comparison
│   └── test_datasets/exam_questions/evaluation_dataset.json  # 179 questions + references
├── scripts/
│   ├── ingest_all_data.py   # Knowledge base ingestion into the vector store
│   ├── validate_setup.py    # Environment and configuration checks
│   └── extract_correct_metrics.py  # Recomputes aggregate metrics from per-question results
├── paper_results/          # Evaluation outputs referenced in the paper
├── docs/                   # Architecture and methodology notes
├── run_paper_evaluation.py # Full evaluation entrypoint (179 questions)
└── docker-compose.yml
```

## Setup and installation

Requires Python 3.9+ and, for the optional web client, Node.js.

```bash
git clone https://github.com/Sushan-Adhikari/AlgoRAG.git
cd AlgoRAG

cd backend
pip install -r requirements.txt
cd ..

cp .env.example .env
# Edit .env to select embedding/generator backends and set API keys
```

By default `EMBED_BACKEND=local` (sentence-transformers, no key needed) and `GENERATOR_BACKEND=ollama` (local, free, requires `ollama serve`). For cloud generation, set `GENERATOR_MODEL` to a DeepSeek, Gemini, or OpenAI model name and provide the matching API key in `.env`.

Ingest the knowledge base and validate the environment:

```bash
python scripts/ingest_all_data.py
python scripts/validate_setup.py
```

Start the API server:

```bash
cd backend
uvicorn app:app --reload
```

The optional React frontend lives in `frontend/`; see `frontend/README.md` for details.

## Running the evaluation

The full evaluation reproduces the results reported in the paper by running all 179 questions in `evaluation/test_datasets/exam_questions/evaluation_dataset.json` against the live system.

```bash
export DEEPSEEK_API_KEY="your_key_here"   # or GEMINI_API_KEY / OPENAI_API_KEY
python run_paper_evaluation.py
```

This writes per-question results and aggregate statistics to `paper_results/` and logs progress to `evaluation.log`. A full run takes roughly two hours. Afterward, recompute the aggregate and per-topic statistics from the detailed results:

```bash
python scripts/extract_correct_metrics.py
```

This produces `paper_results/corrected_summary_stats.txt`, `corrected_paper_tables.txt`, and `corrected_aggregate_stats.json`, which hold the metrics reported in the paper. See `docs/RUN_EVALUATION.md` and `evaluation/README.md` for details on running smaller batches, baseline comparisons, and the user-study module.

## Knowledge base

The knowledge base is organized into 15 major topic clusters spanning the undergraduate-to-graduate TCS curriculum: asymptotic analysis, recurrence relations, dynamic programming, graph algorithms, greedy algorithms, divide-and-conquer, sorting and searching, NP-completeness, advanced data structures, amortized analysis, proof methods, and related areas. Each item is tagged with topic, difficulty level, and concept keywords used by the retriever.

The evaluation dataset draws on a subset of seven of these topics: asymptotic analysis, recurrence relations, dynamic programming, graph algorithms, NP-completeness, sorting algorithms, and divide-and-conquer. See `data/knowledge_base/` and `backend/rag/preprocessing.py` for the topic taxonomy used at retrieval time.

## Results

Evaluated on 179 exam-style questions, 240-second timeout per question.

| Metric | Value |
|---|---|
| Success rate | 100.0% |
| BLEU-4 | 0.0000 |
| ROUGE-1 F1 | 0.0963 |
| ROUGE-2 F1 | 0.0285 |
| ROUGE-L F1 | 0.0683 |
| Semantic similarity | 0.0752 |
| Pedagogical quality | 0.7620 |
| Mean response time | 38.0 s |

BLEU-4 is zero across all questions; the paper attributes this to mathematical proofs routinely using logically equivalent but lexically distinct wording, which n-gram metrics penalize regardless of correctness.

### Per-topic breakdown

| Topic | n | ROUGE-1 F1 | ROUGE-L F1 | Pedagogical quality |
|---|---|---|---|---|
| Asymptotic Analysis | 89 | 0.0894 | 0.0654 | 0.7620 |
| Divide-and-Conquer | 8 | 0.0876 | 0.0583 | 0.7300 |
| Dynamic Programming | 17 | 0.0898 | 0.0637 | 0.7935 |
| Graph Algorithms | 21 | 0.1023 | 0.0657 | 0.8086 |
| NP-Completeness | 21 | 0.1285 | 0.0896 | 0.7643 |
| Recurrence Relations | 17 | 0.0903 | 0.0651 | 0.6629 |
| Sorting Algorithms | 6 | 0.1115 | 0.0794 | 0.8250 |

## Citation

```bibtex
@misc{adhikari2026algorag,
  author = {Adhikari, Sushan},
  title  = {{AlgoRAG}: Retrieval-Augmented Generation for Theoretical Computer Science Education},
  year   = {2026},
  eprint = {2609.14572},
  archivePrefix = {arXiv},
  primaryClass  = {cs.LG},
  url    = {https://arxiv.org/abs/2609.14572}
}
```

## License

This project is released under the MIT License. See `CITATION.cff` for citation metadata.
