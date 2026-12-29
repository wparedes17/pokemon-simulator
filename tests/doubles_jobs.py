"""python tests/doubles_jobs.py N out.json [ours]"""
import json, os, sys, pathlib; os.environ["CHAMPS_FORMAT"] = "doubles"; sys.path.insert(0, str(pathlib.Path(__file__).parent)); sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
from make_jobs import js; from champs.doubles_team import DoublesMeta, load_team
n = int(sys.argv[1]); M = DoublesMeta(seed=11, n_teams=2 * n, sets=1); T = [js([M.opp[i] for i in t]) for t in M.teams]; ours = len(sys.argv) > 3 and js(load_team())
json.dump([{"p1": ours or T[2 * k], "p2": T[2 * k + 1]} for k in range(n)], open(sys.argv[2], "w"))
