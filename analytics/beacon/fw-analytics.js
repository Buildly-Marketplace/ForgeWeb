/*!
 * ForgeWeb Analytics beacon (readable source; fw-analytics.min.js is the shipped copy).
 * No cookies, no localStorage/sessionStorage, no personal data.
 * Sends: site id, page path, referrer host (external only), utm_* tags, screen width.
 *
 * Configure with either data attributes on the script tag:
 *   <script defer src="/assets/js/fw-analytics.min.js"
 *           data-site="buildly" data-collector="https://fw-analytics.example.workers.dev/collect"></script>
 * or a global set before the script loads:
 *   window.FW_ANALYTICS = { site: "buildly", collector: "https://…/collect" };
 * Add data-local (or FW_ANALYTICS.local = true) to also count localhost visits while testing.
 * Call window.fwa("/virtual/path") to record an extra page view (e.g. client-side routing).
 */
(function (w, d, n) {
  var s = d.currentScript, c = w.FW_ANALYTICS || {};
  function a(k) { return s && s.getAttribute('data-' + k); }
  var site = c.site || a('site'), url = c.collector || a('collector');
  var local = c.local || (s && s.hasAttribute('data-local'));
  // Skip: unconfigured, automated browsers, and local dev unless asked.
  if (!site || !url || n.webdriver) return;
  if (!local && /^(localhost|127\.|\[::1\]|0\.0\.0\.0)/.test(location.hostname)) return;

  function send(path) {
    var l = location, q = new URLSearchParams(l.search), u = {}, r = '';
    ['source', 'medium', 'campaign', 'term', 'content'].forEach(function (k) {
      var v = q.get('utm_' + k);
      if (v) u[k] = v.slice(0, 100);
    });
    try {
      var h = new URL(d.referrer).hostname;
      if (h !== l.hostname) r = h; // host only, never the referring URL's path or query
    } catch (e) { /* no or invalid referrer */ }
    var b = JSON.stringify({ s: site, p: path || l.pathname, r: r, u: u, w: screen.width });
    // text/plain keeps this a CORS "simple" request: no preflight.
    if (!(n.sendBeacon && n.sendBeacon(url, new Blob([b], { type: 'text/plain' })))) {
      fetch(url, { method: 'POST', body: b, keepalive: true, credentials: 'omit' }).catch(function () {});
    }
  }

  if (d.visibilityState === 'prerender') {
    d.addEventListener('visibilitychange', function f() {
      if (d.visibilityState !== 'prerender') { d.removeEventListener('visibilitychange', f); send(); }
    });
  } else {
    send();
  }
  w.fwa = send;
})(window, document, navigator);
