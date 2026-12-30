"""Read-only explorer for the active, server-owned column grants."""
from contextlib import closing
from pathlib import Path

from . import projector as p, sql_guard as gate
from .pipeline import _execute


def explore(database, grants, table=None):
    """Return only visible table counts or up to three projected sample rows."""
    if not grants:
        if table is not None:
            raise p.Rejected()
        return []
    with closing(p._connect(Path(database).resolve())) as con:
        schema = p._catalog(con)[0]
        view = p.grants(schema, grants)
        hidden = p._hidden(schema, view) - {name.casefold() for t in view for name in (t, *view[t])}

        def select(t, expression, limit=""):
            sql = f"SELECT {expression} FROM {p.quote(t)}{limit}"
            scoped = {t: view[t]}
            if gate.bind(con, sql, scoped, hidden) is None:
                raise p.Rejected()
            result = _execute(con, sql, scoped, hidden)
            if result["status"] != "executed":
                raise p.Rejected()
            return result["rows"]

        if table is not None:
            if table not in view:
                raise p.Rejected()
            names = view[table]
            rows = select(table, ", ".join(map(p.quote, names)), " LIMIT 3")
            return {"columns": names, "rows": rows}
        result = []
        for t, names in view.items():
            try:
                count = select(t, "COUNT(1)")[0][0]
            except p.Rejected:
                count = None
            result.append({"name": t, "columns": names, "count": count})
        return result
