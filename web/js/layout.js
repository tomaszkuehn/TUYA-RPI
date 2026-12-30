/* Swobodny układ kafelków na ekranie: siatka 10 px, odstęp 10 px, bez nakładania. */
'use strict';

var LAYOUT_PREFIX = 'tuyaScreenLayout_v1:';
var MIN_TILE_W = 160;
var MIN_TILE_H = 80;
var TILE_GAP = 10;
var DEFAULT_HEIGHTS = { clock: 160, monstatus: 200, heating: 190, devmon: 210, ipmon: 210 };

var layout = { mode: 'free', rects: {} };  // zapisany układ bieżącego ekranu
var layoutScreen = '';
var tileRects = {};                        // faktyczne położenie kafelków
var pointerDown = false;                   // trwa kliknięcie lub przeciąganie: nie podmieniaj kafelków

function snap10(v) { return Math.round(v / 10) * 10; }
function floor10(v) { return Math.floor(v / 10) * 10; }
function ceil10(v) { return Math.ceil(v / 10) * 10; }
function copyRect(r) { return { x: r.x, y: r.y, w: r.w, h: r.h }; }

function loadLayout(screenId) {
  if (layoutScreen === screenId) return;
  layoutScreen = screenId;
  layout = { mode: 'free', rects: {} };
  try {
    var saved = JSON.parse(localStorage.getItem(LAYOUT_PREFIX + screenId)) || {};
    if (saved.mode === 'list') layout.mode = 'list';
    Object.keys(saved.rects || {}).forEach(function (key) {
      var r = saved.rects[key];
      if (r && [r.x, r.y, r.w, r.h].every(function (v) { return typeof v === 'number' && isFinite(v); })) {
        layout.rects[key] = {
          x: Math.max(0, snap10(r.x)), y: Math.max(0, snap10(r.y)),
          w: Math.max(MIN_TILE_W, snap10(r.w)), h: Math.max(MIN_TILE_H, snap10(r.h))
        };
      }
    });
  } catch (e) { /* uszkodzony zapis lub brak localStorage: układ domyślny */ }
}

function saveLayout() {
  try { localStorage.setItem(LAYOUT_PREFIX + layoutScreen, JSON.stringify(layout)); } catch (e) { /* tryb prywatny */ }
}

function overlaps(a, b) {
  return a.x < b.x + b.w + TILE_GAP && a.x + a.w + TILE_GAP > b.x &&
    a.y < b.y + b.h + TILE_GAP && a.y + a.h + TILE_GAP > b.y;
}

/* Przesuwa r w prawo lub w dół, aż przestanie kolidować z już ułożonymi kafelkami. */
function resolveRect(r, placed, W) {
  function collision() {
    for (var i = 0; i < placed.length; i++) if (overlaps(r, placed[i])) return placed[i];
    return null;
  }
  for (var hit = collision(), guard = 0; hit && guard < 1000; hit = collision(), guard++) {
    var right = ceil10(hit.x + hit.w + TILE_GAP);
    if (right > r.x && right + r.w <= W) r.x = right;
    else r.y = ceil10(hit.y + hit.h + TILE_GAP);
  }
}

function defaultRects(cards, W) {
  var gap = 20, cols = W >= 900 ? 2 : 1;
  var colW = Math.max(220, floor10((W - gap * (cols - 1)) / cols));
  var y = 0, rowH = 0;
  return cards.map(function (card, i) {
    var col = i % cols;
    if (col === 0 && i) { y += rowH + gap; rowH = 0; }
    var h = DEFAULT_HEIGHTS[card.getAttribute('data-type')] || 220;
    rowH = Math.max(rowH, h);
    return { x: col * (colW + gap), y: y, w: Math.min(colW, W), h: h };
  });
}

function placeCard(card, r) {
  card.style.left = r ? r.x + 'px' : '';
  card.style.top = r ? r.y + 'px' : '';
  card.style.width = r ? r.w + 'px' : '';
  card.style.height = r ? r.h + 'px' : '';
}

function contentFits(card) {
  return card.scrollWidth <= card.clientWidth + 1 && card.scrollHeight <= card.clientHeight + 1;
}

function updateDashHeight() {
  var bottom = 0;
  Object.keys(tileRects).forEach(function (k) { bottom = Math.max(bottom, tileRects[k].y + tileRects[k].h); });
  $('screenDash').style.height = layout.mode === 'free' && bottom ? bottom + 'px' : '';
}

function applyLayout() {
  var box = $('screenDash');
  var cards = Array.prototype.slice.call(box.querySelectorAll('[data-screen-mod]'));
  var free = layout.mode === 'free' && cards.length > 0;
  $('btnScreenLayoutMode').textContent = layout.mode === 'free' ? 'Widok listy' : 'Widok kafelków';
  box.className = free ? 'screen-free' : 'grid';
  tileRects = {};
  if (!free) {
    cards.forEach(function (card) { placeCard(card, null); });
    updateDashHeight();
    return;
  }
  var W = Math.max(220, Math.floor(box.clientWidth || 800));
  var defaults = defaultRects(cards, W);
  var placed = [];
  cards.forEach(function (card, i) {
    var key = card.getAttribute('data-screen-mod');
    var r = copyRect(layout.rects[key] || defaults[i]);
    r.w = Math.min(r.w, Math.max(MIN_TILE_W, floor10(W)));
    r.x = clamp(r.x, 0, Math.max(0, floor10(W - r.w)));
    placeCard(card, r);
    // Kafelek nie może być mniejszy niż jego zawartość.
    if (card.scrollWidth > card.clientWidth + 1) {
      r.w = Math.max(r.w, Math.min(ceil10(card.scrollWidth + 2), Math.max(MIN_TILE_W, floor10(W))));
      r.x = clamp(r.x, 0, Math.max(0, floor10(W - r.w)));
      placeCard(card, r);
    }
    if (card.scrollHeight > card.clientHeight + 1) r.h = Math.max(r.h, ceil10(card.scrollHeight + 2));
    resolveRect(r, placed, W);
    placeCard(card, r);
    placed.push(r);
    tileRects[key] = r;
  });
  updateDashHeight();
}

function startDrag(e, card, resize) {
  var key = card.getAttribute('data-screen-mod');
  var cur = tileRects[key];
  if (!cur) return;
  var orig = copyRect(cur), startX = e.clientX, startY = e.clientY, moved = false;
  var W = Math.max(220, Math.floor($('screenDash').clientWidth));
  card.classList.add('dragging');

  function tryRect(x, y, w, h) {
    var r = { x: x, y: y, w: w, h: h };
    var hit = Object.keys(tileRects).some(function (k) { return k !== key && overlaps(r, tileRects[k]); });
    if (hit) return false;
    if (resize) {
      placeCard(card, r);
      if (!contentFits(card)) return false;
    }
    cur.x = x; cur.y = y; cur.w = w; cur.h = h;
    return true;
  }

  function onMove(ev) {
    var dx = ev.clientX - startX, dy = ev.clientY - startY;
    if (!moved && Math.abs(dx) < 4 && Math.abs(dy) < 4) return;
    moved = true;
    if (ev.cancelable) ev.preventDefault();
    if (resize) {
      var w = clamp(snap10(orig.w + dx), MIN_TILE_W, Math.max(MIN_TILE_W, floor10(W - cur.x)));
      var h = Math.max(MIN_TILE_H, snap10(orig.h + dy));
      if (!tryRect(cur.x, cur.y, w, h) && !tryRect(cur.x, cur.y, w, cur.h)) tryRect(cur.x, cur.y, cur.w, h);
    } else {
      var x = clamp(snap10(orig.x + dx), 0, Math.max(0, floor10(W - cur.w)));
      var y = Math.max(0, snap10(orig.y + dy));
      if (!tryRect(x, y, cur.w, cur.h) && !tryRect(x, cur.y, cur.w, cur.h)) tryRect(cur.x, y, cur.w, cur.h);
    }
    placeCard(card, cur);
    updateDashHeight();
  }

  function onUp() {
    window.removeEventListener('pointermove', onMove);
    window.removeEventListener('pointerup', onUp);
    window.removeEventListener('pointercancel', onUp);
    card.classList.remove('dragging');
    if (!moved) return;
    layout.rects[key] = copyRect(cur);
    saveLayout();
  }

  window.addEventListener('pointermove', onMove);
  window.addEventListener('pointerup', onUp);
  window.addEventListener('pointercancel', onUp);
}

$('screenDash').addEventListener('pointerdown', function (e) {
  if (e.button) return;
  pointerDown = true;
  if (layout.mode !== 'free' || e.target.closest('button, a, input, canvas, .sumlink, .ip-warn')) return;
  var card = e.target.closest('[data-screen-mod]');
  var resize = !!e.target.closest('.tile-resize');
  if (card && (resize || e.target.closest('.row'))) startDrag(e, card, resize);
});
['pointerup', 'pointercancel'].forEach(function (name) {
  // Po zdarzeniu click, żeby odświeżenie nie podmieniło klikniętego przycisku.
  window.addEventListener(name, function () { setTimeout(function () { pointerDown = false; }, 0); });
});
$('btnScreenLayoutMode').addEventListener('click', function () {
  if (!layoutScreen) return;
  layout.mode = layout.mode === 'free' ? 'list' : 'free';
  saveLayout();
  applyLayout();
});
$('btnScreenLayoutReset').addEventListener('click', function () {
  if (!layoutScreen) return;
  layout = { mode: 'free', rects: {} };
  saveLayout();
  applyLayout();
});
