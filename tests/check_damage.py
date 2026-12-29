"""Compare our damage with @smogon/calc on real meta sets: python tests/check_damage.py <calc package dir>"""
import json, random, subprocess, sys, statistics as st
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent.parent))
from champs.sets import load_pool; from champs.engine import damage; from champs.dex import MOVES, tid
pool = load_pool(100); random.seed(3); cases = []
while len(cases) < 4000:
    a, b = random.sample(pool, 2); m = random.choice(a.moves)
    if MOVES[tid(m)]["cat"] != "Status": cases.append((a, b, m))
s = lambda m: dict(name=m.name, item=m.item, ability=m.ability, nature=m.nature, evs=dict(zip(("hp","atk","def","spa","spd","spe"), m.pts)))
js = """const {calculate,Generations,Pokemon,Move}=require(process.argv[1]+'/dist');const g=Generations.get(0);
const c=JSON.parse(require('fs').readFileSync(0));console.log(JSON.stringify(c.map(([a,b,m])=>{try{const P=x=>new Pokemon(g,x.name,{...x,level:50});
const mv=new Move(g,m);const d=calculate(g,P(a),P(b),mv).damage;const f=Array.isArray(d)?(Array.isArray(d[0])?d.map(r=>r.reduce((x,y)=>x+y)/r.length).reduce((x,y)=>x+y):d.reduce((x,y)=>x+y)/d.length):d;return f}catch(e){return 'ERR '+e.message}})))"""
r = json.loads(subprocess.run(["node", "-e", js, sys.argv[1]], input=json.dumps([(s(a), s(b), m) for a, b, m in cases]), capture_output=True, text=True, check=True).stdout)
bad, n, err = [], 0, 0
for (a, b, m), t in zip(cases, r):
    if isinstance(t, str) or t is None: err += 1; continue
    o = damage(a, b, m); n += 1
    if abs(o - t) > max(3, .06 * t): bad.append((a.name, a.ability, a.item, m, b.name, b.ability, b.item, round(o), round(t)))
print(f"{n} compared, {err} not in that calculator version, {len(bad)} off by >6%  ({100*(1-len(bad)/n):.1f}% agree)")
from collections import Counter
print(Counter((x[3]) for x in bad).most_common(15)); [print(x) for x in bad[:14]]
