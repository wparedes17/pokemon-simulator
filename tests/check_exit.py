"""Emergency Exit: a Pokemon that leaves when a hit takes it to half HP, also in the turn it came in.
python tests/check_exit.py"""
import os, pathlib, shutil, sys, tempfile
root = pathlib.Path(__file__).resolve().parent.parent; sys.path.insert(0, str(root)); tmp = pathlib.Path(tempfile.mkdtemp()); src = pathlib.Path(os.environ.get("CHAMPS_TESTDATA", root / "data"))
for f in ("stats.json", "battle_model.json", "seen_items.json"): shutil.copy(src / f, tmp)
t = (root / "tests" / "team_singles.json").read_text().replace('"Haze"', '"Roost"'); (tmp / "team.json").write_text(t); os.environ.update(CHAMPS_DATA=str(tmp), CHAMPS_FORMAT="singles")
from champs.live import *
def ok(c, what):
    if not c: raise SystemExit(f"FAILED {what}")
O = "Golisopod,Greninja,Heatran,Hippowdon,Corviknight,Garchomp"
def match(picks, *lines): s = Session(O.split(",")); s.d["picks"] = picks.split(","); s.d["lines"] = [f"start / {s.d['picks'][0]} / {lines[0]}", *lines[1:]]; s.run(); return s
def bad(s, ln, what):
    try: s.say(ln)
    except ValueError: return
    raise SystemExit(f"FAILED {what}")
near = lambda a, b, e=.006: abs(a - b) < e; hp = lambda s: {n: round(100 * f["hp"]) for n, f in s.S["foe"].items()}
D = "Dragonite-Mega,Cinderace,Meowscarada"
# --- theirs: in, hit, out; a third one or the first one comes in
s = match(D, "Greninja", "Thunderbolt / switch Golisopod / 100 100 / opp in Heatran, opp out 38"); ok(s.S["foe_active"] == "Heatran" and hp(s) == {"Greninja": 100, "Golisopod": 38, "Heatran": 100} and s.S["foe_left"] == 3 and s.S["foe_entry"], "a third one comes in"); ok(s.S["foe"]["Golisopod"]["mega"] is None, "it can still Mega Evolve"); ok(decide(s.S, s.md)[0], "advice")
s = match(D, "Greninja", "Thunderbolt / switch Golisopod / 100 91 / opp in Greninja, opp out 38"); ok(s.S["foe_active"] == "Greninja" and hp(s) == {"Greninja": 91, "Golisopod": 38}, "the first one returns, with the HP typed at the end"); s.undo(); ok(s.S["foe_active"] == "Greninja" and hp(s) == {"Greninja": 100}, "undo")
bad(s, "Thunderbolt / switch Golisopod / 100 91 / opp in Golisopod, opp out 38", "it cannot replace itself"); bad(s, "Thunderbolt / switch Golisopod / 100 91 / opp out 38", "who came in?")
s = match(D, "Greninja", "Thunderbolt / switch Golisopod / 100 0 / opp in Heatran, opp out 38"); ok(s.S["need"] == (False, True) and s.S["foe_left"] == 2, "the newcomer can faint too")
# --- it attacked and left, or left before attacking: who was first
s = match(D, "Golisopod", "Thunderbolt / Leech Life / 80 100 / opp in Heatran, opp out 30"); ok(len(s.S["spd"].get("Golisopod", ())) == 1 and s.S["foe"]["Golisopod"]["hp"] == .3 and s.S["foe_active"] == "Heatran", "it attacked, was hit and left")
low = s.S["spd"]["Golisopod"][0]; s = match(D, "Golisopod", "Thunderbolt / - / 100 100 / opp in Heatran, opp out 30"); ok(s.S["spd"]["Golisopod"][0] != low, "leaving before it attacks means the opposite about its Speed")
s = match(D, "Golisopod", "Thunderbolt / Leech Life / 80 40"); ok(any("Emergency Exit should" in x for x in s.S["notes"]), "half HP and still there: a hint"); s = match(D, "Golisopod", "Thunderbolt / Leech Life / 80 40 / opp mega"); ok(not any("Emergency Exit" in x for x in s.warnings()), "a Mega does not leave")
ok(any("leaves when a hit" in x for x in match(D, "Golisopod").warnings()), "the page says so")
# --- ours
G = "Primarina,Golisopod-Mega,Cinderace"
s = match(G, "Garchomp", "switch Golisopod-Mega / Earthquake / 100 100 / in Cinderace, out 47"); ok(s.S["active"] == "Cinderace" and near(s.S["me"]["Golisopod-Mega"], .47) and s.S["me"]["Primarina"] == 1 and s.S["me_mega"] is None and s.S["my_entry"], "ours comes in and leaves")
s = match(G, "Garchomp", "switch Golisopod-Mega / Earthquake / 88 100 / in Primarina, out 47"); ok(s.S["active"] == "Primarina" and near(s.S["me"]["Primarina"], .88), "ours returns")
# --- after a KO, Stealth Rock is enough
s = match(D, "Golisopod", "Thunderbolt / Leech Life / 80 100 / opp in Greninja, opp out 60, rocks opp", "Thunderbolt / - / 80 0", "in / - / Golisopod / opp in Heatran, opp out 47"); ok(s.S["foe_active"] == "Heatran" and hp(s)["Golisopod"] == 47 and s.S["need"] is None and s.S["foe_left"] == 2, "it leaves at once after a KO"); s.undo(); bad(s, "in / - / Golisopod / in Cinderace", "ours did not come in")
# --- the look-ahead: the value of a hit counts that somebody else is there afterwards
import champs.live as L
def table(s, on):
    keep = X.EXIT; X.EXIT = keep if on else set(); L.unevolved.cache_clear()
    try: return {w: v for v, _, w in decide(s.S, s.md)[0]}
    finally: X.EXIT = keep
s = match(D, "Golisopod"); s.S["foe"]["Golisopod"]["mega"] = False; a, b = table(s, True), table(s, False); ok(any(abs(a[k] - b[k]) > .01 for k in a), f"it changes the advice {a} {b}")
s.S["foe"]["Golisopod"]["hp"] = .45; a, b = table(s, True), table(s, False); ok(all(abs(a[k] - b[k]) < 1e-9 for k in a), "already below half: it stays"); s.S["foe"]["Golisopod"].update(mega=True, hp=1.)
s = match(G, "Garchomp"); a, b = table(s, True), table(s, False); ok(all(v == v and abs(v) < 6 for v in a.values()), "ours can leave too")
print("exit ok")
