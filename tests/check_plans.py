"""Entry hazards after a KO, boosts that lead nowhere, healing loops, screens, uses left, and bulk learned from damage.
python tests/check_plans.py"""
import os, pathlib, shutil, sys, tempfile
root = pathlib.Path(__file__).resolve().parent.parent; sys.path.insert(0, str(root)); tmp = pathlib.Path(tempfile.mkdtemp()); src = pathlib.Path(os.environ.get("CHAMPS_TESTDATA", root / "data"))
for f in ("stats.json", "battle_model.json", "seen_items.json"): shutil.copy(src / f, tmp)
t = (root / "tests" / "team_singles.json").read_text().replace('"Haze"', '"Roost"'); (tmp / "team.json").write_text(t); os.environ.update(CHAMPS_DATA=str(tmp), CHAMPS_FORMAT="singles")
from champs.live import *
def ok(c, what):
    if not c: raise SystemExit(f"FAILED {what}")
def match(opp, picks, *lines): s = Session(opp.split(",")); s.d["picks"] = picks.split(","); s.d["lines"] = [f"start / {s.d['picks'][0]} / {lines[0]}", *lines[1:]]; s.run(); return s
val = lambda s: {w: v for v, _, w in decide(s.S, s.md)[0]}
near = lambda a, b, e=.006: abs(a - b) < e
# --- hazards hit whoever comes in after a KO, and break Multiscale and the Focus Sash
O = "Hippowdon,Salamence,Garchomp,Corviknight,Primarina,Ninetales-Alola"
s = match(O, "Cinderace,Dragonite-Mega,Meowscarada", "Hippowdon", "Pyro Ball / Stealth Rock / 90 70", "Pyro Ball / Earthquake / 0 40", "in / Dragonite-Mega / -"); ok(near(s.S["me"]["Dragonite-Mega"], .75), "Stealth Rock takes a quarter of Dragonite"); ok(any("Stealth Rock" in t for t in s.S["notes"]), "and it says so")
s = match(O, "Cinderace,Dragonite-Mega,Meowscarada", "Hippowdon", "Pyro Ball / Spikes / 90 70", "Pyro Ball / Earthquake / 0 40", "in / Dragonite-Mega / -"); ok(s.S["me"]["Dragonite-Mega"] == 1, "Spikes do not reach a Flying type")
s.undo(); s.say("in / Meowscarada / -"); ok(near(s.S["me"]["Meowscarada"], .875), "Spikes take 1/8"); s.say("Flower Trick / Earthquake / 40 0"); s.say("in / - / Salamence"); ok(s.S["foe"]["Salamence"]["hp"] == 1, "their side is clean")
s = match(O, "Cinderace,Dragonite-Mega,Meowscarada", "Hippowdon", "Pyro Ball / Stealth Rock / 90 70", "switch Dragonite-Mega / Earthquake / 75 70"); ok(near(s.S["me"]["Dragonite-Mega"], .75), "the HP typed after a switch already has the damage")
# --- a boost at +6, healing at full HP
s = match(O, "Golisopod-Mega,Cinderace,Meowscarada", "Corviknight", *["Swords Dance / Iron Defense / 100 100"] * 3); S = s.S; ok(S["b_me"] == {"atk": 6} and S["b_foe"] == {"def": 6} and S["stuck"] == 3, "three boosts, three answers"); v = val(s); ok(max(v, key=v.get) != "Swords Dance", f"no fourth Swords Dance {v}")
s = match(O, "Dragonite-Mega,Cinderace,Meowscarada", "Garchomp", "Flamethrower / Swords Dance / 100 80"); v = val(s); ok(max(v, key=v.get) != "Roost", "Roost at full HP does nothing")
# --- Roost against an attack that takes the same back
L = ["Thunderbolt / Moonblast / 53 44", "Roost / Moonblast / 55 44", "Roost / Moonblast / 54 44"]; s = match(O, "Dragonite-Mega,Cinderace,Meowscarada", "Primarina", *L); ok(s.S["loop"] == 2, "two heals that led nowhere"); v = val(s); ok(v["Thunderbolt"] > v["Roost"], f"out of the loop {v}"); ok(s.S["used_me"]["Dragonite-Mega"] == {"Thunderbolt": 1, "Roost": 2}, "uses are counted")
s = match(O, "Dragonite-Mega,Cinderace,Meowscarada", "Primarina", "Thunderbolt / Moonblast / 53 60", "Roost / Moonblast / 55 48", "Roost / Moonblast / 54 36"); ok(s.S["loop"] == 0, "healing while they lose HP is progress")
s = match(O, "Dragonite-Mega,Cinderace,Meowscarada", "Primarina", *["Roost / Calm Mind / 60 100"] * 8); ok("Roost" not in val(s), "eight uses and no more")
# --- healing follows the HP that is missing
s = match(O, "Golisopod-Mega,Cinderace,Meowscarada", "Corviknight"); p = lambda h: sum(q for (k, m), q in s.md.predict("Corviknight", "Golisopod-Mega", h, 100, "attack")[0].items() if m == "Roost")
if s.md.H is not None: ok(p(100) < .12 and p(45) > 2 * p(100), f"Roost at full HP {p(100):.2f}, at 45% {p(45):.2f}")
else: print("(this model was trained before healing by HP existed)")
# --- screens
g = foe_mon("Garchomp"); d = next(m for m in load_team() if m.name == "Dragonite-Mega"); a = damage(d, g, "Draco Meteor"); ok(near(damage(d, g, "Draco Meteor", boosts={"d_ls": 3}) / a, .5, .02) and damage(d, g, "Draco Meteor", boosts={"d_rf": 3}) == a, "Light Screen halves special damage only")
m = next(m for m in load_team() if m.name == "Meowscarada"); ok(damage(m, g, "Flower Trick", boosts={"d_rf": 3}) == damage(m, g, "Flower Trick"), "critical hits ignore them")
s = match(O, "Primarina,Cinderace,Meowscarada", "Ninetales-Alola", "Moonblast / Aurora Veil / 100 70"); ok(s.S["scr_foe"] == {"rf": 7, "ls": 7}, "Aurora Veil with the usual Light Clay, seven turns left"); x = hits(s.S); s.S["scr_foe"] = {}; ok(near(x[0][2] / hits(s.S)[0][2], .5, .03), "our damage shows it"); s = match(O, "Primarina,Cinderace,Meowscarada", "Ninetales-Alola", "Moonblast / Aurora Veil / 100 70", "Moonblast / switch Garchomp / 100 60"); ok(s.S["scr_foe"]["ls"] == 6, "it stays when they switch"); ok(match(O, "Primarina,Cinderace,Meowscarada", "Ninetales-Alola", "Moonblast / Aurora Veil / 100 70 / screens opp none").S["scr_foe"] == {}, "correction")
# --- bulk
s = match(O, "Dragonite-Mega,Cinderace,Meowscarada", "Garchomp"); one = hits(s.S)[0][2]; name = hits(s.S)[0][0]; low = one * .925 * .6
s = match(O, "Dragonite-Mega,Cinderace,Meowscarada", "Garchomp", f"{name} / Earthquake / 100 {100 - 100 * low:.1f} / opp item none", f"{name} / Earthquake / 100 {100 - 200 * low:.1f}"); ok(.5 < hits(s.S)[0][2] / one < .85, f"two weak hits: it is bulkier {hits(s.S)[0][2] / one:.2f}")
s = match(O, "Dragonite-Mega,Cinderace,Meowscarada", "Garchomp", f"{name} / Earthquake / 100 {100 - 100 * one * .925:.1f} / opp item none"); ok(.9 < hits(s.S)[0][2] / one < 1.1, "a normal hit changes little")
# --- moves that were scripts
ok(heals(MOVES["synthesis"]) == .5 and heals(MOVES["synthesis"], "Sun") > .6 and heals(MOVES["synthesis"], "Rain") == .25, "Synthesis"); ok(MOVES["roost"]["pp"] == 8 and MOVES["moonblast"]["pp"] == 16, "uses")
print("check_plans ok")
