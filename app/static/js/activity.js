/* Activity feed: mark read on click, mark all read. */
(function () {
  'use strict';
  var all = document.getElementById('mark-all');
  if (all) all.addEventListener('click', function () {
    EW.api('/api/notifications/read', { method: 'POST', body: {} }).then(function () {
      document.querySelectorAll('.feed-item.unread').forEach(function (e) { e.classList.remove('unread'); });
      EW.setBadge('badge-activity', 0);
      all.disabled = true;
    });
  });
  document.addEventListener('click', function (e) {
    var item = e.target.closest('.feed-item.unread');
    if (!item) return;
    EW.api('/api/notifications/read', { method: 'POST', body: { id: Number(item.getAttribute('data-nid')) } }).catch(function () {});
  });
})();
