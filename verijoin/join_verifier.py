"""Authorized, deterministic join diagnostics. No model use or SQL rewriting."""
from collections import defaultdict, deque
import sqlite3
from time import perf_counter
from copy import deepcopy
from .projector import quote, digest
from . import sql_guard as p

SAMPLE = 500
SCAN = 2048
SUPPORT = .95
MIN_N = 5
EDGE_MS = 300
TOTAL_MS = 1200
MAX_EDGES = 8
E = p.exp


def resolve(scope, col, depth=0):
    if depth > 12 or not isinstance(col,E.Column) or not col.table:
        return None
    while scope is not None and col.table not in scope.sources:
        scope = scope.parent
    if scope is None:
        return None
    src = scope.sources[col.table]
    if isinstance(src,E.Table):
        return src.name,col.name
    if not isinstance(src.expression,E.Select):
        return None
    targets = [x.unalias() for x in src.expression.selects if x.alias_or_name==col.name]
    return resolve(src,targets[0],depth+1) if len(targets)==1 else None


def extract(sql,projection):
    # Resolve only against the role view. Unsupported expressions yield explicit abstentions.
    tables = {t.lower():{z.lower():(t,z) for z in cols} for t,(cols,*_) in projection.items()}
    schema = {t:{z:"UNKNOWN" for z in cols} for t,cols in tables.items()}
    try:
        tree = p.qualify(p.read_tree(sql),dialect="sqlite",schema=schema,infer_schema=False,
                         validate_qualify_columns=True,quote_identifiers=False,identify=False)
        scopes = list(p.traverse_scope(tree))
    except Exception:
        return [],["unresolved"]
    groups = defaultdict(list)
    skips = []
    def base(scope,x):
        src = resolve(scope,x)
        return tables.get(src[0],{}).get(src[1]) if src else None
    for i,s in enumerate(scopes):
        for n in s.find_all(E.EQ,E.In,E.NEQ,E.GT,E.GTE,E.LT,E.LTE,E.Between):
            u,v = n.this,n.expression
            other = s
            kind = "eq"
            if isinstance(n,E.In) and n.args.get("query"):
                sub = n.args["query"].this
                other = next((x for x in scopes if x.expression is sub),None)
                if other is None or not isinstance(sub,E.Select) or len(sub.selects)!=1:
                    skips.append("in_expression")
                    continue
                v = sub.selects[0].unalias()
                kind = "in"
            elif not isinstance(n,E.EQ):
                if len({x.table for x in n.find_all(E.Column)})>1:
                    skips.append("non_equijoin")
                continue
            if not isinstance(u,E.Column) or not isinstance(v,E.Column):
                if len({x.table for x in n.find_all(E.Column)})>1 or kind=="in":
                    skips.append("derived_expression")
                continue
            if u.table==v.table and other is s:
                continue
            a,c = base(s,u),base(other,v)
            if not a or not c:
                skips.append("lineage")
                continue
            parent = n.parent
            while isinstance(parent,(E.And,E.Paren)):
                parent = parent.parent
            if not isinstance(parent,(E.Join,E.Where,E.Having)):
                skips.append("non_conjunctive")
                continue
            group = (i,id(parent),kind,tuple(sorted((u.table,v.table))))
            groups[group].append((a,c,kind))
    return list(groups.values()),skips


def declared(group,projection):
    pairs = {(a,b) for a,b,_ in group}
    pairs |= {(b,a) for a,b,_ in group}
    out = set()
    for t,(_,_,fks,_) in projection.items():
        for left,parent,right in fks:
            edge = {((t,x),(parent,y)) for x,y in zip(left,right)}
            if edge <= pairs:
                out.update(edge)
                out.update((b,a) for a,b in edge)
    return out


def path(projection,first,last):
    if first==last:
        return []
    graph = defaultdict(list)
    for t,(_,_,fks,_) in projection.items():
        for left,target,right in fks:
            link = [((t,a),(target,b)) for a,b in zip(left,right)]
            graph[t].append((target,link))
            graph[target].append((t,link))
    q,seen = deque([(first,[])]),{first}
    while q:
        node,links = q.popleft()
        for nxt,link in graph[node]:
            if nxt==last:
                return links+[link]
            if nxt not in seen:
                seen.add(nxt)
                q.append((nxt,links+[link]))
    return []


def key_kind(projection,endpoint):
    t,z = endpoint
    _,pk,_,unique = projection[t]
    if pk==(z,):
        return "pk"
    if (z,) in unique:
        return "unique"
    if z in pk or any(z in u for u in unique):
        return "component"
    return "none"


def decide(kinds,obs):
    if obs.get("error"):
        return "unknown",obs["error"]
    x,y = obs["n"]
    if min(x,y)==0:
        return "unknown","empty"
    if min(x,y)<MIN_N:
        return "unknown","small_sample"
    if kinds==["pk","pk"]:
        if obs["different_extrema"] or any(obs["orphans"]):
            return "suspicious","independent_primary_keys"
        return "unknown","possible_extension"
    if not any(obs["hits"]):
        if all(obs["complete"]) and "component" not in kinds:
            return "suspicious","exhaustive_disjoint"
        return "unknown","sample_zero"
    if "component" in kinds or all(k in ("pk","unique") for k in kinds):
        return "unknown","partial_or_one_to_one"
    if max(obs["fractions"])>=SUPPORT:
        return "inferred-supported","observed_direction"
    return "unknown","weak_overlap"


def sample_cte(name,endpoint):
    table,col = map(quote,endpoint)
    return (f"{name}0 AS (SELECT {col} AS v FROM {table} NOT INDEXED LIMIT {SCAN+1}), "
            f"{name} AS (SELECT DISTINCT v FROM {name}0 WHERE v IS NOT NULL LIMIT {SAMPLE+1})")


def measure(conn,a,b,kinds,deadline,rowid_keys=()):
    # Each sample retains its original SQLite column affinity and collation. Keep
    # the SQL left operand on the left even when measuring reverse containment.
    guards = {a,b}
    seen = set()
    def guard(action,table,col,db,trigger):
        if action==sqlite3.SQLITE_READ:
            if db=="main" and (table,col) in guards:
                if (table,col) in rowid_keys:
                    seen.add(table)
            elif not (db is None and col=="" and table in seen):
                return sqlite3.SQLITE_DENY
        if action==sqlite3.SQLITE_FUNCTION and col.lower() not in {"count","max","min"}:
            return sqlite3.SQLITE_DENY
        return p.authorize(action,table,col,db,trigger)
    def statement(q):
        if perf_counter()>=deadline:
            raise TimeoutError()
        # INTEGER PRIMARY KEY aliases rowid. SQLite also asks for a table read
        # with no origin database or column after the explicit key read.
        seen.clear()
        return conn.execute(q)
    def fetch(q):
        return statement(q).fetchone()
    conn.set_authorizer(guard)
    conn.set_progress_handler(lambda:int(perf_counter()>=deadline),500)
    try:
        prefix = "WITH "+sample_cte("x",a)+", "+sample_cte("y",b)
        q = (prefix+", sx AS (SELECT v FROM x LIMIT 500), sy AS (SELECT v FROM y LIMIT 500) "
             "SELECT (SELECT count(v) FROM x0),(SELECT count(v) FROM y0),"
             "(SELECT count(v IS NULL) FROM x0),(SELECT count(v IS NULL) FROM y0),"
             "(SELECT count(v) FROM x),(SELECT count(v) FROM y),"
             "count(DISTINCT sx.v), count(DISTINCT sy.v) FROM sx JOIN sy ON sx.v=sy.v")
        nx,ny,rx,ry,dx,dy,hx,hy = fetch(q)
        n = [min(dx,SAMPLE),min(dy,SAMPLE)]
        complete = [rx<=SCAN and dx<=SAMPLE,ry<=SCAN and dy<=SAMPLE]
        hits = [hx,hy]
        methods = ["bounded","bounded"]
        ends = [a,b]
        for i in range(2):
            if kinds[1-i] not in ("pk","unique") or complete[1-i]:
                continue
            t,z = map(quote,ends[1-i])
            condition = f"s.v=d.{z}" if i==0 else f"d.{z}=s.v"
            q = ("WITH "+sample_cte("x",ends[i])+f" SELECT count(s.v) FROM (SELECT v FROM x LIMIT {SAMPLE}) s "
                 f"WHERE EXISTS (SELECT 1 FROM {t} d WHERE {condition})")
            if not any("SEARCH d" in r[3] for r in statement("EXPLAIN QUERY PLAN "+q)):
                continue
            hits[i] = fetch(q)[0]
            methods[i] = "indexed_target"
        different = False
        if kinds==["pk","pk"] and min(n)>=MIN_N:
            for order in ("ASC","DESC"):
                ends_sql = [f"(SELECT {quote(z)} AS v FROM {quote(t)} WHERE {quote(z)} IS NOT NULL "
                            f"ORDER BY {quote(z)} {order} LIMIT 1)" for t,z in (a,b)]
                if not fetch(f"SELECT l.v=r.v FROM {ends_sql[0]} l CROSS JOIN {ends_sql[1]} r")[0]:
                    different = True
        if perf_counter()>=deadline:
            raise TimeoutError()
        return dict(n=n,non_null_scanned=[nx,ny],rows=[rx,ry],hits=hits,complete=complete,
                    fractions=[h/d if d else 0 for h,d in zip(hits,n)],methods=methods,
                    different_extrema=different,orphans=[hits[i]<n[i] and
                    (complete[1-i] or methods[i]=="indexed_target") for i in range(2)])
    except (TimeoutError,sqlite3.OperationalError) as exc:
        if isinstance(exc,TimeoutError) or "interrupt" in str(exc):
            return {"error":"timeout"}
        raise
    finally:
        conn.set_progress_handler(None,0)
        conn.set_authorizer(lambda *_:sqlite3.SQLITE_DENY)


class Verifier:
    def __init__(self,conn,projection,db_hash,role,policy):
        self.conn = conn
        self.projection = deepcopy(projection)
        self.signature = digest([db_hash,role,policy,projection])
        self.cache = {}

    def check(self,sql,probe=True,total_ms=TOTAL_MS):
        start = perf_counter()
        deadline = start+total_ms/1000
        groups,skips = extract(sql,self.projection)
        records = []
        for group in groups:
            certified = declared(group,self.projection)
            for a,b,kind in group:
                begin = perf_counter()
                kinds = [key_kind(self.projection,x) for x in (a,b)]
                obs,hit = {},False
                cache_key = digest([self.signature,a,b,kind])
                if (a,b) in certified:
                    state,reason = "certified","declared_fk"
                elif a[0]==b[0]:
                    state,reason = "unknown","self_join"
                elif not probe or self.conn is None:
                    state,reason = "unknown","no_probe"
                elif begin>=deadline or len(records)>=MAX_EDGES:
                    state,reason = "unknown","budget"
                else:
                    hit = cache_key in self.cache
                    if hit:
                        obs = self.cache[cache_key]
                    else:
                        keys = {(t,z) for t,z in (a,b) if self.projection[t][1]==(z,)
                                and self.projection[t][0][z]=="INTEGER"}
                        obs = measure(self.conn,a,b,kinds,min(deadline,begin+EDGE_MS/1000),keys)
                        if not obs.get("error"):
                            self.cache[cache_key] = obs
                    state,reason = decide(kinds,obs)
                records.append(dict(left=a,right=b,kind=kind,keys=kinds,state=state,reason=reason,
                    evidence=obs,hit=hit,cache_key=cache_key,ms=1000*(perf_counter()-begin),
                    alternative=path(self.projection,a[0],b[0]) if state=="suspicious" else []))
        return dict(edges=records,skipped=skips,elapsed_ms=1000*(perf_counter()-start))


def review(edge, full=False):
    e = deepcopy(edge)
    o = e["evidence"]
    e["prior"] = e["state"]
    if not o:
        return e
    if o.get("error") or min(o["n"])<MIN_N:
        e.update(state="unknown",reason=o.get("error","small_sample"))
        return e
    unique = [k in ("pk","unique") or (o["complete"][i] and o["n"][i]==o["non_null_scanned"][i])
              for i,k in enumerate(e["keys"])]
    e["target_unique"] = unique
    if e["reason"]=="independent_primary_keys":
        e["state"] = "review-flagged"
    elif not any(o["hits"]):
        if full and min(o["n"])<SAMPLE:
            e.update(state="unknown",reason="sensitivity_short")
        else:
            e.update(state="review-flagged",reason="sample_zero")
    elif e["state"]=="inferred-supported" and not any(
            f>=SUPPORT and unique[1-i] for i,f in enumerate(o["fractions"])):
        e.update(state="unknown",reason="target_not_verified")
    return e


def reduce_result(result,view,full=False):
    start = perf_counter()
    edges = [review(e,full) for e in result["edges"]]
    for e in edges:
        if e["state"]=="review-flagged":
            e["alternative"] = path(view,e["left"][0],e["right"][0])
    return dict(result,edges=edges,elapsed_ms=result["elapsed_ms"]+1000*(perf_counter()-start),
                hard_refusal=False)


def cards(result):
    return [dict(left=x["left"],right=x["right"],reason=x["reason"],keys=x["keys"],
                 hits=x["evidence"]["hits"],n=x["evidence"]["n"],alternative=x["alternative"])
            for x in result["edges"] if x["state"]=="review-flagged"]
