// Plays battles in the real Showdown simulator between two copies of a simple human-like bot.
// node tests/simulate.js <ps dir> <jobs.json> <out.json>   jobs: [{p1:[sets],p2:[sets]}]
const [,, PS, IN, OUT] = process.argv; const path = require('path'), fs = require('fs');
const {BattleStream, getPlayerStreams, Teams, Dex} = require(path.resolve(PS, 'dist/sim')); const dex = Dex.mod('champions');
const {TeamValidator} = require(path.resolve(PS, 'dist/sim/team-validator'));
const FMT = 'gen9championsbssregmd', V = new TeamValidator(FMT);
const eff = (t, sp) => dex.getImmunity(t, sp.types) ? Math.pow(2, dex.getEffectiveness(t, sp.types)) : 0;
function power(att, stats, mv, def) { const m = dex.moves.get(mv); if (m.category === 'Status') return 0;
  const bp = m.basePower || 60, h = Array.isArray(m.multihit) ? 3 : (m.multihit || 1), c = m.category === 'Physical';
  return bp * h * (m.accuracy === true ? 1 : m.accuracy / 100) * (att.types.includes(m.type) ? 1.5 : 1) * eff(m.type, def) * stats[c ? 'atk' : 'spa'] / (def.baseStats[c ? 'def' : 'spd'] + 40); }
const spOf = d => dex.species.get(d.split(',')[0]);
async function play(job, seed) {
  const S = getPlayerStreams(new BattleStream()), log = [], foe = {p1: null, p2: null}; let win = null;
  const bot = async (id) => { const st = S[id]; let last = null;
    for await (const chunk of st) for (const ln of chunk.split('\n')) {
      const q = ln.split('|');
      if (['switch', 'drag', 'detailschange'].includes(q[1]) && q[2].slice(0, 2) !== id) foe[id] = spOf(q[3]);
      if (q[1] !== 'request' || !q[2]) continue; const r = JSON.parse(q[2]); if (r.wait) continue; last = r;
      setImmediate(() => { const mons = r.side.pokemon, F = foe[id]; let c;
        const val = p => { const s = spOf(p.details); return F ? Math.max(...p.moves.map(m => power(s, p.stats, m, F))) - 60 * Math.max(...F.types.map(t => eff(t, s))) : 0; };
        const bench = mons.map((p, i) => [i + 1, p]).filter(([, p]) => !p.active && !p.condition.endsWith('fnt'));
        if (r.teamPreview) { const o = [1, 2, 3, 4, 5, 6].map(x => [Math.random(), x]).sort((a, b) => a[0] - b[0]).map(x => x[1]);
          const isM = i => dex.items.get(mons[i - 1].item).megaStone; let m = 0; const pick = []; for (const i of o) { if (isM(i) && m) continue; if (isM(i)) m++; pick.push(i); if (pick.length === 3) break; } c = 'team ' + pick.join(''); }
        else if (r.forceSwitch) { bench.sort((a, b) => val(b[1]) - val(a[1])); c = bench.length ? 'switch ' + bench[0][0] : 'pass'; }
        else { const a = r.active[0], me = mons[0], s = spOf(me.details), ms = a.moves.map((m, i) => ({...m, i: i + 1})).filter(m => !m.disabled);
          const danger = F ? Math.max(...F.types.map(t => eff(t, s))) : 1, can = bench.length && !a.trapped && !a.maybeTrapped;
          const pSw = danger >= 2 ? .4 : danger >= 1 ? .1 : .03;
          if (can && Math.random() < pSw) { bench.sort((x, y) => val(y[1]) - val(x[1])); c = 'switch ' + bench[0][0]; }
          else { const st = ms.filter(m => dex.moves.get(m.id).category === 'Status'), at = ms.filter(m => dex.moves.get(m.id).category !== 'Status'); let m;
            if (st.length && (!at.length || Math.random() < .18)) m = st[Math.floor(Math.random() * st.length)];
            else { at.sort((x, y) => F ? power(s, me.stats, y.id, F) - power(s, me.stats, x.id, F) : 0); m = Math.random() < .85 ? at[0] : at[Math.floor(Math.random() * at.length)]; }
            c = 'move ' + (m ? m.i : 1) + (a.canMegaEvo ? ' mega' : ''); } }
        st.write(c); }); } };
  void bot('p1'); void bot('p2');
  const om = (async () => { for await (const ch of S.spectator) { log.push(ch); const w = ch.match(/\|win\|(.*)/); if (w) win = w[1]; if (w || /\|tie\n?$/m.test(ch)) return; } })();
  void S.omniscient.write(`>start ${JSON.stringify({formatid: FMT})}\n>player p1 ${JSON.stringify({name: 'p1', team: Teams.pack(job.p1)})}\n>player p2 ${JSON.stringify({name: 'p2', team: Teams.pack(job.p2)})}`);
  await Promise.race([om, new Promise(r => setTimeout(r, 8000))]); return {win, log: log.join('\n')};
}
(async () => { const J = JSON.parse(fs.readFileSync(IN)), out = [], prob = {};
  for (const j of J) { const bad = ['p1', 'p2'].map(p => V.validateTeam(JSON.parse(JSON.stringify(j[p])))); 
    if (bad[0] || bad[1]) { for (const b of bad) for (const e of b || []) prob[e] = (prob[e] || 0) + 1; out.push({win: null, invalid: !!bad[0] ? 'p1' : 'p2'}); continue; }
    out.push(await play(j)); }
  fs.writeFileSync(OUT, JSON.stringify(out)); console.log('battles', out.filter(o => o.win).length, 'of', J.length, 'invalid', out.filter(o => o.invalid).length);
  console.log(Object.entries(prob).sort((a, b) => b[1] - a[1]).slice(0, 12)); process.exit(0); })();
