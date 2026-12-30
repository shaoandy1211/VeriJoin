"""Local single-operator sandbox. Run python -B demo/app.py [--db snapshot.sqlite]."""
import argparse
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import sqlite3
import sys
from threading import Lock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from demo.build_demo_db import DATABASE, build
from demo.provider import Provider, configured
from demo.scenarios import CASES, compare
from verijoin import projector, run
from verijoin.explorer import explore

HOST = "127.0.0.1"
PORT = 8765
ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css")}


class Server(ThreadingHTTPServer):
    """One active local policy. Every change invalidates old requests and downloads."""
    def __init__(self, port=PORT, database=None):
        self.custom = database is not None
        if not self.custom and not DATABASE.exists():
            build()
        self.database = Path(database if self.custom else DATABASE).resolve(strict=True)
        with closing(projector._connect(self.database)) as con:
            self.meta = projector._catalog(con)
        self.cases = {"local": ("Local role", "", "", {})} if self.custom else dict(CASES)
        self.defaults = {k: projector.grants(self.meta[0], v[3]) if v[3] else {}
                         for k, v in self.cases.items()}
        self.policies = dict(self.defaults)
        self.lock = Lock()
        self.select("local" if self.custom else "manager")
        super().__init__((HOST, port), Handler)

    def select(self, role, reset=False):
        if role not in self.cases or type(reset) is not bool:
            raise ValueError()
        self.apply(self.defaults.get(role, {}) if reset else self.policies[role], role)

    def apply(self, policy, role=None):
        tables = self.meta[0]
        if not isinstance(policy, dict):
            raise ValueError()
        for table, fields in policy.items():
            if (table not in tables or not isinstance(fields, list) or not fields
                    or not all(isinstance(c, str) and c in tables[table] and c != "*" for c in fields)
                    or len(set(fields)) != len(fields)):
                raise ValueError()
        # Finish validation and read-only projection before changing the active policy.
        view = projector.grants(tables, policy) if policy else {}
        projection = projector.project(self.meta, view) if view else {}
        ddl = projector.ddl(projection)
        explorer = explore(self.database, view)
        for item in explorer:
            types, pk, edges, _ = projection[item["name"]]
            item.update(types=types, pk=pk, fk=[c for left, _, _ in edges for c in left])
        self.role = role or self.role
        self.policies[self.role] = self.view = view
        self.ddl, self.explorer = ddl, explorer
        self.revision = secrets.token_hex(16)
        self.certificate = None
        self.request_id = None

    def new_role(self, name, clone=False):
        if (not isinstance(name, str) or not re.fullmatch(r"[\w][\w .-]{0,39}", name)
                or name != name.strip() or name.casefold() in self.cases
                or any(name.casefold() == v[0].casefold() for v in self.cases.values())):
            raise ValueError()
        role = "user_" + secrets.token_hex(8)
        if type(clone) is not bool:
            raise ValueError()
        self.apply(self.view if clone else {}, role)
        self.cases[role] = (name, "", "", {})

    def delete_role(self):
        role = self.role
        if role in self.defaults:
            raise ValueError()
        self.select(next(iter(self.defaults)))
        del self.cases[role], self.policies[role]

    def state(self):
        return dict(role=self.role, revision=self.revision, ddl=self.ddl, tables=self.explorer,
                    roles={k: dict(name=v[0], removable=k not in self.defaults) for k, v in self.cases.items()},
                    preset=not self.custom and self.role in CASES and self.view == self.defaults[self.role])

    def handle_error(self, request, client_address):
        pass


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError()
    return result


class Handler(BaseHTTPRequestHandler):
    def version_string(self):
        return "VeriJoin"

    def log_message(self, *args):
        pass

    def send_error(self, code, *args):
        self.respond(code, {"error": "Request unavailable"})

    def respond(self, status, data, mime="application/json", download=False):
        if not isinstance(data, bytes):
            data = json.dumps(data, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; "
                         "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        if download:
            self.send_header("Content-Disposition", 'attachment; filename="Cert_ref.json"')
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        host = self.headers.get("Host")
        port = self.server.server_port
        return (host in (f"{HOST}:{port}", f"localhost:{port}")
                and len(self.headers.get_all("Host", [])) == 1
                and self.headers.get("Origin") in (None, f"http://{host}")
                and self.headers.get("Sec-Fetch-Site") in (None, "none", "same-origin"))

    def do_GET(self):
        if not self.local():
            return self.send_error(403)
        if self.path == "/favicon.ico":
            return self.respond(204, b"")
        if self.path in ASSETS:
            name, mime = ASSETS[self.path]
            return self.respond(200, (HERE / name).read_bytes(), mime)
        srv = self.server
        with srv.lock:
            if self.path == "/api/cases":
                return self.respond(200, dict(live=configured(), custom=srv.custom, state=srv.state(),
                    cases={k: dict(role=v[0], label=v[1], question=v[2]) for k, v in srv.cases.items()}))
            if srv.certificate and self.path == srv.certificate[0]:
                return self.respond(200, srv.certificate[1], download=True)
        self.send_error(404)

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", 0))
            if (not 0 < size <= 262144 or self.headers.get_content_type() != "application/json"
                    or self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length")) != 1):
                return self.send_error(400)
            self.connection.settimeout(5)
            raw = self.rfile.read(size)
            if not self.local() or self.headers.get("X-VeriJoin") != "local":
                return self.send_error(403)
            body = json.loads(raw, object_pairs_hook=unique_fields)
            if not isinstance(body, dict):
                return self.send_error(400)
            if self.path == "/api/test" and set(body) == {"connection"}:
                try:
                    ok = Provider(body["connection"]).test()
                except Exception:
                    ok = False
                return self.respond(200, {"ok": ok})
            srv = self.server
            with srv.lock:
                if self.path == "/api/role" and set(body) in ({"role"}, {"role", "reset"}):
                    srv.select(body["role"], body.get("reset", False))
                    return self.respond(200, srv.state())
                revision = body.pop("revision", None)
                if revision != srv.revision:
                    return self.send_error(409)
                if self.path == "/api/preview" and set(body) == {"table"}:
                    table = body["table"]
                    if not isinstance(table, str) or table not in srv.view:
                        return self.send_error(400)
                    return self.respond(200, explore(srv.database, srv.view, table))
                if self.path == "/api/admin/create" and set(body) in ({"name"}, {"name", "clone"}):
                    srv.new_role(body["name"], body.get("clone", False))
                    return self.respond(200, srv.state())
                if self.path == "/api/admin/delete" and not body:
                    srv.delete_role()
                    return self.respond(200, srv.state())
                if self.path == "/api/admin/catalog" and not body:
                    return self.respond(200, dict(tables={t: list(cols) for t, cols in srv.meta[0].items()},
                                                  granted=srv.view))
                if self.path == "/api/admin/policy" and set(body) == {"grants"}:
                    srv.apply(body["grants"])
                    return self.respond(200, srv.state())
                if self.path != "/api/run":
                    return self.send_error(404)
                role, view, preset = srv.role, srv.view, srv.state()["preset"]
                actor = srv.cases[role][0]
                request_id = srv.request_id = secrets.token_hex(16)
                srv.certificate = None
            lab = body.pop("ablation", False)
            if type(lab) is not bool:
                return self.send_error(400)
            repair = body.pop("enable_repair", False)
            if body.pop("role") != role or type(repair) is not bool or not view:
                return self.send_error(400)
            mode = body.pop("mode")
            if mode == "offline":
                sample = body.pop("sample", role if preset else None)
                if body or srv.custom or sample not in CASES:
                    return self.send_error(400)
                data = compare(role if role in CASES else actor, grants=view, sample=sample,
                               enable_repair=repair, compare_draft=False, ablation=lab)
            elif mode == "live":
                connection = body.pop("connection", None)
                question = body.pop("question")
                if (body or not isinstance(question, str) or not 0 < len(question.strip()) <= 1000
                        or not question.isprintable()
                        or re.search(r"(?i)^\s*(select|pragma|attach|explain|update|delete|insert|drop)\b|;|--|/\*", question)):
                    return self.send_error(400)
                if connection is None and not configured():
                    return self.send_error(503)
                transport = Provider(connection)

                def model(stage, messages):
                    with srv.lock:
                        if revision != srv.revision or request_id != srv.request_id:
                            return ""
                    return transport(stage, messages)

                if srv.custom:
                    data = run(srv.database, actor, view, question, model,
                               enable_repair=repair, ablation=lab)
                else:
                    data = compare(role if role in CASES else actor, model, question, grants=view,
                                   enable_repair=repair, compare_draft=False, ablation=lab)
                if transport.contains_key(data):
                    return self.send_error(400)
            else:
                return self.send_error(400)
            with srv.lock:
                if revision != srv.revision or request_id != srv.request_id:
                    return self.send_error(409)
                if "Cert_ref" in data:
                    data["download"] = "/api/cert/" + secrets.token_hex(16)
                    srv.certificate = data["download"], data["Cert_ref"]
                self.respond(200, data)
        except (ValueError, KeyError, TypeError, RecursionError):
            self.send_error(400)
        except Exception:
            self.send_error(500)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the local VeriJoin sandbox.")
    parser.add_argument("--db", type=Path, help="Existing, standalone, read-only SQLite snapshot")
    args = parser.parse_args()
    try:
        server = Server(database=args.db)
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        sys.exit("Cannot start. Check the local port and use an existing standalone SQLite file "
                 "with ordinary tables and no journal, WAL or unsupported schema objects.")
    with server:
        print(f"VeriJoin is ready at http://{HOST}:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
