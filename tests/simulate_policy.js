// Like simulate.js, but p1 is played by our decision engine (tests/policy.py).
// node tests/simulate_policy.js <ps dir> <jobs.json> <out.json> <new|old>   jobs: [{p1:[sets],p2:[sets]}]
const [,, PS, IN, OUT, MODE] = process.argv; const path = require('path'), fs = require('fs');
const {BattleStream, getPlayerStreams, Teams, Dex} = require(path.resolve(PS, 'dist/sim')); const dex = Dex.mod('champions');
const {TeamValidator} = require(path.resolve(PS, 'dist/sim/team-validator'));
const FMT = 'gen9championsbssregmd', V = new TeamValidator(FMT);
const eff = (t, sp) => dex.getImmunity(t, sp.types) ? Math.pow(2, dex.getEffectiveness(t, sp.types)) : 0;
function power(att, stats, mv, def) { const m = dex.moves.get(mv); if (m.category === 'Status') return 0;
  const bp = m.basePower || 60, h = Array.isArray(m.multihit) ? 3 : (m.multihit || 1), c = m.category === 'Physical';
  return bp * h * (m.accuracy === true ? 1 : m.accuracy / 100) * (att.types.includes(m.type) ? 1.5 : 1) * eff(m.type, def) * stats[c ? 'atk' : 'spa'] / (def.baseStats[c ? 'def' : 'spd'] + 40); }
const cp = require('child_process'), rl = require('readline'); const py = cp.spawn('python3', [path.join(__dirname, 'policy.py'), MODE || 'new'], {stdio: ['pipe', 'pipe', 'inherit']});
const Q = []; let errs = 0, bad = 0; rl.createInterface({input: py.stdout}).on('line', l => Q.shift()(JSON.parse(l))); const askPy = o => new Promise(r => { Q.push(r); py.stdin.write(JSON.stringify(o) + '\n'); });
const HPf = c => { if (c.startsWith('0')) return 0; const [a, b] = c.split(' ')[0].split('/'); return a / parseFloat(b); }; const STM = {brn: 'brn', par: 'par', tox: 'tox', psn: 'tox', slp: 'slp', frz: 'slp'};
const spOf = d => dex.species.get(d.split(',')[0]);
async function play(job, seed) {
  const S = getPlayerStreams(new BattleStream()), log = [], foe = {p1: null, p2: null}; let win = null;
  // p1's view of the battle, from its own protocol stream only
  const smart = async () => { const st = S.p1, T = {foe: {}, fa: null, bm: {}, bf: {}, sf: {}, prev: 'entry', last: null, myLast: null, me: true, fe: true, rm: false, rf: false, opp: [], left: 3, acted: null, megaUsed: false, up: false}; let started = false;
    const base = d => { const s = spOf(d); return s.battleOnly && !s.isMega ? s.battleOnly : s.name; };
    for await (const chunk of st) for (const ln of chunk.split('\n')) { const q = ln.split('|'), k = q[1], mine = (q[2] || '').startsWith('p1');
      if (k === 'poke' && q[2] === 'p2') T.opp.push(base(q[3]).replace('-*', ''));
      if (k === 'switch' || k === 'drag') { if (mine) { T.bm = {}; T.myLast = null; T.me = true; } else { const n = base(q[3]); T.foe[n] = T.foe[n] || {hp: 1, rev: [], mega: T.megaUsed ? false : null}; T.foe[n].hp = HPf(q[4]); if (!T.up && T.fa && T.foe[T.fa].hp > 0 && !T.acted) { T.acted = 1; T.prev = 'switch'; } else if (T.up) T.prev = 'entry'; T.fa = n; T.bf = {}; T.last = null; T.fe = true; } }
      if (k === 'move') { const m = dex.moves.get(q[3]); if (mine) { T.myLast = m.name; } else if (T.fa) { const F = T.foe[T.fa]; if (!F.rev.includes(m.name)) F.rev.push(m.name); T.last = m.name; if (!T.acted) { T.acted = 1; T.prev = m.category === 'Status' ? 'status' : 'attack'; } if (F.mega === null) F.mega = false; } }
      if (k === 'detailschange' && !mine && spOf(q[3]).isMega) { T.foe[T.fa].mega = true; T.megaUsed = true; for (const f of Object.values(T.foe)) if (f.mega === null) f.mega = false; }
      if ((k === '-damage' || k === '-heal') && !mine) T.foe[T.fa].hp = HPf(q[3]); if (k === 'faint' && !mine) { T.foe[T.fa].hp = 0; T.left--; }
      if (k === '-boost' || k === '-unboost') { const b = mine ? T.bm : T.bf; b[q[3]] = Math.max(-6, Math.min(6, (b[q[3]] || 0) + (k === '-boost' ? 1 : -1) * q[4])); } if (k === '-setboost') (mine ? T.bm : T.bf)[q[3]] = +q[4]; if (k === '-clearallboost') { T.bm = {}; T.bf = {}; }
      if (k === '-status' && !mine) T.sf[T.fa] = STM[q[3]] || ''; if (k === '-curestatus' && !mine) T.sf[T.fa] = '';
      if (k === '-sidestart' && q[3].includes('Stealth Rock')) T[q[2].startsWith('p1') ? 'rm' : 'rf'] = true; if (k === '-sideend' && q[3].includes('Stealth Rock')) T[q[2].startsWith('p1') ? 'rm' : 'rf'] = false;
      if (k === 'upkeep') T.up = true; if (k === 'turn') { T.acted = null; T.up = false; if (T.turned) { if (!T.swMe) T.me = false; if (!T.swF) T.fe = false; } T.turned = 1; T.swMe = T.swF = 0; }
      if ((k === 'switch' || k === 'drag') && T.turned) T[mine ? 'swMe' : 'swF'] = 1;
      if (k !== 'request' || !q[2]) continue; const r = JSON.parse(q[2]); if (r.wait) continue;
      setImmediate(async () => { const g = seed; if (r.teamPreview) { const a = await askPy({t: 'preview', g, team: job.p1, opp: T.opp}); if (a.error) errs++; return void st.write('team ' + (a.order ? a.order.join('') : '123')); }
        const mons = r.side.pokemon, S0 = {me: {}, st_me: {}, active: base(mons.find(p => p.active).details), foe: T.foe, foe_active: T.fa, foe_left: Math.max(1, T.left), b_me: T.bm, b_foe: T.bf, st_foe: T.sf, prev: T.prev, last: T.last, my_last: T.myLast, my_entry: T.me, foe_entry: T.fe, rocks_me: T.rm, rocks_foe: T.rf, foe_mega_used: T.megaUsed};
        for (const p of mons) { S0.me[base(p.details)] = HPf(p.condition); const x = p.condition.split(' ')[1]; if (STM[x]) S0.st_me[base(p.details)] = STM[x]; }
        const slot = b => mons.findIndex(p => spOf(p.details).baseSpecies === b && !p.active && !p.condition.endsWith('fnt')) + 1;
        const any = mons.findIndex(p => !p.active && !p.condition.endsWith('fnt')) + 1;
        if (r.forceSwitch) { if (!any) return void st.write('pass'); const a = await askPy({t: 'send', g, S: S0, opp: T.opp}); if (a.error) errs++; return void st.write('switch ' + (slot(a.switch) || any)); }
        const A = r.active[0], ms = A.moves.map((m, i) => ({...m, i: i + 1})).filter(m => !m.disabled); S0.disabled = A.moves.filter(m => m.disabled).map(m => m.move);
        const a = await askPy({t: 'turn', g, S: S0, opp: T.opp}); if (a.error) errs++; let c = null;
        for (const [kd, w] of a.rank || []) { if (kd === 'switch') { if (A.trapped || A.maybeTrapped || !slot(w)) continue; c = 'switch ' + slot(w); break; } const m = ms.find(m => m.id === w); if (m) { c = 'move ' + m.i + (A.canMegaEvo ? ' mega' : ''); break; } }
        if (!c) { bad++; c = 'move ' + (ms[0] ? ms[0].i : 1); } st.write(c); }); } };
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
  void smart(); void bot('p2');
  const om = (async () => { for await (const ch of S.spectator) { log.push(ch); const w = ch.match(/\|win\|(.*)/); if (w) win = w[1]; if (w || /\|tie\n?$/m.test(ch)) return; } })();
  void S.omniscient.write(`>start ${JSON.stringify({formatid: FMT})}\n>player p1 ${JSON.stringify({name: 'p1', team: Teams.pack(job.p1)})}\n>player p2 ${JSON.stringify({name: 'p2', team: Teams.pack(job.p2)})}`);
  await Promise.race([om, new Promise(r => setTimeout(r, 30000))]); return {win, log: log.join('\n')};
}
(async () => { const J = JSON.parse(fs.readFileSync(IN)), out = [], prob = {};
  for (const j of J) { const bad = ['p1', 'p2'].map(p => V.validateTeam(JSON.parse(JSON.stringify(j[p])))); 
    if (bad[0] || bad[1]) { for (const b of bad) for (const e of b || []) prob[e] = (prob[e] || 0) + 1; out.push({win: null, invalid: !!bad[0] ? 'p1' : 'p2'}); continue; }
    out.push(await play(j, out.length)); }
  console.log('engine errors', errs, 'no legal choice', bad, 'p1 wins', out.filter(o => o.win === 'p1').length); fs.writeFileSync(OUT, JSON.stringify(out)); console.log('battles', out.filter(o => o.win).length, 'of', J.length, 'invalid', out.filter(o => o.invalid).length);
  console.log(Object.entries(prob).sort((a, b) => b[1] - a[1]).slice(0, 12)); process.exit(0); })();
