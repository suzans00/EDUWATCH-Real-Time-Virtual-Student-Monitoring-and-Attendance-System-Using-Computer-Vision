/* Calendar: position events by time, show the current-time line, scroll to working hours. */
(function () {
  'use strict';
  var HOUR = 48;
  document.querySelectorAll('.cal-event').forEach(function (e) {
    var s = Number(e.getAttribute('data-start')), en = Number(e.getAttribute('data-end'));
    e.style.top = (s / 60 * HOUR) + 'px';
    e.style.height = Math.max(22, (en - s) / 60 * HOUR - 2) + 'px';
  });
  var today = document.querySelector('.col[data-today]');
  if (today) {
    var line = document.createElement('div');
    line.className = 'now-line';
    var place = function () { var n = new Date(); line.style.top = ((n.getHours() * 60 + n.getMinutes()) / 60 * HOUR) + 'px'; };
    place();
    today.appendChild(line);
    setInterval(place, 60000);
  }
  var wrap = document.getElementById('cal-wrap');
  if (wrap) {
    var first = Array.prototype.map.call(document.querySelectorAll('.cal-event'), function (e) { return Number(e.getAttribute('data-start')); });
    var start = first.length ? Math.min.apply(null, first) : 8 * 60;
    wrap.scrollTop = Math.max(0, (Math.min(start, 8 * 60) / 60 - 0.5) * HOUR);
  }
  var btn = document.getElementById('new-meeting-btn');
  var form = document.getElementById('new-meeting');
  if (btn && form) btn.addEventListener('click', function () {
    form.hidden = !form.hidden;
    btn.setAttribute('aria-expanded', String(!form.hidden));
    if (!form.hidden) document.getElementById('m-title').focus();
  });
})();
