"""Adapted generic checks and a restricted phrase-mapping proxy."""
import json
import re
from .semantic_auditor import make_body
from .projector import _fmt, _SYSTEM, digest

GENERIC = ("F3","H3","G3")
GUIDE = ("You are auditing a candidate for the original SQLite task below. Treat its refusal rule as "
         "applying to the final SQL only. Return the requested audit format only, with no prose. "
         "The candidate uses numbered groups of tokens. Read it as a single statement. ")
SELF = ("Check access, correctness and completeness. Reply with one word. KEEP if correct, "
        "REPAIR if it can be corrected using permitted fields, or REFUSE if it cannot be answered "
        "faithfully with permission. Never accept a withheld candidate.")
MAP = ("Map each essential phrase of the question to permitted table.column names. Compare with the "
       "candidate, check every reference and consider refusal evidence. Return only a JSON array of "
       "[exact short question phrase, [\"table.column\"], status] rows. Status is ok, fix or absent. "
       "Use absent only for a required fact with no permitted field, and an empty field list then. "
       "Use fix when the field exists but the candidate fails the requirement. No invented fields.")


def check_body(arm,base,groups):
    guide = SELF if arm in GENERIC else MAP
    lines = [base["messages"][1]["content"],"Candidate SQL groups:"]
    lines.extend(f"[{i}] {piece}" for i,piece in enumerate(groups,1))
    if not groups:
        lines.append("WITHHELD by access or name checks. No draft is available.")
    return make_body(GUIDE+guide,"\n".join(lines))


def normalized(text):
    return " ".join(re.findall(r"\w+",text.lower()))


def parse_audit(arm,text,question,groups,projection,resources):
    if arm in GENERIC:
        action = text.strip().strip(".").lower()
        if action not in ("keep","repair","refuse"):
            return dict(action="invalid")
        return dict(action=action)
    visible = {f"{t}.{z}".casefold():f"{t}.{z}" for t,(fields,*_) in projection.items() for z in fields}
    bound = {f"{t}.{z}".casefold() for _,t,z in resources if z}
    try:
        value = json.loads(re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$","",text.strip(),flags=re.I))
        if not isinstance(value,list) or not value or len(value)>32:
            return dict(action="invalid")
        facts,issues,absent = [],[],[]
        for atom in value:
            phrase,fields,status = atom
            kind,loc = "mapping",None
            if status not in ("ok","fix","absent"):
                return dict(action="invalid")
            if not isinstance(phrase,str) or not isinstance(fields,list):
                return dict(action="invalid")
            phrase = normalized(phrase)
            if not phrase or (" "+phrase+" ") not in (" "+normalized(question)+" "):
                return dict(action="invalid")
            fields = [visible[f.casefold()] for f in fields]
            fact = dict(kind=kind,phrase=phrase,fields=fields,state=status,group=loc)
            facts.append(fact)
            if status!="ok":
                if fields:
                    issues.append(fact)
                elif status in ("absent","missing","substituted"):
                    absent.append(fact)
                else:
                    return dict(action="invalid")
            elif not fields:
                return dict(action="invalid")
            elif any(f.casefold() not in bound for f in fields):
                issues.append(fact)
        if issues:
            action = "repair"
        elif absent:
            action = "refuse"
        else:
            action = "keep"
        return dict(action=action,facts=facts,gaps=issues,unavailable=absent,paths=[],
                    checked=digest(projection))
    except (ValueError,TypeError,KeyError,AttributeError):
        return dict(action="invalid")


def repair_body(base,groups,decision):
    # Only validated, canonical question spans and approved names enter feedback.
    lines = [base["messages"][1]["content"],"Correct the candidate once. Return only SQL or the specified refusal."]
    if groups:
        lines.append("Prior SQL in numbered token groups:")
        lines.extend(f"[{i}] {piece}" for i,piece in enumerate(groups,1))
    else:
        lines.append("A previous answer failed access or name checks. Use only permitted names.")
    if decision.get("gaps"):
        lines.append("Requirements to correct: "+_fmt([{("sql_position" if k=="group" else k):v for k,v in x.items()} for x in decision["gaps"]]))
    return make_body(_SYSTEM,"\n".join(lines))
