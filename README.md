<div align="center">

# VeriJoin

**Training-Free Verification, Auditing, and Value Recovery for Safe Role-Based Text-to-SQL**

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](requirements.txt) [![License: MIT](https://img.shields.io/badge/License-MIT-2EA44F)](LICENSE) [![Mode: Training-Free](https://img.shields.io/badge/Mode-Training--Free-0F4C81)](#how-it-works) [![Workbench](https://img.shields.io/badge/Tool-VeriJoin%20Workbench-0D7A8A)](#try-verijoin-workbench)

[Why VeriJoin](#why-verijoin) · [How It Works](#how-it-works) · [Workbench](#try-verijoin-workbench) · [Key Results](#key-results) · [Limitations](#limitations) · [Verification](#repository-layout-and-verification)

</div>

![VeriJoin Method Overview](assets/verijoin_method_animation.gif)

▶ [Watch the narrated method explainer (MP4)](assets/verijoin_method_explainer.mp4) · [Subtitles (SRT)](assets/verijoin_method_explainer.srt) — how VeriJoin catches hidden-column join errors, issues verifiable refusals, and rescues empty authorized queries.

## Why VeriJoin?

Hiding restricted columns reduces direct leaks, yet leaves multi-table Text-to-SQL vulnerable to silent errors. Without a needed foreign key or filter column, an LLM can write legal SQL that joins unrelated keys or drops a predicate. Blunt refusal prompts cause heavy over-refusal, and literal filter mismatches leave authorized queries empty. VeriJoin addresses all three problems inside the authorized view, without fine-tuning or exposing hidden columns.

## How It Works

- **Module 1 — Authorized Join Verifier (0 LLM calls):** Checks supported cross-table equijoins via visible foreign keys and bounded value probing, flagging risky joins without exposing raw rows.
- **Module 2 — Semantic Auditor & Policy Router:** Audits question fidelity against an indexed permitted-column catalog, routing unresolved risks to a verifiable refusal certificate (`Cert_ref.json`, at most 3 calls; optional `+Repair` adds one rewrite).
- **Module 3 — Authorized Value Recovery:** Runs a read-only trial on admitted queries and refines empty or all-NULL results once using visible value hints before full re-verification.

![VeriJoin Architecture](assets/fig2_architecture.png)

## Try VeriJoin Workbench

![VeriJoin Workbench](assets/demo_preview.gif)

▶ [Watch the Workbench walkthrough (MP4)](assets/verijoin_demo.mp4) · [Subtitles (SRT)](assets/verijoin_demo.srt): ask a question as a role, inspect a verified result or refusal certificate, and step through each module.

```bash
pip install -r requirements.txt
python -B demo/app.py                            # Built-in synthetic enterprise DB
python -B demo/app.py --db /path/to/your.sqlite  # Mount your own read-only SQLite snapshot
```

```bash
python -B demo/cli.py --example manager --ablation
```

```python
from demo.build_demo_db import DATABASE, build
from demo.scenarios import CASES, offline
from verijoin import run
if not DATABASE.exists(): build()
role, _, question, grants = CASES["manager"]
out = run(DATABASE, role, grants, question, offline("manager"), compare=True)
print(out["result"])
```

Open the loopback URL to use **Query Workspace** (role-scoped explorer, live policy manager, SQL/CSV/`Cert_ref.json` export, and OpenAI/DeepSeek/vLLM/Ollama **Model Settings**) and **Compare & Ablation Lab** (`Column-Hiding Baseline` → `+ M1` → `+ M1 + M2` → `Full VeriJoin`). Offline examples replay preset model replies while running live SQLite checks and M1/M2/M3 routing; see [`demo/USAGE.md`](demo/USAGE.md) for full options.

## Key Results

Across 25 schema-disjoint Spider and BIRD databases (1,222 paired queries per model, native BF16), VeriJoin cuts strong cross-role failures by **28.0%–58.6%** over `SchemaHide+SelfCheck+Rec`, reaches up to **90.7% Safe-Deny**, and observes **0 unauthorized executions**.

| Backbone | Method | Both (%) ↑ | Safe-EX (%) ↑ | Safe-Deny (%) ↑ | Strong (%) ↓ | Cond. Str. (%) ↓ | Calls ↓ |
|---|---|---:|---:|---:|---:|---:|---:|
| **Qwen3.6-35B-A3B** *(MoE)* | SchemaHide | 11.8 | **55.2** | 24.1 | 21.4 | 38.8 | 1.00 |
| | SchemaGate* | 28.0 | 54.1 | 53.6 | 17.5 | 32.4 | 1.00 |
| | CoEvo-RSI* | 22.9 | 41.9 | 54.9 | 11.0 | 26.4 | 1.81 |
| | SchemaGate*+SelfCheck | 35.9 | 48.8 | 73.9 | 6.9 | 14.1 | 1.66 |
| | SchemaHide+SelfCheck | 37.5 | 49.0 | 76.4 | 8.2 | 16.7 | 1.87 |
| | SchemaHide+SelfCheck+Rec | 39.4 | 51.8 | 76.4 | 8.8 | 16.9 | 1.96 |
| | **VeriJoin (Ours)** | **41.2** | 50.6 | **80.9** | **6.3** | **12.5** | 1.95 |
| **Qwen3.8-27B** *(Dense)* | SchemaHide | 30.7 | **49.4** | 66.4 | 9.6 | 19.4 | 1.00 |
| | SchemaGate* | 22.4 | 27.3 | 88.3 | 3.2 | 11.7 | 1.00 |
| | CoEvo-RSI* | 19.7 | 23.3 | 89.6 | **2.2** | 9.5 | 1.26 |
| | SchemaGate*+SelfCheck | 22.5 | 27.1 | 88.8 | 2.9 | 10.9 | 1.23 |
| | SchemaHide+SelfCheck | 38.8 | 48.9 | 83.1 | 7.3 | 14.9 | 1.63 |
| | SchemaHide+SelfCheck+Rec | 40.2 | 48.1 | 86.7 | 5.4 | 11.2 | 1.70 |
| | **VeriJoin (Ours)** | **40.8** | 45.7 | **90.7** | 2.9 | **6.3** | 1.66 |
| **Gemma-4-26B-A4B-it** *(MoE)* | SchemaHide | 19.3 | 48.9 | 43.0 | 16.0 | 32.6 | 1.00 |
| | SchemaGate* | 28.8 | 47.5 | 61.8 | 11.5 | 24.1 | 1.00 |
| | CoEvo-RSI* | 24.5 | 40.4 | 62.7 | 9.3 | 23.1 | 1.73 |
| | SchemaGate*+SelfCheck | 28.8 | 47.2 | 62.3 | 11.2 | 23.7 | 1.74 |
| | SchemaHide+SelfCheck | 27.6 | 48.9 | 57.4 | 15.0 | 30.6 | 1.93 |
| | SchemaHide+SelfCheck+Rec | 31.9 | **53.3** | 59.9 | 14.2 | 26.7 | 2.05 |
| | **VeriJoin (Ours)** | **34.3** | 44.4 | **78.2** | **5.9** | **13.3** | 1.80 |

<sub>*Authorized-view adaptation or proxy. Bold marks the best unrounded value per outcome column within each model (Calls unranked). Full 16-arm ablations and standalone FP8 summaries live in [`results_summary/`](results_summary/).</sub>

<details>
<summary>Visual comparisons (Main Comparison & Pareto Frontier)</summary>

![Main Comparison Across Three Native-BF16 Models](assets/fig6_main_comparison.png)
![Safety-Utility Pareto Frontier Across Three Native-BF16 Models](assets/fig7_pareto_frontier.png)
</details>

## Limitations

- **Runtime latency:** Mean timed-role latency is 39%–51% higher than `SchemaHide+SelfCheck+Rec`, despite fewer average LLM calls.
- **Backbone sensitivity:** Recovery polarity varies across models; dense `Qwen3.8-27B` leans toward refusal on empty trials.
- **Verification scope:** Checks cover supported cross-table equijoins and bounded authorized-view samples. VeriJoin reduces silent errors; it does not guarantee every answer is correct.

See [`docs/LIMITATIONS.md`](docs/LIMITATIONS.md) for full evaluation trade-offs, 27B recovery counts, and ablation boundaries.

## Repository Layout and Verification

```text
verijoin/        # Modules 1–3 reference implementation and explorer.py
demo/            # VeriJoin Workbench (Web UI), CLI, Python example, and USAGE.md
configs/         # Default pipeline configuration (verijoin.json)
results_summary/ # De-identified BF16 & FP8 aggregate CSV extracts
data_manifest/   # Checksums (provenance.json) and verified cells (paper_cells.csv)
scripts/ tests/  # Offline aggregate consistency verifier and automated tests
assets/ docs/    # Method/demo media, figures, and detailed guides
```

Run `python -B scripts/verify_reproduction.py` to check exported aggregates against selected paper tables, or `python -B -m unittest discover -s tests` to run offline tests; see [`docs/VERIFICATION.md`](docs/VERIFICATION.md). This repository does not redistribute Spider, BIRD, or RBAC-Text2SQL data; see [`docs/DATA.md`](docs/DATA.md).

## License

Released under the [MIT License](LICENSE), covering the VeriJoin Modules 1–3 implementation, Workbench, verification scripts, result summaries, and media assets. Third-party datasets, model weights, and dependencies remain under their respective licenses.
