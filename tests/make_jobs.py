"""jobs for simulate.js: python tests/make_jobs.py N out.json [ours]"""
import json, sys, random; sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent.parent))
from champs.team_builder import Meta, load_team; from champs.sets import infer_sets, stats; from champs.dex import species
def js(ms):
    used = set(); out = []
    for m in ms:
        it = m.item
        if it in used and not m.mega: it = next((i for i, _ in sorted(stats()["pokemon"][m.name]["items"].items(), key=lambda q: -q[1]) if i not in used and i != "Nothing" and not i.endswith(("ite", "ite X", "ite Y", "ite Z"))), "")
        used.add(it); b = species(m.sp["from"]) if m.mega else m.sp
        out.append(dict(name="", species=b["name"], item=it, ability=b["abilities"][0] if m.mega else m.ability, moves=list(m.moves), nature=m.nature, level=50, evs=dict(zip(("hp","atk","def","spa","spd","spe"), m.pts))))
    return out
if __name__ == "__main__":
    n = int(sys.argv[1]); M = Meta(seed=11, n_teams=2 * n); ours = len(sys.argv) > 3 and js(load_team()); T = [js([M.opp[i] for i in t]) for t in M.teams]
    json.dump([{"p1": ours or T[2 * k], "p2": T[2 * k + 1]} for k in range(n)], open(sys.argv[2], "w"))
