# Aggregate Consistency Verification

This repository provides the reference implementation of VeriJoin Modules 1–3 alongside an offline verification suite. Every check below runs locally without model weights, external API calls, or benchmark databases.

## Offline Verification Commands

Run both commands from the repository root using Python 3.12+ (SQLite 3.37+) with `requirements.txt` installed:

```bash
# 1. Verify SHA-256 checksums across 18 exported CSV extracts and 2,325 selected paper cells
python -B scripts/verify_reproduction.py

# 2. Run all automated protocol, pipeline, workbench, and release-hygiene tests
python -B -m unittest discover -s tests
```

## What `verify_reproduction.py` Verifies

- **Archive Integrity:** Validates SHA-256 checksums in `data_manifest/provenance.json` across all 18 exported de-identified CSV files spanning five evaluation archives (`results_summary/*.csv` and `data_manifest/paper_cells.csv`).
- **Selected Aggregate Consistency:** Recomputes rates from exact integer counts (half-up rounding) and verifies **2,325 selected aggregate cells across 14 paper tables and panels** with zero differences. Covered panels span main performance, subgroup strata, scoring sensitivity, Module 1 alert profiles, and Module 3 recovery counts across native-BF16 (`Qwen3.6-35B-A3B`, `Qwen3.8-27B`, `Gemma-4-26B-A4B-it`) and standalone FP8 (`Qwen4-35B-A3B-FP8`) summaries.
- **Per-Database Counts:** The exported extracts include selected per-database counts (`results_summary/bf16_clusters.csv` and `results_summary/fp8_clusters.csv`) that sum exactly to the reported totals across all 25 schema-disjoint evaluation databases (`1,222` pairs / `2,444` roles per arm).

## Explicit Verification Boundaries

The package includes selected per-database counts but **does not** include all inputs needed to reproduce every reported confidence interval. Specifically:

- **No end-to-end benchmark runner** is distributed.
- **No raw model traces, per-query predictions, or model-serving inference runs** are included.
- **No timing rerun, cluster bootstrap resampling, or exact significance-test recomputation** is performed by `scripts/verify_reproduction.py`.
- Verification confirms exported aggregate consistency and local reference-implementation behavior only.

## Offline Automated Test Suite

`python -B -m unittest discover -s tests` verifies local implementation behavior without external network access (Live-mode tests exercise local loopback mock servers only):

- `tests/test_pipeline.py` & `tests/test_ground.py`: AST access closure, Module 1 join probing, Module 2 catalog auditing and deterministic routing, optional `+Repair` re-verification, and Module 3 trial execution and value recovery.
- `tests/test_web.py`: VeriJoin Workbench HTTP endpoints over local loopback (including mock Live-mode endpoints), `verijoin/explorer.py` role-scoped previews, live role and policy management, server-side policy validation, and four-stage Compare & Ablation Lab behavior.
- `tests/test_release.py`: Aggregate consistency check, synthetic fixture integrity, config checks, client-side `policy.json` validation and formula-safe CSV escaping, media container signatures, and release hygiene scans.
