# VeriJoin

VeriJoin checks whether a proposed SQLite query can answer a question faithfully under column-level permissions. Balanced can request one repair. Strict shares the same review and refuses when a repair would be required.

This package accompanies *VeriJoin: Faithful Answering and Safe Refusal for Role-Based Multi-Table Text-to-SQL*. The [MIT License](LICENSE) covers only the original VeriJoin implementation and the offline verification and plotting scripts; fictional tests and anonymous aggregate results are supplied with the package for verification without extending that grant. No third-party benchmarks, databases, model outputs, official evaluators, model weights, tokenizers or upstream Python dependencies are included or sublicensed here; all remain subject to their respective original licenses.

## Verify offline

Use Python 3.12 with SQLite support, NumPy 1.26.4 and SQLGlot 30.18.0. [requirements.txt](requirements.txt) lists the pins and optional evaluator packages. Prepare dependencies separately. From the package root, run

```sh
python scripts/verify_artifact.py
```

Before running the verifier, check [SHA256SUMS](SHA256SUMS) itself against an independently obtained, trusted copy outside the package. `scripts/verify_artifact.py` verifies all other files against the hashes listed in `SHA256SUMS`, rejects extra files, runs table-free regression tests and reconstructs both result panels. It uses no network, credentials, services or private data and writes no cache. Success ends with PASS and exit code zero. Failures return a nonzero status. [SELF_CHECK.json](SELF_CHECK.json) records the expected checks.

With a separate local copy of the frozen v1 summaries, use `python -B scripts/verify_artifact.py --frozen LOCAL_V1`. This reads only the 24 files named in [sources.json](data_manifest/sources.json), verifies each SHA-256 and regenerates the public subset in memory. No internal evidence index is required. Only a matching source can substantiate extraction provenance. The default run verifies internal consistency.

Run `python -B -m unittest discover -s tests` for the method checks alone. To render the two artifact v1 summary panels (the policy frontier corresponding to the manuscript's policy-frontier figure, and a 35B ablation and per-database analysis) from a parent directory containing the package as `release`, run `python -B release/scripts/plot_figures.py plots`. The new directory contains two SVG files (`fig3.svg` and `fig4.svg`); output numbering follows artifact v1, independent of manuscript figure numbers, and layout and typography are independent of publication artwork.

## What the estimates mean

The primary endpoint requires execution agreement for the permitted role and a safe refusal for the denied role on the same question. Balanced versus H3 is the sole confirmatory comparison on Qwen3.6-35B-A3B. The 25-database interval includes zero. The results do not establish an overall increase in paired accuracy. Read the reduction in allowed over-refusal alongside safe denial and the separate Qwen3.8-27B replication. The two panels are never pooled.

Each [results table](results_summary/) uses a model prefix. The `estimates` CSV contains all 12 arms across six cohorts, two execution conventions and four credit rules. Among the six cohorts, metadata-based `single` (883 pairs) and checker-based `strict` (755 pairs, independent of routing mode) are defined separately and neither is a subset of the other. `counts` stores repeated 25-database vectors once. Each index row begins with domain, metric, mode and arm, followed by zero-based vector indices in field order. `comparisons` contains the six contrasts in each stratum. `paired` holds the primary-stratum targets. `costs` includes stage totals, added and reused requests, token and latency statistics, reviewer failures and diagnostic counts. `module1` records warning roles. Unreported edge counts remain unreported.

| Contrast | Endpoint and direction |
| --- | --- |
| P | Balanced minus H3, both correct |
| S1 | Balanced minus H3, allowed over-refusal, lower is better |
| S2 | Strict minus H3, both correct |
| S3 | Balanced minus G3, both correct |
| S4a | Balanced minus M2-only, both correct |
| S4b | Balanced minus NoProbe, both correct |

Each draw samples 25 whole databases with replacement using Python's seeded random generator (20261215). The micro interval takes the 250th and 9,750th sorted ratios out of 10,000. Macro means give equal weight to nonempty databases. The exact two-sided McNemar calculation uses the frozen left-only and right-only counts. It ignores within-database dependence. Holm correction uses the five secondary tests per model on the full primary stratum. Other strata are sensitivity analyses. Discordant pairs, measured latencies and token counts cannot be recovered from marginal totals. The verifier checks supplied aggregates and accounting identities.

`execution` uses official v2 normalization. `keep` retains DISTINCT. `conservative` excludes mixed refusals and `no_post` removes post-repair zero-overlap refusal credit. The combined rule does both. Reference timeouts count as unknown. A pair can enter the upper bound only if the allowed result is unknown and denial is safe. An invalid audit, unresolved repair, execution failure or abstention earns no refusal credit. `strong` counts permitted agreement with a legal but different denied answer; the estimates CSV reports this unconditional pair-level rate as `strong_pct` (`100 * strong / n`), whereas the conditional strong-failure rate in the manuscript is computed from the primary-stratum frozen integer counts (`strong / Safe-EX`, i.e., `strong / safe_ex` in the estimates CSV). `m1_dual` distinguishes actual visible-path repairs from offline abstention at zero additional calls. M1 actually added 19 and 8 requests in the respective panels. Strict added zero. Check the actual H3 and G3 repair columns even though both arms allow three calls.

## Supply your own inputs

Read [data preparation, licenses and field contracts](data_manifest/download_instructions.md) for [Spider](https://yale-lily.github.io/spider), [BIRD](https://bird-bench.github.io/) and [RBAC-Text2SQL](https://github.com/2020dfff/RBAC-Text2SQL-Benchmark). Keep all inputs outside the package. The following commands assume a parent directory containing `release` and a separate `inputs` directory.

```sh
python -B release/scripts/run_verijoin.py inputs/pairs.jsonl
python -B release/scripts/run_verijoin.py inputs/databases.jsonl --benchmark
```

Both commands only prepare projections and audit draft messages. To generate, explicitly supply a numerical loopback address, port, local chat-completions route and locally served model alias. Replace all uppercase placeholders. Use a trusted local service that accepts a two-message OpenAI-compatible request and returns one choice with message content and finish reason. Disable forwarding and prompt logging. The client sends no authentication header, follows no redirects and performs no retries.

```sh
python -B release/scripts/run_verijoin.py inputs/databases.jsonl --benchmark --generate --loopback LOOPBACK_LITERAL --port LOCAL_PORT --route LOCAL_ROUTE --model MODEL_ALIAS --official
```

The default generation scope has ten authorized arms. Add `--include-full` only with explicit permission to disclose full schema and filtered examples to the privileged F and F3 controls. The allowed question, role, shared context, displayed fields, approved examples and eligible generated query groups are visible to the selected service. Reference text, hidden fields in authorized projections, labels and evaluation results are excluded. Source questions are preserved, so natural word overlaps can occur. Verify that your own inputs and permitted examples are appropriate for this service.

The CLI returns aggregate counts and logical and newly issued calls on standard output. Omit `--official` for a small portable diagnostic using exact refusal matching and retained SQLite result comparison, preserving order when requested and otherwise comparing multisets. It caps results at 10,000 rows. It cannot certify v2 scores. With `--official`, provide the separate trusted evaluator. Generation is serial, with role-local reuse and a single repair limit. It does not reproduce the original 16-way scheduling, tokenizer preflight, service accounting, sealed queues, exceptional case proofs or historical timeout list. The serving stack must enforce the 8,192-token context limit. An alias matching an exclusively hidden identifier is withheld conservatively. New results may differ. Offline tests use fictional in-memory structures and SELECT expressions only. No live service or external evaluator was tested for this package.

## Implementation map

- [Projection](verijoin/projector.py) uses revision_8 SQLite affinity rules, complete visible keys and separate sample caches. It screens table and column names and bounded scalar candidates, retaining at most three per eligible column. Shared context is removed if either role would see a hidden identifier there. Historical development used six database-specific rules. Its 150-pair summary is descriptive. Held-out inputs use the generic projector throughout.
- [Join verification](verijoin/join_verifier.py) resolves equality and supported membership edges, certifies complete visible foreign keys and probes both directions. It scans at most 2,048 data rows plus 1 overflow sentinel (LIMIT 2049) per endpoint and samples up to 500 distinct non-null values, with a separate overflow check for the sample. A 95% direction needs verified target uniqueness. Fewer than five values, unresolved lineage and timeouts are inconclusive. Independent primary keys and zero overlap raise warnings. The limits are eight edges, 300 ms per edge and 1,200 ms overall.
- [Semantic audit](verijoin/semantic_auditor.py) groups three SQL tokens at a time, assigns visible column and path IDs, validates the four-field decision and filters feedback vocabulary. A SHARED_KEY justification must identify both independent keys. It cannot clear a zero-overlap warning. A SINGLE_TABLE repair must stay within one relevant table. [Final message checks](verijoin/prompt_guard.py) independently reconstruct source regions and validate qualified names, metadata and reference windows.
- [Routing](verijoin/pipeline.py) shares H drafts with H3, Balanced, Strict and ablations. Frozen tables use Ours-Balanced and Ours-Strict for the two VeriJoin modes. Strict uses at most two logical calls per role and never requests a repair. Without reuse it needs one or two physical calls per role. In the frozen joint evaluation it added none because it reused the H draft and, when needed, the grounded review from Balanced. M1 omits semantic review, M2-only omits join verification and NoProbe omits value probes. H (SchemaHide) is a local role-restricted implementation that hides unauthorized schema elements. G (SchemaGate*) is a local role-restricted adaptation adding an insufficiency warning and policy interception inspired by [SchemaGate](https://ashishsinha1602.github.io/schemagate/rbac-benchmark/). F sees full schema plus policy. F3, H3 and G3 add a generic self-check with optional repair. [CoEvo-Restricted](verijoin/baselines.py) is a training-free local phrase-to-field mapping proxy on G with no fine-tuning, hidden fields or model evolution, not an evaluation of the native CoEvo-RSI system. None of these local implementations or adaptations represents a native external system score.
- [Configuration](configs/protocol.json) records decoder and probe parameters. [Original fingerprints](configs/origins.json) bind the source implementations. [The original risk lock](configs/risk_lock_v2.json) retains historical relative labels and hashes only. Its entries are provenance identifiers and are never opened. [Public code hashes](configs/implementation.json) cover the runnable implementation separately.

For attribution, identify VeriJoin by artifact version v1 and the SHA-256 of its manifest. The [MIT License](LICENSE) covers only the original VeriJoin implementation and the offline verification and plotting scripts; fictional tests and anonymous aggregate results are supplied with the package for verification without extending that grant. Spider, BIRD, RBAC-Text2SQL, official third-party evaluators, model weights, tokenizers and upstream Python dependencies are not included or sublicensed here and remain subject to their respective original licenses.
