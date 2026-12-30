/* Ustawienia -> Moduły. */
'use strict';

var MODULE_TYPES = {
  tuya: 'Urządzenie Tuya', devmon: 'Monitoring Tuya', ipmon: 'Monitoring IP', clock: 'Zegar', heating: 'Ogrzewanie',
  monstatus: 'Status monitoringu', photo: 'Zdjęcie', camera: 'Podgląd kamery'
};
var MODULE_SECTIONS = { tuya: 'modTuyaFields', ipmon: 'modIpFields', devmon: 'modDevMonFields', photo: 'modPhotoFields', camera: 'modCameraFields' };
var MODULE_LOCKED_FIELDS = ['modDevId', 'modDevIp', 'modDevKey', 'modDevVersion', 'modDevDp'];
var editingModule = null;

function moduleName(id) { return (findById(modulesList, id) || { name: id }).name; }

function setTuyaFields(dev) {
  setFields({ modDevId: dev.id || '', modDevIp: dev.ip || '', modDevKey: dev.key || '', modDevVersion: dev.version || '3.3', modDevDp: dev.dp || '1' });
}

function syncModuleForm() {
  var type = $('modType').value;
  Object.keys(MODULE_SECTIONS).forEach(function (t) { $(MODULE_SECTIONS[t]).hidden = t !== type; });
  var editingTuya = !!editingModule && type === 'tuya';
  $('modTuyaUnlockWrap').hidden = !editingTuya;
  setLocked(MODULE_LOCKED_FIELDS, editingTuya && !$('modDevUnlock').checked);
  $('modPort').disabled = $('modMethod').value !== 'tcp';
}

function setPhotoPreview(src) {
  $('modPhotoPreview').hidden = !src;
  if (src) $('modPhotoPreviewImg').src = src; else $('modPhotoPreviewImg').removeAttribute('src');
}

function savedPhotoUrl() {
  var photo = $('modPhotoValue').value;
  return photo ? itemUrl('photos', photo) : '';
}

/* Wypełnia formularz danymi modułu (edycja) albo wartościami domyślnymi (nowy moduł). */
function openModuleForm(m, message) {
  editingModule = m || null;
  m = m || { type: 'tuya', name: '' };
  var cfg = m.config || {}, dev = m.device || {}, mon = m.monitor || {};
  setFields({
    modType: m.type, modName: m.name, modDevUnlock: false,
    modIp: mon.ip || '', modMethod: mon.method || 'ping', modPort: mon.port || 80,
    modMonIp: dev.monitor_ip !== false, modMonData: dev.monitor_data !== false, modMonEnabled: dev.monitor_enabled !== false,
    modPhotoValue: cfg.photo || '', modPhotoFile: '', modPhotoFit: m.type === 'photo' && cfg.fit || 'cover', modPhotoRemove: false,
    modCamUrl: cfg.url || '', modCamRefresh: cfg.refresh || 0, modCamFit: m.type === 'camera' && cfg.fit || 'cover'
  });
  setTuyaFields(dev);
  setPhotoPreview(savedPhotoUrl());
  fillSelect($('modDevMonSelect'), config.map(function (d) { return [d.id, d.name + ' (' + d.ip + ')']; }), '(brak urządzeń Tuya)', cfg.device_id || '');
  $('modType').disabled = !!editingModule;
  $('btnSaveModule').textContent = editingModule ? 'Zapisz zmiany' : 'Zapisz moduł';
  $('btnCancelModule').hidden = !editingModule;
  syncModuleForm();
  showMsg('modInfo', message, true);
}

function loadModulesAdmin() {
  return loadModules(false).then(function () {
    renderTable('modulesTbl', modulesList.map(function (m) {
      return ['<b>' + esc(m.name) + '</b>', esc(MODULE_TYPES[m.type] || m.type), '<span class="mono">' + esc(m.id) + '</span>',
        '<label class="mon-switch" title="Włącz/wyłącz moduł"><input type="checkbox" data-do="enable" data-id="' + esc(m.id) + '"' +
          (m.enabled !== false ? ' checked' : '') + '><span></span></label>',
        actButton('Edytuj', 'edit', m.id) + ' ' + actButton('Usuń', 'del', m.id, 'danger')];
    }), 'Brak modułów.');
  }).catch(showError('modInfo'));
}

/* Odczytuje z formularza konfigurację modułu danego typu. */
var MODULE_READERS = {
  tuya: function () {
    var old = editingModule && !$('modDevUnlock').checked ? editingModule.device : null;
    if (old) return { id: old.id, ip: old.ip, key: old.key, version: old.version, dp: old.dp };
    return {
      id: $('modDevId').value.trim(), ip: $('modDevIp').value.trim(), key: $('modDevKey').value.trim(),
      version: $('modDevVersion').value, dp: $('modDevDp').value.trim() || '1'
    };
  },
  ipmon: function () {
    var old = editingModule && editingModule.monitor || {};
    return { id: old.id, enabled: old.enabled, ip: $('modIp').value.trim(), method: $('modMethod').value, port: Number($('modPort').value || 80) };
  },
  devmon: function () {
    return {
      device_id: $('modDevMonSelect').value, monitor_ip: $('modMonIp').checked,
      monitor_data: $('modMonData').checked, monitor_enabled: $('modMonEnabled').checked
    };
  },
  photo: function () { return { photo: $('modPhotoRemove').checked ? '' : $('modPhotoValue').value, fit: $('modPhotoFit').value }; },
  camera: function () { return { url: $('modCamUrl').value.trim(), refresh: Number($('modCamRefresh').value) || 0, fit: $('modCamFit').value }; }
};

function uploadChosenPhoto() {
  var file = $('modType').value === 'photo' && $('modPhotoFile').files[0];
  if (!file || $('modPhotoRemove').checked) return Promise.resolve();
  showMsg('modInfo', 'Przesyłam zdjęcie…', true);
  return imageDataUrl(file)
    .then(function (dataUrl) { return postJson('/api/photos', { data: dataUrl }); })
    .then(function (j) { setFields({ modPhotoValue: j.photo, modPhotoFile: '' }); });
}

function saveModule() {
  $('btnSaveModule').disabled = true;
  uploadChosenPhoto().then(function () {
    var type = $('modType').value, name = $('modName').value.trim();
    var body = { type: type, name: name, config: MODULE_READERS[type] ? MODULE_READERS[type]() : {} };
    if (type === 'tuya' || type === 'ipmon') body.config.name = name;
    if (editingModule) body.id = editingModule.id;
    return postJson('/api/modules', body);
  }).then(function (j) {
    return Promise.all([loadModulesAdmin(), loadConfig(), loadMonitors()]).then(function () {
      openModuleForm(null, j.updated ? 'Zaktualizowano moduł.' : 'Dodano moduł.');
    });
  }).catch(showError('modInfo')).then(function () { $('btnSaveModule').disabled = false; });
}

delegate($('modulesTbl'), {
  edit: function (id) {
    openModuleForm(findById(modulesList, id), 'Edytujesz moduł.');
    $('adminPanelModules').scrollIntoView({ behavior: 'smooth', block: 'start' });
  },
  del: function (id) {
    if (!confirm('Usunąć moduł "' + moduleName(id) + '" z systemu? (konfiguracja urządzenia pozostanie w Ustawieniach)')) return;
    apiDelete(itemUrl('modules', id)).then(function () {
      if (editingModule && editingModule.id === id) openModuleForm();
      return loadModulesAdmin();
    }).catch(showError('modInfo'));
  },
  enable: function (id, box) {
    postJson(itemUrl('modules', id, 'enabled'), { enabled: box.checked }).then(loadModulesAdmin).then(loadConfig).catch(showError('modInfo'));
  }
});
$('modType').addEventListener('change', syncModuleForm);
$('modMethod').addEventListener('change', syncModuleForm);
$('modDevUnlock').addEventListener('change', function () {
  if (!this.checked && editingModule) setTuyaFields(editingModule.device || {});
  syncModuleForm();
});
$('modPhotoFile').addEventListener('change', function () {
  $('modPhotoRemove').checked = false;
  if (!this.files[0]) { setPhotoPreview(savedPhotoUrl()); return; }
  readFile(this.files[0]).then(setPhotoPreview).catch(showError('modInfo'));
});
$('modPhotoRemove').addEventListener('change', function () {
  if (this.checked) $('modPhotoFile').value = '';
  setPhotoPreview(this.checked ? '' : savedPhotoUrl());
});
$('btnNewModule').addEventListener('click', function () { openModuleForm(null, 'Nowy moduł — wybierz typ.'); $('modType').focus(); });
$('btnSaveModule').addEventListener('click', saveModule);
$('btnCancelModule').addEventListener('click', function () { openModuleForm(null, 'Anulowano edycję.'); });
