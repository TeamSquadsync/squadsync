"""Fictional demo data. Everything created here is flagged is_demo=1.

reset_demo() deletes only is_demo rows (and what hangs off them) and re-creates them,
so real accounts and projects in the same database are left alone.
"""
import json
import sqlite3

from .db import now, tx
from .security import hash_password

DEMO_PASSWORD = "demo1234"
MON, TUE, WED, THU, FRI, SAT, SUN = range(7)


def _h(hour: float) -> int:
    return int(hour * 60)


# name, email, skills, preferred roles, experience, availability [(day, start hour, end hour)]
STUDENTS = [
    ("Aarav Mehta", "aarav@squadsync.demo", ["Python", "FastAPI", "SQL"], ["Backend developer"],
     "Built a FastAPI payments sandbox for a college fintech club.",
     [(SAT, 14, 18), (SUN, 14, 18), (WED, 18, 20)]),
    ("Kabir Malhotra", "kabir@squadsync.demo", ["React", "JavaScript", "CSS"], ["Frontend developer"],
     "Built a React expense-tracker dashboard with charts.",
     [(SAT, 14, 18)]),
    ("Ananya Iyer", "ananya@squadsync.demo", ["React", "TypeScript", "Tailwind"], ["Frontend developer"],
     "Built a React analytics dashboard for the college fest.",
     [(SUN, 14, 18)]),
    ("Meera Nair", "meera@squadsync.demo", ["Pitching", "Storytelling", "Market research"], ["Pitch lead"],
     "Won best pitch at the campus startup weekend.",
     [(SAT, 14, 18), (SUN, 14, 18)]),
    ("Rohan Verma", "rohan@squadsync.demo", ["React", "HTML", "CSS"], ["Frontend developer"],
     "Built a React landing page for a student NGO.",
     [(SUN, 15, 17)]),
    ("Zoya Khan", "zoya@squadsync.demo", ["Pitching", "Figma", "Copywriting"], ["Pitch lead", "UI/UX designer"],
     "Presented the winning idea at a design sprint.",
     [(FRI, 17, 20), (SUN, 10, 13)]),
    ("Dev Kapoor", "dev@squadsync.demo", ["Kotlin", "Android", "Firebase"], ["Android developer"],
     "Published a campus bus-tracker app in Kotlin.",
     [(FRI, 17, 20), (SAT, 10, 13)]),
    ("Sara Thomas", "sara@squadsync.demo", ["Figma", "UX research", "Illustration"], ["UI/UX designer"],
     "Designed the Figma prototype for a mess-menu app.",
     [(FRI, 17, 20), (SUN, 10, 13)]),
    ("Ishaan Rao", "ishaan@squadsync.demo", ["Python", "Machine Learning", "Pandas"], ["Data analyst"],
     "Trained a model that forecasts hostel electricity use.",
     [(SUN, 10, 13), (WED, 18, 20)]),
    ("Neha Joshi", "neha@squadsync.demo", ["Product management", "Market research", "Excel"], ["Product lead"],
     "Ran user interviews for a peer-lending idea.",
     [(SAT, 10, 13), (THU, 18, 20)]),
]

# name, goal, category, captain email, join code, (day, start, end),
# roles [(name, required skills, email of member filling it or None)]
PROJECTS = [
    ("FinPulse", "A student budgeting demo that turns UPI spends into weekly insights", "Fintech",
     "aarav@squadsync.demo", "FINPULSE-2026", (SAT, 14, 18),
     [("Backend developer", ["Python"], "aarav@squadsync.demo"),
      ("Frontend developer", ["React"], None),
      ("Pitch lead", ["Pitching"], None)]),
    ("CampusCart", "Buy and sell second-hand books and gear inside the hostel", "Campus commerce",
     "dev@squadsync.demo", "CAMPUSCART-2026", (FRI, 17, 20),
     [("Android developer", ["Kotlin"], "dev@squadsync.demo"),
      ("UI/UX designer", ["Figma"], None),
      ("Backend developer", ["Python"], None)]),
    ("GreenGrid", "Forecast hostel electricity use and nudge students to save power", "Sustainability",
     "ishaan@squadsync.demo", "GREENGRID-2026", (SUN, 10, 13),
     [("Data analyst", ["Python", "Machine Learning"], "ishaan@squadsync.demo"),
      ("UI/UX designer", ["Figma"], "sara@squadsync.demo"),
      ("Frontend developer", ["React"], None)]),
    ("ChainLedger", "A tamper-proof ledger for club funds on a test blockchain", "Fintech",
     "neha@squadsync.demo", "CHAINLEDGER-2026", (SAT, 10, 13),
     [("Product lead", ["Product management"], "neha@squadsync.demo"),
      ("Smart-contract developer", ["Solidity"], None),      # the skill no student lists
      ("Frontend developer", ["React"], None)]),
]


# A finished project from last semester, so the demo students have a contribution history.
# (title, assignee email, stars or None if still open, captain's note)
PAST_PROJECT = ("LabLink", "Book lab equipment slots without a paper register (finished last semester)",
                "Campus tools", "neha@squadsync.demo", "LABLINK-2025", (THU, 18, 20),
                [("Product lead", ["Product management"], "neha@squadsync.demo"),
                 ("Frontend developer", ["React"], "kabir@squadsync.demo"),
                 ("UI developer", ["React"], "ananya@squadsync.demo"),
                 ("Pitch lead", ["Pitching"], "meera@squadsync.demo"),
                 ("QA tester", ["HTML"], "rohan@squadsync.demo")])
PAST_TASKS = [
    ("Build the booking calendar screen", "kabir@squadsync.demo", 5, "Shipped a day early."),
    ("Connect the calendar to the slots API", "kabir@squadsync.demo", 4, "Worked, needed one fix after review."),
    ("Design system and shared components", "ananya@squadsync.demo", 5, "Clean and reusable."),
    ("Equipment detail page", "ananya@squadsync.demo", 5, ""),
    ("Final demo pitch and slides", "meera@squadsync.demo", 5, "Won the department showcase."),
    ("User interviews with lab assistants", "meera@squadsync.demo", 4, ""),
    ("One-page handout for judges", "meera@squadsync.demo", 5, ""),
    ("Test the booking flow on three phones", "rohan@squadsync.demo", 3, "Done, but two days late."),
    ("Write the bug report template", "rohan@squadsync.demo", None, ""),
]


def demo_accounts() -> list[dict]:
    notes = {"aarav@squadsync.demo": "Captain of FinPulse",
             "kabir@squadsync.demo": "React, Saturday 2–6 PM only",
             "ananya@squadsync.demo": "React, Sunday 2–6 PM only",
             "meera@squadsync.demo": "Pitch, both sessions",
             "rohan@squadsync.demo": "React, Sunday 3–5 PM (partial)",
             "zoya@squadsync.demo": "Pitch + design, other hours"}
    return [{"name": s[0], "email": s[1], "password": DEMO_PASSWORD, "note": notes.get(s[1], "")}
            for s in STUDENTS]


def _insert_demo(conn: sqlite3.Connection) -> None:
    ids: dict[str, int] = {}
    password_hash = hash_password(DEMO_PASSWORD)     # one hash reused: these are public demo logins
    for name, email, skills, roles, experience, slots in STUDENTS:
        cur = conn.execute(
            "INSERT INTO users(email, password_hash, name, skills, preferred_roles, experience, is_demo, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,1,?,?)",
            (email, password_hash, name, json.dumps(skills), json.dumps(roles), experience, now(), now()))
        ids[email] = cur.lastrowid
        conn.executemany("INSERT INTO availability(user_id, day, start_min, end_min) VALUES (?,?,?,?)",
                         [(ids[email], d, _h(s), _h(e)) for d, s, e in slots])
    project_ids: dict[str, int] = {}
    for name, goal, category, captain, code, (day, start, end), roles in PROJECTS + [PAST_PROJECT]:
        cur = conn.execute(
            "INSERT INTO projects(name, goal, category, captain_id, join_code, work_day, work_start, work_end, "
            "is_demo, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,1,?,?)",
            (name, goal, category, ids[captain], code, day, _h(start), _h(end), now(), now()))
        project_ids[name] = cur.lastrowid
        for position, (role, skills, member) in enumerate(roles):
            conn.execute(
                "INSERT INTO project_roles(project_id, name, required_skills, filled_by, filled_at, filled_via, "
                "position) VALUES (?,?,?,?,?,?,?)",
                (cur.lastrowid, role, json.dumps(skills), ids.get(member), now() if member else None,
                 ("captain" if member == captain else "seed") if member else None, position))


    # Contribution history: approved tasks with stars on the finished project.
    past, captain = project_ids[PAST_PROJECT[0]], ids[PAST_PROJECT[3]]
    for index, (title, member, stars, note) in enumerate(PAST_TASKS):
        done = f"2026-09-{10 + index:02d}T12:00:00Z"
        conn.execute(
            "INSERT INTO tasks(project_id, title, assignee_id, created_by, status, stars, review_note, approved_by, "
            "created_at, submitted_at, approved_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (past, title, ids[member], captain, "approved" if stars else "open", stars, note,
             captain if stars else None, "2026-09-01T09:00:00Z", done if stars else None,
             done if stars else None, done))


def seed_if_empty(conn: sqlite3.Connection) -> bool:
    if conn.execute("SELECT 1 FROM users WHERE is_demo = 1 LIMIT 1").fetchone():
        return False
    with tx(conn):
        _insert_demo(conn)
    return True


def reset_demo(conn: sqlite3.Connection) -> dict:
    with tx(conn):
        # Deleting demo projects and users cascades to their roles, invitations, notifications,
        # sessions and assistant runs. A demo user's slot on a non-demo project is simply reopened.
        conn.execute("DELETE FROM projects WHERE is_demo = 1")
        conn.execute("DELETE FROM users WHERE is_demo = 1")
        _insert_demo(conn)
    return {"reset": True, "users": len(STUDENTS), "projects": len(PROJECTS) + 1}
