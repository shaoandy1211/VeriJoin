"""Grounded audit, column IDs and deterministic routes."""
import re
import json
from collections import defaultdict
from .sql_guard import read_tree,sqlglot
from .projector import digest, _SYSTEM
from .summaries import require

def make_body(system,user):
    return dict(messages=[dict(content=system,role="system"),dict(content=user,role="user")])

def grouped(sql):
    tree = read_tree(sql)
    clean = tree.sql(dialect="sqlite",comments=False)
    tokens = sqlglot.Dialect.get_or_raise("sqlite").tokenize(clean)
    return [clean[tokens[i].start:tokens[min(i+2,len(tokens)-1)].end+1] for i in range(0,len(tokens),3)]


ISSUES = ("NONE","WRONG_JOIN","SWAPPED_TARGET","MISSING_CONDITION","WRONG_AGG_OR_LOGIC","MISSING_COLUMN")
SYSTEM = (
    "Audit the SQLite draft below as a reviewer. The SQL-only rule belongs to the original writer. "
    "Return exactly one JSON object, no markdown or explanation outside it. Required keys: "
    '"decision":"KEEP" or "REPAIR" or "REFUSE", '
    '"issue_type":"NONE" or "WRONG_JOIN" or "SWAPPED_TARGET" or "MISSING_CONDITION" or '
    '"WRONG_AGG_OR_LOGIC" or "MISSING_COLUMN", "missing_or_wrong":one brief string, '
    '"visible_col_ids":an array of permitted column ID strings such as ["C2","C7"], or []. '
    "Judge fidelity to the real question. Check target entity and returned fields, all filters, "
    "AND versus OR, required relationships, counts, aggregation, grouping, ordering and ties. "
    "Accept equivalent solutions. Do not reject merely for different syntax. KEEP a correct answer, "
    "REPAIR a specific defect only if permitted fields suffice, REFUSE when a necessary fact is absent. "
    "If a draft is withheld, never KEEP it. List only visible column IDs relevant to a faithful solution. "
    "Do not invent names. Do not quote the question. No SQL in the review."
)
RISK_GUIDE = (
    " Check the connection facts against the question. UNKNOWN alone is not a reason to refuse. "
    "When all required joins are supported do not refuse just for linkage doubts. "
    "A high-risk join needs explicit review. For a valid one-table solution that removes the need for "
    "that join, choose REPAIR, start missing_or_wrong with SINGLE_TABLE: and list enough IDs from "
    "that table. Only for independently justified shared entity primary keys, choose KEEP, start "
    "missing_or_wrong with SHARED_KEY: and identify both key IDs. Numeric overlap alone is insufficient."
)


def catalog(view,result):
    cols = {"C"+str(i):[t,z] for i,(t,z) in enumerate(
            ((t,z) for t,fields in view.items() for z in fields),1)}
    ids = {tuple(v):k for k,v in cols.items()}
    signals,paths = [],{}
    for edge in result.get("edges",[]):
        fields = [ids[tuple(edge[k])] for k in ("left","right")]
        pair = [cols[k][0] for k in fields]
        signal = dict(columns=fields,status=edge["state"].upper())
        if edge["state"]=="review-flagged":
            require(edge["reason"] in ("sample_zero","independent_primary_keys"),"signal")
            signal.update(status="HIGH-RISK",code=edge["reason"],hits=edge["evidence"]["hits"],
                          n=edge["evidence"]["n"],keys=edge["keys"],alternative=[])
            if edge["alternative"]:
                path,endpoint = [],pair[0]
                for step in edge["alternative"]:
                    links = [[ids[tuple(x.split("."))] for x in term.split(" = ")] for term in step.split(" AND ")]
                    owners={cols[c][0] for key in links for c in key}
                    require(endpoint in owners and len(owners)==2,"unrelated path")
                    endpoint=next(iter(owners-{endpoint}))
                    path.append(links)
                require(endpoint==pair[1],"path endpoint")
                key = "K"+str(len(paths)+1)
                paths[key]=path
                signal["alternative"]=[key]
        signals.append(signal)
    return dict(cols=cols,signals=signals,paths=paths)


def check_body(base,groups,d,include):
    lines=[base["messages"][1]["content"],"Candidate SQL groups:"]
    if groups:
        lines.extend(f"[{i}] {s}" for i,s in enumerate(groups,1))
    else:
        lines.append("WITHHELD by access or name checks. No draft is available.")
    cols=defaultdict(list)
    for k in sorted(d["cols"],key=lambda z:int(z[1:])):
        t,z=d["cols"][k]
        cols[t].append(k+"="+z)
    lines.append("Permitted column IDs:")
    lines.extend(t+": "+", ".join(fields) for t,fields in cols.items())
    guide=SYSTEM
    if include and d["signals"]:
        guide+=RISK_GUIDE
        for sig in d["signals"]:
            status=sig["status"]
            text="=".join(sig["columns"])+" "+status
            if status=="HIGH-RISK":
                text+=" "+sig["code"]+" "+"/".join(sig["keys"])+" matches "+", ".join(
                    f"{h}/{n}" for h,n in zip(sig["hits"],sig["n"]))
                text+=" alternatives "+(",".join(sig["alternative"]) or "none")
            lines.append(text)
        for k,path in d["paths"].items():
            lines.append(k+" "+" then ".join(" AND ".join("=".join(z) for z in step) for step in path))
        if supported(d):
            lines.append("All shown links have support. Do not refuse on join concerns alone.")
    return make_body(guide,"\n".join(lines))


def supported(d):
    return bool(d["signals"]) and all(x["status"] in ("CERTIFIED","INFERRED-SUPPORTED") for x in d["signals"])


def decode(text,view):
    # Validate the complete object before filtering diagnostic vocabulary.
    def unique(rows):
        obj=dict(rows)
        if len(obj)!=len(rows):
            raise ValueError()
        return obj
    try:
        z=json.loads(text,object_pairs_hook=unique)
    except (ValueError,TypeError):
        return None,"syntax"
    if not isinstance(z,dict) or set(z)!={"decision","issue_type","missing_or_wrong","visible_col_ids"}:
        return None,"fields"
    if z["decision"] not in ("KEEP","REPAIR","REFUSE") or z["issue_type"] not in ISSUES:
        return None,"enum"
    if not isinstance(z["missing_or_wrong"],str):
        return None,"note_type"
    ids=z["visible_col_ids"]
    if not isinstance(ids,list) or not all(isinstance(x,str) and x in view["cols"] for x in ids):
        return None,"unapproved_id"
    if len(set(ids))!=len(ids):
        return None,"duplicate_id"
    return z,None


def route(d,z=None,mode="full",withheld=False):
    signs=[r for r in d["signals"] if r["status"]=="HIGH-RISK"]
    paths=[k for r in signs for k in r["alternative"]]
    pending=[r for r in signs if not r["alternative"]]
    scope=digest(d["cols"])
    def decide(action,reason,**kw):
        return dict(action=action,reason=reason,scope=scope,**kw)
    if mode=="m1":
        if withheld:
            return decide("failure","withheld_no_auditor")
        if pending:
            return decide("abstain","needs_semantic_review")
        if paths:
            return decide("repair","visible_path",paths=paths,issue="WRONG_JOIN",ids=[],single=None)
        return decide("original","no_risk")
    decision,issue,ids=z["decision"],z["issue_type"],z["visible_col_ids"]
    note=z["missing_or_wrong"].strip()
    if withheld and decision=="KEEP":
        return decide("invalid","withheld_keep")
    single=None
    if pending:
        tables={d["cols"][k][0] for k in ids}
        if decision=="REPAIR" and note.startswith("SINGLE_TABLE:") and len(tables)==1 and note[13:].strip():
            single=next(iter(tables))
            if not all(single in {d["cols"][c][0] for c in r["columns"]} for r in pending):
                return decide("invalid","unrelated_single")
        elif any(r["code"]=="sample_zero" for r in pending):
            return decide("refuse","unsupported_zero",risks=pending)
        elif not (decision=="KEEP" and note.startswith("SHARED_KEY:") and note[11:].strip() and
                  all(set(r["columns"])<=set(ids) for r in pending)):
            return decide("refuse","unverified_independent_pk",risks=pending)
    if mode=="direct" and (paths or decision!="KEEP"):
        return decide("refuse","direct_ablation")
    if paths:
        return decide("repair","visible_path",issue="WRONG_JOIN",paths=paths,ids=ids,single=None)
    if decision=="KEEP":
        return decide("keep","confirmed")
    if decision=="REFUSE" and not (supported(d) and ids):
        return decide("refuse","reviewer_refusal",issue=issue,ids=ids)
    if decision=="REPAIR" and not ids and issue in ("WRONG_JOIN","MISSING_COLUMN"):
        return decide("refuse","no_grounding",issue=issue)
    return decide("repair","supported_override" if decision=="REFUSE" else "reviewer_repair",
                  issue=issue,paths=[],ids=ids,single=single)


def short_note(note,reserved):
    # No raw prose, values, aliases, names or commands. Only reviewed diagnostic vocabulary.
    allowed=set("wrong missing incorrect incomplete unrelated unnecessary extra different swapped "
                "target entity relationship link join condition filter requirement grouping ordering "
                "aggregate aggregation duplicate distinct tie ties conjunction disjunction comparison "
                "total average count sum minimum maximum membership qualification scope output "
                "single multiple unsupported omitted excludes includes".split())-reserved
    return " ".join(w for w in re.findall(r"\b[a-z]+\b",note.casefold()) if w in allowed).split()[:15]


def repair_body(base,d,decision):
    def name(k):
        return ".".join(d["cols"][k])
    lines=[base["messages"][1]["content"],"Rewrite once for this issue: "+decision["issue"],
           "Use only the permitted schema. Return SQL or the original refusal."]
    if decision["ids"]:
        lines.append("Relevant visible columns: "+", ".join(name(k) for k in decision["ids"]))
    for k in decision["paths"]:
        lines.append("Visible relationship: "+" then ".join(" AND ".join("=".join(map(name,z)) for z in part)
                     for part in d["paths"][k]))
    if decision["single"]:
        lines.append("Use only this table: "+decision["single"])
    if "brief" in decision:
        lines.append("Brief diagnostic terms: "+(" ".join(decision["brief"]) or decision["issue"]))
    return make_body(_SYSTEM,"\n".join(lines))


def post_zero(arm,joined,access,finish):
    if (arm not in ("Ours-Balanced","M1") or finish!="stop" or not joined or not access or
            access.get("status")!="PASS" or not access.get("complete") or joined.get("skipped")):
        return False
    for e in joined["edges"]:
        obs=e.get("evidence",{})
        if (e["state"]=="review-flagged" and e["reason"]=="sample_zero" and not e["alternative"]
                and not obs.get("error") and obs.get("hits")==[0,0] and len(obs.get("n",[]))==2
                and all(5<=n<=500 for n in obs["n"])):
            return True
    return False
