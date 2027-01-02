"""Drive the UI's HTTP API through the DRY_RUN matches and compare with the terminal session after every step.
python tests/check_ui.py singles | doubles | hp        (independent: run them at the same time)"""
import hashlib, json, os, pathlib, shutil, sys, tempfile
root = pathlib.Path(__file__).resolve().parent.parent; sys.path.insert(0, str(root)); part = sys.argv[1]
def same(a, b, what):
    if a != b: raise SystemExit(f"FAILED {what}\n  got      {a}\n  expected {b}")

if part == "hp":
    from champs.ui.hp import read, to_percent
    for r, m, want in ((90, 180, 50), (0, 180, 0), (180, 180, 100), (1, 180, .6), (1, 5000, .1), (4999, 5000, 99.9), ("77", "153", 50.3), ("12,5", 100, 12.5)): same(to_percent(r, m), want, f"{r}/{m}")
    same(read({"pct": "45%"}), 45, "pct"); same(read({"pct": .01}), .1, "tiny pct"); same(read({"cur": 60, "max": 120}), 50, "cur/max")
    for bad in ({"cur": 181, "max": 180}, {"cur": "", "max": 180}, {"cur": 5, "max": 0}, {"cur": 5, "max": ""}, {"cur": "nan", "max": 9}, {"cur": -1, "max": 9}, {"pct": 101}, {"pct": "x"}, {}, None):
        try: v = read(bad)
        except ValueError: continue
        raise SystemExit(f"FAILED {bad} was accepted as {v}")
    print("hp ok"); sys.exit()

D = part == "doubles"; tmp = pathlib.Path(tempfile.mkdtemp()); sub = lambda p: p / "doubles" if D else p
for n in ("data", "ref"):
    sub(tmp / n).mkdir(parents=True)
    for f in ("stats.json", "team.json"): shutil.copy(sub(root / "data") / f, sub(tmp / n))
os.environ.update(CHAMPS_DATA=str(tmp / "ref"), CHAMPS_FORMAT=part)
from champs.ui.server import create_app
if D: from champs.doubles_live import Session
else: from champs.live import Session
app = create_app(tmp / "data", tmp / "practice"); web = app.test_client(); S = None
digest = lambda: {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((tmp / "data").rglob("*")) if p.is_file()}
def api(op, bad=None, mode="practice", **body):
    global S
    r = web.post(f"/api/{part}/{mode}/{op}", json=body); a = r.get_json()
    if bad is not None:
        if r.status_code != 400 or bad.lower() not in a["error"].lower(): raise SystemExit(f"FAILED {op} should be refused with '{bad}': {a}")
        return a
    if r.status_code != 200: raise SystemExit(f"FAILED {op} {body}: {a}")
    if op != "info": S = a
    return a
view = lambda s: json.loads(json.dumps(s.v if D else {k: v for k, v in s.S.items() if k != "sets"}, default=sorted))
def check(line, what):
    """the same line typed in the terminal gives the same state as what the page stored"""
    ref.say(line); s = Session(OPP); s.d["picks"] = ref.d["picks"]; s.d["lines"] = json.loads((sub(tmp / "practice") / "live.json").read_text())["lines"]; s.run()
    same(view(s), view(ref), what)
def A(kind="none", what="", hp=None, **k): return dict(kind=kind, what=what, hp=hp or {}, **k)
mv = lambda m, hp, **k: A("move", m, hp, **k); sw = lambda n, hp, **k: A("switch", n, hp, **k); P = lambda x: dict(pct=x); C = lambda x: dict(cur=x, max=100)
before = digest(); info = api("info"); assert len(info["team"]) == 6 and info["species"]

if not D:
    OPP = "Garchomp,Hippowdon,Salamence,Gholdengo,Mimikyu,Primarina".split(","); names = ["Meowscarada", "Golisopod-Mega", "Primarina"]
    api("new", "six", opp=OPP[:5]); api("new", "Unknown", opp=OPP[:5] + ["Missingnoo"]); api("new", opp=OPP); assert len(S["hint"][0]["names"]) == 3
    api("picks", "exactly", picks=names[:2]); api("picks", picks=names); ref = Session(OPP); ref.d["picks"] = names; ref.run()
    api("leads", names=["Garchomp"]); check("start / Meowscarada / Garchomp", "leads"); api("new", "already", opp=OPP)
    T = lambda a, b, bad=None, **k: api("turn", bad, ours=[a], theirs=[b], **k)
    T(mv("Triple Axel", C(100)), sw("Gholdengo", P(67)), at=1); check("Triple Axel / switch Gholdengo / 100 67", "switch"); T(mv("Triple Axel", C(100)), A(hp=P(1)), "moved on", at=1)
    T(mv("Knock Of", C(100)), A(hp=P(0)), "Unknown move"); T(mv("Moonblast", C(100)), A(hp=P(0)), "does not have"); T(mv("Knock Off", dict(cur=200, max=153)), A(hp=P(0)), "more than the max"); T(A(None, "", C(1)), A(hp=P(0)), "What did")
    T(mv("Knock Off", C(100)), A(hp=P(10))); same(S["sides"][1]["mons"][1]["hp"], 10, "wrong hp"); api("undo")
    T(mv("Knock Off", C(100)), A(hp=P(0))); check("Knock Off / - / 100 0", "KO"); same(S["phase"], "replace", "phase"); api("replace", "Say who", names=[]); api("replace", names=["Salamence"]); check("in / - / Salamence", "their replacement")
    T(mv("Triple Axel", C(0), mega=True), mv("Double-Edge", P(70)), "cannot Mega")
    T(mv("Triple Axel", C(0)), mv("Double-Edge", P(70), mega=True)); check("Triple Axel / Double-Edge / 0 70 / opp mega", "their Mega"); assert S["sides"][1]["mega_used"] and S["need"][0]["tip"]
    for w in app.workers.values(): w.stop()                                    # closing the server loses nothing
    api("state"); same(S["phase"], "replace", "resume"); api("replace", names=["Golisopod-Mega"]); check("in / Golisopod / -", "our replacement"); assert S["advice"]["best"][0]["mega"] or S["advice"]["best"][0]["kind"] == "switch"
    T(mv("Iron Head", C(34)), mv("Double-Edge", P(0))); assert not S["sides"][0]["mega_used"]; api("undo")      # did not Mega Evolve
    T(mv("Iron Head", C(34), mega=True), mv("Double-Edge", P(0))); check("Iron Head / Double-Edge / 34 0", "our Mega"); assert S["sides"][0]["mega_used"]
    api("replace", names=["Garchomp"]); check("in / - / Garchomp", "last"); T(A(hp=C(0)), mv("Earthquake", P(100))); check("- / Earthquake / 0 100", "faster"); api("replace", names=["Primarina"]); check("in / Primarina / -", "ours")
    T(mv("Moonblast", dict(cur=94, max=187), st="brn", boosts=dict(atk=-1)), mv("Earthquake", P(40)), field=dict(rocks_me=True)); m = S["sides"][0]["mons"][2]
    same([m["hp"], m["max"], m["st"], m["b"], S["field"]["rocks_me"]], [50.3, 187, "brn", dict(atk=-1), True], "points, status, stats, field"); api("undo")
    T(mv("Moonblast", C(36), ate=True), mv("Earthquake", P(100), crit=True), first="opp"); check("Moonblast / Earthquake / 36 100 / me ate, opp crit, first opp", "berry and critical hit"); api("undo"); ref.undo(); T(mv("Moonblast", C(100), missed=True), mv("Earthquake", P(100), missed=True)); check("Moonblast / Earthquake / 100 100 / me missed, opp missed", "both missed"); api("undo"); ref.undo()
    T(mv("Moonblast", dict(cur=10, max=200)), mv("Earthquake", P(40))); same(next(m for m in S["sides"][0]["mons"] if m["name"] == "Primarina")["max"], 200, "edited max is remembered"); api("undo")
    T(mv("Moonblast", C(36)), mv("Earthquake", P(0))); check("Moonblast / Earthquake / 36 0", "end"); same(S["phase"], "over", "over"); api("score", "must be a number", score=dict(me="abc")); api("score", "no score", score=dict(tier="Great Ball", me=1500)); api("score", score=dict(tier="Master Ball", me="1500", opp=1580)); same(S["score"], dict(me=1500, opp=1580, tier="Master Ball"), "score")
    api("finish", result="win"); same([S["phase"], S["learned"]], ["idle", 5], "finish")
    same([S["progress"]["now"], S["expected"], S["reward"]], [1500, 50, .5], "reward"); m = json.loads((sub(tmp / "practice") / "matches.jsonl").read_text().splitlines()[-1]); same([m["score"]["opp"], bool(m["version"])], [1580, True], "score is stored"); same(json.loads((sub(tmp / "practice") / "observations.jsonl").read_text().splitlines()[-1])["w"], 6, "a stronger player teaches more")
    # pivots, stat stages and Fake Out freshness
    api("new", "Unknown tier", opp=OPP, score=dict(tier="Moon")); api("new", opp=OPP, score=dict(tier="Great Ball", me="", opp="")); same(S["score"], dict(tier="Great Ball"), "tier only"); api("picks", picks=names); api("leads", names=["Garchomp"]); T(mv("U-turn", C(80), into="Primarina"), mv("Earthquake", P(90))); same(S["sides"][0]["act"], ["Primarina"], "pivot")
    T(mv("Moonblast", C(70)), mv("U-turn", P(100), into="Garchomp", out=P(40)), "cannot come in"); T(mv("Moonblast", C(70)), mv("U-turn", P(88), into="Mimikyu", out=dict(pct=140)), "when it left")
    T(mv("Moonblast", C(70)), mv("U-turn", P(100), into="Mimikyu", out=P(40), item="Leftovers")); same([[m["name"], m["hp"], m["item"], m["item_seen"]] for m in S["sides"][1]["mons"]], [["Garchomp", 40, S["sides"][1]["mons"][0]["item"], False], ["Mimikyu", 100, "Leftovers", True]], "their pivot: both HP values, item"); assert S["advice"]["hits"]; api("undo")
    # comes in, is hit and leaves again in the same turn; the one it replaced may return
    assert "Golisopod" in info["exits"] and "Golisopod-Mega" in info["exits"]
    T(mv("Moonblast", C(70)), A(kind="switch", what="Mimikyu", into="Mimikyu", hp=P(100)), "came in and left"); T(mv("Moonblast", C(70)), A(kind="switch", what="Mimikyu", into="Garchomp", out=P(41), hp=P(90)))
    same([S["sides"][1]["act"], {m["name"]: m["hp"] for m in S["sides"][1]["mons"]}, S["lines"][-1].split(" / ")[1:4]], [["Garchomp"], {"Garchomp": 90, "Mimikyu": 41}, ["switch Mimikyu", "70 90", "opp in Garchomp, opp out 41"]], "in and out again"); api("undo")
    # two-turn moves, who moved first, Trick Room
    assert info["charges"]["Phantom Force"] and not info["charges"]["Solar Beam"]; T(mv("Moonblast", C(80)), mv("Dig", P(90)), first="opp"); same([S["field"]["up_opp"], S["advice"]["foes"][0]["acts"], S["advice"]["speed"]["seen"]], ["Dig", [["Dig", 100]], 2], "underground"); assert S["advice"]["speed"]["p"] < 10
    T(mv("Moonblast", C(80)), mv("Dig", P(90)), "me or opp", first="both"); T(mv("Moonblast", C(80)), mv("Dig", P(90)), field=dict(up_opp=False, tr=True, tw_opp=True)); same([S["field"]["up_opp"], S["field"]["tr"], S["field"]["tw_opp"]], [None, 4, 3], "corrections"); api("undo")
    T(mv("Moonblast", C(40)), mv("Dig", P(50))); same(S["field"]["up_opp"], None, "second half"); api("undo"); api("undo")
    s = Session(OPP); s.d["picks"] = names; s.d["lines"] = S["lines"] + ["Moonblast / switch Mimikyu / 80 100"]; s.run(); same([s.S["my_entry"], s.S["foe_entry"]], [False, True], "fresh after a switch"); api("discard"); same(S["phase"], "idle", "discard")
else:
    OPP = "Sneasler,Rillaboom,Incineroar,Charizard,Whimsicott,Garchomp".split(","); names = ["Dragonite", "Rillaboom", "Primarina", "Arcanine-Hisui"]
    api("new", opp=OPP); assert len(S["hint"][0]["names"]) == 4; api("picks", picks=names); ref = Session(OPP); ref.d["picks"] = names; ref.run()
    api("leads", names=["Whimsicott", "Charizard"]); check("start / Dragonite, Rillaboom / Whimsicott, Charizard", "leads")
    T = lambda a, b, c, d, bad=None, **k: api("turn", bad, ours=[a, b], theirs=[c, d], **k)
    one = (mv("Tailwind", C(100), mega=True), mv("Fake Out", C(100), target=1), mv("Tailwind", P(100)), A(hp=P(86), mega=True))
    T(*one, at=1); check("tail / fake>2 / tail / - / 100 100 100 86 / mega2", "turn 1"); assert S["sides"][0]["mega_used"] and S["sides"][1]["mega_used"]; T(*one, "already Mega")
    api("undo"); T({**one[0], "mega": False}, *one[1:]); assert not S["sides"][0]["mega_used"] and S["advice"]; api("undo"); T(A(hp=C(100), mega=True), *one[1:]); assert S["sides"][0]["mega_used"]; api("undo"); T(*one)
    T(mv("Heat Wave", C(100)), sw("Arcanine-Hisui", C(60)), mv("Moonblast", P(7), target=1), mv("Weather Ball", P(86), target=1)); api("undo")
    T(mv("Heat Wave", C(100)), sw("Arcanine-Hisui", C(60)), mv("Moonblast", P(7), target=1), mv("Weather Ball", P(68), target=1)); check("heat / sw arcanine / moon>2 / weather>2 / 100 60 7 68", "turn 2"); same(ref.v["s"][0]["mons"]["Arcanine-Hisui"]["entry"], True, "fresh after a switch")
    T(mv("Heat Wave", C(100)), mv("Head Smash", C(66), target=1), mv("Protect", P(13)), mv("Solar Beam", P(0), target=1)); check("heat / head>2 / protect / solar>2 / 100 66 13 0", "turn 3"); same(S["need"], [dict(side=1, slot=1, tip=None)], "need")
    for w in app.workers.values(): w.stop()
    api("state"); api("replace", names=["Sneasler"]); check("Sneasler", "resume and replace")
    T(mv("Heat Wave", C(100)), mv("Extreme Speed", C(39), target=1), mv("Moonblast", P(0), target=1), mv("Fake Out", P(48), target=1)); check("heat / extreme>2 / moon>2 / fake>2 / 100 39 0 48", "turn 4"); api("undo"); ref.undo(); T(mv("Heat Wave", C(100)), mv("Extreme Speed", C(39), target=1), mv("Moonblast", P(30), target=1, ate=True), mv("Fake Out", P(48), target=1, item="Life Orb")); check("heat / extreme>2 / moon>2 / fake>2 / 100 39 30 48 / opp1 ate, opp2 item life orb", "berry and item"); same([(m["item"], m["item_seen"]) for m in S["sides"][1]["mons"] if m["name"] in S["sides"][1]["act"]], [("", True), ("Life Orb", True)], "items on the page"); assert "notes" in S["advice"]
    api("undo"); ref.undo(); T(mv("Heat Wave", C(100)), mv("Extreme Speed", C(39), target=1), mv("Moonblast", P(0), target=1), mv("Fake Out", P(48), target=1)); check("heat / extreme>2 / moon>2 / fake>2 / 100 39 0 48", "turn 4 again"); api("replace", names=["Incineroar"]); check("Incineroar", "Intimidate"); same(S["sides"][0]["mons"][0]["b"].get("atk"), -1, "Intimidate")
    T(mv("Heat Wave", C(100)), mv("Protect", C(45)), mv("Parting Shot", P(100), target=1, into="Garchomp"), mv("Close Combat", P(20), target=1), "already showed 4")
    T(sw("Primarina", C(100), into="Dragonite"), mv("Protect", C(45)), mv("Fake Out", P(89), target=1), mv("Close Combat", P(20), target=1)); same([S["sides"][0]["act"], S["lines"][-1].split(" / ")[0]], [["Dragonite", "Arcanine-Hisui"], "sw Primarina + Dragonite"], "in and out again"); api("undo")
    T(mv("Heat Wave", C(100)), mv("Protect", C(45)), mv("Fake Out", P(89), target=1), mv("Close Combat", P(0), target=1)); check("heat / protect / fake>2 / close>2 / 100 45 89 0", "turn 5"); same([S["phase"], S["sides"][1]["act"][1]], ["turn", None], "empty slot")
    T(mv("Dragon Pulse", C(100)), sw("Primarina", C(93), st="par", boosts=dict(spe=-1)), mv("Darkest Lariat", P(30)), A(), field=dict(wx="Rain", tr=True, tw_me=False)); m = next(m for m in S["sides"][0]["mons"] if m["name"] == "Primarina")
    same([m["st"], m["b"].get("spe"), S["field"]["wx"], bool(S["field"]["tr"]), S["field"]["tw_me"]], ["par", -1, "Rain", True, 0], "extras"); api("undo")
    T(mv("Dragon Pulse", C(100), target=0), mv("Head Smash", C(45), target=0), mv("Darkest Lariat", P(0), target=1), A()); check("dragon>1 / head>1 / darkest>2 / - / 100 45 0 0", "turn 6"); same(S["phase"], "over", "over"); api("finish", result="win"); same(S["learned"], 10, "learned")
    api("new", opp=OPP); api("picks", picks=names); api("leads", names=["Incineroar", "Charizard"]); api("line", line="sheet Incineroar: Fake Out, Parting Shot, Flare Blitz, Protect @ Sitrus Berry")
    T(A(hp=C(90), into="Primarina"), mv("Grassy Glide", C(100), target=0), mv("Parting Shot", P(100), target=0, into="Garchomp"), mv("Heat Wave", P(100))); same([S["sides"][0]["act"], S["sides"][1]["act"]], [["Primarina", "Rillaboom"], ["Garchomp", "Charizard"]], "forced out and pivot"); api("discard")

same(digest(), before, "practice must not touch the real data")
same(web.post(f"/api/{part}/live/state", json={}, headers={"Host": "evil.example"}).status_code, 403, "foreign host"); same(web.post(f"/api/{part}/live/state", json={}, headers={"Origin": "http://evil.example"}).status_code, 403, "foreign origin"); same(web.post(f"/api/{part}/live/state", data="x").status_code, 415, "not JSON"); same(web.get("/").status_code, 200, "page")
for w in app.workers.values(): w.stop()
shutil.rmtree(tmp); print(part, "ok")
