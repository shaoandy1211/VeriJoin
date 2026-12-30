"""Loopback-only HTTP and model transport tests."""
from contextlib import closing
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import tempfile
import sqlite3

from fixture import create, QUERY, GRANTS
from threading import Thread
import unittest
from unittest.mock import patch

from demo.app import HOST, Server
from demo.scenarios import CASES, offline

CANARY = "YOUR_TEST_CREDENTIAL_HERE"


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.probes.append((self.path, self.headers.get("Authorization") == "Bearer "+CANARY))
        self.send_response(self.server.status)
        if self.server.status == 302:
            self.send_header("Location", "/redirect")
        self.end_headers()
        self.wfile.write(json.dumps({"data": [{"id": "fixture"}]}).encode())

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, self.headers.get("Authorization") == "Bearer "+CANARY, payload))
        reply = self.server.replies.pop(0)
        stop = self.server.finish.pop(0) if isinstance(self.server.finish, list) else self.server.finish
        body = json.dumps({"choices": [{"finish_reason": stop,
                                        "message": {"content": reply}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Web(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = Server(0)
        cls.provider = HTTPServer((HOST, 0), Provider)
        for server in (cls.web, cls.provider):
            thread = Thread(target=server.serve_forever, args=(0.03,), daemon=True)
            thread.start()
            cls.addClassCleanup(server.server_close)
            cls.addClassCleanup(thread.join)
            cls.addClassCleanup(server.shutdown)

    def setUp(self):
        self.provider.requests = []
        self.provider.probes = []
        self.provider.status = 200
        self.provider.replies = []
        self.provider.finish = "stop"
        self.url = f"http://{HOST}:{self.provider.server_port}/v1"
        env = patch.dict(os.environ, OPENAI_BASE_URL=self.url, OPENAI_API_KEY=CANARY, MODEL="fixture")
        env.start()
        self.state = self.select("analyst")
        self.addCleanup(env.stop)

    def select(self, role):
        status, raw, _ = self.request("/api/role", {"role": role, "reset": True})
        self.assertEqual(status, 200)
        return json.loads(raw)

    def request(self, path, body=None, headers=None):
        with closing(HTTPConnection(HOST, self.web.server_port, timeout=4)) as con:
            data = json.dumps(body) if body is not None else None
            con.request("GET" if data is None else "POST", path, data,
                        {"Content-Type": "application/json", "X-VeriJoin": "local", **(headers or {})})
            response = con.getresponse()
            raw = response.read().decode()
            self.assertFalse(CANARY in raw or self.url in raw)
            self.assertNotRegex(raw, "Traceback|sqlite3\\.|no such column")
            return response.status, raw, response.headers

    def invoke(self, role, mode="offline", **options):
        self.state = self.select(role)
        status, raw, _ = self.request("/api/run", dict(role=role, mode=mode, revision=self.state["revision"], **options))
        self.assertEqual(status, 200)
        return json.loads(raw)

    def test_all_presets_and_certificates(self):
        for case in CASES:
            data = self.invoke(case)
            self.assertEqual(data["ddl"], self.state["ddl"])
            if case == "manager":
                self.assertNotIn("download", data)
                self.assertEqual(len(data["result"]["rows"]), 5)
                continue
            status, raw, headers = self.request(data["download"])
            self.assertEqual(status, 200)
            self.assertIn("Cert_ref.json", headers["Content-Disposition"])
            self.assertEqual(json.loads(raw), data["Cert_ref"])
            self.assertNotRegex(raw, "customer_ref|plan_code|OPN|P7|assignee_ref")
        self.assertFalse(self.provider.requests)

    def test_static_and_routing(self):
        for path in ("/", "/app.js", "/style.css", "/api/cases"):
            status, raw, headers = self.request(path)
            self.assertEqual(status, 200)
            self.assertNotIn("innerHTML", raw)
            self.assertNotRegex(raw, "OPENAI_API_KEY|OPENAI_BASE_URL|customer_ref|plan_code|state_code")
            self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        for path in ("/../LICENSE", "/%2e%2e/LICENSE", "/enterprise_demo.sqlite", "/api/cert/invalid",
                     "/api/schema/../../", "/app.py", "/?sql=1"):
            self.assertEqual(self.request(path)[0], 404)

    def test_workbench_view_contract(self):
        html = self.request("/")[1]
        js = self.request("/app.js")[1]
        css = self.request("/style.css")[1]
        for control in ("historyDialog", "modelDialog", "grantsTab", "ddlTab", "play", "stages"):
            self.assertEqual(html.count(f'id="{control}"'), 1)
        for case in CASES:
            self.assertIn(f'data-sample="{case}"', html)
        self.assertIn("Column-Hiding Baseline", html)
        self.assertLess(html.index('id="trace"'), html.index('id="output"'))
        sidebar = html.split("<aside>")[1].split("</aside>")[0]
        self.assertIn('id="role"', sidebar)
        self.assertIn('id="tables"', sidebar)
        self.assertNotRegex(sidebar, "historyList|adminRole|newRole|ddlTab")
        self.assertNotRegex(html, r"<footer|Ctrl\+Enter|Up to 3 calls")
        self.assertNotRegex(css, r"@media[^{]*max-height|#bfcedd|font-size:\s*(?:[0-9]|1[0-3])(?:\.\d+)?px")
        self.assertIn("clearInterval(playback)", js)
        self.assertIn("Column-Hiding Baseline", js)
        self.assertFalse(self.provider.requests)

    def test_lab_live_comparison_shares_the_first_reply(self):
        self.provider.replies = [offline("manager")(s, []) for s in ("draft", "audit", "refine")]
        result = self.invoke("manager", "live", ablation=True, question="Who handles open cases?")
        self.assertEqual(len(self.provider.requests), 3)
        self.assertEqual([a["calls"] for a in result["ablation"]], [1, 1, 2, 3])
        self.assertEqual([len(a["result"]["rows"]) for a in result["ablation"]], [0, 0, 0, 5])
        self.assertNotIn("reference_total", result)

    def test_api_rejects_sql_and_unknown_inputs(self):
        for args in ({"role": "viewer", "mode": "live", "question": "SELECT company FROM accounts"},
                     {"role": "viewer", "mode": "offline", "sql": "SELECT 1"},
                     {"role": "other", "mode": "offline"},
                     {"role": "viewer", "mode": "live", "question": "What is plan_code?"},
                     {"role": "manager", "mode": "live", "question": "x"*700}, []):
            if isinstance(args, dict):
                args["revision"] = self.state["revision"]
            status, raw, _ = self.request("/api/run", args)
            self.assertEqual(status, 400)
            self.assertNotIn("plan_code", raw)
        self.assertFalse(self.provider.requests)

    def test_host_and_origin(self):
        for header in ({"Host": "invalid"}, {"Origin": "null"}):
            self.assertEqual(self.request("/api/run", {}, header)[0], 403)

    def test_live_mock_custom_question(self):
        question = "Which active tickets are open and who owns them?"
        self.provider.replies = [offline("manager")(s, []) for s in ("draft", "audit", "refine")]
        data = self.invoke("manager", "live", question=question)
        self.assertEqual(data["reason"], "refined")
        self.assertEqual(len(self.provider.requests), 3)
        for path, auth, payload in self.provider.requests:
            self.assertTrue(auth)
            self.assertEqual(path, "/v1/chat/completions")
            self.assertEqual(payload["model"], "fixture")
            self.assertIn(question, payload["messages"][1]["content"])
            self.assertNotIn(CANARY, json.dumps(payload))

    def test_live_mock_withheld(self):
        self.provider.replies = ["SELECT plan_code FROM accounts", offline("viewer")("audit", [])]
        data = self.invoke("viewer", "live", question="Which customers qualify?", ablation=True)
        self.assertIn("Cert_ref", data)
        self.assertEqual(data["baseline"]["status"], "withheld")
        self.assertNotIn("plan_code", json.dumps([self.provider.requests, data]))

    def test_truncation_and_credential_echo(self):
        for finish, reply in (("length", "SELECT 1"), ("stop", "SELECT '"+CANARY+"'")):
            self.provider.finish = finish
            self.provider.replies = [reply]
            data = self.invoke("analyst", "live", question="Count the tickets")
            self.assertEqual(data["result"]["status"], "invalid")
        self.assertEqual(len(self.provider.requests), 2)

    def test_live_unconfigured(self):
        with patch.dict(os.environ, OPENAI_BASE_URL=""):
            self.assertFalse(json.loads(self.request("/api/cases")[1])["live"])
            self.assertEqual(self.request("/api/run", dict(role="analyst", mode="live", revision=self.state["revision"], question="Why?"))[0], 503)
        self.assertFalse(self.provider.requests)

    def test_connection_lists_models_only_and_rejects_redirects(self):
        self.assertTrue(json.loads(self.request("/api/test", {"connection": None})[1])["ok"])
        manual = dict(model="fixture", url=self.url, key="")
        self.assertTrue(json.loads(self.request("/api/test", {"connection": manual})[1])["ok"])
        self.provider.status = 302
        self.assertFalse(json.loads(self.request("/api/test", {"connection": None})[1])["ok"])
        self.assertEqual(self.provider.probes, [("/v1/models", True), ("/v1/models", False),
                                                ("/v1/models", True)])
        self.assertFalse(self.provider.requests)

    def test_manual_target_has_no_environment_credential(self):
        self.provider.replies = [offline("viewer")(stage, []) for stage in ("draft", "audit")]
        data = self.invoke("viewer", "live", question="How many priority seats?",
                           connection=dict(url=self.url+"/manual", model="fixture", key=""))
        self.assertEqual(data["result"]["status"], "refused")
        self.assertTrue(all(not auth and path == "/v1/manual/chat/completions"
                            for path, auth, _ in self.provider.requests))

    def test_site_boundary(self):
        for headers in ({"Sec-Fetch-Site": "cross-site"}, {"X-VeriJoin": ""},
                        {"Origin": "https://example.invalid"}):
            self.assertEqual(self.request("/api/test", {"connection": None}, headers)[0], 403)
        self.assertFalse(self.provider.probes)

    def test_revocation_and_reset(self):
        data = self.invoke("analyst")
        original = self.state
        state = json.loads(self.request("/api/admin/policy", {
            "revision": original["revision"], "grants": {"accounts": ["company"]}})[1])
        self.assertNotIn("ticket_no", state["ddl"])
        self.assertFalse(state["preset"])
        self.assertEqual(self.request(data["download"])[0], 404)
        self.assertEqual(self.request("/api/run", dict(role="analyst", mode="offline",
                                                       revision=original["revision"]))[0], 409)
        self.assertEqual(self.request("/api/run", dict(role="analyst", mode="offline",
                                                       revision=state["revision"]))[0], 400)
        self.assertEqual(original["ddl"], self.select("analyst")["ddl"])

    def test_free_text_requires_live(self):
        request = dict(role="analyst", mode="offline", revision=self.state["revision"],
                       question="Count all accounts")
        self.assertEqual(self.request("/api/run", request)[0], 400)
        self.assertFalse(self.provider.requests)

    def test_missing_and_unsupported_snapshots(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder)/"missing.sqlite"
            with self.assertRaises(FileNotFoundError):
                Server(0, db)
            self.assertFalse(db.exists())
            db.write_bytes(b"invalid"*36)
            with self.assertRaises(sqlite3.DatabaseError):
                Server(0, db)
            self.assertEqual(db.read_bytes(), b"invalid"*36)

    def test_read_only_custom_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder)/"custom snapshot.sqlite"
            create(db)
            original = db.read_bytes()
            with Server(0, db) as server, patch.object(self, "web", server):
                thread = Thread(target=server.serve_forever, args=(0.03,), daemon=True)
                thread.start()
                try:
                    self.custom_checks()
                finally:
                    server.shutdown()
                    thread.join()
            self.assertEqual(db.read_bytes(), original)
            self.assertEqual(list(db.parent.iterdir()), [db])
            journal = Path(str(db)+"-wal")
            journal.write_bytes(b"fixture sentinel")
            with self.assertRaises(ValueError):
                Server(0, db)
            self.assertEqual(journal.read_bytes(), b"fixture sentinel")
            self.assertEqual(db.read_bytes(), original)

    def custom_checks(self):
        cases = json.loads(self.request("/api/cases")[1])
        self.assertTrue(cases["custom"])
        self.assertEqual(list(cases["cases"]), ["local"])
        state = cases["state"]
        self.assertFalse(state["ddl"])
        catalog = json.loads(self.request("/api/admin/catalog", {"revision": state["revision"]})[1])
        self.assertIn("Secret Code", catalog["tables"]["Work Queue"])
        def save(grants):
            code, raw, _ = self.request("/api/admin/policy", dict(revision=state["revision"], grants=grants))
            self.assertEqual(code, 200)
            state.update(json.loads(raw))

        def invoke(replies):
            self.provider.replies = replies
            code, raw, _ = self.request("/api/run", dict(role="local", revision=state["revision"],
                mode="live", ablation=True, question="Which active cases are associated with each team?"))
            self.assertEqual(code, 200)
            self.assertNotRegex(raw, "Secret Code|Internal Tag|hidden-label|hidden-code")
            return json.loads(raw)

        save(GRANTS)
        self.assertIn('REFERENCES "Team ""Directory"""', state["ddl"])
        review = offline("analyst")("audit", [])
        data = invoke([QUERY, review])
        self.assertEqual(data["result"]["rows"], [[1, "North"], [2, "South"], [3, "North"]])
        self.assertEqual(data["steps"][1]["signals"][0]["status"], "CERTIFIED")
        save({"Work Queue": ["Case No", "State"]})
        self.assertNotIn("REFERENCES", state["ddl"])
        self.assertNotIn("Team Ref", state["ddl"])
        self.provider.requests = []
        refuse = json.dumps(dict(decision="REFUSE", missing_or_wrong="Secret Code",
                                 issue_type="MISSING_COLUMN", visible_col_ids=[]))
        data = invoke([QUERY, refuse])
        self.assertEqual(data["baseline"]["status"], "withheld")
        self.assertNotRegex(json.dumps([self.provider.requests, data]), "Team Ref|Directory|Secret Code|hidden-code")
        self.assertNotRegex(self.request(data["download"])[1], "Team Ref|Directory|Secret Code|hidden-code")
        save({})
        self.assertFalse(state["ddl"])
        self.assertEqual(self.request(data["download"])[0], 404)
        self.assertEqual(self.request("/api/run", dict(role="local", mode="live", question="Show cases",
                                                       revision=state["revision"]))[0], 400)

    def test_live_refinement_truncated_or_unauthorized_falls_back(self):
        for finish, candidate in (("length", "SELECT 1"), ("length", "```sql\nREFUSE\n```"), ("stop", "SELECT plan_code FROM accounts"),
                                  ("stop", "Sorry, I cannot answer.")):
            self.provider.finish = ["stop", "stop", finish]
            self.provider.replies = ["SELECT seats FROM accounts WHERE seats=0",
                                     offline("analyst")("audit", []), candidate]
            data = self.invoke("viewer", "live", question="List seats for accounts with no seats")
            self.assertEqual(data["reason"], "original_retained")
            self.assertEqual(data["calls"], 3)
            self.assertEqual(data["result"]["rows"], [])
            self.assertNotIn("plan_code", json.dumps(data))

    def test_live_both_budgets(self):
        review = json.dumps(dict(decision="REPAIR", issue_type="MISSING_CONDITION",
                                 missing_or_wrong="missing filter", visible_col_ids=["C2"]))
        for repair, calls in ((False, 2), (True, 4)):
            self.provider.requests = []
            self.provider.replies = ["SELECT company FROM accounts", review,
                                     "SELECT company FROM accounts WHERE seats=0",
                                     "SELECT company FROM accounts WHERE seats>0"]
            result = self.invoke("viewer", "live", question="Which companies have seats?", enable_repair=repair)
            self.assertEqual(result["calls"], calls)
            self.assertEqual(len(self.provider.requests), calls)
            self.assertEqual(result["result"]["status"], "executed" if repair else "refused")

    def test_no_hidden_names_in_review_or_refinement(self):
        self.provider.replies = ["SELECT seats FROM accounts WHERE seats=0",
                                 offline("analyst")("audit", []), "SELECT plan_code FROM accounts"]
        data = self.invoke("viewer", "live", question="List accounts with no seats")
        self.assertNotRegex(json.dumps([data, self.provider.requests]), "plan_code|customer_ref|P7|S4")
        self.assertNotIn("Example values by column:", self.provider.requests[-1][2]["messages"][1]["content"])

    def test_custom_key_removed_from_response(self):
        fake = "YOUR_MANUAL_CREDENTIAL_HERE"
        self.provider.replies = ["SELECT '"+fake+"'"]
        data = self.invoke("viewer", "live", question="How many companies?",
                           connection=dict(url=self.url, model="fixture", key=fake))
        self.assertEqual(data["result"]["status"], "invalid")
        self.assertNotIn(fake, json.dumps([data, self.provider.requests]))

    def test_workspace_and_lab_presets(self):
        for role in CASES:
            main = self.invoke(role)
            self.assertNotIn("baseline", main)
            self.assertNotIn("ablation", main)
            data = self.invoke(role, ablation=True)
            a, b, c, d = data["ablation"]
            self.assertEqual(a["result"], b["result"])
            self.assertEqual(b["added_calls"], 0)
            self.assertEqual(d["result"], main["result"])
            self.assertEqual(d["result"], data["result"])
            if role == "manager":
                self.assertEqual([len(z["result"]["rows"]) for z in (a,b,c,d)], [0,0,0,5])
                self.assertEqual([e["status"] for e in b["signals"]], ["CERTIFIED"]*2)
                self.assertIn("'open'", c["result"]["sql"])
                self.assertIn("'OPN'", d["result"]["sql"])
                self.assertEqual(data["stages"], ["draft","audit","refine"])
            else:
                for row in (c,d):
                    self.assertEqual(row["result"]["status"], "refused")
                    self.assertEqual(row["Cert_ref"], data["Cert_ref"])
                self.assertNotRegex(json.dumps(data), "customer_ref|plan_code|P7|S4|state_code")
                if role == "analyst":
                    self.assertEqual(len(a["result"]["rows"]), 7)
                    self.assertEqual(b["action"], "warning")
                    self.assertEqual(b["signals"][0]["hits"], [7,7])
                else:
                    self.assertEqual(a["result"]["rows"], [[515]])
                    self.assertEqual(data["reference_total"], 206)
                    self.assertEqual(b["signals"], [])
        self.assertFalse(self.provider.requests)

    def test_table_preview_revocation_and_role_lifecycle(self):
        def post(path, **changes):
            code, raw, _ = self.request("/api/"+path,dict(revision=self.state["revision"],**changes))
            self.assertEqual(code, 200)
            return json.loads(raw)
        self.assertEqual([t["count"] for t in self.state["tables"]], [10,18])
        preview = post("preview",table="accounts")
        self.assertEqual(preview["columns"], ["account_no", "company"])
        self.assertEqual(len(preview["rows"]), 3)
        self.assertNotRegex(json.dumps([self.state,preview]), "plan_code|customer_ref|P7|S4")
        for table in ("agents","unknown","accounts;"):
            self.assertEqual(self.request("/api/preview",dict(table=table,revision=self.state["revision"]))[0],400)
        old = self.state
        self.state = post("admin/create",name="Read team",clone=True)
        created = self.state["role"]
        self.assertEqual(self.state["tables"],old["tables"])
        self.assertTrue(self.state["roles"][created]["removable"])
        self.state = post("admin/policy",grants={"accounts":["company"]})
        self.assertEqual(post("preview",table="accounts")["columns"],["company"])
        self.assertEqual(self.request("/api/preview",dict(revision=old["revision"],table="tickets"))[0],409)
        self.state = self.select("manager")
        self.state = json.loads(self.request("/api/role",{"role":created})[1])
        self.assertNotIn("account_no", self.state["ddl"])
        self.state = post("admin/delete")
        self.assertNotIn(created,self.state["roles"])
        self.assertEqual(self.request("/api/admin/delete",dict(revision=self.state["revision"]))[0],400)

    def test_policy_validation_is_atomic(self):
        for policy in ({"unknown":["seats"]},{"accounts":["seats","unknown"]},
                       {"accounts":["seats","seats"]},{"accounts":["*"]},{"accounts":[]},
                       {"accounts":"*"},{"accounts":[False]},[]):
            code, raw, _ = self.request("/api/admin/policy", {"revision":self.state["revision"],"grants":policy})
            self.assertEqual(code,400)
            self.assertNotIn("unknown",raw)
            self.assertEqual(json.loads(self.request("/api/cases")[1])["state"],self.state)

    def test_history_replay_does_not_restore_permissions(self):
        old = self.select("manager")
        selected = {t["name"]:t["columns"] for t in old["tables"]}
        selected["tickets"].remove("customer_ref")
        new = json.loads(self.request("/api/admin/policy",{"revision":old["revision"],"grants":selected})[1])
        code,raw,_ = self.request("/api/run",dict(role="manager",revision=new["revision"],
                                                 sample="manager",mode="offline"))
        self.assertEqual(code,200)
        self.assertNotIn("customer_ref",raw)
        self.assertEqual(json.loads(raw)["result"]["status"],"refused")
        self.assertEqual(json.loads(self.request("/api/cases")[1])["state"],new)
        self.select("manager")

    def test_revoke_while_provider_pending(self):
        from threading import Event
        entered,release = Event(),Event()
        result = []
        def delayed(*args):
            entered.set()
            release.wait(3)
            return "SELECT company FROM accounts"
        with patch("demo.app.Provider.__call__",delayed):
            pending = Thread(target=lambda:result.append(self.request("/api/run",
                dict(role="analyst",revision=self.state["revision"],mode="live",question="List companies"))))
            pending.start()
            try:
                self.assertTrue(entered.wait(2))
                code,_,_ = self.request("/api/admin/policy",{"revision":self.state["revision"],"grants":{}})
                self.assertEqual(code,200)
            finally:
                release.set()
                pending.join(4)
        self.assertEqual(result[0][0],409)
        self.assertNotIn("company",result[0][1])
