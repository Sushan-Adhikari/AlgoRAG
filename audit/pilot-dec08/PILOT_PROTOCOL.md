# AlgoRAG V2 experiment protocol

## Research question and primary comparison

For theoretical computer science questions, does adding retrieved material improve mathematical correctness under a fixed generator and answer prompt? Compare dense retrieval with zero-shot generation on the same held-out problems. Score each answer for whether its conclusion and necessary reasoning are correct. Report response completion separately. The other comparisons characterize mechanisms and are secondary. Record the final protocol and dataset hashes before inspecting test results.

## Conditions

Every condition uses the same model digest, required answer instructions, decoding options, and output token limit. The prompt receives retrieved passages or demonstrations only where the condition calls for them. Few-shot demonstrations add input tokens by design. Use answer examples written independently of the test problems and inspect problem-family overlap before freezing them.

| Condition | Input and retrieval |
|---|---|
| Zero-shot | Question alone |
| Few-shot | Question and two fixed demonstrations |
| Dense | Dense search using the original query |
| Dense + normalization | Dense search using the same normalization applied to indexed passages |
| Dense + reranking | Dense search followed by the existing heuristic ranker |
| Dense + normalization + reranking | Both retrieval changes |
| Few-shot + normalized and reranked retrieval | Both retrieval changes with the same two demonstrations |

Compare dense retrieval with normalization while holding reranking off, and compare reranking with normalization held fixed. The local runner rotates condition order by one per question to spread model warm-up and caching effects. Record whether ablations actually change top-k passage IDs, their order, or the input text.

## Corpus and benchmark freeze

- Record source permissions and identities, corpus and index hashes, the embedding revision, parser versions, chunking settings, and exact generator settings.
- Review question wording and gold solutions. Record assumptions such as graph direction, recurrence domain, the machine model, and the definition of 3-CNF. Group equivalent problem families before splitting. Keep demonstrations and development examples away from final test families.
- Check the final corpus for exact and rephrased copies of benchmark problems and worked answers. Distinguish generally relevant instructional material from solutions to test problems. Write graded relevance judgments for a retrieval subset before running the final configurations.
- Pilot until both prompt budget and rater agreement are adequate. Freeze the test configuration and the rubric before the final run. Keep the local historical pilot as a diagnostic.

## Rating and reporting

For correctness, score 0 for a wrong conclusion or an invalid core argument, 1 for a valid partial solution or a correct conclusion with an essential justification missing, and 2 for a fully correct response with the required reasoning. Use adjudicated gold solutions that allow valid alternative proofs and state which omissions are material. Score instructional clarity separately from correctness. Two reviewers should rate independently, adjudicate disagreements, and report agreement before adjudication.

For evidence support, review factual and mathematical claims against the exact passages presented to the model. Evaluate citations against the prompt's passage identifiers and distinguish claims derived from general knowledge or valid reasoning. Answers may mention retrieved materials and thereby reveal clues about the condition, even when the reviewer packet removes condition labels.

Report completion, truncation, and failed attempts with their denominators. Report correctness on matched completed pairs and report the fraction of all scheduled attempts producing a fully correct answer. For the primary paired comparison, calculate an effect and 95% confidence interval over problem families, retaining all variants from a sampled family together. Report the number of paired items. Treat secondary ablations as such and account for multiple comparisons if making significance claims. Use BLEU and ROUGE as lexical diagnostics. Report representative failures and include topic counts.

## Highest-value extensions

1. Add a BM25 baseline and test fusion only if the dense and sparse rankings show complementary relevance. Validate top-k ranks on hand-labeled examples before adding another model condition.
2. Add a matched subset with equivalent notation variants and hard negative passages. Check whether a retrieval change improves retrieval relevance and answer correctness together.
3. Repeat a prespecified subset with another fixed model snapshot or generation seed to test whether the main effect is specific to one model. Keep the primary result scoped to the models and corpus actually evaluated.

## Local diagnostic

Use `evaluation.local_run` with a new index and a new output directory. The default activates all seven conditions. Passing `--limit 7` uses the first distinct question per topic for the archived dataset. The run records exact requests, raw local Ollama replies, model and index provenance, stop reasons, and separate rating and condition-key files. Use `--resume` only with identical settings. Keep the raw request and passage records local while material permissions are unresolved.

See the [local commands](RUN_EVALUATION.md#fresh-local-diagnostic). The primary endpoint requires human judgments. A small historical pilot establishes whether the pipeline and controls work.
