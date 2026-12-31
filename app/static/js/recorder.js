/* EDUWatch class recorder (runs in the instructor's browser).
 *
 * Video: the meeting stage as the instructor sees it — every tile (camera video, relay canvas or
 *        name/initials when the camera is off), the shared screen or the whiteboard — drawn into
 *        a 1280×720 canvas 15 times per second.
 * Audio: the instructor's microphone + every remote participant's audio (direct WebRTC streams and
 *        the EDUWatch relay player) mixed with Web Audio.
 * Upload: MediaRecorder gives a piece every 4 s; pieces are POSTed in order to the EDUWatch server
 *        (retried on network errors). The server appends them to one .webm file.
 */
(function () {
  'use strict';

  var W = 1280, H = 720, FPS = 15;

  function pickMime() {
    var types = ['video/webm;codecs=vp9,opus', 'video/webm;codecs=vp8,opus', 'video/webm', 'video/mp4'];
    for (var i = 0; i < types.length; i++) {
      if (window.MediaRecorder && MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(types[i])) return types[i];
    }
    return '';
  }

  function Recorder(opts) {
    this.o = opts;            // {stage: () => Element, audioStreams: () => [MediaStream], startUrl, chunkUrl(id), stateUrl(id), onState, onError}
    this.status = 'idle';
    this.queue = [];
    this.seq = 0;
    this.elapsed = 0;
  }

  Recorder.supported = function () { return !!(window.MediaRecorder && HTMLCanvasElement.prototype.captureStream && pickMime()); };

  Recorder.prototype._draw = function () {
    var ctx = this.ctx, stage = this.o.stage();
    ctx.fillStyle = '#0b1220';
    ctx.fillRect(0, 0, W, H);
    if (!stage) return;
    var box = stage.getBoundingClientRect();
    if (!box.width || !box.height) return;
    var scale = Math.min(W / box.width, H / box.height);
    var ox = (W - box.width * scale) / 2, oy = (H - box.height * scale) / 2;
    var tiles = stage.querySelectorAll('.vtile, .board-canvas, canvas.wb');
    var done = new Set();
    tiles.forEach(function (tile) {
      var r = tile.getBoundingClientRect();
      if (r.width < 8 || r.height < 8) return;
      var x = ox + (r.left - box.left) * scale, y = oy + (r.top - box.top) * scale, w = r.width * scale, h = r.height * scale;
      ctx.fillStyle = '#1b2233';
      ctx.fillRect(x, y, w, h);
      var media = tile.matches('canvas') ? tile : tile.querySelector('video, canvas');
      if (media && !done.has(media)) {
        done.add(media);
        var mw = media.videoWidth || media.width, mh = media.videoHeight || media.height;
        if (mw && mh) {
          var contain = tile.classList.contains('screen') || media.tagName === 'CANVAS' && tile.matches('canvas');
          var s = contain ? Math.min(w / mw, h / mh) : Math.max(w / mw, h / mh);
          var dw = mw * s, dh = mh * s;
          ctx.save();
          ctx.beginPath(); ctx.rect(x, y, w, h); ctx.clip();
          try { ctx.drawImage(media, x + (w - dw) / 2, y + (h - dh) / 2, dw, dh); } catch (e) { /* not ready */ }
          ctx.restore();
        }
      } else if (!media) {
        var av = tile.querySelector('.avatar');
        ctx.fillStyle = '#2b3a5c';
        ctx.beginPath(); ctx.arc(x + w / 2, y + h / 2, Math.min(w, h) / 6, 0, Math.PI * 2); ctx.fill();
        ctx.fillStyle = '#fff';
        ctx.font = '600 ' + Math.round(Math.min(w, h) / 8) + 'px system-ui, sans-serif';
        ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
        ctx.fillText(av ? av.textContent.trim() : '?', x + w / 2, y + h / 2);
      }
      var label = tile.querySelector('.label');
      if (label && label.textContent.trim()) {
        var text = label.textContent.trim().slice(0, 40);
        ctx.font = '600 15px system-ui, sans-serif';
        ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
        var tw = ctx.measureText(text).width + 14;
        ctx.fillStyle = 'rgba(0,0,0,.55)';
        ctx.fillRect(x + 6, y + h - 28, tw, 22);
        ctx.fillStyle = '#fff';
        ctx.fillText(text, x + 13, y + h - 17);
      }
    });
    // recording time stamp
    ctx.fillStyle = 'rgba(0,0,0,.5)'; ctx.fillRect(W - 170, 10, 160, 26);
    ctx.fillStyle = '#ff5468'; ctx.beginPath(); ctx.arc(W - 154, 23, 6, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = '#fff'; ctx.font = '600 14px system-ui, sans-serif'; ctx.textAlign = 'left';
    ctx.fillText(new Date().toLocaleTimeString(), W - 140, 24);
  };

  Recorder.prototype._mixAudio = function () {
    if (!window.AudioContext) return null;
    var ac = this.ac = new AudioContext();
    var dest = ac.createMediaStreamDestination();
    var seen = new Set();
    var self = this;
    this._addAudio = function (stream) {
      if (!stream || seen.has(stream.id) || !stream.getAudioTracks().length) return;
      seen.add(stream.id);
      try { ac.createMediaStreamSource(stream).connect(dest); } catch (e) { /* ended stream */ }
    };
    (this.o.audioStreams() || []).forEach(this._addAudio);
    this._audioTimer = setInterval(function () { (self.o.audioStreams() || []).forEach(self._addAudio); }, 3000);
    if (ac.state === 'suspended') ac.resume().catch(function () {});
    return dest.stream;
  };

  Recorder.prototype.start = function () {
    var self = this;
    if (this.status !== 'idle') return Promise.resolve();
    var mime = pickMime();
    return EW.api(this.o.startUrl, { method: 'POST', body: { mime: mime, audio: true } }).then(function (r) {
      self.id = r.recordingId;
      self.canvas = document.createElement('canvas');
      self.canvas.width = W; self.canvas.height = H;
      self.ctx = self.canvas.getContext('2d');
      self._draw();
      self.drawTimer = setInterval(function () { self._draw(); }, 1000 / FPS);
      var out = self.canvas.captureStream(FPS);
      var audio = self._mixAudio();
      if (audio) audio.getAudioTracks().forEach(function (t) { out.addTrack(t); });
      self.mr = new MediaRecorder(out, { mimeType: mime || undefined, videoBitsPerSecond: 1500000, audioBitsPerSecond: 64000 });
      self.mr.ondataavailable = function (ev) { if (ev.data && ev.data.size) { self.queue.push(ev.data); self._pump(); } };
      self.mr.onstop = function () { self._finishing = true; self._pump(); };
      self.startedAt = Date.now(); self.pausedMs = 0;
      self.mr.start(Math.max(1, r.chunkSeconds || 4) * 1000);
      self.status = 'recording';
      self.clock = setInterval(function () { self.elapsed = self._elapsed(); self.o.onState(self.status, self.elapsed); }, 1000);
      self.o.onState('recording', 0);
    });
  };

  Recorder.prototype._elapsed = function () {
    var paused = this.pausedMs + (this.pauseStart ? Date.now() - this.pauseStart : 0);
    return Math.max(0, Math.round((Date.now() - this.startedAt - paused) / 1000));
  };

  Recorder.prototype._pump = function () {
    var self = this;
    if (this.uploading) return;
    if (!this.queue.length) {
      if (this._finishing && !this._stopped) {
        this._stopped = true;
        EW.api(this.o.stateUrl(this.id), { method: 'POST', body: { action: 'stop', elapsed: this._elapsed() } })
          .then(function () { self._cleanup(); self.o.onState('completed', self.elapsed, self.id); })
          .catch(function (e) { self._cleanup(); self.o.onError(e.message); });
      }
      return;
    }
    this.uploading = true;
    var blob = this.queue[0];
    var url = this.o.chunkUrl(this.id) + '?seq=' + this.seq + '&elapsed=' + this._elapsed();
    fetch(url, { method: 'POST', body: blob, credentials: 'same-origin',
                 headers: { 'X-CSRF-Token': EW.csrf, 'Content-Type': 'application/octet-stream' } })
      .then(function (res) { return res.json().catch(function () { return {}; }).then(function (j) { return { res: res, j: j }; }); })
      .then(function (x) {
        self.uploading = false;
        if (x.res.ok) { self.queue.shift(); self.seq += 1; self.tries = 0; self._pump(); return; }
        if (x.res.status === 409 && x.j.expected !== undefined) { self.seq = x.j.expected; self._pump(); return; }
        self.o.onError((x.j && x.j.error) || 'The recording could not be saved.');
        self._abort();
      })
      .catch(function () {
        self.uploading = false;
        self.tries = (self.tries || 0) + 1;                // network hiccup: retry the same piece
        setTimeout(function () { self._pump(); }, Math.min(10000, 1000 * self.tries));
      });
  };

  Recorder.prototype.pause = function () {
    if (this.status !== 'recording') return;
    this.mr.pause(); this.pauseStart = Date.now(); this.status = 'paused';
    EW.api(this.o.stateUrl(this.id), { method: 'POST', body: { action: 'pause', elapsed: this._elapsed() } }).catch(function () {});
    this.o.onState('paused', this._elapsed());
  };

  Recorder.prototype.resume = function () {
    if (this.status !== 'paused') return;
    this.pausedMs += Date.now() - this.pauseStart; this.pauseStart = null;
    this.mr.resume(); this.status = 'recording';
    EW.api(this.o.stateUrl(this.id), { method: 'POST', body: { action: 'resume', elapsed: this._elapsed() } }).catch(function () {});
    this.o.onState('recording', this._elapsed());
  };

  Recorder.prototype.stop = function () {
    if (this.status !== 'recording' && this.status !== 'paused') return;
    if (this.pauseStart) { this.pausedMs += Date.now() - this.pauseStart; this.pauseStart = null; }
    this.status = 'saving';
    this.o.onState('saving', this._elapsed());
    try { this.mr.stop(); } catch (e) { this._finishing = true; this._pump(); }
  };

  Recorder.prototype._abort = function () {
    this.queue = [];
    try { if (this.mr && this.mr.state !== 'inactive') { this.mr.ondataavailable = null; this.mr.onstop = null; this.mr.stop(); } } catch (e) { /* ignore */ }
    this._cleanup();
    this.o.onState('failed', this.elapsed);
  };

  Recorder.prototype._cleanup = function () {
    clearInterval(this.drawTimer); clearInterval(this.clock); clearInterval(this._audioTimer);
    if (this.ac) this.ac.close().catch(function () {});
    this.status = 'idle';
  };

  window.EWRecorder = Recorder;
})();
