/* Start panelu, zakładki, menu i odświeżanie. */
'use strict';

var ADMIN_TABS = {
  Modules: function () { return loadConfig().then(loadModulesAdmin).then(function () { openModuleForm(); }); },
  Actions: function () { return loadActionsAdmin(); },
  Screens: function () { return loadScreensAdmin(); },
  Devices: function () { return Promise.all([loadConfig(), loadMonitors()]); },
  Options: null,
  Appearance: null
};
var adminTab = 'Devices';

function showView(which) {
  currentTab = which;
  $('viewScreens').hidden = which !== 'screens';
  $('viewAdmin').hidden = which !== 'admin';
  $('tabAdmin').className = which === 'admin' ? 'active' : '';
  setMenu(false);
  renderMenu();
  if (which === 'admin') showAdminTab(adminTab); else showScreen();
}

function showAdminTab(which) {
  adminTab = which;
  Object.keys(ADMIN_TABS).forEach(function (name) {
    $('adminTab' + name).classList.toggle('active', name === which);
    $('adminPanel' + name).hidden = name !== which;
  });
  if (ADMIN_TABS[which]) ADMIN_TABS[which]().catch(alertError);
}

function openScreen(slug) {
  var path = '/' + encodeURIComponent(slug);
  if (window.location.pathname !== path) history.pushState(null, '', path);
  showView('screens');
}

function setMenu(open) {
  $('menuDrop').hidden = !open;
  $('btnMenu').classList.toggle('open', open);
}

function loadProblems() {
  return api('/api/problems').then(function (j) {
    $('warnBadge').hidden = !j.problems.length;
    $('warnCount').textContent = j.problems.length;
    $('warnBadge').title = 'Problemy w działaniu systemu (' + j.problems.length + '):\n' +
      j.problems.map(function (p) { return '• ' + p.title; }).join('\n');
  }).catch(function () { /* brak połączenia pokazuje już odświeżanie ekranu */ });
}

function whenVisible(fn) { return function () { if (!document.hidden) fn(); }; }

Object.keys(ADMIN_TABS).forEach(function (name) {
  $('adminTab' + name).addEventListener('click', function () { showAdminTab(name); });
});
$('tabAdmin').addEventListener('click', function () { showView('admin'); });
delegate($('menuScreens'), { open: openScreen });
document.addEventListener('click', function (e) {
  if (e.target.closest('#btnMenu, #warnBadge')) setMenu($('menuDrop').hidden);
  else if (!e.target.closest('#menuDrop')) setMenu(false);
});
document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closeModal(); });
window.addEventListener('popstate', function () { showView('screens'); });

var resizeTimer = null;
window.addEventListener('resize', function () {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(function () { if (currentTab === 'screens') applyLayout(); }, 200);
});

api('/api/settings').then(function (j) { applySettings(j.settings); }).catch(alertError);
api('/api/health').then(function (j) { $('appVersion').textContent = 'v' + j.version; }).catch(function () { /* tylko etykieta */ });
showView('screens');
loadProblems();
setInterval(updateClocks, 1000);
setInterval(whenVisible(function () { if (currentTab === 'screens') refreshScreen(); }), 5000);
setInterval(whenVisible(loadProblems), 10000);
