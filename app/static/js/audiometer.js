/* EDUWatch audio meter — voice activity / noise / silence measured in the browser.
 *
 * Every 100 ms (Web Audio AnalyserNode on the participant's own microphone):
 *   level      RMS of the waveform in dBFS
 *   speech     share of spectral energy between 300 and 3400 Hz (where voices are)
 *   flatness   spectral flatness (noise ≈ flat spectrum, voice ≈ peaky harmonics)
 * A moment is
 *   silence    level below the threshold set by the sensitivity (1–10)
 *   speech     above it, mostly in the speech band and not flat; held 300 ms after the last hit (hang-over)
 *   noise      above it otherwise (typing, traffic, fans, music)
 *   loud       above -12 dBFS (very loud, excessive noise)
 * Every few seconds only the totals are reported — never any audio.
 */
(function () {
  'use strict';

  function Meter(stream, opts) {
    this.stream = stream;
    this.opts = Object.assign({ seconds: 5, sensitivity: 5, onReport: function () {}, onLevel: null }, opts || {});
    this.muted = false;
    this.reset();
  }

  Meter.prototype.reset = function () {
    this.acc = { speech: 0, noise: 0, silence: 0, loud: 0, muted: 0, seconds: 0, dbSum: 0, dbN: 0, peak: -120 };
  };

  Meter.prototype.threshold = function () {
    // sensitivity 1 → -30 dBFS (only loud sound counts) … 10 → -57 dBFS (quiet sound counts)
    var s = Math.max(1, Math.min(10, Number(this.opts.sensitivity) || 5));
    return -27 - s * 3;
  };

  Meter.prototype.start = function () {
    var self = this;
    if (this.ctx || !this.stream || !this.stream.getAudioTracks().length || !window.AudioContext) return false;
    try {
      this.ctx = new AudioContext();
      var src = this.ctx.createMediaStreamSource(this.stream);
      this.an = this.ctx.createAnalyser();
      this.an.fftSize = 1024;
      this.an.smoothingTimeConstant = 0.2;
      src.connect(this.an);
    } catch (e) {
      console.warn('audio meter unavailable', e);
      return false;
    }
    this.time = new Float32Array(this.an.fftSize);
    this.freq = new Float32Array(this.an.frequencyBinCount);
    var hz = this.ctx.sampleRate / this.an.fftSize;
    this.lo = Math.max(1, Math.round(300 / hz));
    this.hi = Math.min(this.freq.length - 1, Math.round(3400 / hz));
    this.hang = 0;
    this.tick = setInterval(function () { self.sample(0.1); }, 100);
    this.report = setInterval(function () { self.flush(); }, this.opts.seconds * 1000);
    if (this.ctx.state === 'suspended') this.ctx.resume().catch(function () {});
    return true;
  };

  Meter.prototype.sample = function (dt) {
    var a = this.acc;
    a.seconds += dt;
    if (this.muted) { a.muted += dt; if (this.opts.onLevel) this.opts.onLevel(-120, 'muted'); return; }
    if (this.ctx.state === 'suspended') this.ctx.resume().catch(function () {});
    this.an.getFloatTimeDomainData(this.time);
    var sum = 0;
    for (var i = 0; i < this.time.length; i++) sum += this.time[i] * this.time[i];
    var rms = Math.sqrt(sum / this.time.length);
    var db = rms > 0 ? 20 * Math.log10(rms) : -120;
    db = Math.max(-120, Math.min(0, db));
    a.dbSum += db; a.dbN += 1;
    if (db > a.peak) a.peak = db;
    var kind = 'silence';
    if (db >= this.threshold()) {
      this.an.getFloatFrequencyData(this.freq);
      var total = 0, band = 0, logSum = 0, n = 0;
      for (var k = 1; k < this.freq.length; k++) {
        var p = Math.pow(10, this.freq[k] / 10);           // power from dB
        total += p;
        if (k >= this.lo && k <= this.hi) { band += p; logSum += Math.log(p + 1e-20); n += 1; }
      }
      var ratio = total > 0 ? band / total : 0;
      var mean = n ? band / n : 0;
      var flatness = mean > 0 ? Math.exp(logSum / n) / mean : 1;
      if (ratio > 0.55 && flatness < 0.45) { kind = 'speech'; this.hang = 3; }
      else if (this.hang > 0) { kind = 'speech'; this.hang -= 1; }
      else kind = 'noise';
      if (db > -12) a.loud += dt;
    } else if (this.hang > 0) {
      kind = 'speech'; this.hang -= 1;
    }
    a[kind] += dt;
    if (this.opts.onLevel) this.opts.onLevel(db, kind);
  };

  Meter.prototype.flush = function () {
    var a = this.acc;
    if (a.seconds < 0.5) return;
    var r = function (v) { return Math.round(v * 100) / 100; };
    this.opts.onReport({
      speech: r(a.speech), noise: r(a.noise), silence: r(a.silence), loud: r(a.loud), muted: r(a.muted), seconds: r(a.seconds),
      avgDb: a.dbN ? Math.round(a.dbSum / a.dbN * 10) / 10 : null, peakDb: a.dbN ? Math.round(a.peak * 10) / 10 : null,
    });
    this.reset();
  };

  Meter.prototype.setMuted = function (m) { this.muted = !!m; };
  Meter.prototype.setSensitivity = function (s) { this.opts.sensitivity = s; };

  Meter.prototype.stop = function () {
    clearInterval(this.tick); clearInterval(this.report);
    if (this.ctx) { this.flush(); this.ctx.close().catch(function () {}); }
    this.ctx = null;
  };

  window.EWAudio = { Meter: Meter };
})();
