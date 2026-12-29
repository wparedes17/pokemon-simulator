// Doubles battles in the real Showdown simulator; both sides are played by tests/doubles_policy.py
// node tests/simulate_doubles.js <ps dir> <jobs.json> <out.json> <mode p1> <mode p2>
const [,, PS, IN, OUT, M1, M2] = process.argv; const path = require('path'), fs = require('fs'), cp = require('child_process'), rl = require('readline');
const {BattleStream, getPlayerStreams, Teams} = require(path.resolve(PS, 'dist/sim')); const {TeamValidator} = require(path.resolve(PS, 'dist/sim/team-validator'));
const FMT = 'gen9championsvgc2026regmd', V = new TeamValidator(FMT);
const py = cp.spawn('python3', [path.join(__dirname, 'doubles_policy.py'), M1, M2], {stdio: ['pipe', 'pipe', 'inherit']}); const Q = []; let errs = 0, bad = 0;
rl.createInterface({input: py.stdout}).on('line', l => Q.shift()(JSON.parse(l))); const ask = o => new Promise(r => { Q.push(r); py.stdin.write(JSON.stringify(o) + '\n'); });
async function play(job, g) { const S = getPlayerStreams(new BattleStream()), log = []; let win = null;
  const side = async (id, p) => { let buf = [], req = null; for await (const ch of S[id]) { for (const ln of ch.split('\n')) { if (ln.startsWith('|request|')) { req = ln.length > 10 ? JSON.parse(ln.slice(9)) : null; } else if (ln.startsWith('|error|')) { bad++; if (ln.includes('Invalid') || ln.includes("Can't")) void S[id].write('default'); if (bad < 6) console.log(ln); } else buf.push(ln); }
      // request and log arrive in either order: let the stream settle, then answer
      if (req && !req.wait) { const r = req; req = null; setTimeout(async () => { const b = buf; buf = []; const a = await ask({g, p, team: job['p' + (p + 1)], lines: b, req: r}); if (a.e) errs++; if (a.c) void S[id].write(a.c); }, 4); } } };
  void side('p1', 0); void side('p2', 1);
  const om = (async () => { for await (const ch of S.spectator) { log.push(ch); const w = ch.match(/\|win\|(.*)/); if (w) win = w[1]; if (w || /\|tie\n?$/m.test(ch)) return; } })();
  void S.omniscient.write(`>start ${JSON.stringify({formatid: FMT})}\n>player p1 ${JSON.stringify({name: 'p1', team: Teams.pack(job.p1)})}\n>player p2 ${JSON.stringify({name: 'p2', team: Teams.pack(job.p2)})}`);
  await Promise.race([om, new Promise(r => setTimeout(r, 25000))]); py.stdin.write(JSON.stringify({end: 1, g}) + '\n'); return {win, log: log.join('\n')}; }
(async () => { const J = JSON.parse(fs.readFileSync(IN)), out = []; let inv = 0; const why = {};
  for (const j of J) { const v = ['p1', 'p2'].flatMap(p => V.validateTeam(JSON.parse(JSON.stringify(j[p]))) || []); if (v.length) { inv++; v.forEach(e => why[e] = (why[e] || 0) + 1); out.push({win: null}); continue; } out.push(await play(j, out.length)); }
  fs.writeFileSync(OUT, JSON.stringify(out)); const n = out.filter(o => o.win).length; console.log(M1, 'vs', M2, ': p1 wins', out.filter(o => o.win === 'p1').length, 'of', n, '| unfinished', J.length - n - inv, 'invalid', inv, 'engine errors', errs, 'rejected choices', bad);
  if (inv) console.log(Object.entries(why).slice(0, 8)); process.exit(0); })();
