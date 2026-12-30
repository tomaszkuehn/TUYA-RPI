/* Ustawienia -> Akcje (automatyzacje). */
'use strict';

var DAY_NAMES = ['Pon', 'Wt', 'Śr', 'Czw', 'Pt', 'Sob', 'Nd'];
var OPERATOR_NAMES = { eq: '=', ne: '!=', gt: '>', lt: '<', ge: '>=', le: '<=', truthy: 'jest prawdziwe', falsy: 'jest fałszywe' };
var ACTION_NAMES = { on: 'włącz', off: 'wyłącz', toggle: 'przełącz' };
var MODULE_FIELDS = {
  tuya: ['online', 'on', 'power_w', 'voltage_v', 'current_a', 'energy_kwh'],
  devmon: ['ip_state', 'ip_ok', 'sample_ok', 'problem', 'online', 'power_w'],
  ipmon: ['ip_state', 'ip_ok', 'ip_ms', 'problem', 'method'],
  clock: ['time', 'hour', 'minute', 'weekday'],
  heating: ['online', 'temp_c', 'heating', 'heat_on_c', 'heat_off_c'],
  monstatus: ['ok', 'problems', 'problem'],
  photo: ['ok', 'problem'],
  camera: ['ok', 'problem']
};
var YES_NO = [['true', 'true'], ['false', 'false']];
var FIELD_ENUMS = {
  on: [['true', 'true (włączone)'], ['false', 'false (wyłączone)']],
  online: YES_NO, ok: YES_NO, ip_ok: YES_NO, sample_ok: YES_NO,
  problem: [['true', 'true (problem)'], ['false', 'false (brak problemu)']],
  heating: [['true', 'true (grzanie)'], ['false', 'false']],
  ip_state: ['ok', 'pending', 'retry', 'fail', 'disabled'].map(function (v) { return [v, v]; }),
  method: [['ping', 'ping'], ['tcp', 'tcp']],
  weekday: DAY_NAMES.map(function (name, i) { return [String(i), i + ' - ' + name]; })
};
var FIELD_HINTS = {
  power_w: ['0', '10', '50', '100', '500', '1000'], voltage_v: ['200', '216', '230', '240'],
  current_a: ['0', '0.5', '1', '5', '10'], energy_kwh: ['0', '0.5', '1', '5', '10'], ip_ms: ['100', '500', '1000', '2000'],
  temp_c: ['16', '18', '20', '22', '24'], heat_on_c: ['18', '20', '22'], heat_off_c: ['16', '18', '20'],
  hour: ['0', '6', '12', '18', '23'], minute: ['0', '15', '30', '45'], time: ['07:00', '12:00', '18:00', '22:00']
};
var actionsList = [];
var editingActionId = null;

/* Pole wartości zależy od wybranego pola stanu: lista, tekst z podpowiedziami albo nic. */
function syncActValue() {
  var field = $('actField').value, options = FIELD_ENUMS[field];
  var needed = $('actOp').value !== 'truthy' && $('actOp').value !== 'falsy';
  $('actValue').hidden = !needed || !!options;
  $('actValueSel').hidden = !needed || !options;
  $('actValueHint').textContent = needed ? '' : 'Operator nie wymaga wartości';
  if (options) {
    fillSelect($('actValueSel'), options, '', $('actValue').value);
    $('actValue').value = $('actValueSel').value;
    return;
  }
  var current = ((findById(modulesList, $('actSource').value) || {}).state || {})[field];
  var hints = (FIELD_HINTS[field] || []).slice();
  if (!isNil(current) && hints.indexOf(String(current)) < 0) hints.unshift(String(current));
  $('actValueList').innerHTML = hints.map(function (v) { return '<option value="' + esc(v) + '"></option>'; }).join('');
}

function fillActFields(selected) {
  var source = findById(modulesList, $('actSource').value) || {};
  fillSelect($('actField'), (MODULE_FIELDS[source.type] || []).map(function (f) { return [f, f]; }), '(brak pól stanu)', selected);
  syncActValue();
}

function syncActForm() {
  $('actStateFields').hidden = $('actTriggerType').value !== 'state';
  $('actTimeFields').hidden = $('actTriggerType').value !== 'time';
}

function openActionForm(a, message) {
  editingActionId = a ? a.id : null;
  a = a || {};
  var trig = a.trigger || {}, op = (a.actions || [])[0] || {};
  var tuya = modulesList.filter(function (m) { return m.type === 'tuya'; });
  fillSelect($('actSource'), modulesList.map(function (m) { return [m.id, m.name + ' (' + (MODULE_TYPES[m.type] || m.type) + ')']; }), '(brak modułów)', trig.module_id);
  fillSelect($('actTarget'), tuya.map(function (m) { return [m.id, m.name]; }), '(brak modułów Tuya)', op.module_id);
  setFields({
    actName: a.name || '', actEnabled: a.enabled !== false, actTriggerType: trig.type || 'state', actOp: trig.op || 'eq',
    actValue: isNil(trig.value) ? '' : String(trig.value), actAt: trig.at || '07:00',
    actAction: op.action || 'on', actDelay: a.delay_seconds || 0
  });
  each(document, '.act-day', function (el) { el.checked = !trig.days || trig.days.indexOf(Number(el.value)) >= 0; });
  fillActFields(trig.field);
  syncActForm();
  $('btnSaveAction').textContent = editingActionId ? 'Zapisz zmiany' : 'Zapisz akcję';
  $('btnCancelAction').hidden = !editingActionId;
  showMsg('actInfo', message, true);
}

function describeTrigger(t) {
  if (t.type === 'time') return 'Czas: ' + (t.days || []).map(function (d) { return DAY_NAMES[d]; }).join(', ') + ' o ' + t.at;
  var value = t.op === 'truthy' || t.op === 'falsy' || isNil(t.value) ? '' : ' ' + t.value;
  return 'Stan: ' + moduleName(t.module_id) + ' · ' + t.field + ' ' + (OPERATOR_NAMES[t.op] || t.op) + value;
}

function describeAction(a) {
  var parts = (a.actions || []).map(function (x) { return moduleName(x.module_id) + ': ' + (ACTION_NAMES[x.action] || x.action); });
  if (a.delay_seconds > 0) parts.push('po ' + a.delay_seconds + ' s');
  return parts.join('; ');
}

function loadActionsAdmin(message) {
  return Promise.all([loadModules(false), api('/api/actions')]).then(function (res) {
    actionsList = res[1].actions || [];
    renderTable('actionsTbl', actionsList.map(function (a) {
      return ['<b>' + esc(a.name) + '</b>', esc(describeTrigger(a.trigger || {})), esc(describeAction(a)),
        a.enabled !== false ? badgeHtml('WŁĄCZONA', 'online') : badgeHtml('WYŁĄCZONA', 'off'),
        actButton('Edytuj', 'edit', a.id) + ' ' + actButton('Usuń', 'del', a.id, 'danger')];
    }), 'Brak zdefiniowanych akcji.');
    openActionForm(null, message);
  }).catch(showError('actInfo'));
}

function saveAction() {
  var old = findById(actionsList, editingActionId);
  var operation = { module_id: $('actTarget').value, action: $('actAction').value };
  var body = {
    name: $('actName').value.trim(), enabled: $('actEnabled').checked, delay_seconds: Number($('actDelay').value || 0),
    // Formularz pokazuje pierwszą operację; kolejne (dodane przez API) zostają bez zmian.
    actions: [operation].concat(old ? (old.actions || []).slice(1) : [])
  };
  if (old) body.id = old.id;
  body.trigger = $('actTriggerType').value === 'time'
    ? { type: 'time', at: $('actAt').value, days: checkedValues('.act-day').map(Number) }
    : { type: 'state', module_id: $('actSource').value, field: $('actField').value, op: $('actOp').value, value: $('actValue').value };
  postJson('/api/actions', body)
    .then(function (j) { return loadActionsAdmin(j.updated ? 'Zaktualizowano akcję.' : 'Dodano akcję.'); })
    .catch(showError('actInfo'));
}

delegate($('actionsTbl'), {
  edit: function (id) { openActionForm(findById(actionsList, id), 'Edytujesz akcję.'); },
  del: function (id) {
    if (!confirm('Usunąć akcję?')) return;
    apiDelete(itemUrl('actions', id)).then(function () { return loadActionsAdmin('Usunięto akcję.'); }).catch(showError('actInfo'));
  }
});
$('actTriggerType').addEventListener('change', syncActForm);
$('actSource').addEventListener('change', function () { fillActFields(); });
$('actField').addEventListener('change', syncActValue);
$('actOp').addEventListener('change', syncActValue);
$('actValueSel').addEventListener('change', function () { $('actValue').value = this.value; });
$('btnSaveAction').addEventListener('click', saveAction);
$('btnCancelAction').addEventListener('click', function () { openActionForm(null, 'Anulowano edycję.'); });
