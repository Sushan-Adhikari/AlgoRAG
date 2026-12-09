"""Display names shared by the analysis and the LaTeX report."""

TOPIC_NAMES = {
    "asymptotic_analysis": "Asymptotic analysis", "recurrence_relations": "Recurrences",
    "dynamic_programming": "Dynamic programming", "graph_algorithms": "Graph algorithms",
    "np_completeness": "NP-completeness", "sorting_algorithms": "Sorting", "divide_and_conquer": "Divide and conquer",
}
CONDITION_NAMES = {
    "closed_book": "Closed book", "closed_book_few_shot": "Closed book, 3-shot", "random_context": "Random passages",
    "bm25": "BM25", "dense": "Dense", "hybrid_math": "Hybrid + math norm.", "algorag": "AlgoRAG (full)",
}
RETRIEVER_NAMES = {
    "random": "Random (control)", "bm25": "BM25", "bm25_math": "BM25 + math norm.", "dense": "Dense",
    "dense_math": "Dense + math norm.", "hybrid": "Hybrid (RRF)", "hybrid_math": "Hybrid + math norm.",
    "algorag": "AlgoRAG (full)",
}

GENERATOR_NAMES = {"deepseek": "DeepSeek-V4.1-Flash", "gemma": "Gemma 4 E2B (4-bit, local)",
                   "mistral": "Mistral Small 3.2 (24B)"}
JUDGE_NAMES = {"openai": "gpt-5-mini", "openai_reshuffled": "gpt-5-mini, reshuffled re-run",
               "deepseek": "DeepSeek-V4.1-Flash", "haiku": "Claude Haiku 5.5"}
