/* EDUWatch shared helpers + app-shell behaviour (no inline scripts: CSP script-src 'self'). */
(function () {
  'use strict';
  var meta = document.querySelector('meta[name="csrf-token"]');
  var csrf = meta ? meta.getAttribute('content') : '';
  var socket = null;

  function api(url, options) {
    options = options || {};
    var headers = Object.assign({ 'X-CSRF-Token': csrf, 'Accept': 'application/json' }, options.headers || {});
    var body = options.body;
    if (body && typeof body !== 'string' && !(body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(body);
    }
    return fetch(url, { method: options.method || 'GET', headers: headers, body: body, credentials: 'same-origin' })
      .catch(function () {
        throw new Error('Cannot reach EDUWatch right now. Check your internet connection and try again.');
      })
      .then(function (res) {
        var ct = res.headers.get('Content-Type') || '';
        var parse = ct.indexOf('json') >= 0 ? res.json() : res.text();
        return parse.catch(function () { return {}; }).then(function (data) {
          if (res.status === 401) { window.location.href = '/login?next=' + encodeURIComponent(location.pathname); }
          if (!res.ok) {
            var plain = res.status >= 500 ? 'Something went wrong on the server. Please try again.'
              : res.status === 403 ? 'You do not have permission to do that.'
              : res.status === 404 ? 'That was not found. It may have been removed.'
              : res.status === 413 ? 'That file is too large.' : 'That did not work. Please try again.';
            var err = new Error((data && typeof data.error === 'string' && data.error) || plain);
            err.status = res.status; err.data = data; throw err;
          }
          return data;
        });
      });
  }

  function getSocket() {
    if (!socket && window.io) socket = io({ transports: ['websocket', 'polling'] });
    return socket;
  }

  function cameraError(err) {
    if (!window.isSecureContext) {
      return 'The camera only works on https:// links or http://localhost. Open EDUWatch through its https link.';
    }
    if (err && err.name === 'NotAllowedError') return 'Camera permission denied. Allow the camera and microphone in the browser address bar, then reload.';
    if (err && err.name === 'NotFoundError') return 'No camera or microphone was found on this device.';
    if (err && err.name === 'NotReadableError') return 'The camera is being used by another app (Zoom, Teams, another tab). Close it and reload.';
    if (err && err.name === 'OverconstrainedError') return 'The selected camera does not support this resolution.';
    if (window.console) console.warn('camera error', err);                 // details for the browser console only
    return 'Could not start the camera or microphone. Close other apps using it and reload the page.';
  }

  function el(tag, attrs, children) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === 'class') e.className = attrs[k];
      else if (k === 'text') e.textContent = attrs[k];
      else e.setAttribute(k, attrs[k]);
    });
    (children || []).forEach(function (c) { e.appendChild(typeof c === 'string' ? document.createTextNode(c) : c); });
    return e;
  }

  function toast(title, body, link, kind) {
    var box = document.getElementById('toasts');
    if (!box) return;
    var t = el(link ? 'a' : 'div', { class: 'toast' + (kind ? ' ' + kind : '') });
    if (link) t.setAttribute('href', link);
    t.appendChild(el('strong', { text: title }));
    if (body) t.appendChild(document.createTextNode(body));
    box.appendChild(t);
    setTimeout(function () { t.remove(); }, 6000);
  }

  function setBadge(id, n) {
    var b = document.getElementById(id);
    if (!b) return;
    b.textContent = n > 99 ? '99+' : String(n);
    b.hidden = !n;
  }

  function bump(id, delta) {
    var b = document.getElementById(id);
    if (!b) return;
    setBadge(id, Math.max(0, (parseInt(b.textContent, 10) || 0) + delta));
  }

  // ---------- confirmations, copy buttons, password toggles ----------
  document.addEventListener('submit', function (e) {
    var msg = e.target.getAttribute && e.target.getAttribute('data-confirm');
    if (msg && !window.confirm(msg)) e.preventDefault();
  });
  // selects that open their choice at once, range sliders that show their value
  document.addEventListener('change', function (e) {
    var t = e.target;
    if (t.matches && t.matches('select[data-autosubmit]') && t.form) t.form.submit();
  });
  document.addEventListener('input', function (e) {
    var t = e.target, out = t.getAttribute && t.getAttribute('data-out');
    if (out && document.getElementById(out)) document.getElementById(out).textContent = t.value;
  });
  document.addEventListener('click', function (e) {
    var copy = e.target.closest && e.target.closest('[data-copy]');
    if (copy && navigator.clipboard) {
      navigator.clipboard.writeText(copy.getAttribute('data-copy')).then(function () { toast('Copied', 'Link copied to the clipboard.'); });
    }
    var pw = e.target.closest && e.target.closest('[data-toggle-pw]');
    if (pw) {
      var input = document.getElementById(pw.getAttribute('data-toggle-pw'));
      var show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      pw.textContent = show ? 'Hide' : 'Show';
      pw.setAttribute('aria-label', show ? 'Hide password' : 'Show password');
    }
  });

  // ---------- attachments: show the chosen file name with a remove button ----------
  document.addEventListener('change', function (e) {
    var input = e.target;
    if (!input.matches || !input.matches('.file-input[data-chip]')) return;
    var chip = document.getElementById(input.getAttribute('data-chip'));
    if (!chip) return;
    chip.innerHTML = '';
    if (!input.files.length) { chip.hidden = true; return; }
    var f = input.files[0];
    chip.appendChild(document.createTextNode('📎 ' + f.name + ' (' + Math.max(1, Math.round(f.size / 1024)) + ' KB)'));
    var x = el('button', { type: 'button', 'aria-label': 'Remove attachment', text: '×' });
    x.addEventListener('click', function () { input.value = ''; chip.hidden = true; chip.innerHTML = ''; });
    chip.appendChild(x);
    chip.hidden = false;
  });
  function initNativeShare() {
    document.querySelectorAll('[data-native-share]').forEach(function (b) {
      if (!navigator.share) return;
      b.hidden = false;
      b.addEventListener('click', function () {
        navigator.share({ title: b.getAttribute('data-title') || 'EDUWatch', url: b.getAttribute('data-native-share') }).catch(function () {});
      });
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initNativeShare); else initNativeShare();

  // ---------- app shell: account menu, live notifications, presence ----------
  function initShell() {
    var app = document.getElementById('app');
    if (!app) return;
    var me = Number(app.getAttribute('data-user-id'));
    var btn = document.getElementById('me-btn');
    var menu = document.getElementById('me-menu');
    if (btn && menu) {
      btn.addEventListener('click', function (e) {
        e.stopPropagation();
        menu.hidden = !menu.hidden;
        btn.setAttribute('aria-expanded', String(!menu.hidden));
      });
      document.addEventListener('click', function (e) { if (!menu.hidden && !menu.contains(e.target)) { menu.hidden = true; btn.setAttribute('aria-expanded', 'false'); } });
      document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && !menu.hidden) { menu.hidden = true; btn.focus(); } });
    }
    var s = getSocket();
    if (!s) return;
    s.on('notification', function (n) {
      bump('badge-activity', 1);
      toast(n.title, n.body, n.link, n.kind === 'meeting' ? 'alert' : '');
    });
    s.on('chat_message', function (m) {
      if (m.senderId === me) return;
      var open = document.getElementById('messages');
      if (!open || Number(open.getAttribute('data-conv')) !== m.conversationId) {
        bump('badge-chat', 1);
        toast(m.senderName, m.body.slice(0, 140), '/chat/' + m.conversationId);
      }
    });
    function refreshPresence() {
      var dots = document.querySelectorAll('[data-presence]');
      var ids = [];
      dots.forEach(function (d) { var v = d.getAttribute('data-presence'); if (ids.indexOf(v) < 0) ids.push(v); });
      if (!ids.length) return;
      s.emit('who_is_online', { ids: ids }, function (map) {
        dots.forEach(function (d) { d.classList.toggle('on', !!(map && map[d.getAttribute('data-presence')])); });
        window.dispatchEvent(new CustomEvent('ew:presence', { detail: map || {} }));
      });
    }
    s.on('connect', refreshPresence);
    s.on('presence', function (p) {
      document.querySelectorAll('[data-presence="' + p.userId + '"]').forEach(function (d) { d.classList.toggle('on', p.online); });
      var m = {}; m[p.userId] = p.online;
      window.dispatchEvent(new CustomEvent('ew:presence', { detail: m }));
    });
    window.EW.refreshPresence = refreshPresence;
  }

  window.EW = { api: api, csrf: csrf, socket: getSocket, cameraError: cameraError, toast: toast, el: el, setBadge: setBadge };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initShell); else initShell();
})();
