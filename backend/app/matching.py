"""Deterministic team matching. Pure functions: no database, no AI, no clock.

Times are day-of-week (0=Monday .. 6=Sunday) plus minutes since midnight, IST wall clock.
"""
from dataclasses import dataclass, field

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

RULE_TEXT = (
    "A student qualifies for a role when their profile lists every skill the role requires. "
    "Full match: they are available for the whole working window. "
    "Partial match: they overlap only part of it, shown separately with the exact overlap. "
    "The captain and current members are excluded, one student fills at most one role, and the "
    "combination that fills the most distinct roles wins. Ties are broken by profile evidence "
    "(preferred role, relevant experience) and shared hours. All times are India Standard Time."
)

_SKILL_ALIASES = {
    "react.js": "react", "reactjs": "react", "js": "javascript", "ts": "typescript",
    "pitch": "pitching", "presentation": "pitching", "presenting": "pitching",
    "ml": "machine learning", "ui/ux": "figma", "node": "node.js", "nodejs": "node.js",
    "postgres": "sql", "postgresql": "sql",
}


@dataclass
class Student:
    id: int
    name: str
    skills: list[str] = field(default_factory=list)
    preferred_roles: list[str] = field(default_factory=list)
    experience: str = ""
    availability: list[tuple[int, int, int]] = field(default_factory=list)  # (day, start, end)
    stars: int = 0            # reputation: stars earned from approved tasks
    tasks_done: int = 0       # how many approved tasks those stars came from


@dataclass
class Role:
    id: int | None          # None = a role named in the request that is not saved on the project
    name: str
    required_skills: list[str] = field(default_factory=list)


# ---------- formatting -------------------------------------------------------

def fmt_time(minute: int, suffix: bool = True) -> str:
    hour, mins = divmod(minute, 60)
    text = f"{hour % 12 or 12}" + (f":{mins:02d}" if mins else "")
    return f"{text} {'AM' if hour % 24 < 12 else 'PM'}" if suffix else text


def fmt_range(start: int, end: int) -> str:
    same_half = (start < 720) == (end < 720)
    return f"{fmt_time(start, not same_half)}–{fmt_time(end)}"


def fmt_window(day: int, start: int, end: int) -> str:
    return f"{DAYS[day]} {fmt_range(start, end)}"


def fmt_hours(minutes: int) -> str:
    hours = minutes / 60
    text = f"{hours:.1f}".rstrip("0").rstrip(".")
    return f"{text} hour" + ("" if hours == 1 else "s")


def norm_skill(skill: str) -> str:
    key = " ".join(skill.lower().split())
    return _SKILL_ALIASES.get(key, key)


# ---------- building blocks ---------------------------------------------------

def overlap_intervals(availability, day: int, start: int, end: int) -> list[tuple[int, int]]:
    """Parts of the window [start, end) on `day` the student is available, merged."""
    parts = sorted((max(s, start), min(e, end)) for d, s, e in availability
                   if d == day and min(e, end) > max(s, start))
    merged: list[tuple[int, int]] = []
    for s, e in parts:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def availability_label(availability) -> str:
    slots = sorted(availability)
    return ", ".join(fmt_window(d, s, e) for d, s, e in slots) if slots else "no availability listed"


def _first_sentence(text: str) -> str:
    text = " ".join(text.split())
    for stop in (". ", "; ", "\n"):
        if stop in text:
            text = text.split(stop)[0]
    return text.rstrip(".")


def evaluate(role: Role, student: Student, day: int, start: int, end: int) -> dict | None:
    """How one student fits one role in one window. None if they lack a required skill."""
    have = {norm_skill(s): s for s in student.skills}
    matched = [have[norm_skill(req)] for req in role.required_skills if norm_skill(req) in have]
    if len(matched) < len(role.required_skills):
        return None

    window_minutes = end - start
    parts = overlap_intervals(student.availability, day, start, end)
    minutes = sum(e - s for s, e in parts)
    fit = "full" if minutes == window_minutes else "partial" if minutes > 0 else "none"
    overlap_label = ", ".join(fmt_window(day, s, e) for s, e in parts)

    role_words = role.name.lower()
    prefers = next((p for p in student.preferred_roles
                    if p.strip() and (p.lower() in role_words or role_words in p.lower()
                                      or p.lower().split()[0] in role_words)), None)
    exp_lower = student.experience.lower()
    relevant_exp = bool(student.experience.strip()) and any(
        norm_skill(req) in exp_lower or req.lower() in exp_lower for req in role.required_skills)

    # Profile evidence first, shared hours second (hours never outweigh a preferred role).
    score = len(matched) * 10 + (5 if prefers else 0) + (3 if relevant_exp else 0) + minutes / 60 * 0.5

    evidence = [f"Lists {_join(matched)}" if matched else "No specific skill required"]
    if prefers:
        evidence.append(f"Prefers the {prefers} role")
    if student.experience.strip():
        evidence.append(f"Experience: {_first_sentence(student.experience)}")
    if student.tasks_done:
        evidence.append(f"Reputation: {student.stars} stars from {student.tasks_done} approved "
                        f"task{'s' if student.tasks_done != 1 else ''} "
                        f"(average {student.stars / student.tasks_done:.1f} of 5)")
    if fit == "full":
        evidence.append(f"Available {fmt_window(day, start, end)} (whole session)")
    elif fit == "partial":
        evidence.append(f"Available {overlap_label} only: {fmt_hours(minutes)} of {fmt_hours(window_minutes)}")
    else:
        evidence.append(f"Not available {fmt_window(day, start, end)}; "
                        f"listed availability: {availability_label(student.availability)}")

    why = f"Lists {_join(matched)}" if matched else student.name
    if student.experience.strip():
        exp = _first_sentence(student.experience)
        why += f", {exp[0].lower() + exp[1:]}"
    if fit == "full":
        why += f", and is available {fmt_window(day, start, end)}."
    elif fit == "partial":
        why += f", but is available only {overlap_label} ({fmt_hours(minutes)}, {round(minutes * 100 / window_minutes)}% of the session)."
    else:
        why += f", but is not available then (free {availability_label(student.availability)})."

    return {
        "user_id": student.id,
        "name": student.name,
        "fit": fit,
        "overlap_minutes": minutes,
        "overlap_pct": round(minutes * 100 / window_minutes),
        "overlap_label": overlap_label,
        "overlap_parts": [{"start": s, "end": e} for s, e in parts],
        "matched_skills": matched,
        "reputation": {"stars": student.stars, "tasks": student.tasks_done,
                       "average": round(student.stars / student.tasks_done, 1) if student.tasks_done else None},
        "prefers_role": prefers,
        "availability_label": availability_label(student.availability),
        "evidence": evidence,
        "why": why,
        "score": round(score, 2),
    }


def _join(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _best_assignment(full_by_role: list[list[dict]]) -> list[dict | None]:
    """Pick at most one distinct student per role. Maximise roles filled, then total score.
    Exhaustive search; fine for hackathon-sized teams (a handful of roles)."""
    best: tuple[tuple[int, float], list[dict | None]] = ((-1, 0.0), [])

    def walk(i: int, used: set[int], chosen: list[dict | None], filled: int, score: float) -> None:
        nonlocal best
        if filled + (len(full_by_role) - i) < best[0][0]:
            return  # cannot beat the best number of roles filled
        if i == len(full_by_role):
            if (filled, score) > best[0]:
                best = ((filled, score), chosen[:])
            return
        for cand in full_by_role[i]:
            if cand["user_id"] not in used:
                used.add(cand["user_id"])
                chosen.append(cand)
                walk(i + 1, used, chosen, filled + 1, score + cand["score"])
                chosen.pop()
                used.discard(cand["user_id"])
        chosen.append(None)
        walk(i + 1, used, chosen, filled, score)
        chosen.pop()

    walk(0, set(), [], 0, 0.0)
    return best[1]


def _adjustment(role: Role, partial: list[dict], unavailable: list[dict], missing: list[str],
                taken: list[dict], day: int) -> dict:
    """A concrete next step for a role nobody can fill in this window."""
    if missing:
        return {"type": "relax_skill",
                "text": f"No student lists {_join(missing)}. Relax that requirement or recruit outside SquadSync."}
    if taken:
        names = _join([c["name"] for c in taken])
        return {"type": "shared_candidate",
                "text": f"{names} qualifies but is already proposed for another role. "
                        f"Decide which role matters more, or widen the requirements."}
    if partial:
        p = partial[0]
        first = p["overlap_parts"][0]
        return {"type": "shorten", "window": {"day": day, "start": first["start"], "end": first["end"]},
                "text": f"Shorten the session to {fmt_window(day, first['start'], first['end'])} and "
                        f"{p['name']} becomes a full match (today: {fmt_hours(p['overlap_minutes'])}, "
                        f"{p['overlap_pct']}% of the session)."}
    if unavailable:
        u = unavailable[0]
        return {"type": "move",
                "text": f"{u['name']} has the skills but is free {u['availability_label']}. "
                        f"Move the session to one of those times."}
    return {"type": "relax_skill", "text": "No student qualifies. Relax the requirements for this role."}


# ---------- the matcher -------------------------------------------------------

def find_matches(roles: list[Role], students: list[Student], day: int, start: int, end: int,
                 exclude_ids: set[int] | frozenset[int] = frozenset()) -> dict:
    """Match `students` against the roles a team still needs for one working window."""
    pool = sorted((s for s in students if s.id not in exclude_ids), key=lambda s: s.id)
    known_skills = {norm_skill(sk) for s in pool for sk in s.skills}

    per_role: list[dict[str, list[dict]]] = []
    for role in roles:
        buckets: dict[str, list[dict]] = {"full": [], "partial": [], "none": []}
        for student in pool:
            cand = evaluate(role, student, day, start, end)
            if cand:
                buckets[cand["fit"]].append(cand)
        for group in buckets.values():   # best first; id keeps the order repeatable
            group.sort(key=lambda c: (-c["score"], c["user_id"]))
        per_role.append(buckets)

    chosen = _best_assignment([b["full"] for b in per_role])
    assigned_ids = {c["user_id"] for c in chosen if c}

    out_roles = []
    for role, buckets, pick in zip(roles, per_role, chosen):
        alternates = [c for c in buckets["full"] if c["user_id"] not in assigned_ids]
        taken = [c for c in buckets["full"] if c["user_id"] in assigned_ids and c is not pick]
        missing = [req for req in role.required_skills if norm_skill(req) not in known_skills]
        out_roles.append({
            "role_id": role.id,
            "role_name": role.name,
            "required_skills": role.required_skills,
            "recommended": pick,
            "alternates": alternates,
            "partial": buckets["partial"],
            "unavailable": buckets["none"],
            "missing_skills": missing,
            "adjustment": None if pick else _adjustment(
                role, buckets["partial"], buckets["none"], missing, taken, day),
        })

    covered = sum(1 for r in out_roles if r["recommended"])
    return {
        "window": {"day": day, "start": start, "end": end, "minutes": end - start,
                   "label": fmt_window(day, start, end), "timezone": "IST"},
        "rule": RULE_TEXT,
        "roles": out_roles,
        "role_count": len(out_roles),
        "covered_count": covered,
        "all_covered": bool(out_roles) and covered == len(out_roles),
    }
