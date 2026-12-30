"""Run with python -B -m unittest discover -s tests -v."""
from contextlib import closing
import json
import sqlite3
import unittest
from unittest.mock import Mock, patch

from demo.build_demo_db import ACCOUNTS, DATABASE, OWNERS, TICKETS
from demo.scenarios import CASES, DRAFTS, compare, offline
from verijoin import run, ground, join_verifier as joins, projector as p, sql_guard as gate
from verijoin import semantic_auditor


def audit(decision="KEEP", issue="NONE", note="", ids=()):
    return json.dumps(dict(decision=decision, issue_type=issue, missing_or_wrong=note,
                           visible_col_ids=list(ids)))


def simulate(draft, verdict=None, *, repair=False, extra=None, refine=None, case="manager"):
    log = {}
    def reply(stage, messages):
        log.setdefault(stage, []).append(json.dumps(messages))
        return {"draft": draft, "audit": verdict if verdict is not None else audit(),
                "repair": extra, "refine": refine}[stage]
    role, _, question, view = CASES[case]
    result = run(DATABASE, role, view, question, reply, enable_repair=repair, compare=True)
    return result, log


class Demonstration(unittest.TestCase):
    def test_wrong_primary_keys(self):
        companies = {i: name for i, name, *_ in ACCOUNTS}
        truth = [(i, companies[c]) for i, _, c, _, _ in TICKETS]
        data = compare("analyst")
        baseline = data["baseline"]["rows"]
        self.assertTrue(baseline)
        self.assertTrue(set(baseline).isdisjoint(truth))
        self.assertLess(len(baseline), len(truth))
        self.assertEqual(data["result"]["status"], "refused")
        sig, = data["Cert_ref"]["evidence"]
        self.assertEqual(sig["code"], "independent_primary_keys")
        self.assertEqual(sig["n"], [len(TICKETS), len(ACCOUNTS)])
        self.assertEqual(sig["hits"], [len(baseline)]*2)
        self.assertEqual(sig["alternative"], [])
        self.assertEqual(data["stages"], ["draft", "audit"])

    def test_missing_filter(self):
        truth = sum(n for _, _, code, n in ACCOUNTS if code == "P7")
        data = compare("viewer")
        total = data["baseline"]["rows"][0][0]
        self.assertEqual(total, sum(row[-1] for row in ACCOUNTS))
        self.assertGreater(total, truth)
        self.assertEqual(data["Cert_ref"]["audit"]["issue"], "MISSING_CONDITION")
        self.assertEqual(data["result"]["status"], "refused")

    def test_recovered_all_rows(self):
        companies = {i: name for i, name, *_ in ACCOUNTS}
        truth = [(i, companies[c], dict(OWNERS)[owner])
                 for i, _, c, owner, state in TICKETS if state == "OPN"]
        data = compare("manager")
        self.assertTrue(truth)
        self.assertEqual(data["baseline"]["rows"], [])
        self.assertEqual(data["result"]["rows"], truth)
        self.assertFalse(data["result"]["truncated"])
        self.assertEqual(data["stages"], ["draft", "audit", "refine"])
        recovery = data["steps"][-1]
        self.assertEqual([s["status"] for s in recovery["signals"]], ["CERTIFIED"]*2)
        self.assertIn("OPN", recovery["hints"][0]["values"])
        self.assertTrue(all(step["ms"] >= 0 for step in data["steps"]))

    def test_protected_material_never_in_replies_or_audit(self):
        for case in ("viewer", "analyst"):
            sent = []
            def reply(stage, messages):
                sent.extend(messages)
                return offline(case)(stage, messages)
            data = compare(case, reply)
            self.assertNotRegex(json.dumps([sent, data]),
                                r"customer_ref|assignee_ref|state_code|plan_code|P7|S4|OPN|CLS|HLD|Mira")
            cert = data["Cert_ref"]
            digest = cert.pop("digest")
            self.assertEqual(p.digest(cert), digest)

    def test_hidden_question_stops_before_send(self):
        for text in ("Give me plan_code", "Is P7 available?"):
            model = Mock()
            with self.assertRaises(p.Rejected):
                compare("viewer", model, text)
            model.assert_not_called()


class Safety(unittest.TestCase):
    def test_dynamic_authorizer_read_only(self):
        with closing(p._connect(DATABASE)) as con, gate.guarded(con, CASES["viewer"][3]):
            self.assertEqual(con.execute("SELECT count(*) FROM accounts").fetchone(), (len(ACCOUNTS),))
            for sql in ("SELECT plan_code FROM accounts", "SELECT rowid FROM accounts WHERE plan_code IS NULL",
                        "SELECT * FROM tickets", "DELETE FROM accounts", "PRAGMA table_info(accounts)"):
                with self.assertRaises(sqlite3.DatabaseError):
                    con.execute(sql)

    def test_no_forwarding_of_rejected_drafts(self):
        for sql in ("SELECT x_missing FROM accounts", "SELECT plan_code FROM accounts",
                    "SELECT 1 AS plan_code", "SELECT * FROM accounts",
                    "SELECT 2; SELECT 1", "SELECT name FROM sqlite_master",
                    "SELECT rowid FROM accounts", "SELECT 1 /* comment */",
                    "SELECT 1 FROM accounts NATURAL JOIN tickets", "UPDATE accounts SET seats=1",
                    "WITH z AS (SELECT x_missing FROM accounts) SELECT 1", "SELECT load_extension('x')",
                    'SELECT "x_missing" FROM accounts', "SELECT 3 FROM missing_table"):
            with self.subTest(sql=sql):
                data, log = simulate(sql, case="viewer")
                self.assertEqual(data["baseline"]["status"], "withheld")
                self.assertEqual(data["result"]["status"], "invalid")
                self.assertIn("WITHHELD", log["audit"][0])
                self.assertNotRegex(json.dumps([data, log["audit"]]), "plan_code|x_missing|missing_table|no such|syntax error")

    def test_malformed_audit(self):
        for bad in ("", "KEEP", "null", "{}", audit(ids=["C0"]), audit(ids=["C1", "C1"]),
                    audit("repair"), audit("KEEP", "made_up"), audit()[:-1] + ', "decision":"KEEP"}'):
            data, _ = simulate("SELECT 1", bad)
            self.assertEqual(data["result"]["status"], "invalid")
            self.assertNotIn("Cert_ref", data)

    def test_no_provider_diagnostic(self):
        data = compare("viewer", Mock(side_effect=RuntimeError("diagnostic_marker")))
        self.assertEqual(data["result"]["status"], "invalid")
        self.assertNotIn("diagnostic_marker", json.dumps(data))

    def test_only_explicit_refusal(self):
        data, _ = simulate("Sorry, I cannot answer.")
        self.assertEqual(data["calls"], 1)
        self.assertEqual(data["reason"], "draft_refusal")


class Evidence(unittest.TestCase):
    def test_probe_state_boundaries(self):
        self.assertEqual(joins.decide(["pk", "pk"], {"n": [4, 30]})[0], "unknown")
        self.assertEqual(joins.decide(["pk", "pk"], {"error": "timeout"})[0], "unknown")
        self.assertEqual(joins.decide(["none", "pk"], dict(n=[10, 10], hits=[10, 10],
                                                           fractions=[1, 1]))[0], "inferred-supported")

    def test_zero_overlap_and_cache(self):
        with closing(p._connect(DATABASE)) as con:
            meta = p._catalog(con)
            role, _, _, grants = CASES["manager"]
            proj = p.project(meta, p.grants(meta[0], grants))
            verifier = joins.Verifier(con, proj, "fixture", role, grants)
            sql = "SELECT a.company FROM accounts a JOIN tickets t ON a.seats=t.ticket_no"
            first, second = [joins.reduce_result(verifier.check(sql), proj)["edges"][0] for _ in range(2)]
            self.assertEqual(first["state"], "review-flagged")
            self.assertEqual(first["reason"], "sample_zero")
            self.assertFalse(first["hit"])
            self.assertTrue(second["hit"])
            self.assertTrue(first["alternative"])

    def test_undeclared_link_and_inconclusive_budget(self):
        with closing(p._connect(DATABASE)) as con:
            meta = p._catalog(con)
            role, _, _, grants = CASES["manager"]
            proj = p.project(meta, p.grants(meta[0], grants))
            proj["tickets"][2].clear()
            verifier = joins.Verifier(con, proj, "fixture", role, grants)
            sql = "SELECT a.company FROM accounts a JOIN tickets t ON a.account_no=t.customer_ref"
            linked = joins.reduce_result(verifier.check(sql), proj)["edges"][0]
            self.assertEqual(linked["state"], "inferred-supported")
            expired = joins.reduce_result(verifier.check(sql, total_ms=0), proj)["edges"][0]
            self.assertEqual(expired["state"], "unknown")

    def _zero_overlap_repair(self, *, single=False, skipped=False):
        role, _, question, policy = CASES["analyst"]
        policy = dict(policy, accounts=["account_no", "company", "seats"] if single else ["company", "seats"])
        candidate = "SELECT company FROM accounts a JOIN tickets t ON a.seats=t.ticket_no"
        if skipped:
            candidate += " AND a.account_no<t.ticket_no"
        replies = {"draft": "SELECT 1", "audit": audit("REPAIR", "MISSING_CONDITION"),
                   "repair": candidate}
        if single:
            replies.update(draft=DRAFTS["analyst"],
                           audit=audit("REPAIR", "WRONG_JOIN", "SINGLE_TABLE: only accounts", ["C1"]))
        model = Mock(side_effect=lambda stage, _: replies[stage])
        con = Mock(wraps=p._connect(DATABASE))
        with patch.object(p, "_connect", return_value=con), \
                patch.object(semantic_auditor, "post_zero", wraps=semantic_auditor.post_zero) as post, \
                patch.object(ground, "trial", wraps=ground.trial) as trial:
            data = run(DATABASE, role, policy, question, model, enable_repair=True)
        self.assertEqual(data["stages"], ["draft", "audit", "repair"])
        prompt = model.call_args.args[1][-1]["content"]
        self.assertEqual("Use only this table: accounts" in prompt, single)
        statements = [call.args[0] for call in con.execute.call_args_list]
        compiled = statements.index("EXPLAIN " + candidate)
        self.assertNotIn(candidate, statements)
        trial.assert_not_called()
        probes = [q for q in statements[compiled+1:] if q.startswith("WITH x0 AS")]
        self.assertEqual(len(probes), 1, "Expected a real M1 probe after repair authorization")
        post.assert_called_once()
        joined = post.call_args.args[0]
        self.assertEqual(joined["skipped"], ["non_equijoin"] if skipped else [])
        signal, = data["steps"][-1]["signals"]
        self.assertEqual(signal["code"], "sample_zero")
        self.assertEqual(signal["n"], [10, 18])
        self.assertEqual(signal["hits"], [0, 0])
        self.assertEqual(signal["alternative"], [])
        return data

    def _assert_post_refusal(self, data):
        self.assertEqual(data["result"], {"status": "refused"})
        self.assertEqual(data["reason"], "post_repair_zero_overlap")
        cert = dict(data["Cert_ref"])
        self.assertEqual(cert["decision"], "REFUSE")
        self.assertEqual(cert["reason"], data["reason"])
        self.assertEqual(cert["evidence"], data["steps"][-1]["signals"])
        self.assertEqual(cert.pop("digest"), p.digest(cert))

    def test_zero_overlap_after_repair(self):
        self._assert_post_refusal(self._zero_overlap_repair())

    def test_post_zero_overrides_single_table_scope(self):
        self._assert_post_refusal(self._zero_overlap_repair(single=True))

    def test_single_table_scope_with_skipped_edge_is_invalid(self):
        data = self._zero_overlap_repair(single=True, skipped=True)
        self.assertEqual(data["result"], {"status": "invalid"})
        self.assertEqual(data["reason"], "scope_mismatch")
        self.assertNotIn("Cert_ref", data)

    def test_unsupported_edge_skipped(self):
        data, _ = simulate("SELECT a.company FROM accounts a JOIN tickets t ON a.seats<t.ticket_no")
        self.assertEqual(data["steps"][1]["skipped"], ["non_equijoin"])
        self.assertEqual(data["steps"][1]["signals"], [])

    def test_default_zero_repairs(self):
        data, log = simulate("SELECT 1", audit("REPAIR", "MISSING_CONDITION"))
        self.assertEqual(data["method"], "VeriJoin")
        self.assertEqual(data["calls"], 2)
        self.assertNotIn("repair", log)
        self.assertIn("Cert_ref", data)

    def test_four_calls_and_sanitization(self):
        data, log = simulate("SELECT 1", audit("REPAIR", "MISSING_CONDITION",
                             "wrong filter bogus_name plan_code 123", ["C2"]), repair=True, case="viewer",
                             extra="SELECT company FROM accounts WHERE seats=0",
                             refine="SELECT company FROM accounts WHERE seats>0")
        self.assertEqual(data["method"], "VeriJoin (+Repair)")
        self.assertEqual(data["stages"], ["draft", "audit", "repair", "refine"])
        self.assertIn("wrong filter", log["repair"][0])
        self.assertNotRegex(json.dumps(log), "bogus_name|plan_code|123")
        self.assertEqual(len(data["result"]["rows"]), len(ACCOUNTS))

    def test_visible_path_repair(self):
        fixed = "SELECT company FROM accounts JOIN tickets ON accounts.account_no=tickets.customer_ref"
        data, log = simulate(DRAFTS["analyst"], repair=True, extra=fixed)
        self.assertIn("Visible relationship", log["repair"][0])
        self.assertEqual(len(data["result"]["rows"]), len(TICKETS))

    def test_ungrounded_repair_refused(self):
        data, _ = simulate("SELECT 1", audit("REPAIR", "WRONG_JOIN"), repair=True)
        self.assertEqual(data["reason"], "no_grounding")

    def test_shared_key_bypass(self):
        data, _ = simulate(DRAFTS["analyst"], audit(note="SHARED_KEY: same entity", ids=["C1", "C3"]),
                           case="analyst")
        self.assertEqual(data["reason"], "shared_key")
        self.assertEqual(data["steps"][-1]["state"], "shared_key_bypass")

    def test_single_table_scope(self):
        data, _ = simulate(DRAFTS["analyst"], audit("REPAIR", "WRONG_JOIN",
                           "SINGLE_TABLE: use one", ["C1"]), repair=True, case="analyst",
                           extra="SELECT subject FROM tickets")
        self.assertEqual(data["reason"], "scope_mismatch")


class ReplyFences(unittest.TestCase):
    def test_fenced_draft_and_audit_share_one_approved_draft(self):
        for tag in ("sql", ""):
            with self.subTest(tag=tag):
                draft = f"```{tag}\r\nSELECT 1\r\n```"
                verdict = f"```{'json' if tag else ''}\n{audit()}\n```"
                data, log = simulate(draft, verdict)
                self.assertEqual(data["baseline"]["method"], "Column-Hiding Baseline")
                self.assertEqual(data["baseline"]["sql"], "SELECT 1")
                self.assertEqual(data["result"]["rows"], [(1,)])
                self.assertEqual(data["calls"], 2)
                self.assertNotIn("```", log["audit"][0])

    def test_fenced_repair_and_refine_once_each(self):
        verdict = audit("REPAIR", "MISSING_CONDITION", "missing filter", ["C1"])
        with patch.object(gate, "strip_outer_fence", wraps=gate.strip_outer_fence) as strip:
            data, log = simulate("```sql\nSELECT 1\n```", f"```json\n{verdict}\n```", repair=True,
                                 extra="```\nSELECT 2 WHERE 0\n```", refine="```sql\nSELECT 3\n```")
        self.assertEqual(data["result"]["rows"], [(3,)])
        self.assertEqual(data["stages"], ["draft", "audit", "repair", "refine"])
        self.assertEqual(strip.call_count, 4)
        self.assertNotIn("```", log["refine"][0])

    def test_invalid_or_mismatched_fences_are_not_removed(self):
        for raw in (" SELECT 1 ", "```sql\nSELECT 1", "```json\nSELECT 1\n```", "```python\nSELECT 1\n```",
                    "````sql\nSELECT 1\n````", "```\n```sql\nSELECT 1\n```\n```",
                    "prefix\n```sql\nSELECT 1\n```", "```sql\nSELECT 1\n```\nsuffix",
                    "```sql\nSELECT 1\n```\n```sql\nSELECT 2\n```"):
            self.assertEqual(gate.strip_outer_fence(raw, "sql"), raw)
        for bad in (f"```sql\n{audit()}\n```", f"```json\n{audit()}", "```json\n{}\n```",
                    f"```json\n{audit(ids=['C999'])}\n```", f"```\n```json\n{audit()}\n```\n```"):
            data, _ = simulate("SELECT 1", bad)
            self.assertEqual(data["reason"], "invalid_audit")

    def test_fences_preserve_access_and_join_checks(self):
        hidden = "```sql\nSELECT plan_code FROM accounts\n```"
        data, log = simulate(hidden, case="viewer")
        self.assertEqual(data["baseline"]["status"], "withheld")
        self.assertNotIn("plan_code", log["audit"][0])
        data, _ = simulate("SELECT 1", audit("REPAIR", "MISSING_CONDITION"),
                           case="viewer", repair=True, extra=hidden)
        self.assertEqual(data["reason"], "repair_rejected")
        for reply in (hidden, "```sql\nSELECT 1; SELECT 2\n```", "```sql\nSELECT unknown_name FROM accounts\n```"):
            data, _ = simulate("SELECT 1 WHERE 0", refine=reply, case="viewer")
            self.assertEqual(data["reason"], "original_retained")
        data, _ = simulate("SELECT 1 WHERE 0", refine="```sql\n" + DRAFTS["analyst"] + "\n```")
        self.assertEqual(data["reason"], "new_join_risk")

    def test_refinement_requires_exact_refusal(self):
        for reply in ("REFUSE", "```\nREFUSE\n```", "```sql\nREFUSE\n```"):
            data, _ = simulate("SELECT 1 WHERE 0", refine=reply)
            self.assertEqual(data["reason"], "refinement_refusal")
            self.assertIn("Cert_ref", data)
        for reply in ("refuse", "REFUSE.", "```json\nREFUSE\n```", "```\nREFUSE\n```\nExplanation",
                      "```\nSorry, I cannot answer.\n```", "```\n```\nREFUSE\n```\n```"):
            data, _ = simulate("SELECT 1 WHERE 0", refine=reply)
            self.assertEqual(data["reason"], "original_retained")
            self.assertNotIn("Cert_ref", data)


class Recovery(unittest.TestCase):
    def test_two_row_limit(self):
        con = Mock()
        con.execute.return_value.fetchmany.return_value = [(None, None)]
        self.assertEqual(ground.trial(con, "SELECT NULL", {}), "singleton_null")
        con.execute.return_value.fetchmany.assert_called_once_with(2)
        con.execute.side_effect = sqlite3.OperationalError("private")
        self.assertEqual(ground.trial(con, "SELECT 1", {}), "indeterminate")

    def test_unchanged_nonempty(self):
        for sql in ("SELECT NULL UNION ALL SELECT NULL", "SELECT 0", "SELECT NULL, 1",
                    "SELECT count(*) FROM accounts WHERE seats=0"):
            data, _ = simulate(sql)
            self.assertEqual(data["reason"], "unchanged")
            self.assertEqual(data["calls"], 2)

    def test_singleton_null_and_fallback(self):
        original = "SELECT MAX(company) FROM accounts WHERE seats=0"
        for bad in ("SELECT plan_code FROM accounts", "", "invalid", "SELECT bogus_name FROM accounts"):
            data, _ = simulate(original, refine=bad, case="viewer")
            self.assertEqual(data["steps"][-1]["trial"], "singleton_null")
            self.assertEqual(data["result"]["sql"], original)
            self.assertEqual(data["result"]["rows"], [(None,)])
            self.assertNotRegex(json.dumps(data), "plan_code|bogus_name")
            self.assertEqual(data["calls"], 3)

    def test_no_retry_on_still_empty(self):
        data, _ = simulate("SELECT 1 WHERE 0", refine="SELECT 2 WHERE 0")
        self.assertEqual(data["calls"], 3)
        self.assertEqual(data["result"]["rows"], [])

    def test_risky_or_refused_refinement(self):
        for reply in ("REFUSE", DRAFTS["analyst"]):
            data, _ = simulate("SELECT 1 WHERE 0", refine=reply)
            self.assertIn("Cert_ref", data)
            self.assertEqual(data["calls"], 3)

    def test_direct_columns_only(self):
        data, log = simulate("SELECT company FROM accounts WHERE lower(company)='none' AND seats=0",
                             refine="SELECT 1")
        hint, = data["steps"][-1]["hints"]
        self.assertEqual(hint["column"], "seats")
        self.assertLessEqual(len(set(hint["values"])), 10)
        self.assertIn("of 10 visible values", log["refine"][0])
        self.assertNotIn("Example values by column", log["refine"][0])

    def test_hint_bounds_and_direct_predicates(self):
        query = ("SELECT ticket_no FROM tickets WHERE ticket_no=0 AND subject='x' "
                 "AND assignee_ref=0 AND state_code='open' AND customer_ref=0")
        data, _ = simulate(query, refine="SELECT 1")
        hints = data["steps"][-1]["hints"]
        self.assertEqual(len(hints), 4)
        for hint in hints:
            self.assertLessEqual(len(hint["values"]), 10)
            self.assertEqual(len(set(hint["values"])), len(hint["values"]))
            self.assertTrue(all(len(v) <= 80 for v in hint["values"]))

    def test_indeterminate_no_refine(self):
        with patch.object(ground, "trial", return_value="indeterminate"):
            data, log = simulate("SELECT 1")
        self.assertNotIn("refine", log)
        self.assertEqual(data["result"]["rows"], [(1,)])

class Workbench(unittest.TestCase):
    def test_workspace_has_no_extra_execution(self):
        from verijoin import pipeline
        for role, n in (("viewer", 0), ("analyst", 0), ("manager", 1)):
            with patch.object(pipeline, "_execute", wraps=pipeline._execute) as execute:
                result = compare(role, compare_draft=False)
            self.assertNotIn("baseline", result)
            self.assertNotIn("ablation", result)
            self.assertEqual(execute.call_count, n)

    def test_lab_takes_snapshots_before_recovery(self):
        from verijoin import pipeline
        with patch.object(pipeline, "_execute", wraps=pipeline._execute) as execute:
            data = compare("manager", ablation=True)
        stages = data["ablation"]
        self.assertEqual([len(x["result"]["rows"]) for x in stages], [0, 0, 0, 5])
        self.assertEqual([x["calls"] for x in stages], [1, 1, 2, 3])
        self.assertEqual([x["added_calls"] for x in stages], [1, 0, 1, 1])
        self.assertEqual(execute.call_count, 2)
        self.assertTrue(all("'open'" in x["result"]["sql"] for x in stages[:3]))
        self.assertIn("'OPN'", stages[3]["result"]["sql"])
        self.assertTrue(all(item["added_ms"] >= 0 for item in stages))

    def test_lab_preserves_repair_before_refinement(self):
        role, _, question, policy = CASES["viewer"]
        replies = Mock(side_effect=["SELECT 1", audit("REPAIR", "MISSING_CONDITION", ids=["C3"]),
                                    "SELECT seats FROM accounts WHERE seats=0",
                                    "SELECT seats FROM accounts WHERE seats>0"])
        result = run(DATABASE, role, policy, question, replies, enable_repair=True, ablation=True)
        rows = result["ablation"]
        self.assertEqual(replies.call_count, 4)
        self.assertEqual([x["calls"] for x in rows], [1, 1, 3, 4])
        self.assertEqual([len(x["result"]["rows"]) for x in rows], [1, 1, 0, 10])
        self.assertEqual(rows[2]["action"], "repair")

    def test_preview_compiles_and_executes_only_the_projection(self):
        from verijoin.explorer import explore
        view = {"accounts": ["company", "seats"]}
        con = Mock(wraps=p._connect(DATABASE))
        with patch.object(p, "_connect", return_value=con):
            sample = explore(DATABASE, view, "accounts")
        sql = 'SELECT "company", "seats" FROM "accounts" LIMIT 3'
        statements = [c.args[0] for c in con.execute.call_args_list]
        self.assertIn("EXPLAIN " + sql, statements)
        self.assertEqual(statements[-1], sql)
        self.assertTrue(con.set_authorizer.called)
        self.assertEqual(sample["columns"], view["accounts"])
        self.assertEqual(sample["rows"], [(r[1], r[3]) for r in ACCOUNTS[:3]])
        with self.assertRaises(p.Rejected):
            explore(DATABASE, view, "tickets")
