"""One process per format and mode: reads one JSON request per line, answers one JSON line.

champs/dex.py fixes the format and the data folder at import time, so Singles, Doubles, live and practice each get their own
process. The UI only builds the same lines you could type in the terminal: Session stays the single source of truth and the
match file (live.json) is shared with `python -m champs play`.
"""
import json, sys, traceback
from .hp import read as read_hp

OUT, sys.stdout = sys.stdout, sys.stderr                 # library prints must not mix with the protocol

from ..dex import DATA, FORMAT, ITEMS, MOVES, SPECIES, effectiveness, species, tid
from .. import battle_model as B
from ..live import effects, foe_form, foe_mon, plain
from ..team_builder import load_team
from .. import updater as U
DOUBLES = FORMAT == "doubles"
if DOUBLES:
    from ..doubles_live import Session
    from ..doubles_team import choose_four
else: from ..live import Session, choose_three, decide, hits, send_in
from ..effects import PIVOT, AWAY, EXIT, enter_hazards
from ..sets import item_odds

SIZE, LEADS = (4, 2) if DOUBLES else (3, 1)
STATS = ("atk", "def", "spa", "spd", "spe"); STATUS = ("", "brn", "par", "psn", "tox", "slp", "frz", "ywn")
MEGA_OF = {s["from"] for s in SPECIES.values() if s["mega"]}
ses = None; picks_hint = None

def sync():
    """follow the match file, which the terminal may have changed"""
    global ses
    f = DATA / "live.json"
    if f.exists():
        d = json.loads(f.read_text(encoding="utf-8"))
        if not ses or ses.d != d: ses = Session(); ses.run()
    elif ses and ses.d["picks"]: ses = None              # finished somewhere else

def need_session():
    if not ses: raise ValueError("No match in progress")
    return ses

def started(): return (ses.v if DOUBLES else ses.S) is not None

def phase():
    if not ses: return "idle"
    if not ses.d["picks"]: return "picks"
    if not started(): return "leads"
    if DOUBLES: return "over" if ses.over() else "replace" if ses.need else "turn"
    S = ses.S
    return "over" if S["foe_left"] <= 0 or not any(h > 0 for h in S["me"].values()) else "replace" if S["need"] else "turn"

# ---------------------------------------------------------------- state for the page
def our_mon(n):
    m = ses.byp[n] if DOUBLES else next(m for m in ses.team if m.name == n)
    return dict(name=n, max=ses.d.get("maxhp", {}).get(n, m.stats["hp"]), moves=list(m.moves), item=m.item, can_mega=bool(m.mega), form=m.name)

def their_moves(n, mega, rev):
    if DOUBLES and n in ses.sheet: return list(ses.sheet[n]["moves"])
    bel = B.slot_belief(foe_form(n, mega), tuple(rev)); return sorted(bel, key=lambda m: -bel[m])[:10]

def foe_item(n, m):
    """Doubles: what it holds, seen or guessed, with the runners-up"""
    form = foe_form(n, m["mega"]); p = B.profile(form)[0]; odds = [] if p.mega and m["mega"] else [i for i in item_odds(p.name) if tid(i) in ITEMS and not ITEMS[tid(i)]["mega"]][:5]
    now = "" if m["used"] else m["item"]; return dict(item=p.item if now is None else now, item_seen=now is not None, items=odds)

def item_info(S, n, mega):
    """what it holds: seen in this match, or our best guess with the runners-up"""
    now = S["it_foe"].get(n); m = ses._foe(S, n); odds = [i for i in item_odds(m.name) if tid(i) in ITEMS and not ITEMS[tid(i)]["mega"]][:5] if not m.mega else []
    return dict(item=m.item if now is None else now, item_seen=now is not None, items=odds)

def on_entry(side, names):
    """{Pokemon: HP % it would have after coming in now}, only where entry hazards cost something"""
    S = ses.S; k = ("me", "foe")[side]; out = {}
    if not S["rocks_" + k] and not S["spikes_" + k]: return out
    for n in names:
        m = S["sets"][n] if side == 0 else ses._foe(S, n) if n in S["foe"] else foe_mon(foe_form(n, None)); h = S["me"][n] if side == 0 else S["foe"].get(n, {"hp": 1.})["hp"]
        z = max(.01, enter_hazards(m, h, "x", S["rocks_" + k], S["spikes_" + k], 0, effectiveness)[0])
        if z < h: out[n] = 100 * z
    return out

def sides():
    """[ours, theirs]: who is active, everybody known, who may come in, whether a Mega Evolution is still possible"""
    if DOUBLES:
        v, d = ses.v, ses.d; out = []; used = [ses._evolved(), ses.megaused]
        for i, x in enumerate(v["s"]):
            mons = []
            for n in (d["picks"] if i == 0 else list(x["mons"])):
                m = x["mons"].get(n); q = dict(hp=100 * m["hp"], st=m["st"], b={k: b for k, b in m["b"].items() if b}) if m else dict(hp=100., st="", b={})
                q.update(our_mon(n), mega=bool(m and m["evo"])) if i == 0 else q.update(name=n, mega=m["mega"] is True, moves=their_moves(n, m["mega"], m["rev"]), rev=list(m["rev"]), can_mega=n in MEGA_OF, **foe_item(n, m))
                if i == 0 and m and not q["mega"] and (m["used"] or m["item"] is not None): q["item"] = "" if m["used"] else m["item"]
                mons.append(q)
            unseen = [o for o in d["opp"] if o not in x["mons"]] if i and len(x["mons"]) < 4 else []
            bench = [m["name"] for m in mons if m["name"] not in x["act"] and m["hp"] > 0] + unseen
            out.append(dict(act=list(x["act"]), mons=mons, bench=bench, left=4 - x["dead"], mega_used=used[i]))
        return out
    S = ses.S; me = []; foe = []
    for n, h in S["me"].items(): me.append(dict(our_mon(n), hp=100 * h, st=S["st_me"].get(n, ""), b={k: b for k, b in S["b_me"].items() if b} if n == S["active"] else {}, mega=S["me_mega"] == n, type=S["ty_me"] if n == S["active"] else None, item=S["sets"][n].item))
    for n, x in S["foe"].items(): foe.append(dict(name=n, hp=100 * x["hp"], st=S["st_foe"].get(n, ""), b={k: b for k, b in S["b_foe"].items() if b} if n == S["foe_active"] else {}, mega=x["mega"] is True, type=S["ty_foe"] if n == S["foe_active"] else None, moves=their_moves(n, x["mega"], sorted(x["rev"])), rev=sorted(x["rev"]), can_mega=n in MEGA_OF, **item_info(S, n, x["mega"])))
    alive = lambda q, a: [m["name"] for m in q if m["hp"] > 0 and m["name"] != a]
    return [dict(act=[S["active"]], mons=me, bench=alive(me, S["active"]), left=sum(m["hp"] > 0 for m in me), mega_used=S["me_mega"] is not None, entry=on_entry(0, alive(me, None))),
            dict(act=[S["foe_active"]], mons=foe, bench=alive(foe, S["foe_active"]) + list(S["unseen"]), left=S["foe_left"], mega_used=S["foe_mega_used"], entry=on_entry(1, alive(foe, None) + list(S["unseen"])))]

def field():
    if not DOUBLES: S = ses.S; return dict(wx=S["wx"], wxt=S["wxt"], **{f"{k}_{o}": S[f"{k}_{s}"] for k in ("rocks", "spikes", "tspikes", "sub") for o, s in (("me", "me"), ("opp", "foe"))}, **{f"screens_{o}": max(S[f"scr_{s}"].values(), default=0) for o, s in (("me", "me"), ("opp", "foe"))}, tr=S["tr"], tw_me=S["tw_me"], tw_opp=S["tw_foe"], up_me=S["up_me"], up_opp=S["up_foe"], enc_opp=S["enc_foe"] and S["enc_foe"][0])
    v = ses.v; return dict(wx=v["wx"], wxt=v["wxt"], ter=v["ter"], tert=v["tert"], tr=v["tr"], tw_me=v["s"][0]["tw"], tw_opp=v["s"][1]["tw"])

def action(kind, what, target=None): return dict(kind=kind, what=plain(what) if DOUBLES and kind == "switch" else what, target=target)

def advice():
    """best action per slot (ready to copy into the form), runners-up and what they will probably do"""
    if DOUBLES:
        res, dist, S = ses.advice_data(); v, o, mega = res[0]; hold = [sl for sl in ses.may_evolve(S) if mega is None]
        best = [dict(action(*a), text=ses._say(a, S, 0, sl) + (", without Mega Evolving" if sl in hold and a[0] == "move" else ""), mega=mega == sl) if a else None for sl, a in enumerate(o)]
        nxt = [dict(text=" + ".join(ses._say(a, S, 0, i) for i, a in enumerate(q) if a) + (f", {ses.stay(S, q, m)}" if ses.stay(S, q, m) else ""), diff=w - v) for w, q, m in res[1:3]]
        foes = [dict(name=plain(S.act[1][sl].name), acts=[[ses._say(a, S, 1, sl), 100 * p] for a, p in list(dist[sl].items())[:4]]) for sl in (0, 1) if dist[sl]]
        return dict(best=best, next=nxt, foes=foes, close=len(res) > 1 and v - res[1][0] < .04, notes=ses.warnings(S, dist))
    S = ses.S; bring = {}; res, pr, _ = decide(S, ses.md, bring); v, k, w = res[0]; say = lambda k, w: f"switch to {plain(w)}" if k == "switch" else w
    ours = lambda k, w: say(k, w) + (f", then bring {plain(bring[w])}" if k == "move" and w in bring else "")
    return dict(best=[dict(action(k, w), into=bring.get(w, "") if k == "move" else "", text=ours(k, w), mega=bool(S["sets"][S["active"]].mega and k == "move" and S["me_mega"] is None))],
                next=[dict(text=ours(b, c), diff=a - v) for a, b, c in res[1:3]], hits=[dict(move=m, lo=100 * lo, hi=100 * hi) for m, lo, hi in hits(S)], foes=[dict(name=S["foe_active"], acts=[[say(*a), 100 * p] for a, p in list(pr.items())[:4]])], close=len(res) > 1 and v - res[1][0] < .05, notes=ses.warnings(pr), speed=ses.speed())

def replacements():
    """slots to fill, ours first, with our suggestion"""
    if DOUBLES: need = [dict(side=sd, slot=sl) for sd, sl in ses.need]; tips = ses.send_in()
    else: need = [dict(side=i, slot=0) for i in (0, 1) if ses.S["need"][i]]; tips = [n for _, n in send_in(ses.S)][:1] if ses.S["need"][0] else []
    for q in need: q["tip"] = tips.pop(0) if q["side"] == 0 and tips else None
    return need

def state(**extra):
    ph = phase(); out = dict(phase=ph, format=FORMAT, size=SIZE, leads=LEADS, **extra)
    if ph == "idle": out["progress"] = U.progress(); return out
    out["score"] = ses.d.get("score") or {}
    out.update(opp=ses.d["opp"], picks=ses.d["picks"], lines=ses.d["lines"], trained=round(ses.md.n) if hasattr(ses, "md") else None, team=[plain(m.name) if DOUBLES else m.name for m in ses.team])
    if ph == "picks": out["hint"] = picks_hint
    if started(): out.update(sides=sides(), field=field())
    if ph == "turn": out["advice"] = advice()
    if ph == "replace": out["need"] = replacements()
    return out

# ---------------------------------------------------------------- the page's form -> a typed line
def clean(x):
    """names go inside a typed line: separators must not slip in"""
    x = str(x or "").strip()
    if any(c in x for c in "/,>+\n"): raise ValueError(f"'{x}' has a character that is not allowed")
    return x

def turn_line(r):
    """structured turn -> (line, {our pokemon: max HP})"""
    S = sides(); acts, hps, ext, maxhp = [], [], [], {}; lab = lambda i: "Our" if i == 0 else "Their"
    for i, key in enumerate(("ours", "theirs")):
        slots = r.get(key) or []; megas = 0
        if len(slots) != LEADS: raise ValueError(f"{key}: expected {LEADS} action(s)")
        for sl, a in enumerate(slots):
            on = S[i]["act"][sl]
            if not on: acts.append("-"); hps.append(0.); continue
            kind, what, into = a.get("kind"), clean(a.get("what")), clean(a.get("into")); who = "me" if i == 0 else "opp"; num = str(sl + 1) if DOUBLES else ""
            if kind not in ("move", "switch", "none"): raise ValueError(f"What did {on} do?")
            if kind != "none" and not what: raise ValueError(f"Which {'move' if kind == 'move' else 'Pokemon'} for {on}?")
            if kind == "move" and tid(what) not in MOVES: raise ValueError(f"Unknown move '{what}'")
            tg = a.get("target"); t = {"none": "-", "switch": f"{'sw' if DOUBLES else 'switch'} {what}", "move": what}[kind]
            if DOUBLES and kind == "move" and tg in (0, 1, 2): t += f">{'ally' if tg == 2 else tg + 1}"
            if into:                                                    # also after a switch: one that comes in can be hit and leave again
                if kind == "switch" and into == what: raise ValueError(f"{into} came in and left: say who came in after it")
                if DOUBLES: t += f" + {into}"
                else:
                    if into not in S[i]["bench"] and not (kind == "switch" and into == on): raise ValueError(f"{into} cannot come in")
                    ext.append(f"in {into}" if i == 0 else f"opp in {into}")
                    if a.get("out"):
                        try: ext.append(("" if i == 0 else "opp ") + f"out {read_hp(a['out']):g}")
                        except ValueError as e: raise ValueError(f"{what if kind == 'switch' else on}, when it left: {e}") from None
                        if i == 0 and a["out"].get("max") not in (None, ""): maxhp[what if kind == "switch" else on] = float(a["out"]["max"])
            acts.append(t); end = into or (what if kind == "switch" else on)
            try: h = read_hp(a.get("hp"))
            except ValueError as e: raise ValueError(f"{end}: {e}") from None
            if i == 0 and a["hp"].get("max") not in (None, ""): maxhp[end] = float(a["hp"]["max"])
            hps.append(h); can = next((m["can_mega"] and not m["mega"] for m in S[i]["mons"] if m["name"] == on), False)
            if a.get("mega"):
                if S[i]["mega_used"]: raise ValueError(f"{lab(i)} side already Mega Evolved")
                if not can: raise ValueError(f"{on} cannot Mega Evolve")
                if kind == "switch": raise ValueError(f"{on} switched out, so it cannot have Mega Evolved")
                megas += 1
                if megas > 1: raise ValueError(f"{lab(i)} side can only Mega Evolve one Pokemon")
                ext.append(f"mega{num}" if DOUBLES and i else "opp mega" if i else "" if DOUBLES and kind == "move" else f"memega{num}" if DOUBLES else "me mega")
            elif i == 0 and can and kind == "move" and not S[0]["mega_used"]: ext.append(f"nomega{num}" if DOUBLES else "me nomega")
            st = a.get("st")
            if st is not None and h > 0:
                if st not in STATUS: raise ValueError(f"Unknown status '{st}'")
                ext.append(f"{who}{num} {st or 'ok'}")
            if a.get("item") is not None and h > 0:
                it = clean(a["item"])
                if it and tid(it) not in ITEMS: raise ValueError(f"Unknown item '{it}'")
                ext.append(f"{who}{num} item {it or 'none'}")
            for k, w in (("missed", "missed"), ("crit", "crit"), ("ate", "ate")):
                if a.get(k) and (not DOUBLES or k == "ate" and h > 0): ext.append(f"{who}{num} {w}")
            for k, b in (a.get("boosts") or {}).items():
                if k not in STATS or not isinstance(b, int) or not -6 <= b <= 6: raise ValueError("Stat changes go from -6 to +6")
                if b and h > 0: ext.append(f"{who}{num} {k}{b:+d}")
    f = r.get("field") or {}; on = lambda x: "on" if x else "off"
    if f.get("wx"): ext.append(f"wx {clean(f['wx']).lower()}")
    if f.get("tr") is not None: ext.append(f"tr {on(f['tr'])}")
    for k in ("me", "opp"):
        if f.get("tw_" + k) is not None: ext.append(f"tw {k} {on(f['tw_' + k])}")
    if DOUBLES:
        if f.get("ter"): ext.append(f"terr {clean(f['ter']).lower()}")
    else:
        if r.get("first") is not None:
            if r["first"] not in ("me", "opp"): raise ValueError("Who moved first: me or opp")
            ext.append(f"first {r['first']}")
        for k in ("me", "opp"):
            if f.get("up_" + k) is False: ext.append(f"charge {k} none")
            if k == "opp" and f.get("enc_opp") is False: ext.append("opp enc none")
            if f.get("sub_" + k) is not None: ext.append(f"sub {k} {on(f['sub_' + k])}")
            for h, top in (("spikes", 3), ("tspikes", 2)):
                n = f.get(f"{h}_{k}")
                if n is not None:
                    if n not in range(top + 1): raise ValueError(f"{h}: 0 to {top} layers")
                    ext.append(f"{h} {k} {n}")
            if f.get("screens_" + k) is not None: ext.append(f"screens {k} {'on' if f['screens_' + k] else 'none'}")
            if f.get("rocks_" + k) is not None: ext.append(f"rocks {k}" + ("" if f["rocks_" + k] else " gone"))
    ln = " / ".join(acts + [" ".join(f"{h:g}" for h in hps)]); ext = [e for e in ext if e]
    return ln + (" / " + ", ".join(ext) if ext else ""), maxhp

# ---------------------------------------------------------------- requests
def op_info(r):
    known = B._names(); names = sorted({plain(n) for n in known}) ; rest = sorted({s["name"] for s in SPECIES.values() if not s["mega"] and not s.get("battleOnly")} - set(names))
    return dict(charges={m["name"]: k in AWAY for k, m in MOVES.items() if m["charge"]}, pivots=sorted(MOVES[m]["name"] for m in PIVOT), exits=sorted(s["name"] for s in SPECIES.values() if EXIT & set((species(s["from"]) if s["mega"] else s)["abilities"])), items=sorted(i["name"] for i in ITEMS.values() if not i["mega"]), species=names + rest, moves=sorted(m["name"] for m in MOVES.values()), team=[dict(name=plain(m.name) if DOUBLES else m.name, max=m.stats["hp"]) for m in load_team()])

def op_new(r):
    global ses, picks_hint
    opp = [str(x).strip() for x in r.get("opp") or [] if str(x).strip()]
    if len(opp) != 6: raise ValueError(f"I need all six Pokemon from team preview (you gave {len(opp)})")
    if len({species(o)["base"] for o in opp}) != 6: raise ValueError("The same Pokemon is there twice")
    if (DATA / "live.json").exists() and not r.get("force"): raise ValueError("There is already a match in progress")
    score = U.read_score(**(r.get("score") or {})); s = Session(opp); best = (choose_four if DOUBLES else choose_three)(s.team, s.d["opp"], effects=effects())
    picks_hint = [dict(p=100 * p, names=[plain(n) if DOUBLES else n for n in t]) for p, t in best[:3] if p > .02 or t is best[0][1]]
    if score: s.d["score"] = score
    if r.get("force"): shelve()
    ses = s; return state()

def shelve():
    """keep an abandoned match on disk without learning from it"""
    f = DATA / "live.json"
    if f.exists():
        d = json.loads(f.read_text(encoding="utf-8")); (DATA / "abandoned").mkdir(exist_ok=True); f.replace(DATA / "abandoned" / f"{d.get('start', 0)}.json")

def op_picks(r):
    s = need_session()
    if s.d["picks"]: raise ValueError("The team is already chosen")
    p = [s.ours(str(x)) for x in r.get("picks") or []]
    if len(p) != SIZE or len(set(p)) != SIZE: raise ValueError(f"Pick exactly {SIZE}")
    s.d["picks"] = p; s.save(); s.run(); return state()

def op_score(r):
    """scores typed or corrected after the match has started"""
    s = need_session(); z = U.read_score(**(r.get("score") or {})); s.d.pop("score", None)
    if z: s.d["score"] = z
    if s.d["picks"]: s.save(); s.run()
    return state()

def op_leads(r):
    s = need_session(); ns = [clean(x) for x in r.get("names") or []]
    if phase() != "leads": raise ValueError("The match has already started")
    if len(ns) != LEADS or not all(ns): raise ValueError(f"I need {LEADS} lead(s)")
    s.say(f"start / {', '.join(s.d['picks'][:LEADS])} / {', '.join(ns)}"); return state()

def op_turn(r):
    s = need_session()
    if phase() != "turn": raise ValueError("Not waiting for a turn")
    ln, mx = turn_line(r); s.say(ln)
    if mx: s.d.setdefault("maxhp", {}).update(mx); s.save()
    return state()

def op_replace(r):
    s = need_session()
    if phase() != "replace": raise ValueError("Nobody needs to be replaced")
    ns = [clean(x) for x in r.get("names") or []]
    if DOUBLES: ln = "in / " + " / ".join(ns); ok = len(ns) == len(s.need) and all(ns)
    else:
        need = s.S["need"]; ok = len(ns) == sum(need) and all(ns); it = iter(ns); ln = "in / " + " / ".join(next(it, "-") if q else "-" for q in need); ext = []; it = iter(r.get("then") or [])
        for k, q in enumerate(need):                                    # it left at once: Stealth Rock took it to half HP
            t = clean(next(it, "")) if q else ""
            if t: ext.append(("opp in " if k else "in ") + t)
        if ext: ln += " / " + ", ".join(ext)
    if not ok: raise ValueError("Say who comes in")
    s.say(ln); return state()

def op_line(r):
    s = need_session(); ln = str(r.get("line") or "").strip()
    if not s.d["picks"] or not started() and not ln.lower().startswith("sheet "): raise ValueError("Choose the leads first")
    if not ln or ln.lower() in ("undo", "win", "loss", "quit", "state", "help"): raise ValueError("Type a turn here; use the buttons for everything else")
    s.say(ln); return state()

def op_undo(r): need_session().undo(); return state()

def op_finish(r):
    global ses
    s = need_session()
    if r.get("result") not in ("win", "loss"): raise ValueError("win or loss?")
    if not started(): raise ValueError("The match has not started")
    n = s.finish(r["result"]); ses = None; ms = U.matches(); p, w = U.reward(ms[-1], ms[:-1]); return state(learned=n, expected=100 * p, reward=w)

def op_discard(r):
    global ses
    shelve(); ses = None; return state()

OPS = dict(info=op_info, state=lambda r: state(), new=op_new, picks=op_picks, score=op_score, leads=op_leads, turn=op_turn, replace=op_replace, line=op_line, undo=op_undo, finish=op_finish, discard=op_discard)

def handle(r):
    try:
        if r["op"] != "info": sync()
        if "at" in r and ses and r["at"] != len(ses.d["lines"]): return dict(error="The match moved on (another tab or the terminal). This is the current state.", state=state())
        return OPS[r["op"]](r)
    except (ValueError, KeyError, IndexError, StopIteration, SystemExit) as e:
        if not isinstance(e, (ValueError, SystemExit)): traceback.print_exc()
        return dict(error=str(e).strip("\"'") or "That turn could not be read")

if __name__ == "__main__":
    for ln in sys.stdin:
        try: a = json.dumps(handle(json.loads(ln)), default=lambda o: o.item())        # numpy numbers
        except Exception as e: traceback.print_exc(); a = json.dumps(dict(error=f"Internal error: {e!r}"))
        print(a, file=OUT, flush=True)
