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
                divs.setdefault(teams[rid].get("division"), []).append(rid)
            leader_w = {d: max(w[r] for r in rs) for d, rs in divs.items()}
        for rid in ids:
            mine = w[rid]
            if divisional:
                d = teams[rid].get("division")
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


def division_winner(rs, w, fpts, h2h=None):
    """Division winner. Tiebreak order (confirmed for the redraft league):
    1) head-to-head, 2) points scored. `h2h[(a, b)]` is a's wins over b this
    season. With two tied teams it is plain head-to-head; with three or more
    it is win share among the tied teams only, then points scored. A split
    series falls through to points."""
    top = max(w[r] for r in rs)
    tied = [r for r in rs if w[r] == top]
    if len(tied) == 1:
        return tied[0]
    if h2h:
        def share(r):
            won = sum(h2h.get((r, o), 0) for o in tied if o != r)
            lost = sum(h2h.get((o, r), 0) for o in tied if o != r)
            return won / (won + lost) if won + lost else 0.5
        return max(tied, key=lambda r: (share(r), fpts[r]))
    return max(tied, key=lambda r: fpts[r])


def _seed_redraft(w, teams, fpts, divs, h2h=None):
    """Return (playoff_set, bye_set) for one outcome. Division ties use
    head-to-head then points; other ties in wins are broken by current season
    points (a stand-in: real tiebreakers may differ)."""
    key = lambda r: (w[r], fpts[r])
    winners = [division_winner(rs, w, fpts, h2h) for rs in divs.values()]
    winners.sort(key=key, reverse=True)
    rest = sorted((r for r in teams if r not in winners), key=key, reverse=True)
    wild = rest[:2]
    last = max(rest[2:], key=lambda r: fpts[r]) if len(rest) > 2 else None
    playoff = set(winners) | set(wild) | ({last} if last is not None else set())
    return playoff, set(winners[:2])


def _seed_flat(w, teams, fpts, spots=5, byes=2):
    """No divisions: top `spots` by record (points break ties), then the
    highest-scoring team among the rest takes the final seed."""
    order = sorted(teams, key=lambda r: (w[r], fpts[r]), reverse=True)
    playoff = set(order[:spots])
    rest = order[spots:]
    if rest:
        playoff.add(max(rest, key=lambda r: fpts[r]))
    return playoff, set(order[:byes])


def compute_matchup_stakes(standings, remaining_weeks, games_played, top_n=4,
                           sims=20000, score_sd=28.0, seed=12, h2h=None):
    """Monte Carlo estimate of how much each game in the NEXT week swings each
    team's playoff and bye odds. Each team scores Normal(its season average,
    score_sd) every remaining week; results, final records and the points-based
    seed all come out of those scores, so the sixth-seed race is uncertain too.
    Handles divisional (redraft) and flat (dynasty) formats. Returns None if
    it can't be computed."""
    import random
    games = [g for wk in remaining_weeks for g in wk]
    if not remaining_weeks or not games:
        return None
    teams = {t["roster_id"]: t for t in standings}
    if any(a not in teams or b not in teams for a, b in games):
        return None
    if not games_played:
        return None
    divisional = any(t.get("division") is not None for t in standings)
    base = {r: t["wins"] + 0.5 * t.get("ties", 0) for r, t in teams.items()}
    avg = {r: t["fpts"] / games_played for r, t in teams.items()}
    divs = {}
    for r, t in teams.items():
        divs.setdefault(t.get("division"), []).append(r)
    nxt = len(remaining_weeks[0])
    rng = random.Random(seed)
    tally = {}
    total = {r: [0, 0, 0] for r in teams}
    for _ in range(sims):
        w = dict(base)
        fp = {r: teams[r]["fpts"] for r in teams}
        results = []
        hh = dict(h2h) if h2h else None
        for wk in remaining_weeks:
            sc = {}
            for a, b in wk:
                for r in (a, b):
                    sc[r] = rng.gauss(avg[r], score_sd)
                    fp[r] += sc[r]
                win = a if sc[a] >= sc[b] else b
                w[win] += 1
                results.append(win)
                if hh is not None:
                    k = (win, b if win == a else a)
                    hh[k] = hh.get(k, 0) + 1
        playoff, bye = (_seed_redraft(w, teams, fp, divs, hh) if divisional
                        else _seed_flat(w, teams, fp))
        for r in teams:
            total[r][0] += 1
            total[r][1] += r in playoff
            total[r][2] += r in bye
        for gi in range(nxt):
            a, b = games[gi]
            for r in (a, b):
                c = tally.setdefault((r, gi, r == results[gi]), [0, 0, 0])
                c[0] += 1
                c[1] += r in playoff
                c[2] += r in bye
    pct = lambda c, i: round(100.0 * c[i] / c[0]) if c[0] else 0
    out = []
    for gi in range(nxt):
        a, b = games[gi]
        det, lev = [], 0.0
        for r in (a, b):
            win, loss = tally[(r, gi, True)], tally[(r, gi, False)]
            d = {"team": teams[r]["team_name"].strip(),
                 "record": f"{teams[r]['wins']}-{teams[r]['losses']}",
                 "playoff_pct_now": pct(total[r], 1),
                 "playoff_pct_if_win": pct(win, 1), "playoff_pct_if_loss": pct(loss, 1),
                 "bye_pct_now": pct(total[r], 2),
                 "bye_pct_if_win": pct(win, 2), "bye_pct_if_loss": pct(loss, 2)}
            d["swing"] = (d["playoff_pct_if_win"] - d["playoff_pct_if_loss"]) + (d["bye_pct_if_win"] - d["bye_pct_if_loss"])
            lev += d["swing"]
            det.append(d)
        same_div = divisional and teams[a].get("division") == teams[b].get("division")
        parts = []
        for d in det:
            bit = (f"{d['team']} ({d['record']}) makes the playoffs in roughly {d['playoff_pct_if_win']}% of "
                   f"simulations with a win and roughly {d['playoff_pct_if_loss']}% with a loss")
            if abs(d["bye_pct_if_win"] - d["bye_pct_if_loss"]) >= 3:
                bit += (f", and gets a first-round bye in roughly {d['bye_pct_if_win']}% with a win versus "
                        f"{d['bye_pct_if_loss']}% with a loss")
            parts.append(bit)
        out.append({"teams": [det[0]["team"], det[1]["team"]], "same_division": same_div,
                    "leverage": round(lev, 1), "detail": det,
                    "summary": ("Division rivals. " if same_div else "") + "; ".join(parts) + "."})
    out.sort(key=lambda g: g["leverage"], reverse=True)
    return out[:top_n]
