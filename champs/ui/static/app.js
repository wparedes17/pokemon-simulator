"use strict";
/* The page only collects what happened. All rules, HP conversion and advice come from the Python session. */
const $ = id => document.getElementById(id);
let fmt = localStorage.fmt === "doubles" ? "doubles" : "singles", mode = localStorage.mode === "practice" ? "practice" : "live";
let st = null, form = null, info = {}, busy = false, seq = 0, draft = {};

function h(tag, props, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "class") e.className = v;
    else if (k === "value") e.value = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat(9)) if (k !== null && k !== undefined && k !== false) e.append(k);
  return e;
}
const btn = (label, on, props) => h("button", { type: "button", onclick: on, ...props }, label);
const pick = (label, active, on, cls) => btn(label, on, { "aria-pressed": String(!!active), class: cls });
const fmtHp = x => (x > 0 && x < 10 ? x.toFixed(1) : Math.round(x)) + "%";
const signed = x => (x > 0 ? "+" : "") + x;
const showError = m => { $("error").textContent = m || ""; $("error").hidden = !m; };

async function call(op, body) {
  if (busy) return null;
  busy = true; const mine = ++seq; $("status").textContent = "Thinking..."; document.querySelectorAll("main button").forEach(b => { b.disabled = true; });
  let r;
  try {
    const x = await fetch(`/api/${fmt}/${mode}/${op}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
    r = await x.json();
  } catch (e) { r = { error: "No answer from the server. Is `python -m champs ui` still running?" }; }
  busy = false; $("status").textContent = "";
  if (mine !== seq) return null;
  showError(r.error);
  if (r.error) { if (r.state) accept(r.state); else render(); return null; }
  return r;
}
async function act(op, body) {
  const at = st && st.lines ? { at: st.lines.length } : {}, r = await call(op, { ...at, ...body });
  if (r) accept(r);
}
function accept(s) { st = s; draft = {}; form = s.phase === "turn" ? newForm(s) : null;
  if (form) [form.ours, form.theirs].forEach((x, side) => { const m = halfway(side); if (m) Object.assign(x[0], { kind: "move", what: m }); });      // it can only finish it
  render(); window.scrollTo(0, 0); }

async function open(f, m) {
  if (busy) return;
  fmt = f; mode = m; localStorage.fmt = f; localStorage.mode = m; st = null; render();
  const i = await call("info"); if (!i) return;
  info = i; $("species").replaceChildren(...i.species.map(n => h("option", { value: n }))); $("moves").replaceChildren(...i.moves.map(n => h("option", { value: n }))); $("items").replaceChildren(...i.items.map(n => h("option", { value: n })));
  const s = await call("state"); if (s) accept(s);
}

/* ---------- turn form ---------- */
const mon = (side, n) => st.sides[side].mons.find(m => m.name === n);
const slotName = i => fmt === "doubles" ? (i ? "Right" : "Left") : "";
function blank(side, name) { return { name, kind: null, what: "", target: null, mega: false, into: "", out: null, item: null, st: null, missed: false, crit: false, ate: false, boosts: {}, hp: {}, points: side === 0 }; }
function newForm(s) { return { ours: s.sides[0].act.map(n => blank(0, n)), theirs: s.sides[1].act.map(n => blank(1, n)), field: {}, first: null }; }
const halfway = side => fmt !== "doubles" && st.field ? st.field[side ? "up_opp" : "up_me"] : null;       // the two-turn move it is in the middle of
const first = a => a.kind === "switch" ? a.what || a.name : a.name;       // who was hit this turn
const endOf = a => a.into || first(a);       // who is there at the end of the turn

function hpOf(side, a) {
  /* HP box of whoever stands there at the end; each Pokemon keeps its own box */
  const n = endOf(a);
  if (!a.hp[n]) {
    const e = st.sides[side].entry, m = { ...(mon(side, n) || { hp: 100 }) };
    if ((n !== a.name || a.kind === "switch" && a.into) && e && n in e) m.hp = e[n];          // Stealth Rock and Spikes hit whoever comes in
    const max = m.max || (info.team.find(t => t.name === n) || {}).max || "";
    a.hp[n] = { max, cur: max ? Math.round(m.hp * max / 100) : "", pct: Math.round(m.hp * 10) / 10, touched: false };
  }
  return a.hp[n];
}
function preview(a, o) {
  if (!a.points) return "";
  const r = parseFloat(o.cur), m = parseFloat(o.max);
  if (!(m > 0) || !(r >= 0)) return "= ?";
  if (r > m) return "more than max!";
  return "= " + (r === 0 ? 0 : r === m ? 100 : Math.min(99.9, Math.max(.1, Math.round(1000 * r / m) / 10))) + "%";
}
function copyAdvice() {
  st.advice.best.forEach((b, i) => {
    const a = form.ours[i];
    if (b && a.name) Object.assign(a, { kind: b.kind, what: b.what, target: b.target, mega: !!b.mega, into: b.into || "", out: null, was: b.kind === "switch" ? "s" + b.what : "m" });
  });
  if (st.advice.best.some(b => b && b.mega)) form.ours.forEach((a, i) => { if (!(st.advice.best[i] || {}).mega) a.mega = false; });
  render();
}
const isPivot = a => a.kind === "move" && info.pivots.includes(a.what);
const leaves = a => fmt !== "doubles" && a.into;          // somebody left in the middle of the turn
const canExit = (side, a) => { const n = first(a), m = mon(side, n) || {}; return info.exits.includes(n) && !m.mega && !a.mega && !(m.hp <= 50); };       // Emergency Exit, until it Mega Evolves
function outOf(side, a) {
  /* HP the first Pokemon had when it left; starts at what it had before the turn */
  if (!a.out) { const n = first(a), e = st.sides[side].entry, m = { hp: 100, max: (info.team.find(t => t.name === n) || {}).max, ...mon(side, n) }; if (a.kind === "switch" && e && n in e) m.hp = e[n];
    a.out = { max: m.max || "", cur: m.max ? Math.round(m.hp * m.max / 100) : "", pct: Math.round(m.hp * 10) / 10, touched: false }; }
  return a.out;
}
function hpRow(side, a, gone) {
  const o = gone ? outOf(side, a) : hpOf(side, a), out = h("strong", {}, preview(a, o)), unit = h("span", { class: "unit row" + (o.touched ? "" : " stale") });
  const upd = k => e => { o[k] = e.target.value; if (k !== "max") o.touched = true; out.textContent = preview(a, o); unit.classList.toggle("stale", !o.touched); };
  const box = (k, label) => h("input", { class: "n", inputmode: "decimal", value: o[k], "aria-label": `${gone ? first(a) + (a.into ? " when it left" : "") : endOf(a)} ${label}`, oninput: upd(k), onfocus: e => e.target.select() });
  if (a.points) unit.append(box("cur", "HP left"), "/", box("max", "max HP"), out); else unit.append(box("pct", "HP percent"), "%");
  return h("div", { class: "row" }, h("span", { class: "sub" }, gone ? "HP when it left" : "HP at end"), h("strong", {}, gone ? first(a) : endOf(a)), unit,
    gone ? h("span", { class: "dim" }, canExit(side, a) ? "type what the game showed when it left" : "unchanged if it was not hit") : [    btn("Fainted", () => { o.cur = 0; o.pct = 0; o.touched = true; render(); }), btn("Same HP", () => { delete a.hp[endOf(a)]; hpOf(side, a).touched = true; render(); })],
    btn(a.points ? "Use %" : "Use points", () => { a.points = !a.points; render(); }));
}
function itemRow(side, a, set) {
  const m = mon(side, endOf(a)) || {}, list = side ? m.items || [] : [], odd = a.item && !list.includes(a.item);
  return h("div", { class: "row" }, h("span", { class: "sub" }, "Item"), pick("No news", a.item === null, set({ item: null })), pick("Used or lost", a.item === "", set({ item: "", ate: false })), list.map(n => pick(n, a.item === n, set({ item: n }))),
    h("input", { list: "items", placeholder: "Another item...", "aria-label": `Item of ${endOf(a)}`, value: odd ? a.item : "", onchange: e => { a.item = e.target.value.trim() || null; render(); } }));
}
function slotForm(side, a, i) {
  const act_ = a.kind === "switch" ? "s" + a.what : "m"; if (a.was && a.was !== act_) { a.into = ""; a.out = null; } a.was = act_;       // who left is no longer the same
  const S = st.sides[side], ups = form[side ? "theirs" : "ours"], m = mon(side, a.name), other = ups[1 - i];
  const set = o => () => { Object.assign(a, o); render(); };
  const foes = st.sides[1 - side].act, taken = other && (other.kind === "switch" ? other.what : other.into);
  const bench = S.bench.filter(n => n !== taken), odd = a.kind === "move" && a.what && !m.moves.includes(a.what);
  const dbl = fmt === "doubles", rows = [];
  rows.push(h("h3", {}, `${slotName(i)} ${a.name}`.trim()));
  rows.push(h("div", { class: "row" }, h("span", { class: "sub" }, "Move"),
    m.moves.map(x => pick(x, a.kind === "move" && a.what === x, set({ kind: "move", what: x }))),
    side === 1 && h("input", { class: "wide", list: "moves", placeholder: "Another move...", "aria-label": `Another move for ${a.name}`, value: odd ? a.what : "", onchange: e => { a.kind = e.target.value ? "move" : null; a.what = e.target.value.trim(); render(); } })));
  if (dbl && a.kind === "move" && a.what) rows.push(h("div", { class: "row" }, h("span", { class: "sub" }, "Target"),
    foes.map((n, k) => n && pick(n, a.target === k, set({ target: a.target === k ? null : k }))), S.act[1 - i] && pick(`Ally ${S.act[1 - i]}`, a.target === 2, set({ target: a.target === 2 ? null : 2 })), h("span", { class: "dim" }, "optional")));
  if (bench.length) rows.push(h("div", { class: "row" }, h("span", { class: "sub" }, "Switch to"), bench.map(n => pick(n, a.kind === "switch" && a.what === n, set({ kind: "switch", what: n, target: null, mega: false, into: "" })))));
  rows.push(h("div", { class: "row" }, h("span", { class: "sub" }, "Or"), pick("Did not act", a.kind === "none", set({ kind: "none", what: "", target: null })),
    m.can_mega && !m.mega && !S.mega_used && a.kind !== "switch" && pick(side ? "They Mega Evolved" : "We Mega Evolved", a.mega, () => { const v = !a.mega; ups.forEach(x => { x.mega = false; }); a.mega = v; render(); }, "mega")));
  const again = a.kind === "switch" ? [...bench.filter(n => n !== a.what), ...(a.name !== taken && m.hp > 0 ? [a.name] : [])] : bench;
  const cameIn = (label, hint) => h("div", { class: "row" }, h("span", { class: "sub" }, label), again.map(n => pick(n, a.into === n, set({ into: n }))), pick("Nobody", !a.into, set({ into: "", out: null })), h("span", { class: "dim" }, hint)), quick = isPivot(a) && bench.length > 0;
  if (quick) rows.push(h("div", { class: "pivot" }, cameIn(`After ${a.what}`, "who came in?")));
  const exit = !quick && a.kind && canExit(side, a) && again.length > 0;
  if (exit) rows.push(h("div", { class: "pivot" }, cameIn("Emergency Exit", `did ${first(a)} leave at half HP? who came in?`)));
  const two = !dbl && a.kind === "move" && info.charges && a.what in info.charges;
  if (two) rows.push(h("div", { class: "pivot dim" }, halfway(side) === a.what ? `Turn 2 of 2: ${a.what} hits now. Type the HP after the hit.`
    : `Turn 1 of 2: ${info.charges[a.what] ? `${a.name} disappears and does no damage yet` : `${a.name} is charging`}. Save this turn as it is; the next turn fills in ${a.what} again.`));
  if (!dbl) rows.push(h("div", { class: "row" }, h("span", { class: "sub" }, "What happened"),      // so that the tool reads the damage right
    a.kind === "move" && [pick("It missed", a.missed, set({ missed: !a.missed, crit: false })), pick("Critical hit", a.crit, set({ crit: !a.crit, missed: false }))], pick(`${endOf(a)} ate its Sitrus Berry`, a.ate, set({ ate: !a.ate, item: null }))));
  else rows.push(h("div", { class: "row" }, h("span", { class: "sub" }, "What happened"), pick(`${endOf(a)} ate its berry`, a.ate, set({ ate: !a.ate, item: null }))));
  if (leaves(a)) rows.push(hpRow(side, a, true));
  rows.push(hpRow(side, a));
  const extra = a.into && !quick && !exit || a.item !== null || a.st !== null || Object.values(a.boosts).some(Boolean);
  rows.push(h("details", { open: a.open || !!extra, ontoggle: e => { a.open = e.target.open; } }, h("summary", { class: "dim" }, "Status, item, stat changes, forced out"),
    a.kind && !quick && !exit && again.length > 0 && cameIn(a.kind === "switch" ? "Left again" : "Came in", a.kind === "switch" ? `if ${a.what} left in the same turn: who came in?` : "after Roar, Eject Button..."),
    itemRow(side, a, set),
    h("div", { class: "row" }, h("span", { class: "sub" }, "Status"), [[null, "No change"], ["", "Healthy"], ["brn", "Burn"], ["par", "Paralysis"], ["psn", "Poison"], ["tox", "Bad poison (Toxic)"], ["slp", "Sleep"], ["frz", "Freeze"], ["ywn", "Drowsy (Yawn)"]].filter(([k]) => !dbl || k !== "tox" && k !== "ywn").map(([k, t]) => pick(t, a.st === k, set({ st: k })))),
    h("div", { class: "row" }, h("span", { class: "sub" }, "Stats"), ["atk", "def", "spa", "spd", "spe"].map(k => h("span", { class: "seg" },
      btn("-", () => { a.boosts[k] = Math.max(-6, (a.boosts[k] || 0) - 1); render(); }, { "aria-label": `${k} down` }), h("span", { class: "tag" }, `${k} ${signed(a.boosts[k] || 0)}`), btn("+", () => { a.boosts[k] = Math.min(6, (a.boosts[k] || 0) + 1); render(); }, { "aria-label": `${k} up` })))),
    h("p", { class: "dim" }, "Moves like Swords Dance and abilities like Intimidate are counted for you. Add what the game showed and the tool did not, for example a Gunk Shot that poisoned.")));
  return h("div", { class: "slot" }, rows);
}
function fieldForm() {
  const f = form.field, tri = (label, k, now) => h("div", { class: "row" }, h("span", { class: "sub" }, label), [[undefined, `Keep (${now ? "on" : "off"})`], [true, "On"], [false, "Off"]].map(([v, t]) => pick(t, f[k] === v, () => { f[k] = v; render(); })));
  const many = (label, k, opts) => h("div", { class: "row" }, h("span", { class: "sub" }, label), [[undefined, "Keep"], ...opts.map(o => [o, String(o)])].map(([v, t]) => pick(t, f[k] === v, () => { f[k] = v; render(); })));
  const F = st.field, body = fmt === "doubles"
    ? [many("Weather", "wx", ["Sun", "Rain", "Sand", "Snow", "None"]), many("Terrain", "ter", ["Grassy", "Psychic", "Electric", "Misty", "None"]), tri("Trick Room", "tr", F.tr), tri("Our Tailwind", "tw_me", F.tw_me), tri("Their Tailwind", "tw_opp", F.tw_opp)]
    : [many("Weather", "wx", ["Sun", "Rain", "Sand", "Snow", "None"]), ...[["me", "our side"], ["opp", "their side"]].flatMap(([k, s]) => [tri(`Rocks, ${s}`, "rocks_" + k, F["rocks_" + k]), many(`Spikes, ${s} (now ${F["spikes_" + k]})`, "spikes_" + k, [0, 1, 2, 3]), many(`Toxic Spikes, ${s} (now ${F["tspikes_" + k]})`, "tspikes_" + k, [0, 1, 2]), tri(k === "me" ? "Our Substitute" : "Their Substitute", "sub_" + k, F["sub_" + k]), tri(`Screens, ${s} (Reflect, Light Screen, Aurora Veil)`, "screens_" + k, F["screens_" + k])]), tri("Trick Room", "tr", F.tr), tri("Our Tailwind", "tw_me", F.tw_me), tri("Their Tailwind", "tw_opp", F.tw_opp),
      ...(F.enc_opp ? [h("div", { class: "row" }, h("span", { class: "sub" }, `Encore: locked into ${F.enc_opp}`), pick("Still locked", f.enc_opp !== false, () => { delete f.enc_opp; render(); }), pick("Not locked", f.enc_opp === false, () => { f.enc_opp = false; render(); }))] : []),
      ...["me", "opp"].filter(k => F["up_" + k]).map(k => h("div", { class: "row" }, h("span", { class: "sub" }, `${k === "me" ? "Our" : "Their"} ${F["up_" + k]}`), pick("Still going", f["up_" + k] !== false, () => { delete f["up_" + k]; render(); }), pick("Already over", f["up_" + k] === false, () => { f["up_" + k] = false; render(); })))];
  return h("details", { class: "card", open: form.fieldOpen, ontoggle: e => { form.fieldOpen = e.target.open; } }, h("summary", {}, "Correct the field (only if the tool is wrong)"), body);
}
function firstRow() {
  /* who attacked first: only asked when both used a move, and always optional */
  if (fmt === "doubles" || form.ours[0].kind !== "move" || form.theirs[0].kind !== "move") return null;
  const f = v => () => { form.first = v; render(); };
  return h("section", { class: "card" }, h("div", { class: "row first" }, h("strong", {}, "Who moved first?"), pick("Not sure", form.first === null, f(null)), pick(`We did (${form.ours[0].name})`, form.first === "me", f("me")), h("span", { class: "them" }, pick(`They did (${form.theirs[0].name})`, form.first === "opp", f("opp"))),
    h("span", { class: "dim" }, "It tells the tool how fast they are. Moves with priority are ignored.")));
}
function sendTurn() {
  const out = side => form[side ? "theirs" : "ours"].map(a => {
    if (!a.name) return { kind: "none" };
    const o = hpOf(side, a);
    return { kind: a.kind, what: a.what, target: a.target, mega: a.mega, into: a.into, out: leaves(a) ? (o => a.points ? { cur: o.cur, max: o.max } : { pct: o.pct })(outOf(side, a)) : null, item: a.ate ? null : a.item, st: a.st, missed: a.kind === "move" && a.missed, crit: a.kind === "move" && a.crit, ate: a.ate, boosts: a.boosts, hp: a.points ? { cur: o.cur, max: o.max } : { pct: o.pct } };
  });
  act("turn", { ours: out(0), theirs: out(1), field: form.field, first: form.ours[0].kind === "move" && form.theirs[0].kind === "move" ? form.first : null });
}

/* ---------- screens ---------- */
function bar(x) { return h("div", { class: "bar" }, h("i", { style: `width:${x}%;background:var(--${x > 50 ? "good" : x > 20 ? "mid" : "bad"})` })); }
function team(side) {
  const S = st.sides[side], on = S.act.filter(Boolean), list = [...on.map(n => mon(side, n)), ...S.mons.filter(m => !on.includes(m.name))], hidden = side && S.left - S.mons.filter(m => m.hp > 0).length;
  return h("section", { class: "card " + (side ? "them" : "us") }, h("h2", {}, side ? "Theirs" : "Ours", h("span", { class: "tag" }, `${S.left} left`), S.mega_used && h("span", { class: "tag" }, "Mega used")),
    list.map(m => h("div", { class: "mon" + (m.hp <= 0 ? " out" : on.includes(m.name) ? "" : " back") },
      h("div", { class: "top" }, h("span", {}, h("strong", {}, m.name), !on.includes(m.name) && m.hp > 0 && h("span", { class: "tag" }, "back"), m.mega && h("span", { class: "tag" }, "Mega"), m.st && h("span", { class: "tag bad" }, { brn: "burned", par: "paralysed", psn: "poisoned", tox: "badly poisoned", slp: "asleep", frz: "frozen" }[m.st] || m.st), m.type && h("span", { class: "tag" }, `now ${m.type} type`), m.hp > 0 && !m.mega && h("span", { class: "tag" + (side && !m.item_seen ? " dim" : "") }, m.item ? (side && !m.item_seen ? `${m.item}?` : m.item) : side && !m.item_seen ? "item?" : "no item"), Object.entries(m.b).map(([k, v]) => h("span", { class: "tag" }, `${k} ${signed(v)}`))),
        h("span", {}, m.max ? `${Math.round(m.hp * m.max / 100)}/${m.max}  ` : "", h("strong", {}, fmtHp(m.hp)))), bar(m.hp), side === 1 && m.rev.length > 0 && h("div", { class: "dim" }, "Seen: " + m.rev.join(", ")))),
    hidden > 0 && h("p", { class: "dim" }, `${hidden} not seen yet`));
}
function fieldText() {
  const F = st.field, x = fmt === "doubles" ? [F.wx && `${F.wx} (${F.wxt})`, F.ter && `${F.ter} Terrain (${F.tert})`, F.tr && `Trick Room (${F.tr})`, F.tw_me && `our Tailwind (${F.tw_me})`, F.tw_opp && `their Tailwind (${F.tw_opp})`] : [F.wx && `${F.wx} (${F.wxt} turns left)`, ...["me", "opp"].flatMap(k => { const s = k === "me" ? "our side" : "their side"; return [F["rocks_" + k] && `Stealth Rock on ${s}`, F["spikes_" + k] && `Spikes x${F["spikes_" + k]} on ${s}`, F["tspikes_" + k] && `Toxic Spikes x${F["tspikes_" + k]} on ${s}`, F["sub_" + k] && (k === "me" ? "we have a Substitute" : "they have a Substitute"), F["screens_" + k] && `screens on ${s} (${F["screens_" + k]} turns left)`, F["up_" + k] && `${k === "me" ? "we are" : "they are"} in the middle of ${F["up_" + k]}`]; }), F.tr && `Trick Room (${F.tr})`, F.tw_me && `our Tailwind (${F.tw_me})`, F.tw_opp && `their Tailwind (${F.tw_opp})`];
  const t = x.filter(Boolean); return t.length ? h("div", { class: "dim" }, "Field: " + t.join(", ")) : null;
}
function adviceCard() {
  const A = st.advice;
  return h("section", { class: "card play" }, h("h2", {}, "Play"),
    A.best.map((b, i) => b && h("p", { class: "big" }, `${fmt === "doubles" ? st.sides[0].act[i] + ": " : ""}${b.text}`, b.mega && h("span", { class: "tag" }, "+ Mega Evolve"))),
    A.next.length > 0 && h("p", { class: "dim" }, (A.close ? "Very close call. " : "") + "Next best: " + A.next.map(n => `${n.text} (${n.diff.toFixed(2)})`).join(", ")),
    (A.hits || []).length > 0 && h("p", {}, h("strong", {}, "Our damage: "), A.hits.map((x, i) => [i ? ", " : "", h("span", { class: x.hi <= 0 ? "zero" : "" }, `${x.move} ${x.hi <= 0 ? "0%" : `${Math.round(x.lo)}-${Math.round(x.hi)}%`}`)])),
    A.speed && h("p", {}, h("strong", {}, "Speed: "), `we move first ${Math.round(A.speed.p)}%`, h("span", { class: "dim" }, `  ours ${A.speed.ours}, theirs ${A.speed.lo === A.speed.hi ? A.speed.lo : `${A.speed.lo}-${A.speed.hi}`}${A.speed.scarf >= 1 ? `, Choice Scarf ${Math.round(A.speed.scarf)}%` : ""}${A.speed.tr ? ", Trick Room: the slower one goes first" : ""} (${A.speed.seen ? `learned from ${A.speed.seen} turn${A.speed.seen > 1 ? "s" : ""}` : "estimate"})`)),
    A.foes.map(f => h("p", {}, h("strong", {}, `${f.name} will: `), f.acts.map(([t, p]) => `${t} ${Math.round(p)}%`).join(", "))),
    (A.notes || []).length > 0 && h("ul", { class: "notes" }, A.notes.map(t => h("li", { class: t.startsWith("STALL") || t.includes("only a switch helps") ? "alert" : "" }, t))),
    btn("We did what the tool said", copyAdvice));
}
function history() {
  return h("details", { class: "card", open: draft.log, ontoggle: e => { draft.log = e.target.open; } }, h("summary", {}, `History (${st.lines.length})`), h("ol", { class: "log" }, st.lines.map(l => h("li", {}, l))),
    st.phase !== "leads" && lineBox());
}
function lineBox() {
  const i = h("input", { class: "wide", "aria-label": "Typed line", placeholder: fmt === "doubles" ? "sheet Sneasler: Close Combat, Dire Claw, Fake Out, Protect @ White Herb" : "Moonblast / Earthquake / 62 35", value: draft.line || "", oninput: e => { draft.line = e.target.value; } });
  return h("form", { class: "row", onsubmit: e => { e.preventDefault(); act("line", { line: i.value }); } }, h("span", { class: "dim" }, "Type a line as in the terminal"), i, h("button", {}, "Send"));
}
function tools() {
  return [btn("Undo", () => act("undo"), { disabled: !st.lines.length }), h("span", { class: "push" }),
    btn("We won", () => confirm("Save this match as a WIN and learn from it?") && act("finish", { result: "win" }), { disabled: !st.sides }), btn("We lost", () => confirm("Save this match as a LOSS and learn from it?") && act("finish", { result: "loss" }), { disabled: !st.sides }),
    btn("Abandon", () => confirm("Stop this match without learning from it?") && act("discard"))];
}
const TIERS = ["Poke Ball", "Great Ball", "Ultra Ball", "Master Ball", "Championship"];
function scoreFields(o) {
  /* tier and both scores, as the game shows them at the start; all optional */
  const box = (k, label) => h("input", { class: "n", inputmode: "decimal", placeholder: "none", "aria-label": label, value: o[k] ?? "", oninput: e => { o[k] = e.target.value; } });
  return [h("span", { class: "sub" }, "Tier"), h("select", { "aria-label": "Tier", onchange: e => { o.tier = e.target.value; if (TIERS.indexOf(o.tier) < 3) { o.me = ""; o.opp = ""; } render(); } }, ["", ...TIERS].map(t => h("option", { value: t, selected: t === (o.tier || "") }, t || "Not said"))),
    TIERS.indexOf(o.tier) >= 3 && [h("span", {}, "Your score"), box("me", "Your score"), h("span", {}, "Their score"), box("opp", "Their score")]];
}
function scoreCard() {
  const o = draft.score = draft.score || { tier: st.score.tier || "", me: st.score.me ?? "", opp: st.score.opp ?? "" }, s = st.score;
  return h("details", { class: "card", open: draft.sopen, ontoggle: e => { draft.sopen = e.target.open; } }, h("summary", {}, s.tier ? `${s.tier}${s.me ? `, your score ${s.me}` : ""}${s.opp ? `, theirs ${s.opp}` : ""}` : "Tier and score (not said)"),
    h("div", { class: "row" }, scoreFields(o), btn("Save", () => act("score", { score: o }))));
}
function start() {
  const sc = draft.score = draft.score || { tier: localStorage.tier || "" };
  const o = draft.opp = draft.opp || Array(6).fill("");
  const boxes = o.map((v, i) => h("input", { list: "species", placeholder: `Pokemon ${i + 1}`, "aria-label": `Their Pokemon ${i + 1}`, autocomplete: "off", value: v, oninput: e => {
    const p = e.target.value.split(",").map(x => x.trim());
    if (p.length > 1) { p.slice(0, 6 - i).forEach((x, k) => { o[i + k] = x; boxes[i + k].value = x; }); } else o[i] = e.target.value;
  } }));
  return h("form", { class: "card", onsubmit: e => { e.preventDefault(); localStorage.tier = sc.tier || ""; act("new", { opp: o, score: sc }); } }, h("h2", {}, `New ${fmt} ${mode} match`),
    st.learned !== undefined && h("p", {}, `Match saved. Learned from ${st.learned} opponent decisions. The tool gave us a ${Math.round(st.expected)}% chance to win, so the reward is ${signed(Number(st.reward.toFixed(2)))}.`),
    st.progress && h("p", {}, h("strong", {}, `Score ${st.progress.now}`), h("span", { class: "dim" }, `  at the start of your last match. Best ${st.progress.best}. Last ones: ${st.progress.last.join(", ")}`)),
    h("p", { class: "dim" }, "Type their six from team preview, or paste all six separated by commas in the first box."), h("div", { class: "six" }, boxes), h("div", { class: "row" }, scoreFields(sc)), h("div", { class: "row" }, h("button", { class: "main" }, "Choose our team")));
}
function picks() {
  const p = draft.picks = draft.picks || [...st.hint[0].names], tog = n => () => { const i = p.indexOf(n); if (i >= 0) p.splice(i, 1); else if (p.length < st.size) p.push(n); render(); };
  const role = n => { const i = p.indexOf(n); return i < 0 ? n : `${i + 1}. ${n}${i < st.leads ? " (lead)" : ""}`; };
  return h("section", { class: "card us" }, h("h2", {}, `Bring ${st.size}: ${st.leads > 1 ? "the first two lead, left one first" : "the first one leads"}`), h("p", { class: "dim" }, "Against " + st.opp.join(", ")),
    st.hint.map((x, i) => h("div", { class: "row" }, h("span", { class: "sub" }, i ? "Alternative" : "Suggested"), pick(x.names.join(", "), x.names.join() === p.join(), () => { draft.picks = [...x.names]; render(); }))),
    h("div", { class: "row" }, h("span", { class: "sub" }, "Your own"), st.team.map(n => pick(role(n), p.includes(n), tog(n))), btn("Clear", () => { draft.picks = []; render(); })),
    h("div", { class: "row" }, btn("Confirm", () => act("picks", { picks: p }), { class: "main", disabled: p.length !== st.size }), btn("Cancel", () => act("discard"))));
}
function leads() {
  const p = draft.leads = draft.leads || [], n = st.leads;
  const tog = x => () => { const i = p.indexOf(x); if (i >= 0) p.splice(i, 1); else { if (p.length === n) p.pop(); p.push(x); } render(); };
  return h("section", { class: "card them" }, h("h2", {}, n > 1 ? "Their two leads: click the left one first" : "Their lead"), h("p", { class: "dim" }, "Ours: " + st.picks.join(", ")),
    h("div", { class: "row" }, st.opp.map(x => pick(p.includes(x) && n > 1 ? `${x} (${p.indexOf(x) ? "right" : "left"})` : x, p.includes(x), tog(x)))), h("div", { class: "row" }, btn("Start", () => act("leads", { names: p }), { class: "main", disabled: p.length !== n })));
}
function replace() {
  const c = draft.rep = draft.rep || st.need.map(q => q.tip || "");
  return h("section", { class: "card" }, h("h2", {}, "Who comes in?"), st.need.map((q, i) => {
    const used = c.filter((x, k) => k !== i && st.need[k].side === q.side);
    const E = st.sides[q.side], m = c[i] && (mon(q.side, c[i]) || { hp: 100 }), e = E.entry, t = draft.then = draft.then || [], left = c[i] && !m.mega && e && c[i] in e && info.exits.includes(c[i]) && m.hp > 50 && e[c[i]] <= 50 ? E.bench.filter(n => n !== c[i]) : [];
    if (!left.includes(t[i])) t[i] = "";
    return h("div", { class: "slot " + (q.side ? "them" : "us") }, h("h3", {}, `${q.side ? "Theirs" : "Ours"} ${slotName(q.slot).toLowerCase()}`), h("div", { class: "row" }, st.sides[q.side].bench.filter(n => !used.includes(n)).map(n => pick(n + (n === q.tip ? " (suggested)" : ""), c[i] === n, () => { c[i] = n; render(); }))),
      left.length > 0 && h("div", { class: "row pivot" }, h("span", { class: "sub" }, "Emergency Exit"), left.map(n => pick(n, t[i] === n, () => { t[i] = n; render(); })), pick("Nobody", !t[i], () => { t[i] = ""; render(); }), h("span", { class: "dim" }, `the entry hazards take ${c[i]} to half HP: who came in after it?`)));
  }), h("div", { class: "row" }, btn("Send in", () => act("replace", { names: c, then: draft.then }), { class: "main", disabled: c.some(x => !x) })));
}
function turn() {
  const all = [...form.ours, ...form.theirs].filter(a => a.name), left = all.filter(a => !a.kind || a.kind !== "none" && !a.what).map(a => a.name);
  const half = side => h("section", { class: "card " + (side ? "them" : "us") }, h("h2", {}, side ? "What did they do?" : "What did we do?"), form[side ? "theirs" : "ours"].map((a, i) => a.name ? slotForm(side, a, i) : h("p", { class: "slot dim" }, `${slotName(i)} slot is empty`)));
  return [adviceCard(), h("div", { class: "two" }, half(0), half(1)), firstRow(), fieldForm(), h("div", { class: "send" }, btn("Save turn", sendTurn, { class: "main", disabled: left.length > 0 }), h("span", { class: "dim" }, left.length ? "Still needed: action of " + left.join(", ") : "An amber HP box means you have not changed it."), tools())];
}
function render() {
  $("formats").replaceChildren(...["singles", "doubles"].map(f => pick(f === "singles" ? "Singles" : "Doubles", f === fmt, () => open(f, mode))));
  $("modes").replaceChildren(...["live", "practice"].map(m => pick(m === "live" ? "Live" : "Practice", m === mode, () => open(fmt, m))));
  $("practice").hidden = mode !== "practice";
  if (!st) { $("app").replaceChildren(h("p", { class: "dim" }, "Loading...")); return; }
  if (!busy) $("status").textContent = st.trained === 0 ? "Model not trained yet" : st.trained ? "Model trained" : "";
  if (st.phase === "idle") return $("app").replaceChildren(start());
  if (st.phase === "picks") return $("app").replaceChildren(picks(), scoreCard());
  if (st.phase === "leads") return $("app").replaceChildren(leads(), scoreCard(), h("div", { class: "send" }, tools()));
  const body = st.phase === "turn" ? turn() : [st.phase === "replace" ? replace() : h("section", { class: "card" }, h("h2", {}, "Match over"), h("p", {}, "Save the result with We won or We lost. If something is wrong, use Undo.")), h("div", { class: "send" }, tools())];
  $("app").replaceChildren(h("div", { class: "two" }, team(0), team(1)), ...[fieldText()].filter(Boolean), ...body.filter(Boolean), scoreCard(), history());
}
open(fmt, mode);
