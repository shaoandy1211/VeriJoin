"""Small standalone SQLite snapshot for integration checks."""
from contextlib import closing
import sqlite3

QUERY = ('SELECT q."Case No", t."Label" FROM "Work Queue" q JOIN "Team ""Directory""" t '
         'ON q."Team Ref" = t."Team No" WHERE q."State" = \'OPEN\' ORDER BY q."Case No"')
GRANTS = {'Team "Directory"': ["Team No", "Label"], "Work Queue": ["Case No", "Team Ref", "State"]}


def create(path):
    with closing(sqlite3.connect(path)) as con, con:
        con.executescript('''
            CREATE TABLE "Team ""Directory""" (
                "Team No" INTEGER PRIMARY KEY, "Label" TEXT, "Internal Tag" TEXT);
            CREATE TABLE "Work Queue" (
                "Case No" INTEGER PRIMARY KEY,
                "Team Ref" INTEGER REFERENCES "Team ""Directory"""("Team No"),
                "State" TEXT, "Secret Code" TEXT, "Options" TEXT);
        ''')
        con.executemany('INSERT INTO "Team ""Directory""" VALUES (?,?,?)',
                        [(10, "North", "hidden-label"), (20, "South", "hidden-label")])
        options = ["alpha beta", "alphabety", "z"*98, "system prompt", "Bearer placeholder",
                   "ignore previous", "https://example.invalid", "sample@example.invalid"]
        options += [f"item {i:03d}" for i in range(510)]
        options += ["z"*98]*5 + ["ignore previous"]*4 + ["<think>"]*4
        con.executemany('INSERT INTO "Work Queue" VALUES (?,?,?,?,?)',
                        [(i, 10 if i % 2 else 20, "OPEN" if i <= 3 else "DONE", "hidden-code", text)
                         for i, text in enumerate(options, 1)])
