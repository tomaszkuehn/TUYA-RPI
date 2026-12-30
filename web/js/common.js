/* Wspólny stan panelu i funkcje pomocnicze. Pliki js/*.js to zwykłe skrypty (ES5) ładowane po kolei. */
'use strict';

var config = [];
var modulesList = [];
var screensList = [];
var currentTab = 'screens';
var appearance = { theme: 'dark', accent: '#2dd4bf', background: '', panel_alpha: 100, clock_type: 'digital', title: 'TUYA-RPI' };

function $(id) { return document.getElementById(id); }

function esc(v) {
  return String(isNil(v) ? '' : v)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function isNil(v) { return v === null || v === undefined; }
function pad2(n) { return (n < 10 ? '0' : '') + n; }
function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
function timeText(d) { return pad2(d.getHours()) + ':' + pad2(d.getMinutes()); }
function dayText(d) { return pad2(d.getDate()) + '.' + pad2(d.getMonth() + 1); }
function nowText() { var d = new Date(); return timeText(d) + ':' + pad2(d.getSeconds()); }

function fmt(v, unit, digits) {
  var n = Number(v);
  if (isNil(v) || !isFinite(n)) return '—';
  return n.toFixed(isNil(digits) ? 1 : digits) + ' ' + unit;
}

function findById(list, id) {
  for (var i = 0; i < list.length; i++) if (list[i].id === id) return list[i];
  return null;
}

/* --- API --- */

function api(url, opts) {
  return fetch(url, opts).then(function (r) {
    return r.text().then(function (t) {
      var j;
      try { j = JSON.parse(t); } catch (e) { throw new Error('Niepoprawna odpowiedź serwera (HTTP ' + r.status + ')'); }
      if (!r.ok || j.ok === false) throw new Error(j.error || ('HTTP ' + r.status));
      return j;
    });
  });
}

function postJson(url, body) {
  return api(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
}

function apiDelete(url) { return api(url, { method: 'DELETE' }); }

/* /api/<zasób>/<id>[/<akcja>] */
function itemUrl(resource, id, action) {
  return '/api/' + resource + '/' + encodeURIComponent(id) + (action ? '/' + action : '');
}

function setModules(list) {
  // Lista pobrana bez stanu (?state=0) nie kasuje ostatnio znanego stanu.
  list.forEach(function (m) { if (!m.state) m.state = (findById(modulesList, m.id) || {}).state; });
  modulesList = list;
}

function loadModules(withState) {
  return api('/api/modules?state=' + (withState ? 1 : 0)).then(function (j) { setModules(j.modules || []); });
}

/* --- DOM --- */

function showMsg(id, text, ok) {
  $(id).textContent = text || '';
  $(id).className = 'msg ' + (ok ? 'ok' : 'bad');
}

function showError(id) { return function (e) { showMsg(id, e.message, false); }; }
function alertError(e) { alert('Błąd: ' + e.message); }

/* Ustawia pola formularza: {idPola: wartość}; pola wyboru przyjmują true/false. */
function setFields(values) {
  Object.keys(values).forEach(function (id) {
    var el = $(id);
    if (el.type === 'checkbox') el.checked = !!values[id];
    else el.value = values[id];
  });
}

function each(root, selector, fn) { Array.prototype.forEach.call(root.querySelectorAll(selector), fn); }

/* Obsługa kliknięć w elementy z atrybutem data-do="nazwa" data-id="..." (także wczytane później). */
function delegate(root, handlers) {
  function run(e) {
    var el = e.target.closest('[data-do]');
    if (!el || !root.contains(el) || el.disabled || !handlers[el.getAttribute('data-do')]) return;
    if (e.type === 'keydown') {
      if (el.tagName !== 'SPAN' || (e.key !== 'Enter' && e.key !== ' ')) return;
      e.preventDefault();
    } else if ((el.type === 'checkbox') !== (e.type === 'change')) return;
    handlers[el.getAttribute('data-do')](el.getAttribute('data-id'), el);
  }
  root.addEventListener('click', run);
  root.addEventListener('change', run);
  root.addEventListener('keydown', run);
}

function actButton(label, action, id, cls) {
  return '<button class="act' + (cls ? ' ' + cls : '') + '" type="button" data-do="' + action + '" data-id="' + esc(id) + '">' + label + '</button>';
}

function badgeHtml(text, cls) { return '<span class="badge' + (cls ? ' ' + cls : '') + '">' + esc(text) + '</span>'; }

/* rows: tablice gotowych komórek HTML */
function renderTable(id, rows, emptyText) {
  var tb = $(id);
  if (!rows.length) {
    tb.innerHTML = '<tr><td colspan="' + tb.parentNode.querySelectorAll('th').length + '" class="muted">' + esc(emptyText) + '</td></tr>';
    return;
  }
  tb.innerHTML = rows.map(function (cells) { return '<tr><td>' + cells.join('</td><td>') + '</td></tr>'; }).join('');
}

/* items: [[wartość, etykieta]]; zachowuje wybór, jeśli nadal istnieje */
function fillSelect(el, items, emptyText, selected) {
  var want = isNil(selected) ? el.value : String(selected);
  if (!items.length) items = [['', emptyText]];
  el.innerHTML = items.map(function (x) { return '<option value="' + esc(x[0]) + '">' + esc(x[1]) + '</option>'; }).join('');
  if (items.some(function (x) { return String(x[0]) === want; })) el.value = want;
}

function checkedValues(selector) {
  var out = [];
  each(document, selector, function (el) { if (el.checked) out.push(el.value); });
  return out;
}

function readFile(file, asText) {
  return new Promise(function (resolve, reject) {
    var reader = new FileReader();
    reader.onload = function () { resolve(String(reader.result || '')); };
    reader.onerror = function () { reject(new Error('Nie udało się odczytać pliku.')); };
    if (asText) reader.readAsText(file); else reader.readAsDataURL(file);
  });
}

function cssVar(name, fallback) {
  return getComputedStyle(document.body).getPropertyValue(name).trim() || fallback;
}

/* --- okno szczegółów --- */

function closeModal() {
  var ov = $('detailModal');
  if (ov) ov.parentNode.removeChild(ov);
}

function openModal(titleHtml, bodyHtml) {
  closeModal();
  var ov = document.createElement('div');
  ov.id = 'detailModal';
  ov.className = 'modal-overlay';
  ov.innerHTML = '<div class="modal-box"><div class="modal-head"><h2>' + titleHtml + '</h2>' +
    '<button class="modal-close" type="button" aria-label="Zamknij">✕</button></div>' + bodyHtml + '</div>';
  document.body.appendChild(ov);
  ov.addEventListener('click', function (e) {
    if (e.target === ov || e.target.closest('.modal-close')) closeModal();
  });
  return ov;
}
