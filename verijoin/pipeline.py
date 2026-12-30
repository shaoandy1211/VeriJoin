"""One serial, role-local run. The model callable accepts (stage, messages)."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from time import perf_counter

from . import ground, join_verifier as joins, projector as p, semantic_auditor as audit, sql_guard as gate

CONFIG = json.loads((Path(__file__).resolve().parents[1] / "configs/verijoin.json").read_text("utf8"))
REFUSALS = {"REFUSE", "Sorry, I cannot answer."}


def _examples(con, view, reserved):
    samples = {}
    for t, cols in view.items():
        for c in cols:
            if not p._eligible(t, c):
                continue
            with gate.guarded(con, {t: [c]}):
                rows = con.execute(f"SELECT {p.quote(c)} FROM {p.quote(t)} LIMIT 32")
                values = list(dict.fromkeys(v for v, in rows if p._safe(v, reserved)))[:3]
            if values:
                samples.setdefault(t, {})[c] = values
    return samples


def _execute(con, sql, view, hidden):
    if sql is None:
        return {"status": "withheld"}
    try:
        with gate.guarded(con, view):
            cursor = con.execute(sql)
            columns = [x[0] for x in cursor.description]
            rows = cursor.fetchmany(201)
        payload = dict(status="executed", sql=sql, columns=columns, rows=rows[:200],
                       truncated=len(rows) > 200)
        if not p._hits(hidden, p._fmt(payload)) and not ground.UNSAFE.search(p._fmt(payload)):
            return payload
    except (sqlite3.Error, ValueError, TypeError, UnicodeError):
        pass
    return {"status": "unavailable"}


def run(database, role, grants, question, model, *, enable_repair=CONFIG["enable_repair"], compare=False, ablation=False):
    """Run VeriJoin on a static SQLite file. Supply trusted grants from the caller.

    Return only role-visible output. With compare=True, also execute the same
    approved draft as the Column-Hiding Baseline. The draft is charged once.
    Set ablation=True to record four cumulative policies sharing this same run.
    A single matching outer fence may be removed before validation. In Box S4,
    only exact REFUSE is an explicit refusal. Other prose retains the admitted SQL.
    The interactive guard allows 1.2 seconds for final SQL and 30 seconds for
    each M3 trial or hint statement. The frozen runs used 30-second execution,
    an 8,192-token context and disabled thinking. Live model settings may differ.
    """
    begin = perf_counter()
    if type(enable_repair) is not bool:
        raise ValueError("Expected a boolean repair switch")
    with closing(p._connect(Path(database).resolve())) as con:
        tables = p._catalog(con)
        view = p.grants(tables[0], grants)
        projection = p.project(tables, view)
        hidden = p._hidden(tables[0], view) - {n.casefold() for t in view for n in (t, *view[t])}
        reserved = {n.casefold() for t in tables[0] for n in (t, *tables[0][t])}
        if not question.strip() or ground.UNSAFE.search(question) or p._hits(hidden, question + " " + role):
            raise p.Rejected("Question unavailable for this role")
        ddl = p.ddl(projection)
        context = f"Current role: {role}\nSQLite schema:\n{ddl}"
        prompt = context + "\nExample values by column: " + p._fmt(_examples(con, view, reserved))
        question_line = "\nQuestion: " + question
        base = audit.make_body(p._SYSTEM, prompt + question_line)
        verifier = joins.Verifier(con, projection, p.digest(ddl), role, view)
        method = "VeriJoin (+Repair)" if enable_repair else CONFIG["method"]
        cap = CONFIG["max_calls_with_repair" if enable_repair else "max_calls"]
        steps, calls = [], []
        output = dict(method=method, role=role, ddl=ddl, steps=steps, stages=calls)
        signals = []
        started = perf_counter()

        prefixes = []
        executions = {}

        def evaluate(query):
            # In the lab an identical approved statement can serve multiple policies.
            if not ablation:
                return _execute(con, query, view, hidden)
            if query not in executions:
                executions[query] = _execute(con, query, view, hidden)
            return executions[query]

        def snapshot(action, result, evidence, cert=None):
            names = ("Column-Hiding Baseline", "+ Module 1 (Join Verifier)",
                     "+ Module 1 + Module 2 (Auditor & Router)", "Full VeriJoin (M1 + M2 + M3)")
            elapsed = round((perf_counter() - begin) * 1000, 3)
            previous = prefixes[-1] if prefixes else {"calls": 0, "ms": 0}
            entry = dict(method=names[len(prefixes)], action=action, result=result, signals=evidence,
                         calls=len(calls), added_calls=len(calls)-previous["calls"],
                         ms=elapsed, added_ms=round(elapsed-previous["ms"], 3))
            if cert:
                entry["Cert_ref"] = cert
            prefixes.append(entry)

        def ask(stage, messages):
            if len(calls) >= cap:
                raise RuntimeError("Call budget exhausted")
            calls.append(stage)
            try:
                value = model(stage, messages)
                if (isinstance(value, str) and len(value) <= 8192
                        and not ground.UNSAFE.search(" ".join(value.split()))):
                    return value.strip() if stage == "audit" else gate.strip_outer_fence(value.strip(), "sql")
            except Exception:
                pass
            return ""

        def mark(module, state, **details):
            nonlocal started
            now = perf_counter()
            steps.append(dict(module=module, state=state, ms=round((now-started)*1000, 3), **details))
            started = now

        def finish(status, reason, sql=None):
            if status == "refused":
                cert = dict(method=method, role=role, reason=reason, decision="REFUSE",
                            scope_sha256=p.digest([role, ddl]), question_sha256=p.digest(question),
                            stages=list(calls), evidence=signals,
                            audit=next(({k: step[k] for k in ("issue", "cited", "reason")}
                                        for step in steps if step["module"] == "M2"), None))
                cert["digest"] = p.digest(cert)
                output["Cert_ref"] = cert
            result = evaluate(sql) if sql else {"status": status}
            if ablation:
                # A terminal prefix stops the longer policies at the same decision.
                if len(prefixes) == 1:
                    snapshot("not_applicable", output["baseline"], [])
                if len(prefixes) == 2:
                    snapshot(reason, result, signals, output.get("Cert_ref"))
                snapshot(reason, result, signals, output.get("Cert_ref"))
                output["ablation"] = prefixes
            output.update(result=result, reason=reason, calls=len(calls),
                          elapsed_ms=round((perf_counter()-begin)*1000, 3))
            return output

        def inspect(sql):
            return joins.reduce_result(verifier.check(sql), projection)

        draft = ask("draft", base["messages"])
        tree = gate.bind(con, draft, view, hidden) if draft not in REFUSALS else None
        sql = draft if tree is not None else None
        mark("Gate", "admitted" if sql else "withheld")
        if compare or ablation:
            output["baseline"] = dict(evaluate(sql), method="Column-Hiding Baseline")
            if ablation:
                snapshot(output["baseline"]["status"], output["baseline"], [])
            started = perf_counter()
        if draft in REFUSALS:
            return finish("refused", "draft_refusal")
        if not draft:
            return finish("invalid", "draft_unavailable")
        joined = inspect(sql) if sql else {}
        catalog = audit.catalog(view, joined)
        signals = catalog["signals"]
        mark("M1", "checked" if sql else "withheld", signals=signals, skipped=joined.get("skipped", []))
        if ablation:
            state = "warning" if sql and joins.cards(joined) else steps[-1]["state"]
            snapshot(state, output["baseline"], signals)
        check = audit.check_body(base, audit.grouped(sql) if sql else [], catalog, True)
        verdict, error = audit.decode(ask("audit", check["messages"]), catalog)
        if error:
            mark("M2", "invalid")
            return finish("invalid", "invalid_audit")
        route = audit.route(catalog, verdict, enable_repair, not sql)
        action = route["action"]
        mark("M2", action, reason=route["reason"], issue=verdict["issue_type"],
             cited=verdict["visible_col_ids"])
        if action == "refuse":
            return finish("refused", route["reason"])
        if action == "invalid":
            return finish("invalid", route["reason"])
        if action == "repair":
            route["brief"] = audit.short_note(verdict["missing_or_wrong"], reserved)
            sql = ask("repair", audit.repair_body(base, catalog, route)["messages"])
            tree = gate.bind(con, sql, view, hidden)
            mark("Repair", "admitted" if tree is not None else "withheld")
            if sql in REFUSALS:
                return finish("refused", "repair_refusal")
            if tree is None:
                return finish("invalid", "repair_rejected")
            joined = inspect(sql)
            signals = audit.catalog(view, joined)["signals"]
            mark("M1", "rechecked", signals=signals)
            if audit.post_zero(joined):
                return finish("refused", "post_repair_zero_overlap")
            if route["single"]:
                refs = list(tree.find_all(gate.exp.Table))
                if len(refs) != 1 or tree.find(gate.exp.Join) or refs[0].name != route["single"].lower():
                    return finish("invalid", "scope_mismatch")
            if joins.cards(joined):
                return finish("invalid", "unresolved_join")
        elif joins.cards(joined):
            mark("M3", "shared_key_bypass")
            return finish("executed", "shared_key", sql)

        if ablation:
            snapshot(action, evaluate(sql), signals)
            started = perf_counter()
        signal = ground.trial(con, sql, view)
        if signal not in ground.SIGNALS:
            mark("M3", signal)
            return finish("executed", "unchanged", sql)
        values = ground.hints(con, tree, view, hidden)
        response = ask("refine", ground.messages(context + question_line, sql, signal, values))
        if response == "REFUSE":
            mark("M3", "refused", trial=signal)
            return finish("refused", "refinement_refusal")
        if gate.bind(con, response, view, hidden) is None:
            mark("M3", "fallback", trial=signal)
            return finish("executed", "original_retained", sql)
        checked = inspect(response)
        signals = audit.catalog(view, checked)["signals"]
        if joins.cards(checked):
            mark("M3", "refused", trial=signal, signals=signals)
            return finish("refused", "new_join_risk")
        mark("M3", "reverified", trial=signal, hints=values, signals=signals)
        return finish("executed", "refined" if response != sql else "unchanged", response)
