(function () {
class Component extends DCLogic {
  state = { c0: 0, c1: 0, c2: 0, c3: 0 };

  componentDidMount(){
    const root = document.documentElement;
    if(this.props.accent){
      root.style.setProperty('--primary-base', this.props.accent);
      root.style.setProperty('--primary-darker', this.props.accent);
    }
    this.step = 0;
    this.mouse = { x: -9999, y: -9999 };
    this.pts = [];
    this.netW = 0; this.netH = 0;

    this.onClick = e => {
      const dc = document.getElementById('uz-dna');
      if(dc){ const rr = dc.getBoundingClientRect(); if(e.clientX >= rr.left && e.clientX <= rr.right && e.clientY >= rr.top && e.clientY <= rr.bottom){ (this.ripples = this.ripples || []).push({ x: e.clientX - rr.left, y: e.clientY - rr.top, t: Date.now() }); this.spinV = (this.spinV || 0) + 7; } }
      const langBtn = e.target.closest && e.target.closest('[data-lang-btn]');
      if(langBtn){ this.langOpen = !this.langOpen; this.paintLang(); return; }
      const opt = e.target.closest && e.target.closest('[data-lang-opt]');
      if(opt){ this.lang = opt.getAttribute('data-lang-opt'); this.langOpen = false; this.paintLang(); return; }
      const faq = e.target.closest && e.target.closest('[data-faq]');
      if(faq){ this.toggleFaq(faq); return; }
      if(this.langOpen){ this.langOpen = false; this.paintLang(); }
    };
    this.onKey = e => { if(e.key === 'Escape' && this.langOpen){ this.langOpen = false; this.paintLang(); } };
    this.onMove = e => {
      this.mouse.x = e.clientX; this.mouse.y = e.clientY;
    };
    this.onLeave = () => { this.mouse.x = -9999; this.mouse.y = -9999; };
    this.onScroll = this.onScroll.bind(this);

    document.addEventListener('click', this.onClick);
    document.addEventListener('keydown', this.onKey);
    window.addEventListener('pointermove', this.onMove, {passive:true});
    window.addEventListener('pointerleave', this.onLeave);
    window.addEventListener('scroll', this.onScroll, {passive:true});
    this.onResize = () => { this.fitScreen(); };
    window.addEventListener('resize', this.onResize);
    this.fitScreen();

    this.paintSteps();
    this.paintLang();
    this.onScroll();
    this.armAll();
    this.rampCounts();
  }

  componentDidUpdate(){ this.paintSteps(); this.paintLang(); this.armAll(); this.fitScreen(); }

  componentWillUnmount(){
    [this.stepTimer, this.netTimer, this.countTimer].forEach(t => clearInterval(t));
    document.removeEventListener('click', this.onClick);
    document.removeEventListener('keydown', this.onKey);
    window.removeEventListener('pointermove', this.onMove);
    window.removeEventListener('pointerleave', this.onLeave);
    window.removeEventListener('scroll', this.onScroll);
    window.removeEventListener('resize', this.onResize);
  }

  fitScreen(){
    const el = document.getElementById('uz-root');
    if(!el) return;
    const vw = window.innerWidth;
    const z = this.props.fitLarge === false || vw <= 1440 ? 1 : Math.min(vw / 1440, 2.67);
    el.style.zoom = z === 1 ? '' : String(z.toFixed(4));
  }
  armAll(){ this.armSteps(); this.armNet(); }

  /* ---------- steps ---------- */
  armSteps(){
    clearInterval(this.stepTimer);
    this.stepTimer = setInterval(() => { this.step = (this.step + 1) % 4; this.paintSteps(); }, 5200);
  }
  paintSteps(){
    const tabs = Array.prototype.slice.call(document.querySelectorAll('[data-step-tab]'));
    if(!tabs.length) return;
    const n = this.step % tabs.length;
    tabs.forEach((t,k) => { t.style.borderTopColor = k < n ? 'var(--primary-base)' : 'var(--stroke-soft-200)'; });
    document.querySelectorAll('[data-step-num]').forEach((el,k) => {
      el.style.color = k === n ? 'var(--primary-base)' : 'var(--text-soft-400)';
    });
    document.querySelectorAll('[data-step-bar]').forEach((b,k) => {
      b.style.transition = 'none';
      b.style.animation = 'none';
      if(k === n){
        b.style.width = '0%';
        void b.offsetWidth;
        b.style.animation = 'uzprog 5200ms linear forwards';
      } else {
        b.style.width = k < n ? '100%' : '0%';
      }
    });
  }

  /* ---------- language ---------- */
  paintLang(){
    const menu = document.querySelector('[data-lang-menu]');
    const btn = document.querySelector('[data-lang-btn]');
    if(!menu || !btn) return;
    const chev = document.querySelector('[data-lang-chev]');
    const label = document.querySelector('[data-lang-label]');
    if(label && this.lang) label.textContent = this.lang;
    const current = label ? label.textContent : '';
    const open = !!this.langOpen;
    menu.style.opacity = open ? '1' : '0';
    menu.style.visibility = open ? 'visible' : 'hidden';
    menu.style.transform = open ? 'translateY(0) scale(1)' : 'translateY(-6px) scale(.98)';
    if(chev) chev.style.transform = open ? 'rotate(180deg)' : 'none';
    btn.style.borderColor = open ? 'var(--primary-base)' : 'rgba(127,127,127,.34)';
    document.querySelectorAll('[data-lang-opt]').forEach(o => {
      const on = o.getAttribute('data-lang-opt') === current;
      o.style.background = on ? 'var(--bg-weak-50)' : 'transparent';
      const c = o.querySelector('[data-lang-check]');
      if(c) c.style.opacity = on ? '1' : '0';
    });
  }

  /* ---------- faq ---------- */
  toggleFaq(btn){
    const wrap = btn.parentElement;
    const body = wrap && wrap.querySelector('[data-faq-body]');
    const ic = btn.querySelector('[data-faq-ic]');
    const isOpen = body && body.style.maxHeight && body.style.maxHeight !== '0px';
    document.querySelectorAll('[data-faq-body]').forEach(b => { b.style.maxHeight = '0px'; b.style.opacity = '0'; });
    document.querySelectorAll('[data-faq-ic]').forEach(i => { i.style.transform = 'rotate(0deg)'; });
    if(!isOpen && body){
      body.style.maxHeight = (body.scrollHeight + 24) + 'px';
      body.style.opacity = '1';
      if(ic) ic.style.transform = 'rotate(45deg)';
    }
  }

  /* ---------- hero role list (if present) ---------- */
  armNet(){
    clearInterval(this.netTimer);
    this.netTimer = setInterval(() => { this.tickNet(); this.tickCta(); }, 16);
    this.tickNet();
  }
  buildNet(w, h){
    this.netW = w; this.netH = h;
    const pts = [];
    const S = 200, R = 56;
    for(let k = 0; k < 2; k++){
      for(let i = 0; i < S; i++){
        for(let j = 0; j < 2; j++) pts.push({ kind: k, u: i / (S - 1), s: 0, ox: (Math.random() - .5) * 5, oy: (Math.random() - .5) * 5 });
      }
    }
    for(let i = 0; i < R; i++){
      for(let j = 1; j < 9; j++) pts.push({ kind: 2, u: (i + .5) / R, s: j / 9, ox: (Math.random() - .5) * 3, oy: (Math.random() - .5) * 3 });
    }
    for(let i = 0; i < 70; i++) pts.push({ kind: 3, u: Math.random(), s: Math.random(), ox: 0, oy: 0, fx: Math.random(), fy: Math.random(), sp: .2 + Math.random() * .6 });
    pts.forEach(p => { p.x = Math.random() * w; p.y = Math.random() * h; p.vx = 0; p.vy = 0; });
    this.pts = pts;
    this.netT0 = Date.now();
  }
  tickNet(){
    const cv = document.getElementById('uz-dna');
    if(!cv) return;
    const narrow = window.innerWidth < 900;
    cv.style.opacity = narrow ? '.4' : '1';
    const r = cv.getBoundingClientRect();
    if(!r.width || !r.height) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    if(Math.abs(r.width - this.netW) > 2 || Math.abs(r.height - this.netH) > 2 || !this.pts.length){
      cv.width = Math.round(r.width * dpr);
      cv.height = Math.round(r.height * dpr);
      this.buildNet(r.width, r.height);
    }
    const ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const w = this.netW, h = this.netH;
    const t = (Date.now() - this.netT0) / 1000;
    const dStyle = this.props.dnaStyle || 'Ritm';
    if(dStyle === 'Ritm'){ this.drawEcg(ctx, w, h, t, r, narrow); return; }
    if(dStyle === 'Molekula'){ this.drawDna3(ctx, w, h, t, r, narrow); return; }
    if(dStyle === 'Super'){ this.drawDna2(ctx, w, h, t, r, narrow); return; }
    const L = Math.sqrt(w * w + h * h) * 1.15;
    const ang = -0.36 + Math.sin(t * .15) * .04;
    const ux = Math.cos(ang), uy = Math.sin(ang), nx = -uy, ny = ux;
    const ccx = w * .56 + Math.sin(t * .2) * 20, ccy = h * .55 + Math.cos(t * .17) * 14;
    const A = Math.min(h * .15, 96);
    const turns = L / 300, rot = t * .9, flow = t * .05;
    const mx = this.mouse.x - r.left, my = this.mouse.y - r.top;
    const ramp = Math.min(1, t / 2.2);
    const strand = (u, k) => {
      const ph = (u + flow) * turns * Math.PI * 2 + rot + k * Math.PI;
      const along = (u - .5) * L, off = A * Math.sin(ph);
      return { x: ccx + ux * along + nx * off, y: ccy + uy * along + ny * off, z: Math.cos(ph) };
    };
    const fadeX = x => narrow ? 1 : Math.max(.28, Math.min(1, (x / w - .22) / .4));
    ctx.clearRect(0, 0, w, h);
    ctx.globalCompositeOperation = 'lighter';
    this.pts.forEach(p => {
      let tx, ty, tz;
      if(p.kind < 2){ const q = strand(p.u, p.kind); tx = q.x; ty = q.y; tz = q.z; }
      else if(p.kind === 2){
        const a0 = strand(p.u, 0), a1 = strand(p.u, 1);
        tx = a0.x + (a1.x - a0.x) * p.s; ty = a0.y + (a1.y - a0.y) * p.s; tz = a0.z + (a1.z - a0.z) * p.s;
      } else {
        tx = (p.fx * w + Math.sin(t * p.sp + p.u * 9) * 30 + w) % w;
        ty = (p.fy * h - t * 14 * p.sp + h * 4) % h;
        tz = -.6;
      }
      tx += p.ox; ty += p.oy;
      const k = p.kind === 3 ? .02 : .012 + .03 * ramp;
      p.vx += (tx - p.x) * k; p.vy += (ty - p.y) * k;
      const dx = p.x - mx, dy = p.y - my, d = Math.sqrt(dx * dx + dy * dy);
      if(d < 110 && d > .5){ const f = (1 - d / 110) * 2.2; p.vx += dx / d * f; p.vy += dy / d * f; }
      p.vx *= .84; p.vy *= .84;
      if(p.kind === 3 && Math.abs(tx - p.x) > w * .5){ p.x = tx; p.vx = 0; }
      if(p.kind === 3 && Math.abs(ty - p.y) > h * .5){ p.y = ty; p.vy = 0; }
      p.x += p.vx; p.y += p.vy;
      const depth = (tz + 1) / 2, fx = fadeX(p.x);
      let size, alpha, col;
      if(p.kind < 2){ size = .8 + depth * 1.8; alpha = .25 + depth * .75; col = depth > .5 ? '157,180,255' : '51,92,255'; }
      else if(p.kind === 2){ size = .6 + depth * 1.1; alpha = .15 + depth * .45; col = '124,156,255'; }
      else { size = .6; alpha = .22; col = '157,180,255'; }
      ctx.fillStyle = 'rgba(' + col + ',' + (alpha * fx).toFixed(3) + ')';
      ctx.beginPath(); ctx.arc(p.x, p.y, size, 0, Math.PI * 2); ctx.fill();
    });
    ctx.globalCompositeOperation = 'source-over';
  }

  drawEcg(ctx, w, h, t, r, narrow){
    ctx.clearRect(0, 0, w, h);
    const P = 300, speed = 230, A = Math.min(h * .13, 64), cy = h * (narrow ? .7 : .78);
    const trail = w * .6, span = w + trail + 80;
    const head = (t * speed) % span - 40;
    const wave = x => {
      const ph = ((x % P) + P) % P / P;
      const bump = (c, wd, amp) => amp * Math.exp(-((ph - c) / wd) * ((ph - c) / wd));
      return bump(.14, .035, .1) - bump(.29, .01, .12) + bump(.315, .012, 1) - bump(.345, .012, .34) + bump(.54, .05, .2);
    };
    const yAt = x => cy - wave(x) * A;
    const fade = x => narrow ? 1 : Math.max(.3, Math.min(1, (Math.abs(x / w - .5) - .12) / .26));
    ctx.lineJoin = 'round'; ctx.lineCap = 'round';
    ctx.strokeStyle = 'rgba(151,186,255,.06)'; ctx.lineWidth = 1;
    ctx.beginPath();
    for(let x = 0; x <= w; x += 3){ const y = yAt(x); if(x === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y); }
    ctx.stroke();
    const step = 3, x0 = Math.max(0, head - trail);
    ctx.lineWidth = 1.8;
    for(let x = x0; x < Math.min(head, w); x += step){
      const k = (x - (head - trail)) / trail;
      const a = Math.pow(Math.max(0, k), 1.6) * .55 * fade(x);
      if(a < .01) continue;
      ctx.strokeStyle = 'rgba(151,186,255,' + a.toFixed(3) + ')';
      ctx.beginPath(); ctx.moveTo(x, yAt(x)); ctx.lineTo(x + step, yAt(x + step)); ctx.stroke();
    }
    if(head >= 0 && head <= w){
      const hy = yAt(head), fa = fade(head);
      const g = ctx.createRadialGradient(head, hy, 0, head, hy, 26);
      g.addColorStop(0, 'rgba(200,214,255,' + (.55 * fa).toFixed(3) + ')'); g.addColorStop(1, 'rgba(200,214,255,0)');
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(head, hy, 26, 0, 6.283); ctx.fill();
      ctx.fillStyle = 'rgba(255,255,255,' + (.85 * fa).toFixed(3) + ')';
      ctx.beginPath(); ctx.arc(head, hy, 2.4, 0, 6.283); ctx.fill();
      const ph = ((head % P) + P) % P / P;
      if(ph > .3 && ph < .33 && (!this.beat || t - this.beat.t > .5)) this.beat = { x: head, y: cy - A, t };
    }
    if(this.beat){
      const k = (t - this.beat.t) / 1.4;
      if(k < 1){
        const rr = 10 + k * 120, fa = fade(this.beat.x);
        ctx.strokeStyle = 'rgba(151,186,255,' + ((1 - k) * .28 * fa).toFixed(3) + ')'; ctx.lineWidth = 1;
        ctx.beginPath(); ctx.arc(this.beat.x, this.beat.y, rr, 0, 6.283); ctx.stroke();
      }
    }
  }
  drawDna3(ctx, w, h, t, r, narrow){
    const rx = this.mouse.x - r.left, ry = this.mouse.y - r.top;
    const inside = rx >= 0 && ry >= 0 && rx <= w && ry <= h;
    if(!this.m3) this.m3 = { tilt: .38, pitch: 0, rot: 0, last: t };
    const m = this.m3, dt = Math.min(.05, Math.max(0, t - m.last)); m.last = t;
    const cx = narrow ? w * .5 : w * .75, cy = h * .52;
    const tiltT = .38 + (inside ? (rx / w - .5) * .5 : 0);
    const pitchT = inside ? (ry / h - .5) * .8 : 0;
    m.tilt += (tiltT - m.tilt) * .06; m.pitch += (pitchT - m.pitch) * .06;
    this.spinV = (this.spinV || 0) * .95;
    m.rot += dt * (2.1 + this.spinV);
    const H = Math.min(h * .74, 500), A = Math.min(w * .06, 50), turns = 2, n = 24;
    const ct = Math.cos(m.tilt), st = Math.sin(m.tilt), cp = Math.cos(m.pitch), sp = Math.sin(m.pitch);
    const proj = (x, y, z) => {
      const y2 = y * cp - z * sp, z2 = y * sp + z * cp;
      const f = 1 + z2 / 520;
      return { x: cx + (x * ct - y2 * st) * f, y: cy + (x * st + y2 * ct) * f, z: z2, f };
    };
    ctx.clearRect(0, 0, w, h);
    const glow = ctx.createRadialGradient(cx, cy, 0, cx, cy, H * .62);
    glow.addColorStop(0, 'rgba(51,92,255,.22)'); glow.addColorStop(1, 'rgba(51,92,255,0)');
    ctx.fillStyle = glow; ctx.beginPath(); ctx.arc(cx, cy, H * .62, 0, 6.283); ctx.fill();
    ctx.globalCompositeOperation = 'lighter';
    if(!this.orb){ this.orb = []; for(let i = 0; i < 46; i++) this.orb.push({ a: Math.random() * 6.28, rr: .55 + Math.random() * .6, sp: (.6 + Math.random() * 1.4) * (Math.random() < .5 ? -1 : 1), e: .25 + Math.random() * .3, s: .6 + Math.random() * 1.2 }); }
    this.orb.forEach(o => {
      o.a += dt * o.sp;
      const ox = Math.cos(o.a) * H * .5 * o.rr, oy = Math.sin(o.a) * H * .5 * o.rr * o.e;
      const x = cx + ox * Math.cos(m.tilt + 1.2) - oy * Math.sin(m.tilt + 1.2), y = cy + ox * Math.sin(m.tilt + 1.2) + oy * Math.cos(m.tilt + 1.2);
      const a = .18 + .3 * (Math.sin(o.a) * .5 + .5);
      ctx.fillStyle = 'rgba(157,180,255,' + a.toFixed(3) + ')';
      ctx.beginPath(); ctx.arc(x, y, o.s, 0, 6.283); ctx.fill();
    });
    ctx.globalCompositeOperation = 'source-over';
    const items = [], sa = [], sb = [];
    for(let i = 0; i < n; i++){
      const u = i / (n - 1), along = (u - .5) * H, ph = u * turns * 6.283 + m.rot;
      const pa = proj(A * Math.sin(ph), along, A * Math.cos(ph));
      const pb = proj(-A * Math.sin(ph), along, -A * Math.cos(ph));
      sa.push(pa); sb.push(pb);
      items.push({ k: 'stick', a: pa, b: pb, z: (pa.z + pb.z) / 2, i });
      items.push({ k: 'ball', p: pa, z: pa.z, c: [51,92,255] });
      items.push({ k: 'ball', p: pb, z: pb.z, c: [104,149,255] });
    }
    for(let i = 1; i < n; i++){
      items.push({ k: 'bone', a: sa[i - 1], b: sa[i], z: (sa[i - 1].z + sa[i].z) / 2 - 1 });
      items.push({ k: 'bone', a: sb[i - 1], b: sb[i], z: (sb[i - 1].z + sb[i].z) / 2 - 1 });
    }
    items.sort((p, q) => p.z - q.z);
    const dep = z => Math.max(0, Math.min(1, (z + A) / (2 * A)));
    items.forEach(it => {
      if(it.k === 'bone'){
        const d = dep(it.z);
        ctx.strokeStyle = 'rgba(151,186,255,' + (.18 + .5 * d).toFixed(3) + ')';
        ctx.lineWidth = 2 + d * 1.5;
        ctx.beginPath(); ctx.moveTo(it.a.x, it.a.y); ctx.lineTo(it.b.x, it.b.y); ctx.stroke();
      } else if(it.k === 'stick'){
        const d = dep(it.z), mx = (it.a.x + it.b.x) / 2, my = (it.a.y + it.b.y) / 2;
        ctx.lineCap = 'round'; ctx.lineWidth = 2.6 + d * 1.6;
        ctx.strokeStyle = 'rgba(255,255,255,' + (.15 + .55 * d).toFixed(3) + ')';
        ctx.beginPath(); ctx.moveTo(it.a.x, it.a.y); ctx.lineTo(mx, my); ctx.stroke();
        ctx.strokeStyle = (it.i % 2 ? 'rgba(151,186,255,' : 'rgba(51,92,255,') + (.25 + .6 * d).toFixed(3) + ')';
        ctx.beginPath(); ctx.moveTo(mx, my); ctx.lineTo(it.b.x, it.b.y); ctx.stroke();
      } else {
        const p = it.p, d = dep(it.z);
        const hov = inside ? Math.max(0, 1 - Math.hypot(p.x - rx, p.y - ry) / 70) : 0;
        const rad = (4.5 + d * 3.5) * p.f * (1 + hov * .7);
        const g = ctx.createRadialGradient(p.x - rad * .35, p.y - rad * .4, rad * .1, p.x, p.y, rad);
        const c = it.c, al = .35 + .65 * d;
        g.addColorStop(0, 'rgba(255,255,255,' + al.toFixed(3) + ')');
        g.addColorStop(.35, 'rgba(' + c[0] + ',' + c[1] + ',' + c[2] + ',' + al.toFixed(3) + ')');
        g.addColorStop(1, 'rgba(18,35,104,' + al.toFixed(3) + ')');
        ctx.fillStyle = g; ctx.beginPath(); ctx.arc(p.x, p.y, rad, 0, 6.283); ctx.fill();
        if(hov > .05){
          ctx.strokeStyle = 'rgba(157,180,255,' + (hov * .8).toFixed(3) + ')'; ctx.lineWidth = 1.2;
          ctx.beginPath(); ctx.arc(p.x, p.y, rad + 5 + hov * 4, 0, 6.283); ctx.stroke();
        }
      }
    });
  }
  drawDna2(ctx, w, h, t, r, narrow){
    const rx = this.mouse.x - r.left, ry = this.mouse.y - r.top;
    const inside = rx >= 0 && ry >= 0 && rx <= w && ry <= h;
    if(!this.sm) this.sm = { x: w * .7, y: h * .5, a: 0 };
    const sm = this.sm;
    if(inside){ sm.x += (rx - sm.x) * .12; sm.y += (ry - sm.y) * .12; }
    sm.a += ((inside ? 1 : 0) - sm.a) * .06;
    ctx.clearRect(0, 0, w, h);
    const fadeX = x => narrow ? 1 : Math.max(.22, Math.min(1, (x / w - .2) / .42));
    if(!this.dust){ this.dust = []; for(let i = 0; i < 130; i++) this.dust.push({ x: Math.random(), y: Math.random(), z: .2 + Math.random() * .8, p: Math.random() * 6.28 }); }
    ctx.globalCompositeOperation = 'lighter';
    const pxm = sm.x / w - .5, pym = sm.y / h - .5;
    this.dust.forEach(d => {
      const x = ((d.x * w + t * 8 * d.z - pxm * 34 * d.z) % w + w) % w;
      const y = ((d.y * h + Math.sin(t * .5 + d.p) * 10 - pym * 22 * d.z) % h + h) % h;
      const a = (.08 + .25 * d.z) * (.6 + .4 * Math.sin(t * 1.5 + d.p)) * fadeX(x);
      ctx.fillStyle = 'rgba(157,180,255,' + a.toFixed(3) + ')';
      ctx.beginPath(); ctx.arc(x, y, .5 + d.z, 0, 6.283); ctx.fill();
    });
    const now = Date.now();
    this.ripples = (this.ripples || []).filter(q => now - q.t < 1800);
    const layers = [
      { cy: .24, A: .06, tilt: -.08, sc: .55, al: .35, sp: .6, ph: 1.3 },
      { cy: .86, A: .055, tilt: -.14, sc: .5, al: .3, sp: .7, ph: 2.1 },
      { cy: .56, A: .13, tilt: -.2, sc: 1, al: 1, sp: .9, ph: 0 }
    ];
    layers.forEach(L => this.drawHelix(ctx, w, h, t, L, sm, now, fadeX));
    if(sm.a > .02){
      const R = 58 + Math.sin(t * 3) * 5;
      const g = ctx.createRadialGradient(sm.x, sm.y, 0, sm.x, sm.y, R * 2.4);
      g.addColorStop(0, 'rgba(51,92,255,' + (.22 * sm.a).toFixed(3) + ')'); g.addColorStop(1, 'rgba(51,92,255,0)');
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(sm.x, sm.y, R * 2.4, 0, 6.283); ctx.fill();
      ctx.strokeStyle = 'rgba(157,180,255,' + (.35 * sm.a).toFixed(3) + ')'; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.arc(sm.x, sm.y, R, 0, 6.283); ctx.stroke();
      for(let i = 0; i < 24; i++){
        const an = i / 24 * 6.283 + t * .6, r1 = R + 6, r2 = R + (i % 6 === 0 ? 16 : 10);
        ctx.beginPath(); ctx.moveTo(sm.x + Math.cos(an) * r1, sm.y + Math.sin(an) * r1); ctx.lineTo(sm.x + Math.cos(an) * r2, sm.y + Math.sin(an) * r2); ctx.stroke();
      }
    }
    this.ripples.forEach(q => {
      const k = (now - q.t) / 1800, rr = 20 + k * 420;
      ctx.strokeStyle = 'rgba(157,180,255,' + ((1 - k) * .5).toFixed(3) + ')'; ctx.lineWidth = 1.5 * (1 - k) + .3;
      ctx.beginPath(); ctx.arc(q.x, q.y, rr, 0, 6.283); ctx.stroke();
    });
    ctx.globalCompositeOperation = 'source-over';
  }
  drawHelix(ctx, w, h, t, L, sm, now, fadeX){
    const N = Math.round(w / (7 / L.sc)), len = w * 1.3;
    const A = h * L.A, turns = len / (260 * L.sc);
    const ct = Math.cos(L.tilt), st = Math.sin(L.tilt), nx = -st, ny = ct;
    const cxm = w * .5, cym = h * L.cy;
    const pts = [];
    for(let i = 0; i <= N; i++){
      const u = i / N, along = (u - .5) * len;
      const bx = cxm + along * ct, by = cym + along * st;
      const dx = bx - sm.x, dy = by - sm.y;
      let inf = Math.exp(-(dx * dx + dy * dy) / 22500) * sm.a * L.sc;
      this.ripples.forEach(q => {
        const k = (now - q.t) / 1800, rr = 20 + k * 420;
        const d = Math.sqrt((bx - q.x) * (bx - q.x) + (by - q.y) * (by - q.y));
        inf += Math.exp(-((d - rr) / 40) * ((d - rr) / 40)) * (1 - k) * .9;
      });
      inf = Math.min(1.2, inf);
      const ph = u * turns * 6.283 + t * L.sp + L.ph, amp = A * (1 + inf * 1.1);
      const s0 = Math.sin(ph);
      pts.push({ ax: bx + nx * amp * s0, ay: by + ny * amp * s0, az: Math.cos(ph), bx: bx - nx * amp * s0, by: by - ny * amp * s0, bz: -Math.cos(ph), inf });
    }
    ctx.lineWidth = 1.2 * L.sc + .3;
    for(let s = 0; s < 2; s++){
      for(let i = 1; i < pts.length; i++){
        const p = pts[i - 1], q = pts[i];
        const x1 = s ? p.bx : p.ax, y1 = s ? p.by : p.ay, x2 = s ? q.bx : q.ax, y2 = s ? q.by : q.ay, z = s ? q.bz : q.az;
        const dep = (z + 1) / 2, a = (.08 + .4 * dep + .4 * q.inf) * L.al * fadeX(x2);
        ctx.strokeStyle = 'rgba(' + (dep > .5 ? '157,180,255' : '51,92,255') + ',' + Math.min(1, a).toFixed(3) + ')';
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      }
    }
    const step = Math.max(3, Math.round(5 / L.sc));
    ctx.lineWidth = .8 * L.sc + .2;
    for(let i = 0; i < pts.length; i += step){
      const p = pts[i], gap = Math.min(.9, p.inf * .9);
      const mx = (p.ax + p.bx) / 2, my = (p.ay + p.by) / 2;
      const a = (.14 + .3 * Math.abs(p.az)) * L.al * fadeX(mx) * (1 + p.inf);
      const h1x = p.ax + (mx - p.ax) * (1 - gap), h1y = p.ay + (my - p.ay) * (1 - gap);
      const h2x = p.bx + (mx - p.bx) * (1 - gap), h2y = p.by + (my - p.by) * (1 - gap);
      ctx.strokeStyle = 'rgba(124,156,255,' + Math.min(1, a).toFixed(3) + ')';
      ctx.beginPath(); ctx.moveTo(p.ax, p.ay); ctx.lineTo(h1x, h1y); ctx.stroke();
      ctx.strokeStyle = 'rgba(255,255,255,' + Math.min(1, a * .8).toFixed(3) + ')';
      ctx.beginPath(); ctx.moveTo(p.bx, p.by); ctx.lineTo(h2x, h2y); ctx.stroke();
      if(gap > .15){
        const off = Math.sin(t * 4 + i) * 7 * gap, rad = 1.4 * L.sc + .4;
        ctx.fillStyle = 'rgba(157,180,255,' + (gap * L.al * .85).toFixed(3) + ')';
        ctx.beginPath(); ctx.arc(h1x + off, h1y - off, rad, 0, 6.283); ctx.fill();
        ctx.beginPath(); ctx.arc(h2x - off, h2y + off, rad, 0, 6.283); ctx.fill();
      }
    }
    for(let i = 0; i < pts.length; i += 2){
      const p = pts[i];
      for(let s = 0; s < 2; s++){
        const x = s ? p.bx : p.ax, y = s ? p.by : p.ay, dep = ((s ? p.bz : p.az) + 1) / 2;
        const a = (.2 + .8 * dep) * L.al * fadeX(x) * (1 + p.inf * .6), sz = (.6 + dep * 1.6) * L.sc + p.inf * 1.6;
        ctx.fillStyle = 'rgba(' + (dep > .5 ? '200,214,255' : '51,92,255') + ',' + Math.min(1, a).toFixed(3) + ')';
        ctx.beginPath(); ctx.arc(x, y, sz, 0, 6.283); ctx.fill();
      }
    }
  }

  tickCta(){
    const cv = document.getElementById('uz-cta');
    if(!cv) return;
    const r = cv.getBoundingClientRect();
    if(!r.width || !r.height || r.bottom < 0 || r.top > window.innerHeight) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    if(Math.abs(r.width - (this.ctaW || 0)) > 2 || Math.abs(r.height - (this.ctaH || 0)) > 2){
      this.ctaW = r.width; this.ctaH = r.height;
      cv.width = Math.round(r.width * dpr); cv.height = Math.round(r.height * dpr);
    }
    const ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const w = this.ctaW, h = this.ctaH, t = Date.now() / 1000;
    const rx = this.mouse.x - r.left, ry = this.mouse.y - r.top;
    const inside = rx >= 0 && ry >= 0 && rx <= w && ry <= h;
    if(!this.cm) this.cm = { x: w / 2, y: h / 2, a: 0 };
    const cm = this.cm;
    if(inside){ cm.x += (rx - cm.x) * .1; cm.y += (ry - cm.y) * .1; }
    cm.a += ((inside ? 1 : 0) - cm.a) * .06;
    ctx.clearRect(0, 0, w, h);
    const L = 26, mid = (L - 1) / 2;
    const yAt = (x, j) => {
      const base = h * .5 + (j - mid) * (h * .011);
      let y = base + Math.sin(x * .0055 + t * .7 + j * .11) * h * .2 + Math.sin(x * .012 - t * 1.05 + j * .05) * h * .06;
      const g = Math.exp(-((x - cm.x) / 170) * ((x - cm.x) / 170));
      y += (cm.y - y) * g * .38 * cm.a;
      return y;
    };
    ctx.lineWidth = 1;
    for(let j = 0; j < L; j++){
      const a = .05 + .16 * (1 - Math.abs(j - mid) / mid);
      ctx.strokeStyle = 'rgba(255,255,255,' + a.toFixed(3) + ')';
      ctx.beginPath();
      for(let x = -10; x <= w + 10; x += 10){ const y = yAt(x, j); if(x === -10) ctx.moveTo(x, y); else ctx.lineTo(x, y); }
      ctx.stroke();
    }
    ctx.globalCompositeOperation = 'lighter';
    for(let k = 0; k < 5; k++){
      const j = Math.round(mid + (k - 2) * 4.5);
      const x = ((t * (70 + k * 18) + k * 260) % (w + 80)) - 40, y = yAt(x, j);
      const g = ctx.createRadialGradient(x, y, 0, x, y, 16);
      g.addColorStop(0, 'rgba(255,255,255,.85)'); g.addColorStop(1, 'rgba(255,255,255,0)');
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(x, y, 16, 0, 6.283); ctx.fill();
    }
    if(cm.a > .02){
      const g = ctx.createRadialGradient(cm.x, cm.y, 0, cm.x, cm.y, 180);
      g.addColorStop(0, 'rgba(255,255,255,' + (.16 * cm.a).toFixed(3) + ')'); g.addColorStop(1, 'rgba(255,255,255,0)');
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(cm.x, cm.y, 180, 0, 6.283); ctx.fill();
    }
    ctx.globalCompositeOperation = 'source-over';
  }

  /* ---------- counters ---------- */
  rampCounts(){
    const targets = [7,6,4,5];
    const t0 = Date.now(), dur = 900;
    clearInterval(this.countTimer);
    this.countTimer = setInterval(() => {
      const p = Math.min(1, (Date.now() - t0) / dur), e = 1 - Math.pow(1 - p, 3);
      const next = {};
      targets.forEach((t,k) => { next['c' + k] = Math.round(t * e); });
      this.setState(next);
      if(p >= 1) clearInterval(this.countTimer);
    }, 40);
  }

  onScroll(){
    const y = window.scrollY || window.pageYOffset || 0;
    const hh = (document.documentElement.scrollHeight - window.innerHeight) || 1;
    const bar = document.getElementById('uz-bar');
    if(bar) bar.style.transform = 'scaleX(' + Math.max(0, Math.min(1, y / hh)) + ')';
    const nav = document.getElementById('uz-nav');
    if(nav){
      const on = y > 12;
      nav.style.background = on ? 'rgba(255,255,255,.96)' : 'rgba(255,255,255,0)';
      nav.style.borderBottomColor = on ? 'var(--stroke-soft-200)' : 'transparent';
      nav.style.boxShadow = on ? 'var(--shadow-sm)' : 'none';
      nav.style.backdropFilter = on ? 'blur(14px)' : 'none';
      nav.style.color = on ? 'var(--text-strong-950)' : '#FFFFFF';
      const l = nav.querySelector('[data-logo-light]'), d = nav.querySelector('[data-logo-dark]');
      if(l) l.style.opacity = on ? '0' : '1';
      if(d) d.style.opacity = on ? '1' : '0';
    }
  }

  renderVals(){ const s = this.state; return { c0: s.c0, c1: s.c1, c2: s.c2, c3: s.c3 }; }
}

window.addEventListener("DOMContentLoaded", function () { UzMount(Component, document.getElementById("app"), {"accent":"#335CFF","showGrid":true,"fitLarge":true,"autoCycle":true,"dnaStyle":"Ritm"}); });
})();
