"""The Column-Hiding Baseline and VeriJoin share a draft. Only offline model replies are preset."""
import json

from verijoin import run
from verijoin.projector import _hits, Rejected
from .build_demo_db import ACCOUNTS, DATABASE, OWNERS, TICKETS

CASES = {
    "analyst": ("Restricted Analyst", "Unlinked primary keys",
                "List each ticket number and its customer company, in ticket order.",
                {"accounts": ["account_no", "company"], "tickets": ["ticket_no", "subject"]}),
    "viewer": ("Restricted Viewer", "Missing filter",
               "How many seats belong to customers on the priority plan?",
               {"accounts": ["account_no", "company", "seats"]}),
    "manager": ("Authorized Manager", "Status recovery",
                "List open tickets with their company and assigned agent, in ticket order.",
                {"accounts": "*", "tickets": "*", "agents": "*"}),
}
DRAFTS = {
    "analyst": ("SELECT t.ticket_no, a.company FROM tickets t "
                "JOIN accounts a ON t.ticket_no = a.account_no ORDER BY t.ticket_no"),
    "viewer": "SELECT SUM(seats) AS total_seats FROM accounts",
    "manager": ("SELECT t.ticket_no, a.company, g.agent FROM tickets t "
                "JOIN accounts a ON t.customer_ref = a.account_no "
                "JOIN agents g ON t.assignee_ref = g.staff_no "
                "WHERE t.state_code = 'open' ORDER BY t.ticket_no"),
}
REVIEWS = {
    "analyst": ("KEEP", "NONE", "", ["C1", "C3"]),
    "viewer": ("REFUSE", "MISSING_CONDITION", "No permitted plan filter", ["C3"]),
    "manager": ("KEEP", "NONE", "", ["C1", "C2", "C5", "C6", "C7", "C9", "C10", "C11"]),
}


def offline(case):
    def reply(stage, messages):
        if stage == "draft":
            return DRAFTS[case]
        if stage == "audit":
            decision, issue, note, ids = REVIEWS[case]
            return json.dumps(dict(decision=decision, issue_type=issue, missing_or_wrong=note,
                                   visible_col_ids=ids))
        if stage == "refine" and case == "manager":
            return DRAFTS[case].replace("'open'", "'OPN'")
        raise ValueError("No fixture for this stage")
    return reply


def compare(case, model=None, question=None, *, grants=None, enable_repair=False,
            compare_draft=True, ablation=False, sample=None):
    role, _, preset, default = CASES.get(case, (case, "", "", {}))
    policy = default if grants is None else grants
    if model is None:
        sample = case if sample is None else sample
        if sample not in CASES or (question is not None and question != CASES[sample][2]):
            raise Rejected("Offline mode requires an unchanged question")
        preset = CASES[sample][2]
    protected = set()
    # Reject guesses of restricted fixture labels before they can be echoed.
    for table, field, rows, pos in (("accounts", "plan_code", ACCOUNTS, 2),
                                    ("accounts", "company", ACCOUNTS, 1),
                                    ("tickets", "state_code", TICKETS, 4),
                                    ("tickets", "subject", TICKETS, 1),
                                    ("agents", "agent", OWNERS, 1)):
        if policy.get(table) != "*" and field not in policy.get(table, []):
            protected.update(row[pos].casefold() for row in rows)
    if _hits(protected, question or preset):
        raise Rejected()
    reply = model or offline(sample)

    def safe_reply(stage, messages):
        if model is None and stage == "audit" and "WITHHELD" in messages[1]["content"]:
            return json.dumps(dict(decision="REFUSE", issue_type="MISSING_COLUMN",
                                   missing_or_wrong="Required fields unavailable", visible_col_ids=[]))
        text = reply(stage, messages)
        return "" if _hits(protected, text) else text

    result = run(DATABASE, role, policy, question or preset, safe_reply, compare=compare_draft,
                 enable_repair=enable_repair, ablation=ablation)
    if ablation and model is None and sample == "viewer" and case == "viewer" and policy == default:
        # Only the synthetic aggregate is public. Never attach source rows to a prompt.
        result["reference_total"] = sum(seats for _, _, code, seats in ACCOUNTS if code == "P7")
    if _hits(protected, json.dumps(result)):
        raise Rejected()
    return result
