"""Type simulated battles into the live session and compare its state with the true one.
python tests/check_live_doubles.py jobs.json out.json N"""
import json, os, sys, pathlib, tempfile, shutil, collections
root = pathlib.Path(__file__).parent.parent; sys.path[:0] = [str(root), str(root / "tests")]; tmp = pathlib.Path(tempfile.mkdtemp()); (tmp / "doubles").mkdir(); shutil.copy(root / "data/doubles/stats.json", tmp / "doubles")
os.environ.update(CHAMPS_FORMAT="doubles", CHAMPS_DATA=str(tmp)); argv, sys.argv = sys.argv, ["x", "quick", "quick"]; sys.stdin = open(os.devnull)
from doubles_policy import mons; from champs.doubles_live import *; from champs.doubles_model import Tracker; from champs.team_builder import save_team
J, O, n = json.load(open(argv[1])), json.load(open(argv[2])), int(argv[3]); C = collections.Counter(); why = collections.Counter(); kinds = collections.Counter(); seen = set(); ex = {}
def turns(log):
    """-> leads, [(line, replacement line or None, tracker view after)]"""
    t = Tracker(); cur = None; out = []; leads = None; rep = {}; tn = 0
    slot = lambda ref: (int(ref[1]) - 1, "ab".index(ref[2]))
    def flush():
        if cur and cur["done"]: out.append((cur, [rep[k] for k in sorted(rep)], t.view()))
    for ln in log.split("\n"):
        q = ln.split("|"); k = q[1] if len(q) > 1 else ""; before = [list(s["act"]) for s in t.s]; hpb = [[s["mons"][x]["hp"] if x else 0 for x in s["act"]] for s in t.s]; t.feed(ln)
        if k == "turn":
            if leads is None: leads = [list(s["act"]) for s in t.s]
            flush(); cur = dict(a={}, mega=[], done=False, hp=None); rep = {}; continue
        if cur is None or k == "win": continue
        if k == "upkeep": cur["done"] = True; cur["hp"] = [round(100 * (s["mons"][x]["hp"] if x else 0), 1) for s in t.s for x in s["act"]]; continue
        if len(q) < 3 or q[2][:2] not in ("p1", "p2") or len(q[2]) < 3 or q[2][2] not in "ab": continue
        z = slot(q[2])
        if k in ("switch", "drag"):
            new = t.s[z[0]]["act"][z[1]]
            if cur["done"]: rep[z] = new
            elif z in cur["a"] and cur["a"][z][:3] != "sw ": cur["a"][z] += " + " + new
            elif z in cur["a"] or k == "drag" or "[from]" in ln: cur["odd"] = True
            else: cur["a"][z] = "sw " + new
        elif k == "move" and "[from]" not in ln and z not in cur["a"]:
            tg = f">{'ab'.index(q[4][2]) + 1}" if len(q) > 4 and q[4][:2] in ("p1", "p2") and int(q[4][1]) - 1 != z[0] and q[4][2:3] in ("a", "b") else ""; cur["a"][z] = q[3] + tg
        elif k == "detailschange" and z[0] == 1 and "-Mega" in q[3]: cur["mega"].append(f"mega{z[1] + 1}")
        elif k == "swap": cur["odd"] = True
        elif k in ("-status", "-curestatus"): cur.setdefault("ext", []).append(f"{'me' if z[0] == 0 else 'opp'}{z[1] + 1} {q[3] if k == '-status' else 'ok'}")
    return leads, out, t
for j, o in list(zip(J, O))[:n]:
    if not o["win"]: continue
    leads, T, tr = turns(o["log"]); team = mons(j["p1"]); save_team(list(team.values())); L = [x for x in leads[0]] + [x for x in tr.s[0]["mons"] if x not in leads[0]]
    L += [x for x in team if x not in L and species(x)["base"] not in {species(y)["base"] for y in L}]; opp = [plain(species(x)["name"]) for x in tr.s[1]["preview"]]
    if any(x not in team for x in L[:4]): C["skipped"] += 1; continue
    s = Session(opp); s.d["picks"] = L[:4]; s.run(); C["battles"] += 1
    try:
        s.say(f"start / {', '.join(leads[0])} / {', '.join(leads[1])}")
        for c, rep, v in T:
            if c.get("odd"): C["odd turn, battle stopped"] += 1; break
            a = [c["a"].get((i, k), "-") for i in (0, 1) for k in (0, 1)]; ln = " / ".join(a) + " / " + " ".join(map(str, c["hp"])) + " / " + ", ".join(c["mega"] + c.get("ext", [])); s.say(ln); C["turns"] += 1
            if s.need: s.say(", ".join(rep)) 
            elif rep: raise ValueError(f"session did not ask for {rep}")
            for f in ("wx", "ter"): C[f + " right"] += s.v[f] == v[f]
            C["trick room right"] += bool(s.v["tr"]) == bool(v["tr"]); C["tailwind right"] += [bool(x["tw"]) for x in s.v["s"]] == [bool(x["tw"]) for x in v["s"]]; C["actives right"] += [x["act"] for x in s.v["s"]] == [[y if y and x["mons"][y]["hp"] > 0 else None for y in x["act"]] for x in v["s"]]
            bs = lambda V: [{k: q for k, q in x["mons"][y]["b"].items() if q and k in ("atk", "def", "spa", "spd", "spe")} if y and x["mons"][y]["hp"] > 0 else 0 for x in V["s"] for y in x["act"]]
            C["all four boosts right"] += bs(s.v) == bs(v)
            for x, y in zip(s.v["s"], v["s"]):
                for sl, m in enumerate(x["act"]):
                    if m and y["mons"][m]["hp"] > 0 and x["mons"][m]["hp"] > 0:
                        A, D_ = x["mons"][m]["b"], y["mons"][m]["b"]; dd = tuple((k, D_.get(k, 0) - A.get(k, 0)) for k in ("atk", "def", "spa", "spd", "spe") if D_.get(k, 0) != A.get(k, 0))
                        if dd and (s.d["start"], m, dd) not in seen: seen.add((s.d["start"], m, dd)); kinds[(m, dd)] += 1; ex.setdefault((m, dd), ln)
    except ValueError as e: why[str(e)[:110]] += 1; C["stopped by an error"] += 1
print(dict(C)); print(why.most_common(12))

for k, c in kinds.most_common(int(os.environ.get("SHOW", 0))): print(c, k, ex[k])
