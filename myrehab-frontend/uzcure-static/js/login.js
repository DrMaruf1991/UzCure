(function () {
class Component extends DCLogic {
  state = { mode: 'password', step: 'form', phone: '', password: '', showPw: false, remember: true, loading: false, error: '', focus: '', code: ['', '', '', '', '', ''], timer: 0, progress: 0 };

  componentDidMount(){
    this.ecg = setInterval(() => this.drawEcg(), 16);
  }
  componentWillUnmount(){ clearInterval(this.ecg); clearInterval(this.tick); clearInterval(this.prog); clearTimeout(this.to); }

  fmtPhone(v){
    const d = v.replace(/\D/g, '').replace(/^998/, '').slice(0, 9);
    const p = [d.slice(0, 2), d.slice(2, 5), d.slice(5, 7), d.slice(7, 9)].filter(Boolean);
    return p.join(' ');
  }
  digits(){ return this.state.phone.replace(/\D/g, ''); }

  startTimer(){
    clearInterval(this.tick);
    this.setState({ timer: 59 });
    this.tick = setInterval(() => this.setState(s => { if(s.timer <= 1){ clearInterval(this.tick); return { timer: 0 }; } return { timer: s.timer - 1 }; }), 1000);
  }
  finish(){
    this.setState({ step: 'done', loading: false, progress: 0, error: '' });
    clearInterval(this.prog);
    this.prog = setInterval(() => this.setState(s => { if(s.progress >= 100){ clearInterval(this.prog); return null; } return { progress: s.progress + 2 }; }), 40);
  }

  submit(e){
    e.preventDefault();
    if(this.state.loading) return;
    if(this.digits().length !== 9) return this.setState({ error: 'Telefon raqamni to‘liq kiriting.' });
    if(this.state.mode === 'password' && this.state.password.length < 6) return this.setState({ error: 'Parol kamida 6 belgidan iborat bo‘lishi kerak.' });
    this.setState({ loading: true, error: '' });
    clearTimeout(this.to);
    this.to = setTimeout(() => {
      if(this.state.mode === 'sms'){
        this.setState({ loading: false, step: 'code', code: ['', '', '', '', '', ''] });
        this.startTimer();
        setTimeout(() => { const el = document.querySelector('[data-otp="0"]'); if(el) el.focus(); }, 60);
      } else this.finish();
    }, 900);
  }
  verify(e){
    e.preventDefault();
    if(this.state.code.join('').length !== 6) return this.setState({ error: 'Kodning barcha 6 raqamini kiriting.' });
    this.setState({ loading: true, error: '' });
    clearTimeout(this.to);
    this.to = setTimeout(() => this.finish(), 800);
  }
  setCode(i, raw){
    const v = (raw || '').replace(/\D/g, '');
    const code = this.state.code.slice();
    if(v.length > 1){
      v.slice(0, 6 - i).split('').forEach((c, k) => { code[i + k] = c; });
      this.setState({ code, error: '' });
      const nx = Math.min(5, i + v.length);
      const el = document.querySelector('[data-otp="' + nx + '"]'); if(el) el.focus();
      return;
    }
    code[i] = v;
    this.setState({ code, error: '' });
    if(v && i < 5){ const el = document.querySelector('[data-otp="' + (i + 1) + '"]'); if(el) el.focus(); }
  }

  drawEcg(){
    const cv = document.getElementById('uz-login-ecg');
    if(!cv) return;
    const r = cv.getBoundingClientRect();
    if(!r.width || !r.height) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    if(Math.abs(r.width - (this.w || 0)) > 2 || Math.abs(r.height - (this.h || 0)) > 2){
      this.w = r.width; this.h = r.height; cv.width = Math.round(r.width * dpr); cv.height = Math.round(r.height * dpr);
    }
    const ctx = cv.getContext('2d'), w = this.w, h = this.h, t = Date.now() / 1000;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const P = 280, A = Math.min(h * .12, 60), cy = h * .38, trail = w * .7, span = w + trail + 80;
    const head = (t * 210) % span - 40;
    const wave = x => { const ph = ((x % P) + P) % P / P; const b = (c, wd, a) => a * Math.exp(-((ph - c) / wd) * ((ph - c) / wd)); return b(.14, .035, .1) - b(.29, .01, .12) + b(.315, .012, 1) - b(.345, .012, .34) + b(.54, .05, .2); };
    const yAt = x => cy - wave(x) * A;
    ctx.strokeStyle = 'rgba(255,255,255,.04)'; ctx.lineWidth = 1;
    for(let gx = 0; gx < w; gx += 28){ ctx.beginPath(); ctx.moveTo(gx, 0); ctx.lineTo(gx, h); ctx.stroke(); }
    for(let gy = 0; gy < h; gy += 28){ ctx.beginPath(); ctx.moveTo(0, gy); ctx.lineTo(w, gy); ctx.stroke(); }
    ctx.strokeStyle = 'rgba(151,186,255,.08)';
    ctx.beginPath(); for(let x = 0; x <= w; x += 3){ const y = yAt(x); if(!x) ctx.moveTo(x, y); else ctx.lineTo(x, y); } ctx.stroke();
    ctx.lineWidth = 2; ctx.lineCap = 'round';
    for(let x = Math.max(0, head - trail); x < Math.min(head, w); x += 3){
      const k = (x - (head - trail)) / trail, a = Math.pow(Math.max(0, k), 1.6) * .8;
      if(a < .01) continue;
      ctx.strokeStyle = 'rgba(151,186,255,' + a.toFixed(3) + ')';
      ctx.beginPath(); ctx.moveTo(x, yAt(x)); ctx.lineTo(x + 3, yAt(x + 3)); ctx.stroke();
    }
    if(head >= 0 && head <= w){
      const hy = yAt(head), g = ctx.createRadialGradient(head, hy, 0, head, hy, 30);
      g.addColorStop(0, 'rgba(200,214,255,.7)'); g.addColorStop(1, 'rgba(200,214,255,0)');
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(head, hy, 30, 0, 6.283); ctx.fill();
      ctx.fillStyle = '#FFFFFF'; ctx.beginPath(); ctx.arc(head, hy, 2.6, 0, 6.283); ctx.fill();
    }
  }

  renderVals(){
    const s = this.state, pw = s.mode === 'password';
    const on = { bg: '#FFFFFF', c: '#0E121B', sh: '0 1px 2px rgba(14,18,27,.08)' }, off = { bg: 'transparent', c: '#525866', sh: 'none' };
    const ring = f => s.focus === f ? '0 0 0 3px rgba(51,92,255,.16)' : 'none';
    const bord = f => s.focus === f ? '#335CFF' : '#EBEBEB';
    const d = this.digits();
    return {
      isForm: s.step === 'form', isCode: s.step === 'code', isDone: s.step === 'done', isPassword: pw,
      tabPwBg: pw ? on.bg : off.bg, tabPwColor: pw ? on.c : off.c, tabPwShadow: pw ? on.sh : off.sh,
      tabSmsBg: pw ? off.bg : on.bg, tabSmsColor: pw ? off.c : on.c, tabSmsShadow: pw ? off.sh : on.sh,
      toPassword: () => this.setState({ mode: 'password', error: '' }),
      toSms: () => this.setState({ mode: 'sms', error: '' }),
      phone: s.phone, password: s.password,
      onPhone: e => this.setState({ phone: this.fmtPhone(e.target.value), error: '' }),
      onPassword: e => this.setState({ password: e.target.value, error: '' }),
      focusPhone: () => this.setState({ focus: 'phone' }), focusPw: () => this.setState({ focus: 'pw' }), blur: () => this.setState({ focus: '' }),
      phoneBorder: bord('phone'), phoneRing: ring('phone'), pwBorder: bord('pw'), pwRing: ring('pw'),
      pwType: s.showPw ? 'text' : 'password', eyeIcon: s.showPw ? 'ri-eye-off-line' : 'ri-eye-line',
      togglePw: () => this.setState(x => ({ showPw: !x.showPw })),
      toggleRemember: e => { e.preventDefault(); this.setState(x => ({ remember: !x.remember })); },
      remBg: s.remember ? '#335CFF' : '#FFFFFF', remBorder: s.remember ? '#335CFF' : '#D1D1D1', remTick: s.remember ? 1 : 0,
      forgot: e => { e.preventDefault(); this.setState({ mode: 'sms', error: '' }); },
      error: s.error, loading: s.loading,
      submitLabel: s.loading ? 'Tekshirilmoqda…' : (pw ? 'Kirish' : 'Kod olish'),
      submit: e => this.submit(e), verify: e => this.verify(e),
      phoneMasked: '+998 ' + (d.slice(0, 2) || '••') + ' ••• •• ' + (d.slice(7, 9) || '••'),
      codeCells: s.code.map((v, i) => ({
        i, v, border: v ? '#335CFF' : '#EBEBEB', ring: v ? '0 0 0 3px rgba(51,92,255,.12)' : 'none',
        onChange: e => this.setCode(i, e.target.value),
        onKey: e => { if(e.key === 'Backspace' && !s.code[i] && i > 0){ const el = document.querySelector('[data-otp="' + (i - 1) + '"]'); if(el) el.focus(); } }
      })),
      canResend: s.timer === 0, waiting: s.timer > 0, timerLabel: '0:' + String(s.timer).padStart(2, '0'),
      resend: e => { e.preventDefault(); this.startTimer(); },
      back: () => { clearInterval(this.tick); this.setState({ step: 'form', error: '', loading: false }); },
      progress: s.progress,
      reset: () => { clearInterval(this.prog); this.setState({ step: 'form', password: '', code: ['', '', '', '', '', ''], progress: 0 }); }
    };
  }
}

window.addEventListener("DOMContentLoaded", function () { UzMount(Component, document.getElementById("app"), {}); });
})();
