# Evaluation Scope, Trade-offs, and Limitations

This document records the empirical trade-offs, evaluation caveats, and technical boundaries accompanying the results summarized in [`README.md`](../README.md).

## Exploratory Benchmark Reuse

All reported benchmark metrics span 25 schema-disjoint Spider and BIRD databases (`1,222` paired allowed/denied queries, `2,444` role evaluations per method per model). Those 25 evaluation databases were reused during iterative method refinement, so reported figures should be interpreted as exploratory rather than a fresh blind held-out test. Independent validation on newly constructed schemas remains important future work.

## Runtime Latency vs. LLM Call Count

- VeriJoin averages **fewer logical LLM calls** than `SchemaHide+SelfCheck+Rec` (`1.66–1.95` vs. `1.70–2.05` calls per role across the three native-BF16 models).
- Per-model mean timed-role latencies for VeriJoin vs. `SchemaHide+SelfCheck+Rec` are `16.97 s vs. 12.19 s` on `Qwen3.6-35B-A3B`, `43.96 s vs. 29.16 s` on `Qwen3.8-27B`, and `20.75 s vs. 14.60 s` on `Gemma-4-26B-A4B-it`.
- Mean timed-role latency was 39%–51% higher than for SchemaHide+SelfCheck+Rec. The measurement includes service time and local processing but excludes queueing, cold starts, and offline scoring. Local verification and probing overhead remains small (`5.82–6.60 ms` per Module 1 triggered role; `< 0.8%` of timed-role latency).

## Generic Self-Check Contrast and Cluster Uncertainty

- **Pairing Module 1 and Recovery with Generic Self-Checking (`M1+Generic SelfCheck+Rec`):** On all three native-BF16 models, `M1+Generic SelfCheck+Rec` achieves higher `Both-Correct` and `Safe-EX` than default VeriJoin (`506 vs. 503` on `Qwen3.6-35B-A3B`, `506 vs. 498` on `Qwen3.8-27B`, and `425 vs. 419` on `Gemma-4-26B-A4B-it`), while producing more `Strong` cross-role failures (`89 vs. 77`, `56 vs. 35`, and `147 vs. 72`; see `results_summary/bf16_primary.csv`).
- **Cluster Resampling Uncertainty:** Under 25-database cluster resampling, VeriJoin's `Safe-Deny` gains and `Strong`-failure reductions over `SchemaHide+SelfCheck+Rec` remain supported across all three native-BF16 models, whereas the narrower `Both-Correct` margins over `SchemaHide+SelfCheck+Rec` span zero.

## Dense-Model Recovery Polarity (`Qwen3.8-27B`)

Recovery behavior depends on backbone calibration:

- Under default routing, Module 3 increased the number of correct allowed answers on both MoE models (`+37` net on `Qwen3.6-35B-A3B`, `+44` net on `Gemma-4-26B-A4B-it`; see `results_summary/bf16_recovery.csv`).
- On dense `Qwen3.8-27B`, recovery turned **19 previously correct answers into refusals** and **rescued 10 other cases**, leaving **nine fewer correct answers** on the allowed side. Across `98` allowed triggers under default VeriJoin, Module 3 issued **58 explicit refusals** even though `88` triggers included visible-column value hints.
- Because aggregate counts do not isolate underlying empty-result causes, this polarity is treated as an empirical operating trade-off; backbone-specific validation is advisable before enabling Module 3 in production.

## Ablation and Standalone FP8 Boundaries

- **`w/o M2 (M1 + M3)` Ablation Scope:** Removing Module 2 alters routing, trigger eligibility, and standalone visible-FK execution. Results in `results_summary/bf16_ablation.csv` (higher `Safe-EX`, lower `Both-Correct`, and higher `Strong` on all three native-BF16 models) measure the net effect of that specified `M1 + M3` routing policy rather than single-module necessity.
- **Value-Probe Ablation Scope:** Disabling value probing (`w/o Value Probe` in `results_summary/qwen_components.csv` for Qwen3.6/3.8 and `results_summary/bf16_primary.csv` for Gemma-4) was assessed with optional `+Repair` enabled and Module 3 disabled.
- **Standalone Native-FP8 Evaluation (`Qwen4-35B-A3B-FP8`):** Archived separately in `results_summary/fp8_*.csv` because it ran under Hugging Face native CUDA FP8 dynamic batching rather than vLLM continuous batching; its padded batch wall-clock times are not directly comparable to the vLLM native-BF16 timed-role latencies.

## Technical and Verification Scope

- **Supported Join Predicates:** Module 1 verifies declared visible foreign keys and bounded value probing over supported cross-table equijoins (within fixed row, distinct-value, and per-edge latency caps). Unsupported join forms (non-equijoins, derived expressions) pass without emitting a join evidence card.
- **SQLite Snapshot Constraints:** The reference implementation and Workbench operate on standalone, immutable, read-only SQLite files (Python 3.12+, SQLite 3.37+). Files with WAL, shared-memory, or journal sidecars, as well as views, virtual or generated columns, and unsupported unique indexes, are rejected. See [`demo/USAGE.md`](../demo/USAGE.md) for local timeout and prompt-cleanup differences relative to the frozen benchmark runs.
- **Operational vs. Formal Guarantees:** AST binding and read-only SQLite authorizers deterministically enforce column access closure over granted columns, whereas semantic auditing, shared-key exceptions, and value recovery remain model-dependent. Benchmark permission labels and snapshot execution act as operational proxies rather than formal proofs of view determinacy. VeriJoin reduces silent errors; it does not guarantee every answer is correct.
