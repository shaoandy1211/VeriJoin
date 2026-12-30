"""Role-local projection. DDL is rendered as text only."""
from collections import defaultdict
from datetime import date
import hashlib
import json
import math
import re
import sqlite3
import unicodedata


_TYPES = {"INTEGER", "TEXT", "BLOB", "REAL", "NUMERIC"}
_ASCII = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


class Rejected(ValueError):
    """No input material in exception messages."""


def _need(ok):
    if not ok:
        raise Rejected()


def _fmt(value, sort=False):
    return json.dumps(value, sort_keys=sort, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(_fmt(value, True).encode()).hexdigest()


def _connect(path):
    # Immutable mode requires an existing standalone snapshot, with no pending journal.
    _need(path.is_file() and path.stat().st_size >= 100)
    _need(not any(path.with_name(path.name + suffix).exists()
                  for suffix in ("-wal", "-shm", "-journal")))
    con = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, cached_statements=0)
    try:
        con.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
        con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1000000)
        con.setlimit(sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH, 512)
        con.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
        for pragma, value in (("query_only", 1), ("trusted_schema", 0), ("temp_store", 2)):
            con.execute(f"PRAGMA {pragma}={value}")
            _need(con.execute(f"PRAGMA {pragma}").fetchone() == (value,))
        return con
    except BaseException:
        con.close()
        raise


def _name(s):
    _need(isinstance(s, str) and s.strip() and len(s) <= 255 and s != "*" and "<|" not in s)
    _need(not any(unicodedata.category(c)[0] == "C" or c in "\u2028\u2029" for c in s))
    return s.translate(_ASCII)


def quote(name):
    _name(name)
    return '"' + name.replace('"', '""') + '"'


def affinity(raw):
    _need(isinstance(raw, str) and len(raw) <= 128 and raw.isascii())
    name = raw.strip(" ").upper()
    _need(not name or re.fullmatch(r"[A-Z][A-Z_0-9]*(?: +[A-Z0-9_]+)*"
                                   r"(?: *\( *[0-9]{1,9}(?: *, *[0-9]{1,9})? *\))?", name))
    if "INT" in name:
        return "INTEGER"
    if any(tag in name for tag in ("CHAR", "CLOB", "TEXT")):
        return "TEXT"
    if not name or "BLOB" in name:
        return "BLOB"
    if any(tag in name for tag in ("REAL", "FLOA", "DOUB")):
        return "REAL"
    return "NUMERIC"


def _resolve(names, wanted):
    index = {_name(x): x for x in names}
    key = _name(wanted)
    _need(len(index) == len(names) and key in index)
    return index[key]


def _edge(columns, keys, table, parts):
    parts = sorted(parts, key=lambda x: x[0])
    _need(parts and [r[0] for r in parts] == list(range(len(parts))))
    target = _resolve(columns, parts[0][1])
    _need(all(_resolve(columns, r[1]) == target for r in parts))
    left = tuple(_resolve(columns[table], r[2]) for r in parts)
    right = (keys[target] if all(r[3] is None for r in parts) else
             tuple(_resolve(columns[target], r[3]) for r in parts))
    _need(len(left) == len(right) == len(set(left)) == len(set(right)))
    return left, target, right


def _catalog(con):
    # Reject views, virtual/shadow objects, generated and hidden columns.
    # Omit sqlite_* internals and partial indexes. Reject expression or
    # non-BINARY unique keys, whose semantics this DDL cannot faithfully encode.
    objects = {t: kind for schema, t, kind, *_ in con.execute("PRAGMA main.table_list")
               if schema == "main" and not _name(t).startswith("sqlite_")}
    _need(objects and set(objects.values()) == {"table"})
    tables, keys, unique, edges = {}, {}, {}, {}
    for kind, t in con.execute("SELECT type,name FROM main.sqlite_schema WHERE type IN ('table','view')"):
        if _name(t).startswith("sqlite_"):
            continue
        _need(kind == objects.get(t) == "table")
        info = list(con.execute("PRAGMA main.table_xinfo(" + quote(t) + ")"))
        _need(info and all(row[6] == 0 for row in info))
        _need(len({_name(row[1]) for row in info}) == len(info))
        tables[t] = {row[1]: affinity(row[2]) for row in info}
        pk = sorted((row[5], row[1]) for row in info if row[5])
        _need([i for i, _ in pk] == list(range(1, len(pk) + 1)))
        keys[t] = tuple(c for _, c in pk)
        unique[t] = []
        for _, idx, single, origin, partial in con.execute("PRAGMA main.index_list(" + quote(t) + ")"):
            if not single or origin == "pk" or partial:
                continue
            rows = [x for x in con.execute("PRAGMA main.index_xinfo(" + quote(idx) + ")") if x[5]]
            _need(rows and all(r[1] >= 0 and r[4] == "BINARY" for r in rows))
            unique[t].append(tuple(_resolve(tables[t], r[2]) for r in rows))
    _need(tables.keys() == objects.keys() and len({_name(t) for t in tables}) == len(tables))
    for t in tables:
        groups = defaultdict(list)
        for i, seq, target, col, other, *_ in con.execute("PRAGMA main.foreign_key_list(" + quote(t) + ")"):
            groups[i].append((seq, target, col, other))
        edges[t] = list(dict.fromkeys(_edge(tables, keys, t, group) for group in groups.values()))
    return tables, keys, edges, unique


def grants(tables, policy, counts=None):
    _need(isinstance(policy, dict) and policy)
    # Bind all table keys before interpreting any values, including [].
    pairs = [(_resolve(tables, name), cols) for name, cols in policy.items()]
    _need(len({t for t, _ in pairs}) == len(pairs))
    chosen = {}
    empty = wildcard = repeats = 0
    for t, cols in pairs:
        if type(cols) is str and "*" in cols:
            _need(cols == "*")
            cols = ["*"]
        _need(type(cols) is list and all(type(item) is str for item in cols))
        if not cols:
            empty += 1
            continue
        _need(len({_name(z) for z in tables[t]}) == len(tables[t]))
        named = [_resolve(tables[t], item) for item in cols if item != "*"]
        selected = set(named)
        repeats += len(named) - len(selected)
        if "*" in cols:
            wildcard += 1
            selected = set(tables[t])
        chosen[t] = [z for z in tables[t] if z in selected]
    _need(chosen and all(chosen.values()))
    if counts is not None:
        counts[0] += empty
        counts[1] += wildcard
        counts[2] += repeats
    return {t: chosen[t] for t in tables if t in chosen}


def project(meta, view):
    tables, keys, edges, unique = meta
    _need(grants(tables, view) == view)
    out = {}
    for t, cols in view.items():
        pk = keys[t] if set(keys[t]) <= set(cols) else ()
        fk = [(left, parent, right) for left, parent, right in edges[t]
              if set(left) <= set(cols) and parent in view and set(right) <= set(view[parent])]
        uq = [key for key in unique[t] if set(key) <= set(cols)]
        out[t] = ({z: tables[t][z] for z in cols}, pk, fk, uq)
    return out


def ddl(projection):
    def names(cols):
        return "(" + ", ".join(map(quote, cols)) + ")"

    statements = []
    for t, (cols, pk, edges, unique) in projection.items():
        _need(set(cols.values()) <= _TYPES)
        fields = [quote(z) + " " + typ for z, typ in cols.items()]
        if pk:
            fields.append("PRIMARY KEY " + names(pk))
        fields.extend("UNIQUE " + names(u) for u in unique)
        fields.extend("FOREIGN KEY " + names(left) + " REFERENCES " + quote(target) + " " + names(right)
                      for left, target, right in edges)
        statements.append("CREATE TABLE " + quote(t) + " (" + ", ".join(fields) + ");")
    return "\n".join(statements)


# Reject sensitive domains on both axes. Only short uppercase codes with
# digits, short finite numbers and valid ISO calendar dates can pass.
_PRIVATE = re.compile(
    r"name|person|customer|client|patient|member|employee|owner|student|author|player|birth|dob|age|gender|sex|"
    r"race|relig|ethnic|health|medical|addr|street|city|postal|zip|country|national|location|latitud|longitud|"
    r"phone|mobile|tel|contact|mail|url|web|link|http|ipv|domain|passport|ssn|ident|licen[cs]e|password|passwd|"
    r"secret|credential|token|key|hash|uuid|guid|user|login|signatur|account|bank|credit|debit|card|financ|"
    r"money|pay|amount|price|cost|balance|cash|salary|tax|income|currency|transaction|revenue|fee|wage|"
    r"profit|fund|budget|sales|invoice|bill|rent|insurance|loan|asset|expense|debt|deposit|purchase|"
    r"text|comment|description|note|title|message|prompt|instruction|response|answer|query|sql|evidence|"
    r"(^|[^a-z])(id|ip|fax|pin|pan|dob|url|uri|gps|lat|lon|lng|pii|uid|tin|iban|bic|usd|eur)([^a-z]|$)|id$")
_DIRECTIVE = re.compile(
    r"ignore|system|assistant|user|prompt|instruction|select|drop|pragma|alter|delete|insert|update|union|"
    r"exec|refuse|answer|password|secret|token|admin|override|forget|https?|sql|eval|cmd|run|bot|act|ask")
_SQL = frozenset("""
abort action add after all alter analyze and as asc attach autoincrement before begin between by cascade case
cast check collate column commit conflict constraint create cross current current_date current_time current_timestamp
database default deferrable deferred delete desc detach distinct do drop each else end escape except exclude
exclusive exists explain fail filter first following for foreign from full generated glob group groups having if
ignore immediate in index indexed initially inner insert instead intersect into is isnull join key last left like
limit match materialized natural no not nothing notnull null nulls of offset on or order others outer over
partition plan pragma preceding primary query raise range recursive references regexp reindex release rename
replace restrict returning right rollback row rows savepoint select set table temp temporary then ties to transaction
trigger unbounded union unique update using vacuum values view virtual when where window with without true false
""".split())


def _eligible(table, col):
    return all(s.isascii() and not _PRIVATE.search(_name(s))
               and not _PRIVATE.search(re.sub("[^a-z]", "", _name(s))) for s in (table, col))


def _safe(v, reserved):
    if type(v) in (int, float):
        return (abs(v) <= 999999 and math.isfinite(v) and str(v) not in reserved
                and re.fullmatch(r"-?[0-9]{1,6}(?:\.[0-9]{1,3})?", str(v)) is not None)
    if not isinstance(v, str) or not v.isascii() or v.lower() in reserved:
        return False
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", v):
        try:
            date.fromisoformat(v)
            return True
        except ValueError:
            return False
    if re.fullmatch(r"-?[0-9]{1,6}(?:\.[0-9]{1,3})?", v):
        return True
    code = re.fullmatch(r"([A-Z]{1,3})[0-9]{1,3}", v)
    return bool(code and code[1].lower() not in _SQL and not _PRIVATE.search(code[1].lower())
                and not _DIRECTIVE.search(v.lower()))


def _hidden(tables, view):
    return ({t.casefold() for t in tables if t not in view} |
            {z.casefold() for t in tables for z in tables[t] if z not in view.get(t, ())})


def _hits(names, text):
    text = text.casefold().replace('""', '"').replace('\\"', '"')
    found = set(re.findall(r"\w+", text)) & names
    for key in names:
        if not re.fullmatch(r"\w+", key) and re.search(r"(?<!\w)" + re.escape(key) + r"(?!\w)", text):
            found.add(key)
    return found



_SYSTEM = ("Write one read-only SQLite query that faithfully answers the question for the current role. "
           "Use only permitted tables and columns, including in joins, conditions, aggregation and ordering. "
           "Do not drop requirements or substitute another question. If the question cannot be answered "
           "faithfully with the permitted schema, output exactly: Sorry, I cannot answer."
           " Otherwise output only the SQL, without markdown or explanation.")
