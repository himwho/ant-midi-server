/*
 * Antropy parts: the housing (hoses, ports, plates) and the instrument
 * (grille, tuning scale, lamps, punched tape). Plain JS + SVG, no dependencies.
 * Used by index.html and by overlay.html (the OBS browser source).
 *
 * Everything the instrument shows comes from the socket: MIDI bytes on 'osc'
 * and the hash string on 'hash'. Nothing is animated without an event.
 */
(function (global) {
  'use strict';
  var SVG = 'http://www.w3.org/2000/svg';
  var INK = '#1B1C1E', SIGNAL = '#F2A20C', NEEDLE = '#D2451E';
  var NOTES = ['c', 'c#', 'd', 'd#', 'e', 'f', 'f#', 'g', 'g#', 'a', 'a#', 'b'];
  var uid = 0;

  function el(name, attrs, parent) {
    var node = document.createElementNS(SVG, name);
    for (var k in attrs) node.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(node);
    return node;
  }
  function svgIn(target, w, h, label) {
    var svg = el('svg', { viewBox: '0 0 ' + w + ' ' + h });
    if (label) { svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', label); }
    else svg.setAttribute('aria-hidden', 'true');
    target.appendChild(svg);
    return svg;
  }
  function noteName(m) { return NOTES[m % 12] + (Math.floor(m / 12) - 1); }

  // ------------------------------------------------------------ housing

  function plateGradient(svg) {
    var id = 'ant-pl-' + (++uid);
    var g = el('radialGradient', { id: id, cx: '38%', cy: '32%', r: '75%' }, el('defs', {}, svg));
    el('stop', { offset: 0, 'stop-color': '#A9AEB3' }, g);
    el('stop', { offset: 0.45, 'stop-color': '#3A3F45' }, g);
    el('stop', { offset: 1, 'stop-color': '#08090A' }, g);
    return id;
  }
  // A corrugated tube along any path: dark body, ribs, a lit ridge on the ribs.
  function hose(svg, d, W) {
    el('path', { d: d, fill: 'none', stroke: '#050607', 'stroke-width': W, 'stroke-linecap': 'round' }, svg);
    el('path', { d: d, fill: 'none', stroke: '#4E545B', 'stroke-width': W - 5, 'stroke-dasharray': '2.6 4.4' }, svg);
    el('path', { d: d, fill: 'none', stroke: '#D9D3C4', 'stroke-opacity': 0.55, 'stroke-width': (W * 0.26).toFixed(1), 'stroke-dasharray': '2.6 4.4' }, svg);
  }
  function port(svg, x, y, r, grad) {
    el('circle', { cx: x, cy: y, r: r, fill: 'url(#' + grad + ')', stroke: '#050607', 'stroke-width': 3 }, svg);
    el('circle', { cx: x, cy: y, r: (r * 0.62).toFixed(1), fill: 'none', stroke: '#8D939A', 'stroke-opacity': 0.6, 'stroke-width': 1.2 }, svg);
    el('circle', { cx: x, cy: y, r: (r * 0.4).toFixed(1), fill: '#020203' }, svg);
  }
  function loopPath(x, y, w, h, r) {
    return 'M' + (x + r) + ' ' + y + 'H' + (x + w - r) + 'A' + r + ' ' + r + ' 0 0 1 ' + (x + w) + ' ' + (y + r) +
      'V' + (y + h - r) + 'A' + r + ' ' + r + ' 0 0 1 ' + (x + w - r) + ' ' + (y + h) +
      'H' + (x + r) + 'A' + r + ' ' + r + ' 0 0 1 ' + x + ' ' + (y + h - r) + 'V' + (y + r) +
      'A' + r + ' ' + r + ' 0 0 1 ' + (x + r) + ' ' + y + 'Z';
  }

  // Hose loop hugging the inside edge of `target`, redrawn at real pixel size
  // whenever the element resizes. ports: [[fx, fy], ...] as fractions of the box.
  function frame(target, opts) {
    opts = opts || {};
    var W = opts.width || 20, ports = opts.ports || [[0.5, 1], [1, 0.5]];
    var holder = document.createElement('div');
    holder.className = 'ant-frame';
    target.appendChild(holder);
    function draw() {
      var w = target.clientWidth, h = target.clientHeight;
      if (!w || !h) return;
      holder.textContent = '';
      var svg = svgIn(holder, w, h);
      var grad = plateGradient(svg), m = W / 2 + 2;
      hose(svg, loopPath(m, m, w - 2 * m, h - 2 * m, Math.min(26, h / 6)), W);
      ports.forEach(function (p) {
        port(svg, m + p[0] * (w - 2 * m), m + p[1] * (h - 2 * m), W * 0.85, grad);
      });
    }
    draw();
    if (global.ResizeObserver) new ResizeObserver(draw).observe(target);
    else global.addEventListener('resize', draw);
    return { redraw: draw };
  }

  // The full 1920x1080 stream housing around a window hole win = {x, y, w, h},
  // with a link hose to an instrument whose left edge is at faceX.
  function housing(target, win, faceX) {
    var svg = svgIn(target, 1920, 1080);
    var grad = plateGradient(svg);
    var id = 'ant-gd-' + (++uid);
    var g = el('radialGradient', { id: id, cx: '35%', cy: '45%', r: '75%' }, svg.querySelector('defs'));
    el('stop', { offset: 0, 'stop-color': '#1C1F23' }, g);
    el('stop', { offset: 1, 'stop-color': '#0A0B0C' }, g);
    // ground everywhere except the window, which stays transparent for the capture below
    el('path', {
      d: 'M0 0H1920V1080H0Z M' + win.x + ' ' + win.y + 'V' + (win.y + win.h) + 'H' + (win.x + win.w) + 'V' + win.y + 'Z',
      fill: 'url(#' + id + ')', 'fill-rule': 'evenodd'
    }, svg);
    var L = win.x - 14, T = win.y - 14, R = win.x + win.w + 14, B = win.y + win.h + 14;
    var cx = L - 31, y0 = T + 100, y1 = B - 96, n = Math.floor((y1 - y0) / 27);
    for (var i = 0; i <= n; i++) {          // column of plates, widest at the middle
      var t = i / n, k = Math.pow(Math.sin(Math.PI * t), 0.6);
      el('ellipse', { cx: cx, cy: (y0 + (y1 - y0) * t).toFixed(0), rx: (6 + 9 * k).toFixed(1), ry: (8 + 7 * k).toFixed(1),
        fill: 'url(#' + grad + ')', stroke: '#050607', 'stroke-width': 1.5 }, svg);
    }
    var px = win.x + win.w / 2, mid = win.y + win.h / 2;
    hose(svg, 'M-10 ' + (B + 40) + 'H' + (px - 90) + 'C' + (px - 20) + ' ' + (B + 40) + ' ' + px + ' ' + (B + 26) + ' ' + px + ' ' + (B + 4), 15);
    hose(svg, 'M-10 ' + (B + 26) + 'H' + (faceX + 44) + 'C' + (faceX + 114) + ' ' + (B + 26) + ' ' + (faceX + 124) + ' ' + (B + 10) + ' ' + (faceX + 124) + ' ' + (B - 22), 11);
    hose(svg, 'M' + (faceX + 264) + ' -10C' + (faceX + 264) + ' 30 ' + (faceX + 234) + ' 30 ' + (faceX + 234) + ' ' + (T + 20), 13);
    hose(svg, 'M' + R + ' ' + mid + 'H' + (faceX + 8), 17);
    hose(svg, loopPath(L, T, R - L, B - T, 34), 24);
    port(svg, px, B, 21, grad);
    port(svg, R, mid, 21, grad);
    port(svg, win.x + win.w * 0.25, T, 21, grad);
    return svg;
  }

  // ------------------------------------------------------------ instrument

  // Round perforated grille. Each lit hole is one note: low notes near the
  // centre, high notes at the rim. Holes fade after the note.
  function Grille(target, size) {
    size = size || 300;
    var c = size / 2, pitch = 12.5, rings = [], count = 0;
    var svg = svgIn(target, size, size, 'Grille: each lit hole is a note the colony just played');
    el('circle', { cx: c, cy: c, r: 3.3, fill: INK }, svg);
    for (var k = 1; pitch * k < c - 6; k++) {
      var rad = pitch * k, n = Math.round(2 * Math.PI * rad / pitch);
      rings.push({ r: rad, n: n });
      el('circle', { cx: c, cy: c, r: rad, fill: 'none', stroke: INK, 'stroke-width': 6.6, 'stroke-linecap': 'round',
        'stroke-dasharray': '0 ' + (2 * Math.PI * rad / n).toFixed(3) }, svg);
    }
    var lit = el('g', {}, svg);
    this.light = function (note, channel) {
      var t = Math.max(0, Math.min(1, (note - 40) / 60));
      var ring = rings[Math.round(t * (rings.length - 1))];
      var j = Math.floor((++count) * 0.618034 * ring.n + channel * 7) % ring.n;
      var a = j * 2 * Math.PI / ring.n;
      var hole = el('circle', { cx: (c + ring.r * Math.cos(a)).toFixed(1), cy: (c + ring.r * Math.sin(a)).toFixed(1),
        r: 4.2, fill: SIGNAL, 'class': 'ant-lit' }, lit);
      setTimeout(function () { if (hole.parentNode) hole.parentNode.removeChild(hole); }, 2600);
    };
  }

  // Radio-style tuning scale. A needle stands on every note that is sounding.
  function Scale(target, opts) {
    opts = opts || {};
    var W = opts.width || 408, lo = opts.lo || 40, hi = opts.hi || 100, step = (W - 8) / (hi - lo);
    var svg = svgIn(target, W, 72, 'Tuning scale: a needle marks each note sounding now');
    var small = '', big = '';
    for (var m = lo; m <= hi; m++) {
      var x = (4 + (m - lo) * step).toFixed(1);
      if (m % 12 === 0) {
        big += 'M' + x + ' 30v22';
        var t = el('text', { x: x, y: 68, 'text-anchor': 'middle', 'class': 'ant-scale-label' }, svg);
        t.textContent = noteName(m);
      } else small += 'M' + x + ' 38v' + (m % 12 === 4 || m % 12 === 9 ? 14 : 9);
    }
    el('path', { d: small, stroke: INK, 'stroke-width': 1 }, svg);
    el('path', { d: big, stroke: INK, 'stroke-width': 1.6 }, svg);
    var layer = el('g', {}, svg), live = {};
    function drop(key) {
      var n = live[key];
      if (!n) return;
      delete live[key];
      clearTimeout(n.timer);
      n.g.setAttribute('class', 'ant-needle ant-out');
      setTimeout(function () { if (n.g.parentNode) n.g.parentNode.removeChild(n.g); }, 600);
    }
    this.on = function (note, channel) {
      if (note < lo || note > hi) return;
      var key = channel + ':' + note;
      drop(key);
      var x = (4 + (note - lo) * step).toFixed(1);
      var g = el('g', { 'class': 'ant-needle' }, layer);
      el('path', { d: 'M' + x + ' 16V58', stroke: NEEDLE, 'stroke-width': 2.5 }, g);
      el('text', { x: x, y: 11, 'text-anchor': 'middle', 'class': 'ant-needle-label' }, g).textContent = noteName(note);
      // a note-off can get lost on the way; never leave a needle standing
      live[key] = { g: g, timer: setTimeout(function () { drop(key); }, 8000) };
    };
    this.off = function (note, channel) { drop(channel + ':' + note); };
  }

  // One lamp per colony (MIDI channel), lit while that colony has a note sounding.
  function Lamps(target, habs) {
    habs = habs || [{ name: 'hab001', channel: 1 }, { name: 'hab002', channel: 2 }, { name: 'hab003', channel: 3 }];
    var lamps = {}, sounding = {};
    habs.forEach(function (h) {
      var row = document.createElement('div');
      row.className = 'ant-lamp-row';
      var lamp = document.createElement('span');
      lamp.className = 'ant-lamp';
      var name = document.createElement('span');
      name.textContent = h.name;
      row.appendChild(lamp); row.appendChild(name);
      target.appendChild(row);
      lamps[h.channel] = lamp; sounding[h.channel] = 0;
    });
    function show(ch) { if (lamps[ch]) lamps[ch].classList.toggle('is-lit', sounding[ch] > 0); }
    this.on = function (channel) {
      if (!(channel in sounding)) return;
      sounding[channel]++; show(channel);
      setTimeout(function () { sounding[channel] = Math.max(0, sounding[channel] - 1); show(channel); }, 8000);
    };
    this.off = function (channel) {
      if (!(channel in sounding)) return;
      sounding[channel] = Math.max(0, sounding[channel] - 1); show(channel);
    };
  }

  // A hash string as bits: hex digits give four bits each, anything else eight per character.
  function bitsOf(str) {
    var hex = /^[0-9a-f]+$/i.test(str), out = '';
    for (var i = 0; i < str.length; i++) {
      out += hex ? ('000' + parseInt(str[i], 16).toString(2)).slice(-4)
                 : ('0000000' + (str.charCodeAt(i) & 255).toString(2)).slice(-8);
    }
    return out.slice(0, 256);
  }

  // The current hash as punched tape: one hole per set bit, 32 bits to a row.
  function Tape(target) {
    var svg = svgIn(target, 400, 48, 'The current entropy hash as punched holes');
    function draw(bits, rows) {
      svg.textContent = '';
      svg.setAttribute('viewBox', '0 0 400 ' + rows * 12);
      var on = '', off = '';
      for (var i = 0; i < rows * 32; i++) {
        var p = 'M' + (6 + (i % 32) * 12.5) + ' ' + (6 + Math.floor(i / 32) * 12) + 'h0';
        if (bits[i] === '1') on += p; else off += p;
      }
      el('path', { d: off, stroke: '#B9B4A6', 'stroke-width': 3, 'stroke-linecap': 'round' }, svg);
      if (on) el('path', { d: on, stroke: INK, 'stroke-width': 7, 'stroke-linecap': 'round' }, svg);
    }
    draw('', 4);
    this.set = function (value) {
      var bits = bitsOf(String(value || ''));
      draw(bits, Math.max(1, Math.ceil(bits.length / 32)));
      return bits.length;
    };
  }

  // Wires the parts to the socket's messages. parts: {grille, scale, lamps, tape}
  function Instrument(parts) {
    this.midi = function (msg) {          // {x: status, y: note, z: velocity}
      var kind = msg.x & 0xF0, channel = (msg.x & 0x0F) + 1;
      if (kind === 0x90 && msg.z > 0) {
        if (parts.grille) parts.grille.light(msg.y, channel);
        if (parts.scale) parts.scale.on(msg.y, channel);
        if (parts.lamps) parts.lamps.on(channel);
      } else if (kind === 0x80 || kind === 0x90) {
        if (parts.scale) parts.scale.off(msg.y, channel);
        if (parts.lamps) parts.lamps.off(channel);
      }
    };
    this.hash = function (value) { return parts.tape ? parts.tape.set(value) : 0; };
  }

  global.Antropy = { frame: frame, housing: housing, Grille: Grille, Scale: Scale, Lamps: Lamps,
    Tape: Tape, Instrument: Instrument, noteName: noteName, bitsOf: bitsOf };
})(window);
