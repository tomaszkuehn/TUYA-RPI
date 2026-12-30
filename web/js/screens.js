/* Ekrany: kafelki modułów, ich odświeżanie i sterowanie. */
'use strict';

var DOUBLE_CLICK_MS = 1000;
var IP_STATES = { ok: 'OK', retry: 'Ponowna próba', fail: 'Niedostępne', pending: 'Sprawdzam', disabled: 'Wyłączone' };
var WEEKDAYS = ['Niedziela', 'Poniedziałek', 'Wtorek', 'Środa', 'Czwartek', 'Piątek', 'Sobota'];

var currentScreen = null;
var renderedTiles = {};  // id modułu -> {html, el}
var switching = {};      // id modułu -> trwa przełączanie
var armed = null;        // {id, timer}: czekamy na drugie kliknięcie
var refreshing = false;

/* --- kafelki --- */

/* Każdy kafelek: nazwa po lewej, status i uchwyt po prawej, uchwyt zmiany rozmiaru w rogu. */
function tileHtml(m, badge, body, cls) {
  if (m.enabled === false) badge = badgeHtml('WYŁĄCZONY', 'off');
  return '<div class="card mod-screen-card' + (cls ? ' ' + cls : '') + '" data-screen-mod="' + esc(m.id) + '" data-type="' + m.type + '">' +
    '<div class="row"><div class="name">' + esc(m.name) + '</div><span class="tile-tools">' + badge +
    '<span class="tile-grip" title="Przeciągnij moduł">⋮⋮</span></span></div>' + body +
    '<span class="tile-resize" title="Zmień rozmiar"></span></div>';
}

function valuesHtml(pairs) {
  return '<div class="tiles">' + pairs.map(function (p) {
    return '<div class="tile"><div class="lbl">' + p[0] + '</div><div class="val">' + esc(p[1]) + '</div></div>';
  }).join('') + '</div>';
}

function detailsLink(action, id) {
  return '<span class="sumlink" role="button" tabindex="0" data-do="' + action + '" data-id="' + esc(id) + '">Szczegóły ›</span>';
}

function yesNo(v, yes, no) { return isNil(v) ? '—' : (v ? yes : no); }

function powerButton(m, st) {
  var busy = switching[m.id], cls = !st.online ? 'offline' : (st.on ? 'on' : 'off');
  var label = busy ? 'Przełączam…' : (!st.online ? 'BRAK POŁĄCZENIA' : (st.on ? 'WŁĄCZONE' : 'WYŁĄCZONE'));
  var isArmed = armed && armed.id === m.id;
  return '<button class="power ' + cls + (isArmed ? ' armed' : '') + '" type="button" data-do="power" data-id="' + esc(m.id) + '"' +
    ' title="Kliknij dwukrotnie, aby przełączyć"' + (busy || !st.online || m.enabled === false ? ' disabled' : '') + '>' +
    '<span class="dot"></span><span class="ptxt">' + label + '</span></button>';
}

function monitorTile(m, st) {
  var enabled = st.enabled !== false, own = m.type === 'devmon';
  var badge = !enabled ? badgeHtml('WYŁĄCZONY', 'off')
    : badgeHtml(IP_STATES[st.ip_state] || '—', st.problem ? 'err' : (st.ip_state === 'ok' ? 'online' : ''));
  var values = [['IP', IP_STATES[st.ip_state] || '—'], ['Czas', fmt(st.ip_ms, 'ms', 0)]];
  if (own) values.push(['Dane', yesNo(st.sample_ok, 'OK', 'BRAK')], ['Online', yesNo(st.online, 'TAK', 'NIE')]);
  var info = (own ? 'Monitoring urządzenia Tuya' : (st.ip || '') + ' — ' + (st.method === 'tcp' ? 'TCP' : 'ping')) +
    (st.ip_error ? ' | ' + st.ip_error : '');
  return tileHtml(m, badge, valuesHtml(values) + '<div class="ctlbar"><span class="mod-meta-inline" title="' + esc(info) + '">' +
    esc(info) + '</span>' + detailsLink('monitor-details', m.id) + '</div>');
}

var TILES = {
  tuya: function (m, st) {
    var warn = st.ip_notice ? '<span class="ip-warn" role="button" tabindex="0" data-do="ip-notice" data-id="' + esc(m.id) +
      '" title="Adres IP urządzenia został automatycznie zaktualizowany">⚠</span>' : '';
    return tileHtml(m, warn + badgeHtml(st.online ? 'ONLINE' : 'OFFLINE', st.online ? 'online' : 'err'),
      '<div class="ctlbar">' + detailsLink('tuya-details', m.id) + powerButton(m, st) + '</div>' +
      (st.error ? '<div class="errmsg">' + esc(st.error) + '</div>' : '') +
      valuesHtml([['Moc', fmt(st.power_w, 'W', 1)], ['Napięcie', fmt(st.voltage_v, 'V', 1)],
        ['Prąd', fmt(st.current_a, 'A', 3)], ['Energia', fmt(st.energy_kwh, 'kWh', 3)]]));
  },
  devmon: monitorTile,
  ipmon: monitorTile,
  clock: function (m) {
    return tileHtml(m, badgeHtml('OK', 'online'), '<div class="clock-body"><canvas class="clock-analog scr-clock-analog" hidden></canvas>' +
      '<div class="scr-clock-time">--:--</div><div class="scr-clock-date">—</div><div class="scr-clock-day">—</div></div>');
  },
  heating: function (m, st) {
    return tileHtml(m, badgeHtml(st.online ? 'ONLINE' : 'OFFLINE', st.online ? 'online' : 'err'),
      valuesHtml([['Temperatura', fmt(st.temp_c, '°C', 1)], ['Grzanie', st.heating ? 'WŁĄCZONE' : 'WYŁĄCZONE'],
        ['Załączenie', fmt(st.heat_on_c, '°C', 1)], ['Wyłączenie', fmt(st.heat_off_c, '°C', 1)]]) +
      '<div class="ctlbar">' + detailsLink('heating-details', m.id) + actButton('Panel ogrzewania ›', 'heating-panel', m.id) + '</div>');
  },
  monstatus: function (m, st) {
    var bad = st.problem ? ' bad' : '';
    return tileHtml(m, badgeHtml(bad ? 'AWARIA' : 'OK', bad ? 'err' : 'online'),
      '<div class="mon-indicator-wrap" title="' + esc((st.titles || []).join('\n')) + '"><span class="mon-indicator' + bad + '"></span>' +
      '<span class="mon-label' + bad + '">' + esc(st.label) + '</span></div>' +
      (bad ? '<div class="mod-meta">Problemy monitoringu: ' + esc(st.problems) + '</div>' : ''));
  },
  photo: function (m, st) {
    var cfg = m.config || {}, url = '/api/photos/' + encodeURIComponent(cfg.photo || '');
    return tileHtml(m, badgeHtml(st.ok ? 'OK' : 'BRAK ZDJĘCIA', st.ok ? 'online' : 'err'), st.ok
      ? '<div class="photo-wrap"><a class="photo-link" href="' + esc(url) + '" target="_blank" rel="noopener" title="Otwórz zdjęcie">' +
        '<img class="photo-img' + (cfg.fit === 'contain' ? ' contain' : '') + '" src="' + esc(url) + '" alt="' + esc(m.name) + '" draggable="false"></a></div>'
      : '<div class="photo-empty">Brak zdjęcia — dodaj plik w Ustawieniach.</div>', 'photo-card');
  },
  camera: function (m, st) {
    var cfg = m.config || {}, show = st.ok && m.enabled !== false;
    return tileHtml(m, badgeHtml(st.ok ? 'PODGLĄD' : 'BRAK ADRESU', st.ok ? '' : 'err'), show
      ? '<div class="camera-wrap"><a class="camera-link" href="' + esc(cfg.url) + '" target="_blank" rel="noopener" title="Otwórz podgląd w nowej karcie">' +
        '<img class="camera-img' + (cfg.fit === 'contain' ? ' contain' : '') + '" alt="" draggable="false" data-url="' + esc(cfg.url) +
        '" data-refresh="' + (Number(cfg.refresh) || 0) + '"></a></div>'
      : '<div class="camera-empty">' + (st.ok ? 'Moduł wyłączony.' : 'Brak adresu podglądu — ustaw go w Ustawieniach.') + '</div>', 'camera-card');
  }
};

/* --- kamera --- */

function startCamera(card) {
  var img = card.querySelector('.camera-img');
  if (!img) return;
  var badge = card.querySelector('.badge'), url = img.getAttribute('data-url'), refresh = Number(img.getAttribute('data-refresh'));
  function load() { img.src = refresh ? url + (url.indexOf('?') >= 0 ? '&' : '?') + '_t=' + Date.now() : url; }
  img.onload = function () { badge.className = 'badge online'; badge.textContent = 'ONLINE'; };
  img.onerror = function () { badge.className = 'badge err'; badge.textContent = 'BRAK SYGNAŁU'; };
  if (refresh) card._cameraTimer = setInterval(load, refresh * 1000);
  load();
}

function removeTile(id) {
  var card = renderedTiles[id].el, img = card.querySelector('.camera-img');
  clearInterval(card._cameraTimer);
  if (img) { img.onload = img.onerror = null; img.removeAttribute('src'); }  // kończy strumień MJPEG
  if (card.parentNode) card.parentNode.removeChild(card);
  delete renderedTiles[id];
}

/* --- rysowanie ekranu --- */

/* Podmienia tylko kafelki, których treść się zmieniła: reszta (kamery, zdjęcia, fokus) zostaje nietknięta. */
function renderScreen() {
  var box = $('screenDash');
  var mods = (currentScreen ? currentScreen.modules : []).map(function (id) { return findById(modulesList, id); })
    .filter(function (m) { return m && TILES[m.type]; });
  Object.keys(renderedTiles).forEach(function (id) { if (!findById(mods, id)) removeTile(id); });
  each(box, '.empty', function (el) { box.removeChild(el); });
  mods.forEach(function (m, i) {
    var html = TILES[m.type](m, m.state || {}), tile = renderedTiles[m.id];
    if (!tile || tile.html !== html) {
      var holder = document.createElement('div');
      holder.innerHTML = html;
      var el = holder.firstChild;
      if (tile) { box.insertBefore(el, tile.el); removeTile(m.id); }
      tile = renderedTiles[m.id] = { html: html, el: el };
    }
    if (box.children[i] !== tile.el) box.insertBefore(tile.el, box.children[i] || null);
    if (m.type === 'camera' && !tile.started) { tile.started = true; startCamera(tile.el); }
  });
  if (!mods.length) {
    box.innerHTML = '<div class="empty">' + (currentScreen ? 'Ten ekran nie ma żadnych modułów. Dodaj je w Ustawienia → Ekrany.'
      : 'Nie ma takiego ekranu. Wybierz ekran z menu lub utwórz go w Ustawienia → Ekrany.') + '</div>';
  }
  updateClocks();
  applyLayout();
}

function refreshScreen() {
  if (!currentScreen || refreshing) return Promise.resolve();
  refreshing = true;
  return loadModules(true).then(function () {
    if (!pointerDown) renderScreen();
    $('screenInfo').textContent = 'Aktualizacja: ' + nowText();
  }).catch(function (e) {
    $('screenInfo').textContent = 'Błąd: ' + e.message;
  }).then(function () { refreshing = false; });
}

function updateClocks() {
  var now = new Date(), analog = appearance.clock_type === 'analog';
  each(document, '.scr-clock-time', function (el) { el.hidden = analog; el.textContent = timeText(now); });
  each(document, '.scr-clock-date', function (el) { el.textContent = dayText(now) + '.' + now.getFullYear(); });
  each(document, '.scr-clock-day', function (el) { el.textContent = WEEKDAYS[now.getDay()]; });
  each(document, '.scr-clock-analog', function (el) { el.hidden = !analog; if (analog) drawAnalogClock(now, el); });
}

/* --- wybór ekranu --- */

function slugFromLocation() {
  var slug = window.location.pathname.split('/')[1];
  if (!slug || slug === 'index.html') {
    history.replaceState(null, '', '/kontrola');
    return 'kontrola';
  }
  try { return decodeURIComponent(slug); } catch (e) { return slug; }
}

function renderMenu() {
  $('menuScreens').innerHTML = screensList.map(function (s) {
    var active = currentTab === 'screens' && currentScreen && s.id === currentScreen.id;
    return '<button type="button" data-do="open" data-id="' + esc(s.slug) + '"' + (active ? ' class="active"' : '') + '>' + esc(s.name) + '</button>';
  }).join('');
}

function loadScreens() {
  return api('/api/screens').then(function (j) { screensList = j.screens || []; renderMenu(); });
}

function showScreen() {
  var slug = slugFromLocation();
  return loadScreens().then(function () {
    currentScreen = screensList.filter(function (s) { return s.slug === slug; })[0] || null;
    renderMenu();
    $('screenName').textContent = currentScreen ? currentScreen.name : '';
    $('screenInfo').textContent = '';
    if (!currentScreen) { renderScreen(); return; }
    loadLayout(currentScreen.id);
    return refreshScreen();
  }).catch(function (e) { $('screenInfo').textContent = 'Błąd: ' + e.message; });
}

/* --- sterowanie --- */

function disarm() {
  if (!armed) return;
  clearTimeout(armed.timer);
  armed = null;
}

/* Drugie kliknięcie w ciągu sekundy przełącza. Stan jest poza DOM, więc przeżywa odświeżenie kafelka. */
function powerClicked(id) {
  if (armed && armed.id === id) {
    disarm();
    switchModule(id);
    return;
  }
  disarm();
  armed = { id: id, timer: setTimeout(function () { armed = null; renderScreen(); }, DOUBLE_CLICK_MS) };
  renderScreen();
}

function switchModule(id) {
  switching[id] = true;
  renderScreen();
  postJson(itemUrl('devices', deviceIdOf(findById(modulesList, id)), 'toggle')).then(function (j) {
    var m = findById(modulesList, id);
    if (m && m.state) m.state.on = j.result.on;
  }).catch(alertError).then(function () {
    delete switching[id];
    renderScreen();
    return refreshScreen();
  });
}

function ackIpNotice(id) {
  var m = findById(modulesList, id);
  alert('Adres IP urządzenia „' + m.name + '” zmienił się i został automatycznie zaktualizowany na ' + ((m.device || {}).ip || '—') + '.');
  postJson(itemUrl('devices', deviceIdOf(m), 'ack-ip')).then(refreshScreen).catch(alertError);
}

delegate($('screenDash'), {
  'power': powerClicked,
  'ip-notice': ackIpNotice,
  'tuya-details': openTuyaDetails,
  'monitor-details': openMonitorDetails,
  'heating-details': openHeatingDetails,
  'heating-panel': openHeatingPanel
});
$('btnScreenRefresh').addEventListener('click', refreshScreen);
