"""Minimal Python example. Run from the package root with python -B -m demo.example."""
from demo.build_demo_db import DATABASE, build
from demo.scenarios import CASES, offline
from verijoin import run


if __name__ == "__main__":
    if not DATABASE.exists():
        build()
    role, _, question, grants = CASES["manager"]
    response = run(DATABASE, role, grants, question, offline("manager"),
                   enable_repair=False, compare=True)
    print(response["result"])
