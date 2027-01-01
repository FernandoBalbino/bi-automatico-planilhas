'use strict';
/* Prisma — frontend sem framework. Só fala com a API. */

// ------------------------------------------------------------------ utilidades
const $ = (s, el = document) => el.querySelector(s);
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'style') el.style.cssText = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const k of kids.flat()) {
    if (k == null || k === false) continue;
    el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
  return el;
}
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const palette = () => Array.from({ length: 14 }, (_, i) => css(`--s${i + 1}`)).filter(Boolean);   // --s9+ só existem na demonstração
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)');

const nf0 = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 0 });
const nf2 = new Intl.NumberFormat('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const nf1 = new Intl.NumberFormat('pt-BR', { minimumFractionDigits: 1, maximumFractionDigits: 1 });

function fmt(v, kind) {           // compacto (eixos, cards, rótulos)
  if (v == null || Number.isNaN(v)) return '—';
  v = Number(v);
  if (kind === 'percent') return nf1.format(v * 100) + '%';
  const a = Math.abs(v);
  let s;
  if (a >= 1e9) s = nf1.format(v / 1e9) + ' bi';
  else if (a >= 1e6) s = nf1.format(v / 1e6) + ' mi';
  else if (a >= 1e4) s = nf1.format(v / 1e3) + ' mil';
  else if (kind === 'int' || (Number.isInteger(v) && kind !== 'currency')) s = nf0.format(v);
  else s = nf2.format(v);
  return kind === 'currency' ? 'R$ ' + s : s;
}
function fmtFull(v, kind) {       // completo (tooltips, tabelas)
  if (v == null || Number.isNaN(v)) return '—';
  v = Number(v);
  if (kind === 'percent') return nf1.format(v * 100) + '%';
  if (kind === 'int') return nf0.format(v);
  const s = Number.isInteger(v) && kind !== 'currency' ? nf0.format(v) : nf2.format(v);
  return kind === 'currency' ? 'R$ ' + s : s;
}

async function api(path, opts = {}) {
  const o = { ...opts };
  if (o.json !== undefined) {
    o.method = o.method || 'POST';
    o.headers = { 'Content-Type': 'application/json' };
    o.body = JSON.stringify(o.json);
    delete o.json;
  }
  const r = await fetch(path, o);
  if (!r.ok) {
    let msg = `Erro ${r.status}`;
    try { const j = await r.json(); msg = j.detail || msg; } catch (_) { /* ignore */ }
    throw new Error(msg);
  }
  const ct = r.headers.get('content-type') || '';
  return ct.includes('json') ? r.json() : r;
}

// ------------------------------------------------------------------ estado
const state = {
  id: null, spec: null, tab: 'relatorio',
  period: { from: '', to: '' },
  dims: new Map(),            // chave "t.c" -> {ref, label, values:Set}
  charts: new Map(),          // id visual -> {chart, v}
  colorMaps: new Map(),       // id visual -> {categoria: cor} (cor segue a entidade)
  seq: 0,
  detail: { search: '', page: 0 },
  dataTab: { table: null, search: '', page: 0 },
  showMore: false,
};
const app = $('#app');
const ro = new ResizeObserver(entries => entries.forEach(e => echarts.getInstanceByDom(e.target)?.resize()));

function filtersPayload() {
  const dims = [];
  for (const f of state.dims.values()) if (f.values.size) dims.push({ ref: f.ref, values: [...f.values] });
  const p = state.period;
  return { period: (p.from || p.to) ? { from: p.from || null, to: p.to || null } : null, dims };
}
const refKey = r => `${r.table}.${r.col}`;

function toggleFilter(ref, label, value) {
  const k = refKey(ref);
  if (!state.dims.has(k)) state.dims.set(k, { ref, label, values: new Set() });
  const f = state.dims.get(k);
  if (f.values.has(value)) f.values.delete(value); else f.values.add(value);
  refresh();
}
const onDemo = () => state.tab === 'demonstracao';
const refresh = () => (onDemo() ? refreshDemo : refreshReport)();

// ------------------------------------------------------------------ roteamento
window.addEventListener('hashchange', route);
document.addEventListener('click', e => {
  document.querySelectorAll('.slicer.open').forEach(s => { if (!s.contains(e.target)) s.classList.remove('open'); });
});

let lastPage = null;
function route() {
  destroyFx();
  document.documentElement.classList.remove('leaving');
  const page = location.hash.replace(/^(#\/d\/[a-f0-9]+).*/, '$1');
  if (page !== lastPage) { lastPage = page; window.scrollTo(0, 0); }
  const m = location.hash.match(/^#\/d\/([a-f0-9]+)(?:\/(\w+))?/);
  disposeCharts();
  if (/^#\/exemplo/.test(location.hash)) return viewPreview();
  if (!m) return viewLanding();
  viewDataset(m[1], m[2] || 'relatorio');
}

// soltar arquivo em qualquer lugar da página abre a análise
function initGlobalUi() {
  const overlay = $('#dropOverlay');
  overlay.querySelector('.drop-overlay-icon').append(iconEl('cloud-upload'));
  let depth = 0;
  const hasFiles = e => [...(e.dataTransfer?.types || [])].includes('Files');
  window.addEventListener('dragenter', e => { if (!hasFiles(e)) return; e.preventDefault(); depth++; overlay.classList.add('on'); });
  window.addEventListener('dragover', e => { if (!hasFiles(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; });
  window.addEventListener('dragleave', e => { if (!hasFiles(e)) return; depth = Math.max(0, depth - 1); if (!depth) overlay.classList.remove('on'); });
  window.addEventListener('drop', e => {
    if (!hasFiles(e)) return;
    e.preventDefault(); depth = 0; overlay.classList.remove('on');
    startUpload(e.dataTransfer.files);
  });
  const input = $('#globalFile');
  input.addEventListener('change', () => { const f = [...input.files]; input.value = ''; startUpload(f); });
  $('#newBtn').addEventListener('click', pickFiles);
  document.querySelectorAll('#siteNav [data-goto]').forEach(b => b.addEventListener('click', () => scrollToEl(document.getElementById(b.dataset.goto), -10)));
  const bar = $('#topbar');
  const onScroll = () => bar.classList.toggle('scrolled', window.scrollY > 8);
  window.addEventListener('scroll', onScroll, { passive: true });
  onScroll();
}

function disposeCharts() {
  for (const { chart } of state.charts.values()) { try { ro.unobserve(chart.getDom()); chart.dispose(); } catch (_) { /* ok */ } }
  state.charts.clear();
}

function setHeader(file, tab) {
  const view = document.documentElement.dataset.view;
  $('#filename').replaceChildren(...(file ? [iconEl('file-spreadsheet'), h('span', {}, file)] : []));
  $('#filename').title = file || '';
  $('#tabs').hidden = !file;
  $('#siteNav').hidden = !!file || view === 'preview';
  $('#exampleBtn').hidden = !!file || view === 'preview';
  $('#newBtn').replaceChildren(iconEl(file ? 'plus' : 'cloud-upload'), h('span', {}, file ? 'Nova planilha' : 'Soltar planilha'));
  document.querySelectorAll('#tabs a').forEach(a => {
    a.classList.toggle('active', a.dataset.tab === tab);
    a.href = `#/d/${state.id}/${a.dataset.tab}`;
  });
}

// ------------------------------------------------------------------ escolha de abas
// Excel com várias abas (o Google Sheets baixa todas): o usuário escolhe quais viram o dashboard
function sheetPicker(el, choices, onPick, onCancel) {
  const boxes = choices.map(c => {
    const cb = h('input', { type: 'checkbox' });
    cb.checked = c.default;
    cb._c = c;
    return cb;
  });
  const go = h('button', { class: 'btn btn-primary', type: 'button' }, 'Gerar dashboard');
  const sync = () => {
    const n = boxes.filter(b => b.checked).length;
    go.disabled = !n;
    go.textContent = n > 1 ? `Gerar dashboard com ${n} abas` : 'Gerar dashboard';
  };
  boxes.forEach(b => b.addEventListener('change', sync));
  go.addEventListener('click', () => onPick(boxes.filter(b => b.checked).map(b => ({ file: b._c.file, sheet: b._c.sheet }))));
  const files = new Set(choices.map(c => c.file_name));
  const n = choices.filter(c => c.sheet).length;
  el.replaceChildren(h('section', { class: 'sheet-picker', 'aria-labelledby': 'pickTitle' },
    h('h2', { id: 'pickTitle' }, `${files.size > 1 ? 'Os arquivos têm' : 'Este arquivo tem'} ${n} abas com dados. Qual vai para o dashboard?`),
    h('p', { class: 'small' }, 'Marque mais de uma só se as abas se completam (ex.: vendas + cadastro de produtos): o motor relaciona as tabelas entre si.'),
    h('div', { class: 'sheet-list', 'data-lenis-prevent': '' }, choices.map((c, i) => h('label', { class: 'sheet-opt' }, boxes[i],
      h('span', { class: 'sheet-body' },
        h('strong', {}, c.label),
        h('span', { class: 'meta' }, [c.rows != null ? `${nf0.format(c.rows)} linhas · ${c.cols} colunas` : 'arquivo CSV',
          files.size > 1 ? c.file_name : null, c.hidden ? 'aba oculta' : null].filter(Boolean).join(' · ')),
        c.columns.length ? h('span', { class: 'cols' }, c.columns.join(' · ')) : null)))),
    h('div', { class: 'sheet-actions' }, go,
      h('button', { class: 'btn btn-ghost', type: 'button', onclick: () => (onCancel ? onCancel() : el.replaceChildren()) }, 'Cancelar'))));
  sync();
  if (!onCancel) scrollToEl(el, -120);
  go.focus({ preventScroll: true });
}

function resetFilters() {
  state.period = { from: '', to: '' };
  state.dims = new Map();
  state.colorMaps = new Map();
  state.detail = { search: '', page: 0 };
  state.dataTab = { table: null, search: '', page: 0 };
  state.showMore = false;
  state.visColors = new Map();
}

// ------------------------------------------------------------------ dataset
async function viewDataset(id, tab) {
  if (state.id !== id) { resetFilters(); state.id = id; state.spec = null; }
  state.tab = tab;
  document.documentElement.dataset.view = tab === 'demonstracao' ? 'demo' : 'app';
  try {
    if (!state.spec) state.spec = await api(`/api/d/${id}/spec`);
  } catch (e) {
    app.replaceChildren(h('div', { class: 'empty' }, e.message, ' ', h('a', { href: '#/' }, 'Voltar')));
    return;
  }
  setHeader(state.spec.file_name, tab);
  document.title = `${state.spec.file_name} · ${BRAND}`;
  if (tab === 'modelo') return viewModel();
  if (tab === 'qualidade') return viewQuality();
  if (tab === 'dados') return viewData();
  if (tab === 'demonstracao') return viewDemo();
  return viewReport();
}

// ------------------------------------------------------------------ relatório
function viewReport(container = app, opts = {}) {
  const sp = state.spec;
  const bar = h('div', { class: 'filterbar' }, h('span', { class: 'filterbar-ic', 'aria-hidden': 'true' }, iconEl('funnel')));
  const per = sp.filters.period;
  if (per) {
    const from = h('input', { type: 'date', value: state.period.from, min: per.min, max: per.max, 'aria-label': 'De' });
    const to = h('input', { type: 'date', value: state.period.to, min: per.min, max: per.max, 'aria-label': 'Até' });
    const preset = h('select', { 'aria-label': 'Período' },
      h('option', { value: 'all' }, 'Todo o período'),
      h('option', { value: '30' }, 'Últimos 30 dias'),
      h('option', { value: '90' }, 'Últimos 90 dias'),
      h('option', { value: '365' }, 'Últimos 12 meses'),
      h('option', { value: 'custom' }, 'Personalizado'));
    preset.value = state.period.preset || 'all';
    const apply = () => { state.period.from = from.value; state.period.to = to.value; refreshReport(); };
    preset.addEventListener('change', () => {
      state.period.preset = preset.value;
      if (preset.value === 'all') { from.value = ''; to.value = ''; }
      else if (preset.value !== 'custom') {
        const end = new Date(per.max + 'T00:00:00');
        const start = new Date(end); start.setDate(start.getDate() - Number(preset.value) + 1);
        from.value = start.toISOString().slice(0, 10); to.value = per.max;
      }
      apply();
    });
    from.addEventListener('change', () => { preset.value = 'custom'; state.period.preset = 'custom'; apply(); });
    to.addEventListener('change', () => { preset.value = 'custom'; state.period.preset = 'custom'; apply(); });
    bar.append(h('div', { class: 'fgroup' }, h('label', {}, per.label), preset, from, h('span', { class: 'note' }, 'a'), to));
  }
  for (const s of sp.filters.slicers) bar.append(slicer(s));
  const chips = h('div', { class: 'active-filters', id: 'activeFilters' });
  bar.append(chips);

  const kpis = h('div', { class: 'kpis', id: 'kpis' });
  const mainWrap = h('div', { id: 'mainVisual', class: 'main-visual' });
  const grid = h('div', { class: 'grid', id: 'visuals' });
  const moreGrid = h('div', { class: 'grid', id: 'moreVisuals' });
  const moreLabel = () => state.showMore ? 'Ocultar análises extras' : `Mais análises (${sp.n_more})`;
  const moreBtn = sp.n_more ? h('button', { class: 'btn', onclick: e => { state.showMore = !state.showMore; e.currentTarget.textContent = moreLabel(); refreshReport(); } },
    moreLabel()) : null;
  const ignored = h('div', { class: 'note', id: 'ignoredNote' });
  const annot = (n, t, d) => opts.annotate ? h('div', { class: 'annot' }, h('span', { class: 'annot-n' }, n), h('div', {}, h('strong', {}, t), h('span', {}, d))) : null;
  const head = opts.annotate ? null : h('div', { class: 'report-head' },
    h('div', { class: 'report-head-text' },
      h('p', { class: 'eyebrow' }, 'Dashboard automático'),
      h('h1', { class: 'report-title' }, sp.primary_name),
      h('p', { class: 'report-meta' }, [sp.file_name, `${sp.tables.length} tabela(s)`, `${sp.n_visuals} visual(is)`,
        sp.timings ? `gerado em ${nf1.format(sp.timings.total)} s` : null].filter(Boolean).join(' · '))),
    h('a', { class: 'btn btn-outline', href: `#/d/${state.id}/qualidade` }, iconEl('list-checks'), 'Como a planilha foi lida'));

  container.replaceChildren(h('div', { id: 'report', class: 'report' },
    head, bar,
    annot(1, 'KPIs calculados sozinhos', 'Somas, contagens e médias certas para cada coluna, com comparação entre períodos.'),
    kpis,
    annot(2, 'Clique para filtrar', 'Clique numa barra ou fatia: todos os gráficos e KPIs se ajustam ao mesmo tempo.'),
    mainWrap, grid, ignored,
    moreBtn ? h('div', { class: 'section-title' }, moreBtn) : null,
    moreGrid,
    annot(3, 'Detalhe com busca', 'Procure em todas as colunas e exporte em CSV já com os filtros aplicados.'),
    detailSection()));
  refreshReport();
}

function slicer(s) {
  const k = refKey(s.ref);
  const wrap = h('div', { class: 'slicer' });
  const btn = h('button', { class: 'btn', type: 'button', 'aria-haspopup': 'true' });
  const menu = h('div', { class: 'menu', role: 'menu' });
  const label = () => {
    const f = state.dims.get(k);
    const n = f ? f.values.size : 0;
    btn.replaceChildren(h('span', {}, s.label + (n ? ` (${n})` : ': Todos')), h('span', { 'aria-hidden': 'true' }, '▾'));
  };
  for (const v of s.values) {
    const cb = h('input', { type: 'checkbox', value: v });
    cb.checked = !!state.dims.get(k)?.values.has(v);
    cb.addEventListener('change', () => {
      if (!state.dims.has(k)) state.dims.set(k, { ref: s.ref, label: s.label, values: new Set() });
      const f = state.dims.get(k);
      cb.checked ? f.values.add(v) : f.values.delete(v);
      label(); refresh();
    });
    menu.append(h('label', {}, cb, h('span', {}, v)));
  }
  btn.addEventListener('click', e => { e.stopPropagation(); wrap.classList.toggle('open'); });
  wrap.append(btn, menu);
  wrap.dataset.key = k;
  label();
  wrap._sync = () => { menu.querySelectorAll('input').forEach(cb => { cb.checked = !!state.dims.get(k)?.values.has(cb.value); }); label(); };
  return wrap;
}

function renderChips() {
  const el = $('#activeFilters');
  if (!el) return;
  el.replaceChildren();
  let any = false;
  for (const [k, f] of state.dims) {
    for (const v of f.values) {
      any = true;
      el.append(h('span', { class: 'chip' }, `${f.label}: ${v}`,
        h('button', { 'aria-label': `Remover filtro ${v}`, onclick: () => { f.values.delete(v); refresh(); } }, '×')));
    }
  }
  if (any || state.period.from || state.period.to) {
    el.append(h('button', { class: 'btn btn-sm btn-ghost', onclick: () => { state.dims.clear(); state.period = { from: '', to: '' }; (onDemo() ? viewDemo : viewReport)(); } }, 'Limpar filtros'));
  }
  document.querySelectorAll('.slicer').forEach(s => s._sync && s._sync());
}

async function refreshReport() {
  const seq = ++state.seq;
  renderChips();
  const root = $('#report');
  root?.classList.add('loading');
  let data;
  try {
    data = await api(`/api/d/${state.id}/render`, { json: { filters: filtersPayload(), include_more: state.showMore } });
  } catch (e) {
    root?.classList.remove('loading');
    $('#kpis')?.replaceChildren(h('div', { class: 'card-error' }, e.message));
    return;
  }
  if (seq !== state.seq || !$('#report')) return;
  root.classList.remove('loading');
  renderKpis(data.kpis);
  const ign = new Set();
  const all = [data.main, ...data.visuals, ...(data.more || [])].filter(Boolean);
  all.forEach(v => { (v.ignored || []).forEach(x => ign.add(x)); if (!v.color) v.color = visualColor(v.id); });
  $('#ignoredNote').textContent = ign.size ? `Alguns gráficos não são afetados por filtros sem relação com eles: ${[...ign].join(', ')}.` : '';
  if (data.main) placeCard($('#mainVisual'), data.main, true);
  syncGrid($('#visuals'), data.visuals);
  syncGrid($('#moreVisuals'), state.showMore ? (data.more || []) : []);
  loadDetail();
}

const KPI_ICON = { currency: 'chart-column', percent: 'gauge', int: 'list-checks', number: 'calculator' };
function visualColor(id) {
  if (!state.visColors) state.visColors = new Map();
  const pal = palette().slice(0, 8);
  if (!state.visColors.has(id)) state.visColors.set(id, pal[state.visColors.size % pal.length]);
  return state.visColors.get(id);
}

function renderKpis(kpis) {
  const el = $('#kpis');
  const prev = el._vals || {};
  el.classList.toggle('first', !el._vals);
  const vals = {};
  el.replaceChildren(...kpis.map((k, i) => {
    const top = h('div', { class: 'kpi-top' }, h('span', { class: 'kpi-ic' }, iconEl(KPI_ICON[k.format] || 'calculator')), h('span', { class: 'label' }, k.label));
    if (k.error) return h('div', { class: `kpi k${i % 6}`, style: `--i:${i}` }, top, h('div', { class: 'sub' }, 'Não calculado'));
    let sub = null;
    if (k.sub) sub = h('div', { class: 'sub' }, k.sub);
    else if (k.period) {
      const d = k.delta;
      sub = h('div', { class: 'sub' },
        d != null ? h('span', { class: 'delta ' + (d >= 0 ? 'up' : 'down') }, `${d >= 0 ? '▲' : '▼'} ${nf1.format(Math.abs(d) * 100)}%`) : null,
        h('span', {}, `${k.period}: ${fmt(k.period_value, k.format)}${d != null ? ` vs ${k.prev_label}` : ''}`));
    }
    const num = h('div', { class: 'value' });
    num._v = prev[k.label] ?? 0;
    countUp(num, k.value, v => fmt(v, k.format));
    vals[k.label] = k.value;
    return h('div', { class: `kpi k${i % 6}`, style: `--i:${i}`, title: fmtFull(k.value, k.format) }, top, num, sub);
  }));
  el._vals = vals;
}

function syncGrid(grid, visuals) {
  const want = new Set(visuals.map(v => v.id));
  [...grid.children].forEach(c => { if (!want.has(c.dataset.id)) { const ch = state.charts.get(c.dataset.id); if (ch) { ch.chart.dispose(); state.charts.delete(c.dataset.id); } c.remove(); } });
  for (const v of visuals) placeCard(grid, v, false);
}

function placeCard(container, v, full) {
  let card = container.querySelector(`[data-id="${v.id}"]`);
  if (!card) {
    card = h('section', { class: 'card' + (full || v.wide ? ' full' : ''), 'data-id': v.id, 'aria-label': v.title, style: `--i:${container.children.length}` });
    container.append(card);
  }
  card._v = v;
  const reasons = (v.reasons || []).join(' · ');
  const head = h('div', { class: 'card-head' },
    h('h3', { class: 'card-title' }, v.title),
    h('div', { class: 'card-actions' },
      reasons ? h('span', { class: 'icon-btn', title: 'Por que este gráfico: ' + reasons, tabindex: 0 }, 'ⓘ') : null,
      v.error ? null : h('button', { class: 'icon-btn', onclick: () => { card._table = !card._table; drawCard(card); } }, card._table ? 'Gráfico' : 'Tabela')));
  const ins = h('p', { class: 'insight' }, v.insight || '');
  card._head = head; card._ins = ins;
  drawCard(card);
}

function drawCard(card) {
  const v = card._v;
  if (v.type === 'target' && (v.data || []).length > 15) v.note = `Top 15 de ${v.data.length} por realizado`;
  const existing = state.charts.get(v.id);
  const body = [];
  if (v.error) {
    if (existing) { existing.chart.dispose(); state.charts.delete(v.id); }
    card.replaceChildren(card._head, h('div', { class: 'card-error' }, 'Gráfico ocultado — ', v.error));
    return;
  }
  const note = v.note ? [h('div', { class: 'note' }, v.note)] : [];
  if (card._table) {
    if (existing) { existing.chart.dispose(); state.charts.delete(v.id); }
    card.replaceChildren(card._head, card._ins, h('div', { class: 'datatable-wrap' }, dataTable(v)), ...note);
    return;
  }
  let div = existing ? existing.chart.getDom() : h('div', { class: 'chart' });
  const height = chartHeight(v);
  div.style.height = height + 'px';
  body.push(div);
  card.replaceChildren(card._head, card._ins, ...body, ...note);
  let chart = existing?.chart;
  if (!chart) {
    chart = echarts.init(div, null, { renderer: 'canvas' });
    ro.observe(div);
    chart.on('click', p => onChartClick(card._v, p));
  }
  chart.setOption(buildOption(v), true);
  chart.resize();
  state.charts.set(v.id, { chart, v });
}

function chartHeight(v) {
  const n = (v.data || []).length;
  if (v.type === 'bar') return Math.max(240, Math.min(620, n * 32 + 44));
  if (v.type === 'target') return Math.max(260, Math.min(620, Math.min(n, 15) * 34 + 64));
  if (v.type === 'multibar') return Math.max(260, Math.min(720, n * (v.series.length * 12 + 14) + 60));
  if (v.type === 'heatmap') {
    const ys = new Set((v.data || []).map(d => d.y)).size;
    return Math.max(260, Math.min(520, ys * 34 + 90));
  }
  return 320;
}

function onChartClick(v, p) {
  if (!v.dim) return;
  let value = null;
  if (v.type === 'bar' || v.type === 'donut' || v.type === 'target' || v.type === 'multibar') value = p.name;
  else if (v.type === 'heatmap') value = p.data?.xName;
  else if (v.type === 'pareto') value = p.data?.name;
  if (value == null || /^Outros \(\d+\)$/.test(value)) return;
  const label = v.title.split(' por ').pop();
  toggleFilter(v.dim, label, value);
}

// ------------------------------------------------------------------ opções ECharts (tema Power BI)
function baseOption() {
  return {
    textStyle: { fontFamily: '"Geist", "Segoe UI", system-ui, sans-serif', color: css('--text-2'), fontSize: 13 },
    animationDuration: reduceMotion.matches ? 0 : 750, animationEasing: 'cubicOut',
    animationDurationUpdate: reduceMotion.matches ? 0 : 450, animationEasingUpdate: 'cubicOut',
    grid: { left: 8, right: 28, top: 16, bottom: 8, containLabel: true },
    tooltip: {
      backgroundColor: css('--surface'), borderColor: css('--border'), borderWidth: 1, padding: [10, 14],
      textStyle: { color: css('--text'), fontSize: 13, fontFamily: '"Geist", system-ui, sans-serif' },
      extraCssText: 'box-shadow:0 12px 32px -12px rgba(15,17,21,.35);border-radius:10px;',
      confine: true,
    },
  };
}
const axisCommon = () => ({
  axisLine: { lineStyle: { color: css('--border') } },
  axisTick: { show: false },
  axisLabel: { color: css('--text-2'), fontSize: 12.5, hideOverlap: true },
  splitLine: { lineStyle: { color: css('--grid') } },
});
const key = c => `<span style="display:inline-block;width:12px;height:2px;background:${c};vertical-align:middle;margin-right:6px"></span>`;
function selectedSet(v) {
  if (!v.dim) return null;
  const f = state.dims.get(refKey(v.dim));
  return f && f.values.size ? f.values : null;
}
function entityColor(v, cat, idx) {
  if (!state.colorMaps.has(v.id)) state.colorMaps.set(v.id, {});
  const m = state.colorMaps.get(v.id);
  if (!(cat in m)) { const used = Object.keys(m).length, pal = palette(); m[cat] = used < pal.length ? pal[used] : css('--other'); }
  return m[cat];
}

function buildOption(v) {
  const o = baseOption();
  const s1 = v.color || css('--s1'), text = css('--text'), muted = css('--muted');
  const kind = v.format;
  const data = v.data || [];
  if (v.type === 'line') {
    const ys = data.map(d => d.v);
    let maxI = 0; ys.forEach((y, i) => { if ((y ?? -Infinity) > (ys[maxI] ?? -Infinity)) maxI = i; });
    const labelled = new Set([maxI, ys.length - 1]);
    o.grid.top = 28; o.grid.right = 52;
    o.xAxis = { type: 'category', data: data.map(d => d.x), boundaryGap: false, ...axisCommon(), splitLine: { show: false } };
    o.yAxis = { type: 'value', ...axisCommon(), axisLine: { show: false }, axisLabel: { ...axisCommon().axisLabel, formatter: x => fmt(x, kind) } };
    o.tooltip = { ...o.tooltip, trigger: 'axis', axisPointer: { type: 'line', lineStyle: { color: muted, width: 1 } },
      formatter: ps => { const p = ps[0]; return `<b style="font-size:13px">${esc(fmtFull(p.value, kind))}</b><br>${key(s1)}${esc(v.metric_label)} · ${esc(p.name)}`; } };
    o.series = [{ type: 'line', data: ys.map((y, i) => ({ value: y, label: { show: labelled.has(i) && ys.length > 1, position: 'top', formatter: p => fmt(p.value, kind), color: text, fontSize: 12.5, fontWeight: 600 } })),
      color: s1, lineStyle: { width: 2.5 }, symbol: 'circle', symbolSize: 9, showSymbol: data.length <= 24, smooth: 0.25,
      itemStyle: { borderColor: css('--surface'), borderWidth: 2 },
      areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [{ offset: 0, color: s1 + '30' }, { offset: 1, color: s1 + '00' }]) } }];
    return o;
  }
  if (v.type === 'bar') {
    const sel = selectedSet(v);
    o.grid.right = 56;
    o.yAxis = { type: 'category', inverse: true, data: data.map(d => d.x), ...axisCommon(), splitLine: { show: false },
      axisLabel: { ...axisCommon().axisLabel, width: 150, overflow: 'truncate' } };
    o.xAxis = { type: 'value', ...axisCommon(), axisLabel: { ...axisCommon().axisLabel, formatter: x => fmt(x, kind) } };
    o.tooltip = { ...o.tooltip, trigger: 'item', formatter: p => {
      const d = data[p.dataIndex];
      return `<b style="font-size:13px">${esc(fmtFull(d.v, kind))}</b><br>${key(s1)}${esc(d.x)}${d.n != null ? `<br><span style="color:${muted}">${nf0.format(d.n)} registro(s)${d.n < 5 ? ' — grupo pequeno' : ''}</span>` : ''}`; } };
    o.series = [{ type: 'bar', barMaxWidth: 24, barCategoryGap: '30%',
      data: data.map(d => ({ value: d.v, itemStyle: { color: d.others || d.empty ? css('--other') : s1, borderRadius: [0, 6, 6, 0], opacity: sel && !sel.has(d.x) ? 0.3 : 1 } })),
      label: { show: true, position: 'right', color: css('--text'), fontSize: 12.5, fontWeight: 600, formatter: p => fmt(p.value, kind) },
      emphasis: { itemStyle: { shadowBlur: 0, opacity: 0.85 } }, cursor: 'pointer' }];
    return o;
  }
  if (v.type === 'donut') {
    const sel = selectedSet(v);
    const total = data.reduce((a, d) => a + (d.v || 0), 0) || 1;
    o.legend = { orient: 'vertical', right: 8, top: 'middle', icon: 'rect', itemWidth: 10, itemHeight: 10,
      textStyle: { color: css('--text-2'), fontSize: 13 }, formatter: n => { const d = data.find(x => x.x === n); return `${n}  ${nf1.format((d?.v || 0) / total * 100)}%`; } };
    o.tooltip = { ...o.tooltip, trigger: 'item', formatter: p => `<b style="font-size:13px">${esc(fmtFull(p.value, kind))}</b> (${nf1.format(p.percent)}%)<br>${key(p.color)}${esc(p.name)}` };
    o.series = [{ type: 'pie', radius: ['50%', '74%'], center: ['34%', '50%'], avoidLabelOverlap: true,
      itemStyle: { borderColor: css('--surface'), borderWidth: 2, borderRadius: 4 },
      label: { show: true, position: 'inside', formatter: p => p.percent >= 8 ? nf0.format(p.percent) + '%' : '', color: '#fff', fontSize: 12.5, fontWeight: 700 },
      data: data.map((d, i) => ({ name: d.x, value: d.v, itemStyle: { color: d.empty ? css('--other') : entityColor(v, d.x, i), opacity: sel && !sel.has(d.x) ? 0.3 : 1 } })),
      cursor: 'pointer' }];
    return o;
  }
  if (v.type === 'pareto') {
    const n = data.length;
    o.grid.top = 24;
    o.xAxis = { type: 'value', min: 0, max: 100, ...axisCommon(), splitLine: { show: false },
      name: '% dos itens', nameLocation: 'middle', nameGap: 26, nameTextStyle: { color: muted, fontSize: 11 }, axisLabel: { ...axisCommon().axisLabel, formatter: x => x + '%' } };
    o.yAxis = { type: 'value', min: 0, max: 100, ...axisCommon(), axisLine: { show: false }, axisLabel: { ...axisCommon().axisLabel, formatter: x => x + '%' } };
    o.grid.bottom = 22;
    o.tooltip = { ...o.tooltip, trigger: 'item', formatter: p => { const d = p.data.raw;
      return `<b style="font-size:13px">${nf1.format(d.cum * 100)}% acumulado</b><br>${key(s1)}${esc(d.x)}: ${esc(fmtFull(d.v, kind))}<br><span style="color:${muted}">${p.data.rank}º de ${n}</span>`; } };
    o.series = [{ type: 'line', color: s1, lineStyle: { width: 2 }, symbol: 'circle', symbolSize: 8, showSymbol: false,
      areaStyle: { color: s1 + '22' },
      data: data.map((d, i) => ({ value: [(i + 1) / n * 100, d.cum * 100], name: d.x, raw: d, rank: i + 1 })),
      markLine: { silent: true, symbol: 'none', lineStyle: { color: muted, type: 'dashed', width: 1 },
        label: { color: css('--text-2'), fontSize: 11, formatter: '80%' }, data: [{ yAxis: 80 }] } }];
    return o;
  }
  if (v.type === 'hist') {
    o.grid.bottom = 4;
    o.xAxis = { type: 'category', data: data.map(d => d.x), ...axisCommon(), splitLine: { show: false }, axisLabel: { ...axisCommon().axisLabel, hideOverlap: true, formatter: x => x.split(' – ')[0] } };
    o.yAxis = { type: 'value', ...axisCommon(), axisLine: { show: false }, minInterval: 1 };
    o.tooltip = { ...o.tooltip, trigger: 'item', formatter: p => `<b style="font-size:13px">${nf0.format(p.value)} registro(s)</b><br>${key(s1)}${esc(p.name)}` };
    o.series = [{ type: 'bar', data: data.map(d => d.v), color: s1, barCategoryGap: '8%', itemStyle: { borderRadius: [6, 6, 0, 0] } }];
    return o;
  }
  if (v.type === 'scatter') {
    o.grid.top = 28; o.grid.bottom = 24; o.grid.left = 16;
    o.xAxis = { type: 'value', scale: true, ...axisCommon(), name: v.x_label, nameLocation: 'middle', nameGap: 26, nameTextStyle: { color: muted }, axisLabel: { ...axisCommon().axisLabel, formatter: x => fmt(x) } };
    o.yAxis = { type: 'value', scale: true, ...axisCommon(), axisLine: { show: false }, name: v.y_label, nameTextStyle: { color: muted, align: 'left' }, axisLabel: { ...axisCommon().axisLabel, formatter: x => fmt(x) } };
    o.tooltip = { ...o.tooltip, trigger: 'item', formatter: p => `<b>${esc(v.y_label)}: ${esc(fmtFull(p.value[1]))}</b><br>${esc(v.x_label)}: ${esc(fmtFull(p.value[0]))}` };
    o.series = [{ type: 'scatter', data, symbolSize: 8, itemStyle: { color: s1, opacity: 0.55, borderColor: css('--surface'), borderWidth: 1 } }];
    return o;
  }
  if (v.type === 'heatmap') {
    const xs = [...new Set(data.map(d => d.x))], ys = [...new Set(data.map(d => d.y))];
    const vals = data.map(d => d.v || 0); const mn = Math.min(...vals), mx = Math.max(...vals);
    o.grid = { left: 8, right: 16, top: 8, bottom: 48, containLabel: true };
    o.xAxis = { type: 'category', data: xs, ...axisCommon(), splitArea: { show: false }, axisLabel: { ...axisCommon().axisLabel, hideOverlap: true } };
    o.yAxis = { type: 'category', data: ys, ...axisCommon(), axisLabel: { ...axisCommon().axisLabel, width: 120, overflow: 'truncate' } };
    o.visualMap = { min: mn, max: mx || 1, calculable: false, orient: 'horizontal', left: 'center', bottom: 0, itemWidth: 12, itemHeight: 140,
      inRange: { color: [css('--seq-0'), css('--seq-1'), css('--seq-2')] }, textStyle: { color: css('--text-2'), fontSize: 11 }, formatter: x => fmt(x, kind) };
    o.tooltip = { ...o.tooltip, trigger: 'item', formatter: p => `<b style="font-size:13px">${esc(fmtFull(p.data.value[2], kind))}</b><br>${esc(p.data.xName)} × ${esc(p.data.yName)}` };
    o.series = [{ type: 'heatmap', itemStyle: { borderColor: css('--surface'), borderWidth: 2, borderRadius: 3 },
      label: { show: data.length <= 80, fontSize: 10.5, formatter: p => fmt(p.data.value[2], kind) },
      data: data.map(d => ({ value: [xs.indexOf(d.x), ys.indexOf(d.y), d.v], xName: d.x, yName: d.y,
        label: { color: (d.v || 0) > (mn + mx) / 2 ? '#fff' : text } })) }];
    return o;
  }
  if (v.type === 'target') {
    const rows = [...data].sort((a, b) => (b.real || 0) - (a.real || 0)).slice(0, 15);
    const sel = selectedSet(v);
    o.grid.right = 56; o.grid.top = 30;
    o.legend = { top: 0, left: 0, itemWidth: 14, itemHeight: 8, textStyle: { color: css('--text-2'), fontSize: 12 },
      data: [{ name: 'Realizado', icon: 'rect' }, { name: 'Meta', icon: 'rect' }] };
    o.yAxis = { type: 'category', inverse: true, data: rows.map(d => d.x), ...axisCommon(), splitLine: { show: false }, axisLabel: { ...axisCommon().axisLabel, width: 140, overflow: 'truncate' } };
    o.xAxis = { type: 'value', ...axisCommon(), axisLabel: { ...axisCommon().axisLabel, formatter: x => fmt(x, kind) } };
    o.tooltip = { ...o.tooltip, trigger: 'axis', axisPointer: { type: 'shadow', shadowStyle: { color: css('--grid') + '88' } }, formatter: ps => {
      const d = rows[ps[0].dataIndex];
      return `<b style="font-size:13px">${d.pct != null ? nf0.format(d.pct * 100) + '% da meta' : 'sem meta'}</b><br>${esc(d.x)}<br>${key(s1)}Realizado: ${esc(fmtFull(d.real, kind))}<br>${key(text)}Meta: ${esc(fmtFull(d.goal, kind))}`; } };
    o.series = [
      { name: 'Realizado', type: 'bar', color: s1, barMaxWidth: 20, data: rows.map(d => ({ value: d.real, itemStyle: { color: s1, borderRadius: [0, 4, 4, 0], opacity: sel && !sel.has(d.x) ? 0.3 : 1 } })),
        label: { show: true, position: 'right', color: css('--text-2'), fontSize: 11, formatter: p => { const d = rows[p.dataIndex]; return d.pct != null ? nf0.format(d.pct * 100) + '%' : ''; } }, cursor: 'pointer' },
      { name: 'Meta', type: 'scatter', color: text, symbol: 'rect', symbolSize: [3, 22], data: rows.map(d => d.goal), itemStyle: { color: text }, z: 5 },
    ];
    return o;
  }
  if (v.type === 'multibar') {      // várias medidas lado a lado (ex.: previsto × executado)
    const sel = selectedSet(v), cols = [s1, css('--s2'), css('--s3')];
    o.grid.right = 56; o.grid.top = 30;
    o.legend = { top: 0, left: 0, itemWidth: 14, itemHeight: 8, textStyle: { color: css('--text-2'), fontSize: 12 } };
    o.yAxis = { type: 'category', inverse: true, data: data.map(d => d.x), ...axisCommon(), splitLine: { show: false }, axisLabel: { ...axisCommon().axisLabel, width: 140, overflow: 'truncate' } };
    o.xAxis = { type: 'value', ...axisCommon(), axisLabel: { ...axisCommon().axisLabel, formatter: x => fmt(x, kind) } };
    o.tooltip = { ...o.tooltip, trigger: 'axis', axisPointer: { type: 'shadow', shadowStyle: { color: css('--grid') + '88' } },
      formatter: ps => `<b style="font-size:13px">${esc(ps[0].name)}</b>` + ps.map(p => `<br>${key(p.color)}${esc(p.seriesName)}: ${esc(fmtFull(p.value, kind))}`).join('') };
    o.series = v.series.map((name, j) => ({ name, type: 'bar', color: cols[j % cols.length], barMaxWidth: 16, barGap: '20%', cursor: 'pointer',
      data: data.map(d => ({ value: d.vals[j], itemStyle: { color: d.empty ? css('--other') : cols[j % cols.length], borderRadius: [0, 3, 3, 0], opacity: sel && !sel.has(d.x) ? 0.3 : 1 } })),
      label: { show: data.length <= 15, position: 'right', color: css('--text-2'), fontSize: 10, formatter: p => fmt(p.value, kind) } }));
    return o;
  }
  if (v.type === 'target_time') {
    o.grid.top = 30;
    o.legend = { top: 0, left: 0, itemWidth: 14, itemHeight: 8, textStyle: { color: css('--text-2'), fontSize: 12 },
      data: [{ name: 'Realizado', icon: 'rect' }, { name: 'Meta', icon: 'path://M0,4L14,4L14,6L0,6Z' }] };
    o.xAxis = { type: 'category', data: data.map(d => d.x), ...axisCommon(), splitLine: { show: false } };
    o.yAxis = { type: 'value', ...axisCommon(), axisLine: { show: false }, axisLabel: { ...axisCommon().axisLabel, formatter: x => fmt(x, kind) } };
    const s2 = css('--s2');
    o.tooltip = { ...o.tooltip, trigger: 'axis', axisPointer: { type: 'shadow', shadowStyle: { color: css('--grid') + '88' } }, formatter: ps => {
      const d = data[ps[0].dataIndex];
      return `<b style="font-size:13px">${d.pct != null ? nf0.format(d.pct * 100) + '% da meta' : '—'}</b><br>${esc(d.x)}<br>${key(s1)}Realizado: ${esc(fmtFull(d.real, kind))}<br>${key(s2)}Meta: ${esc(fmtFull(d.goal, kind))}`; } };
    o.series = [
      { name: 'Realizado', type: 'bar', color: s1, barMaxWidth: 30, data: data.map(d => d.real), itemStyle: { color: s1, borderRadius: [6, 6, 0, 0] } },
      { name: 'Meta', type: 'line', data: data.map(d => d.goal), color: s2, lineStyle: { width: 2 }, symbol: 'circle', symbolSize: 8, itemStyle: { borderColor: css('--surface'), borderWidth: 2 } },
    ];
    return o;
  }
  return o;
}

function dataTable(v) {
  const kind = v.format;
  const data = v.data || [];
  let head, rows;
  if (v.type === 'target' || v.type === 'target_time') {
    head = ['', 'Realizado', 'Meta', '% da meta'];
    rows = data.map(d => [d.x, fmtFull(d.real, kind), fmtFull(d.goal, kind), d.pct != null ? nf1.format(d.pct * 100) + '%' : '—']);
  } else if (v.type === 'multibar') {
    head = ['', ...v.series];
    rows = data.map(d => [d.x, ...d.vals.map(x => fmtFull(x, kind))]);
  } else if (v.type === 'heatmap') {
    head = ['', '', v.metric_label];
    rows = data.map(d => [d.x, d.y, fmtFull(d.v, kind)]);
  } else if (v.type === 'scatter') {
    head = [v.x_label, v.y_label];
    rows = data.map(d => [fmtFull(d[0]), fmtFull(d[1])]);
  } else if (v.type === 'pareto') {
    head = ['', v.metric_label, '% acumulado'];
    rows = data.map(d => [d.x, fmtFull(d.v, kind), nf1.format(d.cum * 100) + '%']);
  } else {
    head = ['', v.metric_label || 'Valor'];
    rows = data.map(d => [d.x, fmtFull(d.v, kind)]);
    if (data.some(d => d.n != null)) { head.push('Registros'); rows = rows.map((r, i) => [...r, data[i].n != null ? nf0.format(data[i].n) : '']); }
  }
  return h('table', { class: 'dt' },
    h('thead', {}, h('tr', {}, head.map((x, i) => h('th', { class: i ? 'num' : '' }, x)))),
    h('tbody', {}, rows.map(r => h('tr', {}, r.map((x, i) => h('td', { class: i ? 'num' : '' }, x))))));
}

// ------------------------------------------------------------------ tabela de detalhe
function detailSection() {
  const search = h('input', { type: 'search', placeholder: 'Buscar em todas as colunas…', value: state.detail.search, 'aria-label': 'Buscar' });
  search.addEventListener('input', debounce(() => { state.detail.search = search.value; state.detail.page = 0; loadDetail(); }, 300));
  return h('section', { class: 'card full', style: 'margin-top:12px' },
    h('div', { class: 'card-head' }, h('h3', { class: 'card-title' }, `Detalhe — ${state.spec.primary_name}`)),
    h('div', { class: 'detail-tools' }, search,
      h('button', { class: 'btn btn-sm', onclick: () => exportCsv(state.spec.primary, filtersPayload(), state.detail.search) }, 'Exportar CSV'),
      h('span', { class: 'note', id: 'detailCount' })),
    h('div', { class: 'table-scroll', id: 'detailTable' }),
    h('div', { class: 'pager', id: 'detailPager' }));
}

async function loadDetail() {
  const el = $('#detailTable');
  if (!el) return;
  const d = await api(`/api/d/${state.id}/detail`, { json: { filters: filtersPayload(), search: state.detail.search, page: state.detail.page } }).catch(e => ({ error: e.message }));
  if (d.error) { el.replaceChildren(h('div', { class: 'card-error' }, d.error)); return; }
  renderRows(el, $('#detailPager'), $('#detailCount'), d, state.detail, loadDetail);
}

function renderRows(el, pager, count, d, st, reload) {
  const isNum = c => c.dtype === 'int' || c.dtype === 'float';
  el.replaceChildren(h('table', { class: 'dt' },
    h('thead', {}, h('tr', {}, d.columns.map(c => h('th', { class: isNum(c) ? 'num' : '', title: c.role }, c.name)))),
    h('tbody', {}, d.rows.map(r => h('tr', {}, r.map((x, i) => {
      const c = d.columns[i];
      let t = x == null ? '' : x;
      if (x != null && isNum(c)) t = c.dtype === 'int' && !String(c.role).startsWith('medida') ? String(x) : fmtFull(x, c.dtype === 'int' ? 'int' : 'number');
      return h('td', { class: isNum(c) ? 'num' : '' }, t);
    }))))));
  const pages = Math.max(1, Math.ceil(d.total / 50));
  count.textContent = `${nf0.format(d.total)} linha(s)`;
  pager.replaceChildren(
    h('button', { class: 'btn btn-sm', disabled: st.page <= 0, onclick: () => { st.page--; reload(); } }, '‹ Anterior'),
    h('span', {}, `Página ${st.page + 1} de ${pages}`),
    h('button', { class: 'btn btn-sm', disabled: st.page >= pages - 1, onclick: () => { st.page++; reload(); } }, 'Próxima ›'));
}

async function exportCsv(table, filters, search) {
  const r = await api(`/api/d/${state.id}/export`, { json: { table, filters, search } });
  const blob = await r.blob();
  const a = h('a', { href: URL.createObjectURL(blob), download: `${(state.spec.tables.find(t => t.id === table) || {}).name || 'dados'}.csv` });
  document.body.append(a); a.click(); a.remove();
}

// ------------------------------------------------------------------ modelo
const TYPE_COLOR = { fato: '--s1', cabecalho: '--s6', metas: '--s3', snapshot: '--s7', dimensao: '--s2', lista: '--s4' };
async function viewModel() {
  app.replaceChildren(h('div', { class: 'empty' }, 'Carregando modelo…'));
  const m = await api(`/api/d/${state.id}/model`);
  const diagram = h('div', { class: 'chart', style: 'height:380px' });
  const rels = m.relationships;
  const groups = {
    aceita: rels.filter(r => r.status === 'aceita'),
    sugerida: rels.filter(r => r.status === 'sugerida'),
    rejeitada: rels.filter(r => r.status === 'rejeitada' && r.evidence.containment >= 0.5).sort((a, b) => b.p - a.p).slice(0, 30),
  };
  const relCard = r => {
    const pct = Math.round(r.p * 100);
    const badge = r.status === 'aceita' ? (r.active ? h('span', { class: 'badge ok' }, '✓ Aceita') : h('span', { class: 'badge warn' }, 'Inativa'))
      : r.status === 'sugerida' ? h('span', { class: 'badge warn' }, '? Sugerida') : h('span', { class: 'badge' }, '✕ Rejeitada');
    const actions = h('div', { style: 'display:flex;gap:6px;margin-top:4px' });
    if (r.status === 'sugerida') {
      actions.append(h('button', { class: 'btn btn-sm btn-primary', onclick: () => relAction(r.id, 'confirmar') }, 'Confirmar'),
        h('button', { class: 'btn btn-sm', onclick: () => relAction(r.id, 'rejeitar') }, 'Rejeitar'));
    } else if (r.status === 'aceita' && !r.user) {
      actions.append(h('button', { class: 'btn btn-sm btn-ghost', onclick: () => relAction(r.id, 'rejeitar') }, 'Não é relação'));
    }
    if (r.user) actions.append(h('button', { class: 'btn btn-sm btn-ghost', onclick: () => relAction(r.id, 'desfazer') }, 'Desfazer minha escolha'));
    return h('div', { class: 'rel-card ' + r.status },
      h('div', { class: 'rel-head' }, badge, h('span', {}, `${r.from_label} → ${r.to_label}`), h('span', { class: 'badge' }, r.cardinality),
        h('span', { class: 'conf', title: `Confiança ${pct}%` }, h('i', { style: `width:${pct}%` })), h('span', { class: 'note' }, `${pct}%`)),
      h('div', { class: 'rel-text' }, r.card_text),
      r.notes.length ? h('div', { class: 'rel-notes' }, r.notes.join(' ')) : null, actions);
  };
  const tables = m.tables.map(t => {
    const roleBadge = c => {
      const cls = c.role.startsWith('medida') ? 'ok' : c.role === 'identificador' ? 'warn' : '';
      return h('span', { class: 'badge ' + cls }, c.role_label);
    };
    return h('details', { class: 'tbl' },
      h('summary', {}, h('strong', {}, t.name), h('span', { class: 'badge' }, t.type_label), h('span', { class: 'note' }, `${nf0.format(t.n_rows)} linhas · ${t.columns.length} colunas · ${t.sheet}${t.range ? ' ' + t.range : ''}`)),
      h('div', { class: 'inner' },
        h('div', { class: 'grain' }, t.grain.sentence + '.'),
        h('table', { class: 'dt' },
          h('thead', {}, h('tr', {}, ['Coluna', 'Tipo', 'Papel', 'Semântico', 'Conf.', 'Distintos', 'Nulos', 'Evidência'].map(x => h('th', {}, x)))),
          h('tbody', {}, t.columns.map(c => h('tr', {},
            h('td', {}, c.name), h('td', {}, c.dtype + (c.grain ? ` (${c.grain})` : '')), h('td', {}, roleBadge(c)),
            h('td', {}, c.semantic_label || ''), h('td', { class: 'num' }, Math.round(c.confidence * 100) + '%'),
            h('td', { class: 'num' }, nf0.format(c.profile.distinct)), h('td', { class: 'num' }, nf1.format(c.profile.null_pct * 100) + '%'),
            h('td', { style: 'white-space:normal;min-width:260px' }, c.evidence.join(' · '))))))));
  });
  app.replaceChildren(h('div', {},
    h('div', { class: 'two' },
      h('section', { class: 'card' }, h('div', { class: 'card-head' }, h('h3', { class: 'card-title' }, 'Modelo de dados')),
        h('p', { class: 'insight' }, 'Linha cheia = relação ativa · tracejada = inativa · pontilhada = sugerida (fora dos cálculos). Arraste as tabelas.'), diagram),
      h('section', {},
        h('div', { class: 'section-title', style: 'margin-top:0' }, `Relações aceitas (${groups.aceita.length})`), groups.aceita.map(relCard),
        groups.sugerida.length ? [h('div', { class: 'section-title' }, `Sugeridas — um clique confirma (${groups.sugerida.length})`), groups.sugerida.map(relCard)] : null,
        groups.rejeitada.length ? h('details', {}, h('summary', { class: 'section-title' }, `Rejeitadas / log de auditoria (${groups.rejeitada.length})`), groups.rejeitada.map(relCard)) : null)),
    h('div', { class: 'section-title' }, 'Tabelas e colunas'), tables));
  drawDiagram(diagram, m);
}

function drawDiagram(div, m) {
  const chart = echarts.init(div);
  ro.observe(div);
  state.charts.set('diagram', { chart });
  const shown = m.relationships.filter(r => r.status === 'aceita' || r.status === 'sugerida');
  const maxRows = Math.max(...m.tables.map(t => t.n_rows), 1);
  const nodes = m.tables.map(t => ({
    id: t.id, name: t.name, symbolSize: 34 + 30 * Math.sqrt(t.n_rows / maxRows),
    itemStyle: { color: css(TYPE_COLOR[t.type] || '--s4'), borderColor: css('--surface'), borderWidth: 2 },
    label: { show: true, position: 'bottom', color: css('--text'), fontSize: 12, formatter: `${t.name}\n{s|${t.type_label}}`, rich: { s: { color: css('--muted'), fontSize: 10.5 } } },
    tooltipText: `${t.name} — ${t.type_label} · ${nf0.format(t.n_rows)} linhas`,
  }));
  const links = shown.map(r => ({
    source: r.from_table, target: r.to_table, rel: r,
    lineStyle: { color: r.status === 'aceita' ? css('--text-2') : css('--warn'), width: r.status === 'aceita' && r.active ? 2 : 1.5,
      type: r.status === 'sugerida' ? 'dotted' : r.active ? 'solid' : 'dashed', curveness: 0.1 },
    label: { show: true, formatter: r.cardinality === '1:1' ? '1:1' : 'N:1', color: css('--muted'), fontSize: 10 },
  }));
  chart.setOption({
    ...baseOption(),
    tooltip: { ...baseOption().tooltip, formatter: p => p.dataType === 'edge' ? esc(p.data.rel.card_text) : esc(p.data.tooltipText), extraCssText: 'max-width:380px;white-space:normal;box-shadow:0 4px 14px rgba(0,0,0,.15);' },
    series: [{ type: 'graph', layout: 'force', roam: true, draggable: true, data: nodes, links,
      edgeSymbol: ['none', 'arrow'], edgeSymbolSize: 8, force: { repulsion: 520, edgeLength: [120, 200], gravity: 0.08 },
      emphasis: { focus: 'adjacency' } }],
  });
}

async function relAction(rid, action) {
  try {
    await api(`/api/d/${state.id}/relationships/${rid}`, { json: { action } });
    state.spec = null; state.colorMaps = new Map();
    state.spec = await api(`/api/d/${state.id}/spec`);
    viewModel();
  } catch (e) { alert(e.message); }
}

// ------------------------------------------------------------------ qualidade
async function viewQuality() {
  const q = await api(`/api/d/${state.id}/quality`);
  const icon = { erro: '!', aviso: '!', info: 'i' };
  const lbl = { erro: 'Erro', aviso: 'Aviso', info: 'Info' };
  app.replaceChildren(h('div', {},
    h('div', { class: 'q-summary' },
      h('span', { class: 'badge bad' }, `${q.summary.erro} erro(s)`), h('span', { class: 'badge warn' }, `${q.summary.aviso} aviso(s)`),
      h('span', { class: 'badge' }, `${q.summary.info} informação(ões)`),
      state.spec.timings ? h('span', { class: 'note' }, `Processado em ${nf1.format(state.spec.timings.total)} s`) : null),
    h('p', { class: 'insight' }, 'O sistema nunca corrige em silêncio: tudo que foi removido, convertido ou tolerado aparece aqui.'),
    q.items.map(it => h('div', { class: 'q-item' },
      h('span', { class: 'q-icon ' + it.severity, 'aria-label': lbl[it.severity] }, icon[it.severity]),
      h('div', {},
        h('div', { class: 'q-title' }, it.table ? `${it.table} — ${it.title}` : it.title),
        it.detail ? h('div', { class: 'q-detail' }, it.detail) : null,
        it.examples.length ? h('ul', { class: 'q-ex' }, it.examples.map(e => h('li', {}, e))) : null)))));
}

// ------------------------------------------------------------------ dados
function viewData() {
  const st = state.dataTab;
  if (!st.table) st.table = state.spec.primary;
  const sel = h('select', { class: 'btn', 'aria-label': 'Tabela' }, state.spec.tables.map(t => h('option', { value: t.id }, t.name)));
  sel.value = st.table;
  sel.addEventListener('change', () => { st.table = sel.value; st.page = 0; load(); });
  const search = h('input', { type: 'search', placeholder: 'Buscar…', value: st.search, 'aria-label': 'Buscar' });
  search.addEventListener('input', debounce(() => { st.search = search.value; st.page = 0; load(); }, 300));
  const table = h('div', { class: 'table-scroll' }), pager = h('div', { class: 'pager' }), count = h('span', { class: 'note' });
  app.replaceChildren(h('section', { class: 'card full' },
    h('div', { class: 'detail-tools' }, sel, search, h('button', { class: 'btn btn-sm', onclick: () => exportCsv(st.table, null, st.search) }, 'Exportar CSV'), count),
    table, pager));
  async function load() {
    const d = await api(`/api/d/${state.id}/detail`, { json: { table: st.table, search: st.search, page: st.page } }).catch(e => ({ error: e.message }));
    if (d.error) { table.replaceChildren(h('div', { class: 'card-error' }, d.error)); return; }
    renderRows(table, pager, count, d, st, load);
  }
  load();
}

// ------------------------------------------------------------------ demonstração
// KPIs simples primeiro (totais, distintos, maior/menor), depois composição, tabela agrupada e cruzamentos.
const VIVID = ['#2E5BFF', '#FF6A2C', '#6F8BFF', '#B4440C', '#2341C7', '#F28950'];

function countUp(el, to, format) {
  const from = el._v ?? 0;
  el._v = to;
  cancelAnimationFrame(el._raf);
  if (to == null || reduceMotion.matches || from === to) { el.textContent = format(to); return; }
  const t0 = performance.now();
  const step = now => {
    const p = Math.min(1, (now - t0) / 700);
    el.textContent = format(from + (to - from) * (1 - (1 - p) ** 3));
    if (p < 1) el._raf = requestAnimationFrame(step);
  };
  el._raf = requestAnimationFrame(step);
}

function viewDemo() {
  const sp = state.spec;
  app.replaceChildren(h('div', { id: 'demo', class: 'demo' },
    h('header', { class: 'demo-hero' },
      h('div', { class: 'demo-head' },
        h('p', { class: 'demo-eyebrow' }, 'Demonstração automática'),
        h('h1', { id: 'demoTitle' }, sp.primary_name),
        h('div', { class: 'demo-filters' }, sp.filters.slicers.map(slicer), h('div', { class: 'active-filters', id: 'activeFilters' }))),
      h('div', { class: 'demo-total' }, h('div', { class: 'label', id: 'heroLabel' }, 'Total'), h('div', { class: 'value', id: 'heroValue' }, '—'),
        h('div', { class: 'note', id: 'heroNote' }))),
    h('div', { class: 'demo-kpis', id: 'demoKpis' }),
    h('div', { id: 'demoTrend', class: 'demo-trend' }),
    h('div', { class: 'demo-grid', id: 'demoCharts' }),
    h('section', { class: 'card demo-table', id: 'demoTable', hidden: true }),
    h('h2', { class: 'section-title', id: 'complexTitle', hidden: true }, 'Relações e cruzamentos'),
    h('div', { class: 'grid', id: 'demoComplex' })));
  refreshDemo();
}

async function refreshDemo() {
  const seq = ++state.seq;
  renderChips();
  const root = $('#demo');
  root?.classList.add('loading');
  let d;
  try {
    d = await api(`/api/d/${state.id}/demo`, { json: { filters: filtersPayload() } });
  } catch (e) {
    root?.classList.remove('loading');
    $('#demoKpis')?.replaceChildren(h('div', { class: 'card-error' }, e.message));
    return;
  }
  if (seq !== state.seq || !$('#demo')) return;
  root.classList.remove('loading');
  $('#demoTitle').textContent = d.title;
  $('#heroLabel').textContent = d.hero.label;
  countUp($('#heroValue'), d.hero.value, v => fmtFull(v, d.hero.format));
  $('#heroNote').textContent = d.hero.note ? `Valor efetivo: ${d.hero.note}` : '';   // ex.: sem Estornado

  const box = $('#demoKpis');
  if (box.children.length !== d.kpis.length) {
    box.replaceChildren(...d.kpis.map((k, i) => h('div', { class: `demo-kpi c${i % 6}`, style: `--i:${i}` },
      h('div', { class: 'label' }, k.label),
      h('div', { class: 'value' }, k.format === 'currency' ? h('span', { class: 'unit' }, 'R$') : null, h('span', { class: 'num' }, '—')),
      k.sub ? h('div', { class: 'sub' }, k.sub) : null)));
  }
  d.kpis.forEach((k, i) => {
    const card = box.children[i];
    card.title = `${k.label}: ${fmtFull(k.value, k.format)}`;
    countUp(card.querySelector('.num'), k.value, v => fmt(v, k.format).replace(/^R\$ /, ''));
  });

  d.charts.forEach((v, i) => { v.color = VIVID[i % VIVID.length]; });
  if (d.trend) { d.trend.color = VIVID[0]; placeCard($('#demoTrend'), d.trend, true); }
  syncGrid($('#demoCharts'), d.charts);
  $('#complexTitle').hidden = !d.complex.length;
  d.complex.forEach((v, i) => { v.color = VIVID[(i + 2) % VIVID.length]; });
  syncGrid($('#demoComplex'), d.complex);
  renderDemoTable(d.table);
}

function renderDemoTable(t) {
  const el = $('#demoTable');
  el.hidden = !t;
  if (!t) return;
  const nDims = t.labels.length;
  const head = [...t.labels, t.qty_label, ...t.sum_labels];
  const max = Math.max(1, ...t.rows.map(r => r[nDims] || 0));
  const cell = (x, i) => {
    if (i < nDims) return h('td', {}, x);
    if (i === nDims) return h('td', { class: 'num demo-bar', style: `--p:${((x || 0) / max * 100).toFixed(1)}%` }, nf0.format(x || 0));
    return h('td', { class: 'num' }, fmtFull(x, t.format));
  };
  el.replaceChildren(
    h('div', { class: 'card-head' }, h('h3', { class: 'card-title' }, `Detalhes por ${t.labels.join(', ')}`)),
    h('p', { class: 'insight' }, `${nf0.format(t.rows.length)} combinações${t.truncated ? ' (as 300 maiores)' : ''}, da maior para a menor quantidade.`),
    h('div', { class: 'table-scroll demo-scroll' }, h('table', { class: 'dt' },
      h('thead', {}, h('tr', {}, head.map((x, i) => h('th', { class: i >= nDims ? 'num' : '' }, x)))),
      h('tbody', {}, t.rows.map(r => h('tr', {}, r.map(cell)))))));
}

// ------------------------------------------------------------------ início
initGlobalUi();
route();
