# Additional V1 evidence checks

**8 December 2026**

## Bundled Chroma snapshot

The SHA-256 of the checked-in SQLite file matches its Git blob content from the initial commit, dcd10b7. SQLite's read-only integrity check returns ok. The database contains one collection named algorag_knowledge, with a vector dimension of 768. Its metadata records 32 indexed passages with 16 distinct exact passage texts. Every record names one of the following six sample-exam PDFs.

| Source basename in index metadata | Indexed rows |
|---|---:|
| sample_exam_all_topics.pdf | 12 |
| sample_exam_asymptotic_analysis.pdf | 4 |
| sample_exam_dynamic_programming.pdf | 4 |
| sample_exam_graph_algorithms.pdf | 4 |
| sample_exam_np_completeness.pdf | 4 |
| sample_exam_recurrence_relations.pdf | 4 |

This snapshot provides evidence about the index in Git. The result archive records five retrieved sources per row and lacks passage identifiers, the index digest, and the actual request contexts. The full corpus used by the historical generation run remains unresolved.

Reproduce the counts from the repository root without opening the database for writing.

```bash
git show dcd10b7:data/vector_db/chroma.sqlite3 | shasum -a 256
shasum -a 256 data/vector_db/chroma.sqlite3
sqlite3 -readonly 'file:data/vector_db/chroma.sqlite3?immutable=1' <<'SQL'
PRAGMA quick_check;
SELECT name, dimension FROM collections;
SELECT COUNT(*) FROM embeddings;
SELECT COUNT(*), COUNT(DISTINCT string_value)
FROM embedding_metadata WHERE key = 'chroma:document';
SELECT SUBSTR(string_value, INSTR(string_value, 'sample_exam_')), COUNT(*)
FROM embedding_metadata
WHERE key = 'source_file'
GROUP BY 1 ORDER BY 1;
SQL
```

## Concrete overlap with the benchmark

Historical dataset row 72 asks for the Master Theorem solution to T(n) = 4T(n/2) + n². The bundled index contains that same worked problem and solution on page 2 of sample_exam_recurrence_relations.pdf and page 4 of sample_exam_all_topics.pdf. The Unicode superscript and the ASCII caret in the dataset express the same recurrence. Row 11 uses the same recurrence as a worked index example on page 1 of sample_exam_recurrence_relations.pdf, while requesting a different solution method. The row 72 overlap is sufficient to flag the bundled snapshot for a leakage review. It does not establish that those passages were retrieved in the historical run.

The examples can be inspected locally by joining the metadata for each indexed passage.

```sql
SELECT DISTINCT p.int_value, d.string_value
FROM embedding_metadata d
JOIN embedding_metadata s ON s.id = d.id AND s.key = 'source_file'
JOIN embedding_metadata p ON p.id = d.id AND p.key = 'page_number'
WHERE d.key = 'chroma:document'
  AND s.string_value LIKE '%sample_exam_recurrence_relations.pdf'
  AND p.int_value IN (1, 2)
ORDER BY p.int_value;
```

## Reference and response spot check

Rows 41 and 154 ask when 2ⁿ overtakes n³. For the eventual crossing, 2⁹ < 9³ while 2¹⁰ > 10³, and 2ⁿ/n³ is increasing for integer n ≥ 4. The larger real root of n ln(2) − 3 ln(n) = 0 is approximately 9.9395. The saved reference for row 154 places the crossing between 10 and 11, even though its own arithmetic at 10 shows the inequality already holds. The saved response for row 154 correctly approximates the eventual crossover, then gives 10 as the first integer for which the inequality holds. It already holds at n = 1. Both benchmark wording and answer assessment need to specify eventual crossover. The row has a true software flag and a structure score of 0.76.

This targeted example identifies a reference inconsistency and an overstatement in a saved answer. It gives no estimate of the prevalence of mathematical errors. The original rows and references remain preserved.
