"""Deterministic playoff bracket for the weekly newsletter.

Both leagues run the same six-team, three-round, FIXED bracket (no reseeding),
confirmed from the Sleeper bracket screens:

    Round 1 (playoff_start):      3 v 6, 4 v 5      (seeds 1 and 2 have byes)
    Round 2 (semifinals):         1 v winner(4 v 5), 2 v winner(3 v 6)
    Round 3 (championship):       winner of each semifinal

The seeds are frozen at the end of the regular season (story_state), so
nothing here depends on how Sleeper counts playoff games in W-L records.
Winners come from each week's actual Sleeper matchup points, never from the
model. Sleeper's own bracket endpoint is used only as a cross-check.
"""

ROUND_LABELS = {1: "first round", 2: "semifinals", 3: "championship"}
N_ROUNDS = 3


def phase_for(week_recapped, playoff_start):
    if week_recapped < playoff_start - 1:
        return None
    if week_recapped == playoff_start - 1:
        return "regular_season_final"
    if week_recapped <= playoff_start + N_ROUNDS - 1:
        return "playoffs"
    return "season_over"


def seeds_from_playoff_picture(pp):
    """Seed order (1..6) as a list of team dicts, from compute_playoff_picture
    output. Handles both the divisional (redraft) and flat (dynasty) shapes."""
    if pp.get("division_winners_seeds_1_to_3") is not None:
        seeds = list(pp["division_winners_seeds_1_to_3"]) + list(pp.get("next_best_record_seeds_4_to_5") or [])
    else:
        seeds = list(pp.get("seeds_1_to_5_by_record") or [])
    sixth = pp.get("sixth_seed_by_points")
    if sixth:
        seeds.append(sixth)
    return seeds


def _games():
    """Fixed bracket as data. 'a'/'b' are seed numbers (1-based) or
    ('W', game_id) for the winner of an earlier game."""
    return [
        {"id": "R1A", "round": 1, "a": 3, "b": 6},
        {"id": "R1B", "round": 1, "a": 4, "b": 5},
        {"id": "R2A", "round": 2, "a": 1, "b": ("W", "R1B")},
        {"id": "R2B", "round": 2, "a": 2, "b": ("W", "R1A")},
        {"id": "R3", "round": 3, "a": ("W", "R2A"), "b": ("W", "R2B")},
    ]


def game_result(week_matchups, a, b, seed_of):
    """Result of a game between roster ids a and b from that week's Sleeper
    matchups list. Returns None unless both teams are present AND were paired
    with each other (same matchup_id) — a pairing mismatch means the real
    bracket differs from the derived one, and we refuse to guess."""
    by_roster = {m["roster_id"]: m for m in week_matchups}
    ma, mb = by_roster.get(a), by_roster.get(b)
    if not ma or not mb:
        return None
    if ma.get("matchup_id") is None or ma.get("matchup_id") != mb.get("matchup_id"):
        return None
    pa, pb = float(ma.get("points") or 0), float(mb.get("points") or 0)
    if pa == pb and pa == 0:
        return None  # not played yet
    tie = pa == pb
    if pa > pb or (tie and seed_of[a] < seed_of[b]):
        w, l, pw, pl = a, b, pa, pb
    else:
        w, l, pw, pl = b, a, pb, pa
    return {"winner": w, "loser": l, "winner_points": round(pw, 2),
            "loser_points": round(pl, 2), "margin": round(pw - pl, 2), "tie": tie}


def build_playoffs(seeds, standings_by_id, week_recapped, playoff_start,
                   get_week_matchups, team_name_of):
    """seeds: list of roster ids in seed order (seed 1 first).
    standings_by_id: roster_id -> final regular-season standings entry.
    get_week_matchups(week) -> Sleeper matchups list for that week.
    Returns the `playoffs` section of the raw data, or None if not applicable."""
    if len(seeds) != 6:
        return None
    phase = phase_for(week_recapped, playoff_start)
    if phase is None:
        return None
    seed_of = {rid: i + 1 for i, rid in enumerate(seeds)}
    rec = lambda rid: "{}-{}".format(standings_by_id[rid]["wins"], standings_by_id[rid]["losses"]) \
        if rid in standings_by_id else ""
    team = lambda rid: {"seed": seed_of[rid], "team_name": team_name_of(rid), "record": rec(rid)}

    round_recapped = 0 if phase == "regular_season_final" else min(week_recapped - playoff_start + 1, N_ROUNDS)
    if phase == "season_over":
        round_recapped = N_ROUNDS

    games = _games()
    winners, games_recapped, unresolved = {}, [], []
    eliminated_by_round = {}

    def resolve(slot):
        if isinstance(slot, int):
            return seeds[slot - 1]
        return winners.get(slot[1])

    for r in range(1, round_recapped + 1):
        week_matchups = get_week_matchups(playoff_start + r - 1)
        for g in [x for x in games if x["round"] == r]:
            a, b = resolve(g["a"]), resolve(g["b"])
            if a is None or b is None:
                unresolved.append(f"{g['id']}: teams not known")
                continue
            res = game_result(week_matchups, a, b, seed_of)
            if not res:
                unresolved.append(f"{g['id']}: {team_name_of(a)} vs {team_name_of(b)} not found as a paired game")
                continue
            winners[g["id"]] = res["winner"]
            eliminated_by_round.setdefault(r, []).append(res["loser"])
            games_recapped.append({
                "round": r, "round_label": ROUND_LABELS[r],
                "winner": {**team(res["winner"]), "points": res["winner_points"]},
                "loser": {**team(res["loser"]), "points": res["loser_points"]},
                "margin": res["margin"],
                "tiebreak_used": res["tie"],
            })

    eliminated = [rid for lst in eliminated_by_round.values() for rid in lst]
    champion = winners.get("R3")

    # Teams that have not played yet in the bracket but are still alive (byes).
    alive_ids = [rid for rid in seeds if rid not in eliminated]
    if champion is not None:
        alive_ids = [champion]

    next_round = round_recapped + 1
    next_games = []
    if next_round <= N_ROUNDS and champion is None:
        for g in [x for x in games if x["round"] == next_round]:
            a, b = resolve(g["a"]), resolve(g["b"])
            entry = {"round": next_round, "round_label": ROUND_LABELS[next_round]}
            if a is not None and b is not None:
                entry["teams"] = [team(a), team(b)]
            else:
                entry["teams"] = [team(x) for x in (a, b) if x is not None]
                entry["pending"] = "opponent decided by an earlier game that has no confirmed result"
            next_games.append(entry)

    bye_ids = seeds[:2]
    later = []
    if phase == "regular_season_final":
        t = lambda s: f"the {s} seed ({team_name_of(seeds[s - 1])})"
        later = [
            f"Second round (semifinals): {t(1)} plays the winner of the 4 v 5 game; {t(2)} plays the winner of the 3 v 6 game.",
            "Championship: the two semifinal winners meet. The bracket is fixed and does not reseed.",
        ]
    elif next_round == 2 and champion is None:
        later = ["Championship: the two semifinal winners meet."]

    return {
        "phase": phase,
        "round_recapped": round_recapped or None,
        "round_recapped_label": ROUND_LABELS.get(round_recapped),
        "next_round": next_round if (next_round <= N_ROUNDS and champion is None) else None,
        "next_round_label": ROUND_LABELS.get(next_round) if (next_round <= N_ROUNDS and champion is None) else None,
        "bracket_note": "Six-team fixed bracket, no reseeding: 3 v 6 and 4 v 5 in round 1 (seeds 1 and 2 have byes); "
                        "1 plays the 4/5 winner and 2 plays the 3/6 winner in round 2; the winners meet in the championship.",
        "seeds": [team(rid) for rid in seeds],
        "bye_teams": [team(rid) for rid in bye_ids],
        "games_recapped": [g for g in games_recapped if g["round"] == round_recapped],
        "earlier_rounds_results": [g for g in games_recapped if g["round"] < round_recapped],
        "next_round_games": next_games,
        "later_rounds": later,
        "alive_teams": [team(rid) for rid in alive_ids],
        "eliminated_this_round": [team(rid) for rid in eliminated_by_round.get(round_recapped, [])],
        "eliminated_all": [team(rid) for rid in eliminated],
        "champion": team(champion) if champion is not None else None,
        "unresolved": unresolved,
        "playoff_roster_ids": list(seeds),
        "_game_pairs_by_round": {  # for annotating matchups (internal, stripped before writing)
            r: [[resolve(g["a"]), resolve(g["b"])] for g in games if g["round"] == r]
            for r in range(1, round_recapped + 1)
        },
    }


def annotate_recap_matchups(matchups_recap, playoffs):
    """Flag each recap matchup as a playoff game (both teams in a bracket game
    that round) or not (consolation / bye-adjacent). Returns the playoff-only list."""
    r = playoffs.get("round_recapped")
    pairs = (playoffs.get("_game_pairs_by_round") or {}).get(r, []) if r else []
    in_game = {rid for pair in pairs for rid in pair if rid is not None}
    label = playoffs.get("round_recapped_label")
    out = []
    for m in matchups_recap:
        is_po = bool(r) and m["roster_id"] in in_game
        m["playoff_game"] = is_po
        if is_po:
            m["playoff_round"] = label
            out.append(m)
    return out


def bracket_cross_check(api_bracket, playoffs, seeds):
    """Compare Sleeper's winners_bracket (if it was fetched) with the derived
    pairings. Returns a short status string. Never raises."""
    try:
        if not api_bracket:
            return "unavailable (no bracket returned by Sleeper)"
        derived = {}
        for g in _games():
            if g["round"] == 1:
                derived.setdefault(1, set()).add(frozenset((seeds[g["a"] - 1], seeds[g["b"] - 1])))
        got = {frozenset((m["t1"], m["t2"])) for m in api_bracket
               if m.get("r") == 1 and m.get("t1") and m.get("t2")}
        if not got:
            return "unavailable (round 1 pairings not populated)"
        if got == derived[1]:
            return "matches Sleeper's round 1 pairings"
        return f"DIFFERS from Sleeper's round 1 pairings: sleeper={sorted(map(sorted, got))} derived={sorted(map(sorted, derived[1]))}"
    except Exception as e:  # pragma: no cover
        return f"unavailable ({e})"
