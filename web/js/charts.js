/* Wykresy na canvas. */
'use strict';

var C_GRID = '#2b3a5c';
var C_AXIS = '#94a3b8';
var C_NONE = 'rgba(100,116,139,.25)';

function prepCanvas(c, h) {
  if (!c) return null;
  var dpr = window.devicePixelRatio || 1;
  var w = Math.max(220, Math.floor(c.clientWidth || (c.parentNode && c.parentNode.clientWidth - 2) || 600));
  c.width = Math.round(w * dpr);
  c.height = Math.round(h * dpr);
  c.style.height = h + 'px';
  var ctx = c.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  return { ctx: ctx, w: w, h: h };
}

function drawLine(canvas, samples, idx, color, unit, digits, tStart, tEnd, opts) {
  if (!canvas) return;
  var d = prepCanvas(canvas, 124);
  var ctx = d.ctx, w = d.w, h = d.h;
  var padL = 58, padR = 62, padT = 8, padB = 18;
  var pts = [];
  (samples || []).forEach(function (s) {
    var v = s[idx];
    if (typeof v === 'number' && isFinite(v)) pts.push([s[0], v]);
  });
  ctx.strokeStyle = C_GRID;
  ctx.lineWidth = 1;
  ctx.strokeRect(padL, padT, w - padL - padR, h - padT - padB);
  ctx.font = '11px sans-serif';
  if (!pts.length) {
    ctx.fillStyle = C_AXIS;
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillText('brak danych', padL + 8, padT + 16);
    return;
  }
  var tmin = tStart, tmax = tEnd;
  if (typeof tmin !== 'number' || typeof tmax !== 'number' || tmax <= tmin) {
    tmin = pts[0][0];
    tmax = pts[pts.length - 1][0];
    if (tmax <= tmin) tmax = tmin + 1;
  }
  var vmin = pts[0][1], vmax = pts[0][1];
  for (var i = 1; i < pts.length; i++) {
    if (pts[i][1] < vmin) vmin = pts[i][1];
    if (pts[i][1] > vmax) vmax = pts[i][1];
  }
  if (opts && opts.hlines) {
    for (var hi0 = 0; hi0 < opts.hlines.length; hi0++) {
      var hv0 = opts.hlines[hi0].v;
      if (typeof hv0 === 'number' && isFinite(hv0)) {
        if (hv0 < vmin) vmin = hv0;
        if (hv0 > vmax) vmax = hv0;
      }
    }
  }
  if (vmax - vmin < 1e-9) {
    var add = Math.abs(vmax) * 0.05 || 1;
    vmax += add; vmin -= add;
  } else {
    var pad = (vmax - vmin) * 0.08;
    vmax += pad; vmin -= pad;
  }
  function X(t) { return padL + (t - tmin) / (tmax - tmin) * (w - padL - padR); }
  function Y(v) { return padT + (1 - (v - vmin) / (vmax - vmin)) * (h - padT - padB); }
  ctx.textAlign = 'right';
  ctx.textBaseline = 'middle';
  for (var g = 0; g <= 2; g++) {
    var val = vmin + (vmax - vmin) * (g / 2);
    var gy = Y(val);
    if (g === 1) {
      ctx.strokeStyle = C_GRID;
      ctx.beginPath(); ctx.moveTo(padL, gy); ctx.lineTo(w - padR, gy); ctx.stroke();
    }
    ctx.fillStyle = C_AXIS;
    ctx.fillText(val.toFixed(digits) + ' ' + unit, padL - 4, gy);
  }
  var multiDay = (tmax - tmin) > 86400;
  ctx.textBaseline = 'top';
  function tl(ts) {
    var dt = new Date(ts * 1000);
    return (multiDay ? dayText(dt) + ' ' : '') + timeText(dt);
  }
  ctx.fillStyle = C_AXIS;
  ctx.textAlign = 'left';
  ctx.fillText(tl(tmin), padL, h - padB + 4);
  ctx.textAlign = 'right';
  ctx.fillText(tl(tmax), w - padR, h - padB + 4);
  ctx.textAlign = 'center';
  ctx.fillText(tl((tmin + tmax) / 2), (padL + w - padR) / 2, h - padB + 4);
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.6;
  if (pts.length > 1) {
    ctx.beginPath();
    for (var p = 0; p < pts.length; p++) {
      var px = X(pts[p][0]), py = Y(pts[p][1]);
      if (p === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    }
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(X(pts[0][0]), Y(pts[0][1]));
    for (var p2 = 1; p2 < pts.length; p2++) ctx.lineTo(X(pts[p2][0]), Y(pts[p2][1]));
    ctx.lineTo(X(pts[pts.length - 1][0]), h - padB);
    ctx.lineTo(X(pts[0][0]), h - padB);
    ctx.closePath();
    ctx.globalAlpha = 0.12;
    ctx.fillStyle = color;
    ctx.fill();
    ctx.globalAlpha = 1;
  }
  var last = pts[pts.length - 1];
  ctx.fillStyle = color;
  ctx.beginPath();
  ctx.arc(X(last[0]), Y(last[1]), 2.6, 0, Math.PI * 2);
  ctx.fill();
  ctx.textAlign = 'left';
  ctx.textBaseline = 'middle';
  ctx.font = '11px sans-serif';
  ctx.fillText(last[1].toFixed(digits) + ' ' + unit, w - padR + 4, Y(last[1]));
  if (opts && opts.hlines) {
    ctx.save();
    ctx.setLineDash([4, 3]);
    ctx.lineWidth = 1;
    ctx.font = '10px sans-serif';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'bottom';
    for (var hi = 0; hi < opts.hlines.length; hi++) {
      var hl = opts.hlines[hi];
      if (typeof hl.v !== 'number' || !isFinite(hl.v)) continue;
      var hy = Y(hl.v);
      ctx.strokeStyle = hl.color || C_AXIS;
      ctx.beginPath();
      ctx.moveTo(padL, hy);
      ctx.lineTo(w - padR, hy);
      ctx.stroke();
      ctx.fillStyle = hl.color || C_AXIS;
      ctx.fillText(hl.label, padL + 4, hy - 2);
    }
    ctx.restore();
  }
}

function drawHourly(canvas, hourly, hstart, infoEl, energyHourly, loadHourly) {
  if (!canvas) return;
  var d = prepCanvas(canvas, 96);
  var ctx = d.ctx, w = d.w, h = d.h;
  var padL = 8, padR = 8, padT = 8, padB = 18;
  var n = hourly.length || 24;
  var innerW = w - padL - padR, innerH = h - padT - padB;
  var bw = innerW / n;
  var totalOn = 0;
  var totalLoad = 0;
  var eMap = {};
  var lMap = {};
  var totalKwh = 0;
  (energyHourly || []).forEach(function (e) {
    eMap[e[0]] = e[1] || 0;
    totalKwh += e[1] || 0;
  });
  (loadHourly || []).forEach(function (l) { lMap[l[0]] = l[1] || 0; });
  for (var i = 0; i < hourly.length; i++) {
    var hb = hourly[i];
    var secs = hb[1] || 0;
    totalOn += secs;
    var frac = Math.max(0, Math.min(1, secs / 3600));
    var x = padL + i * bw;
    ctx.fillStyle = 'rgba(100,116,139,.28)';
    ctx.fillRect(x + 0.5, padT, Math.max(1, bw - 1), innerH);
    if (frac > 0) {
      var bh = innerH * frac;
      ctx.fillStyle = '#22c55e';
      ctx.fillRect(x + 0.5, padT + innerH - bh, Math.max(1, bw - 1), bh);
    }
    var lsecs = lMap[hb[0]] || 0;
    totalLoad += lsecs;
    if (lsecs > 0) {
      var lfrac = Math.max(0, Math.min(1, lsecs / 3600));
      var lbh = Math.max(1.5, innerH * lfrac);
      var lw = Math.max(1, (bw - 1) * 0.55);
      ctx.fillStyle = '#f472b6';
      ctx.fillRect(x + (bw - lw) / 2, padT + innerH - lbh, lw, lbh);
    }
  }
  ctx.fillStyle = C_AXIS;
  ctx.font = '10px sans-serif';
  ctx.textBaseline = 'top';
  for (var k = 0; k < n; k += 3) {
    var ts = hourly[k] ? hourly[k][0] : (hstart + k * 3600);
    var dt = new Date(ts * 1000);
    var label = pad2(dt.getHours()) + ':00';
    var xx = padL + k * bw + bw / 2;
    if (k === 0) { ctx.textAlign = 'left'; xx = padL; } else ctx.textAlign = 'center';
    ctx.fillText(label, xx, h - padB + 4);
  }
  function durTxt(sec) {
    var m = Math.round(sec / 60);
    return Math.floor(m / 60) + ' h ' + (m % 60) + ' min';
  }
  var summary = 'łącznie włączony: ' + durTxt(totalOn) + ' · pobór energii: ' + durTxt(totalLoad) + ' · zużycie: ' + totalKwh.toFixed(4) + ' kWh';
  if (infoEl) infoEl.textContent = summary;
  canvas.onmousemove = function (e) {
    if (!infoEl) return;
    var rect = canvas.getBoundingClientRect();
    var mx = e.clientX - rect.left;
    var idx = Math.floor((mx - padL) / bw);
    if (idx < 0 || idx >= hourly.length) return;
    var hb2 = hourly[idx];
    var onMin = Math.round((hb2[1] || 0) / 60);
    var a = new Date(hb2[0] * 1000);
    var b = new Date((hb2[0] + 3600) * 1000);
    var offMin = 60 - onMin;
    var kwh2 = eMap[hb2[0]] || 0;
    var lsec2 = lMap[hb2[0]] || 0;
    infoEl.textContent = pad2(a.getHours()) + ':00–' + pad2(b.getHours()) + ':00 · włączony ' +
      Math.floor(onMin / 60) + ' h ' + (onMin % 60) + ' min, wyłączony ' +
      Math.floor(offMin / 60) + ' h ' + (offMin % 60) + ' min · ' +
      (lsec2 > 0 ? ('pobór energii ' + durTxt(lsec2) + ' (' + kwh2.toFixed(4) + ' kWh)') : 'brak poboru energii');
  };
  canvas.onmouseleave = function () { if (infoEl) infoEl.textContent = summary; };
}

function averageSeries(samples, idx, bucketSec, tStart, tEnd) {
  var buckets = {};
  (samples || []).forEach(function (s) {
    var v = s[idx];
    if (typeof v !== 'number' || !isFinite(v)) return;
    if (s[0] < tStart || s[0] > tEnd) return;
    var b = Math.floor((s[0] - tStart) / bucketSec);
    if (!buckets[b]) buckets[b] = { sum: 0, n: 0 };
    buckets[b].sum += v;
    buckets[b].n += 1;
  });
  var keys = Object.keys(buckets).map(Number).sort(function (a, b) { return a - b; });
  return keys.map(function (k) {
    var t = tStart + k * bucketSec + bucketSec / 2;
    if (t > tEnd) t = tEnd;
    return [t, 0, 0, buckets[k].sum / buckets[k].n, 0, null];
  });
}

function drawEnergyBars(canvas, data, hstart, infoEl, bucketSec) {
  if (!canvas) return;
  bucketSec = Number(bucketSec) > 0 ? Number(bucketSec) : 3600;
  var d = prepCanvas(canvas, 110);
  var ctx = d.ctx, w = d.w, h = d.h;
  var padL = 62, padR = 8, padT = 8, padB = 18;
  var n = data.length || 24;
  var innerW = w - padL - padR, innerH = h - padT - padB;
  var bw = innerW / n;
  var maxV = 0, total = 0;
  for (var i = 0; i < data.length; i++) {
    var v = data[i][1] || 0;
    total += v;
    if (v > maxV) maxV = v;
  }
  ctx.strokeStyle = C_GRID;
  ctx.lineWidth = 1;
  ctx.strokeRect(padL, padT, innerW, innerH);
  ctx.font = '10px sans-serif';
  function kfmt(x) {
    if (x >= 100) return x.toFixed(0);
    if (x >= 10) return x.toFixed(1);
    if (x >= 1) return x.toFixed(2);
    return x.toFixed(3);
  }
  if (maxV <= 0) {
    ctx.fillStyle = C_AXIS;
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';
    ctx.fillText('0', padL - 4, padT + innerH);
    ctx.fillText('kWh', padL - 4, padT + 6);
    ctx.textAlign = 'center';
    ctx.fillText('brak zużycia w wybranym zakresie', padL + innerW / 2, padT + innerH / 2);
    if (infoEl) infoEl.textContent = 'łącznie: ' + total.toFixed(4) + ' kWh';
    canvas.onmousemove = null;
    canvas.onmouseleave = null;
    return;
  }
  ctx.fillStyle = C_AXIS;
  ctx.textAlign = 'right';
  ctx.textBaseline = 'middle';
  ctx.fillText(kfmt(maxV) + ' kWh', padL - 4, padT);
  ctx.fillText(kfmt(maxV / 2) + ' kWh', padL - 4, padT + innerH / 2);
  ctx.fillStyle = C_AXIS;
  ctx.fillText('0 kWh', padL - 4, padT + innerH);
  ctx.strokeStyle = C_GRID;
  ctx.beginPath();
  ctx.moveTo(padL, padT + innerH / 2);
  ctx.lineTo(padL + innerW, padT + innerH / 2);
  ctx.stroke();
  for (var j = 0; j < data.length; j++) {
    var val = data[j][1] || 0;
    if (val > 0) {
      var bh = Math.max(1.5, innerH * (val / maxV));
      var x = padL + j * bw;
      ctx.fillStyle = '#f472b6';
      ctx.fillRect(x + 0.5, padT + innerH - bh, Math.max(1, bw - 1), bh);
    }
  }
  ctx.fillStyle = C_AXIS;
  ctx.font = '10px sans-serif';
  ctx.textBaseline = 'top';
  function bucketLabel(ts) {
    var dt = new Date(ts * 1000);
    return bucketSec >= 86400 ? dayText(dt) : timeText(dt);
  }
  for (var k = 0; k < n; k += 3) {
    var ts = data[k] ? data[k][0] : (hstart + k * bucketSec);
    var label = bucketLabel(ts);
    var xx = padL + k * bw + bw / 2;
    if (k === 0) { ctx.textAlign = 'left'; xx = padL; } else ctx.textAlign = 'center';
    ctx.fillText(label, xx, h - padB + 4);
  }
  var summary = 'łącznie: ' + total.toFixed(4) + ' kWh';
  if (infoEl) infoEl.textContent = summary;
  canvas.onmousemove = function (e) {
    if (!infoEl) return;
    var rect = canvas.getBoundingClientRect();
    var mx = e.clientX - rect.left;
    var idx = Math.floor((mx - padL) / bw);
    if (idx < 0 || idx >= data.length) return;
    var item = data[idx];
    infoEl.textContent = bucketLabel(item[0]) + '–' + bucketLabel(item[0] + bucketSec) + ' · ' + (item[1] || 0).toFixed(4) + ' kWh';
  };
  canvas.onmouseleave = function () { if (infoEl) infoEl.textContent = summary; };
}

function drawHeatBars(canvas, arr, infoEl) {
  if (!canvas) return;
  var d = prepCanvas(canvas, 96);
  var ctx = d.ctx, w = d.w, h = d.h;
  var padL = 8, padR = 8, padT = 8, padB = 18;
  var innerW = w - padL - padR, innerH = h - padT - padB;
  var n = arr.length || 1440;
  var bw = innerW / n;
  var onMin = 0;
  for (var i = 0; i < arr.length; i++) {
    var on = arr[i] ? 1 : 0;
    if (on) onMin++;
    var x = padL + i * bw;
    ctx.fillStyle = 'rgba(100,116,139,.22)';
    ctx.fillRect(x, padT, Math.max(1, bw + 0.2), innerH);
    if (on) {
      ctx.fillStyle = '#22c55e';
      ctx.fillRect(x, padT, Math.max(1, bw + 0.2), innerH);
    }
  }
  ctx.fillStyle = C_AXIS;
  ctx.font = '10px sans-serif';
  ctx.textBaseline = 'top';
  var nowMin = Math.floor(Date.now() / 60000) * 60;
  for (var k = 0; k < n; k += 180) {
    var ts = nowMin - (n - 1 - k) * 60;
    var dt = new Date(ts * 1000);
    var label = timeText(dt);
    var xx = padL + k * bw + bw / 2;
    if (k === 0) { ctx.textAlign = 'left'; xx = padL; } else ctx.textAlign = 'center';
    ctx.fillText(label, xx, h - padB + 4);
  }
  if (infoEl) infoEl.textContent = 'łącznie grzanie: ' + Math.floor(onMin / 60) + ' h ' + (onMin % 60) + ' min';
}

function drawAnalogClock(now, cv) {
  if (!cv) return;
  var dpr = window.devicePixelRatio || 1;
  var size = 110;
  cv.width = Math.round(size * dpr);
  cv.height = Math.round(size * dpr);
  cv.style.width = size + 'px';
  cv.style.height = size + 'px';
  var ctx = cv.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, size, size);
  var cx = size / 2, cy = size / 2, r = size / 2 - 4;
  ctx.beginPath();
  ctx.arc(cx, cy, r, 0, Math.PI * 2);
  ctx.fillStyle = cssVar('--panel2', '#1d2a47');
  ctx.fill();
  ctx.strokeStyle = cssVar('--border', '#2b3a5c');
  ctx.lineWidth = 2;
  ctx.stroke();
  var muted = cssVar('--muted', '#94a3b8');
  for (var i = 0; i < 12; i++) {
    var a = i * Math.PI / 6;
    var inner = (i % 3 === 0) ? r - 12 : r - 7;
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(a) * inner, cy + Math.sin(a) * inner);
    ctx.lineTo(cx + Math.cos(a) * (r - 2), cy + Math.sin(a) * (r - 2));
    ctx.strokeStyle = muted;
    ctx.lineWidth = (i % 3 === 0) ? 2 : 1;
    ctx.stroke();
  }
  function hand(angle, len, width, color, back) {
    ctx.beginPath();
    ctx.moveTo(cx - Math.cos(angle) * (back || 0), cy - Math.sin(angle) * (back || 0));
    ctx.lineTo(cx + Math.cos(angle) * len, cy + Math.sin(angle) * len);
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.lineCap = 'round';
    ctx.stroke();
  }
  var h = now.getHours() % 12, m = now.getMinutes(), s = now.getSeconds();
  var aH = (h + m / 60 + s / 3600) * Math.PI / 6 - Math.PI / 2;
  var aM = (m + s / 60) * Math.PI / 30 - Math.PI / 2;
  var aS = s * Math.PI / 30 - Math.PI / 2;
  var textCol = cssVar('--text', '#e6edf7');
  hand(aH, r * 0.5, 4, textCol, 3);
  hand(aM, r * 0.72, 3, textCol, 4);
  hand(aS, r * 0.82, 1.3, appearance.accent || '#2dd4bf', 8);
  ctx.beginPath();
  ctx.arc(cx, cy, 3, 0, Math.PI * 2);
  ctx.fillStyle = appearance.accent || '#2dd4bf';
  ctx.fill();
}

/* --- monitoring: wykresy godzinowe w oknie szczegółów --- */

function hourLabel(i) {
  var start = (Math.floor(Date.now() / 3600000) - 23) * 3600000;
  return pad2(new Date(start + i * 3600000).getHours()) + ':00';
}

/* Siatka z podziałką pionową; zwraca funkcje przeliczające wartość i numer godziny na piksele. */
function drawDayGrid(canvas, count, padL, maxV, steps, label) {
  var d = prepCanvas(canvas, 190);
  var ctx = d.ctx, padT = 10, w = d.w - padL - 10, h = d.h - padT - 24;
  function Y(v) { return padT + h - v / maxV * h; }
  function X(i) { return padL + i * w / count; }
  ctx.font = '10px sans-serif';
  ctx.lineWidth = 1;
  ctx.strokeStyle = C_GRID;
  ctx.fillStyle = C_AXIS;
  ctx.textAlign = 'right';
  ctx.textBaseline = 'middle';
  for (var g = 0; g <= steps; g++) {
    var v = maxV * g / steps;
    ctx.beginPath(); ctx.moveTo(padL, Y(v)); ctx.lineTo(padL + w, Y(v)); ctx.stroke();
    ctx.fillText(label(v), padL - 5, Y(v));
  }
  ctx.textAlign = 'center';
  ctx.textBaseline = 'top';
  for (var i = 0; i < count; i += 3) ctx.fillText(hourLabel(i), X(i + 0.5), padT + h + 5);
  return { ctx: ctx, X: X, Y: Y };
}

function drawAvailability(canvas, avail) {
  var n = avail.buckets.length;
  var g = drawDayGrid(canvas, n, 38, 100, 4, function (v) { return v + '%'; });
  avail.buckets.forEach(function (b, i) {
    var none = isNil(b);
    var top = Math.min(g.Y(none ? 0 : b), g.Y(0) - (none ? 3 : 2));
    g.ctx.fillStyle = none ? C_NONE : (b >= 100 ? '#22c55e' : (b <= 0 ? '#ef4444' : '#f59e0b'));
    g.ctx.fillRect(g.X(i) + 1, top, g.X(1) - g.X(0) - 2, g.Y(0) - top);
  });
}

function drawLatency(canvas, lat) {
  var maxV = Math.max(lat.max_ms || 0, 1) * 1.15;
  var g = drawDayGrid(canvas, lat.buckets.length, 46, maxV, 4, function (v) { return v.toFixed(v < 10 ? 1 : 0) + ' ms'; });
  var ctx = g.ctx, started = false;
  ctx.strokeStyle = ctx.fillStyle = '#38bdf8';
  ctx.lineWidth = 2;
  ctx.beginPath();
  lat.buckets.forEach(function (v, i) {
    if (isNil(v)) { started = false; return; }
    if (started) ctx.lineTo(g.X(i + 0.5), g.Y(v)); else ctx.moveTo(g.X(i + 0.5), g.Y(v));
    started = true;
  });
  ctx.stroke();
  lat.buckets.forEach(function (v, i) {
    if (isNil(v)) return;
    ctx.beginPath(); ctx.arc(g.X(i + 0.5), g.Y(v), 2.5, 0, Math.PI * 2); ctx.fill();
  });
}
