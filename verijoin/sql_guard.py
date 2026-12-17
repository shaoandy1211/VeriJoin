"""Read-only syntax and SQLite authorizers."""
import sqlite3
import sqlglot
from sqlglot import exp
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope
from .summaries import require

def authorize(action, a, b, db, trigger):
    if action in (sqlite3.SQLITE_SELECT,sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    # SQLite omits the DB name for count(*) with an empty column name.
    if action == sqlite3.SQLITE_READ and (db == "main" or (db is None and b=="")):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and b.lower() not in {"load_extension","readfile","writefile"}:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def read_tree(query):
    trees = [t for t in sqlglot.parse(query, read="sqlite") if t is not None]
    require(len(trees)==1 and isinstance(trees[0],exp.Query), "single read only")
    tree = trees[0]
    require(not tree.find(exp.Insert,exp.Update,exp.Delete,exp.Create,exp.Command), "modifying")
    require(not any(n.args.get("into") or n.args.get("locks") for n in tree.find_all(exp.Select)), "locking")
    return tree

def complete(checker,db,query,official):
    """Conservative diagnostic. Never converts the official PASS/BLOCK into another verdict."""
    if official["not_checked"]:
        return False
    schema, views = checker.schema(db)
    try:
        tree = read_tree(query)
        if any(t.catalog or t.db for t in tree.find_all(exp.Table)):
            return False
        tree = qualify(tree,dialect="sqlite",schema=schema,infer_schema=False,
                       validate_qualify_columns=True,quote_identifiers=False,identify=False)
        resources = set(official["resources"])
        for scope in traverse_scope(tree):
            for _,src in scope.selected_sources.values():
                if isinstance(src,exp.Table):
                    if src.name not in schema or src.name in views or ("SELECT",src.name,"") not in resources:
                        return False
            for col in scope.columns:
                owner = scope
                while owner is not None and col.table not in owner.sources:
                    owner = owner.parent
                if owner is None:
                    return False
                src = owner.sources[col.table]
                if isinstance(src,exp.Table):
                    if col.name not in schema[src.name] or ("SELECT",src.name,col.name) not in resources:
                        return False
                elif col.name not in src.expression.named_selects:
                    return False
        return True
    except Exception:
        return False


FUNCTIONS=set("abs avg cast char coalesce count date datetime group_concat ifnull instr julianday length like lower ltrim max min nullif printf replace round rtrim strftime substr substring sum time total trim typeof unicode unixepoch upper rank dense_rank row_number lag lead glob format iif".split())

def guard(grants):
    table_map={t.lower():{z.lower() for z in cols} for t,cols in grants.items()}
    def auth(action,a,b,db,trigger):
        if action==sqlite3.SQLITE_FUNCTION and (not b or b.lower() not in FUNCTIONS):
            return sqlite3.SQLITE_DENY
        if action==sqlite3.SQLITE_READ:
            if not a or a.lower() not in table_map or (b and b.lower() not in table_map[a.lower()]):
                return sqlite3.SQLITE_DENY
        return authorize(action,a,b,db,trigger)
    return auth
