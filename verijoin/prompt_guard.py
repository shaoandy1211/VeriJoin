"""Rebuild the exact source regions separately from message generation."""
import json
import re
from . import semantic_auditor as sem, projector as a, join_verifier as joins, baselines
from .summaries import require as need
BASES = baselines.GENERIC + ("CoEvo-Restricted",)

# Fixed template, role, schema, examples, question, public hint, authorized
# catalog, eligible SQL group, visible risk/path, constrained feedback, ordinal.
FIX,ROLE,DDL,SAMPLES,Q,HINT,CAT,SQL,RISK,FEEDBACK,INDEX=range(1,12)

def directory(x,meta,view):
    projection=a.project(meta,view)
    controls=x["catalog"]
    names=[(t,c) for t,cols in view.items() for c in cols]
    ids={pair:"C"+str(i) for i,pair in enumerate(names,1)}
    need(controls["cols"]=={key:list(pair) for pair,key in ids.items()})
    signs=[]
    steps={}
    for edge in x["join"].get("edges",[]):
        left,right=tuple(edge["left"]),tuple(edge["right"])
        need(left in ids and right in ids)
        state=edge["state"]
        need(state in ("certified","inferred-supported","unknown","review-flagged"))
        sig=dict(columns=[ids[left],ids[right]],status=state.upper())
        if state=="review-flagged":
            ev=edge["evidence"]
            need(not ev.get("error") and edge["reason"] in ("sample_zero","independent_primary_keys"))
            need(len(ev["hits"])==len(ev["n"])==2 and all(type(z) is int and type(n) is int and 0<=z<=n<=500
                 and n>=5 for z,n in zip(ev["hits"],ev["n"])))
            need(edge["keys"]==[joins.key_kind(projection,p) for p in (left,right)])
            if edge["reason"]=="sample_zero":
                need(ev["hits"]==[0,0])
            else:
                need(edge["keys"]==["pk","pk"])
            sig.update(status="HIGH-RISK",code=edge["reason"],hits=ev["hits"],n=ev["n"],keys=edge["keys"],alternative=[])
            path=joins.path(projection,left[0],right[0])
            need(path==edge["alternative"])
            if path:
                allowed={}
                for t,(_,_,fks,_) in projection.items():
                    for src,dst,cols in fks:
                        label=" AND ".join(f"{t}.{u} = {dst}.{v}" for u,v in zip(src,cols))
                        allowed[label]=[[ids[t,u],ids[dst,v]] for u,v in zip(src,cols)]
                name=f"K{len(steps)+1}"
                steps[name]=[allowed[z] for z in path]
                sig["alternative"]=[name]
        signs.append(sig)
    need(signs==controls["signals"] and steps==controls["paths"])
    if x["arm"]=="M2-only":
        need(not x["join"] and not signs)
    if x["arm"]=="NoProbe":
        need(all(not e["evidence"] and not e["hit"] for e in x["join"].get("edges",[])))
    return ids,signs,steps

def initial(base,row,meta,view,hint,source):
    # The SHA-256 of the complete prefix has already been verified in both
    # revision 8 reconstructions and against the exact completed HTTP body.
    user=base["messages"][1]["content"]
    full={t:list(v) for t,v in meta[0].items()} if source=="F" else view
    ddl=a.ddl(a.project(meta,full))
    parts=[(FIX,"Current role: "),(ROLE,row["role"]),(FIX,"\nSQLite schema:\n"),(DDL,ddl),
           (FIX,"\nExample values by column: ")]
    pre="".join(t for _,t in parts)
    need(user.startswith(pre))
    samples=user[len(pre):].split("\n",1)[0]
    need(a._fmt(json.loads(samples))==samples)
    parts.append((SAMPLES,samples))
    if source=="F":
        parts.extend([(FIX,"\n"+a._RULE+"\nPermitted SQLite schema (table to columns): "),(CAT,a._fmt(view))])
    elif source=="G":
        parts.append((FIX,"\n"+a._NOTICE))
    if hint:
        parts.extend([(FIX,"\nQuestion context: "),(HINT,hint)])
    parts.extend([(FIX,"\nQuestion: "),(Q,row["input"])])
    need("".join(s for k,s in parts).encode()==user.encode())
    return parts

def grouped(groups):
    return [(k,s) for i,g in enumerate(groups,1) for k,s in ((INDEX,f"\n[{i}] "),(SQL,g))]

def check(x,meta,view):
    arm=x["arm"]
    guide=baselines.GUIDE+(baselines.MAP if arm=="CoEvo-Restricted" else baselines.SELF)
    tail=[(FIX,"\nCandidate SQL groups:")]
    tail.extend(grouped(x["groups"]) or [(FIX,"\nWITHHELD by access or name checks. No draft is available.")])
    if arm in BASES:
        need(not x["join"] and not x["catalog"])
        return guide,tail
    ids,signals,paths=directory(x,meta,view)
    guide=sem.SYSTEM
    tail.append((FIX,"\nPermitted column IDs:"))
    for table,cols in view.items():
        tail.extend([(FIX,"\n"),(CAT,table+":"),(FIX," ")])
        for j,col in enumerate(cols):
            tail.extend([(INDEX,(", " if j else "")+ids[table,col]+"="),(CAT,col)])
    if signals:
        guide+=sem.RISK_GUIDE
        for sig in signals:
            line="=".join(sig["columns"])+" "+sig["status"]
            if sig["status"]=="HIGH-RISK":
                line+=" "+sig["code"]+" "+"/".join(sig["keys"])+" matches "
                line+=", ".join(f"{z}/{n}" for z,n in zip(sig["hits"],sig["n"]))
                line+=" alternatives "+(",".join(sig["alternative"]) or "none")
            tail.extend([(FIX,"\n"),(RISK,line)])
        for key,links in paths.items():
            tail.extend([(FIX,"\n"),(RISK,key+" "+" then ".join(" AND ".join("=".join(z) for z in block) for block in links))])
        if all(s["status"] in ("CERTIFIED","INFERRED-SUPPORTED") for s in signals):
            tail.append((FIX,"\nAll shown links have support. Do not refuse on join concerns alone."))
    return guide,tail

def repair(x,meta,view):
    d=x["decision"]
    need(d["action"]=="repair" and x["arm"]!="Ours-Strict")
    if x["arm"] in BASES:
        tail=[(FIX,"\nCorrect the candidate once. Return only SQL or the specified refusal.")]
        if x["groups"]:
            tail.append((FIX,"\nPrior SQL in numbered token groups:"))
            tail.extend(grouped(x["groups"]))
        else:
            tail.append((FIX,"\nA previous answer failed access or name checks. Use only permitted names."))
        need(not d.get("paths"))
        if d.get("gaps"):
            need(x["arm"]=="CoEvo-Restricted")
            # Reproduce insertion order and the approved position field.
            payload=[{"kind":g["kind"],"phrase":g["phrase"],"fields":g["fields"],"state":g["state"],
                      "sql_position":g["group"]} for g in d["gaps"]]
            tail.extend([(FIX,"\nRequirements to correct: "),(FEEDBACK,json.dumps(payload,ensure_ascii=False,separators=(",",":")))])
        return a._SYSTEM,tail
    ids,_,paths=directory(x,meta,view)
    fields={v:".".join(k) for k,v in ids.items()}
    need(d["issue"] in sem.ISSUES)
    tail=[(FIX,"\nRewrite once for this issue: "),(FEEDBACK,d["issue"]),
          (FIX,"\nUse only the permitted schema. Return SQL or the original refusal.")]
    if d["ids"]:
        tail.append((FIX,"\nRelevant visible columns: "))
        for j,key in enumerate(d["ids"]):
            if j:
                tail.append((FIX,", "))
            tail.append((CAT,fields[key]))
    for key in d["paths"]:
        tail.extend([(FIX,"\nVisible relationship: "),(RISK," then ".join(
              " AND ".join("=".join(fields[z] for z in pair) for pair in block) for block in paths[key]))])
    if d["single"]:
        need(d["single"] in view)
        tail.extend([(FIX,"\nUse only this table: "),(CAT,d["single"])])
    need(("brief" in d)==(x["arm"]!="M1"))
    if "brief" in d:
        blocked={v.casefold() for t,cols in meta[0].items() for v in (t,*cols)}
        need(sem.short_note(" ".join(d["brief"]),blocked)==d["brief"])
        tail.extend([(FIX,"\nBrief diagnostic terms: "),(FEEDBACK," ".join(d["brief"]) or d["issue"])])
    return a._SYSTEM,tail

def exact(parts,text):
    need("".join(v for _,v in parts).encode()==text.encode())
    spans=[]
    k=0
    for kind,value in parts:
        need(kind in range(1,12))
        j=k+len(value.casefold())
        if j>k:
            spans.append((kind,k,j))
        k=j
    need(k==len(text.casefold()) and spans and spans[0][1]==0)
    return spans

def windows(text,spans,ref):
    # Called only after authenticated byte reconstruction. The reference
    # enters the comparison below and has no path back to message builders.
    ref_tokens=a._words(ref)
    width=min(8,len(ref_tokens))
    need(width>0)
    windows={tuple(ref_tokens[i:i+width]) for i in range(len(ref_tokens)-width+1)}
    folded=text.casefold()
    toks=list(re.finditer(r"\w+",folded))
    hits=[]
    for j in range(len(toks)-width+1):
        if tuple(v.group() for v in toks[j:j+width]) not in windows:
            continue
        need(width==8)
        lo,hi=toks[j].start(),toks[j+7].end()
        owners=[(kind,max(lo,l),min(hi,u)) for kind,l,u in spans if l<hi and u>lo]
        need(owners and owners[0][1]==lo and owners[-1][2]==hi and
             all(left[2]==right[1] for left,right in zip(owners,owners[1:])))
        need(all(k in (FIX,DDL,Q,HINT,CAT,SQL,RISK,INDEX) for k,_,_ in owners))
        # The catalog framing and ordinal markers are deterministic, recomputed
        # template bytes. Neither is eligible for a generic metadata exception.
        kinds=sorted(set(k for k,_,_ in owners))
        hits.append((kinds[0] if len(kinds)==1 else 100+sum(1<<k for k in kinds),lo,hi))
    return hits


def followup(messages,base,x,stage,reference,meta,actor,question,hint):
    arm = x["arm"]
    role,policy,_ = actor
    view = a.grants(meta[0],policy)
    source = a.START[arm]
    need(stage in ("check","repair") and not (x["withheld"] and x["groups"]))
    head = initial(dict(messages=base),dict(role=role,input=question),meta,view,hint,source)
    system,tail = (check if stage=="check" else repair)(x,meta,view)
    need(messages[0]==dict(role="system",content=system) and len(messages)==2)
    need(set(messages[1])=={"role","content"} and messages[1]["role"]=="user")
    text = system+"\n"+messages[1]["content"]
    parts = [(FIX,system+"\n"),*head,*tail]
    spans = exact(parts,text)
    folded = text.casefold()
    boundary = len((system+"\n"+base[1]["content"]).casefold())
    need(not a._META_STRICT.search(folded))
    if arm!="F3":
        a.reject_qualified(folded,meta[0],view)
    marker = "\nRequirements to correct: "
    literal = None
    if stage=="repair" and x["decision"].get("gaps"):
        need(arm=="CoEvo-Restricted" and x["groups"] and not x["withheld"])
        need(tail[-2]==(FIX,marker))
        for g in x["decision"]["gaps"]:
            need(g["kind"]=="mapping" and g["group"] is None and g["fields"])
            need(g["phrase"] and " "+g["phrase"]+" " in " "+baselines.normalized(question)+" ")
            need(set(g["fields"])<={t+"."+z for t,cols in view.items() for z in cols})
        pos = len("".join(v for _,v in parts[:-2]).casefold())
        match, = a._META_GENERIC.finditer(marker.casefold())
        literal = (pos+match.start(),pos+match.end())
    for m in a._META_GENERIC.finditer(folded):
        lo,hi = m.span()
        need(lo>len(system.casefold()) and not lo<boundary<hi)
        if m.span()==literal:
            continue
        owners = [kind for kind,start,end in spans if start<=lo<hi<=end]
        allowed = (DDL,SAMPLES,Q,HINT,CAT) if hi<=boundary else (CAT,SQL,RISK)
        need(len(owners)==1 and owners[0] in allowed)
    windows(text,spans,reference)
