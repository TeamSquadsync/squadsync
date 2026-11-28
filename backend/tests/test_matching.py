"""Unit tests for the pure matching rules (no database)."""
from app.assistant import parse_goal
from app.matching import Role, Student, find_matches, fmt_window

SAT, SUN = 5, 6
PM2, PM3, PM5, PM6 = 14 * 60, 15 * 60, 17 * 60, 18 * 60

CAPTAIN = Student(1, "Aarav", ["Python"], [], "", [(SAT, PM2, PM6), (SUN, PM2, PM6)])
KABIR = Student(2, "Kabir", ["React"], ["Frontend developer"], "Built a React dashboard.", [(SAT, PM2, PM6)])
ANANYA = Student(3, "Ananya", ["React"], ["Frontend developer"], "Built a React dashboard.", [(SUN, PM2, PM6)])
MEERA = Student(4, "Meera", ["Pitching"], ["Pitch lead"], "Won best pitch.", [(SAT, PM2, PM6), (SUN, PM2, PM6)])
ROHAN = Student(5, "Rohan", ["React"], [], "", [(SUN, PM3, PM5)])
EVERYONE = [CAPTAIN, KABIR, ANANYA, MEERA, ROHAN]

FRONTEND = Role(10, "Frontend developer", ["React"])
PITCH = Role(11, "Pitch lead", ["Pitching"])


def names(result, role_name, bucket="recommended"):
    role = next(r for r in result["roles"] if r["role_name"] == role_name)
    value = role[bucket]
    if bucket == "recommended":
        return value["name"] if value else None
    return [c["name"] for c in value]


def test_formatting():
    assert fmt_window(SUN, PM2, PM6) == "Sunday 2–6 PM"
    assert fmt_window(SAT, 11 * 60, PM2) == "Saturday 11 AM–2 PM"
    assert fmt_window(SAT, 10 * 60, 12 * 60) == "Saturday 10 AM–12 PM"
    assert fmt_window(SAT, 14 * 60 + 30, PM6) == "Saturday 2:30–6 PM"


def test_saturday_picks_kabir_and_meera():
    result = find_matches([FRONTEND, PITCH], EVERYONE, SAT, PM2, PM6, exclude_ids={1})
    assert names(result, "Frontend developer") == "Kabir"
    assert names(result, "Pitch lead") == "Meera"
    assert result["all_covered"]
    assert names(result, "Frontend developer", "partial") == []


def test_sunday_switches_react_keeps_pitch_and_shows_partial():
    result = find_matches([FRONTEND, PITCH], EVERYONE, SUN, PM2, PM6, exclude_ids={1})
    assert names(result, "Frontend developer") == "Ananya"
    assert names(result, "Pitch lead") == "Meera"
    frontend = result["roles"][0]
    rohan = frontend["partial"][0]
    assert (rohan["name"], rohan["overlap_minutes"], rohan["overlap_pct"]) == ("Rohan", 120, 50)
    assert rohan["overlap_label"] == "Sunday 3–5 PM"
    assert rohan["fit"] == "partial" and "Rohan" not in names(result, "Frontend developer", "alternates")
    assert names(result, "Frontend developer", "unavailable") == ["Kabir"]


def test_missing_skill_is_a_gap_with_adjustment():
    result = find_matches([Role(None, "Smart-contract developer", ["Solidity"])], EVERYONE, SAT, PM2, PM6)
    role = result["roles"][0]
    assert role["recommended"] is None and role["missing_skills"] == ["Solidity"]
    assert role["adjustment"]["type"] == "relax_skill"
    assert not result["all_covered"]


def test_partial_only_role_suggests_shorter_window():
    result = find_matches([FRONTEND], [ROHAN], SUN, PM2, PM6)
    adj = result["roles"][0]["adjustment"]
    assert adj["type"] == "shorten" and adj["window"] == {"day": SUN, "start": PM3, "end": PM5}


def test_captain_and_members_are_excluded():
    result = find_matches([Role(12, "Backend developer", ["Python"])], EVERYONE, SAT, PM2, PM6, exclude_ids={1})
    assert result["roles"][0]["recommended"] is None


def test_one_student_is_not_assigned_two_roles_and_more_roles_win():
    # Dana qualifies for both roles; Eli only for frontend. Filling both roles needs Dana on pitch.
    dana = Student(1, "Dana", ["React", "Pitching"], ["Frontend developer"], "Built a React app.", [(SAT, PM2, PM6)])
    eli = Student(2, "Eli", ["React"], [], "", [(SAT, PM2, PM6)])
    result = find_matches([FRONTEND, PITCH], [dana, eli], SAT, PM2, PM6)
    assert names(result, "Frontend developer") == "Eli"
    assert names(result, "Pitch lead") == "Dana"
    assert result["covered_count"] == 2


def test_shared_candidate_leaves_second_role_as_gap():
    dana = Student(1, "Dana", ["React", "Pitching"], [], "", [(SAT, PM2, PM6)])
    result = find_matches([FRONTEND, PITCH], [dana], SAT, PM2, PM6)
    picked = [r["recommended"]["name"] for r in result["roles"] if r["recommended"]]
    assert picked == ["Dana"] and result["covered_count"] == 1
    gap = next(r for r in result["roles"] if not r["recommended"])
    assert gap["adjustment"]["type"] == "shared_candidate"


def test_tie_break_prefers_profile_evidence():
    plain = Student(1, "Plain", ["React"], [], "", [(SAT, PM2, PM6)])
    strong = Student(2, "Strong", ["React"], ["Frontend developer"], "Built a React dashboard.", [(SAT, PM2, PM6)])
    result = find_matches([FRONTEND], [plain, strong], SAT, PM2, PM6)
    assert names(result, "Frontend developer") == "Strong"
    assert names(result, "Frontend developer", "alternates") == ["Plain"]


def test_split_availability_merges_into_full_match():
    split = Student(1, "Split", ["React"], [], "", [(SAT, PM2, 16 * 60), (SAT, 16 * 60, PM6)])
    assert names(find_matches([FRONTEND], [split], SAT, PM2, PM6), "Frontend developer") == "Split"


def test_goal_parser_reads_the_spec_example():
    parsed = parse_goal("I already handle Python and backend. Find a React developer and someone to pitch "
                        "for my fintech demo on Sunday from 2 to 6 PM.")
    assert parsed["needed"] == ["frontend", "pitch"] and parsed["covered"] == ["backend"]
    assert (parsed["day"], parsed["start"], parsed["end"]) == (SUN, PM2, PM6)


def test_goal_parser_day_changes_and_times():
    assert parse_goal("Change Saturday to Sunday")["day"] == SUN
    assert parse_goal("Sunday instead of Saturday")["day"] == SUN
    assert parse_goal("make it sat 11 to 2 pm")["start"] == 11 * 60
    assert parse_goal("10 am to 1 pm on friday")["end"] == 13 * 60
    assert parse_goal("change only the day to sunday")["needed"] == []
