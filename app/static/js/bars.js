/* Widths for CSS bars (CSP forbids inline style attributes, so the width travels in data-width). */
(function () {
  'use strict';
  document.querySelectorAll('[data-width]').forEach(function (el) {
    var w = parseFloat(el.getAttribute('data-width'));
    if (!isNaN(w)) el.style.width = Math.max(0, Math.min(100, w)) + '%';
  });
  document.querySelectorAll('[data-height]').forEach(function (el) {
    var h = parseFloat(el.getAttribute('data-height'));
    if (!isNaN(h)) el.style.height = Math.max(2, Math.min(100, h)) + '%';
  });
})();
