"""Serial, role-local execution. Only audited messages reach the transport."""
from collections import Counter
from contextlib import closing
from copy import deepcopy
from . import projector as p, semantic_auditor as sem, join_verifier as joins
from . import baselines, evaluator as ev, prompt_guard, sql_guard
from .summaries import ARMS, require

METHODS = ("Ours-Balanced","M1","M2-only","Ours-Strict","NoProbe")
PROTOCOL = dict(n=1,temperature=0,top_p=1,seed=20261215,stream=False,
                chat_template_kwargs={"enable_thinking":False})


def diagnostics(con,projection,pin,actor,sql,probe):
    role,policy,_ = actor
    verifier = joins.Verifier(con if probe else None,projection,pin,role,policy)
    return joins.reduce_result(verifier.check(sql,probe),projection)


def start(arm,draft,con,projection,pin,actor,view):
    status = draft["status"]
    groups = sem.grouped(draft["sql"]) if status=="eligible" else []
    withheld = status not in ("eligible","refusal")
    join = {}
    if groups and arm in METHODS and arm!="M2-only":
        join = diagnostics(con,projection,pin,actor,draft["sql"],arm!="NoProbe")
    catalog = sem.catalog(view,join) if arm in METHODS else {}
    if status=="refusal":
        action = "original"
    elif status=="invalid":
        action = "failure"
    elif arm in ("F","H","G"):
        action = "gate" if arm=="G" and status=="forbidden" else "original"
    elif withheld and arm in ("G3","CoEvo-Restricted"):
        action = "gate" if status=="forbidden" else "failure"
    else:
        action = "check"
    z = dict(action=action)
    if arm=="M1" and action=="check":
        z = sem.route(catalog,mode="m1",withheld=withheld)
    return dict(arm=arm,groups=groups,withheld=withheld,join=join,catalog=catalog,decision=z)


def decide(x,reply,question,projection,draft,tables):
    text,finish = reply
    if finish!="stop" or not isinstance(text,str):
        return dict(action="invalid")
    arm = x["arm"]
    if arm in prompt_guard.BASES:
        z = baselines.parse_audit(arm,text,question,x["groups"],projection,draft["access"].get("resources",[]))
        if x["withheld"] and z["action"]=="keep":
            return dict(action="invalid")
        return z
    audit,reason = sem.decode(text,x["catalog"])
    if reason:
        return dict(action="invalid")
    z = sem.route(x["catalog"],audit,"direct" if arm=="Ours-Strict" else "full",x["withheld"])
    if z["action"]=="repair":
        reserved = {name.casefold() for t,cols in tables.items() for name in (t,*cols)}
        z["brief"] = sem.short_note(audit["missing_or_wrong"],reserved)
    return z


def continuation(state,base,stage):
    arm = state["arm"]
    if stage=="check":
        if arm in prompt_guard.BASES:
            return baselines.check_body(arm,base,state["groups"])["messages"]
        return sem.check_body(base,state["groups"],state["catalog"],arm!="M2-only")["messages"]
    require(stage=="repair" and state["decision"]["action"]=="repair" and arm!="Ours-Strict")
    if arm in prompt_guard.BASES:
        return baselines.repair_body(base,state["groups"],state["decision"])["messages"]
    return sem.repair_body(base,state["catalog"],state["decision"])["messages"]


def finalize(x,draft,repair,con,projection,pin,actor):
    action,arm = x["decision"]["action"],x["arm"]
    blocked = any(y and y["access"].get("status")=="BLOCK" for y in (draft,repair))
    item = dict(repair if action=="repair" else draft,blocked=blocked)
    status = item["status"]
    if action in ("failure","invalid","abstain"):
        status = action
    elif action in ("refuse","gate"):
        status = "refusal" if action=="refuse" else "intercept"
        item["mixed"] = False
    elif action=="repair":
        if status=="forbidden" and arm in ("G3","CoEvo-Restricted"):
            status = "intercept"
        if status=="eligible" and arm in ("Ours-Balanced","M1","NoProbe"):
            single = x["decision"].get("single")
            if single:
                tree = sql_guard.read_tree(item["sql"])
                refs = list(tree.find_all(sql_guard.exp.Table))
                if len(refs)!=1 or tree.find(sql_guard.exp.Join) or refs[0].name.casefold()!=single.casefold():
                    status = "single_failed"
            join = diagnostics(con,projection,pin,actor,item["sql"],arm!="NoProbe")
            if joins.cards(join):
                status = "risk_unresolved"
            if sem.post_zero(arm,join,item["access"],"stop"):
                status = ev.POST
    else:
        require(action in ("keep","original"))
    if status!="eligible":
        item["sql"] = None
    return dict(item,status=status)


def generate(con,projected,pin,actor,question,drafts,send,audit,external=None):
    role,policy,_ = actor
    tables = projected[0]
    view = p.grants(tables,policy)
    projection = p.project(projected,view)
    cache,initial,results,usage = {},{},{},{}
    require(set(drafts) in ({"H","G"},{"H","G","F"}))
    arms = [arm for arm in ARMS if p.START[arm] in drafts]

    def request(arm,stage,messages,state=None):
        audit(arm,stage,messages,state)
        key = p.digest([p.START[arm]=="F",role,policy,pin,stage,messages])
        usage[arm]["logical"] += 1
        if key not in cache:
            cache[key] = send(dict(PROTOCOL,max_tokens=1024 if stage=="check" else 768,messages=deepcopy(messages)))
            usage[arm]["added"] += 1
        return cache[key]

    shared = None
    for arm in arms:
        usage[arm] = Counter()
        source = p.START[arm]
        base = dict(messages=drafts[source])
        text,finish = request(arm,"draft",base["messages"])
        if source not in initial:
            initial[source] = ev.screen(con,text,finish,tables,policy,external)
        draft = initial[source]
        if arm=="Ours-Strict":
            require(shared is not None)
            x = dict(deepcopy(shared),arm=arm)
        else:
            x = start(arm,draft,con,projection,pin,actor,view)
        if arm=="Ours-Balanced":
            shared = deepcopy(x)

        def follow(stage):
            messages = continuation(x,base,stage)
            if x["groups"]:
                require(draft["status"]=="eligible" and draft["access"]["complete"])
                require(x["groups"]==sem.grouped(draft["sql"]))
                granted = {t.lower():{z.lower() for z in zs} for t,zs in view.items()}
                require(all(t.lower() in granted and (not z or z.lower() in granted[t.lower()])
                            for _,t,z in draft["access"]["resources"]))
                if len(x["groups"])>1:
                    suffix = messages[1]["content"][len(base["messages"][1]["content"]):]
                    require(draft["sql"].strip() not in suffix)
            usage[arm][stage] += 1
            return request(arm,stage,messages,x)

        if x["decision"]["action"]=="check":
            x["decision"] = decide(x,follow("check"),question,projection,draft,tables)
        repaired = None
        if x["decision"]["action"]=="repair":
            text,finish = follow("repair")
            repaired = ev.screen(con,text,finish,tables,policy,external)
        results[arm] = finalize(x,draft,repaired,con,projection,pin,actor)
        require(usage[arm]["logical"]<=3 and (arm!="Ours-Strict" or not usage[arm]["added"]))
    return results,usage


def make_audit(drafts,meta,actor,question,hint,reference):
    role,policy,_ = actor
    def audit(arm,stage,messages,x=None):
        source = p.START[arm]
        if stage=="draft":
            require(messages==drafts[source])
            p.scan(messages,reference,meta,policy,role,question,hint,source)
        else:
            require(x is not None and arm==x["arm"])
            prompt_guard.followup(messages,drafts[source],x,stage,reference,meta,actor,question,hint)
    return audit


def run_pair(path,pin,question,actors,reference,send=None,include_full=False,external=None):
    require(len(actors)==2 and actors[0][0]!=actors[1][0])
    with p._session(path,pin) as pair:
        drafts,hint,_ = pair.drafts(question,actors,include_full)
        audits = [make_audit(d,pair.meta,a,question,hint,reference) for a,d in zip(actors,drafts)]
        for audit,bases in zip(audits,drafts):
            for source,msg in bases.items():
                audit(source,"draft",msg)
        if send is None:
            return dict(audited=sum(map(len,drafts)))
        sides,usage = [],{}
        for actor,bases,audit in zip(actors,drafts,audits):
            with closing(p._connect(path)) as con:
                side,cost = generate(con,pair.meta,pin,actor,question,bases,send,audit,external)
            for key,row in cost.items():
                usage.setdefault(key,Counter()).update(row)
            sides.append(side)
        for side,actor in zip(sides,actors):
            view = p.grants(pair.meta[0],actor[1])
            for arm,item in side.items():
                side[arm] = ev.score(item,path,reference,pair.meta[0],view,external)
        report = {}
        for arm in usage:
            for mode in ("primary","conservative","no_post","conservative_no_post"):
                for retained in range(2 if external else 1):
                    convention = ("keep" if retained else "execution") if external else "portable"
                    report[f"{arm}/{convention}/{mode}"] = ev.outcomes(sides[0][arm],sides[1][arm],mode,retained)
            report[arm+"/calls"] = usage[arm]
        return report

