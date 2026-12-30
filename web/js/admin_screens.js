/* Ustawienia -> Ekrany. */
'use strict';

var CONTROL_SCREEN = 'screen-control';
var editingScreenId = null;

function openScreenForm(s, message) {
  editingScreenId = s ? s.id : null;
  $('scrName').value = s ? s.name : '';
  var selected = s ? s.modules : [];
  $('scrModulesBox').innerHTML = modulesList.map(function (m) {
    return '<label><input type="checkbox" class="scr-mod" value="' + esc(m.id) + '"' + (selected.indexOf(m.id) >= 0 ? ' checked' : '') + '> ' +
      esc(m.name) + ' <span class="muted">(' + esc(MODULE_TYPES[m.type] || m.type) + ')</span></label>';
  }).join('') || '<span class="muted">Brak modułów — dodaj moduł w zakładce Moduły.</span>';
  $('btnSaveScreen').textContent = s ? 'Zapisz zmiany' : 'Zapisz ekran';
  $('btnCancelScreen').hidden = !s;
  showMsg('scrInfo', message, true);
}

function loadScreensAdmin(message) {
  return Promise.all([loadModules(false), loadScreens()]).then(function () {
    renderTable('screensTbl', screensList.map(function (s) {
      var control = s.id === CONTROL_SCREEN;
      return ['<b>' + esc(s.name) + '</b>' + (control ? ' ' + badgeHtml('KONTROLA', 'online') : ''),
        esc(s.modules.map(moduleName).join(', ') || '—'),
        actButton('Edytuj', 'edit', s.id) + (control ? '' : ' ' + actButton('Usuń', 'del', s.id, 'danger'))];
    }), 'Brak zdefiniowanych ekranów.');
    openScreenForm(null, message);
  }).catch(showError('scrInfo'));
}

function saveScreen() {
  var ids = checkedValues('.scr-mod');
  var old = findById(screensList, editingScreenId);
  if (old) {  // zachowaj dotychczasową kolejność kafelków, nowe dodaj na końcu
    var kept = old.modules.filter(function (id) { return ids.indexOf(id) >= 0; });
    ids = kept.concat(ids.filter(function (id) { return kept.indexOf(id) < 0; }));
  }
  var body = { name: $('scrName').value.trim(), modules: ids };
  if (old) body.id = old.id;
  postJson('/api/screens', body)
    .then(function (j) { return loadScreensAdmin(j.updated ? 'Zaktualizowano ekran.' : 'Dodano ekran.'); })
    .catch(showError('scrInfo'));
}

delegate($('screensTbl'), {
  edit: function (id) { openScreenForm(findById(screensList, id), 'Edytujesz ekran.'); },
  del: function (id) {
    if (!confirm('Usunąć ekran?')) return;
    apiDelete(itemUrl('screens', id)).then(function () { return loadScreensAdmin('Usunięto ekran.'); }).catch(showError('scrInfo'));
  }
});
$('btnSaveScreen').addEventListener('click', saveScreen);
$('btnCancelScreen').addEventListener('click', function () { openScreenForm(null, 'Anulowano edycję.'); });
