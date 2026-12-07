/* ESP32 Studio - visual block-diagram editor for ESP32 boards */
'use strict';

const $ = (s, el = document) => el.querySelector(s);
const SVGNS = 'http://www.w3.org/2000/svg';
const CAT_COLOR = {
  'Sources': '#2563eb', 'ESP32 Hardware': '#059669', 'Math & Logic': '#7c3aed',
  'Dynamics & Control': '#ea580c', 'Signal Processing': '#0891b2', 'Displays & Logging': '#db2777',
  'Annotation': '#a16207'
};
const TRACE = ['#facc15', '#38bdf8', '#4ade80', '#f472b6'];
const GRID = 10;

const S = {
  lib: null, devices: [], devInfo: {}, defaultDev: null,
  d: null,                     // current diagram
  sel: new Set(), selWire: null,
  view: { x: 40, y: 40, z: 1 },
  running: false, runId: 0, msgSeq: 0, ui: {}, errBlock: null,
  undo: [], redo: [], file: null, dirty: false, structChanged: false,
  wins: {},                    // open display windows by block id
  clip: null,
};

// ------------------------------------------------------------------ utils
function esc(s) { return String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }
function el(tag, attrs = {}, parent) {
  const e = document.createElementNS(SVGNS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (parent) parent.appendChild(e);
  return e;
}
let serverDownShown = false;
async function api(path, body) {
  const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  let r;
  try { r = await fetch(path, opt); }
  catch (e) {
    const msg = 'Cannot reach the ESP32 Studio server. Double-click start.bat and keep its black console window open while you work, then reload this page.';
    if (!serverDownShown) { serverDownShown = true; setTimeout(() => { serverDownShown = false; }, 5000); try { setStatus('Server not running', 'err'); logLocal(msg, 'error'); } catch (e2) { /* boot */ } alert(msg); }
    throw e;
  }
  serverDownShown = false;
  const t = await r.text();
  try { return JSON.parse(t); } catch { return t; }
}
function fmt(v, d = 3) {
  if (v === undefined || v === null || !isFinite(v)) return '—';
  const a = Math.abs(v);
  if (a !== 0 && (a >= 1e6 || a < 1e-4)) return v.toExponential(2);
  return v.toFixed(d);
}
function snap(v) { return Math.round(v / GRID) * GRID; }
function uid() {
  let i = 1;
  const ids = new Set(S.d.blocks.map(b => b.id));
  while (ids.has('b' + i)) i++;
  return 'b' + i;
}
function newDiagram() {
  return { version: 1, name: 'Untitled', description: '', settings: { mode: 'control', rate: 100, frame: 0, duration: 0 }, blocks: [], wires: [] };
}
function meta(b) { return S.lib.blocks[b.type] || { label: b.type, category: 'Annotation', inputs: [], outputs: [], params: [] }; }
function byId(id) { return S.d.blocks.find(b => b.id === id); }
function pval(b, name) {
  const m = meta(b);
  if (b.params && b.params[name] !== undefined) return b.params[name];
  const s = m.params.find(p => p.name === name);
  return s ? s.default : undefined;
}
function ports(b) {
  const m = meta(b);
  let ins = m.inputs.slice(), outs = m.outputs.slice();
  if (m.nin_param) {
    const n = Math.max(1, Math.round(+pval(b, m.nin_param) || 1));
    ins = Array.from({ length: Math.min(n, 16) }, (_, i) => 'u' + (i + 1));
  }
  if (m.signs_param) {
    const s = String(pval(b, m.signs_param)).replace(/[^+\-*/]/g, '') || '+';
    ins = s.split('');
  }
  return { ins, outs };
}
function size(b) {
  const m = meta(b), p = ports(b);
  const n = Math.max(p.ins.length, p.outs.length, 1);
  const w = b.w || m.w || 110;
  if (m.face === 'note') {
    const cpl = Math.max(10, Math.floor((w - 18) / 6.6));
    const lines = String(pval(b, 'text')).split('\n').reduce((a, l) => a + Math.max(1, Math.ceil(l.length / cpl)), 0);
    return { w, h: Math.max(b.h || 40, lines * 17 + 16) };
  }
  const h = b.h || Math.max(m.h || 0, 22 * n + 14, 44);
  return { w, h };
}
function portPos(b, kind, i) {
  const { w, h } = size(b), p = ports(b);
  const n = kind === 'in' ? p.ins.length : p.outs.length;
  return { x: b.x + (kind === 'in' ? 0 : w), y: b.y + Math.round(h * (i + 1) / (n + 1)) };
}

// ------------------------------------------------------------------ undo
function snapshot() { return JSON.stringify({ blocks: S.d.blocks, wires: S.d.wires, settings: S.d.settings }); }
function pushUndo() {
  S.undo.push(snapshot());
  if (S.undo.length > 150) S.undo.shift();
  S.redo = [];
  markDirty();
}
function restore(js) {
  const o = JSON.parse(js);
  S.d.blocks = o.blocks; S.d.wires = o.wires; S.d.settings = o.settings;
  S.sel.clear(); S.selWire = null;
  syncSettingsUI(); renderAll(); renderProps(); structural();
}
function undo() { if (!S.undo.length) return; S.redo.push(snapshot()); restore(S.undo.pop()); }
function redo() { if (!S.redo.length) return; S.undo.push(snapshot()); restore(S.redo.pop()); }
function markDirty() {
  S.dirty = true;
  document.title = (S.d.name || 'Untitled') + ' • ESP32 Studio';
}
function structural() {
  if (S.running) { S.structChanged = true; showBanner('Diagram changed — press Run again to apply structural changes.'); }
}
function showBanner(t) { const b = $('#banner'); if (!t) { b.classList.add('hidden'); return; } b.textContent = t; b.classList.remove('hidden'); }

// ------------------------------------------------------------------ view
const svg = $('#canvas'), vp = $('#viewport'), gW = $('#wires'), gB = $('#blocks'), gO = $('#overlay');
function applyView() { vp.setAttribute('transform', `translate(${S.view.x},${S.view.y}) scale(${S.view.z})`); }
function toWorld(cx, cy) {
  const r = svg.getBoundingClientRect();
  return { x: (cx - r.left - S.view.x) / S.view.z, y: (cy - r.top - S.view.y) / S.view.z };
}
function fit() {
  if (!S.d.blocks.length) { S.view = { x: 40, y: 40, z: 1 }; applyView(); return; }
  let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
  for (const b of S.d.blocks) { const s = size(b); x0 = Math.min(x0, b.x); y0 = Math.min(y0, b.y); x1 = Math.max(x1, b.x + s.w); y1 = Math.max(y1, b.y + s.h + 18); }
  const r = svg.getBoundingClientRect(), pad = 40;
  const hasWin = S.d.blocks.some(b => meta(b).window && !(b.win && b.win.closed));
  const avail = r.width - (hasWin ? Math.min(430, Math.max(310, r.width * 0.36) + 10) : 0);
  const z = Math.min(1.3, Math.max(0.3, Math.min((avail - 2 * pad) / (x1 - x0), (r.height - 2 * pad) / (y1 - y0))));
  S.view.z = z;
  S.view.x = (avail - (x1 - x0) * z) / 2 - x0 * z;
  S.view.y = (r.height - (y1 - y0) * z) / 2 - y0 * z;
  applyView();
}

// ------------------------------------------------------------------ glyphs
function wavePath(kind, x, y, w, h) {
  const pts = [];
  for (let i = 0; i <= 40; i++) {
    const f = i / 40; let v;
    const ph = (f * 2) % 1;
    if (kind === 'square') v = ph < 0.5 ? 1 : -1;
    else if (kind === 'triangle') v = 1 - 4 * Math.abs(((ph + 0.25) % 1) - 0.5);
    else if (kind === 'sawtooth') v = 2 * ph - 1;
    else if (kind === 'pulse') v = ph < 0.3 ? 1 : -1;
    else if (kind === 'noise') v = Math.sin(i * 12.9898) * 0.9 * ((i * 7) % 3 - 1);
    else if (kind === 'chirp') v = Math.sin(2 * Math.PI * (f * f * 4));
    else v = Math.sin(2 * Math.PI * f * 2);
    pts.push(`${(x + f * w).toFixed(1)},${(y - v * h / 2).toFixed(1)}`);
  }
  return 'M' + pts.join(' L');
}
function short(v) { const n = +v; if (!isFinite(n)) return String(v); return Math.abs(n) >= 1000 ? (n / 1000) + 'k' : String(+n.toPrecision(4)); }
function devLabel(b) { const d = pval(b, 'device'); return d === 'auto' ? (S.defaultDev || 'ESP32') : d; }

function drawGlyph(g, b, w, h) {
  const t = b.type, cx = w / 2, cy = h / 2, P = n => pval(b, n);
  const T = (txt, cls = '', x = cx, y = cy) => { const e = el('text', { x, y, class: 'gl ' + cls }, g); e.textContent = txt; return e; };
  const path = (d, stroke = '#1e293b', sw = 1.6) => el('path', { d, fill: 'none', stroke, 'stroke-width': sw, 'pointer-events': 'none' }, g);
  switch (t) {
    case 'Constant': T(short(P('value')), 'big'); break;
    case 'SignalGenerator': path(wavePath(P('wave'), 16, cy - 4, w - 32, h * 0.42), '#2563eb'); T(`${short(P('frequency'))} Hz`, 'small', cx, h - 10); break;
    case 'Chirp': path(wavePath('chirp', 16, cy, w - 32, h * 0.45), '#2563eb'); break;
    case 'Noise': path(wavePath('noise', 12, cy, w - 24, h * 0.5), '#2563eb', 1.2); break;
    case 'Step': path(`M14 ${h - 12} H${cx} V12 H${w - 14}`, '#2563eb', 2); break;
    case 'Ramp': path(`M14 ${h - 12} H${cx - 10} L${w - 14} 12`, '#2563eb', 2); break;
    case 'Clock': el('circle', { cx, cy, r: Math.min(cx, cy) - 9, fill: 'none', stroke: '#1e293b', 'stroke-width': 1.5 }, g); path(`M${cx} ${cy} V${cy - 10} M${cx} ${cy} H${cx + 8}`); break;
    case 'Counter': T('0,1,2…', 'mono'); T(`mod ${P('modulo')}`, 'small', cx, h - 9); break;
    case 'AnalogInput': T('ADC', 'big', cx, cy - 7); T(`GPIO${P('pin')} · ${devLabel(b)}`, 'small', cx, cy + 12); break;
    case 'AnalogOutput': T('DAC', 'big', cx, cy - 7); T(`GPIO${P('pin')} · ${devLabel(b)}`, 'small', cx, cy + 12); break;
    case 'DigitalInput': T(`IN ${P('pin')}`, 'big', cx, cy - 6); T(devLabel(b), 'small', cx, cy + 12); break;
    case 'DigitalOutput': T(`OUT ${P('pin')}`, 'big', cx, cy - 6); T(devLabel(b), 'small', cx, cy + 12); break;
    case 'DigitalPortOut': case 'DigitalPortIn': {
      const ps = String(P('pins')).split(/[ ,;]+/).filter(Boolean);
      T(`${t === 'DigitalPortOut' ? 'OUT' : 'IN'} ×${ps.length}`, 'big', cx, cy - 6); T(ps.length > 5 ? ps.slice(0, 4).join(',') + '…' : ps.join(','), 'small', cx, cy + 12); break;
    }
    case 'PWMOutput': path(`M14 ${cy + 2} h8 v-16 h6 v16 h14 v-16 h6 v16 h14 v-16 h6 v16 h10`, '#059669'); T(`${short(P('frequency'))} Hz · GPIO${P('pin')}`, 'small', cx, h - 9); break;
    case 'ServoOutput': {
      el('path', { d: `M${cx - 22} ${cy + 6} A22 22 0 0 1 ${cx + 22} ${cy + 6}`, fill: 'none', stroke: '#94a3b8', 'stroke-width': 1.4, 'pointer-events': 'none' }, g);
      path(`M${cx} ${cy + 6} L${cx + 13} ${cy - 10}`, '#059669', 2.4); T(`GPIO${P('pin')}`, 'small', cx, h - 8); break;
    }
    case 'RGBLed': {
      [['#ef4444', -16], ['#22c55e', 0], ['#3b82f6', 16]].forEach(([c, dx]) => el('circle', { cx: cx + dx, cy: cy - 4, r: 6, fill: c, 'pointer-events': 'none' }, g));
      T(`GPIO${P('pin')}`, 'small', cx, cy + 16); break;
    }
    case 'TouchInput': path(`M${cx - 8} ${cy + 8} v-14 a3 3 0 0 1 6 0 v8 m0 -4 a3 3 0 0 1 6 0 v4 m0 -2 a3 3 0 0 1 6 0 v6 q0 8 -9 8 h-3 q-6 0 -9 -8 l-3 -6`, '#059669', 1.5); T(`T · GPIO${P('pin')}`, 'small', cx, h - 7); break;
    case 'Ultrasonic': {
      [-14, 14].forEach(dx => el('circle', { cx: cx + dx, cy: cy - 4, r: 10, fill: '#e2e8f0', stroke: '#059669', 'stroke-width': 1.4, 'pointer-events': 'none' }, g));
      T(`trig ${P('pin')} · echo ${P('echo')}`, 'small', cx, cy + 18); break;
    }
    case 'FrequencyCounter': T('Hz', 'big', cx, cy - 7); T(`GPIO${P('pin')} · ${P('edge')}`, 'small', cx, cy + 12); break;
    case 'ChipTemperature': T('°C', 'big', cx, cy - 6); T(devLabel(b), 'small', cx, cy + 12); break;
    case 'Gain': { el('path', { d: `M10 6 L${w - 10} ${cy} L10 ${h - 6} Z`, fill: '#f5f3ff', stroke: '#7c3aed', 'stroke-width': 1.4, 'pointer-events': 'none' }, g); T(short(P('k')), '', cx - 6); break; }
    case 'Sum': case 'Product': {
      el('circle', { cx, cy, r: Math.min(cx, cy) - 6, fill: 'none', stroke: '#7c3aed', 'stroke-width': 1.4 }, g);
      T(t === 'Sum' ? 'Σ' : 'Π', 'big');
      const p = ports(b);
      p.ins.forEach((c, i) => { const yy = Math.round(h * (i + 1) / (p.ins.length + 1)); T(c === '*' ? '×' : c === '/' ? '÷' : c, 'small', 10, yy); });
      break;
    }
    case 'MathFunction': T(P('func').split(' ')[0] + '(u)', 'mono'); break;
    case 'ScaleOffset': T(`${short(P('k'))}·u${+P('b') >= 0 ? '+' : ''}${short(P('b'))}`, 'mono'); break;
    case 'MinMax': T(P('op'), 'mono'); break;
    case 'Saturation': path(`M14 ${h - 12} H${cx - 10} L${cx + 10} 12 H${w - 14}`, '#7c3aed', 2); break;
    case 'Expression': { const s = String(P('expr')); T(s.length > 16 ? s.slice(0, 15) + '…' : s, 'mono small'); break; }
    case 'Compare': T(`u ${P('op')} ${short(P('value'))}`, 'mono'); break;
    case 'Relational': T(P('op'), 'big'); break;
    case 'Logic': T(P('op'), 'big'); break;
    case 'Not': T('NOT', ''); break;
    case 'Switch': path(`M12 ${h * 0.25} H${cx - 8} L${cx + 10} ${cy} H${w - 12} M12 ${h * 0.75} H${cx - 8}`, '#7c3aed', 1.8); break;
    case 'Relay': path(`M14 ${h - 12} H${cx + 6} V12 H${w - 14} M${w - 14 - 12} 12 H${cx - 6} V${h - 12}`, '#7c3aed', 1.6); break;
    case 'Integrator': T('1/s', 'big'); break;
    case 'Derivative': T('du/dt', ''); break;
    case 'TransferFunction': {
      const n = String(P('num')), d = String(P('den'));
      el('line', { x1: 12, x2: w - 12, y1: cy, y2: cy, stroke: '#1e293b' }, g);
      [[polyStr(n), cy - 10], [polyStr(d), cy + 12]].forEach(([txt, y]) => {
        const e = T(txt, 'poly', cx, y), avail = w - 18;
        try {  // shrink long polynomials so they fit inside the block
          const len = e.getComputedTextLength();
          if (len > avail) e.style.fontSize = Math.max(7, 12 * avail / len).toFixed(1) + 'px';
        } catch (_) { }
      });
      break;
    }
    case 'UnitDelay': T('1/z', 'big'); break;
    case 'PID': T('PID', 'big', cx, cy - 6); T(`Kp ${short(P('kp'))} Ki ${short(P('ki'))}`, 'small', cx, cy + 12); break;
    case 'MovingAverage': T(`avg ${P('n')}`, 'mono'); break;
    case 'Filter': {
      const ty = P('type');
      const d = ty === 'lowpass' ? `M14 16 H${cx} Q${cx + 14} 16 ${w - 14} ${h - 12}` : ty === 'highpass' ? `M14 ${h - 12} Q${cx - 14} 16 ${cx} 16 H${w - 14}` :
        ty === 'bandpass' ? `M14 ${h - 12} Q${cx - 10} 14 ${cx} 14 Q${cx + 10} 14 ${w - 14} ${h - 12}` : `M14 14 Q${cx - 6} 14 ${cx} ${h - 12} Q${cx + 6} 14 ${w - 14} 14`;
      path(d, '#0891b2', 1.8); T(`${short(P('f1'))} Hz`, 'small', cx, h - 8); break;
    }
    case 'SignalMeasure': T(P('what'), ''); break;
    case 'Scope': {
      el('rect', { x: 10, y: 9, width: w - 20, height: h - 18, rx: 3, fill: '#0b1220', 'pointer-events': 'none' }, g);
      path(wavePath('sine', 14, cy, w - 28, (h - 22) * 0.6), '#facc15', 1.4); break;
    }
    case 'XYGraph': {
      el('rect', { x: 10, y: 9, width: w - 20, height: h - 18, rx: 3, fill: '#0b1220', 'pointer-events': 'none' }, g);
      el('ellipse', { cx, cy, rx: (w - 32) / 2, ry: (h - 30) / 2, fill: 'none', stroke: '#38bdf8', 'stroke-width': 1.4 }, g); break;
    }
    case 'Spectrum': {
      el('rect', { x: 10, y: 9, width: w - 20, height: h - 18, rx: 3, fill: '#0b1220', 'pointer-events': 'none' }, g);
      const bw = (w - 28) / 8, hs = [.3, .5, .9, .4, .25, .6, .2, .15];
      hs.forEach((v, i) => el('rect', { x: 14 + i * bw, y: h - 12 - v * (h - 26), width: bw - 2, height: v * (h - 26), fill: '#4ade80' }, g)); break;
    }
    case 'ToFile': T('CSV', 'big', cx, cy - 4); el('text', { x: cx, y: cy + 14, class: 'gl small face-rows' }, g); break;
    default: break;
  }
}
function polyStr(s) {
  const c = String(s).replace(/[,\[\];]/g, ' ').trim().split(/\s+/).filter(Boolean);
  const n = c.length - 1, parts = [];
  c.forEach((v, i) => {
    const p = n - i; if (+v === 0) return;
    const k = (+v === 1 && p > 0) ? '' : short(v);
    const sup = String(p).replace(/\d/g, d => '⁰¹²³⁴⁵⁶⁷⁸⁹'[d]);
    parts.push(k + (p === 0 ? '' : p === 1 ? 's' : 's' + sup));
  });
  const r = parts.join(' + ').replace(/\+ -/g, '- ') || '0';
  return r.length > 40 ? r.slice(0, 39) + '…' : r;
}

// ------------------------------------------------------------------ faces
function drawFace(g, b, w, h) {
  const m = meta(b), P = n => pval(b, n);
  if (m.face === 'slider') {
    const fo = el('foreignObject', { x: 0, y: 0, width: w, height: h }, g);
    fo.innerHTML = `<div xmlns="http://www.w3.org/1999/xhtml" class="fo-slider"><input type="range" min="${P('min')}" max="${P('max')}" step="${P('step')}" value="${P('value')}"><span>${fmt(+P('value'), 2)}</span></div>`;
    const inp = fo.querySelector('input'), sp = fo.querySelector('span');
    inp.addEventListener('pointerdown', e => e.stopPropagation());
    let lastSend = 0, pend = null;
    inp.addEventListener('input', () => {
      const v = +inp.value; sp.textContent = fmt(v, 2);
      b.params = b.params || {}; b.params.value = v; markDirty();
      if (S.running) {
        const now = performance.now();
        clearTimeout(pend);
        if (now - lastSend > 40) { lastSend = now; api('/api/control', { id: b.id, value: v }); }
        else pend = setTimeout(() => api('/api/control', { id: b.id, value: v }), 45);
      }
      if (S.sel.size === 1 && S.sel.has(b.id)) { const f = $('#propBody [data-p="value"]'); if (f) f.value = v; }
    });
  } else if (m.face === 'toggle') {
    const on = !!(S.running && S.ui[b.id] ? S.ui[b.id].value : (P('value') === true || P('value') === 'true'));
    const sw = el('g', { class: 'face-ctl', 'data-face': 'toggle' }, g);
    el('rect', { x: w / 2 - 22, y: h / 2 - 11, width: 44, height: 22, rx: 11, fill: on ? '#22c55e' : '#cbd5e1', class: 'tg-bg' }, sw);
    el('circle', { cx: on ? w / 2 + 11 : w / 2 - 11, cy: h / 2, r: 8.5, fill: '#fff', class: 'tg-knob' }, sw);
    sw.addEventListener('pointerdown', e => {
      e.stopPropagation();
      const cur = S.running && S.ui[b.id] ? !!S.ui[b.id].value : (P('value') === true || P('value') === 'true');
      const nv = !cur;
      b.params = b.params || {}; b.params.value = nv; markDirty();
      if (S.running) { api('/api/control', { id: b.id, value: nv }); S.ui[b.id] = { value: nv }; }
      setToggle(sw, w, h, nv);
    });
  } else if (m.face === 'button') {
    const bt = el('g', { class: 'face-ctl' }, g);
    const r = el('rect', { x: 14, y: 10, width: w - 28, height: h - 20, rx: 8, fill: '#e2e8f0', stroke: '#94a3b8' }, bt);
    const tx = el('text', { x: w / 2, y: h / 2, class: 'gl' }, bt); tx.textContent = 'PRESS';
    const set = v => { r.setAttribute('fill', v ? '#2563eb' : '#e2e8f0'); tx.style.fill = v ? '#fff' : ''; if (S.running) api('/api/control', { id: b.id, value: v }); };
    bt.addEventListener('pointerdown', e => { e.stopPropagation(); bt.setPointerCapture(e.pointerId); set(true); });
    bt.addEventListener('pointerup', () => set(false));
    bt.addEventListener('pointercancel', () => set(false));
  } else if (m.face === 'display') {
    el('rect', { x: 8, y: 8, width: w - 16, height: h - 16, rx: 4, fill: '#0b1220', 'pointer-events': 'none' }, g);
    const t = el('text', { x: w - 14, y: h / 2 + 1, class: 'gl face-val', 'text-anchor': 'end', style: 'fill:#4ade80;font:600 17px Consolas,monospace;text-anchor:end' }, g);
    t.textContent = '—';
    const u = el('text', { x: 14, y: h / 2 + 1, class: 'gl', style: 'fill:#64748b;font-size:11px;text-anchor:start' }, g); u.textContent = P('unit');
  } else if (m.face === 'gauge') {
    el('rect', { x: 10, y: h / 2 - 2, width: w - 20, height: 12, rx: 3, fill: '#e2e8f0', 'pointer-events': 'none' }, g);
    el('rect', { x: 10, y: h / 2 - 2, width: 0, height: 12, rx: 3, fill: '#db2777', class: 'face-bar', 'pointer-events': 'none' }, g);
    const t = el('text', { x: w / 2, y: h / 2 - 12, class: 'gl face-val', style: 'font:600 12px Consolas,monospace' }, g); t.textContent = '— ' + P('unit');
    const a = el('text', { x: 10, y: h - 6, class: 'gl small', style: 'text-anchor:start;font-size:9px' }, g); a.textContent = short(P('min'));
    const z = el('text', { x: w - 10, y: h - 6, class: 'gl small', style: 'text-anchor:end;font-size:9px' }, g); z.textContent = short(P('max'));
  } else if (m.face === 'led') {
    el('circle', { cx: w / 2, cy: h / 2, r: Math.min(w, h) / 2 - 10, fill: '#334155', stroke: '#1e293b', 'stroke-width': 2, class: 'face-led', 'data-color': P('color'), 'pointer-events': 'none' }, g);
  } else if (m.face === 'note') {
    const fo = el('foreignObject', { x: 0, y: 0, width: w, height: h }, g);
    fo.innerHTML = `<div xmlns="http://www.w3.org/1999/xhtml" class="fo-note">${esc(P('text'))}</div>`;
  }
}
function setToggle(sw, w, h, on) {
  sw.querySelector('.tg-bg').setAttribute('fill', on ? '#22c55e' : '#cbd5e1');
  sw.querySelector('.tg-knob').setAttribute('cx', on ? w / 2 + 11 : w / 2 - 11);
}

// ------------------------------------------------------------------ render
function renderAll() {
  gB.innerHTML = ''; gW.innerHTML = '';
  const connected = new Set();
  for (const w of S.d.wires) { connected.add(w.from[0] + ':o' + w.from[1]); connected.add(w.to[0] + ':i' + w.to[1]); }
  for (const b of S.d.blocks) renderBlock(b, connected);
  renderWires();
  $('#empty').classList.toggle('hidden', S.d.blocks.length > 0);
}
function renderBlock(b, connected) {
  const m = meta(b), { w, h } = size(b), col = CAT_COLOR[m.category] || '#64748b';
  const g = el('g', { class: 'block' + (S.sel.has(b.id) ? ' sel' : '') + (S.errBlock === b.id ? ' err' : ''), 'data-id': b.id, transform: `translate(${b.x},${b.y})` }, gB);
  if (m.face === 'note') {
    el('rect', { class: 'body', width: w, height: h, rx: 4, fill: '#fefce8', stroke: '#eab308', style: 'fill:#fefce8' }, g);
  } else {
    el('rect', { class: 'body', width: w, height: h, rx: 6, stroke: col }, g);
    el('rect', { class: 'accent', x: 1, y: 1, width: 4, height: h - 2, rx: 2, fill: col }, g);
  }
  const p0 = ports(b);
  const showNames = arr => arr.length > 1 && !(arr.every(n => /^u\d+$/.test(n)) || arr.every(n => /^[+\-*/]$/.test(n)));
  const inLab = (showNames(p0.ins) || (p0.ins.length === 1 && !m.face && ['setpoint', 'duty', 'freq'].includes(p0.ins[0]))) ? Math.max(...p0.ins.map(x => x.length)) * 5.6 + 10 : 0;
  const outLab = p0.outs.length > 1 ? Math.max(...p0.outs.map(x => x.length)) * 5.6 + 10 : 0;
  if (m.face) drawFace(g, b, w, h);
  else { const gg = el('g', { transform: `translate(${inLab},0)` }, g); drawGlyph(gg, b, w - inLab - outLab, h); }
  if (m.face !== 'note') {
    const lab = el('text', { class: 'blabel', x: w / 2, y: h + 14 }, g);
    lab.textContent = b.label || m.label;
  }
  const p = p0;
  p.ins.forEach((name, i) => {
    const y = Math.round(h * (i + 1) / (p.ins.length + 1));
    el('circle', { class: 'port in' + (connected.has(b.id + ':i' + i) ? ' connected' : ''), cx: 0, cy: y, r: 5, 'data-port': 'in', 'data-i': i }, g);
    if (showNames(p.ins) || (p.ins.length === 1 && name !== 'u' && !m.face && ['setpoint', 'duty', 'freq'].includes(name))) {
      const t = el('text', { class: 'plabel', x: 8, y }, g); t.textContent = name;
    }
  });
  p.outs.forEach((name, i) => {
    const y = Math.round(h * (i + 1) / (p.outs.length + 1));
    el('circle', { class: 'port out' + (connected.has(b.id + ':o' + i) ? ' connected' : ''), cx: w, cy: y, r: 5, 'data-port': 'out', 'data-i': i }, g);
    if (p.outs.length > 1) { const t = el('text', { class: 'plabel', x: w - 8, y, 'text-anchor': 'end' }, g); t.textContent = name; }
  });
  if (S.running && S.ui[b.id]) updateFace(b, S.ui[b.id]);
}
function wirePath(w) {
  const a = byId(w.from[0]), b = byId(w.to[0]);
  if (!a || !b) return null;
  const p = portPos(a, 'out', w.from[1]), q = portPos(b, 'in', w.to[1]);
  return routePath(p, q, a, b);
}
function routePath(p, q, a, b) {
  if (q.x - p.x >= 24) {
    const mx = snap((p.x + q.x) / 2);
    return `M${p.x} ${p.y} H${mx} V${q.y} H${q.x - 1}`;
  }
  // backwards wire (feedback): go around below both blocks
  let bottom = Math.max(p.y, q.y) + 30;
  if (a) bottom = Math.max(bottom, a.y + size(a).h + 28);
  if (b) bottom = Math.max(bottom, b.y + size(b).h + 28);
  return `M${p.x} ${p.y} H${p.x + 16} V${bottom} H${q.x - 16} V${q.y} H${q.x - 1}`;
}
function renderWires() {
  gW.innerHTML = '';
  S.d.wires.forEach((w, idx) => {
    const d = wirePath(w);
    if (!d) return;
    el('path', { d, class: 'wire-hit', 'data-w': idx }, gW);
    el('path', { d, class: 'wire' + (S.selWire === idx ? ' sel' : ''), 'pointer-events': 'none' }, gW);
  });
}
function updateSelectionClasses() {
  gB.querySelectorAll('.block').forEach(g => g.classList.toggle('sel', S.sel.has(g.dataset.id)));
}

// ------------------------------------------------------------------ live faces
function updateFace(b, d) {
  const g = gB.querySelector(`.block[data-id="${b.id}"]`);
  if (!g || !d) return;
  const m = meta(b);
  if (m.face === 'display') {
    const t = g.querySelector('.face-val'); if (t) t.textContent = fmt(d.value, Math.max(0, Math.min(8, +pval(b, 'decimals'))));
  } else if (m.face === 'gauge') {
    const { w } = size(b), lo = +pval(b, 'min'), hi = +pval(b, 'max');
    const f = Math.max(0, Math.min(1, (d.value - lo) / ((hi - lo) || 1)));
    g.querySelector('.face-bar').setAttribute('width', (w - 20) * f);
    g.querySelector('.face-val').textContent = fmt(d.value, 2) + ' ' + pval(b, 'unit');
  } else if (m.face === 'led') {
    const c = g.querySelector('.face-led');
    c.setAttribute('fill', d.value ? c.dataset.color : '#334155');
    c.style.filter = d.value ? `drop-shadow(0 0 6px ${c.dataset.color})` : '';
  } else if (m.face === 'toggle') {
    const sw = g.querySelector('[data-face="toggle"]'); const { w, h } = size(b); if (sw) setToggle(sw, w, h, !!d.value);
  } else if (b.type === 'ToFile') {
    const t = g.querySelector('.face-rows'); if (t) t.textContent = d.rows + ' rows';
  }
}
function clearFaces() {
  for (const b of S.d.blocks) {
    const m = meta(b), g = gB.querySelector(`.block[data-id="${b.id}"]`); if (!g) continue;
    if (m.face === 'led') { const c = g.querySelector('.face-led'); c.setAttribute('fill', '#334155'); c.style.filter = ''; }
  }
}

// ------------------------------------------------------------------ interaction
let drag = null;   // {kind:'move'|'wire'|'pan'|'rubber', ...}
let spaceDown = false;

svg.addEventListener('pointerdown', e => {
  hideMenus();
  const tgt = e.target;
  const pt = toWorld(e.clientX, e.clientY);
  if (e.button === 1 || (e.button === 0 && (spaceDown || e.altKey)) || e.button === 2) {
    if (e.button === 2) return;
    drag = { kind: 'pan', sx: e.clientX, sy: e.clientY, vx: S.view.x, vy: S.view.y };
    svg.setPointerCapture(e.pointerId); e.preventDefault(); return;
  }
  if (e.button !== 0) return;
  const portEl = tgt.closest && tgt.closest('.port');
  const blockEl = tgt.closest && tgt.closest('.block');
  if (portEl && blockEl) {
    const b = byId(blockEl.dataset.id), kind = portEl.dataset.port, i = +portEl.dataset.i;
    const start = portPos(b, kind, i);
    drag = { kind: 'wire', from: { id: b.id, port: kind, i }, start, path: el('path', { class: 'wire temp', d: '' }, gO) };
    svg.setPointerCapture(e.pointerId); return;
  }
  if (tgt.classList.contains('wire-hit')) {
    S.sel.clear(); S.selWire = +tgt.dataset.w; updateSelectionClasses(); renderWires(); renderProps(); return;
  }
  if (blockEl) {
    const id = blockEl.dataset.id;
    if (e.shiftKey || e.ctrlKey || e.metaKey) { S.sel.has(id) ? S.sel.delete(id) : S.sel.add(id); }
    else if (!S.sel.has(id)) { S.sel.clear(); S.sel.add(id); }
    if (S.selWire !== null) { S.selWire = null; renderWires(); }
    updateSelectionClasses(); renderProps();
    const items = [...S.sel].map(i => byId(i)).filter(Boolean).map(b => ({ b, x: b.x, y: b.y }));
    drag = { kind: 'move', sx: pt.x, sy: pt.y, items, moved: false };
    svg.setPointerCapture(e.pointerId); return;
  }
  // empty canvas
  if (!e.shiftKey) { S.sel.clear(); }
  S.selWire = null; updateSelectionClasses(); renderWires(); renderProps();
  drag = { kind: 'rubber', sx: pt.x, sy: pt.y, rect: el('rect', { class: 'rubber', x: pt.x, y: pt.y, width: 0, height: 0 }, gO), add: e.shiftKey };
  svg.setPointerCapture(e.pointerId);
});

svg.addEventListener('pointermove', e => {
  if (!drag) return;
  const pt = toWorld(e.clientX, e.clientY);
  if (drag.kind === 'pan') {
    S.view.x = drag.vx + e.clientX - drag.sx; S.view.y = drag.vy + e.clientY - drag.sy; applyView();
  } else if (drag.kind === 'move') {
    const dx = pt.x - drag.sx, dy = pt.y - drag.sy;
    if (!drag.moved && Math.hypot(dx, dy) < 3) return;
    if (!drag.moved) { pushUndo(); drag.moved = true; }
    for (const it of drag.items) {
      it.b.x = snap(it.x + dx); it.b.y = snap(it.y + dy);
      const g = gB.querySelector(`.block[data-id="${it.b.id}"]`);
      if (g) g.setAttribute('transform', `translate(${it.b.x},${it.b.y})`);
    }
    renderWires();
  } else if (drag.kind === 'wire') {
    gB.querySelectorAll('.port.hot').forEach(p => p.classList.remove('hot'));
    const hit = document.elementFromPoint(e.clientX, e.clientY);
    const hp = hit && hit.closest && hit.closest('.port');
    if (hp && hp.dataset.port !== drag.from.port) hp.classList.add('hot');
    const s = drag.start, out = drag.from.port === 'out';
    drag.path.setAttribute('d', out ? routePath(s, pt) : routePath(pt, s));
  } else if (drag.kind === 'rubber') {
    const x = Math.min(pt.x, drag.sx), y = Math.min(pt.y, drag.sy), w = Math.abs(pt.x - drag.sx), h = Math.abs(pt.y - drag.sy);
    Object.entries({ x, y, width: w, height: h }).forEach(([k, v]) => drag.rect.setAttribute(k, v));
    drag.box = { x, y, w, h };
  }
});

svg.addEventListener('pointerup', e => {
  if (!drag) return;
  const d = drag; drag = null;
  if (d.kind === 'wire') {
    d.path.remove();
    gB.querySelectorAll('.port.hot').forEach(p => p.classList.remove('hot'));
    const hit = document.elementFromPoint(e.clientX, e.clientY);
    const hp = hit && hit.closest && hit.closest('.port');
    const hb = hit && hit.closest && hit.closest('.block');
    let target = null;
    if (hp && hb && hp.dataset.port !== d.from.port) target = { id: hb.dataset.id, port: hp.dataset.port, i: +hp.dataset.i };
    else if (hb && hb.dataset.id !== d.from.id && d.from.port === 'out') {
      // dropped on a block body: use the first free input
      const b = byId(hb.dataset.id), p = ports(b);
      for (let i = 0; i < p.ins.length; i++) if (!S.d.wires.some(w => w.to[0] === b.id && w.to[1] === i)) { target = { id: b.id, port: 'in', i }; break; }
    }
    if (target) {
      const src = d.from.port === 'out' ? d.from : target, dst = d.from.port === 'out' ? target : d.from;
      if (src.id === dst.id && !meta(byId(src.id)).loop) { /* self loop without delay: allow, the engine reports it */ }
      pushUndo();
      S.d.wires = S.d.wires.filter(w => !(w.to[0] === dst.id && w.to[1] === dst.i));
      S.d.wires.push({ from: [src.id, src.i], to: [dst.id, dst.i] });
      renderAll(); structural();
    }
  } else if (d.kind === 'rubber') {
    d.rect.remove();
    if (d.box && (d.box.w > 4 || d.box.h > 4)) {
      for (const b of S.d.blocks) {
        const s = size(b);
        if (b.x < d.box.x + d.box.w && b.x + s.w > d.box.x && b.y < d.box.y + d.box.h && b.y + s.h > d.box.y) S.sel.add(b.id);
      }
      updateSelectionClasses(); renderProps();
    }
  } else if (d.kind === 'move' && d.moved) {
    markDirty();
  }
});
svg.addEventListener('contextmenu', e => {
  e.preventDefault();
  const be = e.target.closest && e.target.closest('.block');
  if (be) {
    if (!S.sel.has(be.dataset.id)) { S.sel.clear(); S.sel.add(be.dataset.id); updateSelectionClasses(); renderProps(); }
    const b = byId(be.dataset.id), m = meta(b);
    const items = [];
    if (m.window) items.push(['Open display window', () => openWindow(b)]);
    items.push(['Duplicate (Ctrl+D)', duplicate], ['Copy (Ctrl+C)', copySel], ['Delete (Del)', deleteSel]);
    showMenu(e.clientX, e.clientY, items);
  } else if (e.target.classList.contains('wire-hit')) {
    S.selWire = +e.target.dataset.w; renderWires();
    showMenu(e.clientX, e.clientY, [['Delete wire', deleteSel]]);
  } else {
    const pt = toWorld(e.clientX, e.clientY);
    showMenu(e.clientX, e.clientY, [['Add block here…', () => quickAdd(e.clientX, e.clientY, pt)], ['Paste (Ctrl+V)', () => paste(pt)], ['Fit to window', fit]]);
  }
});
svg.addEventListener('wheel', e => {
  e.preventDefault();
  const r = svg.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
  if (e.ctrlKey || Math.abs(e.deltaY) >= Math.abs(e.deltaX)) {
    const k = Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015));
    const z = Math.max(0.2, Math.min(3, S.view.z * k));
    S.view.x = mx - (mx - S.view.x) * z / S.view.z; S.view.y = my - (my - S.view.y) * z / S.view.z; S.view.z = z;
  } else { S.view.x -= e.deltaX; }
  applyView();
}, { passive: false });
svg.addEventListener('dblclick', e => {
  const be = e.target.closest && e.target.closest('.block');
  if (be) {
    const b = byId(be.dataset.id);
    if (meta(b).window) openWindow(b);
    else { const f = $('#propBody input:not([type=checkbox]), #propBody textarea, #propBody select'); if (f) f.focus(); }
    return;
  }
  if (e.target === svg || e.target.id === 'bg' || e.target.id === 'grid') quickAdd(e.clientX, e.clientY, toWorld(e.clientX, e.clientY));
});

// drop from palette
svg.addEventListener('dragover', e => { e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; });
svg.addEventListener('drop', e => {
  e.preventDefault();
  const t = e.dataTransfer.getData('text/x-block');
  if (t) addBlock(t, toWorld(e.clientX, e.clientY), true);
});

function addBlock(type, pt, center) {
  const m = S.lib.blocks[type]; if (!m) return;
  pushUndo();
  const b = { id: uid(), type, x: 0, y: 0, params: {} };
  const s = size(b);
  b.x = snap(center ? pt.x - s.w / 2 : pt.x); b.y = snap(center ? pt.y - s.h / 2 : pt.y);
  S.d.blocks.push(b);
  S.sel.clear(); S.sel.add(b.id); S.selWire = null;
  renderAll(); renderProps(); structural();
  return b;
}
function deleteSel() {
  if (S.selWire !== null) {
    pushUndo(); S.d.wires.splice(S.selWire, 1); S.selWire = null; renderAll(); renderProps(); structural(); return;
  }
  if (!S.sel.size) return;
  pushUndo();
  for (const id of S.sel) closeWindow(id);
  S.d.blocks = S.d.blocks.filter(b => !S.sel.has(b.id));
  S.d.wires = S.d.wires.filter(w => !S.sel.has(w.from[0]) && !S.sel.has(w.to[0]));
  S.sel.clear(); renderAll(); renderProps(); structural();
}
function copySel() {
  if (!S.sel.size) return;
  const bl = S.d.blocks.filter(b => S.sel.has(b.id));
  const wi = S.d.wires.filter(w => S.sel.has(w.from[0]) && S.sel.has(w.to[0]));
  S.clip = JSON.stringify({ blocks: bl, wires: wi });
  try { localStorage.setItem('esp32studio.clip', S.clip); } catch (e) { /* ignore */ }
}
function paste(at) {
  let c = S.clip; try { c = c || localStorage.getItem('esp32studio.clip'); } catch (e) { /* ignore */ }
  if (!c) return;
  const o = JSON.parse(c); if (!o.blocks.length) return;
  pushUndo();
  const x0 = Math.min(...o.blocks.map(b => b.x)), y0 = Math.min(...o.blocks.map(b => b.y));
  const off = at ? { x: snap(at.x) - x0, y: snap(at.y) - y0 } : { x: 30, y: 30 };
  const map = {};
  S.sel.clear();
  for (const b of o.blocks) {
    const nb = JSON.parse(JSON.stringify(b)); nb.id = uid(); map[b.id] = nb.id; nb.x += off.x; nb.y += off.y; delete nb.win;
    S.d.blocks.push(nb); S.sel.add(nb.id);
  }
  for (const w of o.wires) S.d.wires.push({ from: [map[w.from[0]], w.from[1]], to: [map[w.to[0]], w.to[1]] });
  renderAll(); renderProps(); structural();
}
function duplicate() { copySel(); paste(); }

document.addEventListener('keydown', e => {
  const inField = /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
  if (e.key === ' ' && !inField) { spaceDown = true; svg.style.cursor = 'grab'; e.preventDefault(); }
  const mod = e.ctrlKey || e.metaKey;
  if (mod && e.key.toLowerCase() === 's') { e.preventDefault(); save(); return; }
  if (mod && e.key.toLowerCase() === 'o') { e.preventDefault(); openDialog(); return; }
  if (mod && e.key === 'Enter') { e.preventDefault(); run(); return; }
  if (e.key === 'Escape') { hideMenus(); if (!$('#modal').classList.contains('hidden')) { closeModal(); return; } if (S.running) stop(); return; }
  if (inField) return;
  if (mod && e.key.toLowerCase() === 'z') { e.preventDefault(); e.shiftKey ? redo() : undo(); }
  else if (mod && e.key.toLowerCase() === 'y') { e.preventDefault(); redo(); }
  else if (mod && e.key.toLowerCase() === 'c') { copySel(); }
  else if (mod && e.key.toLowerCase() === 'x') { copySel(); deleteSel(); }
  else if (mod && e.key.toLowerCase() === 'v') { paste(); }
  else if (mod && e.key.toLowerCase() === 'd') { e.preventDefault(); duplicate(); }
  else if (mod && e.key.toLowerCase() === 'a') { e.preventDefault(); S.d.blocks.forEach(b => S.sel.add(b.id)); updateSelectionClasses(); renderProps(); }
  else if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); deleteSel(); }
  else if (e.key.toLowerCase() === 'f' && !mod) { fit(); }
  else if (e.key.startsWith('Arrow') && S.sel.size) {
    e.preventDefault(); pushUndo();
    const dx = e.key === 'ArrowLeft' ? -GRID : e.key === 'ArrowRight' ? GRID : 0, dy = e.key === 'ArrowUp' ? -GRID : e.key === 'ArrowDown' ? GRID : 0;
    for (const id of S.sel) { const b = byId(id); b.x += dx; b.y += dy; }
    renderAll();
  }
});
document.addEventListener('keyup', e => { if (e.key === ' ') { spaceDown = false; svg.style.cursor = ''; } });

// ------------------------------------------------------------------ menus / quick add
function showMenu(x, y, items) {
  const m = $('#menu'); m.innerHTML = '';
  for (const it of items) {
    if (it === '-') { m.appendChild(document.createElement('hr')); continue; }
    const d = document.createElement('div'); d.textContent = it[0];
    d.onclick = () => { hideMenus(); it[1](); }; m.appendChild(d);
  }
  m.classList.remove('hidden');
  const r = m.getBoundingClientRect();
  m.style.left = Math.min(x, innerWidth - r.width - 8) + 'px'; m.style.top = Math.min(y, innerHeight - r.height - 8) + 'px';
}
function hideMenus() { $('#menu').classList.add('hidden'); $('#quickAdd').classList.add('hidden'); }
document.addEventListener('pointerdown', e => {
  if (!e.target.closest('#menu') && !e.target.closest('#btnMore')) $('#menu').classList.add('hidden');
  if (!e.target.closest('#quickAdd') && !e.target.closest('#canvas')) $('#quickAdd').classList.add('hidden');
});
function quickAdd(cx, cy, pt) {
  const qa = $('#quickAdd'), inp = $('input', qa), list = $('.qaList', qa), r = $('#canvasWrap').getBoundingClientRect();
  qa.style.left = Math.min(cx - r.left, r.width - 270) + 'px'; qa.style.top = Math.min(cy - r.top, r.height - 300) + 'px';
  qa.classList.remove('hidden'); inp.value = ''; let act = 0, items = [];
  const draw = () => {
    const q = inp.value.toLowerCase().trim();
    items = Object.values(S.lib.blocks).filter(m => !q || m.label.toLowerCase().includes(q) || m.type.toLowerCase().includes(q) || m.category.toLowerCase().includes(q)).slice(0, 40);
    act = Math.min(act, Math.max(0, items.length - 1));
    list.innerHTML = items.map((m, i) => `<div class="${i === act ? 'act' : ''}" data-t="${m.type}">${esc(m.label)}<small>${esc(m.category)}</small></div>`).join('');
  };
  const pick = t => { qa.classList.add('hidden'); addBlock(t, pt, false); };
  inp.oninput = () => { act = 0; draw(); };
  inp.onkeydown = e => {
    if (e.key === 'ArrowDown') { act = Math.min(items.length - 1, act + 1); draw(); e.preventDefault(); }
    else if (e.key === 'ArrowUp') { act = Math.max(0, act - 1); draw(); e.preventDefault(); }
    else if (e.key === 'Enter' && items[act]) pick(items[act].type);
    else if (e.key === 'Escape') qa.classList.add('hidden');
  };
  list.onclick = e => { const d = e.target.closest('[data-t]'); if (d) pick(d.dataset.t); };
  draw(); setTimeout(() => inp.focus(), 0);
}

// ------------------------------------------------------------------ palette
function buildPalette() {
  const list = $('#palList'); list.innerHTML = '';
  const q = $('#palSearch').value.toLowerCase().trim();
  for (const cat of S.lib.categories) {
    const ms = Object.values(S.lib.blocks).filter(m => m.category === cat && (!q || m.label.toLowerCase().includes(q) || m.doc.toLowerCase().includes(q)));
    if (!ms.length) continue;
    const c = document.createElement('div'); c.className = 'palCat';
    const col = CAT_COLOR[cat];
    c.innerHTML = `<div class="catHead"><span class="dot" style="background:${col}"></span>${esc(cat)}</div><div class="palItems"></div>`;
    $('.catHead', c).onclick = () => c.classList.toggle('closed');
    for (const m of ms) {
      const it = document.createElement('div'); it.className = 'palItem'; it.draggable = true;
      it.title = m.doc;
      it.innerHTML = `<span class="sw" style="border-color:${col}"></span>${esc(m.label)}`;
      it.addEventListener('dragstart', e => { e.dataTransfer.setData('text/x-block', m.type); e.dataTransfer.effectAllowed = 'copy'; });
      it.addEventListener('dblclick', () => addAtCenter(m.type));
      it.addEventListener('click', e => { if (e.detail === 1) setTimeout(() => { }, 0); });
      $('.palItems', c).appendChild(it);
    }
    list.appendChild(c);
  }
}
function addAtCenter(type) {
  const r = svg.getBoundingClientRect();
  const pt = toWorld(r.left + r.width / 2 + (Math.random() * 60 - 30), r.top + r.height / 2 + (Math.random() * 60 - 30));
  addBlock(type, pt, true);
}
$('#palSearch').addEventListener('input', buildPalette);

// ------------------------------------------------------------------ properties
function renderProps() {
  const body = $('#propBody');
  if (S.sel.size === 1) {
    const b = byId([...S.sel][0]); if (!b) { body.innerHTML = ''; return; }
    const m = meta(b);
    let h = `<h3>${esc(b.label || m.label)}</h3><div class="ptype">${esc(m.label)} · ${esc(m.category)}${m.loop ? ' · can close feedback loops' : ''}</div>`;
    h += `<div class="doc">${esc(m.doc)}</div>`;
    if (m.face !== 'note') h += `<div class="field"><label>Block name</label><input type="text" data-label value="${esc(b.label || '')}" placeholder="${esc(m.label)}"></div>`;
    for (const p of m.params) {
      const v = pval(b, p.name);
      const live = S.running && m.tunable && !['n', 'device', 'channel', 'pin', 'pins', 'echo'].includes(p.name) ? '<span class="live">live</span>' : '';
      if (p.type === 'bool') {
        h += `<div class="field check"><label><input type="checkbox" data-p="${p.name}" ${v === true || v === 'true' ? 'checked' : ''}> ${esc(p.label)}${live}</label></div>`;
      } else if (p.type === 'choice' || p.type === 'device') {
        let opts = p.options || [];
        if (p.type === 'device') opts = ['auto', ...S.devices.map(d => d.name)];
        if (!opts.includes(String(v))) opts = [String(v), ...opts];
        const lab = o => p.type === 'device' ? (o === 'auto' ? `auto (${S.defaultDev || '—'})` : `${o} — ${(S.devices.find(d => d.name === o) || {}).product || 'not connected'}`) : o;
        h += `<div class="field"><label>${esc(p.label)}${live}</label><select data-p="${p.name}">${opts.map(o => `<option value="${esc(o)}" ${String(o) === String(v) ? 'selected' : ''}>${esc(lab(o))}</option>`).join('')}</select></div>`;
      } else if (p.type === 'code') {
        h += `<div class="field"><label>${esc(p.label)}${live}</label><textarea data-p="${p.name}" spellcheck="false">${esc(v)}</textarea></div>`;
      } else if (p.type === 'color') {
        h += `<div class="field"><label>${esc(p.label)}</label><input type="color" data-p="${p.name}" value="${esc(v)}"></div>`;
      } else {
        h += `<div class="field"><label>${esc(p.label)}${live}</label><input type="text" data-p="${p.name}" value="${esc(v)}"></div>`;
      }
    }
    if (m.window) h += `<div class="btnRow"><button id="pOpenWin">Open display window</button></div>`;
    h += `<div class="btnRow"><button id="pDup">Duplicate</button><button id="pDel">Delete</button></div>`;
    body.innerHTML = h;
    body.querySelectorAll('[data-p]').forEach(inp => {
      const ev = (inp.tagName === 'SELECT' || inp.type === 'checkbox' || inp.type === 'color') ? 'change' : 'change';
      inp.addEventListener(ev, () => setParam(b, inp.dataset.p, inp.type === 'checkbox' ? inp.checked : inp.value));
      if (inp.tagName === 'INPUT' && inp.type === 'text') inp.addEventListener('keydown', e => { if (e.key === 'Enter') inp.blur(); });
    });
    const li = body.querySelector('[data-label]');
    if (li) li.addEventListener('change', () => { pushUndo(); b.label = li.value.trim(); renderAll(); if (S.wins[b.id]) S.wins[b.id].title.textContent = b.label || m.label; });
    if ($('#pOpenWin')) $('#pOpenWin').onclick = () => openWindow(b);
    $('#pDup').onclick = duplicate; $('#pDel').onclick = deleteSel;
  } else if (S.sel.size > 1) {
    body.innerHTML = `<h3>${S.sel.size} blocks selected</h3><div class="btnRow"><button id="pDup">Duplicate</button><button id="pDel">Delete</button></div>`;
    $('#pDup').onclick = duplicate; $('#pDel').onclick = deleteSel;
  } else if (S.selWire !== null) {
    body.innerHTML = `<h3>Wire</h3><p class="ptype">Press Delete to remove it.</p><div class="btnRow"><button id="pDel">Delete wire</button></div>`;
    $('#pDel').onclick = deleteSel;
  } else {
    body.innerHTML = `<h3>${esc(S.d.name || 'Untitled')}</h3>
      <div class="field"><label>Diagram name</label><input type="text" id="dName" value="${esc(S.d.name || '')}"></div>
      <div class="field"><label>Description / lab instructions</label><textarea id="dDesc">${esc(S.d.description || '')}</textarea></div>
      <div class="sect">Getting started</div>
      <table>
        <tr><td>Add a block</td><td>drag from the left, or double-click the canvas</td></tr>
        <tr><td>Connect</td><td>drag from an output ▸ to an input</td></tr>
        <tr><td>Settings</td><td>click a block, edit here</td></tr>
        <tr><td>Pan / zoom</td><td>drag with middle button or <kbd>Space</kbd>, wheel to zoom, <kbd>F</kbd> to fit</td></tr>
        <tr><td>Select</td><td>drag a box; <kbd>Shift</kbd>-click to add</td></tr>
        <tr><td>Run / stop</td><td><kbd>Ctrl</kbd>+<kbd>Enter</kbd> / <kbd>Esc</kbd></td></tr>
      </table>
      <div class="sect">Modes</div>
      <p class="ptype"><b>Control</b>: one sample per step over USB (≈ 1–500 Hz). Use for LEDs, buttons, PWM, servos, sensors and feedback control.<br><br>
      <b>Stream</b>: the ESP32 samples on its own hardware timer, in blocks (up to 10 kHz). Use for oscilloscope, filters and FFT.</p>`;
    $('#dName').onchange = e => { pushUndo(); S.d.name = e.target.value; markDirty(); renderProps(); };
    $('#dDesc').onchange = e => { pushUndo(); S.d.description = e.target.value; markDirty(); };
  }
}
function setParam(b, name, value) {
  const m = meta(b);
  const before = JSON.stringify(ports(b));
  pushUndo();
  b.params = b.params || {}; b.params[name] = value;
  const after = JSON.stringify(ports(b));
  if (before !== after) {
    const p = ports(b);
    S.d.wires = S.d.wires.filter(w => !(w.to[0] === b.id && w.to[1] >= p.ins.length) && !(w.from[0] === b.id && w.from[1] >= p.outs.length));
  }
  renderAll();
  if (S.running) {
    const structuralParam = before !== after || !m.tunable || ['device', 'channel', 'line', 'n', 'pin', 'pins', 'echo', 'pull', 'edge'].includes(name);
    if (structuralParam) structural();
    else api('/api/param', { id: b.id, name, value });
  }
}

// ------------------------------------------------------------------ settings UI
function syncSettingsUI() {
  const s = S.d.settings;
  $('#setMode').value = s.mode || 'control';
  $('#setRate').value = s.rate || 100;
  $('#setFrame').value = s.frame || '';
  $('#setDur').value = s.duration || 0;
  $('#frameWrap').classList.toggle('hidden', (s.mode || 'control') !== 'stream');
}
['setMode', 'setRate', 'setFrame', 'setDur'].forEach(id => $('#' + id).addEventListener('change', () => {
  pushUndo();
  const s = S.d.settings, prevMode = s.mode;
  s.mode = $('#setMode').value;
  if (s.mode !== prevMode) $('#setRate').value = s.mode === 'stream' ? 10000 : 100;
  s.rate = +$('#setRate').value || (s.mode === 'stream' ? 10000 : 100);
  if (s.mode === 'control' && s.rate > 2000) { s.rate = 2000; }
  if (s.mode === 'stream' && s.rate > 200000) { s.rate = 200000; }
  s.frame = +$('#setFrame').value || 0;
  s.duration = +$('#setDur').value || 0;
  syncSettingsUI(); structural();
}));

// ------------------------------------------------------------------ run / stop / polling
async function run() {
  if (S.running) await api('/api/stop', {});
  S.errBlock = null; S.ui = {}; renderAll();
  for (const id in S.wins) S.wins[id].data = null;
  const r = await api('/api/run', S.d);
  if (!r.ok) {
    S.errBlock = r.block || null; renderAll();
    setStatus('Error', 'err');
    pollOnce();
    return;
  }
  S.running = true; S.structChanged = false; showBanner(null);
  $('#btnRun').disabled = false; $('#btnStop').disabled = false; $('#btnRun').textContent = '↻ Restart';
  // open windows for display blocks
  for (const b of S.d.blocks) if (meta(b).window && !(b.win && b.win.closed)) openWindow(b);
  renderProps();
  poll();
}
async function stop() {
  await api('/api/stop', {});
}
function setStatus(t, cls) { const s = $('#runStatus'); s.textContent = t; s.className = 'status ' + (cls || 'idle'); }
let pollTimer = null;
async function poll() {
  clearTimeout(pollTimer);
  try {
    const st = await api('/api/status?since=' + S.msgSeq);
    handleMsgs(st.msgs);
    if (st.running) {
      S.ui = st.ui || {};
      const sx = st.stats || {};
      setStatus(`t = ${fmt(sx.t, 1)} s · ${sx.mode === 'stream' ? fmt(sx.rate / 1000, 1) + ' kS/s' : fmt(sx.rate, 0) + ' Hz'} · load ${fmt(sx.load, 0)}%`, 'running');
      for (const b of S.d.blocks) if (S.ui[b.id]) updateFace(b, S.ui[b.id]);
      for (const id in S.wins) if (S.ui[id]) S.wins[id].data = S.ui[id];
      drawWindows();
      pollTimer = setTimeout(poll, 50);
    } else {
      onStopped();
    }
  } catch (e) {
    setStatus('Server not reachable', 'err');
    pollTimer = setTimeout(poll, 1000);
  }
}
async function pollOnce() { const st = await api('/api/status?since=' + S.msgSeq); handleMsgs(st.msgs); }
function onStopped() {
  const wasRunning = S.running;
  S.running = false;
  $('#btnStop').disabled = true; $('#btnRun').textContent = '▶ Run';
  if (!$('#runStatus').classList.contains('err')) setStatus(wasRunning ? 'Stopped' : 'Ready');
  showBanner(null); clearFaces(); renderProps();
}
function handleMsgs(msgs) {
  if (!msgs || !msgs.length) return;
  const log = $('#log');
  for (const m of msgs) {
    S.msgSeq = Math.max(S.msgSeq, m.seq);
    const d = document.createElement('div'); d.className = m.level;
    d.innerHTML = `<span class="t">${m.time}</span>${esc(m.text)}`;
    if (m.block) {
      d.title = 'Click to show the block';
      d.onclick = () => { S.sel.clear(); S.sel.add(m.block); S.errBlock = m.block; renderAll(); renderProps(); };
    }
    if (m.level === 'error') { setStatus('Error', 'err'); if (m.block) { S.errBlock = m.block; renderAll(); } }
    log.appendChild(d);
  }
  log.scrollTop = log.scrollHeight;
}
$('#btnRun').onclick = run;
$('#btnStop').onclick = stop;
$('#btnClearLog').onclick = () => { $('#log').innerHTML = ''; };
$('#btnLogs').onclick = () => api('/api/open-folder', { which: 'logs' });

// ------------------------------------------------------------------ display windows
function openWindow(b) {
  if (S.wins[b.id]) { S.wins[b.id].el.style.zIndex = 11 + Object.keys(S.wins).length; return; }
  const m = meta(b), wrap = $('#windows'), r = $('#canvasWrap').getBoundingClientRect();
  const n = Object.keys(S.wins).length;
  const ww = Math.min(420, Math.max(300, r.width * 0.36)), wh = 250;
  const perCol = Math.max(1, Math.floor((r.height - 10) / (wh + 8)));
  const col = Math.floor(n / perCol), row = n % perCol;
  const pos = b.win && b.win.w ? b.win : { x: Math.max(10, r.width - (ww + 10) * (col + 1)), y: 8 + row * (wh + 8), w: ww, h: wh };
  const w = document.createElement('div'); w.className = 'win';
  Object.assign(w.style, { left: pos.x + 'px', top: pos.y + 'px', width: pos.w + 'px', height: pos.h + 'px' });
  w.innerHTML = `<div class="wh"><span class="tt"></span><span class="winfo"></span>
     ${m.window === 'scope' ? '<button data-a="auto" title="Autoscale Y">Auto Y</button>' : ''}
     <button data-a="pause" title="Freeze the display">Pause</button>
     <button data-a="png" title="Save the plot as a PNG image">PNG</button>
     <button data-a="close" title="Close">✕</button></div>
     <div class="wb"><canvas></canvas></div>`;
  wrap.appendChild(w);
  const W = { el: w, b, kind: m.window, canvas: $('canvas', w), info: $('.winfo', w), title: $('.tt', w), data: S.ui[b.id] || null, paused: false, yr: null, autoY: true };
  W.title.textContent = b.label || m.label;
  S.wins[b.id] = W;
  b.win = Object.assign(b.win || {}, { closed: false });
  // drag
  const head = $('.wh', w);
  head.addEventListener('pointerdown', e => {
    if (e.target.tagName === 'BUTTON') return;
    const sx = e.clientX, sy = e.clientY, ox = w.offsetLeft, oy = w.offsetTop;
    head.setPointerCapture(e.pointerId);
    const mv = ev => { w.style.left = (ox + ev.clientX - sx) + 'px'; w.style.top = Math.max(0, oy + ev.clientY - sy) + 'px'; };
    const up = () => { head.removeEventListener('pointermove', mv); head.removeEventListener('pointerup', up); saveWinPos(W); };
    head.addEventListener('pointermove', mv); head.addEventListener('pointerup', up);
  });
  w.addEventListener('pointerdown', () => { w.style.zIndex = 12 + Math.floor(performance.now() / 1000) % 1000; });
  head.querySelectorAll('button').forEach(bt => bt.onclick = () => {
    const a = bt.dataset.a;
    if (a === 'close') { b.win.closed = true; closeWindow(b.id); markDirty(); }
    else if (a === 'pause') { W.paused = !W.paused; bt.classList.toggle('on', W.paused); bt.textContent = W.paused ? 'Resume' : 'Pause'; }
    else if (a === 'auto') { W.yr = null; }
    else if (a === 'png') { const link = document.createElement('a'); link.download = (b.label || m.label).replace(/[^\w\- ]/g, '') + '.png'; link.href = W.canvas.toDataURL('image/png'); link.click(); }
  });
  new ResizeObserver(() => { drawWindow(W, true); }).observe(w);
  w.addEventListener('mouseup', () => saveWinPos(W));
  drawWindow(W, true);
}
function saveWinPos(W) {
  const w = W.el;
  W.b.win = { x: w.offsetLeft, y: w.offsetTop, w: w.offsetWidth, h: w.offsetHeight, closed: false };
}
function closeWindow(id) { const W = S.wins[id]; if (!W) return; W.el.remove(); delete S.wins[id]; }
function closeAllWindows() { Object.keys(S.wins).forEach(closeWindow); }
function drawWindows() { for (const id in S.wins) { try { drawWindow(S.wins[id]); } catch (e) { console.warn(e); } } }

function niceTicks(lo, hi, n) {
  const span = hi - lo || 1, raw = span / n, mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map(s => s * mag).find(s => span / s <= n) || 10 * mag;
  const t = []; for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) t.push(+v.toPrecision(12));
  return t;
}
function tickLabel(v) { const a = Math.abs(v); if (a >= 10000 || (a < 0.001 && a > 0)) return v.toExponential(1); return String(+v.toPrecision(4)); }

function drawWindow(W, force) {
  if (W.paused && !force) return;
  const c = W.canvas, dpr = window.devicePixelRatio || 1;
  const cw = c.clientWidth, ch = c.clientHeight; if (!cw || !ch) return;
  if (c.width !== Math.round(cw * dpr) || c.height !== Math.round(ch * dpr)) { c.width = Math.round(cw * dpr); c.height = Math.round(ch * dpr); }
  const g = c.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.fillStyle = '#0b1220'; g.fillRect(0, 0, cw, ch);
  const L = 52, R = 12, T = 10, B = 30, pw = cw - L - R, ph = ch - T - B;
  let d = W.data;
  const okData = d && ((W.kind === 'scope' && d.y) || (W.kind === 'xy' && d.x) || (W.kind === 'spectrum' && d.f));
  if (!okData) d = null;
  let xr, yr, series = [], xlabel = '', ylabel = '', info = '', pointsMode = false;
  if (!d) {
    g.fillStyle = '#64748b'; g.font = '13px Segoe UI, sans-serif'; g.textAlign = 'center';
    g.fillText(S.running ? 'waiting for data…' : 'Press ▶ Run to see data', cw / 2, ch / 2); W.info.textContent = ''; return;
  }
  if (W.kind === 'scope') {
    const n = d.y[0] ? d.y[0].length : 0;
    const xs = Array.from({ length: n }, (_, i) => d.t0 + i * d.dt);
    xr = d.triggered ? [0, d.span] : (xs[n - 1] < d.span ? [0, d.span] : [xs[n - 1] - d.span, xs[n - 1]]);
    if (!d.triggered && xs.length && !isFinite(xr[0])) xr = [0, d.span];
    series = d.y.map((y, i) => ({ x: xs, y, color: TRACE[i % 4], name: d.names[i] }));
    xlabel = d.triggered ? 'time after trigger (s)' : 'time (s)';
    if (!d.auto) yr = [d.ymin, d.ymax];
    info = d.trigmode !== 'off (roll)' ? (d.triggered ? 'TRIG\'D' : 'AUTO') : '';
  } else if (W.kind === 'xy') {
    series = [{ x: d.x, y: d.y, color: TRACE[1], name: '' }];
    xlabel = d.xlabel; ylabel = d.ylabel; pointsMode = !d.lines;
    if (!d.auto) { xr = [d.xmin, d.xmax]; yr = [d.ymin, d.ymax]; }
  } else if (W.kind === 'spectrum') {
    series = [{ x: d.f, y: d.y, color: TRACE[2], name: '' }];
    xlabel = 'frequency (Hz)'; ylabel = d.scale === 'dB' ? 'magnitude (dBV)' : 'amplitude (V)';
    xr = [0, d.f[d.f.length - 1] || 1];
    info = `peak ${fmt(d.peak_f, 1)} Hz · ${fmt(d.peak_a, 3)} V`;
  }
  // ranges
  const allX = [], allY = [];
  let xmn = Infinity, xmx = -Infinity, ymn = Infinity, ymx = -Infinity;
  for (const s of series) { for (let i = 0; i < s.y.length; i++) { const yv = s.y[i]; if (yv < ymn) ymn = yv; if (yv > ymx) ymx = yv; const xv = s.x[i]; if (xv < xmn) xmn = xv; if (xv > xmx) xmx = xv; } }
  if (!xr) { if (!isFinite(xmn)) { xmn = 0; xmx = 1; } const p = (xmx - xmn) * 0.05 || 0.5; xr = [xmn - p, xmx + p]; }
  if (!yr) {
    if (!isFinite(ymn)) { ymn = -1; ymx = 1; }
    let p = (ymx - ymn) * 0.1; if (p < 1e-6) p = Math.max(Math.abs(ymx) * 0.1, 0.05);
    let lo = ymn - p, hi = ymx + p;
    if (W.kind === 'spectrum' && d.scale === 'dB') { hi = ymx + 6; lo = Math.max(ymn, hi - 120); }
    if (W.yr) { // expand instantly, shrink slowly (stable display)
      lo = Math.min(lo, W.yr[0] + (lo - W.yr[0]) * 0.08); hi = Math.max(hi, W.yr[1] + (hi - W.yr[1]) * 0.08);
      if (lo > W.yr[0]) lo = W.yr[0] + (lo - W.yr[0]) * 0.08;
      if (hi < W.yr[1]) hi = W.yr[1] + (hi - W.yr[1]) * 0.08;
    }
    yr = [lo, hi]; W.yr = yr;
  }
  if (xr[1] - xr[0] <= 0) xr = [xr[0] - 0.5, xr[0] + 0.5];
  if (yr[1] - yr[0] <= 0) yr = [yr[0] - 0.5, yr[0] + 0.5];
  const X = v => L + (v - xr[0]) / (xr[1] - xr[0]) * pw, Y = v => T + ph - (v - yr[0]) / (yr[1] - yr[0]) * ph;
  // grid
  g.strokeStyle = '#1e293b'; g.lineWidth = 1; g.fillStyle = '#94a3b8'; g.font = '11px Consolas, monospace';
  g.textAlign = 'right'; g.textBaseline = 'middle';
  for (const v of niceTicks(yr[0], yr[1], Math.max(3, Math.floor(ph / 40)))) { const y = Math.round(Y(v)) + 0.5; g.beginPath(); g.moveTo(L, y); g.lineTo(L + pw, y); g.stroke(); g.fillText(tickLabel(v), L - 5, y); }
  g.textAlign = 'center'; g.textBaseline = 'top';
  for (const v of niceTicks(xr[0], xr[1], Math.max(3, Math.floor(pw / 80)))) { const x = Math.round(X(v)) + 0.5; g.beginPath(); g.moveTo(x, T); g.lineTo(x, T + ph); g.stroke(); g.fillText(tickLabel(v), x, T + ph + 4); }
  g.strokeStyle = '#334155'; g.strokeRect(L + 0.5, T + 0.5, pw, ph);
  if (yr[0] < 0 && yr[1] > 0) { g.strokeStyle = '#475569'; g.beginPath(); g.moveTo(L, Y(0)); g.lineTo(L + pw, Y(0)); g.stroke(); }
  g.fillStyle = '#64748b'; g.fillText(xlabel, L + pw / 2, T + ph + 17);
  if (ylabel) { g.save(); g.translate(11, T + ph / 2); g.rotate(-Math.PI / 2); g.textBaseline = 'middle'; g.fillText(ylabel, 0, 0); g.restore(); }
  // traces
  g.save(); g.beginPath(); g.rect(L, T, pw, ph); g.clip();
  for (const s of series) {
    g.strokeStyle = s.color; g.fillStyle = s.color; g.lineWidth = 1.5;
    if (pointsMode) { for (let i = 0; i < s.y.length; i++) g.fillRect(X(s.x[i]) - 1, Y(s.y[i]) - 1, 2.2, 2.2); }
    else { g.beginPath(); for (let i = 0; i < s.y.length; i++) { const x = X(s.x[i]), y = Y(s.y[i]); i ? g.lineTo(x, y) : g.moveTo(x, y); } g.stroke(); }
  }
  if (W.kind === 'scope' && d.trigmode !== 'off (roll)' && !d.auto === false) { /* trigger marker drawn below */ }
  g.restore();
  // legend
  if (series.length > 1 || (series[0] && series[0].name && W.kind === 'scope')) {
    g.font = '12px Segoe UI, sans-serif'; g.textAlign = 'left'; g.textBaseline = 'middle';
    let x = L + 8;
    for (const s of series) { g.fillStyle = s.color; g.fillRect(x, T + 10, 12, 3); g.fillStyle = '#e2e8f0'; g.fillText(s.name, x + 16, T + 11); x += 26 + g.measureText(s.name).width; }
  }
  // scope readout: latest value of each channel
  if (W.kind === 'scope') {
    info = (info ? info + '  ' : '') + series.map(s => `${s.name}: ${fmt(s.y[s.y.length - 1], 3)}`).join('  ');
  }
  W.info.textContent = info;
}

// ------------------------------------------------------------------ files
async function loadDiagram(d, file) {
  if (S.running) await stop();
  closeAllWindows();
  S.d = Object.assign(newDiagram(), d);
  S.d.settings = Object.assign(newDiagram().settings, d.settings || {});
  S.file = file || null; S.sel.clear(); S.selWire = null; S.undo = []; S.redo = []; S.errBlock = null; S.ui = {};
  S.dirty = false;
  syncSettingsUI(); renderAll(); renderProps(); fit();
  document.title = (S.d.name || 'Untitled') + ' • ESP32 Studio';
  for (const b of S.d.blocks) if (meta(b).window && b.win && b.win.w && !b.win.closed) openWindow(b);
}
async function save(saveAs) {
  let name = S.file;
  if (!name || saveAs) {
    name = prompt('Save diagram as (saved in the ESP32Studio "projects" folder):', S.d.name || 'my diagram');
    if (!name) return;
    if (!S.d.name || S.d.name === 'Untitled') S.d.name = name;
  }
  for (const id in S.wins) saveWinPos(S.wins[id]);
  const r = await api('/api/projects/' + encodeURIComponent(name.replace(/\.json$/i, '')), S.d);
  if (r.ok) { S.file = r.file.replace(/\.json$/i, ''); S.dirty = false; logLocal(`Saved to projects/${r.file}`); renderProps(); }
  else logLocal('Save failed: ' + (r.error || ''), 'error');
}
function logLocal(text, level = 'info') {
  handleMsgs([{ seq: S.msgSeq, text, level, time: new Date().toTimeString().slice(0, 8) }]);
}
function download() {
  for (const id in S.wins) saveWinPos(S.wins[id]);
  const blob = new Blob([JSON.stringify(S.d, null, 1)], { type: 'application/json' });
  const a = document.createElement('a'); a.href = URL.createObjectURL(blob);
  a.download = (S.d.name || 'diagram').replace(/[^\w\- ]/g, '') + '.json'; a.click();
}
$('#fileInput').addEventListener('change', async e => {
  const f = e.target.files[0]; if (!f) return;
  try { loadDiagram(JSON.parse(await f.text())); } catch (err) { alert('Not a valid ESP32 Studio diagram: ' + err.message); }
  e.target.value = '';
});
async function openDialog() {
  const [ex, pr] = await Promise.all([api('/api/examples'), api('/api/projects')]);
  const card = (it, kind) => `<div class="openCard" data-k="${kind}" data-f="${esc(it.file)}"><span class="tag">${esc(it.mode || '')}</span><b>${esc(it.name)}</b><small>${esc((it.description || '').slice(0, 170))}</small></div>`;
  let h = `<h4 style="margin-top:0">Examples</h4><div class="openGrid">${ex.map(i => card(i, 'examples')).join('')}</div>`;
  h += `<h4>My projects</h4>` + (pr.length ? `<div class="openGrid">${pr.map(i => card(i, 'projects')).join('')}</div>` : '<p class="ptype" style="color:#64748b">No saved projects yet. Use Save to store diagrams here.</p>');
  h += `<div class="btnRow" style="margin-top:14px"><button id="mImport">Import a .json file…</button><button id="mFolder">Open projects folder</button></div>`;
  showModal('Open diagram', h);
  $('#modalBody').querySelectorAll('.openCard').forEach(c => c.onclick = async () => {
    const d = await api(`/api/${c.dataset.k}/${encodeURIComponent(c.dataset.f)}`);
    closeModal(); loadDiagram(typeof d === 'string' ? JSON.parse(d) : d, c.dataset.k === 'projects' ? c.dataset.f.replace(/\.json$/i, '') : null);
  });
  $('#mImport').onclick = () => { closeModal(); $('#fileInput').click(); };
  $('#mFolder').onclick = () => api('/api/open-folder', { which: 'projects' });
}
function showModal(title, html) { $('#modalTitle').textContent = title; $('#modalBody').innerHTML = html; $('#modal').classList.remove('hidden'); }
function closeModal() { $('#modal').classList.add('hidden'); }
$('#modalClose').onclick = closeModal;
$('#modal').addEventListener('pointerdown', e => { if (e.target.id === 'modal') closeModal(); });
$('#btnNew').onclick = () => { if (S.d.blocks.length && !confirm('Start a new empty diagram? Unsaved changes will be lost.')) return; loadDiagram(newDiagram()); };
$('#btnOpen').onclick = openDialog;
$('#emptyOpen').onclick = openDialog;
$('#btnSave').onclick = () => save();
$('#btnMore').onclick = e => {
  const r = e.target.getBoundingClientRect();
  showMenu(r.left, r.bottom + 4, [['Save as…', () => save(true)], ['Download diagram file (.json)', download], ['Import diagram file…', () => $('#fileInput').click()], '-',
    ['Open projects folder', () => api('/api/open-folder', { which: 'projects' })], ['Open logs folder (CSV)', () => api('/api/open-folder', { which: 'logs' })]]);
};
$('#btnUndo').onclick = undo; $('#btnRedo').onclick = redo; $('#btnFit').onclick = fit;

// ------------------------------------------------------------------ devices & help
async function refreshDevices(search) {
  const r = await api('/api/devices' + (search ? '?refresh=1' : ''));
  S.devices = r.devices || []; S.devInfo = r.info || {}; S.defaultDev = r.default;
  const real = S.devices.filter(d => !d.builtin_sim);
  const chip = $('#devChip');
  if (real.length) { chip.className = 'chip ok'; chip.textContent = '● ' + real.map(d => d.name).join(', '); }
  else { chip.className = 'chip sim'; chip.textContent = '● SIM-ESP32 (simulated)'; }
  chip.title = S.devices.map(d => `${d.name}: ${d.product}`).join('\n') + '\n\nClick to manage boards.';
  renderAll(); renderProps();
}
function boardsDialog() {
  const real = S.devices.filter(d => !d.builtin_sim);
  const rows = real.map(d => `<tr><td><b>${esc(d.name)}</b></td><td>${esc(d.product)}${d.busy ? ' <i>(in use)</i>' : ''}<br><span style="color:#64748b">MAC ${esc(d.serial)}</span></td>
    <td><button data-port="${esc(d.port)}" data-name="${esc(d.label || '')}" class="renameBtn">Rename…</button></td></tr>`).join('');
  const others = (S.devInfo.other_ports || []).map(o => `<li>${esc(o)}</li>`).join('');
  showModal('ESP32 boards', `
<p>${real.length ? 'Boards running the ESP32 Studio firmware:' : '<b>No ESP32 board found.</b> Diagrams run on the simulated board <b>SIM-ESP32</b>.'}</p>
${real.length ? `<table>${rows}</table>` : ''}
${others ? `<p style="margin-top:10px">Other serial ports:</p><ul>${others}</ul>` : ''}
<p style="color:#64748b">A new board needs the ESP32 Studio firmware once: open <b>firmware/ESP32Studio/ESP32Studio.ino</b> in the Arduino IDE and upload it (see Help).
Close the Arduino Serial Monitor before searching. Give each board a name (e.g. <i>Bench3</i>) so diagrams find it on any PC.</p>
<p><button id="btnSearch">🔍 Search again</button> <span id="searchMsg"></span></p>`);
  $('#btnSearch').onclick = async () => {
    $('#searchMsg').textContent = 'Searching (a few seconds)…';
    await refreshDevices(true); boardsDialog();
    logLocal('Boards: ' + S.devices.map(d => `${d.name} (${d.product})`).join(', '));
  };
  document.querySelectorAll('.renameBtn').forEach(btn => btn.onclick = async () => {
    const nm = prompt('Name for this board (letters, digits, - and _; stored on the board):', btn.dataset.name || '');
    if (nm === null) return;
    const r = await api('/api/rename', { port: btn.dataset.port, name: nm });
    if (!r.ok) alert('Rename failed: ' + (r.error || '?'));
    await refreshDevices(); boardsDialog();
  });
}
$('#devChip').onclick = boardsDialog;
$('#btnHelp').onclick = () => showModal('ESP32 Studio — help', `
<p>ESP32 Studio is a visual programming environment for ESP32 boards. Build a block diagram, press <b>▶ Run</b>, and it executes live on the ESP32 over USB (or on the built-in simulated board <b>SIM-ESP32</b>). The PC runs the diagram; the board does the I/O.</p>
<h4>Editing</h4>
<table><tr><td>Add block</td><td>drag from the palette · double-click empty canvas to search · right-click canvas</td></tr>
<tr><td>Wire</td><td>drag from an output ▸ to an input (or drop on a block). Drag from an output again to branch.</td></tr>
<tr><td>Edit settings</td><td>select a block, edit on the right. Many settings (gains, frequency, PID) work live while running.</td></tr>
<tr><td>Delete</td><td><kbd>Del</kbd> · Undo <kbd>Ctrl Z</kbd> · Redo <kbd>Ctrl Y</kbd> · Copy/paste <kbd>Ctrl C/V</kbd> · Duplicate <kbd>Ctrl D</kbd></td></tr>
<tr><td>Navigate</td><td>wheel = zoom · middle-drag / <kbd>Space</kbd>+drag = pan · <kbd>F</kbd> = fit</td></tr>
<tr><td>Run / Stop</td><td><kbd>Ctrl Enter</kbd> / <kbd>Esc</kbd></td></tr></table>
<h4>Modes</h4>
<p><b>Control</b> runs the diagram one sample at a time (up to ≈500 Hz over USB). Use it for LEDs, buttons, PWM, servos, sensors and feedback control. Feedback loops in the diagram need an Integrator, Unit Delay or Transfer Function.<br>
<b>Stream</b>: the ESP32 samples its analog and digital inputs (and plays DAC outputs) on its own hardware timer; the diagram processes a frame of samples at a time — for oscilloscope, filters and FFT. Up to 10 kHz; keep (analog inputs × rate) ≤ 16 000 samples/s, e.g. 1 input at 10 kHz or 2 inputs at 8 kHz. Other blocks (PWM, servo, touch…) update once per frame.</p>
<h4>ESP32 DevKit pins (original ESP32)</h4>
<table><tr><th>Use</th><th>Pins</th><th>Notes</th></tr>
<tr><td>Analog in (ADC)</td><td>GPIO32–39 (also 0, 2, 4, 12–15, 25–27)</td><td>0 – 3.1 V, never above 3.3 V. GPIO34–39 are input-only.</td></tr>
<tr><td>Analog out (DAC)</td><td>GPIO25, GPIO26</td><td>0 – 3.3 V, 8-bit. ESP32-S2: GPIO17, 18. Others: PWM + RC filter</td></tr>
<tr><td>Digital / PWM / servo</td><td>GPIO2, 4, 5, 12–19, 21–23, 25–27, 32, 33</td><td>3.3 V logic, ≤ 20 mA. GPIO2 = on-board LED</td></tr>
<tr><td>Touch</td><td>GPIO4, 0, 2, 15, 13, 12, 14, 27, 33, 32</td><td>touch a wire or foil</td></tr>
<tr><td>Avoid</td><td>GPIO1, 3 (USB serial), 6–11 (flash)</td><td>GPIO0, 2, 5, 12, 15 affect booting — don't pull them at power-up</td></tr></table>
<p style="color:#64748b">ESP32-S3: ADC GPIO1–20, touch GPIO1–14, RGB LED GPIO48 (or 38), no DAC. ESP32-C3: ADC GPIO0–4, RGB LED GPIO8, no DAC/touch. The app checks every pin against the connected chip and tells you if one can't be used.</p>
<h4>Simulated board (SIM-ESP32)</h4>
<p>When no ESP32 is connected, diagrams run on SIM-ESP32, wired like this: <b>DAC GPIO25 → GPIO34</b> (without the DAC, GPIO34 reads a potentiometer turned slowly back and forth), <b>DAC GPIO26 → RC (10 kΩ + 10 µF, τ = 100 ms) → GPIO35</b>, <b>PWM GPIO23 → RC → GPIO32</b>, jumpers <b>GPIO16 → GPIO17</b> and <b>GPIO18 → GPIO19</b>. Touch pads are “touched” for 1 s every 5 s, an HC-SR04 sees a target moving 10–50 cm, GPIO0 (BOOT) reads 1.</p>
<h4>Files</h4>
<p>Diagrams are saved in the <b>projects</b> folder; CSV recordings go to the <b>logs</b> folder (both inside the ESP32Studio folder).</p>`);

// ------------------------------------------------------------------ boot
(async function boot() {
  applyView();
  S.lib = await api('/api/blocks');
  buildPalette();
  await refreshDevices().catch(() => { });
  try { localStorage.removeItem('esp32studio.autosave'); } catch (e) { /* ignore */ }
  await loadDiagram(newDiagram());  // always start with a fresh, empty diagram
  // pick up a run that is still going (e.g. after reloading the page)
  const st = await api('/api/status?since=0');
  handleMsgs((st.msgs || []).slice(-30));
  if (st.running) { S.running = true; $('#btnStop').disabled = false; $('#btnRun').textContent = '↻ Restart'; poll(); }
  window.addEventListener('resize', () => drawWindows());
  // warn before closing/reloading with unsaved changes
  window.addEventListener('beforeunload', ev => { if (S.dirty && S.d.blocks.length) { ev.preventDefault(); ev.returnValue = ''; } });
})();
