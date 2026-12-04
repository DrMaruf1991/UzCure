/* UzCure mini-runtime: DCLogic shim + declarative binder (no build step, no framework).
   Markup bindings produced by the export:
     data-text="path"            -> textContent
     data-tpl-<attr>="a {{x}} b" -> attribute interpolation (style, type, class, ...)
     data-prop-value="path"      -> input.value (not overwritten while typing)
     data-on="click:path;input:path"
     data-if="path"              -> display:contents / none
     data-for="path" data-as="item" + <template> child -> list rendering */
(function () {
  function resolve(scope, path) {
    path = String(path).trim();
    if (path === 'true') return true;
    if (path === 'false') return false;
    if (/^-?\d+(\.\d+)?$/.test(path)) return Number(path);
    return path.split('.').reduce(function (o, k) { return o == null ? undefined : o[k]; }, scope);
  }
  function interp(tpl, scope) {
    return tpl.replace(/\{\{\s*([^}]+?)\s*\}\}/g, function (_, p) { var v = resolve(scope, p); return v == null ? '' : String(v); });
  }
  function bindTree(root, scope) {
    var stack = [root];
    while (stack.length) {
      var el = stack.pop();
      if (el.nodeType !== 1) continue;
      if (el !== root && el.hasAttribute('data-for')) { renderFor(el, scope); continue; }
      if (el.tagName === 'TEMPLATE') continue;
      el.__scope = scope;
      for (var i = 0; i < el.attributes.length; i++) {
        var a = el.attributes[i], n = a.name;
        if (n.indexOf('data-tpl-') === 0) {
          var target = n.slice(9), val = interp(a.value, scope);
          if (target === 'style') { if (el.__lastStyle !== val) { el.setAttribute('style', val); el.__lastStyle = val; } }
          else if (el.getAttribute(target) !== val) el.setAttribute(target, val);
        }
      }
      if (el.hasAttribute('data-text')) { var t = resolve(scope, el.getAttribute('data-text')); t = t == null ? '' : String(t); if (el.textContent !== t) el.textContent = t; }
      if (el.hasAttribute('data-prop-value')) { var v = resolve(scope, el.getAttribute('data-prop-value')); v = v == null ? '' : String(v); if (el.value !== v) el.value = v; }
      if (el.hasAttribute('data-if')) el.style.display = resolve(scope, el.getAttribute('data-if')) ? 'contents' : 'none';
      if (el.hasAttribute('data-on') && !el.__wired) {
        el.__wired = true;
        el.getAttribute('data-on').split(';').forEach(function (pair) {
          var p = pair.split(':'); if (p.length < 2) return;
          el.addEventListener(p[0], function (e) { var fn = resolve(el.__scope, p[1]); if (typeof fn === 'function') fn(e); });
        });
      }
      for (var c = el.children.length - 1; c >= 0; c--) stack.push(el.children[c]);
    }
  }
  function renderFor(host, scope) {
    host.__scope = scope;
    var list = resolve(scope, host.getAttribute('data-for')) || [];
    var as = host.getAttribute('data-as') || 'item';
    var tpl = host.querySelector(':scope > template');
    var items = host.__items || (host.__items = []);
    while (items.length < list.length) {
      var frag = tpl.content.cloneNode(true), nodes = Array.prototype.slice.call(frag.childNodes);
      host.appendChild(frag); items.push(nodes);
    }
    while (items.length > list.length) items.pop().forEach(function (n) { n.remove(); });
    items.forEach(function (nodes, i) {
      var s = Object.create(scope); s[as] = list[i]; s.$index = i;
      nodes.forEach(function (n) { if (n.nodeType === 1) bindTree(n, s); });
    });
  }

  function DCLogic(props) { this.props = props || {}; this.state = {}; }
  DCLogic.prototype.setState = function (u, cb) {
    var patch = typeof u === 'function' ? u(this.state, this.props) : u;
    if (patch != null) { this.state = Object.assign({}, this.state, patch); this.__schedule(); }
    if (cb) setTimeout(cb, 0);
  };
  DCLogic.prototype.forceUpdate = function () { this.__schedule(); };
  DCLogic.prototype.__schedule = function () {
    var self = this;
    if (self.__pending || !self.__mounted) return;
    self.__pending = true;
    requestAnimationFrame(function () { self.__pending = false; self.__render(); if (self.componentDidUpdate) self.componentDidUpdate(); });
  };
  DCLogic.prototype.__render = function () { bindTree(this.__root, this.renderVals ? this.renderVals() : {}); };

  window.DCLogic = DCLogic;
  window.UzMount = function (Component, root, props) {
    var c = new Component(props || {});
    c.__root = root;
    c.__render();
    c.__mounted = true;
    if (c.componentDidMount) c.componentDidMount();
    return c;
  };
})();
