"""Rebuild only the synthetic fixture with python -B demo/build_demo_db.py."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile

DATABASE = Path(__file__).with_name("enterprise_demo.sqlite")
COMPANIES = ("Aster Works", "Birch Relay", "Cobalt Bay", "Dune Lab", "Ember Grid",
             "Fennel Studio", "Granite Arc", "Harbor Forge", "Indigo Lane", "Juniper Systems")
AGENTS = ("Mira", "Ellis", "Nico", "Sana", "Tariq", "Rue")
SUBJECTS = ("Seat allocation", "Invoice export", "Workspace migration", "Usage report",
            "Renewal date", "Access review", "Sync delay", "Email routing", "Archive request",
            "Order tracking", "Sign-in help", "Dashboard view", "Team transfer", "Queue rules",
            "Billing cycle", "Language settings", "Calendar import", "Usage alerts")
ACCOUNTS = [(1001+i, name, ("P7", "S4", "S4")[i % 3], 20+7*i)
            for i, name in enumerate(COMPANIES)]
OWNERS = list(enumerate(AGENTS, 301))
TICKETS = [(1004+i, title, 1001+(i*3+2) % 10, 301+(i*5+2) % 6,
            ("OPN", "CLS", "HLD", "CLS")[i % 4])
           for i, title in enumerate(SUBJECTS)]


def build():
    """Create from scratch, then replace the fixture atomically."""
    with tempfile.TemporaryDirectory(dir=DATABASE.parent) as folder:
        target = Path(folder) / DATABASE.name
        with closing(sqlite3.connect(target)) as con, con:
            con.executescript("""
                PRAGMA foreign_keys=ON;
                CREATE TABLE accounts (
                    account_no INTEGER PRIMARY KEY, company TEXT NOT NULL,
                    plan_code TEXT NOT NULL, seats INTEGER NOT NULL);
                CREATE TABLE agents (staff_no INTEGER PRIMARY KEY, agent TEXT NOT NULL);
                CREATE TABLE tickets (
                    ticket_no INTEGER PRIMARY KEY, subject TEXT NOT NULL,
                    customer_ref INTEGER NOT NULL REFERENCES accounts(account_no),
                    assignee_ref INTEGER NOT NULL REFERENCES agents(staff_no),
                    state_code TEXT NOT NULL);
            """)
            con.executemany("INSERT INTO accounts VALUES (?,?,?,?)", ACCOUNTS)
            con.executemany("INSERT INTO agents VALUES (?,?)", OWNERS)
            con.executemany("INSERT INTO tickets VALUES (?,?,?,?,?)", TICKETS)
        target.replace(DATABASE)
    return DATABASE


if __name__ == "__main__":
    print(build().name)
