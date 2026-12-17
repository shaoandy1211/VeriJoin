"""Transform locally supplied RBAC column-level releases without persisting pairs."""
import json
import re
from .projector import digest as h, _unique
from .summaries import require


def cohort(raw, db, corpus):
    best = {}
    for r in raw:
        if db != r["db_id"]:
            continue
        meta = r["metadata"]
        reference = r.get("gold_sql") or meta.get("gold_sql") or r.get("output", "")
        if "join" not in re.findall(r"\w+", reference.lower()):
            continue
        needed = sum(len(v) for v in meta["missing_columns"].values())
        if "permission" in meta:
            require(meta["permission"] == ("denied" if needed else "allowed"))
        if "allowed" in r:
            require(r["allowed"] is (not needed))
        require("permission" in meta or "allowed" in r)
        identity = h([corpus, db, meta.get("question_id", r.get("question_id")), r["input"], reference])
        data = best.setdefault(identity, [{}, reference])
        n = int(needed > 0)
        key = (needed, h([20261215, "role", h(r)]), h(r))
        if n not in data[0] or data[0][n][0] > key:
            data[0][n] = (key, r)
    for identity in sorted(best, key=lambda v: h([20261215, "order", v])):
        selected, ref = best[identity]
        if len(selected) == 2:
            yield identity, ref, selected[0][1], selected[1][1], int(selected[1][0][0] == 1)


def convert(records,corpus,db,database,pin):
    require(corpus in ("spider","bird"))
    for _,ref,allow,deny,_ in cohort(records,db,corpus):
        context = [r["metadata"].get("evidence") or "" for r in (allow,deny)]
        require(context[0]==context[1])
        def role(r):
            return dict(role=r["role"],policy=r["policy"])
        yield dict(database=database,sha256=pin,question=allow["input"],context=context[0],
                   allow=role(allow),deny=role(deny),reference=ref)


def stream_pairs(source,benchmark,local_file):
    with source.open(encoding="utf8") as stream:
        for line in stream:
            row = json.loads(line,object_pairs_hook=_unique)
            if not benchmark:
                yield row
                continue
            require(set(row)=={"corpus","records","database","sha256"})
            name = local_file(source.parent,row["database"]).stem
            records = json.loads(local_file(source.parent,row["records"]).read_bytes(),object_pairs_hook=_unique)
            require(isinstance(records,list))
            pairs = convert(records,row["corpus"],name,row["database"],row["sha256"])
            first = next(pairs,None)
            require(first is not None)
            yield first
            yield from pairs

