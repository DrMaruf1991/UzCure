/* UzCure loader — mounts into every [data-uz-loader] element. data-theme="dark|light" */
(function () {
var HTML = "<div data-if=\"visible\" style=\"display:contents\">\n  <div role=\"status\" aria-live=\"polite\" data-tpl-aria-label=\"{{ label }}\" data-tpl-style=\"position:fixed;inset:0;z-index:9999;display:grid;place-items:center;background:{{ bg }};backdrop-filter:blur(16px) saturate(140%);-webkit-backdrop-filter:blur(16px) saturate(140%);opacity:{{ opacity }};transition:opacity .5s ease;pointer-events:{{ pe }}\">\n    <div aria-hidden=\"true\" style=\"position:absolute;inset:0;pointer-events:none;background:radial-gradient(40% 40% at 50% 50%,rgba(51,92,255,.22),rgba(51,92,255,0) 70%)\"></div>\n    <div style=\"position:relative;display:flex;flex-direction:column;align-items:center;animation:uzlIn .45s cubic-bezier(.16,1,.3,1) both\">\n      <div data-tpl-style=\"display:flex;align-items:center;gap:2px;font-weight:500;font-size:14px;line-height:20px;color:{{ text }}\">\n        <span data-text=\"label\"></span>\n        <span style=\"animation:uzlDot 1.2s ease-in-out infinite\">.</span><span style=\"animation:uzlDot 1.2s ease-in-out .15s infinite\">.</span><span style=\"animation:uzlDot 1.2s ease-in-out .3s infinite\">.</span>\n      </div>\n      <div style=\"position:relative;margin-top:20px;width:220px;height:60px\">\n        <svg viewBox=\"0 0 220 60\" width=\"220\" height=\"60\" style=\"display:block;overflow:visible\">\n          <path d=\"M0 30 L50 30 L58 30 L64 22 L70 30 L80 30 L86 36 L94 6 L102 52 L108 30 L124 30 L136 21 L148 30 L220 30\" fill=\"none\" stroke-width=\"2\" stroke-linejoin=\"round\" stroke-linecap=\"round\" data-tpl-stroke=\"{{ track }}\"></path>\n          <path d=\"M0 30 L50 30 L58 30 L64 22 L70 30 L80 30 L86 36 L94 6 L102 52 L108 30 L124 30 L136 21 L148 30 L220 30\" fill=\"none\" stroke=\"#335CFF\" stroke-width=\"2.5\" stroke-linejoin=\"round\" stroke-linecap=\"round\" style=\"stroke-dasharray:80 340;animation:uzlTrace 1.5s linear infinite;filter:drop-shadow(0 0 6px rgba(104,149,255,.9))\"></path>\n        </svg>\n        <span style=\"position:absolute;left:94px;top:6px;width:10px;height:10px;margin:-5px 0 0 -5px;border-radius:50%;border:1.5px solid #6895FF;animation:uzlPulse 1.5s ease-out infinite\"></span>\n      </div>\n\n    </div>\n  </div>\n</div>";
class Component extends DCLogic {
  state = { hiding: false, gone: false };
  componentDidMount(){
    this.t0 = Date.now();
    if(!(this.props.auto ?? false)) return;
    const min = this.props.minDuration ?? 600;
    const done = () => { this.hideT = setTimeout(() => this.hide(), Math.max(0, min - (Date.now() - this.t0))); };
    if(document.readyState === 'complete') done();
    else { this.onLoad = done; window.addEventListener('load', this.onLoad); }
    this.safety = setTimeout(() => this.hide(), this.props.maxDuration ?? 8000);
  }
  componentWillUnmount(){ clearTimeout(this.hideT); clearTimeout(this.safety); clearTimeout(this.goneT); if(this.onLoad) window.removeEventListener('load', this.onLoad); }
  hide(){
    if(this.state.hiding) return;
    clearTimeout(this.safety);
    this.setState({ hiding: true });
    this.goneT = setTimeout(() => this.setState({ gone: true }), 520);
  }
  renderVals(){
    const light = (this.props.theme ?? 'dark') === 'light';
    return {
      visible: !this.state.gone && (this.props.show ?? true),
      opacity: this.state.hiding ? 0 : 1,
      pe: this.state.hiding ? 'none' : 'auto',
      isDark: !light, isLight: light,
      bg: light ? 'rgba(255,255,255,.62)' : 'rgba(11,26,51,.62)',
      text: light ? '#525866' : 'rgba(255,255,255,.72)',
      track: light ? '#EBEBEB' : 'rgba(255,255,255,.1)',
      label: this.props.label ?? 'Yuklanmoqda'
    };
  }
}
function start() {
  document.querySelectorAll('[data-uz-loader]').forEach(function (el) {
    el.innerHTML = HTML;
    UzMount(Component, el, Object.assign({"theme":"dark","label":"Yuklanmoqda","auto":false,"show":true,"minDuration":600,"maxDuration":8000}, { auto: el.getAttribute('data-auto') !== 'false', theme: el.getAttribute('data-theme') || 'dark', label: el.getAttribute('data-label') || 'Yuklanmoqda' }));
  });
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
