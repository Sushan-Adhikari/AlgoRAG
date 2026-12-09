"""Prompt templates. Every generation condition uses the same system prompt and question
wording; conditions differ only in the presence of retrieved passages or demonstrations."""

from __future__ import annotations

GENERATION_SYSTEM = (
    "You are a teaching assistant for an undergraduate course on algorithms and the theory of "
    "computation. Answer the student's question correctly and rigorously. Show the key steps of "
    "the reasoning, state the final answer clearly, and keep the answer under 300 words. "
    "Write a self-contained answer: do not mention or cite any reference passages."
)

CONTEXT_HEADER = (
    "Reference passages from course textbooks follow. They may be incomplete or irrelevant; "
    "use them only where they help.\n\n"
)

# Demonstrations written for V2. None of these questions (or close variants) occur in the
# evaluation set; tests/test_core.py checks this against the dataset.
DEMONSTRATIONS = [
    (
        "Show that the harmonic number H_n = 1 + 1/2 + ... + 1/n is Θ(log n).",
        "Compare the sum with integrals of the decreasing function 1/x.\n\n"
        "Upper bound: for k ≥ 2, 1/k ≤ ∫_{k−1}^{k} dx/x, so H_n ≤ 1 + ∫_1^n dx/x = 1 + ln n.\n\n"
        "Lower bound: for k ≥ 1, 1/k ≥ ∫_k^{k+1} dx/x, so H_n ≥ ∫_1^{n+1} dx/x = ln(n+1) ≥ ln n.\n\n"
        "Hence ln n ≤ H_n ≤ 1 + ln n ≤ 2 ln n for n ≥ 3, and therefore H_n = Θ(log n).",
    ),
    (
        "Solve the recurrence T(n) = 7T(n/3) + n^2.",
        "Use the Master Theorem with a = 7, b = 3, f(n) = n^2.\n\n"
        "Compute n^{log_b a} = n^{log_3 7} ≈ n^{1.771}. Since f(n) = n^2 = Ω(n^{log_3 7 + ε}) for "
        "ε ≈ 0.2, we are in Case 3, provided the regularity condition holds.\n\n"
        "Regularity: a·f(n/b) = 7(n/3)^2 = (7/9)n^2 ≤ c·f(n) with c = 7/9 < 1. It holds.\n\n"
        "Therefore T(n) = Θ(f(n)) = Θ(n^2).",
    ),
    (
        "Show that DOMINATING SET (given a graph G and an integer k, does G have a set D of at most "
        "k vertices such that every vertex is in D or adjacent to a vertex of D?) is in NP.",
        "A problem is in NP if a proposed solution (certificate) can be checked in polynomial time.\n\n"
        "Certificate: a list D of vertices.\n\n"
        "Verifier: (1) check that D has at most k distinct vertices of G; (2) for every vertex v, "
        "check that v ∈ D or some neighbour of v is in D. With adjacency lists this takes "
        "O(|V| + |E|) time after marking the members of D.\n\n"
        "If G has a dominating set of size at most k, that set is accepted; if not, no list can "
        "pass both checks. So the verifier is correct and polynomial, and DOMINATING SET ∈ NP.",
    ),
]

SOURCE_LABELS = {"erickson": "Erickson, Algorithms", "mcs": "Lehman et al., Mathematics for Computer Science",
                 "dgw": "Dinneen et al., Introduction to Algorithms and Data Structures"}


def generation_messages(question: str, passages: list[dict] | None, few_shot: bool) -> list[dict]:
    messages = [{"role": "system", "content": GENERATION_SYSTEM}]
    if few_shot:
        for demo_q, demo_a in DEMONSTRATIONS:
            messages += [{"role": "user", "content": f"Question: {demo_q}"},
                         {"role": "assistant", "content": demo_a}]
    if passages:
        blocks = [
            f"[{i}] ({SOURCE_LABELS[p['source_id']]}, p. {p['page_start']})\n{p['text']}"
            for i, p in enumerate(passages, 1)
        ]
        content = CONTEXT_HEADER + "\n\n".join(blocks) + f"\n\nQuestion: {question}"
    else:
        content = f"Question: {question}"
    messages.append({"role": "user", "content": content})
    return messages


# ---------------------------------------------------------------------------------------------
# Judge prompts
# ---------------------------------------------------------------------------------------------
# The six presentation criteria described in V1 (Section 6.2 of arXiv:2609.14572v1). V1's code never
# computed them; V2 has the judge apply them explicitly and reports their mean as the rubric score.
RUBRIC_CRITERIA = ["step_by_step", "notation", "worked_example", "query_coverage", "explanation_depth",
                   "step_justification"]

ERROR_TYPES = [
    "wrong_final_answer", "invalid_or_missing_justification", "misapplied_theorem",
    "wrong_asymptotic_class", "arithmetic_or_algebra_error", "incorrect_algorithm_or_reduction",
    "incomplete_answer", "answers_different_question", "truncated",
]

ANSWER_JUDGE_SYSTEM = (
    "You are an expert grader for a university course on algorithms and the theory of "
    "computation. You grade mathematical correctness only. Ignore writing style, formatting and "
    "length. Work the problem yourself before grading."
)

ANSWER_JUDGE_TEMPLATE = """Question:
{question}

Reference answer(s) written by course staff. They have NOT been verified and may contain errors; check them independently rather than trusting them:
{references}

Below are {n} independent answers to this question, labelled {labels}. They were produced by different systems and appear in random order. Grade EACH answer on its own merits, as if it were the only one; do not rank them against each other.

{answers}

Scale for each answer's mathematical correctness:
2 = correct: the final result is right and the reasoning has no substantive error or gap (minor slips that do not affect the argument are acceptable).
1 = partially correct: the main result is right but the reasoning has a substantive error or gap, or only part of a multi-part question is answered correctly.
0 = incorrect: the final result is wrong, the argument is fundamentally flawed, the answer is cut off before reaching a result, or the question is not answered.

Separately, apply this six-criterion presentation rubric to each answer (1 = criterion met, 0 = not met). These criteria describe presentation, not correctness; judge them independently of the score above.
  step_by_step: clearly enumerated reasoning steps are present.
  notation: mathematical notation is used correctly and consistently.
  worked_example: at least one concrete instance or case analysis is included.
  query_coverage: every sub-question asked in the question is addressed.
  explanation_depth: substantive reasoning beyond a one-line answer is provided.
  step_justification: each logical transition in the argument is explicitly justified.

Also report whether the reference answer itself appears to be mathematically wrong.

Respond with only a JSON object of this form:
{{"reference_appears_wrong": true|false, "grades": [{{"id": "<label>", "score": 0|1|2, "error_types": [zero or more of {error_types}], "rubric": {{"step_by_step": 0|1, "notation": 0|1, "worked_example": 0|1, "query_coverage": 0|1, "explanation_depth": 0|1, "step_justification": 0|1}}, "rationale": "at most 40 words"}}, ...one entry per answer...]}}"""

PASSAGE_JUDGE_SYSTEM = (
    "You are an expert in algorithms and the theory of computation who rates how useful a "
    "textbook passage is for answering a student's question."
)

PASSAGE_JUDGE_TEMPLATE = """Question:
{question}

Below are {n} textbook passages, labelled {labels}, in random order. Rate EACH passage independently: how useful is it for writing a correct answer to the question?
2 = directly useful: it contains a definition, theorem, method, or worked example that a correct answer would use.
1 = topically related: same area, but it would not materially help answer this question.
0 = not useful.

{passages}

Respond with only a JSON object mapping every label to its score, for example {{"P1": 0, "P2": 2}}."""


def answer_judge_messages(question: str, references: list[str], answers: list[tuple[str, str]]) -> list[dict]:
    """answers: [(label, text)] already shuffled by the caller."""
    refs = "\n".join(f"({i}) {ref}" for i, ref in enumerate(references, 1))
    blocks = "\n\n".join(f"Answer {label}:\n<<<\n{text}\n>>>" for label, text in answers)
    user = ANSWER_JUDGE_TEMPLATE.format(
        question=question, references=refs, n=len(answers), labels=", ".join(l for l, _ in answers),
        answers=blocks, error_types=", ".join(ERROR_TYPES),
    )
    return [{"role": "system", "content": ANSWER_JUDGE_SYSTEM}, {"role": "user", "content": user}]


def passage_judge_messages(question: str, passages: list[tuple[str, str]]) -> list[dict]:
    """passages: [(label, text)] already shuffled by the caller."""
    blocks = "\n\n".join(f"Passage {label}:\n<<<\n{text}\n>>>" for label, text in passages)
    user = PASSAGE_JUDGE_TEMPLATE.format(question=question, n=len(passages),
                                         labels=", ".join(l for l, _ in passages), passages=blocks)
    return [{"role": "system", "content": PASSAGE_JUDGE_SYSTEM}, {"role": "user", "content": user}]
