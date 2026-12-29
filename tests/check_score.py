"""The Master Ball score: nothing changes without it, a win against a stronger player is worth more, and easy tiers do not flatter the team.
python tests/check_score.py"""
import os, pathlib, shutil, sys, tempfile, json
root = pathlib.Path(__file__).resolve().parent.parent; sys.path.insert(0, str(root)); tmp = pathlib.Path(tempfile.mkdtemp())
shutil.copy(root / "data" / "stats.json", tmp); shutil.copy(root / "tests" / "team_singles.json", tmp / "team.json"); os.environ.update(CHAMPS_DATA=str(tmp), CHAMPS_FORMAT="singles")
import numpy as np
from champs import updater as U
def ok(c, what):
    if not c: raise SystemExit(f"FAILED {what}")
T = [m.name for m in U.load_team()]; O = ["Garchomp", "Hippowdon", "Gholdengo", "Corviknight", "Mimikyu", "Salamence"]; rng = np.random.default_rng(3)
def games(n, chance, score=lambda: None):
    out = []
    for _ in range(n):
        s = score(); m = dict(team=T, picks=[str(x) for x in rng.choice(T, 3, replace=False)], opp=O, opp_picks=[str(x) for x in rng.choice(O, 3, replace=False)])
        if s: m["score"] = s
        m["win"] = int(rng.random() < chance(s or {})); out.append(m)
    return out
g = lambda me, opp: dict(tier="Master Ball", me=me, opp=opp); old = games(46, lambda s: .74); ix, b, _ = U.fit(old); ok("gap" not in ix and "low" not in ix, "matches without a score are fitted as before")
r = [U.reward({**old[0], "win": 1, "score": g(1500, x)}, old)[1] for x in (1300, 1500, 1700)]; ok(r[0] < r[1] < r[2], f"beating a stronger player is worth more {r}")
r = [U.reward({**old[0], "win": 0, "score": g(1500, x)}, old)[1] for x in (1300, 1500, 1700)]; ok(r[0] < r[1] < r[2] < 0, f"losing to a weaker one costs more {r}")
elo = lambda s: 1 / (1 + 10 ** ((s["opp"] - s["me"]) / 400)); ms = games(400, elo, lambda: g(1500, 1500 + int(rng.integers(-300, 300)))); ix, b, C = U.fit(ms); ok(abs(b[ix["gap"]] - np.log(10) / 4) < 3 * C[ix["gap"], ix["gap"]] ** .5, f"learns the scale of the score: {b[ix['gap']]:.2f}, true 0.58")
ms = games(150, lambda s: .85, lambda: dict(tier="Great Ball")) + games(150, lambda s: .5, lambda: dict(tier="Master Ball")); ix, b, _ = U.fit(ms); ok(b[ix["low"]] > .7, f"easy tiers are recognised: {b[ix['low']]:.2f}")
ok([U.importance(x) for x in (None, dict(tier="Great Ball"), g(1500, 1400), g(1500, 1600))] == [3, 3, 4, 6], "importance"); ok(U.progress(old) is None and U.progress([{**old[0], "score": g(x, 1)} for x in (1500, 1530, 1510)])["best"] == 1530, "progress")
for bad in (dict(me="x"), dict(me=-1), dict(tier="Moon"), dict(tier="Ultra Ball", opp=1500)):
    try: U.read_score(**bad)
    except ValueError: continue
    raise SystemExit(f"FAILED accepted {bad}")
shutil.rmtree(tmp); print("score ok")
