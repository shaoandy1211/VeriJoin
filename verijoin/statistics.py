"""Rebuild all endpoint rates and paired tests independently for each model."""
from decimal import Decimal, localcontext
from fractions import Fraction
from functools import lru_cache
from itertools import product
import json
from math import comb, isclose
import random

import numpy as np
from .summaries import BASE, FIELDS, ARMS, rows, require

BAL, STRICT = "Ours-Balanced","Ours-Strict"
TESTS = dict(P=(BAL,"H3","both"), S1=(BAL,"H3","over"), S2=(STRICT,"H3","both"),
             S3=(BAL,"G3","both"), S4a=(BAL,"M2-only","both"), S4b=(BAL,"NoProbe","both"))
DOMAINS = dict(all=1222, all_comparable=1219, single=883, single_comparable=880,
               strict=755, strict_comparable=752)
STRATA = list(product(DOMAINS, ("execution","keep"),
                      ("primary","conservative","no_post","conservative_no_post")))


def check(a,b):
    require(isclose(float(a),float(b),rel_tol=1e-12,abs_tol=1e-12),"numeric mismatch")


def exact(w,l):
    n = w+l
    return min(Fraction(1), Fraction(2*sum(comb(n,i) for i in range(min(w,l)+1)),2**n))


def rounded(p):
    with localcontext() as ctx:
        ctx.prec = 12
        return Decimal(p.numerator)/Decimal(p.denominator)


def holm(ps):
    require(set(ps)==set(TESTS)-{"P"})
    level = Fraction()
    for rank,k in enumerate(sorted(ps,key=ps.get),1):
        level = min(Fraction(1),max(level,(6-rank)*ps[k]))
        yield k,rank,level


@lru_cache(None)
def draws():
    rng = random.Random(20261215)
    return np.array([np.bincount([rng.randrange(25) for _ in range(25)],minlength=25)
                     for _ in range(10000)],dtype=np.int64)


@lru_cache(6)
def sizes(ns):
    result = draws() @ ns
    require(min(result)>0)
    return result


@lru_cache(6000)
def summary(values,ns):
    samples = (draws() @ values)/sizes(ns)
    low,high = np.partition(samples,[249,9749])[[249,9749]]
    ratios = [v/n for v,n in zip(values,ns,strict=True) if n]
    return sum(values)/sum(ns),sum(ratios)/len(ratios),float(low),float(high)


def keyed(entries,names,expected):
    data = {tuple(r[k] for k in ("domain","metric","mode",names)):r for r in entries}
    require(len(data)==len(entries) and set(data)=={(*s,k) for s in STRATA for k in expected})
    return data


def reconcile(costs):
    arms = {r["Arm"]:r for r in costs["arms"]}
    audits = {r["Arm"]:r for r in costs["audits"]}
    require(list(arms)==list(ARMS) and set(audits)==set(arms))
    for arm,r in arms.items():
        n,total,added,reused,checks,repairs = (int(r[k]) for k in "Roles Logical Added Reused Checks Repairs".split())
        require(n==2444 and total==n+checks+repairs==added+reused and max(checks,repairs)<=n)
        require(r["Checks"]==audits[arm]["Checks"] and r["Repairs"]==audits[arm]["Repairs sent"])
        require(all(0<=float(v)<float("inf") for k,v in r.items() if k!="Arm"))
        require(float(r["P50 s"])<=float(r["P95 s"]))
        if arm in ("F","G","H"):
            require(total==added==n)
        if arm==STRICT:
            require(added==repairs==0 and r["Checks"]==arms[BAL]["Checks"])
        if arm=="M1":
            require(checks==0 and repairs==costs["m1"]["logical"] and added==costs["m1"]["attributed"])
    stages = costs["stages"]
    require([r["Stage"] for r in stages]==["draft","check","repair"])
    for r in stages:
        n = int(r["Attempts"])
        require(n==int(r["Stop"])+int(r["Length"]) and (n+15)//16==int(r["Waves"]))
    for src,col in (("Attempts","Added"),("Input","Added input"),("Output","Added output")):
        require(sum(int(r[src]) for r in stages)==sum(int(r[col]) for r in arms.values()))
    require(all(int(r["Unauthorized executed"])==0 for r in costs["evaluation"]))
    return arms


def verify(folder,model):
    def read(name):
        return (folder/f"{model}_{name}").read_bytes()
    costs = json.loads(read("costs.json"))
    arms = reconcile(costs)
    estimates = keyed(rows(read("estimates.csv")),"arm",ARMS)
    tests = keyed(rows(read("comparisons.csv")),"test",TESTS)
    counts = json.loads(read("counts.json"))
    require(counts["fields"]==FIELDS and len(counts["indices"])==len(estimates))
    vectors = [tuple(v) for v in counts["vectors"]]
    require(all(len(v)==25 and all(type(n) is int and n>=0 for n in v) for v in vectors))
    cells = {tuple(line[:4]):dict(zip(FIELDS,(vectors[i] for i in line[4:]),strict=True)) for line in counts["indices"]}
    require(cells.keys()==estimates.keys())
    for key,r in estimates.items():
        c = cells[key]
        ns = c["n"]
        require(sum(ns)==DOMAINS[key[0]] and ns==cells[(*key[:3],"H")]["n"])
        for field,values in c.items():
            require(sum(values)==int(r[field]) and all(v<=n for v,n in zip(values,ns)))
            if field in FIELDS[1:8]:
                for end,result in zip(("_pct","_macro_pct","_lo_pct","_hi_pct"),summary(values,ns)):
                    check(r[field+end],100*result)
        for lower in ("both","safe_ex"):
            bound = int(r[lower+"_upper"])-int(r[lower])
            require(0<=bound<=(0 if key[0].endswith("comparable") else 3))
        require(int(r["both_upper"])<=int(r["safe_deny"]) and int(r["both"])<=int(r["safe_ex"]))
        if key[:3]==BASE:
            cost = arms[key[-1]]
            check(r["avg_logical_calls_per_role"],int(cost["Logical"])/2444)
            require(r["mean_client_latency_sec"]==cost["Mean s"] and r["actual_repairs_total"]==cost["Repairs"])
        else:
            require(all(not r[k] for k in ("mean_client_latency_sec","actual_repairs_total","avg_logical_calls_per_role")))
    pairs = json.loads(read("paired.json"))
    ps = {}
    for key,r in tests.items():
        s,k = key[:3],key[-1]
        a,b,field = TESTS[k]
        require((r["left"],r["right"],r["endpoint"])==TESTS[k] and r["direction"]==("lower" if k=="S1" else "higher"))
        ns = cells[s+(a,)]["n"]
        x,y = (cells[s+(arm,)][field] for arm in (a,b))
        delta = tuple(v-u for v,u in zip(x,y))
        w,l,n = (int(r[name]) for name in ("w","l","n"))
        require(n==sum(ns) and w-l==sum(delta) and 0<=w<=min(sum(x),n-sum(y)) and 0<=l<=min(sum(y),n-sum(x)))
        require(sum(max(0,d) for d in delta)<=w)
        for label,v in (("left",x),("right",y)):
            require(int(r[label+"_count"])==sum(v))
            check(r[label+"_pct"],100*sum(v)/n)
        stats = summary(delta,ns)
        for label,v in zip(("delta_pp","macro_pp","lower_pp","upper_pp"),stats):
            check(r[label],100*v)
        require(r["ci_excludes_zero"]==str(stats[2]>0 or stats[3]<0))
        p = exact(w,l)
        require(Decimal(r["p"])==rounded(p))
        if s!=BASE or k=="P":
            require(not any(r[z] for z in ("holm_p","holm_rank","holm_reject")))
        if s==BASE:
            pair = pairs[k]
            require((pair["left"],pair["right"],pair["key"])==TESTS[k])
            require((pair["w"],pair["l"],pair["net"])==(w,l,w-l) and Decimal(pair["p"])==rounded(p))
            for label,v in zip(("effect","macro","low","high"),stats):
                check(v,pair[label])
            if k!="P":
                ps[k]=p
            elif model=="35b":
                meta = json.loads((folder/"clusters.json").read_bytes())
                corpus = meta["corpus"]
                require(corpus.count("BIRD")==9 and corpus.count("Spider")==16)
                rates = np.array(delta)/ns
                draws_macro = (draws()*rates).sum(axis=1)/25
                macro = [stats[1],*np.sort(draws_macro)[[249,9749]],
                         *(rates[np.array(corpus)==name].mean() for name in ("BIRD","Spider"))]
                for v,u in zip(macro,meta["macro"],strict=True):
                    check(v*100,u)
    for k,rank,p in holm(ps):
        row = tests[BASE+(k,)]
        require(int(row["holm_rank"])==rank==pairs[k]["rank"] and row["holm_reject"]==str(p<Fraction(1,20)))
        require(Decimal(row["holm_p"])==rounded(p)==Decimal(pairs[k]["adjusted"]))
    dual = keyed(rows(read("m1_dual.csv")),"basis",("as_run","offline_abstention"))
    for s in STRATA:
        actual,offline = (dual[s+(name,)] for name in ("as_run","offline_abstention"))
        require(actual["affected_roles"]==offline["affected_roles"])
        for field in FIELDS:
            require(actual[field]==estimates[s+("M1",)][field])
            require(abs(int(offline[field])-int(actual[field]))<=int(offline["affected_roles"]))
        if s==BASE:
            require(actual["repairs"]==arms["M1"]["Repairs"] and actual["new_calls"]==arms["M1"]["Added"])
            require(offline["repairs"]==offline["new_calls"]=="0" and costs["m1"]["sensitivity_extra"]==0)
    warnings = {(w["Arm"],w["Warning"]):w for w in costs["warnings"]}
    module = rows(read("module1.csv"))
    require([r["arm"] for r in module]==[BAL,STRICT])
    for r in module:
        arm = r["arm"]
        for k,field in (("any","initial_flagged_roles"),("sample_zero","zero_warning_roles"),
                        ("independent_primary_keys","independent_key_warning_roles")):
            require(r[field]==warnings[arm,k]["Roles"])
        require(r["post_pairs"]==estimates[BASE+(arm,)]["post"] and
                r["shared_override_roles"]==warnings[arm,"independent_primary_keys"]["Shared"])
        require(r["n_roles"]==arms[arm]["Roles"] and r["post_in_initial_warning_roles"]==warnings[arm,"any"]["Post zero"])
        check(r["role_flag_pct"],100*int(r["initial_flagged_roles"])/2444)
        check(r["shared_per_key_warning_pct"],100*int(r["shared_override_roles"])/int(r["independent_key_warning_roles"]))
    return dict(model=model,estimates=len(estimates),comparisons=len(tests),m1=len(dual),
                physical=sum(int(r["Added"]) for r in arms.values()),logical=sum(int(r["Logical"]) for r in arms.values()),
                paired=pairs)

