/* Control center → Test object detection: send one picture to YOLOv8 and show what it found. */
(function () {
  'use strict';
  var video = document.getElementById('dt-video');
  if (!video) return;
  var camBtn = document.getElementById('dt-cam'), snapBtn = document.getElementById('dt-snap'), file = document.getElementById('dt-file');
  var img = document.getElementById('dt-result'), list = document.getElementById('dt-list'), empty = document.getElementById('dt-empty');
  var time = document.getElementById('dt-time');

  function send(blob) {
    var fd = new FormData();
    fd.append('image', blob, 'picture.jpg');
    fd.append('conf', document.getElementById('dt-conf').value);
    fd.append('phone', document.getElementById('dt-phone').value);
    time.textContent = 'checking…';
    EW.api(location.pathname, { method: 'POST', body: fd }).then(function (r) {
      img.src = r.image; img.hidden = false; empty.hidden = true;
      time.textContent = '(' + r.model + ', ' + r.ms + ' ms)';
      list.textContent = '';
      if (!r.detections.length) { list.appendChild(EW.el('li', { class: 'muted', text: 'Nothing detected above the thresholds.' })); return; }
      r.detections.forEach(function (d) {
        var phone = d.name === 'cell phone';
        var parts = [EW.el('span', { class: 'badge ' + (phone ? 'high' : 'present'), text: Math.round(d.confidence * 100) + '%' }),
                     EW.el('strong', { text: d.name })];
        if (phone) parts.push(EW.el('span', { class: 'muted small', text: 'would count as phone use' }));
        list.appendChild(EW.el('li', { class: 'row' }, parts));
      });
    }).catch(function (e) { time.textContent = ''; EW.toast('Check failed', e.message, null, 'alert'); });
  }

  camBtn.addEventListener('click', function () {
    navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 } }, audio: false })
      .then(function (s) { video.srcObject = s; video.hidden = false; snapBtn.disabled = false; camBtn.disabled = true; })
      .catch(function (e) { EW.toast('Camera', EW.cameraError(e), null, 'alert'); });
  });
  snapBtn.addEventListener('click', function () {
    var c = document.createElement('canvas');
    c.width = 640; c.height = Math.round(640 * (video.videoHeight || 480) / (video.videoWidth || 640));
    c.getContext('2d').drawImage(video, 0, 0, c.width, c.height);
    c.toBlob(send, 'image/jpeg', 0.85);
  });
  file.addEventListener('change', function () { if (file.files[0]) send(file.files[0]); });
})();
