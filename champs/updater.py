"""STEP 4 - learn from our own matches and propose changes to the team.

P(win) = sigmoid(b0 + b1*V + sum(w[our picks]) - sum(u[their picks or, if unknown, their team / 2]))
V = value of the pick-3 game from the team builder. Gaussian priors keep w, u near 0 until results say otherwise.
Fitted by MAP + Laplace, so every member's effect has an uncertainty.
"""
import json
from collections import Counter
from datetime import datetime
from math import erf, sqrt
import numpy as np
from .dex import DATA, species
from .engine import duel
from .sets import usage, infer_sets
from .team_builder import Meta, load_team, save_team, _stat_name, export
from .dex import FORMAT
if FORMAT == "doubles": from .doubles_team import DoublesMeta as Meta

FILE = lambda: DATA / "matches.jsonl"
PRIOR = dict(b0=(0., .5), b1=(2., 1.), w=(0., .5), u=(0., .5), gap=(.3, .3), low=(.3, .5))
VERSION = "2027-01-02 two turns"          # written with every match, to compare versions of the tool later
TIERS = ("Poke Ball", "Great Ball", "Ultra Ball", "Master Ball", "Championship"); SCORED = TIERS[3:]

def read_score(tier=None, me=None, opp=None):
    """what the game shows at the start -> dict(tier, me, opp), without what is unknown. Only Master Ball and above have a score"""
    out = {}
    for k, x in (("me", me), ("opp", opp)):
        if x in (None, ""): continue
        try: v = float(str(x).replace(",", "."))
        except ValueError: raise ValueError(f"The score must be a number, not '{x}'") from None
        if not 0 < v < 1e5: raise ValueError("The score must be between 1 and 99999")
        out[k] = v
    if tier and tier not in TIERS: raise ValueError(f"Unknown tier '{tier}'")
    if out and tier and tier not in SCORED: raise ValueError(f"{tier} has no score: leave it empty or choose Master Ball")
    if tier or out: out["tier"] = tier or "Master Ball"
    return out

def importance(score):
    """how much their decisions teach: 3 as always, more when their score shows that they are strong"""
    s = score or {}; return 3. if "opp" not in s else 6. if s["opp"] >= s.get("me", 1e9) else 4.

def record(opp, picks, result, opp_picks=(), note="", score=None):
    team = load_team(); names = {m.base: m.name for m in team} | {m.name: m.name for m in team}
    canon = lambda n: names.get(species(n)["name"]) or names.get(species(n)["base"])
    mine = [canon(p) for p in picks]
    if None in mine or len(set(mine)) != Meta.K: raise SystemExit(f"--picks must be {Meta.K} of your team: {[m.name for m in team]}")
    opp = [species(o)["name"] for o in opp]; opp_picks = [species(o)["name"] for o in opp_picks]
    if not Meta.K <= len(opp) <= 6: raise SystemExit("--opp needs the Pokemon from team preview")
    if not {species(o)["base"] for o in opp_picks} <= {species(o)["base"] for o in opp}: raise SystemExit("--opp-picks must come from --opp")
    r = dict(date=datetime.now().isoformat(timespec="seconds"), team=[m.name for m in team], picks=mine, opp=opp, opp_picks=opp_picks, win=int(result == "win"), note=note, version=VERSION, **({"score": score} if score else {}))
    with FILE().open("a", encoding="utf-8") as f: f.write(json.dumps(r) + "\n")
    return r

def matches():
    return [json.loads(x) for x in FILE().read_text(encoding="utf-8").splitlines() if x.strip()] if FILE().exists() else []

def _known(n):
    try: return _stat_name(n)
    except SystemExit: return None

def fit(ms):
    """returns names, posterior mean, covariance"""
    mine = sorted({p for m in ms for p in m["picks"]}); base = lambda n: species(n)["base"]
    opp = sorted({base(o) for m in ms for o in (m["opp_picks"] or m["opp"])})
    extra = [k for k in ("gap", "low") if any(k in _level(m) for m in ms)]      # nothing changes while no match has a score or a tier
    cols = ["b0", "b1"] + extra + [("w", n) for n in mine] + [("u", n) for n in opp]; ix = {c: i for i, c in enumerate(cols)}
    X = _design(ms, ix); y = np.array([m["win"] for m in ms], float)
    mu = np.array([PRIOR[c if isinstance(c, str) else c[0]][0] for c in cols]); prec = np.array([PRIOR[c if isinstance(c, str) else c[0]][1] ** -2 for c in cols])
    b = mu.copy()
    for _ in range(50):                                             # Newton
        p = 1 / (1 + np.exp(-np.clip(X @ b, -30, 30))); g = X.T @ (y - p) - prec * (b - mu); H = (X * (p * (1 - p))[:, None]).T @ X + np.diag(prec)
        d = np.linalg.solve(H, g); b += d
        if abs(d).max() < 1e-8: break
    return ix, b, np.linalg.inv(H)

def _level(m):
    """how strong the opponent was, from what the game showed"""
    s = m.get("score") or {}; out = {}
    if "me" in s and "opp" in s: out["gap"] = float(np.clip((s["me"] - s["opp"]) / 100, -5, 5))
    if s.get("tier") and s["tier"] not in SCORED: out["low"] = 1.
    return out

def _design(ms, ix):
    """one row per match; what the fit has never seen counts as average"""
    base = lambda n: species(n)["base"]; X = np.zeros((len(ms), len(ix)))
    for r, m in enumerate(ms):
        X[r, 0] = 1
        for k, v in _level(m).items():
            if k in ix: X[r, ix[k]] = v
        seen = m["opp_picks"] or m["opp"]; k = [x for x in map(_known, seen) if x]
        if k and all(_known(p) for p in m["picks"]):
            D = np.array([[Meta.pair(infer_sets(_known(p), 1)[0], infer_sets(o, 1)[0]) for o in k] for p in m["picks"]])
            X[r, 1] = .5 * D.max(0).mean() + .5 * D.min(1).mean()
        for p in m["picks"]:
            if ("w", p) in ix: X[r, ix[("w", p)]] = 1
        for o in seen:
            if ("u", base(o)) in ix: X[r, ix[("u", base(o))]] = -Meta.K / len(seen)
    return X

def reward(m, before):
    """(chance to win that we gave match m knowing only the earlier ones, result minus that chance)"""
    if len(before) < 5: p = .5
    else:
        ix, b, _ = fit(before); z = _design([m], ix)[0] @ b + sum(PRIOR[k][0] * v for k, v in _level(m).items() if k not in ix); p = float(1 / (1 + np.exp(-z)))
    return p, m["win"] - p

def progress(ms=None):
    """the score over time: dict(now, best, first, n, last=[...]) from the matches that have one; None without any. Each one is the score BEFORE that match"""
    s = [m["score"]["me"] for m in (matches() if ms is None else ms) if "me" in (m.get("score") or {})]
    return dict(now=s[-1], best=max(s), first=s[0], n=len(s), last=s[-10:]) if s else None

phi = lambda z: .5 * (1 + erf(z / sqrt(2)))

def facing():
    """how often each Pokemon appeared in the teams we met"""
    ms = matches()
    if not ms: return None
    c = Counter(k for m in ms for o in m["opp"] for k in [_known(o)] if k); c["_n"] = len(ms); return c

def review(threshold=.8, apply=False, top=60, min_matches=10):
    team = load_team(); names = [m.name for m in team]; ms = matches(); out = []
    if not ms: raise SystemExit("No matches recorded yet. Finish a match with `play`, or use `record`")
    ix, b, C = fit(ms); wins = sum(m["win"] for m in ms); print(f"{len(ms)} matches, {wins} wins ({100 * wins / len(ms):.0f}%)\n")
    z = progress(ms)
    if z: print(f"Master Ball score at the start of the last match: {z['now']:.0f} (first {z['first']:.0f}, best {z['best']:.0f}, {z['n']} matches)\n")
    print(f"{'member':22s} {'picked':>6s} {'W-L':>7s}  effect on win chance (posterior)")
    for n in names:
        g = [m for m in ms if n in m["picks"]]; w = sum(m["win"] for m in g); i = ix.get(("w", n))
        mean, sd = (b[i], sqrt(C[i, i])) if i is not None else PRIOR["w"]
        print(f"{n:22s} {len(g):6d} {w:3d}-{len(g) - w:<3d}  {25 * mean:+5.1f} pts  (P(harmful) = {phi(-mean / sd):.2f})")
    meta = Meta(top=top, facing=facing())
    idx = []
    for m in team:
        f = [i for i in meta.find(m.name) if meta.cands[i].item == m.item] or meta.find(m.name)
        if not f: raise SystemExit(f"{m.name} is outside the top {top}; raise --top")
        idx.append(f[0])
    meta_v = lambda t: float(meta.values(t, 60)[0].mean()); v0, s0 = meta_v(idx), meta.score(idx)
    for s in range(6):
        i = ix.get(("w", names[s])); mw, vw = (b[i], C[i, i]) if i is not None else (0., PRIOR["w"][1] ** 2)
        alts = sorted(((meta.score(t), c) for c in range(len(meta.cands)) for t in [idx[:s] + [c] + idx[s + 1:]] if c not in idx and meta.legal(t)), reverse=True)[:3]
        for _, c in alts:
            t = idx[:s] + [c] + idx[s + 1:]; j = ix.get(("w", meta.cands[c].name)); mj, vj = (b[j], C[j, j]) if j is not None else (0., PRIOR["w"][1] ** 2)
            gain = b[1] * (meta_v(t) - v0) + Meta.K / 6 * (mj - mw); sd = sqrt((Meta.K / 6) ** 2 * (vw + vj) + (meta_v(t) - v0) ** 2 * C[1, 1])
            out.append((phi(gain / sd), gain, s, c))                    # K/6: how often a member is picked
    out.sort(reverse=True); print("\nBest single swaps (against the field you actually meet):")
    shown = {}
    for o in out: shown.setdefault((o[2], meta.cands[o[3]].name), o)
    for p, g, s, c in list(shown.values())[:3]: print(f"  {names[s]} -> {meta.cands[c].name} @ {meta.cands[c].item}:  P(better) = {p:.2f}, about {25 * g:+.1f} pts win chance")
    p, g, s, c = out[0]
    if len(ms) < min_matches: print(f"\nKeep the team: {len(ms)} matches is too few to judge (minimum {min_matches}).")
    elif p < threshold: print(f"\nKeep the team: no swap reaches P(better) >= {threshold}.")
    elif apply:
        new = list(team); new[s] = meta.cands[c]
        save_team(team, DATA / f"team-before-{datetime.now():%Y%m%d-%H%M%S}.json"); save_team(new); print(f"\nSwapped. Old team backed up.\n\n{export([new[s]])}")
    else: print("\nRecommended: first swap above. Re-run with --apply to make it.")
    return out
