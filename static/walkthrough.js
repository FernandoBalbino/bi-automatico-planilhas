'use strict';
/* Prisma — "Como funciona": o próprio sistema em miniatura, passo a passo, preso na rolagem.
   1) arrasta e solta a planilha · 2) escolhe as abas · 3) o motor lê e arruma (zoom no progresso)
   4) o dashboard se monta · 5) um clique numa barra filtra o painel inteiro.
   Tudo em HTML/CSS com os componentes do sistema; a animação é uma linha do tempo do GSAP
   (MotionPathPlugin para o cursor andar em curvas). Usa ic(), LOGO e CURSOR de landing.js. */

const WT_W = 1000, WT_H = 620;                 // palco em unidades de desenho (escalado para caber)
const WT_STEPS = ['Lendo abas e células', 'Separando subtotais e seções', 'Entendendo cada coluna', 'Relacionando as abas', 'Montando KPIs e gráficos'];
const WT_TABS = [['Base', '4.312 linhas · 12 colunas', true], ['Cad Prod', '500 linhas · 6 colunas', false], ['Clientes', '1.200 linhas · 8 colunas', false],
  ['Equipe', '45 linhas · 5 colunas', false], ['Metas', '180 linhas · 4 colunas', false]];
const WT_KPIS = [['Receita', 4.8, 1.1, 'mi', '▲ 12%'], ['Pedidos', 18420, 4210, 'int', '▲ 4%'], ['Ticket médio', 261, 268, 'brl', '▲ 7%'], ['Meta atingida', 94, 102, 'pct', '▼ 2%']];
const WT_REG = [['Sudeste', 92], ['Sul', 71], ['Nordeste', 55], ['Centro-Oeste', 38], ['Norte', 24]];
const WT_LINE_A = [96, 88, 90, 72, 76, 58, 62, 46, 50, 32, 28, 18];
const WT_LINE_B = [104, 100, 102, 94, 96, 88, 90, 82, 84, 76, 74, 66];
const WT_DONUT_A = [40, 28, 19, 13], WT_DONUT_B = [30, 36, 21, 13];
const WT_CHECK = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 8.5l3 3 6-7" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>';

const wtPath = ys => ys.map((y, i) => `${i ? 'L' : 'M'}${Math.round(i * 300 / (ys.length - 1))} ${y}`).join(' ');
const wtArea = ys => `${wtPath(ys)} L300 120 L0 120 Z`;
const wtDonut = segs => { let off = 25; return segs.map(v => { const o = { dash: `${v} ${100 - v}`, off }; off -= v; return o; }); };
const wtFmt = (v, f) => (f === 'mi' ? `R$ ${nf1.format(v)} mi` : f === 'brl' ? `R$ ${nf0.format(Math.round(v))}` : f === 'pct' ? `${nf0.format(Math.round(v))}%` : nf0.format(Math.round(v)));

function walkHTML() {
  const donut = wtDonut(WT_DONUT_A);
  const donutCols = ['#2E5BFF', '#FF6A2C', '#6F8BFF', '#B4440C'];
  return `
<div class="wt-stage" aria-hidden="true">
  <div class="wt-zoom">
    <div class="wt-win">
      <div class="chrome"><i></i><i></i><i></i><span class="wt-url"><b class="u1">prisma.com</b><b class="u2">prisma.com/#/d/7c1f2a/relatorio</b></span></div>
      <div class="wt-screen">
        <section class="wt-scene s-home">
          <div class="wt-top">${LOGO}<b>prisma</b><span class="wt-nav"><i></i><i></i><i></i></span><span class="wt-btn">Soltar planilha</span></div>
          <p class="wt-eyebrow">Sem IA · 100% local · sem cadastro</p>
          <p class="wt-title">Sua planilha vira um <em class="serif">dashboard</em> em segundos</p>
          <div class="wt-drop">
            <span class="wt-ph"><span class="wt-typed">Solte aqui a planilha…</span><span class="wt-dropped">${ic('file-spreadsheet')}Vendas 2025.xlsx</span></span>
            <span class="wt-drop-foot"><span class="wt-fmts"><i>.xlsx</i><i>.csv</i><i>.ods</i><i>.tsv</i></span><span class="wt-btn">Gerar dashboard</span></span>
          </div>
          <div class="wt-overlay"><span class="wt-ov-box"><span class="wt-ov-ic">${ic('cloud-upload')}</span><b>Pode soltar</b></span></div>
        </section>
        <section class="wt-scene s-pick">
          <div class="wt-modal">
            <b class="wt-h">Este arquivo tem 5 abas. Qual vai para o dashboard?</b>
            <small>Marque mais de uma se as abas se completam.</small>
            ${WT_TABS.map(([n, m, on], i) => `<div class="wt-tab${on ? ' on' : ''}" data-i="${i}"><span class="wt-box">${WT_CHECK}</span><span class="wt-tab-t"><b>${n}</b><small>${m}</small></span></div>`).join('')}
            <span class="wt-btn wt-go"><span class="g1">Gerar dashboard</span><span class="g2">Gerar dashboard com 3 abas</span></span>
          </div>
        </section>
        <section class="wt-scene s-read">
          <div class="wt-sheet">
            <div class="ws-r ws-hd"><i>PRODUTO</i><i>REGIÃO</i><i class="n">VALOR</i></div>
            <div class="ws-r ws-sec"><i>LOJAS FÍSICAS</i><em class="ws-tag t-sec">${ic('layers')}vira coluna</em></div>
            <div class="ws-r"><i>Café 500g</i><i>Sul</i><i class="n">12.400</i></div>
            <div class="ws-r"><i>Bolo de milho</i><i>Sul</i><i class="n">8.150</i></div>
            <div class="ws-r ws-sub"><i>TOTAL</i><i></i><i class="n">20.550</i><b class="ws-strike"></b><em class="ws-tag t-sub">${ic('badge-check')}fora da soma</em></div>
            <div class="ws-r ws-sec"><i>E-COMMERCE</i></div>
            <div class="ws-r"><i>Chá mate</i><i>Norte</i><i class="n">6.300</i></div>
            <div class="ws-r"><i>Torta doce</i><i>Sudeste</i><i class="n">9.900</i></div>
            <i class="ws-scan"></i>
          </div>
          <div class="wt-build">
            <div class="wb-head"><span class="wb-ic">${ic('file-spreadsheet')}</span><span><b>Vendas 2025.xlsx</b><small>Base + Cad Prod + Metas</small></span></div>
            <ol class="wb-steps">${WT_STEPS.map(s => `<li><span class="wb-dot"><i class="wb-spin"></i>${WT_CHECK}</span><span class="wb-t">${s}</span></li>`).join('')}</ol>
            <div class="wb-bar"><i></i></div>
          </div>
        </section>
        <section class="wt-scene s-dash">
          <div class="wd-head"><span><small>Dashboard automático</small><b>Vendas 2025</b></span><span class="wd-meta">3 tabelas · 9 visuais · 1,9 s</span></div>
          <div class="wd-filters"><span class="wd-f">${ic('funnel')}</span><span class="wd-chip">Data: 2025 ▾</span><span class="wd-chip">Região: Todos ▾</span><span class="wd-chip">Categoria: Todos ▾</span><span class="wd-active">Região: Sul <b>×</b></span></div>
          <div class="wd-kpis">${WT_KPIS.map(([l, a, b, f, d], i) => `<div class="wd-kpi k${i}"><small>${l}</small><b data-a="${a}" data-b="${b}" data-f="${f}">${wtFmt(a, f)}</b><em class="${d[0] === '▲' ? 'up' : 'down'}">${d}</em></div>`).join('')}</div>
          <div class="wd-row">
            <div class="wd-card wd-line"><small>Receita por mês</small>
              <svg viewBox="0 0 300 120" preserveAspectRatio="none"><defs><linearGradient id="wdg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2E5BFF" stop-opacity=".22"/><stop offset="1" stop-color="#2E5BFF" stop-opacity="0"/></linearGradient></defs>
                <path class="wd-area" d="${wtArea(WT_LINE_A)}" fill="url(#wdg)"/><path class="wd-path" d="${wtPath(WT_LINE_A)}" fill="none" stroke="#2E5BFF" stroke-width="2.6" vector-effect="non-scaling-stroke"/></svg>
              <span class="wd-months"><i>Jan</i><i>Abr</i><i>Jul</i><i>Out</i><i>Dez</i></span></div>
            <div class="wd-card wd-bars"><small>Receita por região</small>${WT_REG.map(([n, w]) => `<div class="wd-bar"><span>${n}</span><i style="--w:${w}%"></i></div>`).join('')}</div>
            <div class="wd-card wd-donut"><small>Por categoria</small>
              <svg viewBox="0 0 42 42">${donut.map((d, i) => `<circle r="15.9" cx="21" cy="21" fill="none" stroke="${donutCols[i]}" stroke-width="7" pathLength="100" stroke-dasharray="${d.dash}" stroke-dashoffset="${d.off}"/>`).join('')}</svg>
              <span class="wd-leg"><i style="--c:#2E5BFF">Bebidas</i><i style="--c:#FF6A2C">Padaria</i><i style="--c:#6F8BFF">Doces</i><i style="--c:#B4440C">Outros</i></span></div>
          </div>
        </section>
      </div>
    </div>
    <div class="wt-hand">
      <div class="wt-file"><span class="wt-file-ic">${ic('file-spreadsheet')}</span><span><b>Vendas 2025.xlsx</b><small>5 abas · 312 KB</small></span></div>
      ${CURSOR}<i class="wt-ripple"></i>
    </div>
  </div>
</div>`;
}

/* Liga a escala do palco ao espaço disponível e devolve um preenchedor da linha do tempo. */
function walkthrough(root, ctx) {
  const fit = root.querySelector('.wt-fit');
  const stage = root.querySelector('.wt-stage');
  const setK = () => {                         // em tela estreita, a janela ocupa a largura (as margens do palco ficam cortadas)
    const narrow = fit.clientWidth < 600;
    stage.style.setProperty('--k', Math.min(fit.clientWidth / (narrow ? 780 : WT_W), fit.clientHeight / (narrow ? 500 : WT_H)) || 0.5);
  };
  setK();
  const ro = new ResizeObserver(setK);
  ro.observe(fit);
  ctx.observers.push(ro);
  return { stage, populate: tl => populateWalk(stage, tl) };
}

function populateWalk(stage, tl) {
  const q = s => stage.querySelector(s), qa = s => [...stage.querySelectorAll(s)];
  const zoom = q('.wt-zoom'), hand = q('.wt-hand'), file = q('.wt-file'), ripple = q('.wt-ripple'), cur = hand.querySelector('.cur');
  const S = { home: q('.s-home'), pick: q('.s-pick'), read: q('.s-read'), dash: q('.s-dash') };
  const at = (el, ax = 0.5, ay = 0.5) => {                    // centro de um elemento em unidades do palco
    const k = stage.getBoundingClientRect().width / WT_W || 1;
    const z = zoom.getBoundingClientRect(), r = el.getBoundingClientRect();
    return { x: (r.left - z.left + r.width * ax) / k, y: (r.top - z.top + r.height * ay) / k };
  };
  // posições medidas antes de qualquer transformação
  const P = {
    drop: at(q('.wt-drop'), 0.42, 0.42),
    tab1: at(qa('.wt-tab .wt-box')[1]), tab4: at(qa('.wt-tab .wt-box')[4]),
    go: at(q('.wt-go'), 0.5, 0.6),
    build: at(q('.wt-build')),
    sul: at(qa('.wd-bar i')[1], 0.6, 0.5),
  };
  const labels = [0, 1.9, 4.3, 7.2, 9.2];

  // estado inicial
  gsap.set([S.pick, S.read, S.dash], { autoAlpha: 0 });
  gsap.set([q('.wt-overlay'), q('.wt-dropped'), q('.g2'), q('.u2'), q('.wd-active'), ripple], { autoAlpha: 0 });
  gsap.set(q('.wd-active'), { scale: 0.6 });
  gsap.set(qa('.wb-spin'), { autoAlpha: 0 });
  gsap.set(qa('.wb-dot svg'), { autoAlpha: 0 });
  gsap.set(q('.wb-bar i'), { scaleX: 0.02 });
  gsap.set(qa('.ws-tag'), { autoAlpha: 0, scale: 0.6 });
  gsap.set(q('.ws-strike'), { scaleX: 0 });
  gsap.set(q('.ws-scan'), { y: 0, autoAlpha: 0 });
  gsap.set([q('.wd-head'), q('.wd-filters')], { autoAlpha: 0, y: 10 });
  gsap.set(qa('.wd-kpi'), { autoAlpha: 0, y: 14 });
  gsap.set(qa('.wd-card'), { autoAlpha: 0, y: 14 });
  gsap.set(qa('.wd-bar i'), { scaleX: 0 });
  gsap.set(qa('.wd-path'), { strokeDasharray: 900, strokeDashoffset: 900 });
  gsap.set(q('.wd-area'), { autoAlpha: 0 });
  qa('.wd-donut circle').forEach(c => gsap.set(c, { attr: { 'stroke-dasharray': '0 100' } }));
  let pos = { x: -60, y: 560 };
  gsap.set(hand, { x: pos.x, y: pos.y, autoAlpha: 1 });
  gsap.set(zoom, { x: 0, y: 0, scale: 1, transformOrigin: '0 0' });

  const move = (to, dur, t, lift = 70) => {
    const mid = { x: (pos.x + to.x) / 2, y: Math.min(pos.y, to.y) - lift };
    tl.to(hand, { motionPath: { path: [{ ...pos }, mid, to], curviness: 1.1 }, duration: dur, ease: 'power2.inOut' }, t);
    pos = to;
  };
  const click = t => {
    tl.fromTo(ripple, { scale: 0.2, autoAlpha: 0.9 }, { scale: 2.4, autoAlpha: 0, duration: 0.35, ease: 'power2.out', immediateRender: false }, t);
    tl.to(cur, { scale: 0.82, duration: 0.07, yoyo: true, repeat: 1, transformOrigin: '0 0' }, t);
  };
  const check = (box, t) => {
    const tab = box.closest('.wt-tab');
    tl.to(box, { backgroundColor: '#2E5BFF', borderColor: '#2E5BFF', duration: 0.12 }, t)
      .to(box.querySelector('svg'), { autoAlpha: 1, duration: 0.12 }, t)
      .to(tab, { backgroundColor: '#E8EDFF', borderColor: '#2E5BFF', duration: 0.15 }, t);
  };

  // ---- 1. arrasta e solta
  move(P.drop, 1.2, 0.15, 120);
  tl.to(file, { rotate: -4, duration: 0.6, ease: 'sine.inOut' }, 0.3)
    .to(q('.wt-overlay'), { autoAlpha: 1, duration: 0.25 }, 1.0)
    .to(file, { scale: 0.3, autoAlpha: 0, rotate: 0, duration: 0.3, ease: 'power2.in' }, 1.42);
  click(1.45);
  tl.to(q('.wt-overlay'), { autoAlpha: 0, duration: 0.25 }, 1.6)
    .to(q('.wt-typed'), { autoAlpha: 0, duration: 0.15 }, 1.6)
    .to(q('.wt-dropped'), { autoAlpha: 1, duration: 0.2 }, 1.68);

  // ---- 2. escolhe as abas
  tl.to(S.pick, { autoAlpha: 1, duration: 0.35 }, 1.9)
    .fromTo(q('.wt-modal'), { y: 18, scale: 0.97 }, { y: 0, scale: 1, duration: 0.4, ease: 'power3.out', immediateRender: false }, 1.9);
  move(P.tab1, 0.5, 2.25, 40);
  click(2.78); check(qa('.wt-tab .wt-box')[1], 2.8);
  move(P.tab4, 0.45, 2.95, 30);
  click(3.43); check(qa('.wt-tab .wt-box')[4], 3.45);
  tl.to(q('.g1'), { autoAlpha: 0, duration: 0.12 }, 3.5).to(q('.g2'), { autoAlpha: 1, duration: 0.12 }, 3.55);
  move(P.go, 0.45, 3.6, 30);
  click(4.08);

  // ---- 3. o motor lê e arruma (zoom no progresso)
  tl.to(hand, { autoAlpha: 0, duration: 0.2 }, 4.25)
    .to([S.home, S.pick], { autoAlpha: 0, duration: 0.3 }, 4.3)
    .fromTo(S.read, { autoAlpha: 0, y: 12 }, { autoAlpha: 1, y: 0, duration: 0.35, immediateRender: false }, 4.35);
  const z = 1.28;
  tl.to(zoom, { scale: z, x: WT_W / 2 - P.build.x * z + 30, y: WT_H / 2 - P.build.y * z, duration: 0.8, ease: 'power2.inOut' }, 4.45);
  const dots = qa('.wb-dot'), texts = qa('.wb-t');
  dots.forEach((d, i) => {
    const t0 = 4.75 + i * 0.4;
    tl.to(d.querySelector('.wb-spin'), { autoAlpha: 1, duration: 0.08 }, t0)
      .to(texts[i], { color: '#0F1115', duration: 0.1 }, t0)
      .to(d.querySelector('.wb-spin'), { autoAlpha: 0, duration: 0.08 }, t0 + 0.3)
      .to(d, { backgroundColor: '#2E5BFF', borderColor: '#2E5BFF', duration: 0.1 }, t0 + 0.3)
      .to(d.querySelector('svg'), { autoAlpha: 1, duration: 0.1 }, t0 + 0.3)
      .to(texts[i], { color: '#4A4D57', duration: 0.1 }, t0 + 0.32)
      .to(q('.wb-bar i'), { scaleX: (i + 1) / dots.length, duration: 0.3, ease: 'power2.out' }, t0 + 0.12);
  });
  tl.to(q('.ws-scan'), { autoAlpha: 1, duration: 0.1 }, 4.7)
    .to(q('.ws-scan'), { y: 214, duration: 1.8, ease: 'none' }, 4.75)
    .to(q('.ws-scan'), { autoAlpha: 0, duration: 0.15 }, 6.5)
    .to(q('.t-sec'), { autoAlpha: 1, scale: 1, duration: 0.2, ease: 'back.out(2)' }, 5.0)
    .to(q('.ws-strike'), { scaleX: 1, duration: 0.25 }, 5.55)
    .to(q('.ws-sub'), { opacity: 0.5, duration: 0.2 }, 5.7)
    .to(q('.t-sub'), { autoAlpha: 1, scale: 1, duration: 0.2, ease: 'back.out(2)' }, 5.65);
  tl.to(zoom, { scale: 1, x: 0, y: 0, duration: 0.7, ease: 'power2.inOut' }, 6.75);

  // ---- 4. o dashboard se monta
  tl.to(S.read, { autoAlpha: 0, duration: 0.3 }, 7.2)
    .to(S.dash, { autoAlpha: 1, duration: 0.3 }, 7.25)
    .to(q('.u1'), { autoAlpha: 0, duration: 0.15 }, 7.25).to(q('.u2'), { autoAlpha: 1, duration: 0.2 }, 7.3)
    .to([q('.wd-head'), q('.wd-filters')], { autoAlpha: 1, y: 0, duration: 0.35, stagger: 0.08 }, 7.35)
    .to(qa('.wd-kpi'), { autoAlpha: 1, y: 0, duration: 0.35, stagger: 0.08, ease: 'power3.out' }, 7.5)
    .to(qa('.wd-card'), { autoAlpha: 1, y: 0, duration: 0.35, stagger: 0.1, ease: 'power3.out' }, 7.75);
  qa('.wd-kpi b').forEach((el, i) => {
    const f = el.dataset.f, a = Number(el.dataset.a), b = Number(el.dataset.b);
    const o1 = { v: 0 }, o2 = { v: a };
    tl.to(o1, { v: a, duration: 0.8, ease: 'power2.out', onUpdate: () => { el.textContent = wtFmt(o1.v, f); } }, 7.6 + i * 0.08);
    tl.to(o2, { v: b, duration: 0.6, ease: 'power2.out', onUpdate: () => { el.textContent = wtFmt(o2.v, f); } }, 10.15);
  });
  tl.to(q('.wd-path'), { strokeDashoffset: 0, duration: 1.0, ease: 'power2.inOut' }, 7.95)
    .to(q('.wd-area'), { autoAlpha: 1, duration: 0.4 }, 8.6)
    .to(qa('.wd-bar i'), { scaleX: 1, duration: 0.6, stagger: 0.07, ease: 'power3.out' }, 8.0);
  const dA = wtDonut(WT_DONUT_A), dB = wtDonut(WT_DONUT_B);
  qa('.wd-donut circle').forEach((c, i) => {
    tl.to(c, { attr: { 'stroke-dasharray': dA[i].dash }, duration: 0.5, ease: 'power2.out' }, 8.1 + i * 0.1);
    tl.to(c, { attr: { 'stroke-dasharray': dB[i].dash, 'stroke-dashoffset': dB[i].off }, duration: 0.6, ease: 'power2.inOut' }, 10.15);
  });

  // ---- 5. clique numa barra: o painel inteiro filtra
  pos = { x: 930, y: 600 };
  tl.set(hand, { x: pos.x, y: pos.y }, 9.1).to(hand, { autoAlpha: 1, duration: 0.2 }, 9.15);
  move(P.sul, 0.7, 9.25, 50);
  click(10.0);
  const bars = qa('.wd-bar');
  tl.to(bars.filter((_, i) => i !== 1), { opacity: 0.28, duration: 0.25 }, 10.05)
    .to(bars[1].querySelector('span'), { color: '#0F1115', fontWeight: 600, duration: 0.2 }, 10.05)
    .to(q('.wd-active'), { autoAlpha: 1, scale: 1, duration: 0.3, ease: 'back.out(2)' }, 10.1)
    .to([q('.wd-path'), q('.wd-area')], { attr: { d: (i) => (i ? wtArea(WT_LINE_B) : wtPath(WT_LINE_B)) }, duration: 0.7, ease: 'power2.inOut' }, 10.15)
    .to(hand, { x: pos.x + 120, y: pos.y + 140, autoAlpha: 0, duration: 0.6, ease: 'power2.in' }, 10.9)
    .to({}, { duration: 0.5 }, 11.4);
  return labels;
}
