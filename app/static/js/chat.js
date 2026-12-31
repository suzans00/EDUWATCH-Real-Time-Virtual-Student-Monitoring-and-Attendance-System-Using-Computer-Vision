/* Private chat: live messages, typing indicator, people search. */
(function () {
  'use strict';
  // ---- people search (new chat) ----
  var nb = document.getElementById('new-chat');
  var box = document.getElementById('people-box');
  var q = document.getElementById('people-q');
  var res = document.getElementById('people-results');
  var timer = null;
  function search() {
    EW.api(q.getAttribute('data-api') + '?q=' + encodeURIComponent(q.value.trim())).then(function (list) {
      res.innerHTML = '';
      if (!list.length) { res.appendChild(EW.el('p', { class: 'small muted', text: 'No one found in your teams.' })); return; }
      list.forEach(function (p) {
        var initials = p.name.split(/\s+/).slice(0, 2).map(function (x) { return x[0]; }).join('').toUpperCase();
        var a = EW.el('a', { class: 'listitem', href: p.chat }, [
          EW.el('span', { class: 'avatar c-' + (p.color || '#1d5fbf').slice(1), text: initials }),
          EW.el('span', { class: 'grow' }, [EW.el('span', { class: 'title', text: p.name }),
            EW.el('span', { class: 'sub', text: (p.role === 'instructor' ? 'Instructor' : 'Student') + (p.rollNo ? ' · ' + p.rollNo : '') })]),
        ]);
        res.appendChild(a);
      });
    });
  }
  if (nb) nb.addEventListener('click', function () {
    box.hidden = !box.hidden;
    nb.setAttribute('aria-expanded', String(!box.hidden));
    if (!box.hidden) { q.focus(); search(); }
  });
  if (q) q.addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(search, 250); });

  // ---- open conversation ----
  var list = document.getElementById('messages');
  if (!list) return;
  var conv = Number(list.getAttribute('data-conv'));
  var me = Number(list.getAttribute('data-me'));
  var form = document.getElementById('chat-form');
  var input = document.getElementById('chat-body');
  var typing = document.getElementById('typing');
  var lastTyping = 0, typingTimer = null;
  list.scrollTop = list.scrollHeight;

  function add(m) {
    if (document.getElementById('m-' + m.id)) return;
    var empty = document.getElementById('no-msgs');
    if (empty) empty.remove();
    var t = new Date(m.at);
    var bubble = EW.el('div', { class: 'bubble' });
    if (m.file) {
      if (m.file.image) {
        var a = EW.el('a', { href: m.file.url });
        a.appendChild(EW.el('img', { class: 'chat-img', src: m.file.preview, alt: m.file.name }));
        bubble.appendChild(a);
      }
      bubble.appendChild(EW.el('a', { class: 'file-link', href: m.file.url, text: '📎 ' + m.file.name }));
    }
    if (m.body && !(m.file && m.body === '📎 File')) bubble.appendChild(EW.el('div', { text: m.body }));
    var row = EW.el('div', { class: 'msg' + (m.senderId === me ? ' mine' : ''), id: 'm-' + m.id }, [
      bubble,
      EW.el('span', { class: 'time', text: isNaN(t) ? '' : t.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) }),
    ]);
    list.appendChild(row);
    list.scrollTop = list.scrollHeight;
  }
  var fileIn = document.getElementById('chat-file');
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var body = input.value.trim();
    var hasFile = fileIn && fileIn.files.length;
    if (!body && !hasFile) return;
    var payload = { body: body };
    if (hasFile) { payload = new FormData(); payload.append('body', body); payload.append('file', fileIn.files[0]); }
    input.value = '';
    EW.api(list.getAttribute('data-send'), { method: 'POST', body: payload }).then(function (r) {
      add(r.message);
      if (hasFile) { fileIn.value = ''; document.getElementById('chat-chip').hidden = true; }
    }).catch(function (err) { input.value = body; EW.toast('Not sent', err.message, null, 'alert'); });
  });
  input.addEventListener('keydown', function (e) { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });
  input.addEventListener('input', function () {
    if (Date.now() - lastTyping > 2500) { lastTyping = Date.now(); EW.api(list.getAttribute('data-typing'), { method: 'POST' }).catch(function () {}); }
  });
  var s = EW.socket();
  s.on('chat_message', function (m) {
    if (m.conversationId !== conv) return;
    add(m);
    typing.textContent = '';
    if (m.senderId !== me) EW.api(list.getAttribute('data-read'), { method: 'POST' }).catch(function () {});
  });
  s.on('chat_typing', function (t) {
    if (t.conversationId !== conv) return;
    typing.textContent = t.name + ' is typing…';
    clearTimeout(typingTimer);
    typingTimer = setTimeout(function () { typing.textContent = ''; }, 3500);
  });
  var pres = document.getElementById('presence-text');
  if (pres) {
    var base = pres.textContent;
    window.addEventListener('ew:presence', function (e) {
      var v = e.detail[pres.getAttribute('data-user')];
      if (v !== undefined) pres.textContent = (v ? 'Available · ' : 'Offline · ') + base;
    });
  }
})();
