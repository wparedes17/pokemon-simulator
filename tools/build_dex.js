// Rebuild data/dex.json from Showdown's open-source data.
// Usage: node tools/build_dex.js <built pokemon-showdown dir> <@smogon/calc package dir> data/dex.json
const [,, PS, CALC, OUT] = process.argv;
const path = require('path'), fs = require('fs');
const {Dex} = require(path.resolve(PS, 'dist/sim'));
const calc = require(path.resolve(CALC, 'dist/items.js'));
const dex = Dex.mod('champions');
const out = {species: {}, moves: {}, items: {}, natures: {}, types: {}};
const fnum = x => (x === undefined ? null : x);
for (const s of dex.species.all()) {
  const it = s.requiredItem ? dex.items.get(s.requiredItem) : null, ms = it && it.megaStone;
  const from = s.isMega && ms && typeof ms === 'object' ? Object.keys(ms).find(k => ms[k] === s.name) : null;
  const megaOK = s.isMega && dex.items.get(s.requiredItem || '').exists && !dex.items.get(s.requiredItem).isNonstandard;
  if (s.isNonstandard && !megaOK) continue;
  if (s.tier === 'Illegal' && !s.isMega && !s.battleOnly) continue;
  out.species[s.id] = {name: s.name, base: s.baseSpecies, types: s.types, bs: s.baseStats,
    abilities: Object.values(s.abilities), mega: !!s.isMega, battleOnly: (!s.isMega && typeof s.battleOnly === 'string') ? s.battleOnly : null, stone: s.requiredItem || null, from: from || (s.isMega ? s.baseSpecies : null), weight: s.weightkg};
}
for (const m of dex.moves.all()) {
  if (m.isNonstandard) continue;
  out.moves[m.id] = {name: m.name, type: m.type, cat: m.category, bp: m.basePower, acc: m.accuracy === true ? 100 : m.accuracy,
    pri: m.priority, multihit: fnum(m.multihit), flags: Object.keys(m.flags), target: m.target, drain: fnum(m.drain), recoil: fnum(m.recoil),
    heal: fnum(m.heal), boosts: fnum(m.boosts), selfBoost: fnum((m.self && m.self.boosts) || (m.selfBoost && m.selfBoost.boosts)), damage: fnum(m.damage),
    offStat: fnum(m.overrideOffensiveStat), defStat: fnum(m.overrideDefensiveStat), offFrom: fnum(m.overrideOffensivePokemon),
    secondary: !!(m.secondaries && m.secondaries.length), selfdestruct: !!m.selfdestruct, selfSwitch: !!m.selfSwitch,
    willCrit: !!m.willCrit, crash: !!m.hasCrashDamage, charge: !!m.flags.charge, recharge: !!m.flags.recharge, pp: m.noPPBoosts ? m.pp : (m.pp / 5 + 1) * 4};
}
for (const k of ['synthesis', 'moonlight', 'morningsun']) out.moves[k].heal = [1, 2];   // scripts in Showdown; the weather part is in engine.heals
out.moves.rest.heal = [1, 1];
out.moves.partingshot.boosts = {atk: -1, spa: -1};   // coded as a script in Showdown
for (const i of dex.items.all()) {
  if (i.isNonstandard) continue;
  out.items[i.id] = {name: i.name, mega: i.megaStone ? true : false, boost: calc.getItemBoostType(i.name) || null,
    resist: (calc.getBerryResistType(i.name) || null)};
}
for (const n of dex.natures.all()) out.natures[n.name] = [n.plus || null, n.minus || null];
const T = dex.types.names().filter(t => t !== 'Stellar');
for (const a of T) { out.types[a] = {}; for (const d of T) {
  out.types[a][d] = !dex.getImmunity(a, d) ? 0 : Math.pow(2, dex.getEffectiveness(a, d)); } }
fs.writeFileSync(OUT, JSON.stringify(out));
console.log(Object.entries(out).map(([k, v]) => k + ':' + Object.keys(v).length).join(' '));
