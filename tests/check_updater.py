"""Does the updater find a truly weak member, and how often does it cry wolf? (synthetic matches with a known truth)"""
import json, sys, io, contextlib, os, tempfile, shutil, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
import numpy as np
tmp = pathlib.Path(tempfile.mkdtemp()); root = pathlib.Path(__file__).parent.parent
for f in ("stats.json", "team.json"): shutil.copy(root / "data" / f, tmp)
os.environ["CHAMPS_DATA"] = str(tmp)
from champs import updater as U
from champs.team_builder import Meta, load_team
rng = np.random.default_rng(1); META = Meta(top=60, seed=5, n_teams=400); team = [m.name for m in load_team()]
_cache = {}; U.Meta = lambda top=60, facing=None: META; U.Meta.pair, U.Meta.K = Meta.pair, Meta.K              # same field for speed
def run(n, weak, eff, reps=15):
    hit = rec = 0
    for _ in range(reps):
        rows = []
        for _ in range(n):
            p = [str(x) for x in rng.choice(team, 3, replace=False)]; o = [META.names[i] for i in META.teams[rng.integers(400)]]
            pw = 1 / (1 + np.exp(-(eff if weak in p else 0) - .2)); rows.append(dict(date="", team=team, picks=p, opp=o, opp_picks=o[:3], win=int(rng.random() < pw), note=""))
        (tmp / "matches.jsonl").write_text("\n".join(map(json.dumps, rows)))
        with contextlib.redirect_stdout(io.StringIO()): out = U.review()
        if out[0][0] >= .8: rec += 1; hit += team[out[0][2]] == weak
    return rec, hit, reps
for n in map(int, sys.argv[1:] or (10, 30, 100)):                  # e.g. `check_updater.py 100`: sizes can run side by side
    r = run(n, None, 0); w = run(n, team[0], -1.5)
    print(f"{n:3d} matches | nothing wrong: swap advised {r[0]}/{r[2]} | {team[0]} truly weak: swap advised {w[0]}/{w[2]}, right member {w[1]}")
