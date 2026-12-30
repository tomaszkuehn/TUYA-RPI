/* Ustawienia -> Urządzenia: skan sieci, urządzenia Tuya, import, monitory IP. */
'use strict';

var DEVICE_LOCKED_FIELDS = ['fId', 'fIp', 'fKey', 'fDp', 'fVersion'];
var CRITICAL_LABELS = { id: 'Device ID', ip: 'IP', key: 'local key', version: 'wersja protokołu', dp: 'DP' };
var editingDeviceId = null;
var manualMonitors = [];
var editingMonitorId = null;
var scanResults = [];

function setLocked(ids, locked) {
  ids.forEach(function (id) {
    $(id).disabled = locked;
    $(id).classList.toggle('locked', locked);
  });
}

/* --- urządzenia Tuya --- */

function loadConfig() {
  return api('/api/devices').then(function (j) {
    config = j.devices || [];
    renderTable('tblBody', config.map(function (d) {
      var watched = [d.monitor_ip !== false ? 'IP' : '', d.monitor_data !== false ? 'dane' : ''].filter(Boolean).join(' + ');
      return [esc(d.name), '<span class="mono">' + esc(d.id) + '</span>', '<span class="mono">' + esc(d.ip) + '</span>', esc(d.version), esc(d.dp),
        d.monitor_enabled === false ? 'wył.' : (watched || '—'),
        actButton('Edytuj', 'edit', d.id) + ' ' + actButton('Usuń', 'del', d.id, 'danger')];
    }), 'Brak zapisanych urządzeń.');
  });
}

/* editing: urządzenie jest już w konfiguracji, więc pola połączenia są zablokowane */
function openDeviceForm(dev, editing, message) {
  dev = dev || {};
  editingDeviceId = editing ? dev.id : null;
  setFields({
    fId: dev.id || '', fName: dev.name || '', fIp: dev.ip || '', fKey: dev.key || '',
    fVersion: dev.version || '3.3', fDp: dev.dp || '1', fUnlock: false,
    fMonitorIp: dev.monitor_ip !== false, fMonitorData: dev.monitor_data !== false, fMonitorEnabled: dev.monitor_enabled !== false
  });
  setLocked(DEVICE_LOCKED_FIELDS, !!editing);
  $('unlockRow').hidden = $('btnCancel').hidden = !editing;
  $('editTitle').textContent = editing ? 'Edytuj urządzenie: ' + (dev.name || dev.id) : 'Dodaj / edytuj urządzenie';
  if (message) {
    $('editFold').open = true;
    $('editCard').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
  showMsg('saveInfo', message || '', true);
}

function saveDevice() {
  var body = {
    id: $('fId').value.trim(), name: $('fName').value.trim(), ip: $('fIp').value.trim(), key: $('fKey').value.trim(),
    version: $('fVersion').value, dp: $('fDp').value.trim() || '1',
    monitor_ip: $('fMonitorIp').checked, monitor_data: $('fMonitorData').checked, monitor_enabled: $('fMonitorEnabled').checked
  };
  var old = findById(config, editingDeviceId);
  if (old) {
    var changed = Object.keys(CRITICAL_LABELS).filter(function (k) { return body[k] !== old[k]; });
    if (changed.length && !confirm('Uwaga: zmieniasz pola połączenia (' + changed.map(function (k) { return CRITICAL_LABELS[k]; }).join(', ') +
      ').\nMoże to spowodować odłączenie urządzenia od panelu. Kontynuować?')) return;
    if (body.id !== old.id && !confirm('Zmiana Device ID: stary wpis ' + old.id + ' zostanie usunięty, a nowy dodany. Kontynuować?')) return;
  }
  postJson('/api/devices', body).then(function (j) {
    if (old && body.id !== old.id) {
      return apiDelete(itemUrl('devices', old.id)).then(function () { return 'Zaktualizowano urządzenie (zmieniono Device ID).'; });
    }
    return j.updated ? 'Zaktualizowano urządzenie.' : 'Dodano urządzenie.';
  }).then(function (message) {
    openDeviceForm();
    showMsg('saveInfo', message, true);
    return loadConfig();
  }).catch(showError('saveInfo'));
}

function deleteDevice(id) {
  if (!confirm('Usunąć urządzenie ' + id + ' ?')) return;
  apiDelete(itemUrl('devices', id)).then(loadConfig).catch(alertError);
}

function importDevices() {
  postJson('/api/devices/import', { text: $('fImport').value }).then(function (j) {
    showMsg('importInfo', 'Zaimportowano: dodane ' + j.added + ', zaktualizowane ' + j.updated + '.', true);
    setFields({ fImport: '', fFile: '' });
    $('fileName').textContent = '';
    return loadConfig();
  }).catch(showError('importInfo'));
}

/* --- skan sieci --- */

function scanRow(r, i) {
  var state = r.ip_changed ? badgeHtml('ZMIENIONY IP', 'warn') + ' <span class="muted mono">było: ' + esc(r.existing_ip) + '</span>'
    : (r.configured ? badgeHtml('SKONFIGUROWANE', 'on') : badgeHtml('NOWE'));
  return [r.ip, r.gw_id || '(brak rozgłoszenia)', r.version, r.product_key, r.mac].map(esc)
    .concat(state, actButton(r.ip_changed ? 'Zaktualizuj' : (r.configured ? 'Edytuj' : 'Dodaj'), 'use', i));
}

function discover() {
  $('btnDiscover').disabled = true;
  $('scanInfo').textContent = 'Skanuję sieć (nasłuch UDP 6666/6667/7000 + TCP 6668)…';
  $('scanResults').innerHTML = '';
  api('/api/discover?seconds=5').then(function (j) {
    scanResults = j.devices || [];
    $('scanInfo').textContent = scanResults.length ? 'Znaleziono: ' + scanResults.length : 'Nie znaleziono urządzeń w sieci.';
    if (!scanResults.length) return;
    $('scanResults').innerHTML = '<div class="card"><h2>Wyniki wyszukiwania</h2><div class="tablewrap"><table><thead><tr><th>IP</th>' +
      '<th>Device ID</th><th>Wersja</th><th>Produkt</th><th>MAC</th><th>Stan</th><th></th></tr></thead><tbody id="scanTbl"></tbody></table></div></div>';
    renderTable('scanTbl', scanResults.map(scanRow), '');
  }).catch(function (e) {
    $('scanInfo').textContent = 'Błąd skanowania: ' + e.message;
  }).then(function () { $('btnDiscover').disabled = false; });
}

function useScanResult(index, btn) {
  var r = scanResults[Number(index)];
  var version = r.version === '3.4' || r.version === '3.5' ? r.version : null;
  var known = findById(config, r.existing_id || r.gw_id);
  if (!known) {
    openDeviceForm({ id: r.gw_id, name: r.name, ip: r.ip, version: version }, false, 'Uzupełnij local key i kliknij Zapisz.');
    $('fKey').focus();
    return;
  }
  if (!r.ip_changed && (!version || version === known.version)) {
    openDeviceForm(known, true, 'Konfiguracja aktualna. Możesz edytować urządzenie ręcznie.');
    return;
  }
  btn.disabled = true;
  postJson('/api/devices', { id: known.id, name: known.name, ip: r.ip, key: known.key, version: version || known.version, dp: known.dp })
    .then(loadConfig)
    .then(function () { $('scanInfo').textContent = 'Zaktualizowano „' + known.name + '” (IP ' + known.ip + ' → ' + r.ip + ').'; })
    .catch(function (e) { btn.disabled = false; alertError(e); });
}

/* --- urządzenia monitorowane tylko po IP --- */

function loadMonitors() {
  return api('/api/monitors').then(function (j) {
    manualMonitors = j.monitors || [];
    renderTable('monitorTbl', manualMonitors.map(function (m) {
      return [esc(m.name), '<span class="mono">' + esc(m.ip) + '</span>', m.method === 'tcp' ? 'TCP :' + esc(m.port) : 'Ping (ICMP)',
        actButton('Edytuj', 'edit', m.id) + ' ' + actButton('Usuń', 'del', m.id, 'danger')];
    }), 'Brak dodatkowych urządzeń monitorowanych.');
  }).catch(showError('monitorCfgInfo'));
}

function syncMonitorForm() { $('mPort').disabled = $('mMethod').value !== 'tcp'; }

function openMonitorForm(m, message) {
  editingMonitorId = m ? m.id : null;
  m = m || {};
  setFields({ mName: m.name || '', mIp: m.ip || '', mMethod: m.method || 'ping', mPort: m.port || 80 });
  $('btnSaveMonitor').textContent = editingMonitorId ? 'Zapisz zmiany' : 'Dodaj urządzenie';
  $('btnCancelMonitor').hidden = !editingMonitorId;
  syncMonitorForm();
  showMsg('monitorCfgInfo', message, true);
}

function saveMonitor() {
  var body = { name: $('mName').value.trim(), ip: $('mIp').value.trim(), method: $('mMethod').value, port: Number($('mPort').value || 80) };
  var old = findById(manualMonitors, editingMonitorId);
  if (old) { body.id = old.id; body.enabled = old.enabled; }
  postJson('/api/monitors', body).then(function (j) {
    openMonitorForm(null, j.updated ? 'Zaktualizowano urządzenie monitorowane.' : 'Dodano urządzenie monitorowane.');
    return loadMonitors();
  }).catch(showError('monitorCfgInfo'));
}

delegate($('tblBody'), {
  edit: function (id) { openDeviceForm(findById(config, id), true, 'Edytujesz urządzenie — zmień nazwę lub odblokuj pola połączenia.'); },
  del: deleteDevice
});
delegate($('scanResults'), { use: useScanResult });
delegate($('monitorTbl'), {
  edit: function (id) { openMonitorForm(findById(manualMonitors, id), 'Edytujesz urządzenie monitorowane.'); },
  del: function (id) {
    if (!confirm('Usunąć urządzenie monitorowane?')) return;
    apiDelete(itemUrl('monitors', id)).then(loadMonitors).catch(showError('monitorCfgInfo'));
  }
});
$('btnDiscover').addEventListener('click', discover);
$('btnSave').addEventListener('click', saveDevice);
$('btnClear').addEventListener('click', function () { openDeviceForm(); });
$('btnCancel').addEventListener('click', function () { openDeviceForm(); showMsg('saveInfo', 'Anulowano edycję.', true); });
$('fUnlock').addEventListener('change', function () {
  if (this.checked && !confirm('Uwaga: zmiana Device ID, local key, IP, wersji protokołu lub DP może spowodować utratę połączenia z urządzeniem.\nOdblokować te pola?')) {
    this.checked = false;
  }
  if (!this.checked) {  // ponowna blokada przywraca zapisane wartości
    var dev = findById(config, editingDeviceId);
    if (dev) setFields({ fId: dev.id, fIp: dev.ip, fKey: dev.key, fVersion: dev.version, fDp: dev.dp });
  }
  setLocked(DEVICE_LOCKED_FIELDS, !this.checked);
});
$('btnImport').addEventListener('click', importDevices);
$('fFile').addEventListener('change', function () {
  var file = this.files[0];
  if (!file) return;
  $('fileName').textContent = file.name + ' (' + file.size + ' B)';
  readFile(file, true).then(function (text) { $('fImport').value = text; importDevices(); }).catch(showError('importInfo'));
});
$('mMethod').addEventListener('change', syncMonitorForm);
$('btnSaveMonitor').addEventListener('click', saveMonitor);
$('btnCancelMonitor').addEventListener('click', function () { openMonitorForm(null, 'Anulowano edycję.'); });
