"""Offline file, regression, cluster and optional source verification."""
import sys
sys.dont_write_bytecode = True
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import stat
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def ensure(ok):
    if not ok:
        raise ValueError("verification failed")


def inventory(folder):
    items = {}
    def visit(path):
        info = path.lstat()
        ensure(not stat.S_ISLNK(info.st_mode) and not getattr(info,"st_file_attributes",0)&1026)
        if stat.S_ISDIR(info.st_mode):
            children = list(path.iterdir())
            ensure(children)
            for child in children:
                ensure(re.fullmatch(r"(?:[a-zA-Z0-9][a-zA-Z0-9_.]*|__init__[.]py)",child.name))
                visit(child)
        else:
            ensure(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and 0<info.st_size<2000000)
            if path!=folder/"SHA256SUMS":
                items[path.relative_to(folder).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    visit(folder)
    return items


def integrity():
    found = inventory(ROOT)
    expected = {}
    for line in (ROOT/"SHA256SUMS").read_text(encoding="ascii").splitlines():
        digest,rel = line.split("  ")
        ensure(rel not in expected and re.fullmatch("[a-f0-9]{64}",digest))
        expected[rel] = digest
    ensure(found==expected)
    ensure(found["configs/risk_lock_v2.json"]=="2d394530fd59660890feb0247c5fc64c2dafd5b87e643a8b79742d078a47da45")
    code = {k:v for k,v in found.items() if k.endswith(".py")}
    ensure(json.loads((ROOT/"configs/implementation.json").read_bytes())==code)
    return len(found)+1


def verify(frozen=None):
    from verijoin.summaries import MODELS,SOURCES,derive,read_pinned
    from verijoin.statistics import verify as panel
    from verijoin import join_verifier as j, pipeline, projector
    pins = json.loads((ROOT/"data_manifest/sources.json").read_bytes())
    ensure(set(pins)==set(SOURCES) and all(re.fullmatch("[a-f0-9]{64}",v) for v in pins.values()))
    protocol = json.loads((ROOT/"configs/protocol.json").read_bytes())
    ensure(protocol["decoder"]==pipeline.PROTOCOL and protocol["draft_source"]==projector.START)
    ensure(protocol["cap"]=={"draft":768,"check":1024,"repair":768} and protocol["retries"]==0)
    ensure(protocol["probe"]=={k:getattr(j,k) for k in ("SAMPLE","SCAN","MIN_N","SUPPORT","MAX_EDGES","EDGE_MS","TOTAL_MS")})
    folder = ROOT/"results_summary"
    if frozen is not None:
        inputs = {rel:read_pinned(frozen,rel,pins[rel]) for rel in SOURCES}
        outputs = dict(derive(inputs))
        ensure(outputs.keys()=={path.name for path in folder.iterdir()})
        for rel,data in outputs.items():
            ensure((folder/rel).read_bytes()==data)
    suite = unittest.defaultTestLoader.discover(str(ROOT/"tests"))
    result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
    ensure(result.wasSuccessful() and result.testsRun>=19 and not result.skipped)
    return dict(scope="Offline aggregate reconstruction and table-free fictional tests",
                tests=result.testsRun,source_digests=len(pins),live_requests=0,
                panels=[panel(folder,model) for model in MODELS])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--frozen",type=Path,help="Explicit local frozen v1 root")
    args = cli.parse_args()
    count = integrity()
    report = verify(args.frozen)
    ensure(report==json.loads((ROOT/"SELF_CHECK.json").read_bytes()))
    ensure(count==integrity())
    for model in report["panels"]:
        print(model["model"],model["estimates"],"estimates,",model["comparisons"],"contrasts,",
              model["m1"],"M1 records,",model["physical"],"physical,",model["logical"],"logical calls")
        for key,x in model["paired"].items():
            print(f'  {key:3} {100*x["effect"]:+.4f} pp [{100*x["low"]:+.4f}, {100*x["high"]:+.4f}] '
                  f'macro {100*x["macro"]:+.4f} p={x["p"]} Holm={x["adjusted"] or "n/a"}')
    print("PASS",count,"files,",report["tests"],"tests,",
          report["source_digests"] if args.frozen is not None else 0,"external files checked")


if __name__=="__main__":
    try:
        main()
    except Exception:
        sys.exit("Verification failed. Check files, aggregate consistency, dependencies and source access.")

