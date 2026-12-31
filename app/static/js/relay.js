/* EDUWatch Relay — carries camera, microphone and screen share through the EDUWatch server
 * (same address, same Socket.IO connection) when browsers cannot connect directly.
 * No third-party TURN/SFU service is needed. */
(function () {
  'use strict';
  var PROFILES = {
    low: { teacherW: 426, studentW: 256, teacherFps: 5, studentFps: 3, q: 0.5, screenW: 1024, screenFps: 2 },
    medium: { teacherW: 640, studentW: 320, teacherFps: 8, studentFps: 4, q: 0.6, screenW: 1280, screenFps: 3 },
    high: { teacherW: 854, studentW: 426, teacherFps: 12, studentFps: 6, q: 0.68, screenW: 1600, screenFps: 4 },
  };

  function RelayHub(socket, opts) {
    var self = this;
    this.socket = socket;
    this.isTeacher = !!opts.isTeacher;
    this.profile = PROFILES[opts.quality] || PROFILES.medium;
    this.listeners = {};       // userId → Set(callback(bitmap))
    this.frames = {};          // userId → latest ImageBitmap
    this.screenCbs = new Set();
    this.screenFrame = null;
    this.demand = 0;
    this.local = null;
    this.micOn = false;
    this.camOn = true;
    this.audio = null;
    this.sending = false;
    this._camTimer = null;
    this._screen = null;

    socket.on('relay_demand', function (d) { self.demand = d.cam || 0; self._updateSending(); });
    socket.on('rv', function (m) {
      if (!m.img) return;
      createImageBitmap(new Blob([m.img], { type: 'image/jpeg' })).then(function (bmp) {
        var old = self.frames[m.userId];
        self.frames[m.userId] = bmp;
        (self.listeners[m.userId] || []).forEach(function (cb) { cb(bmp); });
        if (old && old.close) old.close();
      }).catch(function () {});
    });
    socket.on('ra', function (m) {
      if (self.audio && self.audio.player && m.pcm) self.audio.player.port.postMessage({ id: m.from, pcm: new Uint8Array(m.pcm) });
    });
    socket.on('screen_frame', function (m) {
      if (!m.img) return;
      createImageBitmap(new Blob([m.img], { type: 'image/jpeg' })).then(function (bmp) {
        var old = self.screenFrame;
        self.screenFrame = bmp;
        self.screenCbs.forEach(function (cb) { cb(bmp); });
        if (old && old.close) old.close();
      }).catch(function () {});
    });
  }

  RelayHub.prototype.subscribe = function (userId, cb) {
    var set = this.listeners[userId] || (this.listeners[userId] = new Set());
    set.add(cb);
    if (this.frames[userId]) cb(this.frames[userId]);
    return function () { set.delete(cb); };
  };
  RelayHub.prototype.onScreen = function (cb) {
    var self = this;
    this.screenCbs.add(cb);
    if (this.screenFrame) cb(this.screenFrame);
    return function () { self.screenCbs.delete(cb); };
  };
  RelayHub.prototype.clearScreen = function () { this.screenFrame = null; };
  RelayHub.prototype.want = function (sid, on) { this.socket.emit('relay_sub', { to: sid, on: on !== false }); };
  RelayHub.prototype.forget = function (sid) {
    if (this.audio && this.audio.player) this.audio.player.port.postMessage({ remove: sid });
  };

  // ---------------------------------------------------------------- audio
  RelayHub.prototype.startAudio = function () {
    var self = this;
    if (this.audio || !window.AudioContext || !window.AudioWorkletNode) return Promise.resolve();
    var ctx = new AudioContext();
    this.audio = { ctx: ctx };
    return ctx.audioWorklet.addModule('/static/js/audio-worklet.js').then(function () {
      var player = new AudioWorkletNode(ctx, 'ew-player', { numberOfInputs: 0, outputChannelCount: [2] });
      player.connect(ctx.destination);
      self.audio.player = player;
      self._wireMic();
      if (ctx.state === 'suspended') ctx.resume().catch(function () {});
    }).catch(function (e) { console.warn('relay audio unavailable', e); });
  };
  RelayHub.prototype._wireMic = function () {
    var self = this;
    var a = this.audio;
    if (!a || !a.player || a.capture || !this.local || !this.local.getAudioTracks().length) return;
    var src = a.ctx.createMediaStreamSource(this.local);
    var cap = new AudioWorkletNode(a.ctx, 'ew-capture', { numberOfOutputs: 1 });
    var mute = a.ctx.createGain(); mute.gain.value = 0;
    src.connect(cap); cap.connect(mute); mute.connect(a.ctx.destination);
    var hang = 0;
    cap.port.onmessage = function (e) {
      if (!self.demand || !self.micOn) return;
      var loud = e.data.rms > 0.012;
      if (loud) hang = 7; else if (hang > 0) hang -= 1;            // ~400 ms hang-over after speech
      if (loud || hang > 0) self.socket.emit('ra', { pcm: e.data.pcm.buffer });
    };
    a.capture = cap;
  };
  // The relay player's output as a MediaStream (so the class recorder can include relayed voices).
  RelayHub.prototype.relayAudioStream = function () {
    var a = this.audio;
    if (!a || !a.player) return null;
    if (!a.dest) { a.dest = a.ctx.createMediaStreamDestination(); a.player.connect(a.dest); }
    return a.dest.stream;
  };
  RelayHub.prototype.resume = function () { if (this.audio && this.audio.ctx.state === 'suspended') this.audio.ctx.resume().catch(function () {}); };

  // ---------------------------------------------------------------- camera
  RelayHub.prototype.setLocal = function (stream) {
    this.local = stream;
    if (stream && stream.getVideoTracks().length) {
      var v = document.createElement('video');
      v.muted = true; v.playsInline = true; v.srcObject = stream;
      v.play().catch(function () {});
      this._camVideo = v;
    }
    this._wireMic();
    this._updateSending();
  };
  RelayHub.prototype.setQuality = function (q) { if (PROFILES[q]) this.profile = PROFILES[q]; };
  RelayHub.prototype.setState = function (cam, mic) { this.camOn = cam; this.micOn = mic; this._updateSending(); };
  RelayHub.prototype._updateSending = function () {
    if (!this._camRunning && this.demand > 0 && this.camOn && this._camVideo) { this._camRunning = true; this._camTick(); }
  };
  RelayHub.prototype._camTick = function () {
    var self = this, P = this.profile;
    if (!(this.demand > 0 && this.camOn && this._camVideo) || this._closed) { this._camRunning = false; return; }
    var width = this.isTeacher ? P.teacherW : P.studentW;
    var fps = this.isTeacher ? P.teacherFps : P.studentFps;
    if (this.demand > 12) fps = Math.max(2, Math.round(fps / 2));
    var started = performance.now();
    var again = function () {
      self._camTimer = setTimeout(function () { self._camTick(); }, Math.max(20, 1000 / fps - (performance.now() - started)));
    };
    var v = this._camVideo;
    if (v.readyState < 2 || !v.videoWidth) { again(); return; }
    var h = Math.round(width * v.videoHeight / v.videoWidth);
    var c = this._camCanvas || (this._camCanvas = document.createElement('canvas'));
    c.width = width; c.height = h;
    c.getContext('2d').drawImage(v, 0, 0, width, h);
    c.toBlob(function (blob) {
      if (!blob) { again(); return; }
      blob.arrayBuffer().then(function (buf) {
        var done = false;
        var t = setTimeout(function () { if (!done) { done = true; again(); } }, 1500);
        self.socket.emit('rv', { img: buf, w: width, h: h }, function () { if (!done) { done = true; clearTimeout(t); again(); } });
      });
    }, 'image/jpeg', P.q);
  };

  // ---------------------------------------------------------------- screen share (sender)
  RelayHub.prototype.startScreen = function (stream) {
    var self = this, P = this.profile;
    var v = document.createElement('video');
    v.muted = true; v.playsInline = true; v.srcObject = stream; v.play().catch(function () {});
    var big = document.createElement('canvas');
    var small = document.createElement('canvas'); small.width = 96; small.height = 54;
    var sctx = small.getContext('2d', { willReadFrequently: true });
    var prev = null, lastSent = 0, stopped = false;
    function changed() {
      sctx.drawImage(v, 0, 0, 96, 54);
      var d = sctx.getImageData(0, 0, 96, 54).data;
      var g = new Uint8Array(96 * 54);
      for (var i = 0, j = 0; i < d.length; i += 4, j++) g[j] = (d[i] * 3 + d[i + 1] * 6 + d[i + 2]) / 10;
      var diff = 0;
      if (prev) for (var k = 0; k < g.length; k++) diff += Math.abs(g[k] - prev[k]);
      var res = !prev || diff / g.length > 0.6;
      prev = g;
      return res;
    }
    function tick() {
      if (stopped) return;
      var now = performance.now();
      if (v.readyState >= 2 && (changed() || now - lastSent > 5000)) {
        var w = Math.min(P.screenW, v.videoWidth || P.screenW);
        var h = Math.round(w * (v.videoHeight || 9) / (v.videoWidth || 16));
        big.width = w; big.height = h;
        big.getContext('2d').drawImage(v, 0, 0, w, h);
        big.toBlob(function (blob) {
          if (!blob || stopped) { schedule(); return; }
          blob.arrayBuffer().then(function (buf) {
            lastSent = performance.now();
            var done = false;
            var t = setTimeout(function () { if (!done) { done = true; schedule(); } }, 3000);
            self.socket.emit('screen_frame', { img: buf }, function () { if (!done) { done = true; clearTimeout(t); schedule(); } });
          });
        }, 'image/jpeg', 0.72);
      } else schedule();
    }
    function schedule() { if (!stopped) self._screenTimer = setTimeout(tick, 1000 / P.screenFps); }
    this._screen = { stream: stream, stop: function () { stopped = true; clearTimeout(self._screenTimer); v.srcObject = null; } };
    setTimeout(tick, 300);
  };
  RelayHub.prototype.localScreen = function () { return this._screen ? this._screen.stream : null; };
  RelayHub.prototype.stopScreen = function () {
    if (this._screen) { this._screen.stop(); this._screen.stream.getTracks().forEach(function (t) { t.stop(); }); this._screen = null; }
  };

  RelayHub.prototype.close = function () {
    this._closed = true;
    if (this._camTimer) clearTimeout(this._camTimer);
    this.stopScreen();
    if (this.audio) { try { this.audio.ctx.close(); } catch (e) { /* ignore */ } }
    ['relay_demand', 'rv', 'ra', 'screen_frame'].forEach(function (ev) { this.socket.off(ev); }, this);
  };

  window.EWRelay = { Hub: RelayHub };
})();
