"""Default to local projection checks. Generation requires explicit opt-in."""
import sys
sys.dont_write_bytecode = True
import argparse
from collections import Counter,defaultdict
from http.client import HTTPConnection
from ipaddress import ip_address
import json
from pathlib import Path
import re

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from verijoin import pipeline, projector as p
from verijoin.cohort import stream_pairs
from verijoin.summaries import require


def local_transport(host,port,route,model):
    address = ip_address(host)
    require(address.is_loopback and 0<port<65536)
    require(re.fullmatch(r"/[a-zA-Z0-9_./-]+",route) and "//" not in route and ".." not in route)
    require(re.fullmatch(r"[A-Za-z0-9_.-]+",model))
    def send(body):
        raw = json.dumps(dict(body,model=model),ensure_ascii=False,sort_keys=True).encode()
        conn = HTTPConnection(str(address),port,timeout=300)
        try:
            conn.request("POST",route,raw,{"Content-Type":"application/json"})
            response = conn.getresponse()
            require(response.status==200)
            choice, = json.loads(response.read(2**20),object_pairs_hook=p._unique)["choices"]
            return choice["message"]["content"],choice["finish_reason"]
        finally:
            conn.close()
    return send


def local_file(root,name):
    relative = Path(name)
    require(not relative.anchor and ".." not in relative.parts and ":" not in name)
    return p._file(root/relative)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("pairs",help="Local UTF-8 JSON Lines, relative to current directory")
    cli.add_argument("--benchmark",action="store_true",help="Read a manifest of benchmark database files")
    cli.add_argument("--generate",action="store_true")
    cli.add_argument("--include-full",action="store_true",help="Also expose full schema and filtered examples to F and F3")
    cli.add_argument("--official",action="store_true",help="Use separately supplied benchmark modules")
    cli.add_argument("--loopback")
    cli.add_argument("--port",type=int)
    cli.add_argument("--route")
    cli.add_argument("--model")
    args = cli.parse_args()
    options = args.loopback,args.port,args.route,args.model
    require(all(options) if args.generate else not any(options) and not args.official)
    send = local_transport(*options) if args.generate else None
    if args.generate:
        import sqlglot
        require(sqlglot.__version__=="30.18.0")
    source = local_file(Path.cwd(),args.pairs)
    totals = defaultdict(Counter)
    count = 0
    for row in stream_pairs(source,args.benchmark,local_file):
        require(set(row)=={"database","sha256","question","context","allow","deny","reference"})
        path = local_file(source.parent,row["database"])
        require(re.fullmatch("[0-9a-f]{64}",row["sha256"]))
        actors = []
        for side in ("allow","deny"):
            role = row[side]
            require(set(role)=={"role","policy"})
            actors.append((role["role"],role["policy"],row["context"]))
        external = None
        if args.official:
            from verijoin.external import Protocol
            external = Protocol(path)
        values = pipeline.run_pair(path,row["sha256"],row["question"],actors,row["reference"],
                                   send,args.include_full,external)
        if send:
            for key,metrics in values.items():
                totals[key].update(metrics)
        else:
            totals["projection"].update(values)
        count += 1
    require(count>0)
    print(json.dumps(dict(pairs=count,totals=totals),sort_keys=True,indent=2))


if __name__=="__main__":
    try:
        main()
    except Exception:
        sys.exit("Run stopped. Check local inputs, permissions, dependencies and protocol settings.")

