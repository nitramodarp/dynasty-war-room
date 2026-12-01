"""Deterministic clinch math, so the model never guesses who has clinched.

Exhaustively enumerates every win/loss outcome of the remaining regular-season
games and checks a team's WORST case. Ties in record are always resolved
against the team being tested (the tiebreakers depend on points we can't
know), so a "clinched" label is only emitted when it holds no matter what.
Points-based seed (the sixth seed) is deliberately NOT used to clinch or
eliminate anyone.
"""
from itertools import product


def compute_clinch(standings, remaining_weeks, byes=2, spots=5, max_games=16):
    """standings: dicts with roster_id, team_name, wins, ties, division (or None).
    remaining_weeks: list of weeks, each a list of (roster_id_a, roster_id_b).
    Returns {"notes": [...], "by_team": {team_name: [labels]}} or None if the
    schedule is incomplete."""
    games = [g for wk in remaining_weeks for g in wk]
    if not games or len(games) > max_games:
        return None
    teams = {t["roster_id"]: t for t in standings}
    if any(a not in teams or b not in teams for a, b in games):
        return None
    base = {rid: t["wins"] + 0.5 * t.get("ties", 0) for rid, t in teams.items()}
    divisional = any(t.get("division") is not None for t in standings)
    ids = list(teams)

    ok_spot = {rid: True for rid in ids}
    ok_bye = {rid: True for rid in ids}
    ok_div = {rid: True for rid in ids}

    for outcome in product((0, 1), repeat=len(games)):
        w = dict(base)
        for (a, b), r in zip(games, outcome):
            w[a if r == 0 else b] += 1
        if divisional:
            divs = {}
            for rid in ids:
                divs.setdefault(teams[rid]["division"], []).append(rid)
            leader_w = {d: max(w[r] for r in rs) for d, rs in divs.items()}
        for rid in ids:
            mine = w[rid]
            if divisional:
                d = teams[rid]["division"]
                mates = [r for r in divs[d] if r != rid]
                is_winner = all(mine > w[r] for r in mates)
                rivals = sum(1 for dd, lw in leader_w.items() if dd != d and lw >= mine)
                above = sum(1 for r in ids if r != rid and w[r] >= mine)
                if not is_winner:
                    ok_div[rid] = False
                    ok_bye[rid] = False
                    if above > 3:
                        ok_spot[rid] = False
                else:
                    if rivals > byes - 1:
                        ok_bye[rid] = False
            else:
                above = sum(1 for r in ids if r != rid and w[r] >= mine)
                if above + 1 > spots:
                    ok_spot[rid] = False
                if above + 1 > byes:
                    ok_bye[rid] = False

    by_team, notes = {}, []
    for rid in ids:
        name = teams[rid]["team_name"].strip()
        labels = []
        if ok_div[rid] and divisional:
            labels.append("clinched its division title")
        if ok_bye[rid]:
            labels.append("clinched a first-round bye")
            labels.append("clinched a playoff spot")
        elif ok_spot[rid] or (divisional and ok_div[rid]):
            labels.append("clinched a playoff spot")
        if labels:
            by_team[name] = labels
            notes.append(f"{name} has " + " and ".join(labels) + ".")
    return {"notes": notes, "by_team": by_team,
            "games_remaining": len(games), "bye_slots": byes}
