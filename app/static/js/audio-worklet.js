/* EDUWatch relay audio (AudioWorklet): microphone → 16 kHz µ-law chunks, and a jitter-buffered mixer for playback.
 * Used only when a direct WebRTC connection fails and EDUWatch relays audio through its own server. */

function lin2mu(s) {
  var BIAS = 0x84, CLIP = 32635;
  var sign = (s >> 8) & 0x80;
  if (sign) s = -s;
  if (s > CLIP) s = CLIP;
  s += BIAS;
  var exp = 7;
  for (var mask = 0x4000; (s & mask) === 0 && exp > 0; exp--, mask >>= 1) { /* find segment */ }
  var mant = (s >> (exp + 3)) & 0x0f;
  return ~(sign | (exp << 4) | mant) & 0xff;
}

var MU_TABLE = new Float32Array(256);
(function () {
  for (var i = 0; i < 256; i++) {
    var u = ~i & 0xff;
    var sign = u & 0x80, exp = (u >> 4) & 7, mant = u & 0x0f;
    var s = ((mant << 3) + 0x84) << exp;
    s -= 0x84;
    MU_TABLE[i] = (sign ? -s : s) / 32768;
  }
})();

var RATE = 16000;
var CHUNK = 960;            // 60 ms at 16 kHz

class EWCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / RATE;
    this.acc = 0; this.sum = 0; this.n = 0;
    this.out = new Int16Array(CHUNK); this.len = 0;
  }
  process(inputs) {
    var input = inputs[0] && inputs[0][0];
    if (!input) return true;
    for (var i = 0; i < input.length; i++) {
      this.sum += input[i]; this.n++; this.acc += 1;
      if (this.acc >= this.step) {
        this.acc -= this.step;
        var v = this.sum / this.n; this.sum = 0; this.n = 0;
        v = Math.max(-1, Math.min(1, v));
        this.out[this.len++] = v * 32767;
        if (this.len === CHUNK) {
          var rms = 0, mu = new Uint8Array(CHUNK);
          for (var k = 0; k < CHUNK; k++) { rms += this.out[k] * this.out[k]; mu[k] = lin2mu(this.out[k]); }
          rms = Math.sqrt(rms / CHUNK) / 32768;
          this.port.postMessage({ pcm: mu, rms: rms }, [mu.buffer]);
          this.len = 0;
        }
      }
    }
    return true;
  }
}

class EWPlayer extends AudioWorkletProcessor {
  constructor() {
    super();
    this.q = {};             // sender id → { buf: Float32Array ring, r, w, size, playing }
    this.step = RATE / sampleRate;
    this.port.onmessage = (e) => {
      var d = e.data;
      if (d.remove) { delete this.q[d.remove]; return; }
      var s = this.q[d.id];
      if (!s) s = this.q[d.id] = { buf: new Float32Array(RATE * 2), r: 0, w: 0, playing: false, pos: 0 };
      var pcm = d.pcm, n = pcm.length, cap = s.buf.length;
      var queued = (s.w - s.r + cap) % cap;
      if (queued + n > RATE * 0.6) { s.r = (s.w - Math.floor(RATE * 0.2) + cap) % cap; }   // too much delay: skip ahead
      for (var i = 0; i < n; i++) { s.buf[s.w] = MU_TABLE[pcm[i]]; s.w = (s.w + 1) % cap; }
    };
  }
  process(_inputs, outputs) {
    var out = outputs[0][0];
    if (!out) return true;
    out.fill(0);
    for (var id in this.q) {
      var s = this.q[id], cap = s.buf.length;
      var queued = (s.w - s.r + cap) % cap;
      if (!s.playing) { if (queued >= RATE * 0.12) s.playing = true; else continue; }
      for (var i = 0; i < out.length; i++) {
        queued = (s.w - s.r + cap) % cap;
        if (queued < 2) { s.playing = false; break; }
        out[i] += s.buf[s.r];
        s.pos += this.step;
        while (s.pos >= 1) { s.pos -= 1; s.r = (s.r + 1) % cap; }
      }
    }
    for (var j = 0; j < out.length; j++) out[j] = Math.max(-1, Math.min(1, out[j]));
    for (var c = 1; c < outputs[0].length; c++) outputs[0][c].set(out);
    return true;
  }
}

registerProcessor('ew-capture', EWCapture);
registerProcessor('ew-player', EWPlayer);
