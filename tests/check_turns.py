"""Two-turn moves (Dig, Fly, Phantom Force...), learning who is faster, Trick Room and Tailwind in Singles.
python tests/check_turns.py"""
import os, pathlib, shutil, sys, tempfile
root = pathlib.Path(__file__).resolve().parent.parent; sys.path.insert(0, str(root)); tmp = pathlib.Path(tempfile.mkdtemp())
for f in ("stats.json", "battle_model.json", "seen_items.json"): shutil.copy(root / "data" / f, tmp)
shutil.copy(root / "tests" / "team_singles.json", tmp / "team.json"); os.environ.update(CHAMPS_DATA=str(tmp), CHAMPS_FORMAT="singles")
from champs.live import *
def ok(c, what):
    if not c: raise SystemExit(f"FAILED {what}")
def match(opp, picks, *lines): s = Session(opp.split(",")); s.d["picks"] = picks.split(","); s.d["lines"] = [f"start / {s.d['picks'][0]} / {lines[0]}", *lines[1:]]; s.run(); return s
def only(s, *a):
    old = s.md.predict; s.md.predict = lambda *z, **k: ({a: 1.}, {}, None)
    try: return {w: v for v, _, w in decide(s.S, s.md)[0]}
    finally: s.md.predict = old
O = "Dragapult,Garchomp,Archaludon,Baxcalibur,Metagross,Hatterene"; P = "Primarina,Meowscarada,Dragonite-Mega"
# --- the real match: Dragapult's Phantom Force against Primarina
s = match(O, P, "Dragapult", "Moonblast / Shadow Ball / 77.5 100", "Moonblast / Phantom Force / 77.5 100"); S = s.S
ok(S["up_foe"] == "Phantom Force" and len(s.obs) == 2, "first half"); r, pr, _ = decide(S, s.md); ok(pr == {("attack", "Phantom Force"): 1.}, "it can only finish it")
ok(any("must attack this turn" in t for t in s.warnings()), "and it says so")
s.say("- / Phantom Force / 0 100"); ok(s.S["up_foe"] is None and len(s.obs) == 2, "the second half is not a new choice")
s = match(O, P, "Dragapult", "Moonblast / Phantom Force / 100 100", "Moonblast / Phantom Force / 45 55"); ok((s.S["up_foe"], s.S["me"]["Primarina"], s.S["foe"]["Dragapult"]["hp"]) == (None, .45, .55), "typed twice, as in the request"); s.say("Moonblast / Phantom Force / 45 55"); ok(s.S["up_foe"] == "Phantom Force", "and it can start again")
# who is hit and when
def two(foe, move, *setup):
    s = match(f"{foe},Milotic,Archaludon,Baxcalibur,Skeledirge,Hatterene", P, foe, *setup); return s
s = two("Dragapult", "Phantom Force", "- / Shadow Ball / 100 100 / opp item Life Orb"); fast = only(s, "attack", "Phantom Force"); s.S["b_foe"] = {"spe": -6}; slow = only(s, "attack", "Phantom Force"); ok(slow["Moonblast"] > fast["Moonblast"] + .3, f"turn 1: we hit it only if we move first {fast['Moonblast']:.2f} {slow['Moonblast']:.2f}")
s = two("Dragapult", "", "Encore / Phantom Force / 100 100 / opp item Life Orb"); a = {w: v for v, _, w in decide(s.S, s.md)[0]}; s.S["b_foe"] = {"spe": -6}; b = {w: v for v, _, w in decide(s.S, s.md)[0]}; ok(a["Moonblast"] > b["Moonblast"] + .3, "turn 2: the other way round")
ok(abs(b["Moonblast"] - b["Aqua Jet"]) < .03, "everything of ours misses while it is away"); s.S["b_foe"] = {}; ok(a["Aqua Jet"] < a["Moonblast"], "a priority move comes too early")
# whoever takes it best goes in: a Normal type is not touched by Phantom Force
dig = foe_mon("Garchomp"); ok(X.reach(dig, dig, MOVES["earthquake"], "dig") == 2 and X.reach(dig, dig, MOVES["earthquake"], "phantomforce") == 0 and X.reach(dig, dig, MOVES["hurricane"], "fly") == 1 and X.reach(dig, dig, MOVES["moonblast"], "") == 1, "moves that still hit")
s = match(O, "Cinderace,Dragonite-Mega,Primarina", "Garchomp", "Pyro Ball / Dig / 100 100"); r = decide(s.S, s.md)[0]; ok(r[0][2] == "Dragonite-Mega", f"underground Garchomp: the Flying type goes in {r[0]}")
# one-turn versions and corrections
s = match(O, P, "Dragapult", "Moonblast / Phantom Force / 40 60"); ok(s.S["up_foe"] is None and any("Power Herb" in t for t in s.S["notes"]), "damage at once: Power Herb")
s = match("Pelipper,Archaludon,Garchomp,Metagross,Hatterene,Baxcalibur", "Primarina,Meowscarada,Cinderace", "Pelipper", "Moonblast / switch Archaludon / 100 60", "Moonblast / Electro Shot / 10 40"); ok(s.S["wx"] == "Rain" and s.S["up_foe"] is None and s.S["b_foe"].get("spa") == 1, "Electro Shot in rain takes one turn and raises Sp. Atk")
s = match(O, P, "Archaludon", "Moonblast / Electro Shot / 100 70"); ok(s.S["up_foe"] == "Electro Shot" and any("it can be hit" in t for t in s.warnings()), "without rain it charges"); s.say("Moonblast / Electro Shot / 10 40"); ok(s.S["b_foe"].get("spa") == 1, "Sp. Atk rises once")
s = match(O, "Cinderace,Primarina,Meowscarada", "Dragapult", "High Jump Kick / Phantom Force / 50 100"); ok(s.S["up_foe"] == "Phantom Force", "our own crash is not their damage")
s = match(O, P, "Dragapult", "Moonblast / Phantom Force / 100 100 / charge opp none"); ok(s.S["up_foe"] is None, "correction"); s = match(O, P, "Dragapult", "Moonblast / Phantom Force / 100 100", "switch Meowscarada / Phantom Force / 60 100"); ok(s.S["up_foe"] is None and s.S["active"] == "Meowscarada", "we may switch out of it")
# --- Speed
def p1(s): return s.speed()["p"]
G = "Garchomp,Milotic,Archaludon,Baxcalibur,Metagross,Hatterene"; D = "Meowscarada,Primarina,Dragonite-Mega"
s = match(G, D, "Garchomp"); before = p1(s); ok(20 < before < 90, f"Garchomp may hold a Scarf: {before:.0f}%")
a = match(G, D, "Garchomp", "Knock Off / Dragon Claw / 60 70 / first me"); b = match(G, D, "Garchomp", "Triple Axel / Dragon Claw / 60 70 / first opp"); ok(p1(a) > 95 and p1(b) < 5, f"told: {p1(a):.0f}% {p1(b):.0f}%")
ok("Garchomp" not in b.S["it_foe"] and any("Choice Scarf is likely" in t for t in b.S["notes"]) and b.speed()["scarf"] > 80, "a Scarf is likely, but not taken as a fact")
b.say("Triple Axel / Earthquake / 30 60"); ok("Garchomp" in b.S["nochoice"] and b.speed()["scarf"] == 0, "two different moves: no Scarf after all")
b = match(G, D, "Garchomp", "Triple Axel / Dragon Claw / 60 70 / opp item Choice Scarf"); ok({w for k, w in decide(b.S, b.md)[1] if k != "switch"} == {"Dragon Claw"}, "confirmed: it repeats its move or switches")
s = match(G, D, "Garchomp", "Triple Axel / Earthquake / 0 50"); ok(V.posterior(s._foe(s.S), s.S["spd"]["Garchomp"])[0][0].stats["spe"] < 192, "worked out from who fainted")
s = match(G, D, "Garchomp", "- / Earthquake / 0 100"); ok(len(s.S["spd"]["Garchomp"]) == 1 and s.S["spd"]["Garchomp"][0][3] is True, "we fainted before acting: they are faster")
for ln in ("Sucker Punch / Earthquake / 50 50 / first me", "switch Primarina / Earthquake / 50 100", "Pyro Ball / Earthquake / 50 50"): s = match(G, "Cinderace,Primarina,Dragonite-Mega", "Garchomp", ln); ok(not s.S["spd"], f"says nothing about Speed: {ln}")
s = match(G, D, "Hatterene", "Knock Off / Trick Room / 100 60"); ok(s.S["tr"] == 4 and p1(s) < 5, "Trick Room: the slower one moves first"); s.say("Knock Off / Psychic / 50 30 / first opp"); ok(s.S["spd"]["Hatterene"][0][3] is False, "and the order is read the other way round"); s.say("- / - / 50 30 / tr off"); ok(s.S["tr"] == 0 and p1(s) > 95, "over")
s = match(G, D, "Garchomp", "Knock Off / - / 100 60 / tw opp on"); ok(s.S["tw_foe"] == 3 and p1(s) < 5, "Tailwind doubles their Speed")
s = match(G, D, "Garchomp", "Knock Off / Rock Tomb / 60 70 / first me", "Knock Off / switch Milotic / 60 70", "Knock Off / switch Garchomp / 60 60"); ok(len(s.S["spd"]["Garchomp"]) == 1, "remembered after it leaves and returns")
s = match(G, D, "Garchomp", "Knock Off / Rock Tomb / 60 70"); ok(s.S["b_me"] == {"spe": -1}, "Rock Tomb slows us"); s = match(G, D, "Garchomp", "Knock Off / Rock Tomb / 60 70 / me spe-1"); ok(s.S["b_me"] == {"spe": -1}, "typed: counted once"); s = match(G, D, "Garchomp", "Knock Off / Rock Tomb / 100 70"); ok(not s.S["b_me"], "missed")
for bad in ("Knock Off / Earthquake / 50 50 / first", "Knock Off / Earthquake / 50 50 / charge opp Fli"):
    try: s.say(bad)
    except ValueError: continue
    raise SystemExit(f"FAILED accepted: {bad}")
shutil.rmtree(tmp); print("turns ok")
