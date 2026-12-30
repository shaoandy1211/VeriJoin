"""Read-only syntax and SQLite authorizers."""
from contextlib import contextmanager
import re
import sqlite3
from time import perf_counter

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope
from .projector import Rejected, _hits


def require(ok, message="rejected"):
    if not ok:
        raise Rejected(message)


def authorize(action, a, b, db, trigger):
    if action in (sqlite3.SQLITE_SELECT,sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    # SQLite omits the DB name for count(*) with an empty column name.
    if action == sqlite3.SQLITE_READ and (db == "main" or (db is None and b=="")):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and b.lower() not in {"load_extension","readfile","writefile"}:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def strip_outer_fence(text, language):
    """Remove one complete SQL or JSON response fence before normal validation."""
    if not isinstance(text, str) or "```" not in text:
        return text
    match = re.fullmatch(r"```(sql|json)?\r?\n(.*?)\r?\n```", text.strip(), re.DOTALL)
    if match and match[1] in (None, language) and "```" not in match[2]:
        return match[2].strip()
    return text


def read_tree(query):
    trees = [t for t in sqlglot.parse(query, read="sqlite") if t is not None]
    require(len(trees)==1 and isinstance(trees[0],exp.Query), "single read only")
    tree = trees[0]
    require(not tree.find(exp.Insert,exp.Update,exp.Delete,exp.Create,exp.Command), "modifying")
    require(not any(n.args.get("into") or n.args.get("locks") for n in tree.find_all(exp.Select)), "locking")
    return tree

FUNCTIONS=set("abs avg cast char coalesce count date datetime group_concat ifnull instr julianday length like lower ltrim max min nullif replace round rtrim strftime substr substring sum time total trim typeof unicode unixepoch upper rank dense_rank row_number lag lead glob iif".split())

def guard(grants, reads=None):
    table_map={t.lower():{z.lower() for z in cols} for t,cols in grants.items()}
    def auth(action,a,b,db,trigger):
        if action==sqlite3.SQLITE_FUNCTION and (not b or b.lower() not in FUNCTIONS):
            return sqlite3.SQLITE_DENY
        if action==sqlite3.SQLITE_READ:
            if not a or a.lower() not in table_map or (b and b.lower() not in table_map[a.lower()]):
                return sqlite3.SQLITE_DENY
            if reads is not None and b:
                reads.add((a, b))
        return authorize(action,a,b,db,trigger)
    return auth


@contextmanager
def guarded(con, view, seconds=1.2, reads=None):
    deadline = perf_counter() + seconds
    con.set_authorizer(guard(view, reads))
    con.set_progress_handler(lambda: int(perf_counter() >= deadline), 500)
    try:
        yield con
    finally:
        con.set_progress_handler(None, 0)
        con.set_authorizer(lambda *_: sqlite3.SQLITE_DENY)


def bind(con, query, view, hidden):
    """Validate the original SQL, including unused CTEs, before any follow-up."""
    try:
        require(isinstance(query, str) and 0 < len(query) <= 8192)
        require(not _hits(hidden, query) and not any(x in query for x in ("--", "/*", "\0")))
        require(query.lstrip().lower().startswith(("select", "with")))
        tree = read_tree(query)
        require(not any(t.db or t.catalog or not isinstance(t.this, exp.Identifier)
                        for t in tree.find_all(exp.Table)))
        require(not any(j.method == "NATURAL" for j in tree.find_all(exp.Join)))
        require(all(isinstance(x.parent, exp.Count) for x in tree.find_all(exp.Star)))
        require(not tree.find(exp.Placeholder, exp.Parameter))
        schema = {t.lower(): {c.lower(): "UNKNOWN" for c in cols} for t, cols in view.items()}
        qualified = qualify(tree, dialect="sqlite", schema=schema, infer_schema=False,
                            validate_qualify_columns=True, quote_identifiers=False, identify=False)
        for scope in traverse_scope(qualified):
            for _, src in scope.selected_sources.values():
                if isinstance(src, exp.Table):
                    require(src.name in schema)
            for col in scope.columns:
                owner = scope
                while owner is not None and col.table not in owner.sources:
                    owner = owner.parent
                require(owner is not None)
                src = owner.sources[col.table]
                names = schema[src.name] if isinstance(src, exp.Table) else src.expression.named_selects
                require(col.name in names)
        qualified.meta["reads"] = set()
        with guarded(con, view, reads=qualified.meta["reads"]):
            con.execute("EXPLAIN " + query).close()
        return qualified
    except Exception:
        # Parser and SQLite diagnostics can include arbitrary candidate text.
        return None
