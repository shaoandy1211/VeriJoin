"""Compare the Column-Hiding Baseline and VeriJoin on a preset or local snapshot."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from demo.build_demo_db import DATABASE, build
from demo.provider import Provider
from demo.scenarios import CASES, compare
from verijoin import run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--example", choices=CASES)
    parser.add_argument("--db", type=Path, help="Existing standalone SQLite snapshot")
    parser.add_argument("--grants", type=Path, help="JSON object mapping allowed tables to columns")
    parser.add_argument("--question", help="Live mode sends authorized context to the configured provider")
    parser.add_argument("--repair", action="store_true", help="Enable one semantic repair")
    parser.add_argument("--ablation", action="store_true", help="Report all four shared-prefix policies")
    args = parser.parse_args()
    if args.example and not any((args.db, args.grants, args.question)):
        if not DATABASE.exists():
            build()
        return compare(args.example, enable_repair=args.repair, ablation=args.ablation)
    if args.example or not all((args.db, args.grants, args.question)):
        parser.error("Choose --example or supply --db, --grants and --question together.")
    policy = json.loads(args.grants.read_text(encoding="utf8"))
    if isinstance(policy, dict) and set(policy) == {"role", "grants"} and isinstance(policy["grants"], dict):
        policy = policy["grants"]
    return run(args.db.resolve(strict=True), "Local role", policy, args.question,
               Provider(), enable_repair=args.repair, compare=True, ablation=args.ablation)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), indent=2, allow_nan=False))
    except (ValueError, OSError, sqlite3.Error, RuntimeError):
        sys.exit("Check the snapshot, question, role policy and server environment.")
