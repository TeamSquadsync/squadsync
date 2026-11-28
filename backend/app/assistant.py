"""The bounded concierge.

It can do exactly two things, both implemented here as plain functions ("tools"):
  find_team_matches  -> runs matching.py against stored profiles
  draft_invitations  -> creates editable drafts (never sends)

Demo mode: a small deterministic parser decides the tool arguments.
Live mode: Gemini decides the tool arguments. Either way the same tools run, and every
name, number and reason shown to the captain comes from the tool results, not the model.
"""
import json
import re
import sqlite3
import uuid

from fastapi import HTTPException

from . import gemini, groq, invitations, repo
from .config import settings
from .db import now
from .matching import DAYS, Role, find_matches, fmt_hours, fmt_range, fmt_window

# Roles the demo parser understands. Seeded projects use the same names.
ROLE_CATALOG = [
    {"key": "frontend", "name": "Frontend developer", "skills": ["React"],
     "pattern": r"react\w*|front[\s-]?end|web developer|ui developer",
     "task": "first screen wired to one real API call"},
    {"key": "pitch", "name": "Pitch lead", "skills": ["Pitching"],
     "pattern": r"pitch\w*|present(?:er|ation|ing)?|storytell\w*",
     "task": "problem statement and a three-slide story"},
    {"key": "backend", "name": "Backend developer", "skills": ["Python"],
     "pattern": r"back[\s-]?end|python|fastapi|api developer",
     "task": "API skeleton and data model"},
    {"key": "design", "name": "UI/UX designer", "skills": ["Figma"],
     "pattern": r"design\w*|ux|figma", "task": "wireframes for the main flow"},
    {"key": "data", "name": "Data analyst", "skills": ["Machine Learning"],
     "pattern": r"data (?:scien\w+|analy\w+)|machine learning|ml engineer",
     "task": "first look at the dataset"},
    {"key": "android", "name": "Android developer", "skills": ["Kotlin"],
     "pattern": r"android|kotlin|mobile developer", "task": "app shell running on a phone"},
    {"key": "blockchain", "name": "Smart-contract developer", "skills": ["Solidity"],
     "pattern": r"solidity|blockchain|smart[\s-]?contract\w*|web3", "task": "contract skeleton on a testnet"},
]

_DAY_PATTERNS = [r"mon(?:day)?", r"tue(?:s|sday)?", r"wed(?:nesday)?", r"thu(?:r|rs|rsday)?",
                 r"fri(?:day)?", r"sat(?:urday)?", r"sun(?:day)?"]
_ANY_DAY = "(?:" + "|".join(_DAY_PATTERNS) + ")"
_TIME_RE = re.compile(
    r"(?<![\d:])(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*(?:-|–|—|to|until|till)\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?(?![\d:])",
    re.I)
_COVERED_RE = re.compile(
    r"\bi(?:'m| am)? (?:already |can |will )?(?:handl\w+|cover\w+|do(?:ing)?|tak\w+ care of)\b"
    r"|\bi already\b|\bi've got\b|\bi'll (?:handle|cover|do)\b", re.I)
_DRAFT_RE = re.compile(r"\b(draft\w*|invit\w+|write (?:an? |the )?(?:intro\w*|message))\b", re.I)


# ---------- demo-mode interpretation -----------------------------------------

def _catalog_keys(text: str) -> list[str]:
    return [c["key"] for c in ROLE_CATALOG if re.search(rf"\b(?:{c['pattern']})\b", text, re.I)]


def _catalog(key: str) -> dict:
    return next(c for c in ROLE_CATALOG if c["key"] == key)


def _minutes(hour: int, minute: int, half: str | None) -> int:
    if half:
        hour = hour % 12 + (12 if half == "pm" else 0)
    return hour * 60 + minute


def parse_time_range(text: str) -> tuple[int, int] | None:
    m = _TIME_RE.search(text)
    if not m:
        return None
    h1, m1, h2, m2 = int(m[1]), int(m[2] or 0), int(m[4]), int(m[5] or 0)
    half1, half2 = (m[3] or "").lower() or None, (m[6] or "").lower() or None
    if max(h1, h2) > 24 or max(m1, m2) > 59:
        return None
    if half1 is None and half2 is None:
        if h1 < 8 and h2 <= 12:              # "2 to 6": students mean the afternoon
            half1 = half2 = "pm"
    elif half1 is None:
        half1 = half2
        if _minutes(h1, m1, half1) >= _minutes(h2, m2, half2):   # "11 to 2 pm"
            half1 = "am" if half2 == "pm" else "pm"
    elif half2 is None:
        half2 = half1
        if _minutes(h2, m2, half2) <= _minutes(h1, m1, half1):   # "10 am to 1"
            half2 = "pm" if half1 == "am" else "am"
    start, end = _minutes(h1, m1, half1), _minutes(h2, m2, half2)
    return (start, end) if 0 <= start < end <= 1440 else None


def parse_day(text: str) -> int | None:
    # "Sunday instead of Saturday" / "not Saturday": drop the day being replaced.
    cleaned = re.sub(rf"\b(?:instead of|rather than|not|from)\s+(?:on\s+)?{_ANY_DAY}\b", " ", text, flags=re.I)
    found = [(m.start(), i) for i, pat in enumerate(_DAY_PATTERNS)
             for m in re.finditer(rf"\b{pat}\b", cleaned, re.I)]
    return max(found)[1] if found else None      # last one mentioned wins ("Saturday to Sunday")


def parse_goal(text: str) -> dict:
    """Free text -> {needed role keys, covered role keys, day, start, end, wants_draft}."""
    needed, covered = [], []
    for clause in re.split(r"[.;!?\n]+|\bbut\b", text):
        target = covered if _COVERED_RE.search(clause) else needed
        target.extend(k for k in _catalog_keys(clause) if k not in target)
    hours = parse_time_range(text)
    return {
        "needed": [k for k in needed if k not in covered],
        "covered": covered,
        "day": parse_day(text),
        "start": hours[0] if hours else None,
        "end": hours[1] if hours else None,
        "wants_draft": bool(_DRAFT_RE.search(text)),
    }


# ---------- shared between demo and live -------------------------------------

def resolve_roles(project: dict, requested: list[dict]) -> tuple[list[dict], list[str]]:
    """Map requested roles onto the project's saved roles where possible."""
    roles, notes = [], []
    for req in requested:
        name = (req.get("name") or "").strip()
        skills = [s for s in (req.get("required_skills") or []) if str(s).strip()]
        name_keys = set(_catalog_keys(name))
        keys = name_keys or {k for s in skills for k in _catalog_keys(str(s))}
        match, best = None, (0, 0)
        for pr in project["roles"]:
            same_skill = {s.lower() for s in skills} & {s.lower() for s in pr["required_skills"]}
            # Same name beats same kind of role, which beats a shared skill.
            strength = (3 if pr["name"].lower() == name.lower()
                        else 2 if keys & set(_catalog_keys(pr["name"]))
                        else 1 if same_skill and not name_keys else 0)
            rank = (strength, 0 if pr["filled_by"] else 1)      # prefer an open slot
            if strength and rank > best:
                match, best = pr, rank
        if match and match["filled_by"]:
            notes.append(f"{match['name']} is already filled by {match['member_name']}, so I left it out.")
            continue
        if match:
            entry = {"role_id": match["id"], "name": match["name"], "required_skills": match["required_skills"]}
        else:
            if not skills and keys:
                skills = _catalog(sorted(keys)[0])["skills"]
            if not name:
                continue
            entry = {"role_id": None, "name": name[:60], "required_skills": skills}
            notes.append(f"{entry['name']} is not a saved role on {project['name']} yet. "
                         f"Add it to the project before inviting anyone for it.")
        if not any(r["name"].lower() == entry["name"].lower() for r in roles):
            roles.append(entry)
    return roles, notes


def build_interpretation(project: dict, requested_roles: list[dict] | None, day, start, end,
                         prev: dict | None, covered_notes: list[str] | None = None) -> dict:
    """Fill gaps from the previous turn, then from the project. Records every assumption."""
    notes = list(covered_notes or [])
    if requested_roles:
        roles, role_notes = resolve_roles(project, requested_roles)
        notes += role_notes
    elif prev:
        # Re-resolve last turn's roles: one of them may have been filled since.
        roles, role_notes = resolve_roles(project, prev["roles"])
        notes += role_notes
    else:
        roles = [{"role_id": r["id"], "name": r["name"], "required_skills": r["required_skills"]}
                 for r in project["open_roles"]]
        if roles:
            notes.append(f"You named no roles, so I used {project['name']}'s open roles.")

    w = project["window"]
    if day is None:
        day = prev["day"] if prev else w["day"]
        if not prev:
            notes.append(f"You gave no day, so I used the project's saved day ({DAYS[w['day']]}).")
    if start is None or end is None:
        start, end = (prev["start"], prev["end"]) if prev else (w["start"], w["end"])
        if not prev:
            notes.append(f"You gave no hours, so I used the project's saved hours ({fmt_range(start, end)}).")

    return {"roles": roles, "day": day, "start": start, "end": end,
            "window_label": fmt_window(day, start, end), "timezone": "IST", "notes": notes,
            "differs_from_project": (day, start, end) != (w["day"], w["start"], w["end"]),
            "project_window_label": w["label"]}


def tool_find_team_matches(conn: sqlite3.Connection, project: dict, interp: dict) -> dict:
    """Tool 1. Reads the project, roster, profiles and availability; returns candidates + evidence."""
    roles = [Role(r["role_id"], r["name"], r["required_skills"]) for r in interp["roles"]]
    return find_matches(roles, repo.all_students(conn), interp["day"], interp["start"], interp["end"],
                        exclude_ids=repo.member_ids(project))


def _dropouts(prev_result: dict | None, result: dict) -> list[dict]:
    """Students who were a full match last turn and are not any more."""
    if not prev_result or prev_result["window"] == result["window"] and \
            [r["role_name"] for r in prev_result["roles"]] == [r["role_name"] for r in result["roles"]]:
        return []
    new_roles = {r["role_name"]: r for r in result["roles"]}
    out = []
    for old in prev_result["roles"]:
        new = new_roles.get(old["role_name"])
        if new is None:
            continue
        still_full = {c["user_id"] for c in ([new["recommended"]] if new["recommended"] else []) + new["alternates"]}
        for cand in ([old["recommended"]] if old["recommended"] else []) + old["alternates"]:
            if cand["user_id"] in still_full:
                continue
            partial = next((c for c in new["partial"] if c["user_id"] == cand["user_id"]), None)
            if partial:
                reason = (f"Overlaps only {partial['overlap_label']} "
                          f"({fmt_hours(partial['overlap_minutes'])}, {partial['overlap_pct']}%).")
            else:
                reason = (f"Free {cand['availability_label']} only, so there is no overlap with "
                          f"{result['window']['label']}.")
            out.append({"user_id": cand["user_id"], "name": cand["name"], "role_name": old["role_name"],
                        "was_recommended": bool(old["recommended"] and old["recommended"]["user_id"] == cand["user_id"]),
                        "previous_window": prev_result["window"]["label"],
                        "now": "partial" if partial else "unavailable", "reason": reason})
    return out


def _kickoff(project: dict, result: dict) -> list[dict]:
    """A 2-hour kickoff plan at the start of the working window (shorter if the window is)."""
    w = result["window"]
    total = min(120, w["minutes"])
    people = [(m["name"], m["role"]) for m in project["roster"]] + \
             [(r["recommended"]["name"], r["role_name"]) for r in result["roles"] if r["recommended"]]
    tasks = []
    for name, role in people:
        keys = _catalog_keys(role)
        task = _catalog(keys[0])["task"] if keys else "first deliverable for their role"
        tasks.append(f"{name.split()[0]}: {task}")
    plan = [
        (15, "Introductions and the goal", f"Everyone restates the goal: {project['goal'] or project['name']}."),
        (25, "Scope and role split", " · ".join(f"{n} — {r}" for n, r in people)),
        (60, "First build sprint", " · ".join(tasks)),
        (20, "Check-in and next steps", "Show what works, list blockers, agree who does what before the next session."),
    ]
    blocks, cursor = [], w["start"]
    for share, title, detail in plan:
        length = round(share * total / 120)
        blocks.append({"start": cursor, "end": cursor + length, "label": fmt_range(cursor, cursor + length),
                       "title": title, "detail": detail})
        cursor += length
    return blocks


def decorate(project: dict, result: dict, prev_result: dict | None) -> dict:
    """Pick the result path: full proposal, or near-miss view."""
    result["view"] = "full_proposal" if result["all_covered"] else "near_miss"
    result["dropouts"] = _dropouts(prev_result, result)
    result["partials"] = [{"role_name": r["role_name"], **c} for r in result["roles"] for c in r["partial"]]
    result["uncovered"] = [{"role_name": r["role_name"], "required_skills": r["required_skills"],
                            "missing_skills": r["missing_skills"], "adjustment": r["adjustment"]}
                           for r in result["roles"] if not r["recommended"]]
    result["kickoff"] = _kickoff(project, result) if result["all_covered"] else None
    result["current_team"] = [{"name": m["name"], "role": m["role"], "is_captain": m["is_captain"]}
                              for m in project["roster"]]
    return result


def demo_narrative(result: dict) -> tuple[str, str]:
    label = result["window"]["label"]
    picks = [f"{r['recommended']['name']} as {r['role_name']}" for r in result["roles"] if r["recommended"]]
    if not result["roles"]:
        return ("This project has no open roles to match.", "Add a role to the project to keep recruiting.")
    if result["all_covered"]:
        text = f"For {label}, every role you asked for can be covered: {'; '.join(picks)}."
        step = ("Tick the people you want and choose Draft invitations. "
                "Nothing is sent until you approve each draft yourself.")
    else:
        text = (f"For {label}, {result['covered_count']} of {result['role_count']} roles can be covered"
                + (f": {'; '.join(picks)}." if picks else "."))
        gaps = [f"{u['role_name']}: {u['adjustment']['text']}" for u in result["uncovered"]]
        text += " Not covered — " + " ".join(gaps)
        step = ("Adjust the time or the requirement for the uncovered role and run it again, "
                "or draft invitations for the roles that are covered.")
    for d in result["dropouts"]:
        text += f" {d['name']} was a match for {d['previous_window']} but dropped out: {d['reason']}"
    for p in result["partials"]:
        text += (f" {p['name']} is only a partial match for {p['role_name']}: {p['overlap_label']} "
                 f"({fmt_hours(p['overlap_minutes'])}, {p['overlap_pct']}% of the session).")
    return text, step


# ---------- live mode ----------------------------------------------------------

_SYSTEM = """You are SquadSync's team-building concierge for a student hackathon captain.
You have exactly two tools and may do nothing else:
- find_team_matches: the ONLY source of truth about who fits a role and when they are free.
- draft_invitations: prepares editable drafts. It does not send anything. You cannot send invitations;
  only the captain can, with a separate approval button.
Rules:
- Call find_team_matches before recommending anyone. Never invent students, skills, hours or counts;
  repeat only facts returned by the tools.
- Do not look for roles the captain says they already cover.
- Day and hours: if the context has a "current_request", keep its window unless the captain changes it.
  Otherwise, if the captain gives no day or hours, use the project's saved window. If something essential
  is missing from both the request and the context, ask ONE short question instead of calling a tool.
- If the captain changes the roles, day or time, call find_team_matches again with the new values.
- Call draft_invitations only when the captain explicitly asks to draft or invite, and only for
  candidates listed as full matches. When "current_request" already lists the full matches, call
  draft_invitations directly with their user_id; do not search again first.
- If the captain asks you to send, explain that you cannot: they approve each draft themselves.
- Partial matches are never fully available: state their exact overlap.
- Answer in plain text without Markdown, under 100 words: the role split, why each person fits, and
  the next step. Never show internal IDs. Write times the way the tools do, for example "Sunday 2–6 PM"."""

_TOOLS = [
    {"name": "find_team_matches",
     "description": "Match students against the roles the team still needs for one working window. "
                    "Returns candidate IDs, role coverage, evidence, partial overlaps and gaps.",
     "parameters": {"type": "object", "properties": {
         "roles": {"type": "array", "description": "Roles to find. Omit to use the project's open roles.",
                   "items": {"type": "object", "properties": {
                       "name": {"type": "string"},
                       "required_skills": {"type": "array", "items": {"type": "string"}}},
                       "required": ["name"]}},
         "day": {"type": "string", "enum": DAYS},
         "start_time": {"type": "string", "description": "24-hour HH:MM, IST"},
         "end_time": {"type": "string", "description": "24-hour HH:MM, IST"}}}},
    {"name": "draft_invitations",
     "description": "Create editable invitation drafts for full-match candidates. Sends nothing.",
     "parameters": {"type": "object", "properties": {
         "candidates": {"type": "array", "items": {"type": "object", "properties": {
             "user_id": {"type": "integer"},
             "role_name": {"type": "string"},
             "personal_note": {"type": "string", "description": "Optional single friendly sentence."}},
             "required": ["user_id", "role_name"]}}},
         "required": ["candidates"]}},
]


def _hhmm(value) -> int | None:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(value or ""))
    return int(m[1]) * 60 + int(m[2]) if m and int(m[1]) <= 24 and int(m[2]) < 60 else None


def _compact(result: dict) -> dict:
    """What the model gets back: enough to explain, nothing it could misuse."""
    def brief(c):
        rep = c["reputation"]
        return {"user_id": c["user_id"], "name": c["name"], "why": c["why"],
                "reputation": (f"{rep['stars']} stars from {rep['tasks']} approved tasks" if rep["tasks"]
                               else "no approved tasks yet")}
    return {
        "window": result["window"]["label"] + " IST", "all_roles_covered": result["all_covered"],
        "roles": [{"role_name": r["role_name"], "required_skills": r["required_skills"],
                   "recommended_full_match": brief(r["recommended"]) if r["recommended"] else None,
                   "other_full_matches": [brief(c) for c in r["alternates"]],
                   "partial_matches": [{"name": c["name"], "overlap": c["overlap_label"],
                                        "percent_of_session": c["overlap_pct"]} for c in r["partial"]],
                   "skilled_but_unavailable": [{"name": c["name"], "free": c["availability_label"]}
                                               for c in r["unavailable"]],
                   "skills_no_student_lists": r["missing_skills"],
                   "suggested_adjustment": r["adjustment"]["text"] if r["adjustment"] else None}
                  for r in result["roles"]],
        "dropped_out_since_last_run": [{"name": d["name"], "reason": d["reason"]} for d in result["dropouts"]],
    }


def _run_live(conn, user, project: dict, text: str, prev: dict | None, prev_result: dict | None) -> dict:
    state: dict = {"interp": None, "result": None, "drafts": None, "trace": []}

    def execute(name: str, args: dict) -> dict:
        if name == "find_team_matches":
            day = DAYS.index(args["day"]) if args.get("day") in DAYS else None
            interp = build_interpretation(project, args.get("roles") or None, day,
                                          _hhmm(args.get("start_time")), _hhmm(args.get("end_time")), prev)
            if interp["start"] >= interp["end"]:
                return {"error": "end_time must be after start_time"}
            result = decorate(project, tool_find_team_matches(conn, project, interp), prev_result)
            state.update(interp=interp, result=result)
            state["trace"].append({"tool": name, "args": {"roles": [r["name"] for r in interp["roles"]],
                                                          "window": interp["window_label"]}})
            return _compact(result)
        if name == "draft_invitations":
            interp = state["interp"] or prev
            if not interp:
                return {"error": "Call find_team_matches first."}
            by_name = {r["name"].lower(): r["role_id"] for r in interp["roles"]}
            picks = [{"role_id": by_name.get(str(c.get("role_name", "")).lower()), "user_id": c.get("user_id"),
                      "note": c.get("personal_note", "")} for c in args.get("candidates") or []]
            out = invitations.draft_invitations(conn, user, project, picks,
                                                interp["day"], interp["start"], interp["end"])
            state["drafts"] = out
            state["trace"].append({"tool": name, "args": {"candidates": len(picks)}})
            return {"drafts_created": [{"to": d["to_name"], "role": d["role_name"]} for d in out["drafts"]],
                    "skipped": [s["reason"] for s in out["skipped"]],
                    "sent": 0, "note": "Nothing was sent. The captain must approve each draft."}
        return {"error": f"Unknown tool {name}"}

    context = {
        "project": {"name": project["name"], "goal": project["goal"], "saved_window": project["window"]["label"],
                    "current_team": [{"name": m["name"], "role": m["role"]} for m in project["roster"]],
                    "open_roles": [{"name": r["name"], "required_skills": r["required_skills"]}
                                   for r in project["open_roles"]]},
        # What the captain is currently looking at, so "make it Sunday" or "draft one for Ananya" works.
        "current_request": ({
            "window": prev["window_label"],
            "roles": [{"role_name": r["role_name"],
                       "full_matches": [{"user_id": c["user_id"], "name": c["name"]}
                                        for c in ([r["recommended"]] if r["recommended"] else []) + r["alternates"]]}
                      for r in prev_result["roles"]],
        } if prev and prev_result else None),
    }
    provider = groq if settings.assistant_provider == "groq" else gemini
    answer = provider.run_tool_loop(
        _SYSTEM, f"Context (from the app database):\n{json.dumps(context)}\n\nCaptain says: {text}",
        _TOOLS, execute)
    return {**state, "answer": answer}


# ---------- entry point ----------------------------------------------------------

def mode_info() -> dict:
    live = settings.assistant_mode == "live"
    name, model = (("Groq", settings.groq_model) if settings.assistant_provider == "groq"
                   else ("Gemini", settings.gemini_model))
    return {"mode": settings.assistant_mode, "provider": settings.assistant_provider,
            "label": f"Live · {name} ({model})" if live else "Demo mode · no AI key",
            "detail": (f"{name} interprets your goal and chooses tool arguments. Matching is still done by app code."
                       if live else
                       "Key-free demo: a deterministic parser reads your goal. Matching, drafting, approval and "
                       "the database are the real ones.")}


def last_run(conn, user_id: int, project_id: int, conversation_id: str | None):
    if not conversation_id:
        return None
    return conn.execute("SELECT * FROM assistant_runs WHERE conversation_id = ? AND user_id = ? AND project_id = ? "
                        "ORDER BY id DESC LIMIT 1", (conversation_id, user_id, project_id)).fetchone()


def handle_message(conn: sqlite3.Connection, user: sqlite3.Row, project: dict, text: str,
                   conversation_id: str | None, overrides: dict | None, force_demo: bool) -> dict:
    if project["captain_id"] != user["id"]:
        raise HTTPException(403, "Only the captain can use the assistant for this project")
    run = last_run(conn, user["id"], project["id"], conversation_id)
    prev = json.loads(run["interpretation"]) if run else None
    prev_result = json.loads(run["result"]) if run else None
    conversation_id = conversation_id if run else uuid.uuid4().hex
    text = (text or "").strip()
    overrides = overrides or {}
    mode = "demo" if force_demo or settings.assistant_mode == "demo" else "live"
    response = {"conversation_id": conversation_id, "mode": mode, "question": None, "drafts": None,
                "interpretation": prev, "result": None, "narrative": "", "next_step": "", "tool_calls": []}

    if overrides or mode == "demo":
        # Deterministic path. Corrections made on the interpretation chips always take this path:
        # the captain already told us exactly what they mean, so there is nothing to interpret.
        parsed = parse_goal(text) if text else {"needed": [], "covered": [], "day": None, "start": None,
                                                "end": None, "wants_draft": False}
        requested = overrides.get("roles") or [
            {"name": _catalog(k)["name"], "required_skills": _catalog(k)["skills"]} for k in parsed["needed"]]
        covered = [f"You said you already cover {_catalog(k)['name'].lower()}, so I did not look for one."
                   for k in parsed["covered"]]
        day = overrides.get("day", parsed["day"])
        start = overrides.get("start", parsed["start"])
        end = overrides.get("end", parsed["end"])
        interp = build_interpretation(project, requested or None, day, start, end, prev, covered)
        response["interpretation"] = interp
        if not (0 <= interp["start"] < interp["end"] <= 1440):
            raise HTTPException(422, "The session must end after it starts")
        if not interp["roles"]:
            response["question"] = "Which role do you still need for this project?"
            response["narrative"] = " ".join(interp["notes"])
            return response
        result = decorate(project, tool_find_team_matches(conn, project, interp), prev_result)
        response["tool_calls"].append({"tool": "find_team_matches",
                                       "args": {"roles": [r["name"] for r in interp["roles"]],
                                                "window": interp["window_label"]}})
        response["narrative"], response["next_step"] = demo_narrative(result)
        if parsed["wants_draft"]:
            picks = [{"role_id": r["role_id"], "user_id": r["recommended"]["user_id"]}
                     for r in result["roles"] if r["recommended"] and r["role_id"]]
            response["drafts"] = invitations.draft_invitations(
                conn, user, project, picks, interp["day"], interp["start"], interp["end"])
            response["tool_calls"].append({"tool": "draft_invitations", "args": {"candidates": len(picks)}})
            response["next_step"] = "Review each draft, edit it if you like, then approve it to send."
    else:
        if not text:
            raise HTTPException(422, "Type or speak a goal first")
        try:
            live = _run_live(conn, user, project, text, prev, prev_result)
        except gemini.ProviderError as exc:
            raise HTTPException(502, {"message": str(exc), "offer_demo": True,
                                      "hint": "The live assistant failed. You can run this request in demo mode."})
        response["tool_calls"] = live["trace"]
        response["drafts"] = live["drafts"]
        if live["result"] is None and live["drafts"] is not None and prev_result is not None:
            # It drafted from the proposal already on screen: keep showing that proposal.
            response.update(result=prev_result, narrative=live["answer"],
                            next_step="Review each draft, edit it if you like, then approve it to send.")
            return response
        if live["result"] is None:
            # No tool was needed: a question back to the captain, or a plain answer such as "I cannot send".
            response["question"] = live["answer"] or "Could you say which roles and which session you mean?"
            return response
        interp, result = live["interp"], live["result"]
        response["interpretation"] = interp
        response["narrative"] = live["answer"]
        response["next_step"] = demo_narrative(result)[1]

    response["result"] = result
    conn.execute("INSERT INTO assistant_runs(conversation_id, user_id, project_id, mode, user_text, "
                 "interpretation, result, created_at) VALUES (?,?,?,?,?,?,?,?)",
                 (conversation_id, user["id"], project["id"], mode, text, json.dumps(interp),
                  json.dumps(result), now()))
    return response
