# VeriJoin Workbench

Use Python 3.12 or later with SQLite 3.37 or later and the dependency in `requirements.txt`. Run one of these commands from the release root and open the loopback URL printed by the server.

```sh
python -B demo/app.py
python -B demo/app.py --db /path/to/your.sqlite
```

The default server opens the synthetic enterprise fixture. It builds the fixture only if it is missing. The second command opens only the specified existing, standalone SQLite file in immutable read-only mode. The browser labels it **Local snapshot · Read-only** because the server does not send the file name or path. A custom snapshot starts with zero grants, uses Live LLM and has no sample buttons. Use a trusted, unchanging database and close other writers first. Files with WAL, shared-memory or rollback-journal sidecars, views, generated columns, virtual tables or unsupported unique indexes are rejected. Stop the server with Ctrl+C.

## Query Workspace

**Active Role** determines what the query can read. Expand a table under **Permitted Tables** to inspect its granted columns, types and visible keys. **Preview 3 rows** reads up to three records containing only granted columns. A timed-out count is marked unavailable. Even authorized previews can contain sensitive data.

Choose **Recover open tickets**, **Catch a wrong join** or **Catch a missing filter** to load the sample question and reset the corresponding preset role. Offline Sandbox runs the selected example immediately. Only model replies are preset. The access gate, join probes, router and SQLite queries run locally. Offline mode accepts exact sample questions. If edited permissions block a preset draft, the draft is withheld and the reviewer uses a preset missing-column response. In Live LLM, selecting a sample fills the question without sending a model request.

For a custom question, open **Settings**, choose **Live LLM**, configure the provider and apply the settings. Enter a question, choose whether to enable **+Repair**, then click **Run VeriJoin** or press Ctrl+Enter or Cmd+Enter. The workspace runs one policy without a separate baseline execution.

Select any node in **Verification trace** for its evidence. M1 checks joins, M2 audits and routes the draft, and M3 checks eligible results for value mismatches. The total includes the initial draft call. Skipped modules are marked separately. A verified result shows up to 200 rows. Sort by a column heading or expand **Authorized SQL**. **Copy SQL** and **Export CSV** use the current authorized result. CSV quotes fields, preserves line breaks and prefixes potential spreadsheet formulas with an apostrophe. For a refusal, inspect or download **Cert_ref.json** to review its reason, evidence and digest.

**History** opens a drawer containing up to 30 questions, roles, outcomes and local times in page memory. Select a question to refill the input or **Re-run** to submit it with the current permissions and mode. Re-running never restores a previous role, grants or answer. Revoking an identifier removes questions containing it. **Clear history** appears only when there are entries. Reloading also discards history.

## Compare & Ablation Lab

Both tabs keep the same role, grants, question and repair switch. Choose a sample or click **Run comparison** to record four stages sharing the same initial draft and earlier computations. The left card stays on **01 Column-Hiding Baseline**. The right card initially shows **04 Full VeriJoin**. Select a step or use **Play steps** to show the recorded stages in sequence. **Stop playback**, manual selection, switching tabs, editing the question or policy, and starting a new run all stop playback. Playing or switching steps makes no additional model request.

1. **Baseline** executes the permitted draft after syntax, binding and access checks.
2. **+M1** supplies local join evidence. It adds zero model calls and only warns.
3. **+M1+M2** applies the semantic audit, deterministic router and any enabled repair before value recovery.
4. **Full VeriJoin** applies M3 to eligible queries. A terminal refusal carries its decision and certificate forward.

Cards show cumulative calls and milliseconds with increments in parentheses. These measurements include shared work and local execution. Identical approved statements can reuse results within a comparison. Only the preset filter example includes the synthetic reference total. The reference is never sent to a model. Verification does not guarantee semantic correctness.

## Role policies

**Edit policy** opens the single-operator administrator dialog. **Grants** lists the full local catalog so the operator can grant or revoke tables and columns. **Authorized DDL** shows only the active projection, including relationships whose endpoints remain visible. Add a role with empty grants or clone the current grants. Reset a role to its defaults, clear all grants or delete a custom role. Changes apply immediately, invalidating previous results, in-flight responses and certificate links. Role definitions and policies live only in server memory. Keep this tool on loopback. It simulates role permissions and provides no user authentication or tenant isolation.

**Export policy.json** downloads the current role label and grants. **Import policy.json** validates the file in the browser and submits only the grants for server validation. The file label does not select a role. Unknown tables, columns, duplicate column entries and wildcards are rejected. Use an empty grants object to revoke all access. The server never saves the policy file.

```json
{"role":"Sales review","grants":{"accounts":["company","seats"]}}
```

## Model Settings

Choose **Settings** or the mode button. In **Live LLM**, supply an OpenAI-compatible base URL, model ID and optional per-request key. vLLM and Ollama are supported through their compatible endpoints. A bare host uses the `/v1` prefix. Alternatively configure `OPENAI_BASE_URL`, `MODEL` and optionally `OPENAI_API_KEY` on the server and select **Use server env**. Manual endpoints do not inherit the server key.

**Test connection** requests only the model list. A provider without model listing can fail this check even if chat completions work. Enter a manual key again after testing or running. **Apply settings** saves the choice in page memory. Run actions send the question, authorized schema, permitted samples, validated draft and applicable verification context to the selected provider. Send only approved data to trusted providers and use HTTPS for remote endpoints.

Use the arrow keys to move between tabs. Esc closes a drawer or dialog. Closing Settings without applying cancels changes and clears the manual key.

## Runtime differences from the paper

The workbench applies the frozen Gemma-4 compatibility rule to every model. An explicit JSON `null` in `missing_or_wrong` becomes an empty string only when `issue_type` is `NONE` and the decision is `KEEP` or `REFUSE`. An absent field remains invalid. A single complete outer Markdown fence may be removed before validation if it is unlabeled or has the matching `sql` or `json` tag. In the Box S4 refinement step, only exact `REFUSE` after this cleanup counts as an explicit refusal. Other prose, truncated replies and invalid or unauthorized SQL retain the admitted query.

Frozen runs used a 30-second SQLite execution timeout, an 8,192-token context window and disabled thinking. The local interactive guard defaults to 1.2 seconds for sampling, binding and final SQL execution. Module 1 allows 300 ms per edge and 1.2 seconds per query. Each Module 3 trial and hint statement has a 30-second limit. Live context and thinking settings depend on the provider.

## CLI and Python

```sh
python -B demo/cli.py --example analyst
python -B demo/cli.py --example viewer --ablation
python -B demo/cli.py --example manager --repair --ablation
python -B -m demo.example
```

For live CLI use, configure the server environment above. Supply the exported policy or a direct table-to-columns mapping. The following request sends authorized context to the configured model.

```sh
python -B demo/cli.py --db demo/enterprise_demo.sqlite --grants policy.json --question "How many seats are there?" --ablation
```

The runnable Python example calls `verijoin.run(database, role, grants, question, model, enable_repair=False, compare=True)`. Omit `compare` for one output or set `ablation=True` for the four stages. A model callable accepts a stage and chat messages and returns completed text or an empty string for truncation. Use `demo.provider.Provider()` for the live transport. The shared draft is charged once. VeriJoin permits up to three calls, or four with one optional semantic repair. Node.js is optional for testing the browser CSV and policy helpers and is not needed to launch the workbench.
