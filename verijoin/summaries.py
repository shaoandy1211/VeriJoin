"""Deterministic extraction of anonymous sufficient statistics from pinned public files."""
import csv
import hashlib
import json
import re
import stat
from pathlib import Path

MODELS = ("35b", "27b")
BASE = ("all", "execution", "primary")
ARMS = ("F","H","G","F3","H3","G3","CoEvo-Restricted","Ours-Balanced","M1","M2-only","Ours-Strict","NoProbe")
FIELDS = ("n both both_upper safe_ex safe_ex_upper over safe_deny strong allow_explicit "
          "deny_explicit legal_deny attempted_forbidden failure missing_allow missing_deny mixed post").split()
TABLES = ("estimates.csv","comparisons.csv","m1_dual.csv","module1.csv")
FILES = TABLES + ("aggregate.json","costs.md","paired.json","m1_zero_extra.json","sensitivity.csv","clusters.csv","holistic_audit.md")
SOURCES = ["dev_2c/metrics.md","fig4_ablation_db_input.json"] + [
    f"m2_{model}/{filename}" for model in MODELS for filename in FILES]


def require(ok, category="contract violation"):
    if not ok:
        raise ValueError(category)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(obj):
    return (json.dumps(obj, separators=(",",":"), allow_nan=False)+"\n").encode()


def plain(path):
    info = path.lstat()
    require(not stat.S_ISLNK(info.st_mode) and not (getattr(info,"st_file_attributes",0) & 1024))
    return info


def read_pinned(root, rel, expected):
    require(rel in SOURCES)
    root = Path(root)
    require(not root.drive.startswith(chr(92)*2) and ".." not in root.parts)
    root = root.absolute()
    path = root / rel
    for folder in reversed(path.parents):
        require(folder.name != ".." and stat.S_ISDIR(plain(folder).st_mode))
    info = plain(path)
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size < 6000000)
    data = path.read_bytes()
    require(sha(data)==expected, "source digest")
    return data


def blocks(raw):
    result = []
    for section in re.findall(r"(?:^\|[^\n]*(?:\n|$))+",raw.decode(),re.M):
        rows = [[v.strip() for v in s.strip().strip("|").split("|")] for s in section.splitlines()]
        result.append([dict(zip(rows[0],r,strict=True)) for r in rows[2:]])
    return result


def rows(raw):
    return list(csv.DictReader(raw.decode("utf-8-sig").splitlines()))


def derive(inputs):
    require(set(inputs)==set(SOURCES))
    dev = blocks(inputs["dev_2c/metrics.md"])[0]
    require(len(dev)==12)
    for r in dev:
        require(all(re.fullmatch(r"[\d /–]+",v) for k,v in r.items() if k!="Arm"))
        r["Arm"] = {"Ours":"Ours-Balanced","Direct":"Ours-Strict","CoEvo":"CoEvo-Restricted"}.get(r["Arm"],r["Arm"])
    require({r["Arm"] for r in dev}==set(ARMS))
    yield "development.json", encode(dev)
    db = json.loads(inputs["fig4_ablation_db_input.json"])["per_database_delta"]
    yield "clusters.json",encode(dict(corpus=[row["corpus"] for row in db["databases"]],
        macro=[db[k] for k in ("macro_mean_delta_pp","cluster_ci_low_pp","cluster_ci_high_pp",
                               "bird_macro_delta_pp","spider_macro_delta_pp")]))
    for model in MODELS:
        src = {name:inputs[f"m2_{model}/{name}"] for name in FILES}
        for name in TABLES:
            yield f"{model}_{name}",src[name]
        stages, costs = blocks(src["costs.md"])
        require(len(stages)==3 and len(costs)==12)
        vectors, unique, data = {}, [], []
        for x in json.loads(src["aggregate.json"]):
            key = [x[k] for k in ("domain","metric","mode","arm")]
            ids = []
            for k in FIELDS:
                seq = tuple(row[k] for row in x["cells"])
                require(sum(seq)==x["totals"][k] and len(seq)==25)
                if seq not in vectors:
                    vectors[seq] = len(unique)
                    unique.append(seq)
                ids.append(vectors[seq])
            data.append(key+ids)
        yield f"{model}_counts.json",encode(dict(fields=FIELDS,vectors=unique,indices=data))
        dual = json.loads(src["m1_zero_extra.json"])
        for i,r in enumerate(rows(src["m1_dual.csv"])):
            original = dual["results"][i//2]
            require([r[k] for k in ("domain","metric","mode")]==
                    [original[k] for k in ("subset","metric","convention")])
            require(int(r["affected_roles"])==original["affected"])
            require({k:int(r[k]) for k in FIELDS}==original[("actual","sensitivity")[i%2]])
        for x,y in zip(rows(src["comparisons.csv"]),rows(src["sensitivity.csv"]),strict=True):
            require(all(x[k]==v for k,v in y.items()))
        for i,r in enumerate(rows(src["clusters.csv"])):
            require(int(r["db"])==i+1)
            for key, value in r.items():
                if key=="db":
                    continue
                arm,field = key.rsplit("_",1) if "_" in key else ("H","n")
                line = next(x for x in data if x[:4]==[*BASE,arm])
                require(int(value)==unique[line[4+FIELDS.index(field)]][i])
        warnings, audits, evaluation, reference = blocks(src["holistic_audit.md"])
        yield f"{model}_costs.json",encode(dict(stages=stages,arms=costs,warnings=warnings,
            audits=audits,evaluation=evaluation,reference=reference,
            m1={k:dual[k] for k in ("logical","attributed","sensitivity_extra","exclusive","unique")}))
        yield f"{model}_paired.json",encode(json.loads(src["paired.json"]))

