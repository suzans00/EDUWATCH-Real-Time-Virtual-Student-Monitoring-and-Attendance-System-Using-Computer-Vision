/* Team page: live posts (Socket.IO), Enter-to-send, auto-growing composers. */
(function () {
  'use strict';
  var body = document.getElementById('detail-body');
  if (!body) return;
  var teamId = Number(body.getAttribute('data-team-id'));
  var channelId = Number(body.getAttribute('data-channel-id'));
  var feedUrl = body.getAttribute('data-feed');
  var postsBox = document.getElementById('posts');

  function grow(t) { t.style.height = 'auto'; t.style.height = Math.min(220, t.scrollHeight + 2) + 'px'; }
  document.addEventListener('input', function (e) { if (e.target.matches('.composer textarea, .reply-form textarea')) grow(e.target); });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && !e.shiftKey && e.target.matches('.composer textarea, .reply-form textarea')) {
      e.preventDefault();
      if (e.target.value.trim()) e.target.form.requestSubmit();
    }
  });

  function scrollBottom() { body.scrollTop = body.scrollHeight; }
  if (postsBox) {
    if (location.hash && document.querySelector(location.hash)) document.querySelector(location.hash).scrollIntoView();
    else scrollBottom();
  }

  function refresh(keepPosition) {
    if (!postsBox) return;
    var nearBottom = body.scrollHeight - body.scrollTop - body.clientHeight < 160;
    // keep drafts the user is typing in reply boxes
    var drafts = {};
    postsBox.querySelectorAll('.reply-form textarea').forEach(function (t) { if (t.value) drafts[t.id] = t.value; });
    var focused = document.activeElement && document.activeElement.id;
    fetch(feedUrl, { credentials: 'same-origin' }).then(function (r) { return r.text(); }).then(function (htmlText) {
      postsBox.innerHTML = htmlText;
      Object.keys(drafts).forEach(function (id) { var t = document.getElementById(id); if (t) t.value = drafts[id]; });
      if (focused && document.getElementById(focused)) document.getElementById(focused).focus();
      if (nearBottom && !keepPosition) scrollBottom();
      if (window.EW.refreshPresence) EW.refreshPresence();
    });
  }

  // Post without a page reload
  document.addEventListener('submit', function (e) {
    var f = e.target;
    if (!(f.id === 'new-post' || f.classList.contains('reply-form'))) return;
    e.preventDefault();
    var data = new FormData(f);
    var file = f.querySelector('.file-input');
    var hasFile = file && file.files.length;
    if (!hasFile && !String(data.get('body') || '').trim()) return;
    var payload = hasFile ? data : { body: data.get('body'), parent_id: data.get('parent_id') };
    var btn = f.querySelector('button[type=submit]');
    if (btn) btn.disabled = true;
    EW.api(f.getAttribute('action'), { method: 'POST', body: payload })
      .then(function () {
        if (btn) btn.disabled = false;
        if (file) { file.value = ''; var chip = document.getElementById(file.getAttribute('data-chip')); if (chip) chip.hidden = true; }
        f.querySelector('textarea').value = '';
        grow(f.querySelector('textarea'));
        refresh(f.classList.contains('reply-form'));
        if (f.id === 'new-post') setTimeout(scrollBottom, 300);
      })
      .catch(function (err) { if (btn) btn.disabled = false; EW.toast('Could not post', err.message, null, 'alert'); });
  });

  var s = EW.socket();
  if (s) {
    var watch = function () { s.emit('watch_team', { teamId: teamId }); };
    if (s.connected) watch();
    s.on('connect', watch);
    s.on('post', function (p) { if (!p.channelId || p.channelId === channelId) refresh(true); });
  }
})();
