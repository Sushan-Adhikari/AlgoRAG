# Replay the archived v1 outputs

This is the audit of arXiv v1. The current study's pipeline is described in [REPRODUCE.md](REPRODUCE.md).

The offline workflow measures the saved V1 outputs. It verifies the exact question, reference, and metadata order, and recomputes scores from each candidate/reference pair. The V1 output and checkpoint files are historical evidence. The correction command writes its own artifacts.

## Reproduce the results

From the repository root with CPython 3.12:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements_replay.txt
python run_paper_evaluation.py --check
python run_paper_evaluation.py --output-dir /tmp/algorag-replay
```

The check flag compares every generated file to the saved copy byte for byte. Use the output directory option to replay into a separate directory. With no flags, the command regenerates [audit/v1/replay](../audit/v1/replay); `python -m algorag.analysis` turns `aggregates.json` into the macros used in the paper's "Changes from Version 1" section.

Run the test suite, which includes the archived-output regressions, with the test dependency set.

```bash
python -m pip install -r requirements_tests.txt
python -m unittest discover -s tests -v
```

| Output | Contents |
|---|---|
| aggregates.json | Counts, descriptive statistics, input hashes, and the SacreBLEU signature |
| archival_rows.jsonl | A typed record of each historical row's metrics, stable question ID, and duplicate relationship |
| duplicate_decisions.csv | The nine duplicate groups, original 1-based positions, and reference triage |
| results.tex | Macros used by the earlier correction draft (`audit/v1/correction-draft/`) |

[ERRATA.md](../audit/ERRATA.md) explains the changed terminology and documents the limitations of the archive. To verify the entire original snapshot if you have the original PDF locally, run the following from the repository root.

```bash
shasum -a 256 -c audit/v1/SHA256SUMS
git show "$(cat audit/v1/commit_sha.txt):README.md" | shasum -a 256
```

Compare the second digest with [README.sha256](../audit/v1/README.sha256). The replay itself requires only the frozen dataset and detailed responses listed in [SHA256SUMS](../audit/v1/SHA256SUMS).

## Superseded material

`audit/v1/correction-draft/` holds a short correction note drafted before the new experiments were run.
`audit/pilot-dec08/` holds an exploratory local pilot harness and protocol from the same day. The
published study replaces both; they are kept for the record.
