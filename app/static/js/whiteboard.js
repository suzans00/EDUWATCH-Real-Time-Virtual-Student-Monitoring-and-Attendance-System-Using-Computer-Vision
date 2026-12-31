/* EDUWatch whiteboard rendering (shared by meetings and reports).
 * Operations use normalised coordinates (0..1) on a 16:9 board so every screen size shows the same drawing. */
(function () {
  'use strict';
  var BASE_W = 1600;

  function drawArrowHead(ctx, x0, y0, x1, y1, size) {
    var a = Math.atan2(y1 - y0, x1 - x0), l = 10 + size * 2.2;
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x1 - l * Math.cos(a - 0.45), y1 - l * Math.sin(a - 0.45));
    ctx.moveTo(x1, y1);
    ctx.lineTo(x1 - l * Math.cos(a + 0.45), y1 - l * Math.sin(a + 0.45));
    ctx.stroke();
  }

  function drawOp(ctx, op, w, h) {
    var k = w / BASE_W, p = op.pts || [];
    ctx.save();
    ctx.strokeStyle = op.color; ctx.fillStyle = op.color;
    ctx.lineCap = 'round'; ctx.lineJoin = 'round';
    ctx.lineWidth = Math.max(1, op.size * k * (op.tool === 'hl' ? 4 : 1));
    if (op.tool === 'hl') ctx.globalAlpha = 0.32;
    if (op.tool === 'pen' || op.tool === 'hl') {
      if (p.length === 2) { ctx.beginPath(); ctx.arc(p[0] * w, p[1] * h, ctx.lineWidth / 2, 0, Math.PI * 2); ctx.fill(); }
      else if (p.length >= 4) {
        ctx.beginPath();
        ctx.moveTo(p[0] * w, p[1] * h);
        for (var i = 2; i < p.length - 2; i += 2) {
          var mx = (p[i] + p[i + 2]) / 2 * w, my = (p[i + 1] + p[i + 3]) / 2 * h;
          ctx.quadraticCurveTo(p[i] * w, p[i + 1] * h, mx, my);
        }
        ctx.lineTo(p[p.length - 2] * w, p[p.length - 1] * h);
        ctx.stroke();
      }
    } else if (p.length >= 4) {
      var x0 = p[0] * w, y0 = p[1] * h, x1 = p[2] * w, y1 = p[3] * h;
      ctx.beginPath();
      if (op.tool === 'line' || op.tool === 'arrow') { ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.stroke(); if (op.tool === 'arrow') drawArrowHead(ctx, x0, y0, x1, y1, ctx.lineWidth); }
      else if (op.tool === 'rect') { ctx.strokeRect(Math.min(x0, x1), Math.min(y0, y1), Math.abs(x1 - x0), Math.abs(y1 - y0)); }
      else if (op.tool === 'ellipse') { ctx.ellipse((x0 + x1) / 2, (y0 + y1) / 2, Math.abs(x1 - x0) / 2, Math.abs(y1 - y0) / 2, 0, 0, Math.PI * 2); ctx.stroke(); }
    }
    if (op.tool === 'text' && p.length >= 2) {
      ctx.font = '600 ' + Math.round((14 + op.size * 4) * k) + 'px Segoe UI, Arial, sans-serif';
      ctx.textBaseline = 'top';
      String(op.text || '').split('\n').forEach(function (line, n) { ctx.fillText(line, p[0] * w, p[1] * h + n * (18 + op.size * 5) * k); });
    }
    ctx.restore();
  }

  function render(ctx, ops, w, h, opts) {
    opts = opts || {};
    ctx.save();
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, w, h);
    if (opts.grid !== false) {
      ctx.fillStyle = '#d9dee8';
      var step = w / 40;
      for (var x = step; x < w; x += step) for (var y = step; y < h; y += step) ctx.fillRect(x, y, 1.2, 1.2);
    }
    ctx.restore();
    (ops || []).forEach(function (op) { if (op && op.tool) drawOp(ctx, op, w, h); });
  }

  /* Ops near a point (normalised), for the eraser. */
  function hit(ops, x, y, radius) {
    var out = [];
    (ops || []).forEach(function (op) {
      var p = op.pts || [], r = radius + (op.size || 3) / BASE_W;
      if (op.tool === 'text') {
        if (Math.abs(x - p[0] - 0.03) < 0.06 && Math.abs(y - p[1] - 0.015) < 0.03) out.push(op.id);
        return;
      }
      if (op.tool === 'rect' || op.tool === 'ellipse') {
        var minx = Math.min(p[0], p[2]) - r, maxx = Math.max(p[0], p[2]) + r, miny = Math.min(p[1], p[3]) - r, maxy = Math.max(p[1], p[3]) + r;
        if (x >= minx && x <= maxx && y >= miny && y <= maxy) out.push(op.id);
        return;
      }
      for (var i = 0; i + 1 < p.length; i += 2) {
        var x0 = p[i], y0 = p[i + 1], x1 = p[i + 2] !== undefined ? p[i + 2] : x0, y1 = p[i + 3] !== undefined ? p[i + 3] : y0;
        var dx = x1 - x0, dy = y1 - y0, len = dx * dx + dy * dy;
        var t = len ? Math.max(0, Math.min(1, ((x - x0) * dx + (y - y0) * dy) / len)) : 0;
        var px = x0 + t * dx - x, py = y0 + t * dy - y;
        if (px * px + py * py < r * r) { out.push(op.id); return; }
      }
    });
    return out;
  }

  /* Read-only boards on report pages: <canvas data-board='[...ops]'> */
  function mountViewers() {
    document.querySelectorAll('canvas[data-board]').forEach(function (c) {
      var ops = JSON.parse(c.getAttribute('data-board') || '[]');
      var draw = function () {
        var w = c.clientWidth, h = Math.round(w * 9 / 16), dpr = window.devicePixelRatio || 1;
        c.width = w * dpr; c.height = h * dpr; c.style.height = h + 'px';
        var ctx = c.getContext('2d'); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        render(ctx, ops, w, h);
      };
      draw();
      window.addEventListener('resize', draw);
      var dl = document.querySelector('[data-board-download="' + c.id + '"]');
      if (dl) dl.addEventListener('click', function () { var a = document.createElement('a'); a.href = c.toDataURL('image/png'); a.download = (c.getAttribute('data-name') || 'whiteboard') + '.png'; a.click(); });
    });
  }

  window.EWBoard = { render: render, drawOp: drawOp, hit: hit, BASE_W: BASE_W };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mountViewers); else mountViewers();
})();
