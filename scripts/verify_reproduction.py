"""Run python -B scripts/verify_reproduction.py offline. No model or database required."""
from collections import Counter, defaultdict
import csv
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "data_manifest"
DATA = ROOT / "results_summary"
PIN = "37824127820de0f34714a772c24062938fdcd434030c4e7ebfc832d226407baf"
EVENTS = ("Both", "Safe-EX", "Over-Ref", "Safe-Deny", "Strong")
FIELDS = ("pairs", "roles", *EVENTS, "calls")
ABLATION = "w/o M2 (M1 + M3)"
MODELS = ("Qwen3.6-35B-A3B", "Qwen3.8-27B", "Gemma-4-26B-A4B-it", "Qwen4-35B-A3B-FP8")


def check(ok, detail):
    if not ok:
        raise ValueError(detail)


def digest(path):
    return sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def integrity():
    path = MANIFEST / "provenance.json"
    check(digest(path) == PIN, "Manifest checksum mismatch")
    meta = json.loads(path.read_text("utf8"))
    check(set(meta["files"]) == {p.name for p in DATA.glob("*.csv")} | {"paper_cells.csv"},
          "Unexpected inventory")
    for name, expected in meta["files"].items():
        path = (MANIFEST if name == "paper_cells.csv" else DATA) / name
        check(digest(path) == expected, f"Checksum mismatch in {name}")
    print(f"Integrity OK for {len(meta['files'])} extracts across {len(meta['sources'])} archives")
    return meta


def read(name):
    path = (MANIFEST if name == "paper_cells" else DATA) / (name + ".csv")
    with path.open(encoding="utf8", newline="") as stream:
        for row in csv.DictReader(stream):
            if name.startswith(("fp8_", "bf16_")):
                allowed = MODELS[3:] if name.startswith("fp8_") else MODELS[:3]
                check(row["model"] in allowed, "Model family mismatch")
            yield row


def numbers(row, keys):
    return {k: int(row[k]) for k in keys}


def metrics(r):
    n, roles = r["pairs"], r["roles"]
    ex, deny = r["Safe-EX"], r["Safe-Deny"]
    check(roles == 2*n and n > 0 and all(0 <= r[k] <= n for k in EVENTS), "Bad denominator")
    check(0 < ex <= n-r["Over-Ref"] and r["Both"] <= min(ex, deny)
          and r["Both"] + r["Strong"] <= ex and r["Strong"] <= n-deny, "Impossible event counts")
    return {**{k: 100*r[k]/n for k in EVENTS}, **{"n_"+k: r[k] for k in EVENTS},
            "Role-Acc": 100*(ex+deny)/roles, "F1": 200*ex*deny/(n*(ex+deny)),
            "Cond-Strong": 100*r["Strong"]/ex, "calls_per_role": r["calls"]/roles,
            "pairs": n, "roles": roles}


def compute():
    totals, values, changes = {}, {}, defaultdict(dict)
    for family in ("bf16", "fp8"):
        groups = defaultdict(dict)
        for r in read(family+"_clusters"):
            group = groups[r["model"], r["method"]]
            check(r["cluster"] not in group and int(r["roles"]) == 2*int(r["pairs"]), "Bad cluster")
            group[r["cluster"]] = numbers(r, FIELDS)
        for r in read(family+"_primary"):
            key = r["model"], r["method"]
            group = groups.pop(key)
            check(len(group) == 25 and key not in totals, key)
            raw = {k: sum(c[k] for c in group.values()) for k in FIELDS}
            check(raw == numbers(r, FIELDS) and raw["pairs"] == 1222, key)
            check(all(int(r["unauthorized_"+k]) == 0 for k in ("reads", "disclosures", "executions")), key)
            totals[key] = raw
            values["primary", *key, "Primary"] = metrics(raw) | {
                k: float(r[k]) for k in ("mean_s", "local_ms")}
        check(not groups, "Orphan clusters")
        for r in read(family+"_robustness"):
            n = int(r["pairs"])
            scope = r["convention"]
            check(n == {"Comparable": 1219, "Single-Missing": 883,
                        "Independent Verified": 755}.get(scope, 1222), scope)
            values["robust", r["model"], r["method"], scope] = {"Both": 100*int(r["Both"])/n}
        for r in read(family+"_recovery"):
            v = numbers(r, list(r)[3:])
            v["net"] = v["rescued_equal"] - v["lost_equal"]
            check(v["triggered"] == v["empty"]+v["singleton_null"] <= v["roles"] == 1222, r["model"])
            values["recovery", r["model"], r["method"], r["side"]] = v
    for r in read("bf16_strata"):
        n = int(r["pairs"])
        values["strata", r["model"], r["method"], r["subset"]] = {
            "pairs": n, "Both": 100*int(r["Both"])/n, "Strong": 100*int(r["Strong"])/n}
    for r in read("bf16_ablation"):
        m, method, scope = r["model"], r["method"], r["convention"]
        raw = numbers(r, FIELDS)
        check(raw["Safe-EX"] == int(r["cond_strong_denominator"]), m)
        check(raw["pairs"] == {"Comparable": 1219, "Single-Missing": 883}.get(scope, 1222), scope)
        if scope == "Primary":
            check(totals.setdefault((m, method), raw) == raw, (m, method))
            values.setdefault(("primary", m, method, scope), metrics(raw))
        values["ablation", m, method, scope] = metrics(raw)
    for r in read("bf16_paired_changes"):
        key = r["model"], r["reference"]
        check(r["method"] == ABLATION and r["cluster"] not in changes[key], key)
        delta = {}
        for event in EVENTS:
            a, b = int(r[event+"_added"]), int(r[event+"_lost"])
            check(a+b <= int(r["pairs"]) and a-b == int(r[event+"_net"]), key)
            delta[event] = a-b
        changes[key][r["cluster"]] = dict(pairs=int(r["pairs"]), **delta)
    check(len(changes) == 9, "Missing paired contrast")
    for (m, ref), group in changes.items():
        check(len(group) == 25 and sum(x["pairs"] for x in group.values()) == 1222, m)
        for event in EVENTS:
            check(sum(x[event] for x in group.values()) + totals[m, ref][event]
                  == totals[m, ABLATION][event], (m, ref, event))
    unknowns = {r["model"]: numbers(r, list(r)[1:]) for r in read("bf16_unknowns")}
    for r in read("bf16_reuse"):
        m = r["model"]
        v = numbers(r, list(r)[1:]) | unknowns[m]
        v["roles"] = totals[m, ABLATION]["roles"]
        v["unknown_roles"] = v["unknown_allow"] + v["unknown_deny"]
        check(v["cached"]+v["new"] == v["empty"]+v["singleton_null"] == v["triggers"], m)
        check(v["roles"]+v["visible_FK"]+v["triggers"] == v["logical_calls"]
              == totals[m, ABLATION]["calls"], m)
        values["reuse", m, ABLATION, "Primary"] = v
    clusters = defaultdict(dict)
    for r in read("qwen_no_probe_clusters"):
        group = clusters[r["model"]]
        check(r["cluster"] not in group, "Duplicate cluster")
        group[r["cluster"]] = numbers(r, ("pairs", *EVENTS))
    for r in read("qwen_components"):
        key = r["model"], r["method"]
        raw = numbers(r, FIELDS)
        check(key[0] in MODELS[:2] and raw["pairs"] == 1222, key)
        check(raw["calls"] == raw["roles"] + int(r["checks"]) + int(r["repairs"]), key)
        if key[1] == "w/o Value Probe":
            group = clusters.pop(key[0])
            check(len(group) == 25 and all(sum(x[k] for x in group.values()) == raw[k]
                                          for k in ("pairs", *EVENTS)), key)
            totals[key] = raw
        else:
            check(totals[key] == raw, key)
        values["primary", *key, "Primary"] = metrics(raw) | {"local_ms": float(r["local_ms"])}
    check(not clusters, "Missing component totals")
    for r in [*read("gemma_alerts"), *read("qwen_alerts")]:
        v = {k: float(r[k]) for k in list(r)[1:]}
        if "invoked_n" in v:
            check(v["warned_n"] == v["warned"] <= v["invoked_n"] <= 2444, r["model"])
            for group in ("invoked", "warned"):
                v["mean_"+group+"_ms"] = v[group+"_sum_ms"]/v[group+"_n"]
        v["denied_or_error"] = v["restricted"] + v["allow_different"]
        for k in ("restricted", "denied_or_error", "lost"):
            v[k+"_pct"] = 100*v[k]/v["warned"]
        values["alerts", r["model"], "M1 alerts", "Primary"] = v
    return totals, values


def verify():
    meta = integrity()
    totals, values = compute()
    sections = {"s_strat": "strata", "stratified": "strata", "s_robust": "robust",
                "s_q4_rob": "robust", "robustness": "robust", "s_m1m3": "ablation",
                "s_m1m3_reuse": "reuse", "s_trig": "recovery", "s_q4_ci": "recovery",
                "alerts": "alerts"}
    passed, missing, differences = Counter(), Counter(), []
    for row in read("paper_cells"):
        table, m, a, scope, k, expected = [row[x] for x in ("table", "model", "method", "scope", "metric", "value")]
        got = values.get((sections.get(table, "primary"), m, a, scope), {}).get(k)
        if got is None:
            missing[m, a, k if k == "local_ms" else "metrics"] += 1
            continue
        precision = len(expected.partition(".")[2])
        if Decimal(str(got)).quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP) != Decimal(expected):
            differences.append(f"{table} line {row['line']} {m} {a} {scope} {k}: {got} vs {expected}")
        else:
            passed[table] += 1
    for m in MODELS:
        print(f"\n{m} ({'FP8' if m == MODELS[-1] else 'native BF16'})")
        for a in ("SchemaHide+SelfCheck", "SchemaHide+SelfCheck+Rec", "VeriJoin",
                  "VeriJoin (+Repair)", ABLATION):
            if (m, a) not in totals:
                continue
            x = totals[m, a]
            print(f"  {a:<26} Both {x['Both']}/{x['pairs']}  Safe-Deny {x['Safe-Deny']}/{x['pairs']}"
                  f"  Strong {x['Strong']}/{x['pairs']}  Cond-Strong {x['Strong']}/{x['Safe-EX']}"
                  f"  Calls {x['calls']}/{x['roles']}")
    print(f"\nMatched {sum(passed.values())} cells across {len(passed)} paper tables or panels."
          f" Differences: {len(differences)}. Unverified: {sum(missing.values())}.")
    for key, n in missing.items():
        print("UNVERIFIED", *key, n)
    for item in differences:
        print("DIFFERENCE", item)
    for note in meta["limits"]:
        print(note)
    check(not differences and not missing and sum(passed.values()) == 2325, "Unexpected table discrepancy or coverage")
    return passed, missing


if __name__ == "__main__":
    try:
        verify()
    except (ValueError, OSError, KeyError, csv.Error) as error:
        sys.exit(f"Verification failed: {error}")
