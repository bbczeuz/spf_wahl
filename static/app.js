'use strict';
const $ = id => document.getElementById(id);
function h(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') e.className = v;
    else if (k === 'style') e.style.cssText = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v);
  }
  for (const c of kids.flat()) if (c != null) e.append(c.nodeType ? c : document.createTextNode(c));
  return e;
}
const NUM = ['min_groesse','max_groesse','min_pro_schwerpunkt_gemischt','max_gruppen_pro_schwerpunkt',
  'kosten_prio1','kosten_prio2','kosten_prio3','kosten_keine_prio','strafe_gemischte_gruppe',
  'gewicht_kunst','strafe_kunst_klein','kunst_klein_max','belohnung_partner','durchschnitt_groesse','gewicht_durchschnitt','zeitlimit_s','worker','seed'];
const PRIO_COL = {1:'var(--p1)',2:'var(--p2)',3:'var(--p3)',0:'var(--p0)'};
const PRIO_TXT = {1:'1. Prio',2:'2. Prio',3:'3. Prio',0:'keine Prio'};

let defaults = null, foci = [], pflicht = new Set(), pairs = [];
let yamlText = null, jobId = null, timer = null, lastResult = null;

const focusColor = f => { let s = 0; for (const c of f) s = (s * 31 + c.charCodeAt(0)) % 360; return `hsl(${s} 45% 40%)`; };
const badge = f => h('span', {class: 'badge', style: `background:${focusColor(f)}`}, f);

/* ---------- Parameter ---------- */
async function loadDefaults() {
  defaults = await (await fetch('/api/defaults')).json();
  applyParams(defaults);
}
function applyParams(p) {
  NUM.forEach(k => $(k).value = p[k]);
  foci = [...p.schwerpunkte]; pflicht = new Set(p.pflicht_schwerpunkte); pairs = p.erlaubte_paare.map(x => [...x]);
  renderFoci();
}
function collect() {
  const p = {};
  NUM.forEach(k => p[k] = parseInt($(k).value, 10));
  p.schwerpunkte = foci; p.pflicht_schwerpunkte = foci.filter(f => pflicht.has(f)); p.erlaubte_paare = pairs;
  return p;
}
function renderFoci() {
  const box = $('foci'); box.replaceChildren();
  foci.forEach(f => box.append(h('span', {class: 'chip' + (pflicht.has(f) ? ' pflicht' : ''), title: pflicht.has(f) ? 'Pflicht' : 'optional'},
    h('button', {type: 'button', onclick: () => { pflicht.has(f) ? pflicht.delete(f) : pflicht.add(f); renderFoci(); }}, (pflicht.has(f) ? '★ ' : '') + f),
    h('button', {type: 'button', class: 'x', 'aria-label': f + ' entfernen', onclick: () => {
      foci = foci.filter(x => x !== f); pflicht.delete(f); pairs = pairs.filter(p => !p.includes(f)); renderFoci(); }}, '✕'))));
  for (const id of ['pairA', 'pairB']) {
    const s = $(id), v = s.value; s.replaceChildren(...foci.map(f => h('option', {value: f}, f)));
    if (foci.includes(v)) s.value = v;
  }
  if (foci.length > 1 && $('pairA').value === $('pairB').value) $('pairB').selectedIndex = 1;
  const pb = $('pairs'); pb.replaceChildren();
  pairs.forEach((p, i) => pb.append(h('span', {class: 'chip'}, h('button', {type: 'button', disabled: ''}, p.join(' + ')),
    h('button', {type: 'button', class: 'x', 'aria-label': 'Kombination entfernen', onclick: () => { pairs.splice(i, 1); renderFoci(); }}, '✕'))));
  if (!pairs.length) pb.append(h('span', {class: 'muted small'}, 'Keine gemischten Gruppen erlaubt.'));
}
$('addFocus').onclick = () => {
  const v = $('newFocus').value.trim();
  if (v && !foci.includes(v)) { foci.push(v); renderFoci(); }
  $('newFocus').value = '';
};
$('addPair').onclick = () => {
  const a = $('pairA').value, b = $('pairB').value;
  if (a && b && a !== b && !pairs.some(p => p.includes(a) && p.includes(b))) { pairs.push([a, b]); renderFoci(); }
};
$('reset').onclick = () => applyParams(defaults);

/* ---------- Upload ---------- */
$('pick').onclick = () => $('file').click();
$('file').onchange = e => e.target.files[0] && readFile(e.target.files[0]);
const drop = $('drop');
['dragenter', 'dragover'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add('over'); }));
['dragleave', 'drop'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove('over'); }));
drop.addEventListener('drop', e => e.dataTransfer.files[0] && readFile(e.dataTransfer.files[0]));

async function readFile(f) {
  yamlText = await f.text();
  $('solve').disabled = true;
  await inspect(f.name);
}
async function api(url, body) {
  const r = await fetch(url, body ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : undefined);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || ('Fehler ' + r.status));
  return j;
}
async function inspect(name) {
  const box = $('inspect'); box.hidden = false; box.replaceChildren('Prüfe Datei …');
  try {
    const d = await api('/api/inspect', {yaml: yamlText, params: collect()});
    box.replaceChildren(h('p', {}, h('strong', {}, name), ` – ${d.personen} Personen, ${d.gueltige_partnerwahlen} gültige gegenseitige Partnerpaare, Kunst-Optionen: ${d.kunst_optionen.join(' / ') || '–'}`));
    const rows = Object.entries(d.nachfrage).map(([f, v]) => h('tr', {}, h('td', {}, badge(f)), h('td', {}, v.prio1), h('td', {}, v.prio2), h('td', {}, v.prio3)));
    box.append(h('div', {class: 'tablewrap'}, h('table', {class: 'dm'}, h('tr', {}, h('th', {}, 'Schwerpunkt'), h('th', {}, 'Prio 1'), h('th', {}, 'Prio 2'), h('th', {}, 'Prio 3')), rows)));
    renderIssues(box, d.hinweise);
    $('solve').disabled = false;
  } catch (e) { box.replaceChildren(h('div', {class: 'notice'}, e.message)); }
}
function renderIssues(box, issues) {
  if (!issues.length) { box.append(h('div', {class: 'notice ok'}, 'Keine Auffälligkeiten in den Daten.')); return; }
  const pf = issues.filter(i => i.code.startsWith('partner'));
  const other = issues.filter(i => !i.code.startsWith('partner'));
  const list = arr => h('ul', {class: 'warnlist'}, arr.map(i => h('li', {}, i.email ? h('code', {}, i.email) : null, i.email ? ' ' : '', i.text)));
  if (pf.length) box.append(h('details', {open: ''}, h('summary', {}, `Ungültige Partnerwahlen (${pf.length})`), list(pf)));
  if (other.length) box.append(h('details', {}, h('summary', {}, `Weitere Hinweise (${other.length})`), list(other)));
}

/* ---------- Berechnung ---------- */
$('solve').onclick = async () => {
  $('msg').hidden = true; $('sec-result').hidden = true;
  try {
    const r = await api('/api/solve', {yaml: yamlText, params: collect()});
    jobId = r.job; $('solve').disabled = true; $('stop').hidden = false; $('run').hidden = false;
    timer = setInterval(poll, 1000); poll();
  } catch (e) { showMsg(e.message); }
};
$('stop').onclick = () => fetch(`/api/jobs/${jobId}/stop`, {method: 'POST'});
function showMsg(t, ok) { const m = $('msg'); m.hidden = false; m.className = 'notice' + (ok ? ' ok' : ''); m.textContent = t; }

async function poll() {
  let d;
  try { d = await api('/api/jobs/' + jobId); } catch (e) { clearInterval(timer); showMsg(e.message); return; }
  const pr = d.progress, last = pr[pr.length - 1];
  $('runbar').style.width = Math.min(100, d.elapsed / d.zeitlimit * 100) + '%';
  $('runtext').textContent = `${d.elapsed.toFixed(0)} s von max. ${d.zeitlimit} s · ` +
    (last ? `beste Lösung bisher: Kosten ${last.objective} (${pr.length} Verbesserungen)` : 'suche erste Lösung …');
  spark(pr);
  if (d.status !== 'running') {
    clearInterval(timer); $('stop').hidden = true; $('solve').disabled = false; $('runbar').style.width = '100%';
    const o = d.outcome;
    if (o.result) {
      showMsg(o.status === 'optimal' ? `Optimale Lösung gefunden (${o.zeit_s} s, Kosten ${o.objective}).`
        : `Beste gefundene Lösung nach ${o.zeit_s} s (Kosten ${o.objective}). Mit mehr Zeit ist evtl. eine bessere möglich.`, true);
      $('dl').href = `/api/jobs/${jobId}/result.yaml`;
      lastResult = o.result; renderResult(o.result);
    } else showMsg(o.message);
  }
}
function spark(pr) {
  const s = $('spark'); s.replaceChildren();
  if (pr.length < 2) return;
  const ys = pr.map(p => p.objective), lo = Math.min(...ys), hi = Math.max(...ys), tmax = pr[pr.length - 1].t || 1;
  const pts = pr.map(p => `${(p.t / tmax * 300).toFixed(1)},${(46 - (hi === lo ? 0.5 : (p.objective - lo) / (hi - lo)) * 42).toFixed(1)}`).join(' ');
  const pl = document.createElementNS('http://www.w3.org/2000/svg', 'polyline'); pl.setAttribute('points', pts); s.append(pl);
}

/* ---------- Ergebnis ---------- */
function stack(parts) {
  const tot = parts.reduce((a, p) => a + p.n, 0) || 1;
  return h('div', {class: 'stack'}, parts.filter(p => p.n).map(p => h('div', {style: `width:${p.n / tot * 100}%;background:${p.c}`, title: `${p.t}: ${p.n}`})));
}
function renderResult(r) {
  const st = r.statistik, pct = n => Math.round(n / st.personen * 100) + ' %';
  $('sec-result').hidden = false;
  $('tiles').replaceChildren(
    ...[[st.gruppen, 'Gruppen'], [st.gemischte_gruppen, 'davon gemischt'], [pct(st.prio1), '1. Prio erfüllt'],
      [pct(st.prio2), '2. Prio'], [pct(st.prio3), '3. Prio'], [st.keine_prio, 'ohne Wunschprio'], [st.kunst_kleine_gruppen, 'Kunst-Mini-Gruppen'],
      [`${st.partnerwahlen_erfuellt}/${st.partnerwahlen_gueltig}`, 'Partnerpaare zusammen']]
      .map(([v, l]) => h('div', {class: 'tile'}, h('b', {}, v), h('span', {}, l))));
  const kn = r.kunst_optionen;
  $('legend').replaceChildren(
    ...[1, 2, 3, 0].map(k => h('span', {}, h('i', {style: `background:${PRIO_COL[k]}`}), PRIO_TXT[k])),
    ...(kn.length === 2 ? [h('span', {}, h('i', {style: 'background:var(--ka)'}), 'Kunst: ' + kn[0]), h('span', {}, h('i', {style: 'background:var(--kb)'}), 'Kunst: ' + kn[1])] : []));
  const box = $('groups'); box.replaceChildren();
  r.gruppen.forEach(g => {
    const pc = [1, 2, 3, 0].map(k => ({n: g.mitglieder.filter(m => m.erfuellte_prio === k).length, c: PRIO_COL[k], t: PRIO_TXT[k]}));
    const members = g.mitglieder.map(m => h('li', {'data-q': (m.email + ' ' + m.name).toLowerCase()},
      h('span', {class: 'dot', style: `background:${PRIO_COL[m.erfuellte_prio]}`, title: PRIO_TXT[m.erfuellte_prio]}),
      h('span', {class: 'em', title: m.email}, m.name ? `${m.name} · ${m.email}` : m.email),
      g.schwerpunkte.length > 1 ? badge(m.zugeteilter_schwerpunkt) : null,
      m.kunst ? h('span', {class: 'tag'}, m.kunst) : null,
      m.partner_in_gruppe.length ? h('span', {class: 'tag', title: 'Partner in Gruppe: ' + m.partner_in_gruppe.join(', ')}, '♥ ' + m.partner_in_gruppe.length) : null));
    box.append(h('article', {class: 'group'},
      h('div', {class: 'ghead'}, h('h4', {}, g.name), h('span', {class: 'muted'}, g.anzahl + ' Personen')),
      h('div', {}, g.schwerpunkte.map(f => h('span', {style: 'margin-right:.6rem'}, badge(f), ' ' + g.anzahl_pro_schwerpunkt[f]))),
      h('div', {}, stack(pc), h('div', {class: 'lbl'}, h('span', {}, 'Prioritätserfüllung'), h('span', {}, pc.map(p => p.n).join(' / ')))),
      kn.length === 2 && g.kunst_relevant ? h('div', {}, stack([{n: g.kunst[kn[0]], c: 'var(--ka)', t: kn[0]}, {n: g.kunst[kn[1]], c: 'var(--kb)', t: kn[1]}]),
        h('div', {class: 'lbl'}, h('span', {}, 'Kunst'), h('span', {}, `${g.kunst[kn[0]]} / ${g.kunst[kn[1]]}`))) : null,
      h('details', {}, h('summary', {}, 'Mitglieder'), h('ul', {class: 'members'}, members))));
  });
  $('sec-result').scrollIntoView({behavior: 'smooth'});
}
$('search').addEventListener('input', e => {
  const q = e.target.value.trim().toLowerCase();
  document.querySelectorAll('.group').forEach(g => {
    let hit = false;
    g.querySelectorAll('.members li').forEach(li => { const m = q && li.dataset.q.includes(q); li.classList.toggle('hit', !!m); hit = hit || !!m; });
    g.classList.toggle('hit', hit);
    if (hit) g.querySelector('details').open = true;
  });
});

loadDefaults();
