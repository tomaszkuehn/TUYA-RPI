/* Okna szczegółów: pomiary urządzenia, ogrzewanie, monitoring. */
'use strict';

var RANGES = [[1, '1 h'], [6, '6 h'], [24, '24 h'], [168, '7 dni']];

function chartHtml(titleHtml, name, cls) {
  return '<div class="chartwrap"><div class="chartlbl">' + titleHtml + '</div>' +
    '<canvas class="' + (cls || 'chart') + '" data-chart="' + name + '"></canvas></div>';
}

function statHtml(label, value) { return '<span>' + label + ': <b>' + esc(value) + '</b></span>'; }
function openHeatingPanel() { window.open(location.protocol + '//' + location.hostname + '/tmp.html', '_blank'); }

function deviceIdOf(m) { return (m.config || {}).device_id; }

/* --- urządzenie Tuya --- */

function drawHistoryCharts(root, hist) {
  function canvas(name) { return root.querySelector('[data-chart="' + name + '"]'); }
  var samples = hist.samples, t0 = hist.start, t1 = hist.now;
  var volts = averageSeries(samples, 3, Math.max(300, (t1 - t0) / 60), t0, t1);
  drawLine(canvas('power'), samples, 2, '#2dd4bf', 'W', 1, t0, t1);
  drawLine(canvas('voltage'), volts, 3, '#fbbf24', 'V', 1, t0, t1);
  drawLine(canvas('current'), samples, 4, '#a78bfa', 'A', 3, t0, t1);
  drawEnergyBars(canvas('energy'), hist.energy_range.buckets, t0, root.querySelector('.energyinfo'), hist.energy_range.bucket_seconds);
  drawHourly(canvas('hourly'), hist.hourly, hist.hourly_start, root.querySelector('.chartinfo'), hist.energy_hourly, hist.load_hourly);
}

function openTuyaDetails(mid) {
  var m = findById(modulesList, mid);
  var id = deviceIdOf(m), dev = m.device || {}, hours = 24;
  var ov = openModal(esc(m.name) + ' — szczegóły',
    '<div class="muted">' + esc(dev.name || m.name) + (dev.ip ? ' · ' + esc(dev.ip) : '') + '</div>' +
    '<div class="bigchart-stats"><span>Licznik energii: <b data-counter>—</b> <span class="muted" data-counter-since></span></span>' +
      '<button class="range" type="button" data-do="reset">Wyzeruj licznik kWh</button></div>' +
    '<div class="chartctl"><span class="muted">Zakres:</span>' +
      RANGES.map(function (r) { return '<button class="range" type="button" data-do="range" data-id="' + r[0] + '">' + r[1] + '</button>'; }).join('') +
      '<span class="chartinfo muted"></span></div>' +
    chartHtml('Moc (W)', 'power') +
    chartHtml('Napięcie (V) — wartości uśrednione', 'voltage') +
    chartHtml('Prąd (A)', 'current') +
    chartHtml('Energia — zużycie w wybranym zakresie (kWh) <span class="energyinfo muted"></span>', 'energy') +
    chartHtml('Włączony / wyłączony — ostatnie 24 h <span class="legend-on">■ włączony</span> <span class="legend-energy">▮ pobór energii (czas)</span>', 'hourly', 'hourly'));

  function load() {
    each(ov, '[data-do="range"]', function (b) { b.classList.toggle('active', Number(b.getAttribute('data-id')) === hours); });
    var asked = hours;
    return api(itemUrl('devices', id, 'history') + '?hours=' + hours).then(function (hist) {
      if ($('detailModal') !== ov || asked !== hours) return;
      drawHistoryCharts(ov, hist);
      ov.querySelector('[data-counter]').textContent = fmt(hist.energy.kwh, 'kWh', 3);
      var since = hist.energy.reset_at ? new Date(hist.energy.reset_at * 1000) : null;
      ov.querySelector('[data-counter-since]').textContent = since ? 'od ' + dayText(since) + '.' + since.getFullYear() + ' ' + timeText(since) : '';
    }).catch(function (e) { ov.querySelector('.chartinfo').textContent = 'Błąd: ' + e.message; });
  }
  delegate(ov, {
    range: function (value) { hours = Number(value); load(); },
    reset: function (_, btn) {
      if (!confirm('Wyzerować licznik energii (kWh) dla „' + m.name + '”?')) return;
      btn.disabled = true;
      postJson(itemUrl('devices', id, 'reset-energy')).then(load).then(refreshScreen).catch(alertError)
        .then(function () { btn.disabled = false; });
    }
  });
  load();
}

/* --- ogrzewanie --- */

function openHeatingDetails() {
  api('/api/heating').then(function (d) {
    var on = fmt(d.heat_on_c, '°C', 1), off = fmt(d.heat_off_c, '°C', 1);
    var ov = openModal('Ogrzewanie — szczegóły',
      '<div class="bigchart-stats">' +
        statHtml('Temperatura', fmt(d.temp_c, '°C', 1)) + statHtml('Grzanie', d.heating ? 'WŁĄCZONE' : 'WYŁĄCZONE') +
        statHtml('Załączenie', on) + statHtml('Wyłączenie', off) +
        statHtml('Korekta', d.online ? (d.temp_shift_c >= 0 ? '+' : '') + fmt(d.temp_shift_c, '°C', 2) : '—') + '</div>' +
      chartHtml('Temperatura (24 h) — <span class="muted" data-info="temp"></span>', 'temp') +
      chartHtml('Grzanie (24 h) — <span class="muted" data-info="bars"></span>', 'bars', 'hourly') +
      '<div class="toolbar" style="margin:14px 0 0">' + actButton('Panel ogrzewania ›', 'panel', '') + '</div>');
    delegate(ov, { panel: openHeatingPanel });

    var tEnd = Math.floor(Date.now() / 60000) * 60;
    var tStart = tEnd - Math.max(1, d.temp_arr.length - 1) * 60;
    var samples = [];
    d.temp_arr.forEach(function (raw, i) {
      if (raw > 500 && raw < 6000) samples.push([tStart + i * 60, 0, raw / 100]);
    });
    var hlines = [];
    if (!isNil(d.heat_on_c)) hlines.push({ v: d.heat_on_c, color: '#22c55e', label: 'załącz ' + on });
    if (!isNil(d.heat_off_c)) hlines.push({ v: d.heat_off_c, color: '#f87171', label: 'wyłącz ' + off });
    drawLine(ov.querySelector('[data-chart="temp"]'), samples, 2, '#f97316', '°C', 1, tStart, tEnd, { hlines: hlines });
    drawHeatBars(ov.querySelector('[data-chart="bars"]'), d.heat_arr, ov.querySelector('[data-info="bars"]'));
    ov.querySelector('[data-info="temp"]').textContent = !samples.length ? 'brak danych' :
      ['teraz ' + fmt(samples[samples.length - 1][2], '°C', 1), 'zakres ' + on + ' – ' + off]
        .concat(d.manual_stop ? 'ZATRZYMANE' : [], d.manual_pause ? 'PAUZA' : [], d.manual_run ? 'RĘCZNY' : []).join(' · ');
  }).catch(alertError);
}

/* --- monitoring --- */

function hourlyMonitorTable(avail, lat) {
  var rows = avail.buckets.map(function (av, i) {
    if (isNil(av)) return '';
    return '<tr><td class="mono">' + hourLabel(i) + '–' + hourLabel(i + 1) + '</td><td class="num">' + av + '%</td><td class="num">' +
      avail.counts[i] + '</td><td class="num">' + (isNil(lat.buckets[i]) ? '—' : lat.buckets[i]) + '</td><td class="num">' + lat.counts[i] + '</td></tr>';
  });
  return '<div class="bigchart-wrap"><div class="bigchart-title">Szczegóły godzinowe</div><table class="bigchart-table"><thead><tr>' +
    '<th>Godzina</th><th class="num">Dostępność</th><th class="num">Testy</th><th class="num">Śr. czas [ms]</th><th class="num">Pomiary</th>' +
    '</tr></thead><tbody>' + rows.join('') + '</tbody></table></div>';
}

function openMonitorDetails(mid) {
  var m = findById(modulesList, mid);
  api('/api/monitor').then(function (j) {
    var rec = m.type === 'devmon' ? findById(j.devices, deviceIdOf(m)) : findById(j.manual, m.config.monitor_id);
    if (!rec || !rec.avail) { alert('Monitoring jest wyłączony albo nie ma jeszcze danych.'); return; }
    var avail = rec.avail, lat = rec.latency;
    var how = m.type === 'devmon' ? 'Urządzenie Tuya' + (rec.monitor_ip ? ' — ping' : '') + (rec.monitor_data ? ' — dane/pomiary' : '')
      : (rec.method === 'tcp' ? 'TCP port ' + rec.port : 'Ping (ICMP)');
    var ov = openModal(esc(m.name) + ' <span class="muted mono">' + esc(rec.ip) + '</span>',
      '<div class="muted">' + esc(how) + '</div>' +
      '<div class="bigchart-wrap"><div class="bigchart-title">Dostępność — ostatnie 24 h</div><canvas class="bigchart" data-chart="avail"></canvas>' +
        '<div class="bigchart-stats">' + statHtml('Dostępność', isNil(avail.pct) ? '—' : avail.pct + '%') +
        statHtml('Testy', avail.checks) + statHtml('Udane', avail.ok_count) + '</div></div>' +
      '<div class="bigchart-wrap"><div class="bigchart-title">Średni czas odpowiedzi — ostatnie 24 h</div><canvas class="bigchart" data-chart="lat"></canvas>' +
        '<div class="bigchart-stats">' + statHtml('Średnia', fmt(lat.avg_ms, 'ms', 1)) + statHtml('Min', fmt(lat.min_ms, 'ms', 1)) +
        statHtml('Max', fmt(lat.max_ms, 'ms', 1)) + statHtml('Pomiary', lat.checks) + '</div></div>' +
      hourlyMonitorTable(avail, lat));
    drawAvailability(ov.querySelector('[data-chart="avail"]'), avail);
    drawLatency(ov.querySelector('[data-chart="lat"]'), lat);
  }).catch(alertError);
}
