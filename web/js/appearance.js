/* Ustawienia -> Opcje i Wygląd oraz nazwa panelu w nagłówku. */
'use strict';

var HEX_COLOR = /^#[0-9a-fA-F]{6}$/;

function brightness(hex) {
  var n = parseInt(hex.slice(1), 16);
  return (0.299 * ((n >> 16) & 255) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255)) / 255;
}

function setTitle(title) {
  appearance.title = document.title = $('appTitle').value = title;
  fitTitleInput();
}

function fitTitleInput() {
  var el = $('appTitle');
  el.style.width = '1px';
  el.style.width = (Math.max(10, el.scrollWidth) + 6) + 'px';
}

/* Serwer zwraca zawsze komplet sprawdzonych ustawień. */
function applySettings(s) {
  var root = document.documentElement;
  appearance = s;
  root.className = document.body.className = s.theme === 'dark' ? '' : s.theme;
  root.style.setProperty('--accent', s.accent);
  root.style.setProperty('--accent-text', brightness(s.accent) > 0.55 ? '#06241f' : '#ffffff');
  root.style.setProperty('--ui-alpha', String(s.panel_alpha / 100));
  root.style.setProperty('--bg-image', s.background ? "url('/api/background?v=" + Date.now() + "')" : 'none');
  C_GRID = cssVar('--grid', C_GRID);
  C_AXIS = cssVar('--axis', C_AXIS);
  setFields({ fTheme: s.theme, fAccent: s.accent, fAccentHex: s.accent, fAlpha: s.panel_alpha, fClockType: s.clock_type, fSample: s.sample_seconds });
  $('fAlphaVal').textContent = s.panel_alpha + '%';
  setTitle(s.title);
  updateClocks();
}

function saveSettings(infoId, changes, message) {
  return postJson('/api/settings', changes).then(function (j) {
    applySettings(j.settings);
    showMsg(infoId, message, true);
  }).catch(showError(infoId));
}

$('btnSaveSettings').addEventListener('click', function () {
  var seconds = Math.round(Number($('fSample').value));
  saveSettings('settingsInfo', { sample_seconds: seconds }, 'Zapisano: próbkowanie co ' + seconds + ' s.');
});
$('btnSaveAppearance').addEventListener('click', function () {
  saveSettings('appearanceInfo', {
    theme: $('fTheme').value, accent: $('fAccentHex').value.trim(), panel_alpha: Number($('fAlpha').value), clock_type: $('fClockType').value
  }, 'Zapisano wygląd.');
});
$('fAccent').addEventListener('input', function () { $('fAccentHex').value = this.value; });
$('fAccentHex').addEventListener('input', function () { if (HEX_COLOR.test(this.value.trim())) $('fAccent').value = this.value.trim(); });
$('fAlpha').addEventListener('input', function () {
  $('fAlphaVal').textContent = this.value + '%';
  document.documentElement.style.setProperty('--ui-alpha', String(this.value / 100));
});
$('fBgFile').addEventListener('change', function () {
  var input = this, file = this.files[0];
  if (!file) return;
  imageDataUrl(file, function () { showMsg('appearanceInfo', 'Plik za duży — konwertuję obrazek…', true); })
    .then(function (dataUrl) { return postJson('/api/background', { data: dataUrl }); })
    .then(function (j) { applySettings(j.settings); showMsg('appearanceInfo', 'Zapisano tło (' + file.name + ').', true); })
    .catch(showError('appearanceInfo'))
    .then(function () { input.value = ''; });
});
$('btnRemoveBg').addEventListener('click', function () {
  if (!confirm('Usunąć obrazek tła?')) return;
  apiDelete('/api/background')
    .then(function (j) { applySettings(j.settings); showMsg('appearanceInfo', 'Usunięto tło.', true); })
    .catch(showError('appearanceInfo'));
});
$('appTitle').addEventListener('input', fitTitleInput);
$('appTitle').addEventListener('keydown', function (e) { if (e.key === 'Enter') this.blur(); });
$('appTitle').addEventListener('change', function () {
  var title = this.value.trim(), old = appearance.title;
  if (!title) { setTitle(old); return; }
  postJson('/api/settings', { title: title }).then(function (j) { setTitle(j.settings.title); }).catch(function () { setTitle(old); });
});
