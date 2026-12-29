"""Held items, U-turn and Flip Turn, contact damage and Choice locks in Singles, on situations from real ranked matches.
python tests/check_items.py"""
import os, pathlib, shutil, sys, tempfile
root = pathlib.Path(__file__).resolve().parent.parent; sys.path.insert(0, str(root)); tmp = pathlib.Path(tempfile.mkdtemp())
for f in ("stats.json", "battle_model.json", "seen_items.json"): shutil.copy(root / "data" / f, tmp)
shutil.copy(root / "tests" / "team_singles.json", tmp / "team.json"); os.environ.update(CHAMPS_DATA=str(tmp), CHAMPS_FORMAT="singles")
from champs.live import *
def ok(c, what):
    if not c: raise SystemExit(f"FAILED {what}")
def match(opp, picks, *lines): s = Session(opp.split(",")); s.d["picks"] = picks.split(","); s.d["lines"] = [f"start / {s.d['picks'][0]} / {lines[0]}", *lines[1:]]; s.run(); return s
def only(s, *a):
    """our options if they surely do this"""
    old = s.md.predict; s.md.predict = lambda *z, **k: ({a: 1.}, {}, None)
    try: return {w: v for v, _, w in decide(s.S, s.md)[0]}
    finally: s.md.predict = old
T = {m.name: m for m in load_team()}; O = "Heatran,Golisopod,Gliscor,Garchomp,Archaludon,Corviknight"; P = "Cinderace,Primarina,Dragonite-Mega"
# --- items
ok((foe_mon("Gliscor").item, foe_mon("Corviknight").item, foe_mon("Mimikyu").item) == ("Toxic Orb", "Rocky Helmet", "Life Orb"), "items learned from replays")
s = match(O, P, "Heatran", "switch Primarina / Flash Cannon / 80 100", "Moonblast / Lava Plume / 80 80"); ok(s.S["it_foe"].get("Heatran", "") == "", "an Air Balloon pops, and a damaged turn says nothing about Leftovers")
s.say("Moonblast / Protect / 80 86"); ok(s.S["it_foe"]["Heatran"] == "Leftovers" and any("Leftovers" in t for t in s.warnings()), "Leftovers seen behind Protect"); y = s._foe(s.S); ok(X.residual(y, "", 0, None) == -1 / 16, "and used from then on")
s.say("Moonblast / Protect / 80 86 / opp item none"); ok(s.S["it_foe"]["Heatran"] == "", "item correction")
s = match(O, P, "Gliscor", "Pyro Ball / Protect / 100 100"); ok(s.S["st_foe"]["Gliscor"] == "tox" and any("Poison Heal" in t for t in s.warnings()), "Toxic Orb works after the first turn"); ok(abs(X.end_turn(foe_mon("Gliscor"), .5, "tox", 3, None)[0] - .625) < 1e-9, "Poison Heal +1/8")
s = match(O, P, "Heatran", "Pyro Ball / Flash Cannon / 60 100 / me item none"); ok(len([1 for _, k, _ in decide(s.S, s.md)[0] if k == "move"]) == 4, "without the Scarf there is no lock"); s = match(O, P, "Garchomp", "Pyro Ball / Knock Off / 80 80"); ok(s.S["sets"]["Cinderace"].item == "", "Knock Off takes our item")
s = match(O, "Primarina,Cinderace,Dragonite-Mega", "Garchomp", "Moonblast / Earthquake / 45 40"); ok(s.S["sets"]["Primarina"].item == "" and T["Primarina"].item == "Sitrus Berry", "berry eaten once")
# --- Choice lock: a move that does nothing is not worth staying for
for foe, hp in (("Archaludon", 9), ("Archaludon", 100), ("Corviknight", 100), ("Heatran", 60)):
    s = match("Heatran,Golisopod,Gliscor,Charizard,Archaludon,Corviknight", P, "Charizard", "Gunk Shot / - / 100 0", f"in / - / {foe}", *([] if hp == 100 else [f"- / - / 100 {hp}"])); r = decide(s.S, s.md)[0]
    ok({w for _, k, w in r if k == "move"} == {"Gunk Shot"} and r[0][1] == "switch", f"locked into Gunk Shot against {foe}: {r[0]}"); ok(any("0 damage" in t for t in s.warnings()), "and it says so")
ok(dict((m, hi) for m, _, hi in hits(s.S))["Gunk Shot"] == 0, "damage line")
# --- contact
g = foe_mon("Garchomp"); ok(g.ability == "Rough Skin", "Garchomp"); smooth = X._copy(g); smooth.ability = "Sand Veil"
ok(duel(T["Golisopod-Mega"], g, .6, .6, fresh=False) < duel(T["Golisopod-Mega"], smooth, .6, .6, fresh=False), "Rough Skin costs HP in the 1v1"); s = match(O, "Golisopod-Mega,Primarina,Cinderace", "Garchomp"); ok(any("Rough Skin" in t and "12%" in t for t in s.warnings()), "and is pointed out")
s = match(O, P, "Heatran"); h = MOVES["highjumpkick"]; v = only(s, "status", "Protect")["High Jump Kick"]; h["crash"] = False; duel.cache_clear(); w = only(s, "status", "Protect")["High Jump Kick"]; h["crash"] = True; duel.cache_clear(); ok(v < w - .2, "High Jump Kick into Protect costs half of our HP")
# --- pivots: which of the two is hit depends on who moves first
s = match(O, "Dragonite-Mega,Primarina,Cinderace", "Golisopod", "Flamethrower / U-turn / 88 100 / opp mega, opp in Heatran, opp out 40"); S = s.S; ok((S["foe_active"], S["foe"]["Golisopod"]["hp"], S["foe"]["Heatran"]["hp"]) == ("Heatran", .4, 1.), "we hit the one that left"); ok(any("Golisopod" == n for n in S["foe"]) and S["foe_left"] == 3, "both known")
s = match(O, "Primarina,Dragonite-Mega,Cinderace", "Gliscor", "Sparkling Aria / U-turn / 88 60 / opp in Garchomp, opp out 100"); ok((s.S["foe"]["Gliscor"]["hp"], s.S["foe"]["Garchomp"]["hp"]) == (1., .6), "we hit the one that came in")
s = match(O, "Dragonite-Mega,Primarina,Cinderace", "Corviknight", "Thunderbolt / U-turn / 88 100 / opp in Garchomp"); ok(s.S["foe"]["Corviknight"]["hp"] == 1., "without 'out' the HP stays as it was")
for bad in ("Thunderbolt / Earthquake / 50 50 / opp out 40", "Thunderbolt / Earthquake / 50 50 / opp in Garchomp"):
    try: s.say(bad)
    except ValueError: continue
    raise SystemExit(f"FAILED accepted: {bad}")
s = match("Regieleki,Garchomp,Heatran,Archaludon,Gliscor,Corviknight", "Dragonite-Mega,Primarina,Cinderace", "Regieleki"); S = s.S; S["foe"]["Garchomp"] = dict(hp=1., rev=set(), mega=False); S["foe_left"] = 2; S["unseen"] = []
fast = only(s, "attack", "Volt Switch"); stay = only(s, "attack", "Thunderbolt"); ok(fast["Thunderbolt"] < fast["Draco Meteor"] - .3 and stay["Thunderbolt"] - stay["Draco Meteor"] > fast["Thunderbolt"] - fast["Draco Meteor"] + .2, "a faster Volt Switch brings Garchomp into our move: Thunderbolt does nothing, Draco Meteor hits hard")
s = match(O, "Meowscarada,Primarina,Dragonite-Mega", "Garchomp"); b = {}; decide(s.S, s.md, b); ok(b.get("U-turn") in ("Primarina", "Dragonite-Mega"), "our U-turn comes with who to bring"); s.say("U-turn / Earthquake / 70 88 / in Primarina, out 100"); ok((s.S["active"], s.S["me"]["Meowscarada"], s.S["me"]["Primarina"]) == ("Primarina", 1., .7), "our pivot keeps both HP values")
s = match("Gyarados,Golisopod,Gliscor,Garchomp,Archaludon,Corviknight", P, "Gyarados"); ok(s.S["b_me"].get("atk") == -1 and any("Intimidate" in t for t in s.S["notes"]) or X.entry_ability(foe_mon(foe_form("Gyarados", None))) != "Intimidate", "Intimidate on entry")
shutil.rmtree(tmp); print("items ok")
