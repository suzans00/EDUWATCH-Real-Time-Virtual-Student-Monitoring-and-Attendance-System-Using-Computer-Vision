/* EDUWatch meeting app: lobby → meeting (ReactJS + htm, no build step).
 *
 * Video/audio
 *   Peer-to-peer WebRTC first: everyone ↔ instructor, and students ↔ each other unless the teacher turns
 *   "Students see each other" off (video between students is sent at reduced quality). If a direct connection fails
 *   (home routers, mobile data) the pair switches automatically to the EDUWatch Relay: camera,
 *   microphone and screen are carried by the EDUWatch server over the same https address.
 *   Optional LiveKit (SFU) when configured in .env.
 * Also: screen share for everyone (instructor can restrict), whiteboard, polls, chat, hands,
 * reactions, monitoring, focus nudges.
 */
(function () {
  'use strict';
  var h = React.createElement;
  var html = htm.bind(h);
  var useState = React.useState, useEffect = React.useEffect, useRef = React.useRef, useMemo = React.useMemo;

  var root = document.getElementById('meeting-root');
  var d = root.dataset;
  var CFG = {
    sessionId: Number(d.sessionId), title: d.title, team: d.team, teamId: Number(d.teamId), code: d.code, mode: d.mode, role: d.role,
    owner: d.owner === '1', userId: Number(d.userId), name: d.name, color: d.color || '#1d5fbf',
    face: d.face === '1', calibrated: d.calibrated === '1', fps: Math.max(0.5, Number(d.fps) || 2),
    ice: JSON.parse(d.ice || '[]'), joinUrl: d.joinUrl, urls: {
      state: d.state, start: d.start, token: d.token, dashboard: d.dashboard, end: d.end, ackAll: d.ackAll,
      ackBase: d.ackBase, back: d.back, face: d.faceUrl, boardPng: d.boardPng, upload: d.upload,
      recStart: d.recStart, recCurrent: d.recCurrent,
    },
    audioSeconds: Math.max(2, Number(d.audioSeconds) || 5),
  };
  var ROOM_LABEL = { attentive: 'Attentive', distracted: 'Distracted', unknown: 'Unknown' };
  var ROOM_COLOR = { attentive: '#2fae6e', distracted: '#f0a020', unknown: '#b8c0cc' };
  var IS_STUDENT = CFG.role === 'student';
  var LABEL = { present: 'Present', distracted: 'Distracted', sleeping: 'Sleeping', absent: 'Absent' };
  var EMOJIS = ['👍', '❤️', '👏', '😂', '😮', '🎉'];
  var ICONS = '/static/img/icons.svg#i-';
  var COLORS = ['#1b2233', '#1d5fbf', '#c4314b', '#13804b', '#e08a00', '#6a3aa2'];
  var SIZES = [3, 6, 12];

  function Icon(p) { return html`<svg class=${'ic ' + (p.cls || '')} aria-hidden="true"><use href=${ICONS + p.name}></use></svg>`; }
  function initials(n) { return (n || '?').split(/\s+/).filter(Boolean).slice(0, 2).map(function (x) { return x[0].toUpperCase(); }).join(''); }
  function Avatar(p) { return html`<span className=${'avatar ' + (p.size || '') + ' c-' + (p.color || '#1d5fbf').slice(1)} aria-hidden="true">${initials(p.name)}</span>`; }
  function fmtDur(s) { var m = Math.floor(s / 60), x = s % 60; return (m >= 60 ? Math.floor(m / 60) + ':' + ('0' + (m % 60)).slice(-2) : m) + ':' + ('0' + x).slice(-2); }
  function timeOf(iso) { var t = new Date(iso); return isNaN(t) ? '' : t.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }); }
  function uid() { return CFG.userId + '-' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6); }
  function beep() {
    try {
      var ctx = new AudioContext(), o = ctx.createOscillator(), g = ctx.createGain();
      o.frequency.value = 660; g.gain.value = 0.0001; o.connect(g); g.connect(ctx.destination); o.start();
      g.gain.exponentialRampToValueAtTime(0.12, ctx.currentTime + 0.03); g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.5);
      o.stop(ctx.currentTime + 0.55); setTimeout(function () { ctx.close(); }, 800);
    } catch (e) { /* no audio */ }
  }

  // ====================================================================
  // Video elements
  // ====================================================================
  // Browsers may refuse to start sound until the person taps the page (autoplay rules, mostly on phones).
  // Then the video plays silently and the first tap anywhere turns the sound on; a short message says so.
  var soundBlocked = [];
  function soundPrompt(on) {
    var el = document.getElementById('sound-prompt');
    if (on && !el) {
      el = document.createElement('button');
      el.id = 'sound-prompt'; el.type = 'button'; el.className = 'sound-prompt';
      el.textContent = '🔊 Tap here to turn on the class sound';
      document.body.appendChild(el);
    } else if (!on && el) { el.remove(); }
  }
  function unblockSound() {
    var list = soundBlocked.splice(0);
    list.forEach(function (el) { if (!el.isConnected) return; el.muted = false; el.play().catch(function () { soundBlocked.push(el); }); });
    setTimeout(function () { soundPrompt(soundBlocked.some(function (e) { return e.isConnected; })); }, 300);
  }
  document.addEventListener('pointerdown', unblockSound, true);
  document.addEventListener('keydown', unblockSound, true);
  function startPlayback(el, wantSound) {
    var pr = el.play();
    if (!pr || !pr.catch) return;
    pr.catch(function () {
      if (!wantSound) return;
      el.muted = true;                               // show the picture now; sound after the first tap
      el.play().catch(function () {});
      if (soundBlocked.indexOf(el) < 0) soundBlocked.push(el);
      soundPrompt(true);
    });
  }

  function Vid(p) {
    var ref = useRef(null);
    useEffect(function () {
      var el = ref.current;
      if (!el) return undefined;
      if (p.track && p.track.attach) { p.track.attach(el); return function () { p.track.detach(el); }; }
      if (el.srcObject !== (p.stream || null)) el.srcObject = p.stream || null;
      if (p.stream) startPlayback(el, !p.muted);
      return undefined;
    }, [p.track, p.stream]);
    useEffect(function () { if (ref.current) ref.current.muted = !!p.muted; }, [p.muted]);
    return html`<video ref=${ref} autoPlay=${true} playsInline=${true} muted=${!!p.muted} className=${(p.mirror ? 'mirror ' : '') + (p.contain ? 'contain' : '')}></video>`;
  }

  // Plays someone's sound when their video is not shown (camera off, or microphone only).
  function Aud(p) {
    var ref = useRef(null);
    useEffect(function () {
      var el = ref.current;
      if (!el) return undefined;
      if (el.srcObject !== (p.stream || null)) el.srcObject = p.stream || null;
      if (p.stream) startPlayback(el, true);
      return function () { if (el) el.srcObject = null; };
    }, [p.stream]);
    return html`<audio ref=${ref} autoPlay=${true} className="hidden-audio"></audio>`;
  }

  function BitmapCanvas(p) {
    var ref = useRef(null);
    useEffect(function () {
      var c = ref.current;
      var draw = function (bmp) {
        if (!c) return;
        if (c.width !== bmp.width || c.height !== bmp.height) { c.width = bmp.width; c.height = bmp.height; }
        c.getContext('2d').drawImage(bmp, 0, 0);
      };
      return p.subscribe(draw);
    }, [p.subscribe]);
    return html`<canvas ref=${ref} className=${'relay-canvas' + (p.contain ? ' contain' : '')}></canvas>`;
  }

  // ====================================================================
  // Media backends
  // ====================================================================
  function LiveKitBackend(socket, onChange, onError) {
    var LK = window.LivekitClient;
    var room = null, audioEls = {};
    function uidOf(p) {
      try { var m = JSON.parse(p.metadata || '{}'); if (m.userId) return Number(m.userId); } catch (e) { /* ignore */ }
      return Number(String(p.identity).replace(/^u/, ''));
    }
    function rebuild() {
      if (!room) return;
      var next = {};
      [room.localParticipant].concat(Array.from(room.remoteParticipants.values())).forEach(function (p) {
        var cam = p.getTrackPublication(LK.Track.Source.Camera), scr = p.getTrackPublication(LK.Track.Source.ScreenShare);
        next[uidOf(p)] = { cam: cam && cam.track && !cam.isMuted ? cam.track : null, screen: scr && scr.track && !scr.isMuted ? scr.track : null,
          speaking: p.isSpeaking, local: p === room.localParticipant };
      });
      onChange(next);
    }
    return {
      name: 'livekit',
      connect: function (local) {
        return EW.api(CFG.urls.token, { method: 'POST' }).then(function (res) {
          room = new LK.Room({ adaptiveStream: true, dynacast: true, disconnectOnPageLeave: true });
          var E = LK.RoomEvent;
          [E.ParticipantConnected, E.ParticipantDisconnected, E.TrackSubscribed, E.TrackUnsubscribed, E.TrackMuted, E.TrackUnmuted,
            E.LocalTrackPublished, E.LocalTrackUnpublished, E.ActiveSpeakersChanged].forEach(function (ev) { room.on(ev, rebuild); });
          room.on(E.TrackSubscribed, function (track, pub, participant) {
            if (track.kind === 'audio') { var a = track.attach(); a.setAttribute('data-lk', participant.identity); document.body.appendChild(a); audioEls[track.sid] = a; }
          });
          room.on(E.TrackUnsubscribed, function (track) { if (audioEls[track.sid]) { track.detach(audioEls[track.sid]); audioEls[track.sid].remove(); delete audioEls[track.sid]; } });
          room.on(E.Disconnected, function () { onError('Video connection closed.'); });
          room.on(E.Reconnecting, function () { onError('Reconnecting video…'); });
          room.on(E.Reconnected, function () { onError(''); });
          return room.connect(res.url, res.token).then(function () {
            var jobs = [], v = local && local.getVideoTracks()[0], a = local && local.getAudioTracks()[0];
            if (v) jobs.push(room.localParticipant.publishTrack(new LK.LocalVideoTrack(v, undefined, true), { source: LK.Track.Source.Camera, simulcast: true }));
            if (a) jobs.push(room.localParticipant.publishTrack(new LK.LocalAudioTrack(a, undefined, true), { source: LK.Track.Source.Microphone }));
            return Promise.all(jobs).then(function () { rebuild(); room.startAudio().catch(function () {}); });
          });
        });
      },
      setTrackEnabled: function (kind, on) {
        if (!room) return;
        var pub = room.localParticipant.getTrackPublication(kind === 'video' ? LK.Track.Source.Camera : LK.Track.Source.Microphone);
        if (pub && pub.track) (on ? pub.track.unmute() : pub.track.mute()).then(rebuild);
      },
      shareScreen: function (on) {
        if (!room) return Promise.resolve();
        if (!on) { socket.emit('screen_stop'); return room.localParticipant.setScreenShareEnabled(false).then(rebuild); }
        return room.localParticipant.setScreenShareEnabled(true, { audio: false }).then(function () {
          return new Promise(function (resolve, reject) {
            socket.emit('screen_start', {}, function (r) {
              if (r && r.ok) { rebuild(); resolve(); } else { room.localParticipant.setScreenShareEnabled(false); reject(new Error((r && r.error) || 'Not allowed.')); }
            });
          });
        });
      },
      resumeAudio: function () { if (room) room.startAudio().catch(function () {}); },
      leave: function () { if (room) room.disconnect(); Object.keys(audioEls).forEach(function (k) { audioEls[k].remove(); }); room = null; },
      onSignal: function () {}, peerJoined: function () {}, peerLeft: function () {},
    };
  }

  function P2PBackend(socket, hub, media, onChange, onError) {
    var peers = {};          // socket sid → { pc, userId, stream, connected }
    var relayed = {};        // userId → sid (pairs carried by the EDUWatch Relay)
    var local = null;
    var mode = media.mode || 'auto';
    var timeoutMs = Math.max(4, Number(media.p2pTimeout) || 10) * 1000;
    var peerVideo = media.peerVideo !== false;   // students see and hear each other (teacher's meeting option)
    var known = {};                              // socket sid → participant (to connect later if the option changes)
    function emitMedia() {
      var next = {};
      next[CFG.userId] = { camStream: local, local: true };
      Object.keys(peers).forEach(function (sid) { var p = peers[sid]; if (p.stream && relayed[p.userId] !== sid) next[p.userId] = { camStream: p.stream }; });
      Object.keys(relayed).forEach(function (u) { next[u] = { relay: true, sid: relayed[u] }; });
      onChange(next, Object.keys(relayed).length);
    }
    function allowed(p) {
      if (!p || p.userId === CFG.userId) return false;
      if (!IS_STUDENT) return p.role === 'student';
      return p.role === 'instructor' || (peerVideo && p.role === 'student');
    }
    // who starts the connection: a student calls the teacher; between two students, the lower user id calls
    function iOffer(p) { return IS_STUDENT && (p.role === 'instructor' || CFG.userId < p.userId); }
    function studentPair(sid) { return IS_STUDENT && known[sid] && known[sid].role === 'student'; }
    function limitQuality(pc) {                  // student ↔ student video at reduced quality, so phones cope
      pc.getSenders().forEach(function (snd) {
        if (!snd.track || snd.track.kind !== 'video' || !snd.getParameters) return;
        var prm = snd.getParameters();
        if (!prm.encodings || !prm.encodings.length) prm.encodings = [{}];
        prm.encodings[0].maxBitrate = 300000;
        prm.encodings[0].scaleResolutionDownBy = 2;
        snd.setParameters(prm).catch(function () {});
      });
    }
    function close(sid) { var p = peers[sid]; if (!p) return; p.pc.close(); delete peers[sid]; }
    function fallback(sid, userId) {
      if (relayed[userId] === sid) return;
      if (known[sid] && !allowed(known[sid])) return;   // the option was turned off meanwhile
      if (mode === 'p2p') { onError('A direct video connection failed and the relay is turned off (MEDIA_MODE=p2p).'); return; }
      close(sid);
      relayed[userId] = sid;
      hub.want(sid, true);
      emitMedia();
    }
    function watch(sid, userId) {
      setTimeout(function () { var p = peers[sid]; if (relayed[userId] !== sid && (!p || !p.connected)) fallback(sid, userId); }, timeoutMs);
    }
    function makePc(sid, userId) {
      close(sid);
      var pc = new RTCPeerConnection({ iceServers: CFG.ice });
      var rec = peers[sid] = { pc: pc, userId: userId, stream: null, connected: false };
      if (local) local.getTracks().forEach(function (t) { pc.addTrack(t, local); });
      pc.ontrack = function (ev) { rec.stream = ev.streams[0]; emitMedia(); };
      pc.onicecandidate = function (ev) { if (ev.candidate) socket.emit('webrtc_signal', { to: sid, data: { type: 'candidate', candidate: ev.candidate.toJSON() } }); };
      pc.onconnectionstatechange = function () {
        if (pc.connectionState === 'connected') { rec.connected = true; if (studentPair(sid)) limitQuality(pc); }
        if (pc.connectionState === 'failed' || (pc.connectionState === 'disconnected' && !rec.connected)) fallback(sid, userId);
      };
      return pc;
    }
    function offerTo(sid, userId) {
      var pc = makePc(sid, userId);
      pc.createOffer().then(function (o) { return pc.setLocalDescription(o); })
        .then(function () { socket.emit('webrtc_signal', { to: sid, data: { type: 'offer', sdp: pc.localDescription.sdp } }); })
        .catch(function (e) { console.error(e); fallback(sid, userId); });
    }
    var api = {
      name: 'p2p',
      connect: function (stream, participants) { local = stream; emitMedia(); participants.forEach(api.peerJoined); return Promise.resolve(); },
      peerJoined: function (p) {
        known[p.sid] = p;
        if (!allowed(p) || peers[p.sid] || relayed[p.userId] === p.sid) return;
        if (mode === 'relay') { fallback(p.sid, p.userId); return; }
        if (iOffer(p)) offerTo(p.sid, p.userId);
        watch(p.sid, p.userId);
      },
      setPeerVideo: function (on) {
        on = on !== false;
        if (on === peerVideo) return;
        peerVideo = on;
        if (!IS_STUDENT) return;
        if (on) { Object.keys(known).forEach(function (sid) { api.peerJoined(known[sid]); }); return; }
        Object.keys(known).forEach(function (sid) {
          var p = known[sid];
          if (p.role !== 'student') return;
          close(sid);
          if (relayed[p.userId] === sid) { hub.want(sid, false); delete relayed[p.userId]; hub.forget(sid); }
        });
        emitMedia();
      },
      peerLeft: function (p) {
        delete known[p.sid];
        close(p.sid);
        if (relayed[p.userId] === p.sid) { delete relayed[p.userId]; hub.forget(p.sid); }
        emitMedia();
      },
      onSignal: function (msg) {
        var dta = msg.data;
        if (relayed[msg.userId] === msg.from) return;
        if (dta.type === 'offer') {
          if (known[msg.from] && !allowed(known[msg.from])) return;
          var pc = makePc(msg.from, msg.userId);
          pc.setRemoteDescription({ type: 'offer', sdp: dta.sdp })
            .then(function () { return pc.createAnswer(); })
            .then(function (a) { return pc.setLocalDescription(a); })
            .then(function () { socket.emit('webrtc_signal', { to: msg.from, data: { type: 'answer', sdp: pc.localDescription.sdp } }); })
            .catch(function (e) { console.error(e); });
        } else if (dta.type === 'answer' && peers[msg.from]) {
          peers[msg.from].pc.setRemoteDescription({ type: 'answer', sdp: dta.sdp }).catch(function (e) { console.error(e); });
        } else if (dta.type === 'candidate' && peers[msg.from] && dta.candidate) {
          peers[msg.from].pc.addIceCandidate(dta.candidate).catch(function () {});
        }
      },
      setTrackEnabled: function () { emitMedia(); },
      shareScreen: function (on) {
        if (!on) { hub.stopScreen(); socket.emit('screen_stop'); return Promise.resolve(); }
        return navigator.mediaDevices.getDisplayMedia({ video: { frameRate: 5 }, audio: false }).then(function (s) {
          return new Promise(function (resolve, reject) {
            socket.emit('screen_start', {}, function (r) {
              if (!r || !r.ok) { s.getTracks().forEach(function (t) { t.stop(); }); reject(new Error((r && r.error) || 'Not allowed.')); return; }
              s.getVideoTracks()[0].onended = function () { window.dispatchEvent(new Event('ew:screen-ended')); };
              hub.startScreen(s);
              resolve();
            });
          });
        });
      },
      resumeAudio: function () { hub.resume(); },
      leave: function () { Object.keys(peers).forEach(close); hub.stopScreen(); },
    };
    return api;
  }

  // ====================================================================
  // Lobby
  // ====================================================================
  function Lobby(props) {
    var _s = useState(null), stream = _s[0], setStream = _s[1];
    var _e = useState(''), err = _e[0], setErr = _e[1];
    var _cam = useState(true), camOn = _cam[0], setCamOn = _cam[1];
    var _mic = useState(!IS_STUDENT), micOn = _mic[0], setMicOn = _mic[1];
    var _dv = useState({ cams: [], mics: [] }), devices = _dv[0], setDevices = _dv[1];
    var _cid = useState(''), camId = _cid[0], setCamId = _cid[1];
    var _mid = useState(''), micId = _mid[0], setMicId = _mid[1];
    var _lvl = useState(0), level = _lvl[0], setLevel = _lvl[1];
    var _st = useState(props.status), status = _st[0], setStatus = _st[1];
    var _busy = useState(false), busy = _busy[0], setBusy = _busy[1];
    var _room = useState(false), roomMode = _room[0], setRoomMode = _room[1];
    var streamRef = useRef(null);

    useEffect(function () {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { setErr(EW.cameraError(null)); return undefined; }
      var cancelled = false;
      var constraints = {
        video: { width: { ideal: 1280 }, height: { ideal: 720 }, facingMode: 'user', deviceId: camId ? { exact: camId } : undefined },
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, deviceId: micId ? { exact: micId } : undefined },
      };
      navigator.mediaDevices.getUserMedia(constraints)
        .catch(function () { return navigator.mediaDevices.getUserMedia({ video: constraints.video, audio: false }); })
        .then(function (s) {
          if (cancelled) { s.getTracks().forEach(function (t) { t.stop(); }); return; }
          if (streamRef.current) streamRef.current.getTracks().forEach(function (t) { t.stop(); });
          streamRef.current = s;
          s.getAudioTracks().forEach(function (t) { t.enabled = micOn; });
          s.getVideoTracks().forEach(function (t) { t.enabled = camOn; });
          setStream(s); setErr('');
          return navigator.mediaDevices.enumerateDevices().then(function (list) {
            setDevices({ cams: list.filter(function (x) { return x.kind === 'videoinput'; }), mics: list.filter(function (x) { return x.kind === 'audioinput'; }) });
          });
        })
        .catch(function (e) { setErr(EW.cameraError(e)); });
      return function () { cancelled = true; };
    }, [camId, micId]);

    useEffect(function () {
      if (!stream || !stream.getAudioTracks().length || !window.AudioContext) return undefined;
      var ctx = new AudioContext(), an = ctx.createAnalyser();
      an.fftSize = 256;
      ctx.createMediaStreamSource(stream).connect(an);
      var buf = new Uint8Array(an.frequencyBinCount), raf;
      (function loop() { an.getByteFrequencyData(buf); var sum = 0; for (var i = 0; i < buf.length; i++) sum += buf[i]; setLevel(Math.min(100, sum / buf.length * 1.6)); raf = requestAnimationFrame(loop); })();
      return function () { cancelAnimationFrame(raf); ctx.close(); };
    }, [stream]);

    useEffect(function () {
      if (status === 'live') return undefined;
      var t = setInterval(function () {
        EW.api(CFG.urls.state).then(function (r) { setStatus(r.status); if (r.status === 'ended') window.location.href = CFG.urls.back; }).catch(function () {});
      }, 4000);
      return function () { clearInterval(t); };
    }, [status]);

    function toggle(kind) {
      var on = kind === 'video' ? !camOn : !micOn;
      if (stream) (kind === 'video' ? stream.getVideoTracks() : stream.getAudioTracks()).forEach(function (t) { t.enabled = on; });
      (kind === 'video' ? setCamOn : setMicOn)(on);
    }
    function join() {
      setBusy(true);
      var go = status === 'live' ? Promise.resolve() : EW.api(CFG.urls.start, { method: 'POST' });
      go.then(function () { props.onJoin(streamRef.current, { cam: camOn, mic: micOn, room: roomMode }); }).catch(function (e) { setErr(e.message); setBusy(false); });
    }
    var canJoin = status === 'live' || CFG.owner;
    return html`
      <div className="lobby">
        <div className="box">
          <div>
            <div className="preview">
              ${stream && camOn ? html`<${Vid} stream=${stream} muted=${true} mirror=${true} />` : html`<${Avatar} name=${CFG.name} color=${CFG.color} size="xl" />`}
              <div className="toggles">
                <button className=${'tbtn' + (camOn ? '' : ' off')} type="button" aria-pressed=${camOn} aria-label=${camOn ? 'Turn camera off' : 'Turn camera on'} onClick=${function () { toggle('video'); }}><${Icon} name=${camOn ? 'cam' : 'cam-off'} /></button>
                <button className=${'tbtn' + (micOn ? '' : ' off')} type="button" aria-pressed=${micOn} aria-label=${micOn ? 'Mute microphone' : 'Unmute microphone'} onClick=${function () { toggle('audio'); }} disabled=${!stream || !stream.getAudioTracks().length}><${Icon} name=${micOn ? 'mic' : 'mic-off'} /></button>
              </div>
            </div>
            <div className="meter" aria-hidden="true"><span ref=${function (e) { if (e) e.style.width = (micOn ? level : 0) + '%'; }}></span></div>
          </div>
          <div className="stack">
            <div><p className="note">${CFG.team}</p><h1>${CFG.title}</h1></div>
            ${props.error && html`<div className="flash error" role="alert">${props.error}</div>`}
            ${err && html`<div className="flash error" role="alert">${err}</div>`}
            <div className="card-dark">
              <div className="field"><label htmlFor="cam-sel">Camera</label>
                <select id="cam-sel" value=${camId} onChange=${function (e) { setCamId(e.target.value); }}>
                  <option value="">Default camera</option>
                  ${devices.cams.map(function (c, i) { return html`<option key=${c.deviceId || i} value=${c.deviceId}>${c.label || 'Camera ' + (i + 1)}</option>`; })}
                </select></div>
              <div className="field"><label htmlFor="mic-sel">Microphone</label>
                <select id="mic-sel" value=${micId} onChange=${function (e) { setMicId(e.target.value); }}>
                  <option value="">Default microphone</option>
                  ${devices.mics.map(function (c, i) { return html`<option key=${c.deviceId || i} value=${c.deviceId}>${c.label || 'Microphone ' + (i + 1)}</option>`; })}
                </select></div>
              ${IS_STUDENT && html`<p className="note camera-notice"><strong>Camera use notice:</strong> during a monitored class your camera is analysed on the class server for attendance and attention; video is not stored unless someone records the class, and only your instructor sees the results. Turning the camera off needs your instructor's approval, and camera-off time is not counted as verified presence.
                ${!CFG.face && html` <strong>Your face is not registered</strong> — <a href=${CFG.urls.face}>register it</a> so attendance can be face-verified.`}</p>`}
              ${CFG.owner && html`<label className="check room-opt"><input type="checkbox" checked=${roomMode} onChange=${function (e) { setRoomMode(e.target.checked); }} />
                <span>Use this device as the <strong>classroom camera</strong> (point it at a real classroom; YOLOv8 counts and tracks every student)</span></label>`}
              <button className="btn block join" type="button" disabled=${busy || !canJoin} onClick=${join}>
                ${busy && !roomMode ? 'Connecting to classroom…' : roomMode ? 'Start classroom camera' : status === 'live' ? 'Join now' : CFG.owner ? 'Start meeting' : 'Waiting for the instructor to start…'}</button>
              <p className="note mt-s"><a href=${CFG.urls.back}>Back to the classroom</a></p>
            </div>
          </div>
        </div>
      </div>`;
  }

  // ====================================================================
  // Tiles
  // ====================================================================
  function Tile(p) {
    var pt = p.p, m = p.media || {}, mon = p.mon, hub = p.hub;
    var userId = pt ? pt.userId : 0;
    var sub = useMemo(function () { return function (cb) { return hub.subscribe(userId, cb); }; }, [userId]);
    var label = (pt ? pt.name : 'Participant') + (m.local ? ' (you)' : '');
    var body;
    var camOff = pt && pt.cam === false && !m.local;
    if (m.relay && !camOff) {
      body = html`<${BitmapCanvas} subscribe=${sub} />`;
    } else {
      var track = m.cam, stream = m.camStream;
      var hasVideo = !!(track || (stream && stream.getVideoTracks().some(function (t) { return t.enabled && t.readyState === 'live'; })));
      if (camOff && CFG.mode !== 'livekit') hasVideo = false;
      var hasAudio = !m.local && CFG.mode !== 'livekit' && stream && stream.getAudioTracks().length > 0;
      body = hasVideo ? html`<${Vid} track=${track} stream=${stream} muted=${m.local || CFG.mode === 'livekit'} mirror=${m.local} />`
        : html`<${Avatar} name=${pt ? pt.name : '?'} color=${pt ? pt.color : '#1d5fbf'} />${hasAudio && html`<${Aud} stream=${stream} />`}`;
    }
    return html`
      <div className=${'vtile' + (m.speaking ? ' speaking' : '') + (mon && !camOff ? ' st-' + mon.status : '')} aria-label=${label + (mon ? ', ' + (camOff ? 'camera off' : LABEL[mon.status]) : '')}>
        ${body}
        ${pt && pt.hand && html`<span className="hand" title="Hand raised"><${Icon} name="hand" cls="sm" /></span>`}
        ${mon && (camOff ? html`<span className="mon"><span className="badge">Camera off</span></span>`
          : html`<span className="mon"><span className="att">${Math.round(mon.attention)}%</span><span className=${'badge ' + mon.status}>${LABEL[mon.status]}</span></span>`)}
        <span className="label">${pt && pt.mic === false ? html`<${Icon} name="mic-off" cls="sm" />` : null}<span>${label}</span>
          ${m.relay && html`<span className="relay-tag" title="Carried by the EDUWatch relay">relay</span>`}</span>
      </div>`;
  }

  function ScreenStage(p) {
    var hub = p.hub;
    var sub = useMemo(function () { return function (cb) { return hub.onScreen(cb); }; }, [hub]);
    return html`<div className="spot"><div className="vtile screen">
      ${p.track ? html`<${Vid} track=${p.track} muted=${true} contain=${true} />`
        : p.localStream ? html`<${Vid} stream=${p.localStream} muted=${true} contain=${true} />`
        : html`<${BitmapCanvas} subscribe=${sub} contain=${true} />`}
      <span className="label"><${Icon} name="share" cls="sm" /><span>${p.name} presenting</span></span>
      ${p.canStop && html`<button className="btn danger small stop-share" type="button" onClick=${p.onStop}>Stop presenting</button>`}
    </div></div>`;
  }

  // ====================================================================
  // Whiteboard
  // ====================================================================
  function Board(p) {
    var canvasRef = useRef(null), wrapRef = useRef(null);
    var _tool = useState('pen'), tool = _tool[0], setTool = _tool[1];
    var _color = useState(COLORS[1]), color = _color[0], setColor = _color[1];
    var _size = useState(SIZES[0]), size = _size[0], setSize = _size[1];
    var draft = useRef(null), lastLive = useRef(0), erased = useRef([]);
    var ops = p.ops, live = p.live;

    function paint() {
      var c = canvasRef.current, wrap = wrapRef.current;
      if (!c || !wrap) return;
      var w = wrap.clientWidth, hgt = Math.round(w * 9 / 16);
      if (hgt > wrap.clientHeight && wrap.clientHeight > 100) { hgt = wrap.clientHeight; w = Math.round(hgt * 16 / 9); }
      var dpr = window.devicePixelRatio || 1;
      if (c.width !== Math.round(w * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(hgt * dpr); c.style.width = w + 'px'; c.style.height = hgt + 'px'; }
      var ctx = c.getContext('2d');
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      var all = ops.filter(function (o) { return erased.current.indexOf(o.id) < 0; }).concat(Object.keys(live).map(function (k) { return live[k]; }));
      if (draft.current) all = all.concat([draft.current]);
      EWBoard.render(ctx, all, w, hgt);
    }
    useEffect(paint);
    useEffect(function () { window.addEventListener('resize', paint); return function () { window.removeEventListener('resize', paint); }; }, []);

    function pos(e) {
      var r = canvasRef.current.getBoundingClientRect();
      return [Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)), Math.max(0, Math.min(1, (e.clientY - r.top) / r.height))];
    }
    function sendLive() {
      var now = performance.now();
      if (now - lastLive.current > 70 && draft.current) { lastLive.current = now; p.socket.emit('wb_live', { op: draft.current }); }
    }
    function down(e) {
      if (!p.canDraw) return;
      e.preventDefault();
      canvasRef.current.setPointerCapture(e.pointerId);
      var xy = pos(e);
      if (tool === 'eraser') { erased.current = EWBoard.hit(ops, xy[0], xy[1], 0.012); paint(); return; }
      if (tool === 'text') {
        var t = window.prompt('Text to place on the whiteboard:');
        if (t && t.trim()) p.commit({ id: uid(), tool: 'text', color: color, size: size, pts: xy, text: t.trim().slice(0, 300) });
        return;
      }
      draft.current = { id: uid(), tool: tool, color: color, size: size, pts: tool === 'pen' || tool === 'hl' ? xy : xy.concat(xy) };
      paint();
    }
    function move(e) {
      if (!p.canDraw) return;
      var xy = pos(e);
      if (tool === 'eraser' && e.buttons) {
        EWBoard.hit(ops, xy[0], xy[1], 0.012).forEach(function (id) { if (erased.current.indexOf(id) < 0) erased.current.push(id); });
        paint(); return;
      }
      var dft = draft.current;
      if (!dft) return;
      if (dft.tool === 'pen' || dft.tool === 'hl') {
        var n = dft.pts.length, dx = xy[0] - dft.pts[n - 2], dy = xy[1] - dft.pts[n - 1];
        if (dx * dx + dy * dy > 0.000004) dft.pts.push(Math.round(xy[0] * 10000) / 10000, Math.round(xy[1] * 10000) / 10000);
      } else { dft.pts[2] = xy[0]; dft.pts[3] = xy[1]; }
      sendLive();
      paint();
    }
    function up() {
      if (tool === 'eraser') {
        if (erased.current.length) p.remove(erased.current.slice());
        erased.current = [];
        return;
      }
      if (draft.current) { var op = draft.current; draft.current = null; p.commit(op); }
    }
    function download() {
      var a = document.createElement('a');
      a.href = canvasRef.current.toDataURL('image/png');
      a.download = 'whiteboard-' + CFG.title.replace(/[^A-Za-z0-9]+/g, '-') + '.png';
      a.click();
    }
    function saveToTeam() {
      canvasRef.current.toBlob(function (blob) {
        var fd = new FormData();
        fd.append('file', blob, 'whiteboard.png');
        EW.api(CFG.urls.boardPng, { method: 'POST', body: fd }).then(function () { EW.toast('Saved', 'The whiteboard was saved to the team Files and posted in General.'); })
          .catch(function (e) { EW.toast('Not saved', e.message, null, 'alert'); });
      }, 'image/png');
    }
    var tools = [['pen', 'Pen'], ['hl', 'Highlighter'], ['line', 'Line'], ['arrow', 'Arrow'], ['rect', 'Rectangle'], ['ellipse', 'Ellipse'], ['text', 'Text'], ['eraser', 'Eraser']];
    return html`<div className="spot board-stage">
      ${p.canDraw && html`<div className="board-tools" role="toolbar" aria-label="Whiteboard tools">
        ${tools.map(function (t) { return html`<button key=${t[0]} type="button" className=${'tool' + (tool === t[0] ? ' on' : '')} aria-pressed=${tool === t[0]} onClick=${function () { setTool(t[0]); }}>${t[1]}</button>`; })}
        <span className="sep"></span>
        ${COLORS.map(function (c) { return html`<button key=${c} type="button" className=${'swatch' + (color === c ? ' on' : '')} aria-label=${'Colour ' + c} aria-pressed=${color === c}
          ref=${function (e) { if (e) e.style.background = c; }} onClick=${function () { setColor(c); }}></button>`; })}
        <span className="sep"></span>
        ${SIZES.map(function (s, i) { return html`<button key=${s} type="button" className=${'tool' + (size === s ? ' on' : '')} aria-pressed=${size === s} onClick=${function () { setSize(s); }}>${['Thin', 'Medium', 'Thick'][i]}</button>`; })}
        <span className="sep"></span>
        <button type="button" className="tool" onClick=${p.undo}>Undo</button>
        ${CFG.owner && html`<button type="button" className="tool" onClick=${p.clear}>Clear</button>`}
        <button type="button" className="tool" onClick=${download}>Download</button>
        ${CFG.owner && html`<button type="button" className="tool" onClick=${saveToTeam}>Save to classroom</button>`}
      </div>`}
      <div className="board-wrap" ref=${wrapRef}>
        <canvas ref=${canvasRef} className=${'board' + (p.canDraw ? ' can-draw' : '')} aria-label="Whiteboard"
          onPointerDown=${down} onPointerMove=${move} onPointerUp=${up} onPointerCancel=${up}></canvas>
      </div>
      ${!p.canDraw && html`<p className="small board-note">${CFG.owner ? '' : 'Only the instructor can draw right now.'}</p>`}
    </div>`;
  }

  // ====================================================================
  // Side panels
  // ====================================================================
  function ChatPanel(p) {
    var _t = useState(''), text = _t[0], setText = _t[1];
    var _f = useState(null), file = _f[0], setFile = _f[1];
    var _b = useState(false), busy = _b[0], setBusy = _b[1];
    var box = useRef(null), fileRef = useRef(null);
    useEffect(function () { if (box.current) box.current.scrollTop = box.current.scrollHeight; }, [p.chat.length]);
    function send(e) {
      e.preventDefault();
      var body = text.trim();
      if (!body && !file) return;
      if (!file) { p.socket.emit('meeting_chat', { body: body }); setText(''); return; }
      var fd = new FormData();
      fd.append('file', file);
      setBusy(true);
      EW.api(CFG.urls.upload, { method: 'POST', body: fd }).then(function (r) {
        p.socket.emit('meeting_chat', { body: body, fileId: r.file.id });
        setText(''); setFile(null); if (fileRef.current) fileRef.current.value = ''; setBusy(false);
      }).catch(function (err) { setBusy(false); EW.toast('File not shared', err.message, null, 'alert'); });
    }
    function FileBits(m) {
      if (!m.file) return null;
      return html`${m.file.image && html`<a href=${m.file.url} target="_blank" rel="noopener"><img src=${m.file.preview} alt=${m.file.name} loading="lazy" /></a>`}
        <a className="file-link" href=${m.file.url}>📎 ${m.file.name}</a>`;
    }
    return html`<${React.Fragment}>
      <div className="sbody" ref=${box}>
        ${p.chat.length === 0 ? html`<p className="muted small">Messages sent here are visible to everyone in the meeting and saved with it.</p>` : null}
        <div className="mchat">${p.chat.map(function (m) {
          return html`<div key=${m.id} className=${'m' + (m.userId === CFG.userId ? ' mine' : '')}><div className="who"><strong>${m.name}</strong> · ${timeOf(m.at)}</div>
            <div className="txt">${FileBits(m)}${m.body && html`<div>${m.body}</div>`}</div></div>`; })}</div>
      </div>
      <div className="sfoot">
        ${file && html`<span className="file-chip">📎 ${file.name} <button type="button" aria-label="Remove attachment" onClick=${function () { setFile(null); if (fileRef.current) fileRef.current.value = ''; }}>×</button></span>`}
        <form onSubmit=${send}>
        <label className="btn subtle icon attach" title="Share a file or photo"><${Icon} name="attach" /><span className="sr-only">Attach a file</span>
          <input ref=${fileRef} type="file" className="file-input" onChange=${function (e) { setFile(e.target.files[0] || null); }} /></label>
        <label className="sr-only" htmlFor="mchat-in">Message</label>
        <textarea id="mchat-in" value=${text} maxLength="2000" placeholder="Type a message" onInput=${function (e) { setText(e.target.value); }}
          onKeyDown=${function (e) { if (e.key === 'Enter' && !e.shiftKey) send(e); }}></textarea>
        <button className="btn icon" type="submit" aria-label="Send" disabled=${busy}><${Icon} name="send" /></button></form></div>
    </${React.Fragment}>`;
  }

  function PeoplePanel(p) {
    var s = p.settings;
    function set(k, v) { var o = {}; o[k] = v; p.socket.emit('meeting_settings', o); }
    return html`<div className="sbody">
      ${CFG.owner && html`<div className="card-lite">
        <h3>Meeting options</h3>
        <label className="check"><input type="checkbox" checked=${s.allowShare} onChange=${function (e) { set('allowShare', e.target.checked); }} /> Students can share their screen</label>
        <label className="check"><input type="checkbox" checked=${s.allowDraw} onChange=${function (e) { set('allowDraw', e.target.checked); }} /> Students can draw on the whiteboard</label>
        <label className="check"><input type="checkbox" checked=${s.allowRecord !== false} onChange=${function (e) { set('allowRecord', e.target.checked); }} /> Students can record the class for themselves</label>
        <label className="check"><input type="checkbox" checked=${s.peerVideo !== false} onChange=${function (e) { set('peerVideo', e.target.checked); }} /> Students see and hear each other <span className="muted small">(turn off for very large classes or slow internet)</span></label>
        <label className="check"><input type="checkbox" checked=${s.nudges} onChange=${function (e) { set('nudges', e.target.checked); }} /> Focus reminders for distracted students</label>
        <div className="row mt-s"><button className="btn secondary small" type="button" onClick=${function () { p.socket.emit('mute_all'); EW.toast('Muted', 'Asked everyone to mute.'); }}><${Icon} name="mic-off" cls="sm" /> Mute all</button>
          <button className="btn secondary small" type="button" data-copy=${CFG.joinUrl}><${Icon} name="link" cls="sm" /> Copy invite link</button></div>
      </div>`}
      <ul className="plist mt-s">${p.people.map(function (x) {
        return html`<li key=${x.sid}><${Avatar} name=${x.name} color=${x.color} />
          <span className="grow"><strong>${x.name}${x.userId === CFG.userId ? ' (you)' : ''}</strong><div className="sub">${x.role === 'instructor' ? 'Instructor' : 'Student'}${p.relayed[x.userId] ? ' · via relay' : ''}${x.screen ? ' · presenting' : ''}</div></span>
          <span className="icons">
            ${x.hand && html`<span title="Hand raised"><${Icon} name="hand" cls="sm" /></span>`}
            <${Icon} name=${x.mic ? 'mic' : 'mic-off'} cls="sm" /><${Icon} name=${x.cam ? 'cam' : 'cam-off'} cls="sm" />
          </span>
          ${CFG.owner && x.hand && x.userId !== CFG.userId && html`<button className="btn subtle small" type="button" onClick=${function () { p.socket.emit('raise_hand', { sid: x.sid, up: false }); }}>Lower</button>`}
        </li>`; })}</ul>
    </div>`;
  }

  function PollsPanel(p) {
    var _q = useState(''), q = _q[0], setQ = _q[1];
    var _o = useState(['', '']), opts = _o[0], setOpts = _o[1];
    var _c = useState(-1), correct = _c[0], setCorrect = _c[1];
    function create(e) {
      e.preventDefault();
      p.socket.emit('poll_create', { question: q, options: opts, correct: correct >= 0 ? correct : null }, function (r) {
        if (r && r.ok) { setQ(''); setOpts(['', '']); setCorrect(-1); p.onCreated(r.poll); } else EW.toast('Poll not sent', (r && r.error) || 'Try again.', null, 'alert');
      });
    }
    function vote(poll, i) {
      p.socket.emit('poll_vote', { pollId: poll.id, option: i }, function (r) { if (r && r.ok) p.onVoted(poll.id, i); else EW.toast('Vote not saved', (r && r.error) || '', null, 'alert'); });
    }
    function Bars(poll) {
      var total = (poll.counts || []).reduce(function (a, b) { return a + b; }, 0);
      return html`<ul className="poll-bars">${poll.options.map(function (o, i) {
        var n = (poll.counts || [])[i] || 0, pct = total ? Math.round(n * 100 / total) : 0;
        return html`<li key=${i} className=${poll.correct === i ? 'right' : ''}><div className="row"><span className="grow">${o}${poll.correct === i ? ' ✓' : ''}${poll.myVote === i ? ' (your vote)' : ''}</span><strong>${pct}%</strong><span className="muted small">${n}</span></div>
          <div className="bar"><span ref=${function (e) { if (e) e.style.width = pct + '%'; }}></span></div></li>`; })}</ul>`;
    }
    return html`<div className="sbody">
      ${CFG.owner && html`<form className="card-lite" onSubmit=${create}>
        <h3>New poll or quick quiz</h3>
        <div className="field"><label htmlFor="pq">Question</label><input id="pq" type="text" maxLength="300" value=${q} onInput=${function (e) { setQ(e.target.value); }} required /></div>
        ${opts.map(function (o, i) { return html`<div className="row poll-opt" key=${i}>
          <input type="text" aria-label=${'Option ' + (i + 1)} maxLength="120" value=${o} placeholder=${'Option ' + (i + 1)} onInput=${function (e) { var n = opts.slice(); n[i] = e.target.value; setOpts(n); }} />
          <label className="check small" title="Mark as the right answer"><input type="radio" name="correct" checked=${correct === i} onChange=${function () { setCorrect(i); }} /> right</label></div>`; })}
        <div className="row mt-s">${opts.length < 6 && html`<button type="button" className="btn secondary small" onClick=${function () { setOpts(opts.concat([''])); }}>+ Option</button>`}
          <button type="submit" className="btn small">Launch poll</button></div>
      </form>`}
      ${p.polls.length === 0 && html`<p className="muted small mt-s">${CFG.owner ? 'Polls you launch appear for every student instantly.' : 'No polls yet.'}</p>`}
      ${p.polls.slice().reverse().map(function (poll) {
        return html`<div className="poll" key=${poll.id}>
          <div className="row"><strong className="grow">${poll.question}</strong><span className=${'badge ' + (poll.open ? 'live' : '')}>${poll.open ? 'Open' : 'Closed'}</span></div>
          ${CFG.owner || !poll.open ? Bars(poll) : html`<div className="poll-choices">${poll.options.map(function (o, i) {
            return html`<button key=${i} type="button" className=${'btn ' + (poll.myVote === i ? '' : 'secondary') + ' block'} onClick=${function () { vote(poll, i); }}>${o}</button>`; })}
            ${poll.myVote !== null && poll.myVote !== undefined && html`<p className="small muted">Vote recorded — you can change it until the poll closes.</p>`}</div>`}
          ${CFG.owner && poll.open && html`<button type="button" className="btn secondary small mt-s" onClick=${function () { p.socket.emit('poll_close', { pollId: poll.id }); }}>Close poll & show results</button>`}
        </div>`; })}
    </div>`;
  }

  // Student: ask the teacher to turn the camera off (reason required) or to have it back on.
  function CamRequestForm(p) {
    var _r = useState(''), reason = _r[0], setReason = _r[1];
    var off = p.kind === 'camera_off';
    return html`<form className="nudge camreq" role="dialog" aria-label=${off ? 'Request camera off' : 'Request camera access'}
        onSubmit=${function (e) { e.preventDefault(); p.onSend(p.kind, reason.trim()); }}>
      <span className="big" aria-hidden="true">📷</span>
      <div className="grow">
        <strong>${off ? 'Request camera off' : 'Request camera access'}</strong>
        <div className="small">${off ? 'This class is monitored, so your teacher must approve turning your camera off. Camera-off time is not counted as verified presence.' : 'Your teacher turned your camera off. Ask to have it back on.'}</div>
        <label className="sr-only" htmlFor="camreq-reason">Reason</label>
        <input id="camreq-reason" type="text" maxLength="300" required=${off} placeholder=${off ? 'Reason (for example: poor connection)' : 'Reason (optional)'}
          value=${reason} onInput=${function (e) { setReason(e.target.value); }} />
      </div>
      <button className="btn small" type="submit">Send request</button>
      <button className="btn subtle small" type="button" onClick=${p.onCancel}>Cancel</button>
    </form>`;
  }

  // Teacher's table of the class: who has joined, since when, camera / mic, attention.
  function StudentTable(p) {
    function stateText(s) {
      if (!s.online) return s.joinedAt ? 'Left' : 'Not joined';
      var pp = p.byUser[s.id] || {};
      if (!pp.cam) return 'Camera off';
      return s.status === 'absent' ? 'Face not seen' : LABEL[s.status];
    }
    function control(s, kind, on) {
      p.socket.emit('media_control', { userId: s.id, kind: kind, on: on }, function (r) {
        if (!r || !r.ok) { EW.toast('Not changed', (r && r.error) || 'Please try again.', null, 'alert'); return; }
        var what = kind === 'cam' ? 'camera' : 'microphone';
        EW.toast(on ? 'Asked to turn on' : 'Turned off', on ? s.name + ' is asked to turn their ' + what + ' on.' : s.name + "'s " + what + ' is off until you allow it.');
      });
    }
    function device(s, pp, kind) {
      if (!s.online) return '—';
      var isOn = kind === 'cam' ? pp.cam : pp.mic, locked = kind === 'cam' ? pp.camLocked : pp.micLocked;
      var icon = kind === 'cam' ? (isOn ? 'cam' : 'cam-off') : (isOn ? 'mic' : 'mic-off');
      var what = kind === 'cam' ? 'camera' : 'microphone';
      return html`<span className=${'st-dev ' + (isOn ? 'yes' : 'no')}><${Icon} name=${icon} cls="sm" /> ${isOn ? 'On' : locked ? 'Off 🔒' : 'Off'}
        <button className=${'btn small st-ctl ' + (isOn ? 'subtle' : 'secondary')} type="button"
          title=${isOn ? 'Turn off ' + s.name + "'s " + what + ' (they cannot turn it on until you allow it)' : 'Allow and ask ' + s.name + ' to turn the ' + what + ' on'}
          aria-label=${(isOn ? 'Turn off ' : 'Turn on ') + s.name + "'s " + what}
          onClick=${function () { control(s, kind, !isOn); }}>${isOn ? 'Turn off' : 'Turn on'}</button></span>`;
    }
    var ENG = { focused: 'Focused', distracted: 'Distracted', sleeping: 'Sleeping', absent: 'Face not seen', unknown: 'Unknown' };
    function engagementOf(s) {
      if (!s.online) return 'unknown';
      if (s.camera && s.camera !== 'active') return 'unknown';             // camera unavailable: never guessed
      return s.status === 'present' ? 'focused' : (s.status || 'unknown');
    }
    function attendanceOf(s) {
      var pct = Math.round(s.attendanceLivePct || 0);
      var label = pct >= 75 ? 'Present' : pct >= 25 ? 'Partial' : (s.online && s.camera && s.camera !== 'active' ? 'Unverified' : 'Absent');
      return { pct: pct, label: label };
    }
    function decide(s, approve) {
      p.socket.emit('cam_decide', { requestId: s.request.id, approve: approve }, function (r) {
        if (!r || !r.ok) { EW.toast('Not changed', (r && r.error) || 'Please try again.', null, 'alert'); return; }
        EW.toast(approve ? 'Request approved' : 'Request rejected', s.name);
        if (p.reload) p.reload();
      });
    }
    function requireCam(s) {
      p.socket.emit('cam_revoke', { userId: s.id }, function (r) {
        if (!r || !r.ok) { EW.toast('Not sent', (r && r.error) || 'Please try again.', null, 'alert'); return; }
        EW.toast(r.revoked ? 'Permission revoked' : 'Camera request sent', s.name + ' is asked to turn the camera on.');
        if (p.reload) p.reload();
      });
    }
    function permission(s) {
      if (!s.online) return '—';
      if (s.request) return html`<div className="perm">
          <span className="badge requested">${s.request.type === 'camera_off' ? 'Asks: camera off' : 'Asks: camera on'}</span>
          <div className="small muted">${timeOf(s.request.at)}${s.request.reason ? ' · “' + s.request.reason + '”' : ''}</div>
          <span className="row nowrap mt-xs"><button className="btn small" type="button" onClick=${function () { decide(s, true); }}>Approve</button>
          <button className="btn secondary small" type="button" onClick=${function () { decide(s, false); }}>Reject</button></span></div>`;
      if (s.grant) return html`<div className="perm"><span className="badge granted">Camera off allowed</span>
          <button className="btn link small" type="button" onClick=${function () { requireCam(s); }}>Revoke</button></div>`;
      return html`<span className="muted small">None</span>`;
    }
    var joined = p.rows.filter(function (s) { return s.online; }).length;
    var _f = useState('all'), show = _f[0], setShow = _f[1];
    var rows = p.rows.filter(function (s) { return show === 'all' || (show === 'in' ? s.online : !s.online); });
    function csv() {
      var head = ['No', 'Name', 'Roll no', 'In class', 'Joined at', 'Time seen on camera', 'Attendance so far %', 'Camera', 'Camera off (approved)', 'Camera unavailable', 'Disconnected', 'Microphone', 'Connection', 'Attention %', 'Engagement'];
      var lines = [head].concat(p.rows.map(function (s, i) {
        var pp = p.byUser[s.id] || {};
        return [i + 1, s.name, s.rollNo, s.online ? 'Yes' : 'No', s.joinedAt ? timeOf(s.joinedAt) : '', s.presentSeconds ? fmtDur(s.presentSeconds) : '',
                attendanceOf(s).pct, s.cameraLabel || '', fmtDur(s.approvedOffSeconds || 0), fmtDur(s.unavailableSeconds || 0), fmtDur(s.disconnectedSeconds || 0),
                s.online ? (pp.mic ? 'On' : 'Off') : '', s.online ? (p.relayed[s.id] ? 'Relay' : 'Direct') : '',
                s.online ? Math.round(s.attention) : '', ENG[engagementOf(s)]];
      })).map(function (r) { return r.map(function (v) { v = String(v); return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; }).join(','); }).join('\r\n');
      var a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob(['\ufeff' + lines], { type: 'text/csv' }));
      a.download = 'students-' + new Date().toISOString().slice(0, 16).replace(/[:T]/g, '-') + '.csv';
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(function () { URL.revokeObjectURL(a.href); }, 2000);
    }
    return html`<div className="st-wrap">
      <div className="st-top">
        <div className="st-count"><b>${joined}</b> of <b>${p.rows.length}</b> students have joined</div>
        <div className="row">
          <button className="btn secondary small" type="button" data-copy=${CFG.joinUrl}><${Icon} name="link" cls="sm" /> Copy invite link</button>
          <button className="btn subtle small" type="button" onClick=${csv} disabled=${!p.rows.length}><${Icon} name="download" cls="sm" /> Download list</button>
        </div>
      </div>
      <div className="st-seg mt-s" role="group" aria-label="Show">
        ${[['all', 'All'], ['in', 'In class'], ['out', 'Not here']].map(function (o) {
          return html`<button key=${o[0]} type="button" className=${show === o[0] ? 'on' : ''} aria-pressed=${show === o[0]} onClick=${function () { setShow(o[0]); }}>${o[1]}</button>`; })}
      </div>
      ${p.rows.length === 0 ? html`<p className="muted small mt-s">No students in this classroom yet. Add them on the classroom page with their roll numbers.</p>` : html`
      <div className="table-wrap mt-s"><table className="st-table">
        <thead><tr><th className="num">No.</th><th>Student</th><th>Student ID</th><th>Joined</th><th className="num" title="How long the camera has seen the student in this class">Time seen</th><th title="Verified present time ÷ class time so far (Present at 75% or more)">Attendance</th><th>Camera</th><th>Permission</th><th>Mic</th><th title="Direct = peer-to-peer video; Relay = carried by the EDUWatch server (strict networks)">Connection</th><th className="num">Attention</th><th>Engagement</th><th>Action</th></tr></thead>
        <tbody>${rows.map(function (s) {
          var pp = p.byUser[s.id] || {};
          var i = p.rows.indexOf(s) + 1;
          return html`<tr key=${s.id} className=${s.online ? '' : 'off'}>
            <td className="num">${i}</td>
            <td><span className="row nowrap"><${Avatar} name=${s.name} color=${s.color} size="sm" /> <strong>${s.name}</strong>${pp.hand ? html` <span title="Hand raised"><${Icon} name="hand" cls="sm" /></span>` : ''}</span></td>
            <td>${s.rollNo}</td>
            <td>${s.joinedAt ? timeOf(s.joinedAt) : '—'}</td>
            <td className="num">${s.presentSeconds ? fmtDur(s.presentSeconds) : '—'}</td>
            <td><span className=${'badge att-' + attendanceOf(s).label.toLowerCase()}>${attendanceOf(s).label}</span> <span className="small muted">${attendanceOf(s).pct}%</span></td>
            <td><div className=${'camstat cs-' + (s.camera || 'not_joined')}>${s.cameraLabel || '—'}</div>${s.online && device(s, pp, 'cam')}</td>
            <td>${permission(s)}</td>
            <td>${device(s, pp, 'mic')}</td>
            <td>${s.online ? (p.relayed[s.id] ? 'Relay' : 'Direct') : '—'}</td>
            <td className="num">${s.online && engagementOf(s) !== 'unknown' ? Math.round(s.attention) + '%' : '—'}</td>
            <td><span className=${'badge eng-' + engagementOf(s)}>${ENG[engagementOf(s)]}</span></td>
            <td>${s.online && s.camera && s.camera !== 'active' && !s.request && html`<button className="btn secondary small" type="button" title=${'Ask ' + s.name + ' to turn the camera on'} onClick=${function () { requireCam(s); }}>Request access</button>`}
              ${s.online && (s.status === 'distracted' || s.status === 'sleeping') && engagementOf(s) !== 'unknown' && html`<button className="btn subtle icon" type="button" title="Send a focus reminder" aria-label=${'Remind ' + s.name}
              onClick=${function () { p.socket.emit('nudge_student', { userId: s.id }, function () { EW.toast('Reminder sent', s.name); }); }}><${Icon} name="activity" cls="sm" /></button>`}</td>
          </tr>`; })}</tbody></table></div>`}
      <p className="muted small mt-s">The table updates by itself every few seconds. "Time seen" is how long the camera has seen each student's face; only that time counts as verified presence.</p>
    </div>`;
  }

  function alertsBlock(p) {
    return html`<div>
      <div className="card-head mt"><h3>Alerts</h3>${p.openAlerts > 0 && html`<button className="btn link small" type="button" onClick=${p.onAckAll}>Acknowledge all</button>`}</div>
        ${p.alerts.length === 0 ? html`<p className="muted small">No alerts yet.</p>` : html`<ul className="alerts-list">${p.alerts.map(function (a) {
          return html`<li key=${a.id} className=${a.severity + (a.acknowledged ? ' ack' : '')}>
            <div className="meta"><span>${timeOf(a.createdAt)}</span><span className=${'badge ' + a.severity}>${a.type.replace(/_/g, ' ')}</span></div>
            <div><strong>${a.studentName}</strong> <span className="muted small">${a.rollNo}</span></div><div>${a.message}</div>
            ${!a.acknowledged && html`<button className="btn link small" type="button" onClick=${function () { p.onAck(a.id); }}>Acknowledge</button>`}
          </li>`; })}</ul>`}
      </div>`;
  }

  function LiveCounts(p) {
    var l = p.live;
    var items = [['enrolled', 'Enrolled'], ['present', 'Present'], ['absent', 'Absent'], ['cameraUnavailable', 'Camera unavailable'],
                 ['approvedOff', 'Camera off (approved)'], ['sleeping', 'Sleeping'], ['distracted', 'Distracted'], ['pendingRequests', 'Camera requests']];
    return html`<div className="live-counts" role="list">
      ${items.map(function (it) { return html`<div role="listitem" key=${it[0]} className=${'lc lc-' + it[0] + (it[0] === 'pendingRequests' && l[it[0]] ? ' hot' : '')}><b>${l[it[0]]}</b><span>${it[1]}</span></div>`; })}
      <div role="listitem" className="lc lc-att"><b>${Math.round(l.averageAttendance)}%</b><span>Avg attendance</span></div>
    </div>`;
  }

  // How attendance is calculated (the same rules the server uses)
  function AttendanceMatrix() {
    var rows = [['Student present', 'Active', 'Yes', 'Counts as present time'],
                ['Student absent (face not seen)', 'Active', 'No', 'Counts as absent'],
                ['Approved camera off', 'Off (approved)', 'No', 'Kept apart; not verified presence'],
                ['Unexpected camera off', 'Disconnected', 'No', 'Flagged as camera unavailable'],
                ['Student sleeping', 'Active', 'Yes', 'Counts presence, records sleeping'],
                ['Student distracted', 'Active', 'Yes', 'Counts presence, records distraction'],
                ['Network disconnected', 'Disconnected', 'No', 'Disconnected time recorded']];
    return html`<details className="att-matrix mt">
      <summary>How attendance is calculated</summary>
      <p className="small">Attendance % = verified present time ÷ total class time × 100. <b>Present</b> at 75% or more, <b>Partial</b> from 25% to 75%, <b>Absent</b> below 25%. Only time with an active camera and the student's face seen is verified presence.</p>
      <div className="table-wrap"><table className="st-table"><thead><tr><th>Condition</th><th>Camera status</th><th>Verified presence</th><th>Attendance treatment</th></tr></thead>
        <tbody>${rows.map(function (r, i) { return html`<tr key=${i}><td>${r[0]}</td><td>${r[1]}</td><td>${r[2]}</td><td>${r[3]}</td></tr>`; })}</tbody></table></div>
      <h4 className="mt-s">Example</h4>
      <div className="calc-bar" aria-label="50 minutes verified present, 10 minutes camera unavailable, out of 60"><span className="cb-present"></span><span className="cb-unavail"></span></div>
      <div className="small muted">60-minute class: 50 min verified present + 10 min camera unavailable → 50 ÷ 60 × 100 = <b>83.33%</b> ≥ 75% → <b>Present</b></div>
    </details>`;
  }

  function MonitorPanel(p) {
    var views = html`<div className="st-seg" role="group" aria-label="Show students as">
        ${[['table', 'Table'], ['list', 'List']].map(function (o) {
          return html`<button key=${o[0]} type="button" className=${p.view === o[0] ? 'on' : ''} aria-pressed=${p.view === o[0]} onClick=${function () { p.setView(o[0]); }}>${o[1]}</button>`; })}
      </div>`;
    if (p.view === 'table') {
      return html`<div className="sbody">
        <div className="card-head"><h3>Students</h3>${views}</div>
        ${p.live && html`<${LiveCounts} live=${p.live} />`}
        <${StudentTable} rows=${p.rows} byUser=${p.byUser} relayed=${p.relayed} socket=${p.socket} reload=${p.reload} />
        <${AttendanceMatrix} />
        ${p.insights && html`<div className="mt"><${InsightsBlock} ...${p.insights} /></div>`}
        ${alertsBlock(p)}
      </div>`;
    }
    return html`<div className="sbody">
      ${p.insights && html`<${InsightsBlock} ...${p.insights} />`}
      <div className="card-head mt"><h3>Students</h3>${views}</div>
      <div className="mon-summary">
        <div><b>${p.counts.present}</b><span>Present</span></div>
        <div><b>${p.counts.distracted}</b><span>Distracted</span></div>
        <div><b>${p.counts.sleeping}</b><span>Sleeping</span></div>
        <div><b>${p.counts.absent}</b><span>Absent</span></div>
        <div><b>${p.rows.length}</b><span>Students</span></div>
        <div><b>${p.avg}%</b><span>Attention</span></div>
      </div>
      ${p.rows.length === 0 && html`<p className="muted small">No students in this classroom yet.</p>`}
      ${p.rows.map(function (s) {
        return html`<div className="mon-row" key=${s.id}>
          <${Avatar} name=${s.name} color=${s.color} size="sm" />
          <span className="grow"><strong className="small">${s.name}</strong> <span className="small muted">${s.rollNo}${s.verified ? ' · ✓ face' : ''}${s.objects && s.objects.length ? ' · ' + s.objects.join(', ') : ''}${s.highMovement ? ' · moving a lot' : ''}</span>
            <div className="bar"><span ref=${function (e) { if (e) e.style.width = (s.online ? s.attention : 0) + '%'; }}></span></div></span>
          ${s.online && (s.status === 'distracted' || s.status === 'sleeping') && html`<button className="btn subtle icon" type="button" title="Send a focus reminder" aria-label=${'Remind ' + s.name}
            onClick=${function () { p.socket.emit('nudge_student', { userId: s.id }, function () { EW.toast('Reminder sent', s.name); }); }}><${Icon} name="activity" cls="sm" /></button>`}
          <span className=${'badge ' + s.status}>${s.online ? LABEL[s.status] : 'Offline'}</span>
        </div>`; })}
      ${alertsBlock(p)}
    </div>`;
  }

  // ====================================================================
  // Classroom camera (room mode) — this device films a real classroom
  // ====================================================================
  function RoomCamera(props) {
    var socket = props.socket, J = props.joined;
    var _c = useState(null), counts = _c[0], setCounts = _c[1];
    var _st = useState(J.settings || {}), settings = _st[0], setSettings = _st[1];
    var _e = useState(''), err = _e[0], setErr = _e[1];
    var _end = useState(false), ended = _end[0], setEnded = _end[1];
    var _lvl = useState(null), level = _lvl[0], setLevel = _lvl[1];
    var setRef = useRef(settings);
    setRef.current = settings;
    useEffect(function () {
      var dropped = false;
      socket.on('room_self', setCounts);
      socket.on('settings', setSettings);
      socket.on('meeting_ended', function () { setEnded(true); });
      socket.on('disconnect', function () { dropped = true; setErr('Connection lost. Reconnecting…'); });
      socket.on('connect', function () {
        setErr(''); dropped = false;
        socket.emit('join_meeting', { sessionId: CFG.sessionId, room: true }, function (r) { if (r && !r.ok && r.status === 'ended') setEnded(true); });
      });
      // frames: one JPEG per second (960 px wide), sent only after the previous one is accepted
      var video = document.createElement('video');
      video.muted = true; video.playsInline = true; video.srcObject = props.stream; video.play().catch(function () {});
      var canvas = document.createElement('canvas'), ctx = canvas.getContext('2d'), busy = false;
      var timer = setInterval(function () {
        if (busy || !socket.connected || video.readyState < 2 || setRef.current.monitoring === false) return;
        var w = Math.min(960, video.videoWidth || 960), hh = Math.round(w * (video.videoHeight || 540) / (video.videoWidth || 960));
        canvas.width = w; canvas.height = hh;
        ctx.drawImage(video, 0, 0, w, hh);
        busy = true;
        canvas.toBlob(function (blob) {
          if (!blob) { busy = false; return; }
          blob.arrayBuffer().then(function (buf) { socket.emit('room_frame', { image: buf }, function () { busy = false; }); setTimeout(function () { busy = false; }, 5000); });
        }, 'image/jpeg', 0.72);
      }, 1000 / Math.max(0.2, Number(J.fps) || 1));
      // room microphone: speech / noise / silence levels only
      var meter = null;
      if (props.stream && props.stream.getAudioTracks().length && window.EWAudio) {
        meter = new EWAudio.Meter(props.stream, { seconds: J.audioSeconds || CFG.audioSeconds, sensitivity: (J.settings || {}).audioSensitivity || 5,
          onReport: function (r) { if (setRef.current.audio !== false) socket.emit('audio_stats', r); },
          onLevel: function (db, kind) { setLevel({ db: db, kind: kind }); } });
        meter.start();
      }
      return function () {
        clearInterval(timer); video.srcObject = null; if (meter) meter.stop();
        ['room_self', 'settings', 'meeting_ended', 'disconnect', 'connect'].forEach(function (ev) { socket.off(ev); });
      };
    }, []);
    useEffect(function () { if (ended && props.stream) props.stream.getTracks().forEach(function (t) { t.stop(); }); }, [ended]);
    function leave() {
      socket.emit('leave_meeting');
      if (props.stream) props.stream.getTracks().forEach(function (t) { t.stop(); });
      window.location.href = CFG.urls.back;
    }
    var c = counts || { detected: 0, attentive: 0, distracted: 0, unknown: 0 };
    return html`<div className="room-page">
      <div className="row"><h1 className="grow">${icon('room')} Classroom camera · ${CFG.title}</h1>
        <button className="btn danger" type="button" onClick=${leave}>Stop camera</button></div>
      ${err && html`<div className="flash error" role="alert">${err}</div>`}
      ${ended && html`<div className="flash info" role="status">The meeting has ended. You can close this window.</div>`}
      ${settings.monitoring === false && html`<div className="flash info" role="status">Monitoring is paused by the instructor — frames are not analysed.</div>`}
      ${!J.yolo && html`<div className="flash info" role="status">YOLOv8 is not available on the server; people are counted from visible faces only.</div>`}
      <${Vid} stream=${props.stream} muted=${true} />
      <div className="card">
        <div className="mini-stats">
          <div><b>${c.detected}</b><span>Detected</span></div><div><b>${c.attentive}</b><span>Attentive</span></div>
          <div><b>${c.distracted}</b><span>Distracted</span></div><div><b>${c.unknown}</b><span>Unknown</span></div></div>
        <p className="small mt-s">${J.students} registered student(s) in this class can be recognised. The instructor sees the live view and every person's state.
          Room sound: ${level ? (level.kind === 'muted' ? 'muted' : level.kind + ' (' + Math.round(level.db) + ' dB)') : 'not measured'}.</p>
      </div>
    </div>`;
  }
  function icon(name) { return html`<${Icon} name=${name} />`; }

  function RoomPreview(p) {
    var ref = useRef(null);
    useEffect(function () {
      var f = p.frame, canvas = ref.current;
      if (!f || !canvas || !window.createImageBitmap) return;
      createImageBitmap(new Blob([f.img], { type: 'image/jpeg' })).then(function (bmp) {
        canvas.width = bmp.width; canvas.height = bmp.height;
        var ctx = canvas.getContext('2d');
        ctx.drawImage(bmp, 0, 0);
        var sx = bmp.width / (f.w || bmp.width), sy = bmp.height / (f.h || bmp.height);
        (f.boxes || []).forEach(function (b) {
          var col = ROOM_COLOR[b.state] || '#fff';
          ctx.strokeStyle = col; ctx.lineWidth = Math.max(2, bmp.width / 320);
          ctx.strokeRect(b.box[0] * sx, b.box[1] * sy, b.box[2] * sx, b.box[3] * sy);
          var label = '#' + b.track + (b.name ? ' ' + b.name : '') + ' · ' + (ROOM_LABEL[b.state] || b.state);
          ctx.font = '600 ' + Math.max(14, Math.round(bmp.width / 38)) + 'px system-ui, sans-serif';
          var tw = ctx.measureText(label).width + 8;
          var lh = Math.max(18, Math.round(bmp.width / 30));
          ctx.fillStyle = col; ctx.fillRect(b.box[0] * sx, Math.max(0, b.box[1] * sy - lh), tw, lh);
          ctx.fillStyle = '#111'; ctx.fillText(label, b.box[0] * sx + 4, Math.max(lh - 5, b.box[1] * sy - 5));
        });
        bmp.close && bmp.close();
      }).catch(function () {});
    }, [p.frame]);
    return html`<div className="room-view"><canvas ref=${ref} aria-label="Live classroom camera view with detected people"></canvas></div>`;
  }

  function Sparkline(p) {
    var vals = p.values || [];
    return html`<div className="spark" aria-label="Class attention trend">${vals.map(function (v, i) {
      return html`<i key=${i} title=${v + '%'} ref=${function (e) { if (e) e.style.height = Math.max(4, v) + '%'; }}></i>`; })}</div>`;
  }

  function InsightsBlock(p) {
    var a = p.activity, split = p.split || {};
    var speaking = Object.keys(p.audio || {}).map(function (k) { return p.audio[k]; })
      .filter(function (x) { return Date.now() - x.at < 9000; })
      .sort(function (x, y) { return (y.speech || 0) - (x.speech || 0); });
    return html`<div>
      <h3>Live activity <span className="muted small">(students + classroom camera)</span></h3>
      <div className="mini-stats">
        <div><b>${a.detected}</b><span>Detected</span></div><div><b>${a.attentive}</b><span>Attentive</span></div>
        <div><b>${a.distracted}</b><span>Distracted</span></div><div><b>${a.unknown}</b><span>Unclassified</span></div></div>
      <p className="small muted mt-s">Detection confidence ${a.confidence !== null ? Math.round(a.confidence * 100) + '%' : '—'}
        · a state needs most of a 3-s window and two windows in a row.</p>
      ${p.trend.length > 1 && html`<${Sparkline} values=${p.trend} />`}
      ${p.room && html`<div className="mt">
        <h3>Classroom camera ${p.roomOnline ? '' : html`<span className="muted small">(offline)</span>`}</h3>
        ${p.roomFrame && html`<${RoomPreview} frame=${p.roomFrame} />`}
        ${p.room.tracks && p.room.tracks.length > 0 && html`<ul className="plain small mt-s">${p.room.tracks.map(function (t) {
          return html`<li key=${t.track} className="row"><span className=${'badge ' + (t.state === 'attentive' ? 'present' : t.state === 'distracted' ? 'distracted' : '')}>${ROOM_LABEL[t.state]}</span>
            #${t.track} ${t.name || 'Unrecognised person'} <span className="muted">${Math.round((t.confidence || 0) * 100)}%${t.phone ? ' · phone' : ''}${t.highMovement ? ' · moving a lot' : ''}</span></li>`; })}</ul>`}
      </div>`}
      <h3 className="mt">Speaking time</h3>
      ${split.teacherPct === null || split.teacherPct === undefined ? html`<p className="muted small">No speech measured yet.</p>` : html`<div>
        <div className="talk-split" aria-label=${'Teacher ' + split.teacherPct + '%, students ' + split.studentPct + '%'}>
          <span className="t" ref=${function (e) { if (e) e.style.width = split.teacherPct + '%'; }}></span>
          <span className="s" ref=${function (e) { if (e) e.style.width = split.studentPct + '%'; }}></span></div>
        <p className="small">Teacher ${split.teacherPct}% (${Math.round(split.teacherSeconds)} s) · Students ${split.studentPct}% (${Math.round(split.studentSeconds)} s)
          · Noise ${Math.round(split.noiseSeconds || 0)} s</p></div>`}
      ${speaking.length > 0 && html`<ul className="plain small">${speaking.slice(0, 8).map(function (x) {
        return html`<li key=${x.key} className="row"><span className="grow">${x.source === 'room' ? 'Classroom microphone' : x.name}${x.speaking ? ' · speaking' : ''}</span>
          <span className="meter grow"><i ref=${function (e) { if (e) e.style.width = Math.max(0, Math.min(100, ((x.level || -90) + 70) * 1.6)) + '%'; }}></i></span></li>`; })}</ul>`}
      ${p.audioEvents.length > 0 && html`<ul className="plain small mt-s">${p.audioEvents.map(function (ev, i) {
        return html`<li key=${i}>${ev.type === 'noise' ? '🔊 Loud sound on ' + (ev.source === 'room' ? 'the classroom microphone' : ev.name + "'s microphone") : '🤫 No speech for ' + ev.seconds + ' s'} <span className="muted">${ev.time}</span></li>`; })}</ul>`}
    </div>`;
  }

  // ====================================================================
  // Meeting
  // ====================================================================
  function Meeting(props) {
    var socket = props.socket, J = props.joined, hub = props.hub;
    hub.setQuality((J.media || {}).quality);
    var _p = useState(J.participants), participants = _p[0], setParticipants = _p[1];
    var _m = useState({}), media = _m[0], setMedia = _m[1];
    var _cam = useState(props.prefs.cam), camOn = _cam[0], setCamOn = _cam[1];
    var _mic = useState(props.prefs.mic), micOn = _mic[0], setMicOn = _mic[1];
    var _sh = useState(false), sharing = _sh[0], setSharing = _sh[1];
    var _hand = useState(false), hand = _hand[0], setHand = _hand[1];
    var _panel = useState(CFG.owner ? 'monitor' : null), panel = _panel[0], setPanel = _panel[1];
    var _mv = useState('table'), monView = _mv[0], setMonView = _mv[1];
    var _chat = useState(J.chat || []), chat = _chat[0], setChat = _chat[1];
    var _unread = useState(0), unread = _unread[0], setUnread = _unread[1];
    var _rx = useState(false), rxOpen = _rx[0], setRxOpen = _rx[1];
    var _fl = useState([]), floaters = _fl[0], setFloaters = _fl[1];
    var _err = useState(''), err = _err[0], setErr = _err[1];
    var _note = useState(null), notice = _note[0], setNotice = _note[1];
    var _mon = useState({}), mon = _mon[0], setMon = _mon[1];
    var _dash = useState(null), dash = _dash[0], setDash = _dash[1];
    var _alerts = useState([]), alerts = _alerts[0], setAlerts = _alerts[1];
    var _t = useState(0), elapsed = _t[0], setElapsed = _t[1];
    var _ended = useState(false), ended = _ended[0], setEnded = _ended[1];
    var _set = useState(J.settings || { allowShare: true, allowDraw: false, nudges: true }), settings = _set[0], setSettings = _set[1];
    var _scr = useState(J.screen || null), screen = _scr[0], setScreen = _scr[1];
    var _board = useState(J.board || { on: false, ops: [] }), board = _board[0], setBoard = _board[1];
    var _live = useState({}), liveOps = _live[0], setLiveOps = _live[1];
    var _polls = useState(J.polls || []), polls = _polls[0], setPolls = _polls[1];
    var _nudge = useState(null), nudge = _nudge[0], setNudge = _nudge[1];
    var _locks = useState((J && J.locks) || { mic: false, cam: false }), locks = _locks[0], setLocks = _locks[1];   // turned off by the teacher
    var _cami = useState((J && J.camera) || null), camInfo = _cami[0], setCamInfo = _cami[1];      // student: my camera status + permission
    var _camq = useState(null), camAskForm = _camq[0], setCamAskForm = _camq[1];                  // student: 'camera_off' | 'camera_on' form open
    var dashLoadRef = useRef(null);
    var _ask = useState(null), ask = _ask[0], setAsk = _ask[1];                    // the teacher asks me to turn something on
    var deviceRef = useRef(null);
    var _rc = useState(0), relayCount = _rc[0], setRelayCount = _rc[1];
    var _rec = useState({ status: 'idle', elapsed: 0 }), rec = _rec[0], setRec = _rec[1];
    var _orec = useState({}), otherRecs = _orec[0], setOtherRecs = _orec[1];   // recordingId -> { byName, byRole, status } (other people)
    var _room = useState(null), room = _room[0], setRoom = _room[1];
    var _rf = useState(null), roomFrame = _rf[0], setRoomFrame = _rf[1];
    var _ro = useState(false), roomOnline = _ro[0], setRoomOnline = _ro[1];
    var _al = useState({}), audioLive = _al[0], setAudioLive = _al[1];
    var _split = useState(null), split = _split[0], setSplit = _split[1];
    var _aev = useState([]), audioEvents = _aev[0], setAudioEvents = _aev[1];
    var _tr = useState([]), trend = _tr[0], setTrend = _tr[1];
    var backend = useRef(null);
    var recorder = useRef(null);
    var settingsRef = useRef(settings);
    settingsRef.current = settings;
    var panelRef = useRef(panel);
    panelRef.current = panel;

    useEffect(function () {
      hub.setLocal(props.stream);
      hub.setState(props.prefs.cam, props.prefs.mic);
      var dropped = false;          // set while the connection is lost, so the rejoin can say "Reconnected"
      var onMedia = function (m, n) { setMedia(m); if (n !== undefined) setRelayCount(n); };
      var b = CFG.mode === 'livekit' ? LiveKitBackend(socket, onMedia, setErr)
        : P2PBackend(socket, hub, Object.assign({}, J.media || {}, { peerVideo: (J.settings || {}).peerVideo !== false }), onMedia, setErr);
      backend.current = b;
      if (b.name === 'p2p') hub.startAudio();
      b.connect(props.stream, J.participants).catch(function (e) { if (window.console) console.warn('media connect failed', e); setErr('Video could not connect. Chat still works; try reloading the page.'); });
      if (props.stream) {
        props.stream.getVideoTracks().forEach(function (t) { t.enabled = props.prefs.cam; });
        props.stream.getAudioTracks().forEach(function (t) { t.enabled = props.prefs.mic; });
      }
      function upsert(p) { setParticipants(function (list) { return list.filter(function (x) { return x.sid !== p.sid; }).concat([p]); }); }
      socket.on('participant_joined', function (p) { upsert(p); b.peerJoined(p); });
      socket.on('participant_updated', upsert);
      socket.on('participant_left', function (p) {
        setParticipants(function (list) { return list.filter(function (x) { return x.sid !== p.sid; }); }); b.peerLeft(p);
        if (CFG.owner && p.role === 'student' && p.name && !p.replaced) {
          EW.toast(p.dropped ? 'Student disconnected.' : 'Student left', p.dropped ? p.name + ' lost connection. They are not marked as leaving unless they stay away.' : p.name + ' left the class.');
        }
      });
      socket.on('webrtc_signal', function (msg) { b.onSignal(msg); });
      socket.on('meeting_chat', function (m) {
        setChat(function (c) { return c.concat([m]).slice(-300); });
        if (panelRef.current !== 'chat' && m.userId !== CFG.userId) setUnread(function (n) { return n + 1; });
      });
      socket.on('reaction', function (r) {
        var id = Math.random().toString(36).slice(2);
        setFloaters(function (f) { return f.concat([{ id: id, emoji: r.emoji, name: r.name, left: 10 + Math.random() * 70 }]); });
        setTimeout(function () { setFloaters(function (f) { return f.filter(function (x) { return x.id !== id; }); }); }, 3300);
      });
      socket.on('mute_request', function (m) {
        if (props.stream) props.stream.getAudioTracks().forEach(function (t) { t.enabled = false; });
        b.setTrackEnabled('audio', false); hub.setState(camRef.current, false);
        setMicOn(false); socket.emit('media_state', { mic: false });
        EW.toast('Microphone is muted.', m.by + ' muted everyone.');
      });
      socket.on('media_control', function (m) {
        var kind = m.kind === 'cam' ? 'video' : 'audio', what = m.kind === 'cam' ? 'camera' : 'microphone';
        if (!m.on) {
          setLocks(function (l) { var n = Object.assign({}, l); n[m.kind] = true; return n; });
          setAsk(function (a) { return a && a.kind === m.kind ? null : a; });
          if (deviceRef.current) deviceRef.current(kind, false);
          if (!m.again) EW.toast(what.charAt(0).toUpperCase() + what.slice(1) + ' turned off', (m.by || 'Your teacher') + ' turned off your ' + what + '. You can turn it on again when they allow it.', null, 'alert');
        } else {
          setLocks(function (l) { var n = Object.assign({}, l); n[m.kind] = false; return n; });
          var isOn = m.kind === 'cam' ? camRef.current : micRef.current;
          if (!isOn) setAsk({ kind: m.kind, by: m.by });
        }
      });
      socket.on('notice', setNotice);
      // ---- camera permissions (v7)
      socket.on('camera_self', setCamInfo);
      socket.on('camera_decision', function (d) {
        if (d.type === 'camera_off') {
          if (d.approved) { if (deviceRef.current) deviceRef.current('video', false); EW.toast('Camera-off permission approved', 'Your teacher allowed you to turn your camera off. This time is not counted as verified presence.'); }
          else EW.toast('Camera-off request rejected', 'Please keep your camera on.', null, 'alert');
        } else if (d.approved) EW.toast('Camera access approved', 'Tap Turn on to start your camera again.');
        else EW.toast('Camera access request rejected', 'Your teacher keeps your camera off for now.', null, 'alert');
      });
      socket.on('camera_required', function (m) {
        setAsk({ kind: 'cam', by: 'Your teacher', required: true, message: m.message });
        EW.toast('Teacher requires camera activation', m.message || 'Please turn your camera on.', null, 'alert');
      });
      socket.on('camera_request', function (r) {
        EW.toast('Camera request', r.name + (r.type === 'camera_off' ? ' asks to turn the camera off' : ' asks to turn the camera back on') + (r.reason ? ': “' + r.reason + '”' : '.'), null, 'alert');
        if (dashLoadRef.current) dashLoadRef.current();
      });
      socket.on('camera_update', function (u) {
        var bad = ['disconnected', 'denied', 'reconnect_required'];
        if (bad.indexOf(u.status) >= 0 && bad.indexOf(u.previous) < 0) EW.toast('Student camera disconnected', u.name + ': ' + u.label + '. Monitoring is unavailable for this student.', null, 'alert');
        else if (u.status === 'active' && bad.indexOf(u.previous) >= 0) EW.toast('Student reconnected', u.name + "'s camera is active again.");
        if (dashLoadRef.current) dashLoadRef.current();
      });
      socket.on('status', function (st) { setMon(function (x) { var n = Object.assign({}, x); n[st.studentId] = st; return n; }); });
      socket.on('alert', function (a) {
        if (!a) return;
        setAlerts(function (l) { return [a].concat(l.filter(function (x) { return x.id !== a.id; })).slice(0, 100); });
        if (a.severity === 'high') EW.toast(a.studentName + ' — ' + a.type.replace(/_/g, ' '), a.message, null, 'alert');
      });
      socket.on('settings', setSettings);
      socket.on('screen_state', function (s) {
        if (s.on) setScreen(s);
        else { setScreen(function (cur) { return cur && cur.sid === s.sid ? null : cur; }); hub.clearScreen(); }
      });
      socket.on('screen_stop_request', function (m) {
        b.shareScreen(false); setSharing(false);
        EW.toast('Presenting stopped', m.by ? m.by + ' took over or stopped your presentation.' : '');
      });
      socket.on('wb_state', function (s) { setBoard({ on: s.on, ops: s.ops || [] }); setLiveOps({}); });
      socket.on('wb_op', function (m) {
        var op = m.op;
        setLiveOps(function (l) { if (!l[op.id]) return l; var n = Object.assign({}, l); delete n[op.id]; return n; });
        setBoard(function (bd) {
          if (op.t === 'clear') return { on: bd.on, ops: [] };
          if (op.t === 'remove') return { on: bd.on, ops: bd.ops.filter(function (o) { return (op.ids || []).indexOf(o.id) < 0; }) };
          return { on: bd.on, ops: bd.ops.concat([op]) };
        });
      });
      socket.on('wb_live', function (m) { setLiveOps(function (l) { var n = Object.assign({}, l); n[m.op.id] = m.op; return n; }); });
      socket.on('poll', function (poll) {
        setPolls(function (ps) { return ps.concat([poll]); });
        if (IS_STUDENT) { setPanel('polls'); beep(); }
      });
      socket.on('poll_results', function (poll) { setPolls(function (ps) { return ps.map(function (x) { return x.id === poll.id ? Object.assign({}, x, poll, { myVote: x.myVote }) : x; }); }); });
      socket.on('poll_closed', function (poll) { setPolls(function (ps) { return ps.map(function (x) { return x.id === poll.id ? Object.assign({}, poll, { myVote: x.myVote }) : x; }); }); });
      socket.on('nudge', function (n) { setNudge(n); beep(); });
      socket.on('recording_state', function (r) {
        var active = r.status === 'recording' || r.status === 'paused';
        if (r.by && r.by !== CFG.userId) {                                   // someone else is recording: show who
          setOtherRecs(function (o) { var n = Object.assign({}, o); if (active) n[r.recordingId] = { byName: r.byName, byRole: r.byRole, status: r.status }; else delete n[r.recordingId]; return n; });
          return;
        }
        if (recorder.current && recorder.current.id === r.recordingId) return;   // our own recorder drives the UI
        setRec({ status: active ? r.status : 'idle', elapsed: 0, remote: true });  // my recording from another window
      });
      socket.on('recording_stop_request', function (m) {
        if (CFG.owner || !recorder.current) return;
        recorder.current.stop();
        EW.toast('Recording stopped', (m.by || 'Your teacher') + ' turned off student recording. What you recorded so far is saved.', null, 'alert');
      });
      socket.on('room_status', function (r) { setRoom(r); setRoomOnline(true); });
      socket.on('room_preview', function (f) { setRoomFrame(f); setRoomOnline(true); });
      socket.on('room_device', function (r) { setRoomOnline(r.online); });
      socket.on('audio_live', function (a) {
        var key = a.source === 'room' ? 'room' : String(a.userId);
        setAudioLive(function (m) { var n = Object.assign({}, m); n[key] = Object.assign({ key: key, at: Date.now() }, a); return n; });
        setSplit(a.split);
      });
      socket.on('audio_event', function (ev) {
        setAudioEvents(function (l) { return [Object.assign({ time: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) }, ev)].concat(l).slice(0, 5); });
      });
      socket.on('meeting_ended', function () { setEnded(true); });
      socket.on('replaced', function () { setErr('You joined this meeting from another tab or device. This window is disconnected.'); b.leave(); });
      socket.on('disconnect', function () { dropped = true; setErr('Connection lost. Reconnecting…'); });
      socket.on('connect', function () {
        setErr('');
        socket.emit('join_meeting', { sessionId: CFG.sessionId, cam: camRef.current, mic: micRef.current }, function (res) {
          if (res && res.ok) {
            if (dropped) EW.toast('Reconnected', 'You are back in the classroom.');
            dropped = false;
            setParticipants(res.participants);
            res.participants.forEach(function (p) { b.peerJoined(p); });
            setSettings(res.settings); setScreen(res.screen); setBoard(res.board); setPolls(res.polls);
          } else if (res && res.status === 'ended') setEnded(true);
        });
      });
      var onScreenEnd = function () { setSharing(false); b.shareScreen(false); };
      window.addEventListener('ew:screen-ended', onScreenEnd);
      var resume = function () { b.resumeAudio(); hub.resume(); };
      document.addEventListener('click', resume);
      return function () {
        ['participant_joined', 'participant_updated', 'participant_left', 'webrtc_signal', 'meeting_chat', 'reaction', 'mute_request', 'media_control', 'notice',
          'status', 'alert', 'settings', 'screen_state', 'screen_stop_request', 'wb_state', 'wb_op', 'wb_live', 'poll', 'poll_results',
          'poll_closed', 'nudge', 'meeting_ended', 'replaced', 'disconnect', 'connect', 'recording_state', 'recording_stop_request', 'room_status', 'room_preview',
          'room_device', 'audio_live', 'audio_event'].forEach(function (ev) { socket.off(ev); });
        if (recorder.current && recorder.current.status !== 'idle') recorder.current.stop();
        window.removeEventListener('ew:screen-ended', onScreenEnd);
        document.removeEventListener('click', resume);
        b.leave(); hub.close();
      };
    }, []);
    var camRef = useRef(camOn), micRef = useRef(micOn);
    camRef.current = camOn; micRef.current = micOn;

    // frames for monitoring (students)
    useEffect(function () {
      if (!IS_STUDENT || !props.stream || !props.stream.getVideoTracks().length) return undefined;
      var video = document.createElement('video');
      video.muted = true; video.playsInline = true; video.srcObject = props.stream; video.play().catch(function () {});
      // Small 320×240 frames for face analysis; every 2 s one sharp 640×480 frame so YOLOv8 can see small things like phones.
      var small = document.createElement('canvas'); small.width = 320; small.height = 240;
      var big = document.createElement('canvas'); big.width = 640; big.height = 480;
      var sending = false, n = 0, sharpEvery = Math.max(1, Math.round(CFG.fps * 2));
      var timer = setInterval(function () {
        if (sending || !socket.connected || video.readyState < 2 || settingsRef.current.monitoring === false || !camRef.current) return;   // camera off: nothing to analyse
        sending = true;
        var sharp = n % sharpEvery === 0;
        n += 1;
        var canvas = sharp ? big : small;
        canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
        canvas.toBlob(function (blob) {
          if (!blob) { sending = false; return; }
          blob.arrayBuffer().then(function (buf) { socket.emit('frame', { image: buf, sharp: sharp }); sending = false; });
        }, 'image/jpeg', sharp ? 0.8 : 0.75);
      }, 1000 / CFG.fps);
      return function () { clearInterval(timer); video.srcObject = null; };
    }, []);

    useEffect(function () {
      if (!CFG.owner) return undefined;
      function load() { EW.api(CFG.urls.dashboard).then(function (r) { setDash(r); setAlerts(r.alerts); setElapsed(r.session.seconds); if (r.session.status === 'ended') setEnded(true); }).catch(function () {}); }
      dashLoadRef.current = load;
      load();
      var t = setInterval(load, 6000);
      return function () { clearInterval(t); };
    }, []);
    useEffect(function () { var t = setInterval(function () { setElapsed(function (s) { return s + 1; }); }, 1000); return function () { clearInterval(t); }; }, []);

    // instructor permissions: student camera / microphone turned off for everyone
    useEffect(function () {
      if (!IS_STUDENT) return;
      if (IS_STUDENT && locks.cam && camOn) setDevice('video', false);       // rejoined while the teacher keeps it off
      if (IS_STUDENT && locks.mic && micOn) setDevice('audio', false);
      if (settings.allowCam === false && camOn) { setDevice('video', false); EW.toast('Camera turned off', 'The instructor turned off student cameras.'); }
      if (settings.allowMic === false && micOn) { toggle('audio'); EW.toast('Microphone muted', 'The instructor turned off student microphones.'); }
    }, [settings.allowCam, settings.allowMic]);

    // camera availability: report track events and a heartbeat, so a stopped camera is never mistaken for an absent student
    useEffect(function () {
      if (!IS_STUDENT) return undefined;
      var denied = false, track = props.stream && props.stream.getVideoTracks()[0];
      function state() { return !track ? 'none' : track.readyState === 'ended' ? 'ended' : track.muted ? 'muted' : 'live'; }
      function report() { if (socket.connected) socket.emit('cam_report', { track: state(), denied: denied }); }
      var evs = ['ended', 'mute', 'unmute'];
      if (track) evs.forEach(function (e) { track.addEventListener(e, report); });
      var perm = null;
      if (navigator.permissions && navigator.permissions.query) {
        navigator.permissions.query({ name: 'camera' }).then(function (st) {
          perm = st; denied = st.state === 'denied'; report();
          st.onchange = function () { denied = st.state === 'denied'; report(); };
        }).catch(function () {});
      }
      report();
      var t = setInterval(report, 5000);
      return function () { clearInterval(t); if (track) evs.forEach(function (e) { track.removeEventListener(e, report); }); if (perm) perm.onchange = null; };
    }, [props.stream]);

    // audio analysis on this device (levels only; teacher / student switches from the Control center)
    var audioOn = settings.audio !== false && (IS_STUDENT ? settings.audioStudent !== false : settings.audioTeacher !== false);
    var meterRef = useRef(null);
    useEffect(function () {
      if (!audioOn || !props.stream || !props.stream.getAudioTracks().length || !window.EWAudio) return undefined;
      var m = new EWAudio.Meter(props.stream, { seconds: CFG.audioSeconds, sensitivity: settings.audioSensitivity || 5,
        onReport: function (r) { socket.emit('audio_stats', r); } });
      m.setMuted(!micRef.current);
      if (!m.start()) return undefined;
      meterRef.current = m;
      return function () { m.stop(); meterRef.current = null; };
    }, [audioOn, settings.audioSensitivity]);
    useEffect(function () { if (meterRef.current) meterRef.current.setMuted(!micOn); }, [micOn]);

    // students see each other: follow the teacher's meeting option live
    useEffect(function () {
      if (backend.current && backend.current.setPeerVideo) backend.current.setPeerVideo(settings.peerVideo !== false);
    }, [settings.peerVideo]);

    // is the class being recorded? (everyone sees the indicator)
    useEffect(function () {
      if (!CFG.urls.recCurrent) return;
      EW.api(CFG.urls.recCurrent).then(function (r) {
        if (r.recording) setRec({ status: r.recording.status, elapsed: 0, remote: true });
        var o = {}; (r.others || []).forEach(function (x) { o[x.id] = { byName: x.byName, byRole: x.byRole, status: x.status }; });
        setOtherRecs(o);
      }).catch(function () {});
    }, []);

    // class attention trend for the monitor (one point every 20 s)
    var avgRef = useRef(null);
    useEffect(function () {
      if (!CFG.owner) return undefined;
      var t = setInterval(function () { if (avgRef.current !== null) setTrend(function (l) { return l.concat([avgRef.current]).slice(-24); }); }, 20000);
      return function () { clearInterval(t); };
    }, []);
    useEffect(function () {
      if (!ended) return undefined;
      if (backend.current) backend.current.leave();
      if (props.stream) props.stream.getTracks().forEach(function (t) { t.stop(); });
      var t = setTimeout(function () { window.location.href = CFG.owner ? CFG.urls.end.replace(/\/api\/meetings\/(\d+)\/end$/, '/insights/$1') : CFG.urls.back; }, 2500);
      return function () { clearTimeout(t); };
    }, [ended]);

    // actions
    function toggle(kind) {
      if (kind === 'video' && IS_STUDENT && settings.monitoring !== false) {
        if (camOn && !(camInfo && camInfo.grant)) { setCamAskForm('camera_off'); return; }      // turning off needs the teacher's approval
        if (!camOn && locks.cam) { setCamAskForm('camera_on'); return; }                           // the teacher turned it off: ask to have it back
      }
      setDevice(kind, kind === 'video' ? !camOn : !micOn);
    }
    function sendCamRequest(kind, reason) {
      socket.emit('cam_request', { type: kind, reason: reason }, function (r) {
        if (!r || !r.ok) { EW.toast('Request not sent', (r && r.error) || 'Please try again.', null, 'alert'); return; }
        setCamAskForm(null);
        EW.toast('Camera access request submitted', 'Your teacher will approve or reject it. ' + (kind === 'camera_off' ? 'Keep your camera on until then.' : ''));
      });
    }
    function cameraBack() {
      var t = props.stream && props.stream.getVideoTracks()[0];
      if (!t || t.readyState === 'ended') { window.location.reload(); return; }      // the camera was lost: rejoin to get it again
      setDevice('video', true);
    }
    function setDevice(kind, on) {
      var cam = kind === 'video' ? on : camRef.current, mic = kind === 'video' ? micRef.current : on;
      if (props.stream) (kind === 'video' ? props.stream.getVideoTracks() : props.stream.getAudioTracks()).forEach(function (t) { t.enabled = on; });
      backend.current.setTrackEnabled(kind, on);
      (kind === 'video' ? setCamOn : setMicOn)(on);
      hub.setState(cam, mic);
      socket.emit('media_state', kind === 'video' ? { cam: on } : { mic: on });
    }
    deviceRef.current = setDevice;
    function share() {
      var on = !sharing;
      backend.current.shareScreen(on).then(function () { setSharing(on); })
        .catch(function (e) { if (e && e.name !== 'NotAllowedError' && e.name !== 'AbortError') EW.toast('Cannot share', 'Screen sharing could not start. Please try again.', null, 'alert'); });
    }
    function raise() { var up = !hand; setHand(up); socket.emit('raise_hand', { up: up }); }
    function audioStreams() {
      var list = [];
      if (props.stream) list.push(props.stream);
      Object.keys(media).forEach(function (u) { var m = media[u]; if (!m.local && m.camStream) list.push(m.camStream); });
      document.querySelectorAll('.meeting video').forEach(function (v) { if (v.srcObject && !v.muted) list.push(v.srcObject); });
      var relayAudio = hub.relayAudioStream && hub.relayAudioStream();
      if (relayAudio) list.push(relayAudio);
      return list;
    }
    function startRecording() {
      if (!window.EWRecorder || !EWRecorder.supported()) { EW.toast('Recording not available', 'This browser cannot record. Use Chrome, Edge or Firefox on a computer.', null, 'alert'); return; }
      var r = recorder.current = new EWRecorder({
        stage: function () { return document.querySelector('.meeting .stage'); },
        audioStreams: audioStreams,
        startUrl: CFG.urls.recStart,
        chunkUrl: function (id) { return '/api/recordings/' + id + '/chunk'; },
        stateUrl: function (id) { return '/api/recordings/' + id + '/state'; },
        onState: function (status, secs, id) {
          setRec({ status: status === 'completed' || status === 'failed' ? 'idle' : status, elapsed: secs || 0 });
          if (status === 'completed') EW.toast('Recording saved', CFG.owner ? 'Find it under Recordings.' : 'Find it under Recordings (only you and your teacher can see it).', '/recordings/' + id);
        },
        onError: function (msg) { EW.toast('Recording problem', msg, null, 'alert'); },
      });
      r.start().catch(function (e) { recorder.current = null; if (window.console) console.warn('recording failed', e); EW.toast('Cannot record', 'Recording could not start in this browser. Try Chrome or Edge.', null, 'alert'); });
    }
    function pauseRecording() { var r = recorder.current; if (!r) return; if (r.status === 'paused') r.resume(); else r.pause(); }
    function stopRecording() { if (recorder.current) recorder.current.stop(); }
    function react(emoji) { setRxOpen(false); socket.emit('reaction', { emoji: emoji }); }
    function openPanel(name) { setPanel(panel === name ? null : name); if (name === 'chat') setUnread(0); }
    function toggleBoard() { socket.emit('wb_open', { on: !board.on }); }
    function commitOp(op) {
      setBoard(function (bd) { return { on: bd.on, ops: bd.ops.concat([Object.assign({ by: CFG.userId }, op)]) }; });
      socket.emit('wb_op', { op: op }, function (r) { if (!r || !r.ok) EW.toast('Not drawn', (r && r.error) || 'You cannot draw right now.', null, 'alert'); });
    }
    function removeOps(ids) {
      setBoard(function (bd) { return { on: bd.on, ops: bd.ops.filter(function (o) { return ids.indexOf(o.id) < 0 || (!CFG.owner && o.by !== CFG.userId); }) }; });
      socket.emit('wb_op', { op: { id: uid(), t: 'remove', ids: ids } });
    }
    function undo() {
      var mine = board.ops.filter(function (o) { return o.by === CFG.userId; });
      if (mine.length) removeOps([mine[mine.length - 1].id]);
    }
    function clearBoard() {
      if (!window.confirm('Clear the whole whiteboard for everyone?')) return;
      setBoard({ on: board.on, ops: [] });
      socket.emit('wb_op', { op: { id: uid(), t: 'clear' } });
    }
    function leave() {
      socket.emit('leave_meeting');
      if (backend.current) backend.current.leave();
      if (props.stream) props.stream.getTracks().forEach(function (t) { t.stop(); });
      window.location.href = CFG.urls.back;
    }
    function endForAll() {
      if (!window.confirm('End the meeting for everyone? Attendance will be finalised.')) return;
      EW.api(CFG.urls.end, { method: 'POST' }).then(function (r) { window.location.href = r.report; }).catch(function (e) { setErr(e.message); });
    }
    function ack(id) { EW.api(CFG.urls.ackBase + id + '/ack', { method: 'POST' }).then(function () { setAlerts(function (l) { return l.map(function (a) { return a.id === id ? Object.assign({}, a, { acknowledged: true }) : a; }); }); }); }
    function ackAll() { EW.api(CFG.urls.ackAll, { method: 'POST' }).then(function () { setAlerts(function (l) { return l.map(function (a) { return Object.assign({}, a, { acknowledged: true }); }); }); }); }

    // derived
    var byUser = {};
    participants.forEach(function (p) { if (!byUser[p.userId] || p.userId === CFG.userId) byUser[p.userId] = p; });
    var people = Object.keys(byUser).map(function (k) { return byUser[k]; });
    people.sort(function (a, b) { return (b.role === 'instructor') - (a.role === 'instructor') || (b.hand - a.hand) || a.name.localeCompare(b.name); });
    var myMedia = Object.assign({ local: true, camStream: props.stream }, media[CFG.userId] || {});
    if (!camOn) myMedia = Object.assign({}, myMedia, { cam: null, camStream: null });
    var relayed = {};
    Object.keys(media).forEach(function (u) { if (media[u].relay) relayed[u] = true; });
    var tiles = people.map(function (p) {
      return { key: 'p' + p.userId, p: p, media: p.userId === CFG.userId ? myMedia : (media[p.userId] || {}), mon: CFG.owner && p.role === 'student' ? mon[p.userId] : null };
    });
    if (CFG.owner && dash) {
      dash.students.forEach(function (s) {
        if (mon[s.id] || !s.online) return;
        tiles.forEach(function (t) { if (t.p.userId === s.id && !t.mon) t.mon = { status: s.status, attention: s.attention }; });
      });
    }
    var hands = people.filter(function (p) { return p.hand; }).length;
    var openPolls = polls.filter(function (p) { return p.open && (p.myVote === null || p.myVote === undefined); }).length;
    var monRows = useMemo(function () {
      if (!dash) return [];
      var order = { sleeping: 0, distracted: 1, absent: 2, present: 3 };
      return dash.students.map(function (s) {
        var live = mon[s.id], online = people.some(function (p) { return p.userId === s.id; });
        return Object.assign({}, s, { online: online, status: online ? (live ? live.status : s.status) : 'absent', attention: online ? (live ? live.attention : s.attention) : 0,
          verified: s.faceVerified || (live && live.verified), objects: live ? live.objects : [], highMovement: live && live.highMovement });
      }).sort(function (a, b) { return (b.online - a.online) || (order[a.status] - order[b.status]) || a.name.localeCompare(b.name); });
    }, [dash, mon, participants]);
    var counts = { present: 0, distracted: 0, sleeping: 0, absent: 0 }, attSum = 0, onl = 0;
    monRows.forEach(function (s) { counts[s.status] += 1; if (s.online) { attSum += s.attention; onl += 1; } });
    var openAlerts = alerts.filter(function (a) { return !a.acknowledged; }).length;
    avgRef.current = onl ? Math.round(attSum / onl) : null;
    var activity = { detected: 0, attentive: 0, distracted: 0, unknown: 0, confidence: null };
    var confs = [];
    monRows.forEach(function (s) {
      if (!s.online) return;
      var live = mon[s.id];
      if (!live || live.calibrated === false) { activity.unknown += 1; return; }
      if (live.faces > 0) activity.detected += 1;
      if (s.status === 'present') activity.attentive += 1;
      else if (s.status === 'distracted' || s.status === 'sleeping') activity.distracted += 1;
      if (typeof live.confidence === 'number') confs.push(live.confidence);
    });
    if (room && roomOnline) {
      activity.detected += room.detected; activity.attentive += room.attentive; activity.distracted += room.distracted; activity.unknown += room.unknown;
      if (room.detected) confs.push(room.confidence);
    }
    if (confs.length) activity.confidence = confs.reduce(function (x, y) { return x + y; }, 0) / confs.length;
    var insights = CFG.owner ? { activity: activity, trend: trend, room: room, roomFrame: roomOnline ? roomFrame : null, roomOnline: roomOnline,
      audio: audioLive, split: split, audioEvents: audioEvents } : null;
    var camAllowed = !IS_STUDENT || (settings.allowCam !== false && !locks.cam), micAllowed = !IS_STUDENT || (settings.allowMic !== false && !locks.mic);
    var canShare = !!(navigator.mediaDevices && navigator.mediaDevices.getDisplayMedia) && (CFG.owner || settings.allowShare);
    var canRecord = CFG.mode !== 'livekit' && !!CFG.urls.recStart && (CFG.owner || settings.allowRecord !== false || rec.status !== 'idle');
    var canDraw = CFG.owner || settings.allowDraw;

    // what fills the stage
    var lkScreenUser = CFG.mode === 'livekit' ? Object.keys(media).find(function (u) { return media[u].screen; }) : null;
    var spot = null;
    if (board.on) {
      spot = html`<${Board} ops=${board.ops} live=${liveOps} canDraw=${canDraw} socket=${socket} commit=${commitOp} remove=${removeOps} undo=${undo} clear=${clearBoard} />`;
    } else if (lkScreenUser) {
      var sp = byUser[lkScreenUser] || { name: 'Someone' };
      spot = html`<${ScreenStage} hub=${hub} track=${media[lkScreenUser].screen} name=${String(lkScreenUser) === String(CFG.userId) ? 'You are' : sp.name + ' is'} canStop=${String(lkScreenUser) === String(CFG.userId)} onStop=${share} />`;
    } else if (screen && screen.on !== false && CFG.mode !== 'livekit') {
      var mine = screen.userId === CFG.userId;
      spot = html`<${ScreenStage} hub=${hub} name=${mine ? 'You are' : screen.name + ' is'} localStream=${mine ? hub.localScreen() : null} canStop=${mine || CFG.owner}
        onStop=${function () { if (screen.userId === CFG.userId) share(); else socket.emit('screen_stop'); }} />`;
    }
    var n = tiles.length;
    var galleryCls = 'gallery ' + (n > 12 ? 'many' : 'n' + n);
    var tileEls = tiles.map(function (t) { return html`<${Tile} key=${t.key} p=${t.p} media=${t.media} mon=${t.mon} hub=${hub} />`; });

    return html`
      <div className="meeting">
        <div className="mbar">
          <h1>${CFG.title}</h1>
          <span className="timer">${fmtDur(elapsed)}</span>
          <span className="badge live hide-sm"><span className="pulse"></span> Live</span>
          ${(rec.status === 'recording' || rec.status === 'paused' || rec.status === 'saving') && html`<span className=${'rec-pill' + (rec.status === 'paused' ? ' paused' : '')} role="status">
            <span className="rec-dot"></span>${rec.status === 'paused' ? 'Recording paused' : rec.status === 'saving' ? 'Saving recording…' : 'Recording'}${!rec.remote && rec.elapsed ? ' ' + fmtDur(rec.elapsed) : ''}</span>`}
          ${Object.keys(otherRecs).length > 0 && html`<span className="rec-pill other" role="status" title="Everyone in the meeting sees who is recording">
            <span className="rec-dot"></span>${Object.keys(otherRecs).map(function (k) { var x = otherRecs[k]; return x.byRole === 'instructor' ? 'Teacher' : x.byName; }).join(', ')} ${Object.keys(otherRecs).length > 1 ? 'are' : 'is'} recording</span>`}
          ${settings.monitoring === false && html`<span className="badge hide-sm">Monitoring paused</span>`}
          <span className="spacer"></span>
          <span className="small hide-sm">${people.length} in meeting · ${CFG.mode === 'livekit' ? 'HD video (LiveKit)' : relayCount ? 'Direct + EDUWatch relay' : 'Direct video'}</span>
          ${CFG.owner && html`<button className="btn secondary small" type="button" data-copy=${CFG.joinUrl} title="Copy invite link"><${Icon} name="link" cls="sm" /> <span className="hide-sm">Invite</span></button>`}
        </div>
        ${err ? html`<div className="banner" role="alert">${err}</div>` : ended ? html`<div className="banner info" role="status">${IS_STUDENT ? 'Classroom ended by instructor. Your attendance has been saved.' : 'The meeting has ended. Your attendance has been saved.'}</div>` : html`<div></div>`}
        <div className="body">
          <div className="stage">
            ${IS_STUDENT && html`<div className=${'mynotice' + (settings.monitoring !== false && notice ? ' on' : '')} role="status" aria-live="polite"><span className="d"></span>
              ${settings.monitoring === false ? 'Attendance check paused by the teacher' : notice ? 'Attendance check on' : 'Starting attendance check…'}
              ${camInfo && html`<span className=${'camstat cs-' + camInfo.status}> · ${camInfo.label}${camInfo.pending ? ' (request pending)' : ''}</span>`}</div>`}
            ${IS_STUDENT && camAskForm && html`<${CamRequestForm} kind=${camAskForm} onSend=${sendCamRequest} onCancel=${function () { setCamAskForm(null); }} />`}
            ${ask && html`<div className="nudge media-ask" role="alert">
              <span className="big" aria-hidden="true">${ask.kind === 'cam' ? '📷' : '🎤'}</span>
              <div className="grow"><strong>${ask.required ? (ask.message || 'Your teacher needs your camera on.') : (ask.by || 'Your teacher') + ' asks you to turn on your ' + (ask.kind === 'cam' ? 'camera' : 'microphone')}</strong>
                <div className="small">Nothing is switched on until you tap the button.</div></div>
              <button className="btn small" type="button" onClick=${function () { if (ask.kind === 'cam') cameraBack(); else setDevice('audio', true); setAsk(null); }}>${ask.kind === 'cam' && props.stream && props.stream.getVideoTracks()[0] && props.stream.getVideoTracks()[0].readyState === 'ended' ? 'Reconnect camera' : 'Turn on'}</button>
              <button className="btn subtle small" type="button" onClick=${function () { setAsk(null); }}>Not now</button></div>`}
            ${nudge && html`<div className="nudge" role="alert">
              <span className="big" aria-hidden="true">👀</span>
              <div className="grow"><strong>${nudge.manual ? (nudge.by || 'Your instructor') + ' sent you a reminder' : 'Still with us?'}</strong>
                <div className="small">Please keep your attention on the class.</div></div>
              <button className="btn small" type="button" onClick=${function () { setNudge(null); }}>I'm here</button></div>`}
            ${spot}
            ${spot ? html`<div className="filmstrip">${tileEls}</div>` : html`<div className=${galleryCls}>${tileEls}</div>`}
            <div className="floaters" aria-hidden="true">${floaters.map(function (f) {
              return html`<div className="floater" key=${f.id} ref=${function (e) { if (e) e.style.left = f.left + '%'; }}>${f.emoji}<small>${f.name}</small></div>`; })}</div>
          </div>
          ${panel && html`<aside className=${'side' + (panel === 'monitor' && monView === 'table' ? ' wide' : '')} aria-label=${panel}>
            <div className="shead"><h2>${{ chat: 'Meeting chat', people: 'People (' + people.length + ')', monitor: 'Class monitor', polls: 'Polls' }[panel]}</h2>
              <button className="btn subtle icon" type="button" aria-label="Close panel" onClick=${function () { setPanel(null); }}><${Icon} name="close" /></button></div>
            ${panel === 'chat' && html`<${ChatPanel} chat=${chat} socket=${socket} />`}
            ${panel === 'people' && html`<${PeoplePanel} people=${people} socket=${socket} settings=${settings} relayed=${relayed} />`}
            ${panel === 'polls' && html`<${PollsPanel} polls=${polls} socket=${socket}
              onCreated=${function (poll) { setPolls(function (ps) { return ps.some(function (x) { return x.id === poll.id; }) ? ps.map(function (x) { return x.id === poll.id ? poll : x; }) : ps.concat([poll]); }); }}
              onVoted=${function (id, i) { setPolls(function (ps) { return ps.map(function (x) { return x.id === id ? Object.assign({}, x, { myVote: i }) : x; }); }); }} />`}
            ${panel === 'monitor' && html`<${MonitorPanel} live=${dash && dash.live} reload=${function () { if (dashLoadRef.current) dashLoadRef.current(); }} view=${monView} setView=${setMonView} byUser=${byUser} relayed=${relayed} insights=${insights} rows=${monRows} counts=${counts} avg=${onl ? Math.round(attSum / onl) : 0} alerts=${alerts} openAlerts=${openAlerts} onAck=${ack} onAckAll=${ackAll} socket=${socket} />`}
          </aside>`}
        </div>
        <div className="controls">
          ${rxOpen && html`<div className="reactions-pop">${EMOJIS.map(function (e) { return html`<button key=${e} type="button" aria-label=${'React ' + e} onClick=${function () { react(e); }}>${e}</button>`; })}</div>`}
          <button className=${'cbtn ' + (micOn ? 'on' : 'off')} type="button" aria-pressed=${micOn} onClick=${function () { toggle('audio'); }} disabled=${!props.stream || !props.stream.getAudioTracks().length || (!micAllowed && !micOn)}
            title=${micAllowed ? '' : locks.mic ? 'Your teacher turned off your microphone' : 'The instructor turned off student microphones'}>
            <${Icon} name=${micOn ? 'mic' : 'mic-off'} cls="lg" /><span className="lbl">${micOn ? 'Mute' : 'Unmute'}</span></button>
          <button className=${'cbtn ' + (camOn ? 'on' : 'off')} type="button" aria-pressed=${camOn} onClick=${function () { toggle('video'); }} disabled=${!props.stream || !props.stream.getVideoTracks().length || (!camAllowed && !camOn && !(IS_STUDENT && locks.cam && settings.allowCam !== false))}
            title=${camAllowed ? '' : locks.cam ? 'Your teacher turned off your camera' : 'The instructor turned off student cameras'}>
            <${Icon} name=${camOn ? 'cam' : 'cam-off'} cls="lg" /><span className="lbl">Camera</span></button>
          ${canShare && html`<button className=${'cbtn' + (sharing ? ' on' : '')} type="button" aria-pressed=${sharing} onClick=${share}>
            <${Icon} name="share" cls="lg" /><span className="lbl">${sharing ? 'Stop share' : 'Share'}</span></button>`}
          ${canRecord && (rec.status === 'idle' || rec.remote) && html`<button className="cbtn" type="button" onClick=${startRecording} disabled=${rec.remote && rec.status !== 'idle'}
            title=${rec.remote && rec.status !== 'idle' ? 'Already recording from another window' : CFG.owner ? 'Record the class to the EDUWatch server' : 'Record the class for yourself (everyone sees that you are recording)'}>
            <${Icon} name="record" cls="lg" /><span className="lbl">Record</span></button>`}
          ${canRecord && !rec.remote && (rec.status === 'recording' || rec.status === 'paused') && html`<button className="cbtn on" type="button" onClick=${pauseRecording}>
            <${Icon} name=${rec.status === 'paused' ? 'record' : 'pause'} cls="lg" /><span className="lbl">${rec.status === 'paused' ? 'Resume' : 'Pause'}</span></button>`}
          ${canRecord && !rec.remote && (rec.status === 'recording' || rec.status === 'paused') && html`<button className="cbtn leave" type="button" onClick=${stopRecording}>
            <${Icon} name="stop" cls="lg" /><span className="lbl">Stop rec.</span></button>`}
          ${CFG.owner && html`<button className=${'cbtn' + (board.on ? ' on' : '')} type="button" aria-pressed=${board.on} onClick=${toggleBoard}>
            <${Icon} name="pen" cls="lg" /><span className="lbl">Whiteboard</span></button>`}
          <button className=${'cbtn' + (hand ? ' on' : '')} type="button" aria-pressed=${hand} onClick=${raise}><${Icon} name="hand" cls="lg" /><span className="lbl">${hand ? 'Lower' : 'Raise'}</span></button>
          <button className="cbtn" type="button" aria-expanded=${rxOpen} onClick=${function () { setRxOpen(!rxOpen); }}><${Icon} name="smile" cls="lg" /><span className="lbl">React</span></button>
          <button className=${'cbtn' + (panel === 'chat' ? ' on' : '')} type="button" onClick=${function () { openPanel('chat'); }}>
            <${Icon} name="chat" cls="lg" /><span className="lbl">Chat</span>${unread > 0 && html`<span className="count">${unread}</span>`}</button>
          <button className=${'cbtn' + (panel === 'polls' ? ' on' : '')} type="button" onClick=${function () { openPanel('polls'); }}>
            <${Icon} name="poll" cls="lg" /><span className="lbl">Polls</span>${IS_STUDENT && openPolls > 0 && html`<span className="count">${openPolls}</span>`}</button>
          <button className=${'cbtn' + (panel === 'people' ? ' on' : '')} type="button" onClick=${function () { openPanel('people'); }}>
            <${Icon} name="people" cls="lg" /><span className="lbl">People</span>${hands > 0 && html`<span className="count">${hands}</span>`}</button>
          ${CFG.owner && html`<button className=${'cbtn' + (panel === 'monitor' ? ' on' : '')} type="button" onClick=${function () { openPanel('monitor'); }}>
            <${Icon} name="eye" cls="lg" /><span className="lbl">Monitor</span>${openAlerts > 0 && html`<span className="count">${openAlerts}</span>`}</button>`}
          <button className="cbtn leave" type="button" onClick=${leave}><${Icon} name="leave" cls="lg" /> Leave</button>
          ${CFG.owner && html`<button className="cbtn leave" type="button" onClick=${endForAll}>End for all</button>`}
        </div>
      </div>`;
  }

  // ====================================================================
  // App
  // ====================================================================
  function App() {
    var _j = useState(null), joined = _j[0], setJoined = _j[1];
    var _e = useState(''), err = _e[0], setErr = _e[1];
    var socket = useMemo(function () { return EW.socket(); }, []);
    // The relay listens before joining, so requests for our camera that arrive while joining are not lost.
    var hub = useMemo(function () { return new EWRelay.Hub(socket, { isTeacher: !IS_STUDENT }); }, []);
    function onJoin(stream, prefs) {
      function go() {
        socket.emit('join_meeting', { sessionId: CFG.sessionId, cam: prefs.cam, mic: prefs.mic, room: !!prefs.room }, function (res) {
          if (!res || !res.ok) { setErr((res && res.error) || 'Could not join the classroom. Please try again.'); return; }
          if (stream && prefs.room) stream.getTracks().forEach(function (t) { t.enabled = true; });
          setJoined({ data: res, stream: stream, prefs: prefs });
          if (!prefs.room) EW.toast('Joined', 'Successfully joined classroom.');
        });
      }
      if (socket.connected) go(); else socket.once('connect', go);
    }
    if (!joined) return html`<${Lobby} status=${root.dataset.status} onJoin=${onJoin} error=${err} />`;
    if (joined.data.room) return html`<${RoomCamera} socket=${socket} joined=${joined.data} stream=${joined.stream} />`;
    return html`<${Meeting} socket=${socket} hub=${hub} joined=${joined.data} stream=${joined.stream} prefs=${joined.prefs} />`;
  }

  ReactDOM.createRoot(root).render(html`<${App} />`);
})();
