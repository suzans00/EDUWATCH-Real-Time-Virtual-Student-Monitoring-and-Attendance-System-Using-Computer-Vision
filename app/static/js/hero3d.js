/* 3D scenes (Three.js r149): landing hero (eye-and-cap logo + orbiting student tiles) and the sign-in background. */
(function () {
  'use strict';
  if (!window.THREE) return;
  var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  function webgl() {
    try { var c = document.createElement('canvas'); return !!(c.getContext('webgl2') || c.getContext('webgl')); } catch (e) { return false; }
  }
  if (!webgl()) return;

  var STATES = [
    { label: 'Present', color: '#2fae6e' }, { label: 'Distracted', color: '#f0a020' },
    { label: 'Sleeping', color: '#9566d8' }, { label: 'Present', color: '#2fae6e' },
    { label: 'Absent', color: '#e04656' }, { label: 'Present', color: '#2fae6e' },
  ];
  var TILE_COLORS = ['#1d5fbf', '#0f7b6c', '#8a3ffc', '#c2410c', '#0e7490', '#b4235a'];

  function roundRect(ctx, x, y, w, h, r) {
    ctx.beginPath(); ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
  }

  /* A "video tile" texture: dark tile, avatar circle, status badge, attention bar. */
  function tileTexture(i) {
    var st = STATES[i % STATES.length];
    var c = document.createElement('canvas'); c.width = 320; c.height = 200;
    var g = c.getContext('2d');
    roundRect(g, 4, 4, 312, 192, 18);
    var grad = g.createLinearGradient(0, 0, 320, 200); grad.addColorStop(0, '#26324a'); grad.addColorStop(1, '#151c2b');
    g.fillStyle = grad; g.fill();
    g.lineWidth = 6; g.strokeStyle = st.color; g.stroke();
    g.fillStyle = TILE_COLORS[i % TILE_COLORS.length];
    g.beginPath(); g.arc(160, 86, 40, 0, Math.PI * 2); g.fill();
    // simple head-and-shoulders silhouette instead of letters
    g.fillStyle = 'rgba(255,255,255,.9)';
    g.beginPath(); g.arc(160, 76, 15, 0, Math.PI * 2); g.fill();
    g.beginPath(); g.ellipse(160, 112, 26, 15, 0, Math.PI, 0); g.fill();
    roundRect(g, 18, 150, 120, 30, 15); g.fillStyle = st.color; g.fill();
    g.fillStyle = '#fff'; g.font = '600 18px Segoe UI, Arial, sans-serif'; g.textAlign = 'center'; g.textBaseline = 'middle';
    g.fillText(st.label, 78, 166);
    var att = st.label === 'Present' ? 0.85 + (i % 3) * 0.05 : st.label === 'Absent' ? 0.05 : 0.4;
    roundRect(g, 160, 160, 140, 10, 5); g.fillStyle = 'rgba(255,255,255,.15)'; g.fill();
    roundRect(g, 160, 160, 140 * att, 10, 5); g.fillStyle = st.color; g.fill();
    var t = new THREE.CanvasTexture(c);
    t.anisotropy = 4;
    return t;
  }

  function makeRenderer(host) {
    var r = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'low-power' });
    r.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    r.setSize(host.clientWidth, host.clientHeight);
    r.outputEncoding = THREE.sRGBEncoding;
    host.appendChild(r.domElement);
    return r;
  }

  /* ------------------------------------------------------------------ the 3D logo */
  function buildLogo() {
    var g = new THREE.Group();
    var navy = new THREE.MeshStandardMaterial({ color: 0x0f2c59, metalness: 0.35, roughness: 0.35 });
    var white = new THREE.MeshStandardMaterial({ color: 0xffffff, metalness: 0.05, roughness: 0.5 });
    var blue = new THREE.MeshStandardMaterial({ color: 0x1d5fbf, metalness: 0.25, roughness: 0.3, emissive: 0x0a2a66, emissiveIntensity: 0.35 });
    var red = new THREE.MeshStandardMaterial({ color: 0xd7263d, metalness: 0.2, roughness: 0.4 });

    // almond eye: two arcs extruded
    var shape = new THREE.Shape();
    shape.moveTo(-2.2, 0);
    shape.quadraticCurveTo(0, 2.25, 2.2, 0);
    shape.quadraticCurveTo(0, -2.25, -2.2, 0);
    var hole = new THREE.Path();
    hole.moveTo(-1.95, 0);
    hole.quadraticCurveTo(0, 1.9, 1.95, 0);
    hole.quadraticCurveTo(0, -1.9, -1.95, 0);
    shape.holes.push(hole);
    var rim = new THREE.Mesh(new THREE.ExtrudeGeometry(shape, { depth: 0.28, bevelEnabled: true, bevelThickness: 0.08, bevelSize: 0.06, bevelSegments: 4, curveSegments: 48 }), navy);
    rim.position.z = -0.14;
    g.add(rim);
    var sclera = new THREE.Shape();
    sclera.moveTo(-1.95, 0); sclera.quadraticCurveTo(0, 1.9, 1.95, 0); sclera.quadraticCurveTo(0, -1.9, -1.95, 0);
    var scl = new THREE.Mesh(new THREE.ShapeGeometry(sclera, 48), white);
    scl.position.z = -0.05;
    g.add(scl);

    // iris (follows the cursor) with a mortarboard pupil
    var iris = new THREE.Group();
    var disc = new THREE.Mesh(new THREE.CylinderGeometry(0.82, 0.82, 0.16, 64), blue);
    disc.rotation.x = Math.PI / 2;
    iris.add(disc);
    var cap = new THREE.Group();
    var board = new THREE.Mesh(new THREE.BoxGeometry(0.78, 0.06, 0.78), white);
    board.rotation.y = Math.PI / 4;
    board.position.y = 0.12;
    cap.add(board);
    var crown = new THREE.Mesh(new THREE.CylinderGeometry(0.3, 0.34, 0.24, 32), white);
    cap.add(crown);
    var cord = new THREE.Mesh(new THREE.CylinderGeometry(0.025, 0.025, 0.42, 8), red);
    cord.position.set(0.36, -0.06, 0.12);
    cap.add(cord);
    var tassel = new THREE.Mesh(new THREE.SphereGeometry(0.075, 16, 12), red);
    tassel.position.set(0.36, -0.29, 0.12);
    cap.add(tassel);
    cap.rotation.x = 0.55;
    cap.position.z = 0.26;
    iris.add(cap);
    iris.position.z = 0.04;
    g.add(iris);
    g.userData = { iris: iris, tassel: tassel, scl: scl };
    return g;
  }

  /* ------------------------------------------------------------------ landing hero */
  function hero(host) {
    var renderer = makeRenderer(host);
    var scene = new THREE.Scene();
    var camera = new THREE.PerspectiveCamera(38, host.clientWidth / host.clientHeight, 0.1, 100);
    camera.position.set(0, 0.2, 11);
    scene.add(new THREE.AmbientLight(0xffffff, 0.65));
    var key = new THREE.DirectionalLight(0xffffff, 1.0); key.position.set(4, 5, 6); scene.add(key);
    var rimLight = new THREE.PointLight(0x7fb3ff, 1.4, 30); rimLight.position.set(-5, -2, 4); scene.add(rimLight);
    var gold = new THREE.PointLight(0xffd27a, 0.8, 30); gold.position.set(5, -3, 3); scene.add(gold);

    var logo = buildLogo();
    scene.add(logo);

    // halo ring
    var ring = new THREE.Mesh(new THREE.TorusGeometry(2.9, 0.025, 8, 120), new THREE.MeshBasicMaterial({ color: 0x8ec5ff, transparent: true, opacity: 0.45 }));
    scene.add(ring);
    var ring2 = new THREE.Mesh(new THREE.TorusGeometry(3.35, 0.012, 8, 120), new THREE.MeshBasicMaterial({ color: 0xffd27a, transparent: true, opacity: 0.35 }));
    ring2.rotation.x = 1.2;
    scene.add(ring2);

    // orbiting student tiles
    var tiles = [];
    var N = 6;
    for (var i = 0; i < N; i++) {
      var m = new THREE.Mesh(new THREE.PlaneGeometry(1.6, 1.0), new THREE.MeshBasicMaterial({ map: tileTexture(i), transparent: true, side: THREE.DoubleSide }));
      m.userData = { a: (i / N) * Math.PI * 2, r: 4.1 + (i % 2) * 0.5, y: (i % 3 - 1) * 0.9, s: 0.18 + (i % 3) * 0.03 };
      scene.add(m);
      tiles.push(m);
    }

    // particles
    var pts = new Float32Array(600 * 3);
    for (var k = 0; k < 600; k++) {
      var r = 6 + Math.random() * 10, th = Math.random() * Math.PI * 2, ph = Math.acos(2 * Math.random() - 1);
      pts[k * 3] = r * Math.sin(ph) * Math.cos(th); pts[k * 3 + 1] = r * Math.sin(ph) * Math.sin(th) * 0.6; pts[k * 3 + 2] = r * Math.cos(ph) - 6;
    }
    var pg = new THREE.BufferGeometry(); pg.setAttribute('position', new THREE.BufferAttribute(pts, 3));
    var stars = new THREE.Points(pg, new THREE.PointsMaterial({ color: 0xa9c3ee, size: 0.05, transparent: true, opacity: 0.75 }));
    scene.add(stars);

    var mouse = { x: 0, y: 0 }, target = { x: 0, y: 0 };
    window.addEventListener('pointermove', function (e) {
      var r = host.getBoundingClientRect();
      target.x = ((e.clientX - r.left) / r.width - 0.5) * 2;
      target.y = ((e.clientY - r.top) / r.height - 0.5) * 2;
    });
    var fb = host.querySelector('.fallback');
    if (fb) fb.hidden = true;

    var clock = new THREE.Clock();
    var blinkAt = 2.5;
    function frame() {
      var t = clock.getElapsedTime();
      mouse.x += (target.x - mouse.x) * 0.06;
      mouse.y += (target.y - mouse.y) * 0.06;
      logo.rotation.y = Math.sin(t * 0.5) * 0.25 + mouse.x * 0.35;
      logo.rotation.x = Math.sin(t * 0.4) * 0.08 + mouse.y * 0.2;
      logo.position.y = Math.sin(t * 1.1) * 0.12;
      var iris = logo.userData.iris;
      iris.position.x = Math.max(-0.75, Math.min(0.75, mouse.x * 0.75));
      iris.position.y = Math.max(-0.45, Math.min(0.45, -mouse.y * 0.45));
      logo.userData.tassel.position.x = 0.36 + Math.sin(t * 3) * 0.03;
      // blink every few seconds
      var b = t - blinkAt;
      var sy = b > 0 && b < 0.22 ? Math.abs(Math.cos(b / 0.22 * Math.PI)) * 0.9 + 0.1 : 1;
      if (b >= 0.22) blinkAt = t + 3 + Math.random() * 3;
      logo.userData.scl.scale.y = sy; iris.scale.y = sy;
      ring.rotation.z = t * 0.2; ring.rotation.x = Math.sin(t * 0.3) * 0.3;
      ring2.rotation.z = -t * 0.15;
      tiles.forEach(function (m) {
        var u = m.userData, a = u.a + t * u.s;
        m.position.set(Math.cos(a) * u.r, u.y + Math.sin(t + u.a) * 0.15, Math.sin(a) * u.r * 0.55 - 0.5);
        m.lookAt(camera.position);
      });
      stars.rotation.y = t * 0.02;
      camera.position.x = mouse.x * 0.6; camera.position.y = 0.2 - mouse.y * 0.4; camera.lookAt(0, 0, 0);
      renderer.render(scene, camera);
      if (!reduce) requestAnimationFrame(frame);
    }
    frame();
    window.addEventListener('resize', function () {
      renderer.setSize(host.clientWidth, host.clientHeight);
      camera.aspect = host.clientWidth / host.clientHeight; camera.updateProjectionMatrix();
      if (reduce) frame();
    });
  }

  /* ------------------------------------------------------------------ sign-in background */
  function background(host) {
    var renderer = makeRenderer(host);
    var scene = new THREE.Scene();
    var camera = new THREE.PerspectiveCamera(50, host.clientWidth / host.clientHeight, 0.1, 100);
    camera.position.z = 12;
    var tiles = [];
    for (var i = 0; i < 14; i++) {
      var m = new THREE.Mesh(new THREE.PlaneGeometry(2, 1.25), new THREE.MeshBasicMaterial({ map: tileTexture(i), transparent: true, opacity: 0.55 }));
      m.position.set((Math.random() - 0.5) * 22, (Math.random() - 0.5) * 12, -Math.random() * 10);
      m.rotation.set((Math.random() - 0.5) * 0.6, (Math.random() - 0.5) * 0.8, (Math.random() - 0.5) * 0.3);
      m.userData = { v: 0.004 + Math.random() * 0.008, r: (Math.random() - 0.5) * 0.004 };
      scene.add(m); tiles.push(m);
    }
    var logo = buildLogo();
    logo.scale.setScalar(0.6);
    logo.position.set(7, 3.5, -4);
    scene.add(logo);
    scene.add(new THREE.AmbientLight(0xffffff, 0.8));
    var dl = new THREE.DirectionalLight(0xffffff, 0.8); dl.position.set(3, 4, 6); scene.add(dl);
    var clock = new THREE.Clock();
    function frame() {
      var t = clock.getElapsedTime();
      tiles.forEach(function (m) {
        m.position.y += m.userData.v; m.rotation.y += m.userData.r;
        if (m.position.y > 8) m.position.y = -8;
      });
      logo.rotation.y = Math.sin(t * 0.6) * 0.4;
      logo.userData.iris.position.x = Math.sin(t * 0.8) * 0.6;
      renderer.render(scene, camera);
      if (!reduce) requestAnimationFrame(frame);
    }
    frame();
    window.addEventListener('resize', function () {
      renderer.setSize(host.clientWidth, host.clientHeight);
      camera.aspect = host.clientWidth / host.clientHeight; camera.updateProjectionMatrix();
    });
  }

  var h = document.getElementById('hero3d');
  if (h) hero(h);
  var b = document.getElementById('bg3d');
  if (b && window.innerWidth > 640) background(b);
})();
