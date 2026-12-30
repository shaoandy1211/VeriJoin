# Data Inventory and Privacy Boundary

This document defines what data artifacts are included in this repository, what upstream benchmark assets are excluded, and how local Workbench data is handled.

## Included in This Repository

1. **Synthetic Enterprise Demo Database (`demo/enterprise_demo.sqlite`):**
   - Generated deterministically by `demo/build_demo_db.py`.
   - Contains three fictional tables (`accounts`, `tickets`, `agents`) designed exclusively to exercise role-scoped DDL projection, hidden foreign-key detection, missing-filter auditing, and value recovery.
2. **De-Identified Aggregate Result Summaries (`results_summary/` and `data_manifest/`):**
   - Exported integer counts, aggregate rates, timing summaries, and SHA-256 verification manifests across native-BF16 (`Qwen3.6-35B-A3B`, `Qwen3.8-27B`, `Gemma-4-26B-A4B-it`) and standalone FP8 (`Qwen4-35B-A3B-FP8`) evaluations.
   - Contains zero benchmark database names, schema definitions, column names, natural-language questions, SQL strings, or row values.
3. **Documentation Media (`assets/`):**
   - Architecture and aggregate result plots (`fig2_architecture.png`, `fig6_main_comparison.png`, `fig7_pareto_frontier.png`), explainer media (`verijoin_method_animation.gif`, `verijoin_method_explainer.mp4`, `verijoin_method_explainer.srt`), and Workbench walkthrough media (`demo_preview.gif`, `verijoin_demo.mp4`, `verijoin_demo.srt`).
   - `assets/fig1_problem_teaser.png` and the explainer's toy example use a fictionalized miniature schema inspired by a development-split pattern; no evaluation-suite records are shown.

## Excluded Upstream Assets

To respect third-party licenses and prevent evaluation-set leakage, this repository distributes **none** of the following:

- Spider, BIRD, or RBAC-Text2SQL schemas, SQLite databases, original natural-language questions, reference SQL queries, or raw database rows.
- Per-query model prompts, raw completions, or execution logs from benchmark runs.
- Pre-trained LLM weights or tokenizers.

## Obtaining Upstream Benchmarks

Researchers who wish to obtain the underlying Text-to-SQL and RBAC benchmarks should download them directly from their original sources under their respective licenses:

- **Spider:** Yu et al., *Spider: A Large-Scale Human-Labeled Dataset for Complex and Cross-Domain Semantic Parsing and Text-to-SQL Task* (EMNLP 2018).
- **BIRD:** Li et al., *Can LLM Already Serve as A Database Interface? A BIg Bench for Large-Scale Database Grounded Text-to-SQLs* (NeurIPS 2023).
- **RBAC-Text2SQL:** Fei et al., *Benchmarking Text-to-SQL under Role-Based Access Control* (PACMMOD 2026).

## Local Workbench Data Handling

- **Offline Sandbox:** Runs locally on `demo/enterprise_demo.sqlite` using preset model replies paired with live local SQLite execution, AST access gating, and Module 1/2/3 verification. No network requests leave your machine.
- **Custom Snapshots & Live LLM Mode:** Mounting your own read-only SQLite file (`python -B demo/app.py --db /path/to/your.sqlite`) enforces column-level projection locally via `verijoin/projector.py`, `verijoin/sql_guard.py`, and `verijoin/explorer.py`. When you run a query in **Live LLM** mode, the question, authorized DDL, permitted column samples, validated draft, and applicable value hints are sent to your configured OpenAI-compatible endpoint. Connect only approved providers and authorized data, and keep the single-operator Workbench bound to loopback (see [`demo/USAGE.md`](../demo/USAGE.md)).
