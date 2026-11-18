/* Prisma — cena 3D do topo (three.js): o logo (escada de células) em blocos, girando com a rolagem e o mouse.
   O "Como funciona" é uma demonstração do próprio sistema em HTML/CSS + GSAP (landing.js). */
import * as THREE from './vendor/three.module.min.js';


function webglOk() {
  try { const c = document.createElement('canvas'); return !!(c.getContext('webgl2') || c.getContext('webgl')); } catch (_) { return false; }
}

function baseRenderer(container, { alpha = false } = {}) {
  const r = new THREE.WebGLRenderer({ antialias: true, alpha, powerPreference: 'high-performance' });
  r.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.75));
  r.outputColorSpace = THREE.SRGBColorSpace;
  r.toneMapping = THREE.NeutralToneMapping;          // preserva as cores da marca
  r.toneMappingExposure = 1.0;
  r.domElement.className = 'scene3d-canvas';
  r.domElement.setAttribute('aria-hidden', 'true');
  container.append(r.domElement);
  return r;
}

// laço de render que só roda com a cena visível e a aba aberta
function loop(container, renderFrame, reduced) {
  let raf = 0, visible = true, alive = true, last = performance.now();
  const tick = now => {
    const dt = Math.min(0.05, (now - last) / 1000);
    last = now;
    renderFrame(now / 1000, dt);
    if (alive && visible && !reduced && !document.hidden) raf = requestAnimationFrame(tick);
    else raf = 0;
  };
  const start = () => { if (!raf && alive) { last = performance.now(); raf = requestAnimationFrame(tick); } };
  const io = new IntersectionObserver(([e]) => { visible = e.isIntersecting; if (visible) start(); });
  io.observe(container);
  const onVis = () => { if (!document.hidden && visible) start(); };
  document.addEventListener('visibilitychange', onVis);
  return {
    kick() { if (reduced) renderFrame(performance.now() / 1000, 0); else start(); },
    stop() { alive = false; cancelAnimationFrame(raf); io.disconnect(); document.removeEventListener('visibilitychange', onVis); },
  };
}

// ======================================================================== topo: o logo em blocos 3D
function gridTexture(base, line) {
  const c = document.createElement('canvas');
  c.width = c.height = 256;
  const g = c.getContext('2d');
  g.fillStyle = base; g.fillRect(0, 0, 256, 256);
  g.strokeStyle = line; g.lineWidth = 3;
  for (let i = 0; i <= 8; i++) { const v = i * 32; g.beginPath(); g.moveTo(v, 0); g.lineTo(v, 256); g.stroke(); g.beginPath(); g.moveTo(0, v); g.lineTo(256, v); g.stroke(); }
  g.lineWidth = 10; g.strokeRect(0, 0, 256, 256);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  return t;
}

function mountHero(container, { reduced = false } = {}) {
  if (!webglOk()) return null;
  const renderer = baseRenderer(container, { alpha: true });
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(20, 1, 0.1, 200);
  camera.position.set(0, 0, 40);
  const disposables = [];
  const track = x => { disposables.push(x); return x; };
  scene.add(new THREE.HemisphereLight(0xffffff, 0x9d9a90, 1.6));
  const sun = new THREE.DirectionalLight(0xffffff, 2.2);
  sun.position.set(-6, 10, 8);
  scene.add(sun);

  const cubeGeo = track(new THREE.BoxGeometry(1, 1, 1));
  const CELLS = [[0, 0], [1, 0], [1, 1], [2, 0], [2, 1], [2, 2]];     // a escada do logo
  function stair(base, line, accentBase, accentLine) {
    const g = new THREE.Group();
    const m = track(new THREE.MeshStandardMaterial({ map: track(gridTexture(base, line)), roughness: 0.85 }));
    const ma = track(new THREE.MeshStandardMaterial({ map: track(gridTexture(accentBase, accentLine)), roughness: 0.85 }));
    CELLS.forEach(([x, y], i) => {
      const mesh = new THREE.Mesh(cubeGeo, i === CELLS.length - 1 ? ma : m);
      mesh.position.set(x - 1, y - 1, 0);
      g.add(mesh);
    });
    scene.add(g);
    return g;
  }
  const left = stair('#FF6A2C', '#D9531C', '#2E5BFF', '#1F43D6');
  const right = stair('#2E5BFF', '#1F43D6', '#FF6A2C', '#D9531C');
  left.rotation.set(0.55, 0.75, 0.05);
  right.rotation.set(0.45, -0.85, -0.05);

  let scroll = 0, sCur = 0, lastFrame = -1, halfW = 10, halfH = 6;
  const box = new THREE.Box3();
  const mouse = { x: 0, y: 0, tx: 0, ty: 0 };
  const frame = (t, dt) => {
    mouse.x += (mouse.tx - mouse.x) * Math.min(1, dt * 2.5);
    mouse.y += (mouse.ty - mouse.y) * Math.min(1, dt * 2.5);
    // depois de um tempo fora da tela, volta direto à posição (sem "girar tudo de volta")
    if (t - lastFrame > 0.3) sCur = scroll; else sCur += (scroll - sCur) * Math.min(1, dt * 5);
    lastFrame = t;
    const s = sCur;
    // o canvas é mais alto que a tela: posiciona os blocos na faixa da primeira tela
    const vh = Math.min(1, window.innerHeight / Math.max(1, container.clientHeight));
    const hh = halfH * vh, y0 = halfH - hh;
    const sz = Math.min(hh * 0.34, halfW * 0.16);
    left.scale.setScalar(sz);
    right.scale.setScalar(sz * 0.92);
    const idle = reduced ? 0 : t;
    left.rotation.set(0.55 + mouse.y * 0.12 + s * 0.3, 0.75 + Math.sin(idle * 0.35) * 0.12 + mouse.x * 0.25 + s * 0.6, 0.05);
    right.rotation.set(0.45 + mouse.y * 0.12 + s * 0.25, -0.85 + Math.sin(idle * 0.3 + 1) * 0.12 + mouse.x * 0.25 - s * 0.55, -0.05);
    left.position.set(0, y0 - hh * 0.42 - s * hh * 0.5, 0);
    right.position.set(0, y0 - hh * 0.18 - s * hh * 0.6, 0);
    // mede a largura real de cada bloco (depende da rotação) e encosta na borda: sempre "vaza" para fora da tela
    box.setFromObject(left);
    left.position.x = -halfW - box.min.x - sz * 0.45 - s * sz * 0.8;
    box.setFromObject(right);
    right.position.x = halfW - box.max.x + sz * 0.45 + s * sz * 0.8;
    renderer.render(scene, camera);
  };
  const lp = loop(container, frame, reduced);
  function resize() {
    const w = container.clientWidth || 1, h = container.clientHeight || 1;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    halfH = Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) * camera.position.z;
    halfW = halfH * camera.aspect;
    lp.kick();
  }
  const ro = new ResizeObserver(resize);
  ro.observe(container);
  const onMove = e => { mouse.tx = (e.clientX / window.innerWidth) * 2 - 1; mouse.ty = (e.clientY / window.innerHeight) * 2 - 1; };
  const onScroll = () => { scroll = Math.min(1, window.scrollY / Math.max(1, window.innerHeight)); lp.kick(); };
  if (!reduced) window.addEventListener('pointermove', onMove, { passive: true });
  window.addEventListener('scroll', onScroll, { passive: true });
  onScroll();
  resize();
  return {
    destroy() {
      lp.stop(); ro.disconnect(); window.removeEventListener('pointermove', onMove); window.removeEventListener('scroll', onScroll);
      disposables.forEach(d => d.dispose && d.dispose()); renderer.dispose(); renderer.domElement.remove();
    },
  };
}

window.Scene3D = { mountHero };
if (window.__scene3dPending) { const f = window.__scene3dPending; window.__scene3dPending = null; f(); }
