/* Face registration: guided capture of ~30 frames (straight, left, right, up, down), then SFace/LBPH training + calibration. */
(function () {
  'use strict';
  var panel = document.getElementById('face-panel');
  var video = document.getElementById('cam');
  var btn = document.getElementById('capture');
  var msg = document.getElementById('msg');
  var prompt = document.getElementById('prompt');
  var bar = document.getElementById('bar');
  var STEPS = [['Look straight at the screen', 10], ['Turn your head slightly left', 5], ['Turn your head slightly right', 5],
    ['Tilt your head slightly up', 4], ['Tilt your head slightly down', 4], ['Look straight again', 4]];
  var TOTAL = STEPS.reduce(function (a, s) { return a + s[1]; }, 0);
  var canvas = document.createElement('canvas');

  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { prompt.textContent = EW.cameraError(null); return; }
  navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 }, facingMode: 'user' }, audio: false })
    .then(function (s) { video.srcObject = s; btn.disabled = false; prompt.textContent = 'Fit your face inside the oval, then press Start.'; })
    .catch(function (e) { prompt.textContent = EW.cameraError(e); });

  function grab() {
    var w = video.videoWidth || 640, h = video.videoHeight || 480;
    var scale = Math.min(1, 960 / w);
    canvas.width = Math.round(w * scale); canvas.height = Math.round(h * scale);
    canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL('image/jpeg', 0.88);
  }
  function wait(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

  btn.addEventListener('click', function () {
    btn.disabled = true;
    msg.textContent = '';
    var frames = [];
    var chain = Promise.resolve();
    STEPS.forEach(function (step) {
      chain = chain.then(function () { prompt.textContent = step[0]; return wait(900); }).then(function () {
        var inner = Promise.resolve();
        for (var i = 0; i < step[1]; i++) {
          inner = inner.then(function () {
            frames.push(grab());
            bar.style.width = Math.round(frames.length * 100 / TOTAL) + '%';
            return wait(230);
          });
        }
        return inner;
      });
    });
    chain.then(function () {
      prompt.textContent = 'Building your face profile…';
      return EW.api(panel.getAttribute('data-api'), { method: 'POST', body: { frames: frames } });
    }).then(function (res) {
      prompt.textContent = 'Done!';
      msg.textContent = 'Face registered' + (res.calibrated ? ' and calibrated' : '') + '. Taking you to your teams…';
      setTimeout(function () { window.location.href = panel.getAttribute('data-home'); }, 1500);
    }).catch(function (err) {
      bar.style.width = '0';
      prompt.textContent = 'Let\'s try again.';
      msg.textContent = err.message;
      btn.disabled = false;
    });
  });
})();
