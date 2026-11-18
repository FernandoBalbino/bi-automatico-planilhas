'use strict';
/* Prisma — página inicial, página de exemplo e fluxo de envio de planilhas.
   Usa as utilidades de app.js (h, api, state…), que já existem quando estas funções rodam.
   Efeitos: GSAP + ScrollTrigger + SplitText, rolagem suave com Lenis, cenas 3D (scene3d.js)
   e o "pixelado" que separa imagem e texto nos cartões. */

const BRAND = 'Prisma';
const ic = (name, cls = '') => `<svg class="ic ${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${(window.ICONS || {})[name] || ''}</svg>`;
function iconEl(name, cls = '') { const t = document.createElement('template'); t.innerHTML = ic(name, cls); return t.content.firstChild; }
// marca: escada de células (planilha → gráfico); a célula do topo leva a cor de destaque
const LOGO = '<svg class="logo" viewBox="0 0 32 32" aria-hidden="true"><rect x="0" y="24" width="8" height="8" rx="1.6"/><rect x="12" y="12" width="8" height="8" rx="1.6"/><rect x="12" y="24" width="8" height="8" rx="1.6"/><rect class="lg-a" x="24" y="0" width="8" height="8" rx="1.6"/><rect x="24" y="12" width="8" height="8" rx="1.6"/><rect x="24" y="24" width="8" height="8" rx="1.6"/></svg>';
const CURSOR = '<svg class="cur" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 3l6.5 18 2.4-7.4L20.5 11z" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>';

// ------------------------------------------------------------------ envio (compartilhado)
const upload = { pending: null };
function pickFiles() { document.getElementById('globalFile').click(); }
function startUpload(files) {
  files = [...files].filter(Boolean);
  if (!files.length) return;
  if (!document.getElementById('uploadStage')) {          // fora da página inicial: vai para ela e continua lá
    upload.pending = files;
    if (location.hash === '#/' || location.hash === '') route(); else location.hash = '#/';
    return;
  }
  runUpload(files);
}

function scrollToEl(el, offset = -90) {
  if (!el) return;
  if (fx?.lenis) fx.lenis.scrollTo(el, { offset, duration: 1.1 });
  else el.scrollIntoView({ behavior: reduceMotion.matches ? 'auto' : 'smooth', block: 'start' });
}

const STEPS = ['Lendo abas e células', 'Separando subtotais, mesclagens e seções', 'Entendendo cada coluna',
  'Descobrindo como as tabelas se ligam', 'Montando KPIs e gráficos'];

function buildingPanel(files) {
  const name = files.length > 1 ? `${files.length} arquivos` : files[0].name;
  const items = STEPS.map(s => h('li', {}, h('span', { class: 'step-dot' }, iconEl('check')), h('span', {}, s)));
  const bar = h('i');
  const sub = h('span', { class: 'muted' }, 'Analisando…');
  const el = h('div', { class: 'building', role: 'status', 'aria-live': 'polite' },
    h('div', { class: 'building-head' }, h('span', { class: 'building-icon' }, iconEl('file-spreadsheet')),
      h('div', { class: 'building-name' }, h('strong', {}, name), sub)),
    h('ol', { class: 'steps' }, items),
    h('div', { class: 'building-bar' }, bar));
  let i = 0;
  const paint = () => items.forEach((li, k) => { li.className = k < i ? 'done' : k === i ? 'doing' : ''; });
  paint();
  bar.style.width = '8%';
  const timer = setInterval(() => {
    if (i < items.length - 1) { i++; paint(); bar.style.width = `${8 + i * 18}%`; }
  }, 650);
  return {
    el,
    finish() { clearInterval(timer); i = items.length; paint(); bar.style.width = '100%'; sub.textContent = 'Pronto!'; },
    stop() { clearInterval(timer); },
  };
}

async function runUpload(files, sheets) {
  const stage = document.getElementById('uploadStage');
  const box = document.getElementById('dropbox');
  const err = document.getElementById('upErr');
  const picker = document.getElementById('picker');
  if (!stage || !box) return;
  err.classList.remove('on');
  picker.replaceChildren();
  stage.querySelector('.building')?.remove();
  const panel = buildingPanel(files);
  box.hidden = true;
  stage.prepend(panel.el);
  if (window.scrollY > 40) scrollToEl(document.getElementById('topo'), 0);
  const fd = new FormData();
  for (const f of files) fd.append('files', f);
  if (sheets) fd.append('sheets', JSON.stringify(sheets));
  try {
    const r = await api('/api/upload', { method: 'POST', body: fd });
    if (r.choose) {                                   // várias abas: o usuário escolhe numa janela fixa
      panel.stop(); panel.el.remove(); box.hidden = false;
      openPicker(r.choose, sel => runUpload(files, sel));
      return;
    }
    panel.finish();
    resetFilters();
    await new Promise(res => setTimeout(res, reduceMotion.matches ? 0 : 450));
    document.documentElement.classList.add('leaving');
    await new Promise(res => setTimeout(res, reduceMotion.matches ? 0 : 280));
    location.hash = `#/d/${r.id}/relatorio`;
  } catch (e) {
    panel.stop(); panel.el.remove(); box.hidden = false;
    err.replaceChildren(iconEl('info'), h('span', {}, e.message));
    err.classList.add('on');
  }
}

// janela de escolha de abas: fica fixa na tela, então o botão nunca some com a rolagem
function openPicker(choices, onPick) {
  closePicker();
  const body = h('div', { class: 'modal-body' });
  const modal = h('div', { class: 'modal', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'pickTitle' },
    h('div', { class: 'modal-backdrop', onclick: closePicker }),
    h('div', { class: 'modal-card' },
      h('button', { class: 'icon-btn modal-x', type: 'button', 'aria-label': 'Fechar', onclick: closePicker }, iconEl('x')),
      body));
  modal._prev = document.activeElement;
  modal._key = e => { if (e.key === 'Escape') closePicker(); };
  document.addEventListener('keydown', modal._key);
  document.body.append(modal);
  document.documentElement.classList.add('modal-open');
  fx?.lenis?.stop();
  sheetPicker(body, choices, sel => { closePicker(); onPick(sel); }, closePicker);
  requestAnimationFrame(() => modal.classList.add('on'));
}
function closePicker() {
  const m = document.querySelector('.modal');
  if (!m) return;
  document.removeEventListener('keydown', m._key);
  m.remove();
  document.documentElement.classList.remove('modal-open');
  fx?.lenis?.start();
  m._prev?.focus?.({ preventScroll: true });
}

// ------------------------------------------------------------------ página inicial
const FORMATS = [['file-spreadsheet', 'Excel .xlsx'], ['combine', 'Google Sheets .csv'], ['folder-open', 'LibreOffice .ods'],
  ['table', 'Texto .tsv'], ['sheet', 'Excel antigo .xls'], ['layers', 'Várias abas'], ['link', 'Vários arquivos juntos']];
const TYPED = ['Solte aqui a planilha de vendas…', 'Solte aqui a planilha de obras…', 'Solte aqui o controle de estoque…',
  'Solte aqui o orçamento do ano…', 'Solte aqui os CSVs do Google Sheets…'];

const miniDashboard = () => `
  <div class="chrome"><i></i><i></i><i></i><span>prisma.com · Controle Vendas 2025.xlsx</span></div>
  <div class="mini">
    <div class="mini-kpis">
      <div class="mk"><span>Receita</span><b>R$ 4,8 mi</b><em class="up">▲ 12%</em></div>
      <div class="mk"><span>Pedidos</span><b>18.420</b><em class="up">▲ 4%</em></div>
      <div class="mk"><span>Ticket médio</span><b>R$ 261</b><em class="up">▲ 7%</em></div>
      <div class="mk"><span>Meta atingida</span><b>94%</b><em class="down">▼ 2%</em></div>
    </div>
    <div class="mini-row">
      <div class="mc"><span class="mc-t">Receita por mês</span><svg viewBox="0 0 300 110" preserveAspectRatio="none"><defs><linearGradient id="mgl" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2E5BFF" stop-opacity=".22"/><stop offset="1" stop-color="#2E5BFF" stop-opacity="0"/></linearGradient></defs><path d="M0 90 L30 80 L60 84 L90 62 L120 66 L150 48 L180 52 L210 36 L240 40 L270 22 L300 18 V110 H0Z" fill="url(#mgl)"/><path d="M0 90 L30 80 L60 84 L90 62 L120 66 L150 48 L180 52 L210 36 L240 40 L270 22 L300 18" fill="none" stroke="#2E5BFF" stroke-width="3"/></svg></div>
      <div class="mc"><span class="mc-t">Por categoria</span><div class="mbars"><i style="--w:92%"></i><i style="--w:74%"></i><i style="--w:58%"></i><i style="--w:41%"></i><i style="--w:26%"></i></div></div>
      <div class="mc"><span class="mc-t">Por região</span><svg viewBox="0 0 42 42" class="donut"><circle r="15.9" cx="21" cy="21" fill="none" stroke="#2E5BFF" stroke-width="7" stroke-dasharray="40 60" stroke-dashoffset="25"/><circle r="15.9" cx="21" cy="21" fill="none" stroke="#FF6A2C" stroke-width="7" stroke-dasharray="28 72" stroke-dashoffset="-15"/><circle r="15.9" cx="21" cy="21" fill="none" stroke="#6F8BFF" stroke-width="7" stroke-dasharray="19 81" stroke-dashoffset="-43"/><circle r="15.9" cx="21" cy="21" fill="none" stroke="#B4440C" stroke-width="7" stroke-dasharray="13 87" stroke-dashoffset="-62"/></svg></div>
    </div>
  </div>`;

function landingHTML() {
  return `
<section class="hero" id="topo">
  <div class="hero-3d" id="hero3d" aria-hidden="true"></div>
  <div class="hero-copy">
    <p class="mono-eyebrow">Sem IA · 100% local · sem cadastro</p>
    <h1 class="hero-title">Sua planilha vira um <em class="serif">dashboard</em> em segundos</h1>
    <p class="hero-sub">Solte o arquivo do jeito que ele está, com mesclagens, subtotais e várias abas, e receba um painel pronto no estilo Power BI.</p>
    <div class="upload-stage" id="uploadStage">
      <label class="dropbox" id="dropbox" for="globalFile" tabindex="0">
        <span class="dropbox-text"><span id="typed">${TYPED[0]}</span><span class="caret" aria-hidden="true"></span></span>
        <span class="dropbox-foot">
          <span class="db-left"><span class="db-clip">${ic('folder-open')}</span><span class="formats">${['xlsx', 'csv', 'ods', 'tsv', 'xls'].map(f => `<span class="fmt">.${f}</span>`).join('')}</span></span>
          <span class="btn btn-blue">Gerar dashboard ${ic('arrow-up-right')}</span>
        </span>
      </label>
      <div class="error-box" id="upErr" role="alert"></div>
      <div id="picker"></div>
    </div>
    <a class="hero-alt" href="#/exemplo">Ver um exemplo pronto</a>
  </div>
  <div class="hero-stage">
    <div class="grid-panel tone-blue" id="heroPanel">
      <div class="teaser-stage"><a class="teaser-frame" href="#/exemplo" aria-label="Abrir o exemplo ao vivo">${miniDashboard()}</a></div>
      <span class="pin pin-a">${CURSOR}<em>Clique numa barra e o painel inteiro filtra</em></span>
      <span class="pin pin-b">${CURSOR}<em>41 subtotais conferidos ✓</em></span>
      <div class="px-mask" data-px="edges"></div>
    </div>
  </div>
</section>
<div id="recentSlot"></div>
<section class="strip-wrap" aria-label="Formatos aceitos">
  <div class="strip">
    <span class="strip-label">Funciona com o que você já usa</span>
    <div class="marquee-row"><div class="marquee-track">${[...FORMATS, ...FORMATS].map(([i, t]) => `<span class="mq">${ic(i)}${t}</span>`).join('')}</div></div>
  </div>
</section>
<section class="story" id="como">
  <div class="story-pin">
    <div class="story-copy">
      <p class="mono-eyebrow">Como funciona</p>
      <div class="story-count"><b id="storyNum">01</b><span>/ 05</span></div>
      <ol class="story-steps">
        <li class="on"><h3>Solte a planilha</h3><p>Arraste o arquivo para qualquer lugar da página: Excel, CSV do Google Sheets ou LibreOffice.</p></li>
        <li><h3>Escolha as abas</h3><p>Se o arquivo tem várias abas, você marca quais entram no painel. O motor liga uma à outra.</p></li>
        <li><h3>O motor lê e arruma</h3><p>Cabeçalhos, seções e subtotais são resolvidos, e cada coluna ganha o seu papel.</p></li>
        <li><h3>O painel aparece</h3><p>KPIs, gráficos e tabela montados sozinhos, em segundos.</p></li>
        <li><h3>Clique e explore</h3><p>Clique numa barra e o painel inteiro filtra, como no Power BI.</p></li>
      </ol>
      <div class="story-progress" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div>
    </div>
    <div class="wt"><div class="wt-fit">${walkHTML()}</div></div>
  </div>
</section>
<div class="px-div" data-from="paper" data-to="ink" aria-hidden="true"></div>
<section class="cards-wrap" id="recursos"><div class="cards">
  <p class="mono-eyebrow center" data-reveal>Feito para planilhas de verdade</p>
  <h2 class="section-h center" data-reveal>Cada detalhe da planilha<br>vira <em class="serif">informação</em></h2>
  <article class="xcard">
    <div class="xcard-text">
      <span class="xcard-ic">${ic('grid-3x3')}</span>
      <p class="mono-eyebrow">Arruma</p>
      <h3>Planilha bagunçada vira tabela limpa</h3>
      <p>Mesclagens, seções coloridas, subtotais no meio e linhas ocultas. O ${BRAND} arruma tudo antes de calcular e mostra o que fez.</p>
      <div class="xcard-actions"><button class="btn btn-blue" type="button" data-pick>Experimentar agora</button><a class="btn btn-outline" href="#/exemplo">Ver no exemplo</a></div>
      <ul class="xcard-list">
        <li>${ic('layers')}<div><strong>Seções viram coluna</strong><span>"EM EXECUÇÃO" e "EM LICITAÇÃO" passam a ser um filtro.</span></div></li>
        <li>${ic('badge-check')}<div><strong>Subtotais conferidos</strong><span>Cada TOTAL é comparado com a soma e sai do cálculo.</span></div></li>
        <li>${ic('eye-off')}<div><strong>Linhas ocultas sinalizadas</strong><span>Entram nos números, mas ganham uma marcação própria.</span></div></li>
      </ul>
    </div>
    <div class="xcard-panel grid-panel tone-blue">
      <figure class="mock-sheet" aria-label="Exemplo de planilha com seções e subtotais">
        <div class="ms-row ms-hd"><span>OBRA</span><span>MUNICÍPIO</span><span class="n">VALOR</span><span>STATUS</span></div>
        <div class="ms-row ms-sec"><span>EM EXECUÇÃO</span><em class="tag t1">${ic('layers')}vira a coluna Seção</em></div>
        <div class="ms-row"><span>Escola Centro</span><span>Campo Verde</span><span class="n">1.240.000</span><span>Em obra</span></div>
        <div class="ms-row"><span>Creche Sul</span><span>Rio Claro</span><span class="n">860.000</span><span>Em obra</span></div>
        <div class="ms-row ms-sub"><span>TOTAL</span><span></span><span class="n">2.100.000</span><span></span><i class="strike"></i><em class="tag t2">${ic('badge-check')}conferido e fora da soma</em></div>
        <div class="ms-row ms-sec"><span>EM LICITAÇÃO</span></div>
        <div class="ms-row"><span>Quadra Norte</span><span>Lagoa</span><span class="n">540.000</span><span>Licitação</span></div>
        <div class="ms-row ms-hidden"><span>Posto Leste</span><span>Lagoa</span><span class="n">310.000</span><span>Licitação</span><em class="tag t3">${ic('eye-off')}linha oculta sinalizada</em></div>
      </figure>
      <div class="px-mask" data-px="left"></div>
    </div>
  </article>
  <article class="xcard flip">
    <div class="xcard-text">
      <span class="xcard-ic orange">${ic('link')}</span>
      <p class="mono-eyebrow">Relaciona</p>
      <h3>Abas que se conversam, sem configurar nada</h3>
      <p>Vendas, produtos, clientes e metas em abas separadas? O motor descobre pelos valores quais colunas ligam uma tabela à outra.</p>
      <div class="xcard-actions"><a class="btn btn-blue" href="#/exemplo">Ver no exemplo</a></div>
      <ul class="xcard-list">
        <li>${ic('git-merge')}<div><strong>Modelo de dados automático</strong><span>Fatos, cadastros e metas reconhecidos sozinhos.</span></div></li>
        <li>${ic('mouse-pointer-click')}<div><strong>Você confirma com um clique</strong><span>Relações duvidosas ficam como sugestão.</span></div></li>
      </ul>
    </div>
    <div class="xcard-panel grid-panel tone-orange">
      <figure class="mock-log" aria-label="Registro da análise">
        <div class="log-title">${LOGO}<span>Análise de Vendas 2025.xlsx</span></div>
        <ul>
          <li>${ic('sheet')}<span class="verb">Leu</span><code>5 abas · 1.248 linhas</code></li>
          <li>${ic('table')}<span class="verb">Achou</span><code>cabeçalho na linha 3</code></li>
          <li>${ic('eye-off')}<span class="verb">Separou</span><code>12 linhas de subtotal</code></li>
          <li>${ic('link')}<span class="verb">Ligou</span><code>Vendas.Produto → Produtos.Código</code></li>
          <li>${ic('calculator')}<span class="verb">Conferiu</span><code>41 totais da planilha</code></li>
          <li>${ic('layout-dashboard')}<span class="verb">Montou</span><code>9 gráficos e 4 KPIs</code></li>
        </ul>
      </figure>
      <div class="px-mask" data-px="right"></div>
    </div>
  </article>
  <article class="xcard">
    <div class="xcard-text">
      <span class="xcard-ic ink">${ic('lock')}</span>
      <p class="mono-eyebrow">Privado</p>
      <h3>Seus dados não saem do computador</h3>
      <p>Roda no seu computador ou no servidor da equipe. Sem IA, sem nuvem e sem mandar planilha para ninguém.</p>
      <div class="xcard-actions"><button class="btn btn-blue" type="button" data-pick>Soltar uma planilha</button></div>
      <ul class="xcard-list">
        <li>${ic('wifi-off')}<div><strong>Funciona offline</strong><span>Nenhuma dependência de internet ou serviço externo.</span></div></li>
        <li>${ic('list-checks')}<div><strong>Nada é escondido</strong><span>Tudo o que foi removido ou convertido fica na aba Qualidade.</span></div></li>
      </ul>
    </div>
    <div class="xcard-panel grid-panel tone-ink">
      <div class="stat-stack">
        <div class="stat"><span class="stat-ic">${ic('wifi-off')}</span><strong data-count="0">0</strong><span>dados enviados para fora</span></div>
        <div class="stat"><span class="stat-ic">${ic('zap')}</span><strong><span data-count="5">5</span> s</strong><span>para a maioria das planilhas</span></div>
        <div class="stat"><span class="stat-ic">${ic('combine')}</span><strong data-count="20">20</strong><span>arquivos de uma vez</span></div>
      </div>
      <div class="px-mask" data-px="left"></div>
    </div>
  </article>
</div></section>
<div class="px-div" data-from="ink" data-to="paper" aria-hidden="true"></div>
<section class="bento-sec">
  <h2 class="section-h" data-reveal>Tudo o que um painel precisa,<br>sem montar nada.</h2>
  <div class="bento">
    <article class="bento-card"><span class="b-ic">${ic('mouse-pointer-click')}</span><h3>Filtros que conversam</h3><p>Clique numa barra ou fatia e o painel inteiro filtra, como no Power BI.</p></article>
    <article class="bento-card"><span class="b-ic">${ic('calculator')}</span><h3>Totais conferidos</h3><p>Cada subtotal da planilha é comparado com a soma das linhas.</p></article>
    <article class="bento-card"><span class="b-ic">${ic('combine')}</span><h3>Várias abas e arquivos</h3><p>Um CSV por aba do Google Sheets? Mande todos juntos.</p></article>
    <article class="bento-card"><span class="b-ic">${ic('list-checks')}</span><h3>Aba Qualidade</h3><p>Tudo o que foi removido, convertido ou tolerado fica registrado.</p></article>
    <article class="bento-card"><span class="b-ic">${ic('download')}</span><h3>Exporta CSV</h3><p>Os dados já limpos, com os filtros que você aplicou.</p></article>
    <article class="bento-card"><span class="b-ic">${ic('wifi-off')}</span><h3>Funciona offline</h3><p>Nenhuma dependência de internet ou de serviço externo.</p></article>
  </div>
</section>
<div class="px-div" data-from="paper" data-to="blue" aria-hidden="true"></div>
<section class="final">
  <h2 class="final-title">E aí, qual planilha<br>vamos <em class="serif">transformar?</em></h2>
  <div class="final-strip" aria-hidden="true">
    <div class="fcard">${ic('chart-line')}<span>Receita</span><b>R$ 4,8 mi</b></div>
    <div class="fcard orange">${ic('chart-column')}<span>Obras por status</span><b>38</b></div>
    <div class="fcard ink">${LOGO}</div>
    <div class="fcard">${ic('gauge')}<span>Meta atingida</span><b>94%</b></div>
    <div class="fcard orange">${ic('layers')}<span>Estoque</span><b>1.204</b></div>
  </div>
  <button class="final-link" type="button" data-pick><span class="fl-ic">${ic('arrow-right')}</span>Soltar minha planilha</button>
</section>
<div class="px-div" data-from="blue" data-to="paper" aria-hidden="true"></div>
<footer class="foot">
  <div class="foot-brand">${LOGO}<span>prisma</span></div>
  <p>Motor de BI determinístico: lê, limpa, relaciona e monta o painel. Sem IA e sem nuvem.</p>
  <p class="muted">Rodando em ${esc(location.host)} · os arquivos ficam na pasta data/ deste computador.</p>
</footer>
<div class="dock" id="dock" aria-hidden="true">
  <span class="dock-ic">${ic('cloud-upload')}</span>
  <span class="dock-text">Arraste a planilha para qualquer lugar da página</span>
  <button class="btn btn-blue btn-sm" type="button" data-pick tabindex="-1">Escolher planilha</button>
</div>`;
}

function recentInto(slot) {
  api('/api/datasets').then(list => {
    if (!list.length || !document.body.contains(slot)) return;
    const grid = h('div', { class: 'recent-grid' });
    for (const d of list.slice(0, 6)) {
      const card = h('article', { class: 'recent-card' },
        h('span', { class: 'rc-ic' }, iconEl('file-spreadsheet')),
        h('div', { class: 'rc-body' },
          h('a', { class: 'rc-name', href: `#/d/${d.id}/relatorio`, onclick: resetFilters, title: d.file_name }, d.file_name),
          h('span', { class: 'rc-meta' }, `${d.tables} tabela(s) · ${d.relationships} relação(ões) · ${new Date(d.created).toLocaleDateString('pt-BR', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' })}`)),
        h('button', { class: 'icon-btn rc-del', type: 'button', title: 'Excluir', 'aria-label': `Excluir ${d.file_name}`, onclick: async () => {
          if (!confirm(`Excluir "${d.file_name}"?`)) return;
          await api(`/api/d/${d.id}`, { method: 'DELETE' });
          card.remove();
          if (!grid.children.length) slot.replaceChildren();
        } }, iconEl('trash-2')));
      grid.append(card);
    }
    slot.replaceChildren(h('section', { class: 'recent', id: 'recentes' },
      h('div', { class: 'recent-head' }, h('p', { class: 'mono-eyebrow' }, 'Continue de onde parou'), h('span', { class: 'muted' }, `${list.length} planilha(s) neste computador`)), grid));
    if (window.ScrollTrigger) ScrollTrigger.refresh();
  }).catch(() => {});
}

function viewLanding() {
  state.id = null; state.spec = null;
  document.documentElement.dataset.view = 'landing';
  setHeader(null);
  document.title = `${BRAND} · sua planilha vira dashboard`;
  const page = h('div', { class: 'landing' });
  page.innerHTML = landingHTML();
  app.replaceChildren(page);
  window.scrollTo(0, 0);
  page.querySelectorAll('[data-pick]').forEach(b => b.addEventListener('click', pickFiles));
  const box = page.querySelector('#dropbox');
  box.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pickFiles(); } });
  recentInto(page.querySelector('#recentSlot'));
  initLandingFx(page);
  if (upload.pending) { const f = upload.pending; upload.pending = null; runUpload(f); }
}

// ------------------------------------------------------------------ efeitos
let fx = null;

function destroyFx() {
  closePicker();
  if (!fx) return;
  const c = fx;
  fx = null;
  c.timers.forEach(t => clearTimeout(t));
  (c.observers || []).forEach(o => o.disconnect());
  try { c.gctx?.revert(); } catch (_) { /* ok */ }
  if (c.tick) gsap.ticker.remove(c.tick);
  c.lenis?.destroy();
  c.hero?.destroy();
  if (window.__scene3dPending === c.mountScenes) window.__scene3dPending = null;
  document.documentElement.classList.remove('lenis', 'lenis-smooth');
}

function typewriter(el, ctx) {
  if (!el || reduceMotion.matches) return;
  let p = 0, n = TYPED[0].length, del = false;
  const step = () => {
    if (!fx || fx !== ctx || !document.body.contains(el)) return;
    const full = TYPED[p];
    if (!del && n >= full.length) { del = true; ctx.timers.push(setTimeout(step, 1900)); return; }
    if (del && n <= 'Solte aqui '.length) { del = false; p = (p + 1) % TYPED.length; }
    n += del ? -1 : 1;
    el.textContent = TYPED[p].slice(0, n);
    ctx.timers.push(setTimeout(step, del ? 26 : 52));
  };
  ctx.timers.push(setTimeout(step, 2200));
}

function countIn(el, to, dur = 1.4) {
  if (!window.gsap || reduceMotion.matches) { el.textContent = nf0.format(to); return; }
  const o = { v: 0 };
  gsap.to(o, { v: to, duration: dur, ease: 'power2.out', onUpdate: () => { el.textContent = nf0.format(Math.round(o.v)); } });
}

function smoothScroll(ctx) {
  if (!window.Lenis || reduceMotion.matches) return;
  ctx.lenis = new Lenis({ lerp: 0.1, smoothWheel: true, wheelMultiplier: 1 });
  ctx.lenis.on('scroll', ScrollTrigger.update);
  ctx.tick = t => ctx.lenis.raf(t * 1000);
  gsap.ticker.add(ctx.tick);
  gsap.ticker.lagSmoothing(0);
}

/* Pixelado: uma grade de quadrados da cor do fundo cobre o painel e se desfaz em degraus,
   deixando uma borda serrilhada do lado do texto (data-px = lado que fica serrilhado). */
function buildPixelMask(mask) {
  const panel = mask.parentElement;
  const W = panel.clientWidth || 600, H = panel.clientHeight || 400;
  const cell = W < 520 ? 32 : 48;
  const cols = Math.max(4, Math.round(W / cell)), rows = Math.max(3, Math.round(H / cell));
  mask.style.gridTemplateColumns = `repeat(${cols}, 1fr)`;
  mask.style.gridTemplateRows = `repeat(${rows}, 1fr)`;
  let side = mask.dataset.px;
  if ((side === 'left' || side === 'right') && window.innerWidth < 1100) side = 'top';   // cartão empilhado: serrilhado em cima
  let s = 7 + cols * 13 + rows;
  const rand = () => { s = (s * 16807) % 2147483647; return (s - 1) / 2147483646; };
  const cells = [];
  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      // distância até a borda que fica serrilhada (0 = encostado nela)
      const d = side === 'left' ? c : side === 'right' ? cols - 1 - c : side === 'top' ? r
        : Math.min(c, cols - 1 - c, rows - 1 - r);              // "edges": as duas laterais e a base
      const keep = side === 'edges' ? (d === 0 && rand() < 0.45) || (d === 1 && rand() < 0.14)
        : (d === 0 && rand() < 0.62) || (d === 1 && rand() < 0.3) || (d === 2 && rand() < 0.1);
      const i = document.createElement('i');
      if (keep) i.className = 'keep';
      i.dataset.d = d;
      i.dataset.j = rand().toFixed(3);
      mask.append(i);
      cells.push(i);
    }
  }
  return { cells, cols, rows };
}

/* Divisória: faixa de quadrados entre duas seções. A cor da seção de baixo sobe em degraus
   (linha de baixo cheia, as de cima cada vez mais vazias), conectando uma seção à outra. */
function buildDivider(el) {
  const W = el.clientWidth || window.innerWidth;
  const cell = W < 720 ? 32 : 48;
  const cols = Math.max(6, Math.round(W / cell)), rows = 3;
  el.style.setProperty('--rows', rows);
  el.style.gridTemplateColumns = `repeat(${cols}, 1fr)`;
  el.style.height = `${rows * (W / cols)}px`;
  let s = 3 + cols * 7 + (el.dataset.from || '').length * 31;
  const rand = () => { s = (s * 16807) % 2147483647; return (s - 1) / 2147483646; };
  const share = [0.26, 0.62, 1];                       // quanto de cada linha fica preenchido no fim
  const cells = [];
  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      const i = document.createElement('i');
      if (rand() < share[r]) { i.className = 'on'; i.dataset.r = r; i.dataset.j = rand().toFixed(3); cells.push(i); }
      el.append(i);
    }
  }
  return { el, cells, rows };
}

function initLandingFx(root) {
  destroyFx();
  const ctx = { timers: [], observers: [], hero: null, lenis: null, walkTl: null };
  fx = ctx;
  const reduced = reduceMotion.matches;
  typewriter(root.querySelector('#typed'), ctx);
  const masks = [...root.querySelectorAll('.px-mask')].map(m => ({ el: m, ...buildPixelMask(m) }));
  const dividers = [...root.querySelectorAll('.px-div')].map(buildDivider);

  // blocos 3D do topo (o módulo carrega depois dos scripts comuns)
  const heroBox = root.querySelector('#hero3d');
  ctx.mountScenes = () => {
    if (fx !== ctx || !document.body.contains(heroBox) || !window.matchMedia('(min-width: 900px)').matches) return;
    try { ctx.hero = window.Scene3D.mountHero(heroBox, { reduced }); } catch (e) { console.warn('3D indisponível:', e); ctx.hero = null; }
  };
  if (window.Scene3D) ctx.mountScenes(); else window.__scene3dPending = ctx.mountScenes;
  const walk = walkthrough(root, ctx);

  // barra fixa de envio: aparece quando a caixa do topo sai da tela
  const dock = root.querySelector('#dock');
  const finalSec = root.querySelector('.final');
  let boxOut = false, finalIn = false;
  const syncDock = () => { const on = boxOut && !finalIn; dock.classList.toggle('on', on); dock.setAttribute('aria-hidden', String(!on)); dock.querySelector('button').tabIndex = on ? 0 : -1; };
  const ioBox = new IntersectionObserver(([e]) => { boxOut = !e.isIntersecting && e.boundingClientRect.top < 0; syncDock(); });
  ioBox.observe(root.querySelector('#uploadStage'));
  const ioFinal = new IntersectionObserver(([e]) => { finalIn = e.isIntersecting; syncDock(); }, { rootMargin: '0px 0px -20% 0px' });
  ioFinal.observe(finalSec);
  ctx.observers.push(ioBox, ioFinal);

  // passos do "Como funciona" acompanham a linha do tempo da demonstração
  const steps = [...root.querySelectorAll('.story-steps li')];
  const segs = [...root.querySelectorAll('.story-progress i')];
  const num = root.querySelector('#storyNum');
  let labels = [0], lastStep = -1;
  const setStep = time => {
    const n = steps.length;
    let k = 0;
    labels.forEach((t, i) => { if (time >= t - 0.001) k = i; });
    segs.forEach((sg, i) => {
      const a = labels[i] ?? 0, b = labels[i + 1] ?? ctx.walkTl?.duration() ?? 1;
      sg.style.setProperty('--f', clamp01l((time - a) / Math.max(0.001, b - a)));
    });
    if (k !== lastStep) {
      lastStep = k;
      steps.forEach((li, i) => li.classList.toggle('on', i === Math.min(k, n - 1)));
      if (num) num.textContent = `0${Math.min(k, n - 1) + 1}`;
    }
  };

  if (!window.gsap || !window.ScrollTrigger || reduced) {
    if (window.gsap && window.MotionPathPlugin) {          // sem animação: mostra a demonstração já no fim
      gsap.registerPlugin(MotionPathPlugin);
      const tl = gsap.timeline({ paused: true });
      document.fonts?.ready.then(() => { if (fx !== ctx) return; labels = walk.populate(tl); tl.progress(1); ctx.walkTl = tl; setStep(tl.duration()); });
    }
    masks.forEach(m => m.cells.forEach(c => { if (!c.classList.contains('keep')) c.style.opacity = 0; }));
    dividers.forEach(d => d.cells.forEach(c => { c.style.opacity = 1; }));
    root.querySelectorAll('[data-count]').forEach(el => { el.textContent = nf0.format(Number(el.dataset.count)); });
    return;
  }
  gsap.registerPlugin(ScrollTrigger, SplitText, MotionPathPlugin);
  smoothScroll(ctx);

  ctx.gctx = gsap.context(() => {
    // ---- chegada do topo
    const split = SplitText.create('.hero-title', { type: 'lines,words', mask: 'lines' });
    gsap.timeline({ defaults: { ease: 'expo.out' } })
      .from('.hero-copy .mono-eyebrow', { y: 14, autoAlpha: 0, duration: 0.8 })
      .from(split.words, { yPercent: 115, duration: 1.1, stagger: 0.045 }, 0.05)
      .from('.hero-sub', { y: 20, autoAlpha: 0, duration: 0.9 }, 0.4)
      .from('.dropbox', { y: 28, autoAlpha: 0, duration: 1 }, 0.5)
      .from('.hero-alt', { y: 10, autoAlpha: 0, duration: 0.8 }, 0.7)
      .from('#hero3d', { autoAlpha: 0, duration: 1.4, ease: 'power2.out' }, 0.3);

    // ---- o painel sobe por cima do texto fixo e se endireita
    gsap.to('.hero-copy', { autoAlpha: 0, y: -40, scale: 0.97, ease: 'none',
      scrollTrigger: { trigger: '.hero-stage', start: 'top 85%', end: 'top 25%', scrub: true } });
    gsap.fromTo('.hero-stage .teaser-frame', { rotateX: 24, scale: 0.84, y: 40 }, { rotateX: 0, scale: 1, y: 0, ease: 'none',
      scrollTrigger: { trigger: '.hero-stage', start: 'top 100%', end: 'top 20%', scrub: true } });
    gsap.from('.mini .mk', { y: 18, autoAlpha: 0, stagger: 0.08, duration: 0.6, ease: 'power2.out',
      scrollTrigger: { trigger: '.hero-stage', start: 'top 60%' } });
    gsap.from('.pin', { scale: 0.4, autoAlpha: 0, duration: 0.6, stagger: 0.25, ease: 'back.out(2)',
      scrollTrigger: { trigger: '.hero-stage', start: 'top 35%' } });
    gsap.to('.pin-a', { x: 30, y: -16, duration: 3, yoyo: true, repeat: -1, ease: 'sine.inOut' });
    gsap.to('.pin-b', { x: -24, y: 14, duration: 3.6, yoyo: true, repeat: -1, ease: 'sine.inOut' });

    // ---- pixelado: os quadrados se desfazem em degraus conforme rola
    masks.forEach(m => {
      const live = m.cells.filter(c => !c.classList.contains('keep'));
      const maxD = Math.max(1, ...live.map(c => Number(c.dataset.d)));
      const st = m.el.dataset.px === 'edges'
        ? { trigger: m.el.parentElement, start: 'top 95%', end: 'top 40%', scrub: 0.5 }
        : { trigger: m.el.parentElement, start: 'top 85%', end: 'top 30%', scrub: 0.5 };
      const tl = gsap.timeline({ scrollTrigger: st });
      live.forEach(c => {
        const order = (maxD - Number(c.dataset.d)) / maxD;        // some primeiro longe do texto
        tl.to(c, { opacity: 0, duration: 0.08, ease: 'none' }, order * 0.85 + Number(c.dataset.j) * 0.12);
      });
    });

    // ---- divisórias: os quadrados sobem de baixo para cima, completando a próxima seção
    dividers.forEach(d => {
      const tl = gsap.timeline({ scrollTrigger: { trigger: d.el, start: 'top 98%', end: 'bottom 55%', scrub: 0.5 } });
      d.cells.forEach(c => {
        const order = (d.rows - 1 - Number(c.dataset.r)) / d.rows;          // linha de baixo primeiro
        tl.fromTo(c, { opacity: 0, scale: 0.6 }, { opacity: 1, scale: 1, duration: 0.1, ease: 'power2.out' }, order * 0.8 + Number(c.dataset.j) * 0.25);
      });
    });

    // ---- faixa de formatos acelera com a velocidade da rolagem
    const track = gsap.fromTo('.marquee-track', { xPercent: 0 }, { xPercent: -50, duration: 40, ease: 'none', repeat: -1 });
    ScrollTrigger.create({ trigger: '.strip', start: 'top bottom', end: 'bottom top', onUpdate: self => {
      gsap.to(track, { timeScale: 1 + Math.min(6, Math.abs(self.getVelocity()) / 300), duration: 0.2, overwrite: true,
        onComplete: () => gsap.to(track, { timeScale: 1, duration: 1.2 }) });
    } });

    // ---- "Como funciona": o sistema em miniatura, passo a passo, preso na tela enquanto rola
    // a miniatura sobe e endireita enquanto a seção entra na tela; ao fixar, a demonstração começa
    gsap.fromTo('.wt-fit', { y: () => window.innerHeight * 0.42, rotateX: 22, scale: 0.84 }, { y: 0, rotateX: 0, scale: 1, ease: 'none',
      scrollTrigger: { trigger: '.story', start: 'top bottom', end: 'top top', scrub: true, invalidateOnRefresh: true } });
    gsap.fromTo('.story-copy', { y: 80, autoAlpha: 0 }, { y: 0, autoAlpha: 1, ease: 'none',
      scrollTrigger: { trigger: '.story', start: 'top 85%', end: 'top 15%', scrub: true } });
    const walkTl = gsap.timeline({ paused: true, onUpdate: () => setStep(walkTl.time()) });   // o passo segue a animação, não só a rolagem
    ctx.walkTl = walkTl;
    ScrollTrigger.create({ trigger: '.story', start: 'top top', end: '+=420%', pin: '.story-pin', scrub: 0.6,
      anticipatePin: 1, animation: walkTl });
    document.fonts?.ready.then(() => {
      if (fx !== ctx) return;
      ctx.gctx.add(() => { labels = walk.populate(walkTl); });  // mede as telas depois que a fonte carregou
      ScrollTrigger.refresh();
      setStep(walkTl.time());
    });

    // ---- cartões: texto entra, anotações e registro aparecem com a rolagem
    root.querySelectorAll('.xcard').forEach(card => {
      gsap.from(card.querySelectorAll('.xcard-text > *'), { y: 26, autoAlpha: 0, duration: 0.8, stagger: 0.06, ease: 'power3.out',
        scrollTrigger: { trigger: card, start: 'top 78%' } });
    });
    const ms = root.querySelector('.mock-sheet');
    gsap.timeline({ scrollTrigger: { trigger: ms, start: 'top 70%', end: 'bottom 40%', scrub: 0.6 } })
      .from(ms.querySelectorAll('.ms-row'), { x: -20, autoAlpha: 0, stagger: 0.08, ease: 'power2.out' })
      .from(ms.querySelector('.t1'), { scale: 0.6, autoAlpha: 0, ease: 'back.out(2)' })
      .to(ms.querySelector('.strike'), { scaleX: 1, ease: 'power2.inOut' })
      .from(ms.querySelector('.t2'), { scale: 0.6, autoAlpha: 0, ease: 'back.out(2)' }, '<0.1')
      .to(ms.querySelector('.ms-sub'), { opacity: 0.55 }, '<')
      .from(ms.querySelector('.t3'), { scale: 0.6, autoAlpha: 0, ease: 'back.out(2)' });
    const log = root.querySelector('.mock-log');
    gsap.from(log.querySelectorAll('li'), { autoAlpha: 0, x: -16, duration: 0.5, stagger: 0.2, ease: 'power2.out',
      scrollTrigger: { trigger: log, start: 'top 70%', toggleActions: 'play none none reverse' } });
    root.querySelectorAll('[data-count]').forEach(el => {
      ScrollTrigger.create({ trigger: el, start: 'top 85%', once: true, onEnter: () => countIn(el, Number(el.dataset.count)) });
    });
    gsap.from('.stat', { x: 40, autoAlpha: 0, stagger: 0.12, duration: 0.8, ease: 'power3.out',
      scrollTrigger: { trigger: '.stat-stack', start: 'top 80%' } });

    // ---- surgimento genérico
    root.querySelectorAll('[data-reveal]').forEach(el => gsap.from(el, { y: 30, autoAlpha: 0, duration: 0.9, ease: 'power3.out',
      scrollTrigger: { trigger: el, start: 'top 88%' } }));
    const cards = root.querySelectorAll('.bento-card');
    gsap.set(cards, { y: 40, autoAlpha: 0 });
    ScrollTrigger.batch(cards, { start: 'top 90%', once: true,
      onEnter: b => gsap.to(b, { y: 0, autoAlpha: 1, duration: 0.7, stagger: 0.08, ease: 'power3.out' }) });

    // ---- chamada final
    const ft = SplitText.create('.final-title', { type: 'lines,words', mask: 'lines' });
    gsap.from(ft.words, { yPercent: 110, duration: 1, stagger: 0.05, ease: 'expo.out', scrollTrigger: { trigger: '.final', start: 'top 65%' } });
    gsap.fromTo('.final-strip', { xPercent: 6 }, { xPercent: -6, ease: 'none', scrollTrigger: { trigger: '.final', start: 'top bottom', end: 'bottom top', scrub: true } });
    gsap.from('.fcard', { y: 60, rotate: i => (i % 2 ? 5 : -5), autoAlpha: 0, stagger: 0.08, duration: 0.9, ease: 'back.out(1.3)',
      scrollTrigger: { trigger: '.final-strip', start: 'top 88%' } });
  }, root);

  root.querySelectorAll('.bento-card, .fcard').forEach(card => {
    card.addEventListener('pointermove', e => {
      const r = card.getBoundingClientRect();
      const x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5;
      gsap.to(card, { rotateY: x * 8, rotateX: -y * 8, duration: 0.4, ease: 'power2.out', transformPerspective: 800 });
    });
    card.addEventListener('pointerleave', () => gsap.to(card, { rotateY: 0, rotateX: 0, duration: 0.6, ease: 'power3.out' }));
  });
  document.fonts?.ready.then(() => { if (fx === ctx) ScrollTrigger.refresh(); });
}
const clamp01l = x => Math.min(1, Math.max(0, x));

// ------------------------------------------------------------------ página de exemplo (vitrine do painel)
async function viewPreview() {
  document.documentElement.dataset.view = 'preview';
  setHeader(null);
  document.title = `Exemplo ao vivo · ${BRAND}`;
  app.replaceChildren(h('div', { class: 'pv-loading' }, h('div', { class: 'spinner' }), h('span', {}, 'Gerando o painel de exemplo…')));
  let ex;
  try {
    ex = await api('/api/exemplo', { method: 'POST' });
    if (state.id !== ex.id) { resetFilters(); state.id = ex.id; state.spec = null; }
    state.tab = 'relatorio';
    if (!state.spec) state.spec = await api(`/api/d/${ex.id}/spec`);
  } catch (e) {
    app.replaceChildren(h('div', { class: 'empty' }, e.message, ' ', h('a', { href: '#/' }, 'Voltar')));
    return;
  }
  if (!/^#\/exemplo/.test(location.hash)) return;          // usuário saiu enquanto carregava
  const stat = (n, label, dec) => h('div', { class: 'pv-stat' }, h('strong', { 'data-to': n, 'data-dec': dec ? 1 : 0 }, dec ? nf1.format(n) : nf0.format(n)), h('span', {}, label));
  const body = h('div', { class: 'pv-body' });
  app.replaceChildren(h('div', { class: 'pv' },
    h('section', { class: 'pv-hero' },
      h('p', { class: 'mono-eyebrow center' }, 'Exemplo ao vivo'),
      h('h1', { class: 'pv-title' }, 'Assim fica a ', h('em', { class: 'serif' }, 'sua'), ' planilha'),
      h('p', { class: 'pv-sub' }, 'Tudo abaixo foi montado sozinho a partir de uma planilha de vendas fictícia. Clique nas barras e fatias para filtrar o painel inteiro.'),
      h('div', { class: 'pv-stats' },
        stat(ex.tables, 'abas lidas'), stat(ex.rows, 'linhas analisadas'), stat(ex.relationships, 'relações descobertas'),
        ex.seconds != null ? stat(ex.seconds, 'segundos para gerar', true) : null),
      h('div', { class: 'pv-actions' },
        h('button', { class: 'btn btn-blue btn-lg', type: 'button', onclick: pickFiles }, 'Fazer com a minha planilha', iconEl('arrow-up-right')),
        h('a', { class: 'btn btn-outline btn-lg', href: `#/d/${ex.id}/relatorio` }, 'Abrir em tela cheia'))),
    h('div', { class: 'pv-frame grid-panel tone-blue' },
      h('div', { class: 'pv-window' },
        h('div', { class: 'chrome' }, h('i'), h('i'), h('i'), h('span', {}, `${location.host} · ${state.spec.file_name}`)),
        body)),
    h('section', { class: 'pv-end' },
      h('h2', { class: 'section-h center' }, 'Agora com os seus dados'),
      h('p', { class: 'teaser-sub' }, 'Arraste a planilha para qualquer lugar desta página.'),
      h('div', { class: 'center-row' }, h('button', { class: 'btn btn-blue btn-lg', type: 'button', onclick: pickFiles }, 'Escolher planilha', iconEl('arrow-up-right'))))));
  viewReport(body, { annotate: true });
  window.scrollTo(0, 0);
  if (window.gsap && !reduceMotion.matches) {
    destroyFx();
    const ctx = { timers: [] };
    fx = ctx;
    gsap.registerPlugin(ScrollTrigger, SplitText);
    ctx.gctx = gsap.context(() => {
      const s = SplitText.create('.pv-title', { type: 'lines,words', mask: 'lines' });
      gsap.timeline({ defaults: { ease: 'expo.out' } })
        .from('.pv .mono-eyebrow', { y: 14, autoAlpha: 0, duration: 0.7 })
        .from(s.words, { yPercent: 115, duration: 1, stagger: 0.06 }, 0.05)
        .from('.pv-sub, .pv-stat, .pv-actions', { y: 24, autoAlpha: 0, duration: 0.8, stagger: 0.07 }, 0.35)
        .fromTo('.pv-frame', { y: 80, scale: 0.94, autoAlpha: 0 }, { y: 0, scale: 1, autoAlpha: 1, duration: 1.2 }, 0.5);
      document.querySelectorAll('.pv-stat strong').forEach(el => {
        const to = Number(el.dataset.to), dec = el.dataset.dec === '1', o = { v: 0 };
        gsap.to(o, { v: to, duration: 1.6, delay: 0.5, ease: 'power2.out', onUpdate: () => { el.textContent = dec ? nf1.format(o.v) : nf0.format(Math.round(o.v)); } });
      });
    }, app);
  }
}
