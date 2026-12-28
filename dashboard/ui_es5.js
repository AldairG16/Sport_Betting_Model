// ============================================================
// Dashboard JS — ES5 universal (compatible con cualquier navegador)
// v2.0.0 (22-oct-26): partidos, equipos y gráficas. El dueño: "necesito un
// mejor dashboard, que sea entendible, sin tanto texto innecesario… quiero
// ver solo los partidos, equipos, gráficas y los partidos anteriores desde
// septiembre y los próximos". Poco texto: barras, iconos y tooltips.
// ============================================================

function _storeGet(key, dflt){ try { return localStorage.getItem(key) || dflt; } catch(e){ return dflt; } }
function _storeSet(key, val){ try { localStorage.setItem(key, val); } catch(e){} }
window.onerror = function(msg, src, line){
  var e = document.getElementById('err');
  e.style.display = 'block';
  e.textContent = '⚠️ Error interno: ' + msg + ' (línea ' + line + ')';
};

// ── Helpers ──
function el(id){ return document.getElementById(id); }
function esc(s){ return String(s === null || s === undefined ? '' : s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;'); }
// la ganancia a 1 unidad dicha apostando 50 a cada uno (el dueño, 8-nov-26: "todo a 50"; decía +0.45u)
// v2.20.0 (30-nov-26), el dueño: "veo que los cálculos son con 50 pesos, pero dentro del dashboard
// hazme diferentes resultados de cómo iríamos si le hubiéramos metido 100, 250, 500 y mil pesos".
// La misma cantidad en cada uno: todo escala igual. Se elige en el encabezado y se recuerda.
var STAKES = [50, 100, 250, 500, 1000];
var STAKE = +_storeGet('stake', '50');
if (STAKES.indexOf(STAKE) < 0) STAKE = 50;
// sin el ruido del decimal (-0.55 × 50 = -27.500000000000004 → -27), como telegram_reports.money
function signed(n){ n = Math.round(Math.round((n || 0) * 1e6) / 1e6) || 0; return (n > 0 ? '+' : '') + n.toLocaleString('es-MX'); }   // || 0: sin "-0"
function stakeTxt(v){ return (v === undefined ? STAKE : v).toLocaleString('es-MX'); }
function money(v){ return signed((v || 0) * STAKE); }
function staked(list){ var o = []; for (var i = 0; i < list.length; i++) o.push(list[i] === null || list[i] === undefined ? null : Math.round(list[i] * STAKE)); return o; }
function p100(v){ return v === null || v === undefined ? '—' : Math.round(v * 100) + '%'; }
function p2(n){ return (n < 10 ? '0' : '') + n; }
var MESES = ['ene','feb','mar','abr','may','jun','jul','ago','sep','oct','nov','dic'];
var DIAS = ['Domingo','Lunes','Martes','Miércoles','Jueves','Viernes','Sábado'];
// UTC → hora de México (UTC-6 fijo desde 2022)
function mx(s){ var t = new Date(s); return isNaN(t.getTime()) ? null : new Date(t.getTime() - 6 * 3600000); }
function mxtime(s){ var d = mx(s); return d ? p2(d.getUTCHours()) + ':' + p2(d.getUTCMinutes()) : ''; }
function mxday(s){ var d = mx(s === undefined ? new Date().getTime() : s); return d ? d.getUTCFullYear() + '-' + p2(d.getUTCMonth() + 1) + '-' + p2(d.getUTCDate()) : ''; }
// "2026-10-22" → "Jueves 22 oct"; hoy y mañana con nombre
function dayLabel(ymd){
  if (ymd === mxday()) return 'Hoy';
  if (ymd === mxday(new Date().getTime() + 86400000)) return 'Mañana';
  var p = ymd.split('-'), d = new Date(Date.UTC(+p[0], +p[1] - 1, +p[2], 12));
  return DIAS[d.getUTCDay()] + ' ' + (+p[2]) + ' ' + MESES[+p[1] - 1];
}
function shortDate(ymd){ var p = String(ymd).slice(0, 10).split('-'); return (+p[2]) + ' ' + MESES[+p[1] - 1]; }
function err(msg){ var e = el('err'); e.style.display = 'block'; e.textContent = '⚠️ ' + msg; }

// ── Programa caído / versión nueva ──
// El 21-oct el dueño siguió viendo la página vieja en una pestaña abierta
// antes de actualizar: si el programa cambia de versión, la página se recarga.
var _offTimer = null;
function serverDown(){
  var b = el('offline');
  if (!b) {
    b = document.createElement('div');
    b.id = 'offline';
    b.style.cssText = 'position:sticky;top:0;z-index:10;background:#3a2a14;color:#fbbf24;padding:8px 12px;border-radius:8px;margin:8px 0;font-size:.85rem';
    document.body.insertBefore(b, document.body.firstChild);
  }
  b.textContent = '⏳ El programa se está reiniciando. La página vuelve sola.';
  if (!_offTimer) _offTimer = setInterval(checkServer, 5000);
}
function checkServer(){
  var x = new XMLHttpRequest();
  x.open('GET', '/api/health?t=' + new Date().getTime(), true);
  x.onreadystatechange = function(){
    if (x.readyState !== 4) return;
    if (x.status === 0) { serverDown(); return; }
    var d = null;
    try { d = JSON.parse(x.responseText); } catch(e) {}
    if (_offTimer || (d && window.APP_V && d.version && d.version !== window.APP_V)) location.reload();
  };
  x.send();
}
setInterval(checkServer, 60000);

// Consultas en curso y la última respuesta de cada una: el botón "Actualizar"
// sabe cuándo terminó y si algo cambió (v2.5.3)
var _pending = 0, _lastResp = {}, _changed = 0, _manual = false, _oldData = 0;
function getJSON(url, ok, fail){
  var key = url.replace(/[?&]fresh=1/, ''), sent = false;
  // el botón "Actualizar" siempre lee, aunque se haya llegado al tope del día (v2.34.1)
  if (_manual && key === url) url += (url.indexOf('?') < 0 ? '?' : '&') + 'fresh=1';
  try {
    var x = new XMLHttpRequest();
    x.open('GET', url, true);
    x.onreadystatechange = function(){
      if (x.readyState !== 4) return;
      try {
        if (x.status === 0) { serverDown(); return; }
        if (x.status !== 200) { if (fail) fail('HTTP ' + x.status); return; }
        var d;
        try { d = JSON.parse(x.responseText); } catch(e2) { if (fail) fail('JSON inválido'); return; }
        if (d.ok === false) { if (fail) fail(d.msg || 'sin datos'); return; }
        var old = x.getResponseHeader ? +(x.getResponseHeader('X-Datos-De') || 0) : 0;
        if (old && (!_oldData || old < _oldData)) _oldData = old;
        if (key in _lastResp && _lastResp[key] !== x.responseText) _changed++;
        _lastResp[key] = x.responseText;
        if (ok) ok(d);
      } finally { _pending--; refreshDone(); }     // después de ok(): sus consultas anidadas ya cuentan
    };
    _pending++; sent = true;
    x.send();
  } catch(e) {
    if (sent) { _pending--; refreshDone(); }
    if (fail) fail(e.message);
  }
}

// ── Actualizar ahora (v2.5.3, 29-oct-26) ──
// El dueño: "necesito un botón de refresh para estar monitoreando los
// resultados cuando cambia algo". Vuelve a leer el encabezado, Próximos y la
// pestaña abierta (las otras, al abrirlas) y dice a qué hora y si algo cambió.
// Solo, cada 5 min, hace lo mismo menos Equipos y Gráficas (no cierra lo que
// se está viendo). Sola no manda fresh=1 (v2.34.1, 28-dic-26): hasta ese día sí, y
// con "Resultados" abierta volvía a bajar 4.8 MB cada vez aunque nada cambiara.
var _refreshing = false, _firstDone = false, _saving = false;
function refreshAll(manual){
  if (_refreshing) return;
  _refreshing = true; _changed = 0; _manual = !!manual; _oldData = 0;
  var b = el('refresh');
  if (b) { b.disabled = true; b.innerHTML = '⏳ Actualizando…'; }
  var cur = tabName(_storeGet('tab2', 'proximos'));
  for (var t in _loaded) if (t !== cur) _loaded[t] = false;
  _detCache = {};
  loadHeader();
  loadUpcoming();
  if (cur === 'partidos') loadPast(manual);
  else if (cur === 'resultados') { loadDays(manual); loadResults(manual); loadLeagues(manual); if (manual && _chartsOpen) loadCharts(true); }
  else if (cur === 'parlay') loadParlay();
  else if (cur === 'logica') loadLogic(manual);
  else if (cur === 'castigados') loadPunished();
  refreshDone();
}
function refreshDone(){
  if (!_refreshing || _pending > 0) return;
  _refreshing = false; _manual = false;
  var b = el('refresh'), n = mx(_oldData ? _oldData * 1000 : new Date().getTime()), u = el('updated');
  if (!b || !u) return;                               // HTML anterior a v2.5.3
  b.disabled = false; b.innerHTML = '🔄 Actualizar';
  // la primera carga no tiene con qué comparar: solo la hora
  u.textContent = 'Actualizado ' + p2(n.getUTCHours()) + ':' + p2(n.getUTCMinutes()) +
                  (_oldData ? ' · hoy ya se leyó mucho de la base: toca Actualizar para traer lo nuevo'
                    : (!_firstDone ? '' : _changed ? ' · hay cambios' : ' · sin cambios') +
                      (_saving ? ' · modo ahorro de la base: se actualiza cada 15 min' : ''));
  u.className = 'small ' + (_firstDone && _changed ? 'chg' : 'muted');
  _firstDone = true;
}

// ── Pestañas ──
// v2.20.0 (30-nov-26), el dueño: "tenemos demasiadas pestañas, busca unirlas": Resultados junta Por día,
// Ganadas y perdidas, Por liga y Gráficas; Partidos junta Anteriores y Equipos
// v2.23.0 (8-dic-26): Por lógica, los picks con los datos y la lógica de un especialista, solo para medir
// v2.27.0 (10-dic-26): Castigados, los tipos de pick con más perdidas que ganadas, aparte y con su propio dinero
var TABS = ['proximos', 'parlay', 'logica', 'resultados', 'partidos', 'castigados'], _loaded = {};
var TAB_ALIAS = { dias: 'resultados', ligas: 'resultados', graficas: 'resultados', anteriores: 'partidos', equipos: 'partidos' };
function tabName(n){ return TAB_ALIAS[n] || n; }
function showTab(name){
  name = tabName(name);
  if (TABS.indexOf(name) < 0) name = 'proximos';
  var b = el('tabs').getElementsByTagName('button');
  for (var i = 0; i < b.length; i++) b[i].className = 'tab' + (b[i].getAttribute('data-tab') === name ? ' on' : '');
  for (var j = 0; j < TABS.length; j++) el('tab-' + TABS[j]).className = 'pane' + (TABS[j] === name ? ' on' : '');
  _storeSet('tab2', name);
  if (_loaded[name]) return;
  _loaded[name] = true;
  if (name === 'partidos') loadPast();
  else if (name === 'parlay') loadParlay();
  else if (name === 'logica') loadLogic();
  else if (name === 'resultados') { loadDays(); loadResults(); loadLeagues(); }
  else if (name === 'castigados') loadPunished();
}
(function(){
  var b = el('tabs').getElementsByTagName('button');
  for (var i = 0; i < b.length; i++) b[i].onclick = function(){ showTab(this.getAttribute('data-tab')); };
})();

// ── Barra de probabilidades (local / empate / visitante) ──
function probBar(p, thin, title){
  if (!p || p[0] === null || p[0] === undefined) return '';
  var lab = function(v){ return thin || v < 0.12 ? '' : Math.round(v * 100); };
  return '<div class="pb' + (thin ? ' thin' : '') + '" title="' + esc(title || '') + '">' +
         '<div class="h" style="width:' + (p[0] * 100) + '%">' + lab(p[0]) + '</div>' +
         '<div class="d" style="width:' + (p[1] * 100) + '%">' + lab(p[1]) + '</div>' +
         '<div class="a" style="width:' + (p[2] * 100) + '%">' + lab(p[2]) + '</div></div>';
}
function _sides(m, key){ var a = []; for (var i = 0; i < m.sides.length; i++) a.push(m.sides[i][key]); return a; }

// ── Detalle de un partido: últimos 5, alineación y entre ellos ──
var _detCache = {};
function formBadges(ms){
  var h = '<div class="form">';
  for (var i = 0; i < ms.length; i++) {
    var m = ms[i];
    h += '<span class="f ' + m.result + '"' + (m.friendly ? ' style="opacity:.45"' : '') + ' title="' +
         esc(shortDate(m.date) + ' · ' + (m.venue === 'L' ? 'vs ' : 'en ') + m.opponent + ' · ' + m.score + (m.league ? ' · ' + m.league : '')) + '">' + m.result + '</span>';
  }
  return h + '</div>';
}
function teamPanel(t){
  var h = '<div class="tp"><h3>' + esc(t.team) + '</h3>';
  if (!t.summary) return h + '<div class="muted small">Sin partidos anteriores</div></div>';
  var s = t.summary;
  // v2.3: todas las competiciones; los amistosos se ven pero no cuentan en los promedios
  h += formBadges(t.matches) + '<div class="small muted">Goles ' + s.goals_for + ' - ' + s.goals_against +
       (s.over25 !== undefined ? ' · Más de 2.5: ' + s.over25 + ' de ' + s.n + ' · Ambos anotan: ' + s.btts + ' de ' + s.n : '') +
       (s.corners_for !== null ? ' · Córners ' + s.corners_for + ' - ' + s.corners_against : '') +
       (s.cards !== null ? ' · Tarjetas ' + s.cards : '') + (s.friendlies ? ' · sin amistosos' : '') + '</div>';
  h += '<table><thead><tr><th>Fecha</th><th>Rival</th><th>Res.</th><th class="hide-sm">Comp.</th><th>Córn.</th><th>Tarj.</th></tr></thead><tbody>';
  for (var i = 0; i < t.matches.length; i++) {
    var m = t.matches[i], cls = m.result === 'G' ? 'pos' : m.result === 'P' ? 'neg' : '';
    h += '<tr' + (m.friendly ? ' style="opacity:.55"' : '') + ' title="' + esc(m.xi ? m.xi.formation + ': ' + m.xi.players.join(', ') : '') + '"><td>' + shortDate(m.date) + '</td><td>' +
         (m.venue === 'L' ? 'vs ' : '@ ') + esc(m.opponent) + '</td><td class="' + cls + '"><b>' + m.score + '</b></td><td class="hide-sm small muted">' +
         esc(m.league || '') + '</td><td>' +
         (m.corners ? m.corners[0] + '-' + m.corners[1] : '—') + '</td><td>' + (m.cards === null ? '—' : m.cards) + '</td></tr>';
  }
  h += '</tbody></table>';
  var lu = t.lineup;
  if (lu) h += '<div class="xi">' + (lu.confirmed ? '✅ ' : '👥 ') + '<b>' + esc(lu.formation) + '</b> ' + esc(lu.players.join(', ').replace(/ \(\d+ de \d+\)/g, '')) + '</div>';
  return h + '</div>';
}
// Lo que vio el programa en cada mercado (v2.4.6, 26-oct-26): por qué eligió ese pick y no otro
function marketsHtml(d){
  if (!d.markets || !d.markets.length) return '';
  var rows = '';
  for (var i = 0; i < d.markets.length; i++) {
    var m = d.markets[i], picked = d.picked && m.market === d.picked;
    var us = m.min_us === null || m.min_us === undefined ? '—' : (m.min_us > 0 ? '+' : '') + m.min_us;
    rows += '<tr' + (picked ? ' style="font-weight:bold"' : '') + '><td>' + famIcon(m.family) + ' ' + esc(m.label) +
            (picked ? ' <span class="small">← pick</span>' : '') + '</td><td>' + p100(m.model) + '</td><td>' + p100(m.market_prob) +
            (m.estimated ? '<span class="muted" title="Sin momio real de esta línea: lo de las casas se calcula de su línea de 2.5">*</span>' : '') +
            '</td><td class="' + (m.gap >= 0 ? 'pos' : 'neg') + '">' + (m.gap >= 0 ? '+' : '') + (m.gap * 100).toFixed(1) + '</td>' +
            '<td title="Para que valga la pena, PlayDoit tiene que pagar esto o más">' + us + '</td></tr>';
  }
  return '<div class="small" style="margin-top:8px"><b>Cómo ve cada apuesta</b> <span class="muted">· qué tan probable la ve el programa y qué tan probable ' +
         'la ven las casas (de cada 100). Diferencia: cuánto más (verde) o menos (rojo) la ve el programa · * sin momio real, no puede ser el pick</span>' +
         '<table><thead><tr><th>Apuesta</th><th>Programa</th><th>Casas</th><th>Diferencia</th><th>Momio mínimo en PlayDoit</th></tr></thead><tbody>' +
         rows + '</tbody></table></div>';
}
// El ángulo de goles (v2.4.7, 26-oct-26): un equipo que recibe 2+ por partido
function goalsHtml(d){
  var a = d.goals_angle;
  if (!a) return '';
  var who = [], i;
  for (i = 0; i < a.teams.length; i++) who.push(esc(a.teams[i].team) + ' recibe <b>' + a.teams[i].goals_against + '</b> goles por partido');
  var h = '<div class="small" style="margin-top:8px"><b>⚽ Goles</b> · ' + who.join(' y ') + ' (últimos ' + a.teams[0].n + ').<br>';
  var alt = a.alternative;
  if (alt && d.picked === alt.market) {
    h += 'El pick ya es de goles: <b>' + esc(alt.label) + '</b>.';
  } else if (alt) {
    h += 'Otra opción de goles: <b>' + esc(alt.label) + '</b> · el programa la ve en ' + p100(alt.model) + ' y las casas en ' + p100(alt.market_prob) +
         '. No es el pick porque el pick le saca más ventaja a las casas.';
  } else if (a.markets.length) {
    var x = [];
    for (i = 0; i < a.markets.length; i++) x.push(esc(a.markets[i].label) + ': programa ' + p100(a.markets[i].model) + ' · casas ' + p100(a.markets[i].market_prob));
    h += x.join(' · ') + '. Las casas ya cuentan con esos goles y el programa no ve nada extra: no hay pick de goles.';
  } else {
    h += 'Sin momios de goles para comparar.';
  }
  var e = a.evidence;
  if (e && e.n) h += '<br><span class="muted">En ' + Number(e.n).toLocaleString() + ' partidos parecidos, más de 2.5 goles salió ' + p100(e.hit) +
                     ' de las veces y las casas esperaban ' + p100(e.expected) + ': apostarlo solo porque un equipo recibe muchos goles dejó ' + (e.roi >= 0 ? '+' : '') + (e.roi * 100).toFixed(1) +
                     '%. Por eso el pick de goles sale solo cuando el programa ve más que las casas.</span>';
  return h + '</div>';
}
// Entre ellos (v2.22.0, 7-dic-26): toda su historia, no solo los últimos 5. Es información: en 133 mil
// partidos lo de entre ellos ya estaba en los momios, así que el pick no cambia por esto.
function wonWords(name, k){ return k ? esc(name) + ' ganó <b>' + k + '</b>' : esc(name) + ' no ganó ninguno'; }
function betweenHtml(d){
  var b = d.between, x = [], i;
  if (!b && !(d.h2h && d.h2h.length)) return '';
  var h = '<div class="h2h"><b>🤝 Entre ellos</b>';
  if (b) {
    h += ' <span class="muted">· ' + b.n + (b.n === 1 ? ' partido' : ' partidos') + ' desde ' + b.since + ', sin amistosos</span><br>' +
         wonWords(b.home, b.w) + ', ' + (b.d ? 'empataron <b>' + b.d + '</b>' : 'ningún empate') + ' y ' + wonWords(b.away, b.l) + '.';
    var hr = b.here;
    h += hr && hr.n ? ' En casa de ' + esc(b.home) + ': ' + (hr.n === 1 ? '1 partido' : hr.n + ' partidos') + ', ganó ' + hr.w + ', empataron ' + hr.d + ' y ' + esc(b.away) + ' ganó ' + hr.l + '.' :
                      ' Nunca han jugado en casa de ' + esc(b.home) + '.';
    h += '<br>Goles: <b>' + b.goals + '</b> por partido (' + esc(b.home) + ' ' + b.goals_home + ' · ' + esc(b.away) + ' ' + b.goals_away + ')' +
         ' · más de 2.5: ' + b.over25 + ' de ' + b.n + ' · ambos anotan: ' + b.btts + ' de ' + b.n;
    if (b.competitions && b.competitions.length) {
      var c = [];
      for (i = 0; i < b.competitions.length; i++) c.push(esc(b.competitions[i].name) + ' ' + b.competitions[i].n);
      h += '<br><span class="muted">Dónde: ' + c.join(' · ') + '</span>';
    }
  }
  if (d.h2h && d.h2h.length) {
    for (i = 0; i < d.h2h.length; i++) x.push('<span title="' + esc(d.h2h[i].match + (d.h2h[i].league ? ' · ' + d.h2h[i].league : '')) + '">' + shortDate(d.h2h[i].date) + ' <b>' + d.h2h[i].score + '</b></span>');
    h += '<br><span class="muted">Últimos:</span> ' + x.join(' · ');
  }
  return h + '<br><span class="muted small">Es solo información: el pick no cambia por esto. En 133 mil partidos, lo que pasó entre ellos ya estaba en los momios de las casas.</span></div>';
}
// Cómo juegan (v2.25.0, 9-dic-26): el estilo de cada uno con sus últimos 10 partidos, comparado con su
// liga (src/features/espn_style.py). Es información: medido en 20 mil partidos, el choque de estilos ya estaba
// en los momios de goles y de ganador; en córners y tarjetas sí mueve el cálculo y se está midiendo.
function nfix(v, k){ return v === null || v === undefined ? '—' : Number(v).toFixed(k || 0); }
function styleSide(name, s){
  if (!s) return '<div><b>' + esc(name) + '</b>: <span class="muted">sin datos de estilo todavía</span></div>';
  var lab = s.labels && s.labels.length ? s.labels.join(' · ') : 'sin un estilo marcado en su liga';
  return '<div><b>' + esc(name) + '</b>: ' + esc(lab) + '<br><span class="muted small">' +
         'Posesión ' + nfix(s.possession) + '% · ' + nfix(s.passes) + ' pases (' + nfix(s.pass_acc) + '% buenos) · ' +
         nfix(s.long_share) + '% de sus pases son largos · ' + nfix(s.crosses) + ' centros · le deja al rival ' + nfix(s.ppda) +
         ' pases por cada balón que recupera · ' + nfix(s.clearances) + ' despejes · tiros: ' + nfix(s.shots) + ' a favor y ' +
         nfix(s.shots_against) + ' en contra · ' + nfix(s.fouls) + ' faltas · ' + nfix(s.cards, 1) + ' tarjetas' +
         ' <span title="Promedio de sus últimos ' + s.n + ' partidos con datos de ESPN">(últimos ' + s.n + ')</span></span></div>';
}
function styleHtml(d){
  var st = d.style, i, v = [];
  if (!st) return '';
  var hn = (d.home && d.home.team) || 'Local', an = (d.away && d.away.team) || 'Visitante';
  var h = '<div class="h2h"><b>♟️ Cómo juegan</b> <span class="muted">· sus últimos partidos, comparados con los de su liga</span>' +
          styleSide(hn, st.home) + styleSide(an, st.away);
  for (i = 0; i < (st.vs || []).length; i++) v.push(esc(st.vs[i]));
  if (v.length) h += '<div style="margin-top:4px">' + v.join(' ') + '</div>';
  return h + '<span class="muted small">Es solo información: el pick no cambia por esto. En 20 mil partidos, el choque de estilos ya ' +
             'estaba en los momios de goles y de ganador de las casas.</span></div>';
}
function detailHtml(d){
  var h = '<div class="two">' + teamPanel(d.home) + teamPanel(d.away) + '</div>';
  return h + betweenHtml(d) + styleHtml(d) + goalsHtml(d) + marketsHtml(d);
}
function openDetail(id, key, date){
  var box = el(id), ck = key + '|' + date;
  if (!box) return;
  var row = box.parentNode;
  row.className = row.className.indexOf('open') >= 0 ? row.className.replace(' open', '') : row.className + ' open';
  if (row.className.indexOf('open') < 0) return;
  if (_detCache[ck]) { box.innerHTML = _detCache[ck]; return; }
  box.innerHTML = '<div class="muted small">Cargando…</div>';
  var p = String(key).split(' vs ');
  getJSON('/api/match?home=' + encodeURIComponent(p[0]) + '&away=' + encodeURIComponent(p[1] || '') + '&date=' + encodeURIComponent(date),
    function(d){ _detCache[ck] = detailHtml(d); var b = el(id); if (b) b.innerHTML = _detCache[ck]; },
    function(msg){ box.innerHTML = '<div class="muted small">' + esc(msg) + '</div>'; });
}

// ── Próximos ──
var _up = [], _upDay = '', _upFam = '', _alerts = {};
// v2.1: el pick es la apuesta que se registra y se mide (la misma que se ve)
var FAM_ICON = { 'Ganador': '🏆', 'Goles': '⚽', 'Ambos anotan': '🔁', 'Córners': '⛳', 'Tarjetas': '🟨',
                 'Doble oportunidad': '🛡️' };      // la doble oportunidad: solo los picks por lógica (v2.24.0)
function famIcon(f){ return FAM_ICON[f] || '🎯'; }
function upRow(m, i){
  var pk = m.pick || {}, t = String(m.match).split(' vs ');
  var model = _sides(m, 'model'), pin = _sides(m, 'pin');
  var tip = 'Programa: ' + p100(model[0]) + ' / ' + p100(model[1]) + ' / ' + p100(model[2]) +
            '  ·  Pinnacle: ' + p100(pin[0]) + ' / ' + p100(pin[1]) + ' / ' + p100(pin[2]);
  // v2.2: todos los partidos analizados tienen pick; 🎯 = pasa la regla. v2.27.0: el castigado no se ve aquí
  var pick = pk.punished ? punishedTag() : pk.label ? (pk.rule ? '🎯 ' : '') + famIcon(pk.family) + ' <b>' + upPick(pk.label, pk.rule) + '</b>' +
             (pk.playdoit_us ? ' <span class="muted">' + esc(pk.playdoit_us) + '</span>' : '') + whyTag(pk) + formTag(pk) + markTag(pk) + lineupTag(pk, m.lineups_covered) :
             noPick(pk.reason);
  var tipPick = pk.label ? 'Qué tan probable lo ve: el programa ' + p100(pk.model) + ', las casas ' + p100(pk.market_prob) +
                ' · el momio es el aproximado de PlayDoit' +
                (pk.rule ? ' · 🎯 apuesta recomendada' : (pk.star_note || pk.reason ? ' · sin 🎯: ' + (pk.star_note || pk.reason) : '')) +
                (pk.form_note ? ' · ' + (pk.form_note.charAt(0) === '⭐' ? '' : '⚠️ ') + pk.form_note : '') +
                (pk.lineup_mark ? ' · ⚠️ ' + pk.lineup_mark : '') : (pk.reason || '');
  var al = _alerts[m.match] ? ' <span title="' + esc(_alerts[m.match]) + '">⚠️</span>' : '';
  return '<div class="m" id="u' + i + '"><div class="mr" onclick="openUp(' + i + ')">' +
         '<div class="time">' + mxtime(m.match_date) + upLeague(m.league) + '</div>' +
         '<div class="t h">' + esc(t[0]) + '</div>' +
         '<div class="pbw">' + probBar(model, false, tip) + probBar(pin, true, tip) + '</div>' +
         '<div class="t">' + esc(t[1] || '') + al + '</div>' +
         '<div class="pk" title="' + esc(tipPick) + '">' + pick + '</div>' +
         '<div class="ic">' + (m.real_bet ? '<span title="Apuesta real">💰</span>' : '') + '</div></div>' +
         '<div class="det" id="ud' + i + '"></div></div>';
}
function openUp(i){ var m = _up[i]; if (m && m.key) openDetail('ud' + i, m.key, m.match_date); }
function renderUp(){
  var lg = el('uleague').value, html = '', last = '', n = 0;
  for (var i = 0; i < _up.length; i++) {
    var m = _up[i], d = mxday(m.match_date);
    if (_upDay && d !== _upDay) continue;
    if (lg && m.league !== lg) continue;
    if (_upFam && (!m.pick || m.pick.family !== _upFam)) continue;
    if (d !== last) { html += '<div class="day">' + dayLabel(d) + '</div>'; last = d; }
    html += upRow(m, i);
    n++;
  }
  el('uplist').innerHTML = n ? html : '<div class="muted">Sin partidos.</div>';
}
function renderDayBar(){
  var days = [], seen = {};
  for (var i = 0; i < _up.length; i++) { var d = mxday(_up[i].match_date); if (!seen[d]) { seen[d] = 1; days.push(d); } }
  var h = '<span class="pill' + (_upDay ? '' : ' on') + '" onclick="setDay(\'\')">Todos</span>';
  for (var j = 0; j < days.length; j++) h += '<span class="pill' + (_upDay === days[j] ? ' on' : '') + '" onclick="setDay(\'' + days[j] + '\')">' + dayLabel(days[j]) + '</span>';
  el('daybar').innerHTML = h;
}
function setDay(d){ _upDay = d; renderDayBar(); renderUp(); }
function fillSelect(id, values){
  var sel = el(id), cur = sel.value;
  while (sel.options.length > 1) sel.remove(1);
  for (var i = 0; i < values.length; i++) sel.add(new Option(values[i], values[i]));
  sel.value = cur;
}
function loadUpcoming(){
  getJSON('/api/predictions', function(d){
    _up = d.matches || [];
    var lg = {}, list = [];
    for (var i = 0; i < _up.length; i++) if (_up[i].league && !lg[_up[i].league]) { lg[_up[i].league] = 1; list.push(_up[i].league); }
    fillSelect('uleague', list.sort());
    renderDayBar();
    renderUp();
    if (_px) renderParlay();                    // los 🎯 que esperan compañía (v2.34.0)
    // hoy: cuántos partidos y cuántos 🎯 (hasta v2.9.1 decía "🎯 Hoy: 6 picks" contando
    // todos los picks, aunque ninguno fuera 🎯)
    var today = mxday(), n = 0, good = 0;
    for (var j = 0; j < _up.length; j++) if (mxday(_up[j].match_date) === today) { n++; if (_up[j].pick && _up[j].pick.label && _up[j].pick.rule) good++; }
    el('chiptoday').innerHTML = n ? '📅 Hoy: ' + n + (n === 1 ? ' partido' : ' partidos') + ' · 🎯 <b>' + good + '</b> recomendado' + (good === 1 ? '' : 's') : 'Hoy: sin partidos';
    getJSON('/api/lineups', function(l){
      _alerts = {};
      for (var k = 0; k < l.matches.length; k++) if (l.matches[k].level === 'alert') _alerts[l.matches[k].match] = l.matches[k].text;
      renderUp();
    }, function(){});
  }, function(msg){ el('uplist').innerHTML = '<div class="muted">' + esc(msg) + '</div>'; });
}
el('uleague').onchange = renderUp;
el('ufam').onchange = function(){ _upFam = this.value; renderUp(); };

// Sin pick: el motivo a la vista, no solo al pasar el mouse (v2.4.1, 24-oct-26: los
// partidos de la K-League se veían vacíos sin decir por qué)
// Castigado (v2.27.0, 10-dic-26): el dueño, "se guardarán pero no saldrán en los partidos". Solo el aviso
function punishedTag(){
  return '<span class="muted" title="El tipo de este pick lleva más perdidas que ganadas: se guarda, se cobra y el programa aprende de él, ' +
         'pero no sale aquí ni cuenta en el dinero">🚫 Pick castigado · <a style="cursor:pointer" onclick="event.stopPropagation();showTab(\'castigados\')">ver en Castigados</a></span>';
}
function noPick(reason){
  var r = String(reason || '');
  var txt = /poca historia/i.test(r) ? 'Sin análisis · pocos partidos de estos equipos para opinar' :
            /momio/i.test(r) ? 'Sin pick · no hay momios para comparar' :
            r ? 'Sin pick · ' + shortWhy(r) : 'Sin análisis';
  return '<span class="muted" title="' + esc(r || 'El programa no analizó este partido') + '">' + esc(txt) + '</span>';
}

// Por qué no es 🎯, en palabras normales (v2.9.2, 6-nov-26, el dueño: "necesito que el
// texto sea más amigable, no entiendo nada eso de al favorito de 65%"). Desde v2.9.2 el
// pick trae star_note: lo que le falta al favorito para ser 🎯 ("no hay favorito claro",
// "Arsenal paga muy poco (-650)"…). Los picks de antes solo traen el motivo guardado
// (reason), que aquí se traduce.
function shortWhy(reason){
  var r = String(reason || '');
  if (!r) return '';
  if (/^Poca historia/i.test(r)) return 'pocos partidos de estos equipos para opinar';
  if (/^Sin ventaja/i.test(r)) return 'el programa ve lo mismo que las casas';
  if (/demasiado/i.test(r)) return 'el programa no coincide con las casas';
  if (/se movi/i.test(r)) return 'el momio se movió en contra';
  if (/^Alineación: a /i.test(r)) return r.replace(/^Alineación: /i, '').replace(/ habituales.*$/, '');
  if (/^Alineación/i.test(r)) return 'le faltan titulares';
  if (/ligas distintas/i.test(r)) return 'equipos de ligas distintas';
  if (/^Región /i.test(r)) return 'en ' + r.split(' ')[1] + ' el programa viene perdiendo';
  if (/favorito de 65|^No es el muy favorito/i.test(r)) return 'no era el muy favorito';
  if (/momio/i.test(r)) return 'el momio no está en rango';
  return noteShort(r);
}
// Lo corto de una nota (antes de los dos puntos); con minúscula si no empieza con un equipo
function noteShort(note){
  var s = String(note || '').split(':')[0];
  return /^(No|Liga|Sin) /.test(s) ? s.charAt(0).toLowerCase() + s.slice(1) : s;
}
// Marcador de ESPN del día (v2.4.4): en vivo o final, provisional hasta la noche
function liveTag(lv){
  if (!lv) return '';
  if (lv.status === 'postponed') return ' <span class="small muted" title="ESPN dice que no se jugó a esta hora">se pospuso</span>';
  return lv.status === 'live' ? ' <span class="small muted" title="En juego (ESPN)">● ' + esc(lv.clock || 'en vivo') + '</span>' :
         ' <span class="small muted" title="Marcador final de ESPN; se confirma en la corrida de la noche">final</span>';
}
// El pick antes o después de la alineación (v2.5.0, 26-oct-26: "ponemos los picks
// mucho antes de que la lista de alineaciones esté lista"). Sale ~1 h antes y el pick
// se recalcula con ella: ⏳ todavía no la vio, 📋 ya la vio.
function lineupTag(pk, covered){
  if (!pk || !pk.label) return '';
  if (pk.lineup) return '<div class="small" title="' + esc('El pick ya se revisó con la alineación (' + pk.lineup + ')') + '">📋 ya con alineación</div>';
  if (covered === false) return '<div class="muted small" title="ESPN no publica alineaciones de esta liga: el pick no las ve. Revisa la alineación antes de apostar.">ESPN no publica alineación</div>';
  return '<div class="muted small" title="La alineación sale ~1 h antes del partido y ahí se revisa el pick (puede cambiar). Para apostar, espera a que salga.">⏳ falta la alineación</div>';
}
// Aviso de que un grande de nombre viene mal (13-nov-26, big_names). Sale con 🎯 o sin él: solo informa
function formTag(pk){
  if (!pk || !pk.form_note) return '';
  var parts = String(pk.form_note).split(' · '), i, h = '';
  for (i = 0; i < parts.length; i++) {
    if (parts[i].charAt(0) === '⭐')        // la marca del más firme (v2.14.0): no es un aviso
      h += '<div class="small" title="' + esc(parts[i]) + '">' + esc(parts[i].split(': ')[0]) + '</div>';
    else
      h += '<div class="small" title="' + esc(parts[i]) + '">⚠️ ' + esc(parts[i].split('. ')[0]) + '</div>';
  }
  return h;
}
// Las bajas que pesan (26-nov-26): le faltan los que meten un tercio de sus goles o le cambia la defensa.
// Solo marca: el 🎯 se queda (la casa ya lo cuenta en el momio); el pick para seguir no va a que gane ese equipo
function markTag(pk){
  if (!pk || !pk.lineup_mark) return '';
  var parts = String(pk.lineup_mark).split(' · '), i, h = '';
  for (i = 0; i < parts.length; i++)
    h += '<div class="small" title="' + esc(parts[i] + '. Es una marca: la casa ya lo cuenta en el momio, el 🎯 no cambia.') + '">⚠️ ' + esc(parts[i]) + '</div>';
  return h;
}
function whyTag(pk){
  if (!pk || pk.rule || !(pk.reason || pk.star_note)) return '';
  var txt = pk.star_note ? noteShort(pk.star_note) : shortWhy(pk.reason);
  if (pk.star_note && /^Poca historia/i.test(pk.reason || '')) txt += ' · ⚠️ pocos partidos de estos equipos';
  return '<div class="muted small" title="Solo para seguir el partido, no para apostar. ' + esc(pk.star_note || pk.reason) + '">solo para seguir · sin 🎯: ' + esc(txt) + '</div>';
}

// ── Anteriores (desde septiembre) ──
var _past = [], _pastShown = 150, _pastOnly = false;
function ok(v){ return v === true ? '✅' : v === false ? '❌' : '<span class="muted">·</span>'; }
function pastRow(r, i){
  var f = r.fav, pk = r.pick, bets = '';
  for (var b = 0; b < r.bets.length; b++) {
    var x = r.bets[b], won = x.result === 'win' || x.result === 'half_win';
    bets += '<span title="' + esc(x.market) + '" class="' + (x.profit >= 0 ? 'pos' : 'neg') + '">' + (won ? '✅' : x.result === 'push' ? '↔' : '❌') +
            (x.profit !== null ? ' ' + money(x.profit) : '') + '</span> ';
  }
  var side = { home: 'Local', draw: 'Empate', away: 'Visitante' };
  var pickTxt = noPick('');
  if (pk && pk.punished) pickTxt = punishedTag();
  else if (pk && pk.none) pickTxt = noPick(pk.reason);
  else if (pk) {
    var played = pk.result === 'win' || pk.result === 'loss' || pk.result === 'half_win' || pk.result === 'half_loss';
    pickTxt = '<span' + (pk.old_model ? ' style="opacity:.6"' : '') + ' title="' + esc(pk.label + ' · qué tan probable lo veía: el programa ' + p100(pk.model) + ', las casas ' + p100(pk.market) +
              (pk.winner ? ' · tuvo razón ' + (pk.winner === 'mercado' ? 'el mercado (las casas)' : 'el programa') : '') +
              (pk.old_model ? ' · versión del programa con error (antes del 22 oct)' : '') +
              (pk.rule ? ' · 🎯 apuesta recomendada' : (pk.star_note || pk.reason ? ' · sin 🎯: ' + (pk.star_note || pk.reason) : '')) +
              (pk.form_note ? ' · ' + (pk.form_note.charAt(0) === '⭐' ? '' : '⚠️ ') + pk.form_note : '') +
              (pk.lineup_mark ? ' · ⚠️ ' + pk.lineup_mark : '') +
              (pk.rebuilt ? ' · rehecho con la predicción guardada antes del partido' : '') +
              (pk.provisional ? (pk.decided_live ? ' · ya se decidió con el marcador en vivo: cuenta en los totales cuando se cobre' : ' · provisional: ya terminó, cuenta en los totales cuando se cobre') : '')) + '">' + (pk.rebuilt ? '↺ ' : '') +
              (played ? ok(pk.result === 'win' || pk.result === 'half_win') : '⏳') + ' ' + (pk.rule ? '🎯 ' : '') + famIcon(pk.family) + ' ' + esc(pk.label) +
              (pk.profit !== null && played ? ' <span class="' + (pk.profit >= 0 ? 'pos' : 'neg') + '">' + money(pk.profit) + '</span>' : '') + '</span>' +
              whyTag(pk);
  }
  return '<tr class="r" onclick="openPast(' + i + ')"><td class="hide-sm muted small">' + esc(r.league) + '</td><td style="text-align:right">' + esc(r.home) +
         '</td><td class="sc">' + (r.score ? r.score[0] + ' - ' + r.score[1] + liveTag(r.live) :
                                  r.live && r.live.status === 'postponed' ? liveTag(r.live) :
                                  '<span class="muted" title="Ya empezó; el marcador llega en unos minutos">⏳</span>') +
         '</td><td>' + esc(r.away) + '</td><td>' +
         (r.corners ? r.corners[0] + '-' + r.corners[1] : '<span class="muted">—</span>') + '</td><td class="hide-sm">' +
         (r.cards === null ? '<span class="muted">—</span>' : r.cards) + '</td>' +
         '<td title="' + esc(f ? 'Programa: ' + side[f.model] + ' ' + p100(f.model_p) : '') + '">' + ok(f ? f.model_hit : null) + '</td>' +
         '<td title="' + esc(f && f.pin ? 'Pinnacle: ' + side[f.pin] + ' ' + p100(f.pin_p) : '') + '">' + ok(f ? f.pin_hit : null) + '</td>' +
         '<td class="small">' + pickTxt + '</td><td class="hide-sm small">' + (bets || '<span class="muted">·</span>') + '</td></tr>' +
         '<tr id="pr' + i + '" style="display:none"><td colspan="10"><div id="pd' + i + '"></div></td></tr>';
}
function filteredPast(){
  var lg = el('pleague').value, q = el('pteam').value.toLowerCase(), out = [];
  for (var i = 0; i < _past.length; i++) {
    var r = _past[i];
    if (lg && r.league !== lg) continue;
    if (q && (r.home + ' ' + r.away).toLowerCase().indexOf(q) < 0) continue;
    if (_pastOnly && !r.fav && !r.pick && !r.bets.length) continue;
    out.push(i);
  }
  return out;
}
function renderPast(){
  var idx = filteredPast(), html = '', last = '';
  for (var k = 0; k < idx.length && k < _pastShown; k++) {
    var r = _past[idx[k]];
    if (r.date !== last) { html += '<tr class="dh"><td colspan="10">' + dayLabel(r.date) + '</td></tr>'; last = r.date; }
    html += pastRow(r, idx[k]);
  }
  el('pastbody').innerHTML = html || '<tr><td colspan="10" class="muted">Sin partidos.</td></tr>';
  el('pmore').style.display = idx.length > _pastShown ? 'block' : 'none';
}
function openPast(i){
  var row = el('pr' + i), r = _past[i];
  var show = row.style.display === 'none';
  row.style.display = show ? '' : 'none';
  if (!show) return;
  var box = el('pd' + i), ck = r.key + '|' + r.date;
  if (_detCache[ck]) { box.innerHTML = _detCache[ck]; return; }
  box.innerHTML = '<div class="muted small">Cargando…</div>';
  var p = r.key.split(' vs ');
  getJSON('/api/match?home=' + encodeURIComponent(p[0]) + '&away=' + encodeURIComponent(p[1]) + '&date=' + encodeURIComponent(r.date + 'T00:00:00Z'),
    function(d){ _detCache[ck] = detailHtml(d); box.innerHTML = _detCache[ck]; },
    function(msg){ box.innerHTML = '<div class="muted small">' + esc(msg) + '</div>'; });
}
function kpi(v, l, cls){ return '<div class="k"><div class="v ' + (cls || '') + '">' + v + '</div><div class="l">' + l + '</div></div>'; }
var _pastSum = null;
function renderPastKpis(){
  var s = _pastSum.summary, since = _pastSum.since;
  el('pkpis').innerHTML = kpi(s.matches, 'Partidos desde el ' + shortDate(since)) +
      kpi(p100(s.model_hit), '🤖 Veces que el programa atinó el resultado (de ' + s.analyzed + ' partidos)') +
      kpi(p100(s.pin_hit), '🏦 Veces que Pinnacle atinó el resultado') +
      kpi(s.picks_fixed.n ? s.picks_fixed.won + ' / ' + s.picks_fixed.n : '—', 'Picks ganados / jugados, desde el 22 oct' +
          (s.picks_fixed.priced ? ' · apostando ' + stakeTxt() + ': ' + money(s.picks_fixed.profit) : ''), s.picks_fixed.profit >= 0 ? 'pos' : 'neg') +
      kpi(s.picks_rule.n ? s.picks_rule.won + ' / ' + s.picks_rule.n : '—', '🎯 Recomendados ganados / jugados' +
          (s.picks_rule.priced ? ' · apostando ' + stakeTxt() + ': ' + money(s.picks_rule.profit) : ''), s.picks_rule.profit >= 0 ? 'pos' : 'neg') +
      kpi(s.picks_old.n ? s.picks_old.won + ' / ' + s.picks_old.n : '—', '↺ Picks antes del 22 oct (versión con error)' +
          (s.picks_old.priced ? ' · apostando ' + stakeTxt() + ': ' + money(s.picks_old.profit) : ''), s.picks_old.profit >= 0 ? 'pos' : 'neg') +
      kpi(s.bets ? money(s.bets_profit) : '—', '💰 Apuestas reales (' + s.bets + ') · apostando ' + stakeTxt() + ' a cada una', s.bets_profit >= 0 ? 'pos' : 'neg');
}
function loadPast(fresh){
  getJSON('/api/board/past' + (fresh ? '?fresh=1' : ''), function(d){
    _past = d.rows;
    _pastSum = { summary: d.summary, since: d.since };
    renderPastKpis();
    var lg = {}, list = [];
    for (var i = 0; i < _past.length; i++) if (!lg[_past[i].league]) { lg[_past[i].league] = 1; list.push(_past[i].league); }
    fillSelect('pleague', list.sort());
    renderPast();
  }, function(msg){ el('pastbody').innerHTML = '<tr><td colspan="10" class="muted">' + esc(msg) + '</td></tr>'; });
}
el('pleague').onchange = function(){ _pastShown = 150; renderPast(); renderTeams(); };
el('pteam').onkeyup = function(){ _pastShown = 150; renderPast(); renderTeams(); };
el('ponly').onclick = function(){ _pastOnly = !_pastOnly; this.className = 'pill' + (_pastOnly ? ' on' : ''); _pastShown = 150; renderPast(); };
el('pmore').onclick = function(){ _pastShown += 150; renderPast(); };

// ── Ganadas y perdidas (v2.5.3, 29-oct-26) ──
// El dueño: "necesito gráficas y datos de ganadas y perdidas, ver los picks más
// ganadores y perdedores, y las ligas, cómo van en las apuestas, si se ganan
// bien ahí o no". Tres grupos: todos los picks, los 🎯 y las apuestas reales.
var _res = null, _resGroup = _storeGet('rgroup', 'picks');
function _units(v){ return '<span class="' + ((v || 0) >= 0 ? 'pos' : 'neg') + '">' + money(v) + '</span>'; }
function resRow(g, minN){
  return '<tr' + (g.few ? ' class="few" title="Pocos datos: menos de ' + minN + ' picks, todavía no dice mucho"' : '') + '>' +
    '<td>' + esc(g.name || '—') + '</td><td class="sc">' + g.won + '-' + g.lost + '</td><td>' + p100(g.hit) + '</td>' +
    '<td>' + _units(g.units) + '</td></tr>';
}
function renderResults(){
  if (!_res) return;
  if (!_res.groups[_resGroup]) _resGroup = 'rule';
  var g = _res.groups[_resGroup], t = g.total, i, h;
  el('rkpis').innerHTML = kpi(t.won, '✅ Ganadas', 'pos') + kpi(t.lost, '❌ Perdidas', 'neg') +
    kpi(t.push, '↔️ Devueltas / anuladas') + kpi(p100(t.hit), '% de acierto') +
    kpi(money(t.units), 'Apostando ' + stakeTxt() + ' a cada uno', t.units >= 0 ? 'pos' : 'neg');
  var tick = { fontColor: '#94a3b8' };
  h = '';
  for (i = 0; i < g.by_type.length; i++) h += resRow(g.by_type[i], _res.min_n);
  el('rtypes').innerHTML = h || '<tr><td colspan="4" class="muted">Todavía no hay apuestas terminadas.</td></tr>';
  var ll = [], lu = [], lc = [];
  for (i = 0; i < g.by_league.length; i++) {
    var lg = g.by_league[i];
    ll.push(lg.name + ' (' + lg.won + '-' + lg.lost + ')'); lu.push(Math.round(lg.units * STAKE));
    lc.push(lg.few ? (lg.units >= 0 ? 'rgba(34,197,94,.35)' : 'rgba(239,68,68,.35)') : (lg.units >= 0 ? '#22c55e' : '#ef4444'));
  }
  el('cleaguesbox').style.height = Math.max(160, 40 + 22 * ll.length) + 'px';   // una barra por liga
  chart('cleagues', { type: 'horizontalBar', data: { labels: ll, datasets: [{ data: lu, backgroundColor: lc }] },
    options: { legend: { display: false }, scales: { xAxes: [{ ticks: { fontColor: '#94a3b8', callback: function(v){ return signed(v); } } }], yAxes: [{ ticks: tick }] },
               tooltips: { callbacks: { label: function(it){ var x = g.by_league[it.index];
                 return money(x.units) + ' · acierto ' + p100(x.hit) + (x.few ? ' · pocos datos' : ''); } } } } });
  h = '';
  for (i = 0; i < g.best.length; i++) {
    var b = g.best[i];
    h += '<tr><td class="nw">' + shortDate(b.date) + '</td><td>' + esc(b.match) + '<div class="small muted">' + esc(b.league) + '</div></td>' +
         '<td>' + esc(b.type) + (b.odds ? ' <span class="muted">' + b.odds + '</span>' : '') + '</td><td>' + _units(b.profit) + '</td></tr>';
  }
  el('rbest').innerHTML = h || '<tr><td colspan="4" class="muted">Sin aciertos todavía.</td></tr>';
  h = '';
  for (i = 0; i < g.worst.length; i++) {
    var w = g.worst[i];
    h += '<tr><td class="nw">' + shortDate(w.date) + '</td><td>' + esc(w.match) + '<div class="small muted">' + esc(w.league) + '</div></td>' +
         '<td>' + esc(w.type) + '</td><td class="nw">' + (w.model !== null && w.model !== undefined ? (_resGroup === 'logic' ? '🧠 ' : '🤖 ') + p100(w.model) : _units(w.profit || 0)) + '</td></tr>';
  }
  el('rworst').innerHTML = h || '<tr><td colspan="4" class="muted">Sin fallos todavía.</td></tr>';
}
function loadResults(fresh){
  getJSON('/api/board/results' + (fresh ? '?fresh=1' : ''), function(d){ _res = d; renderResults(); if (_dy) renderDays(); },
    function(msg){ el('rkpis').innerHTML = '<div class="muted">' + esc(msg) + '</div>'; });
}

// ── Por día (v2.19.0, 30-nov-26) ──
// El dueño: "necesito tener mayor visibilidad, por ejemplo resultados de ciertos
// días, de ayer, del sábado, ver las gráficas también por día, ver la tendencia
// que hemos tenido a través de los días, si baja o suben las ganancias o las
// pérdidas". Un día a la vez (Hoy, Ayer, los últimos días o cualquiera desde el
// 22 oct) con sus partidos; la tendencia de 7 días contra los 7 anteriores; lo
// de cada día y cada semana en gráfica. 🎯, todos los picks o los parlays.
var _dy = null, _dyGroup = _storeGet('dgroup', 'rule'), _dyDay = null, _dyRange = _storeGet('drange', '30'), _dyShown = 50;
var DY_NAMES = { rule: 'recomendados (🎯)', picks: 'picks', parlays: 'parlays', logic: 'picks por lógica' };
// desde cuándo cuenta lo elegido: los del programa desde el 22 oct (cuando se corrigió), los por lógica desde
// su primer pick (v2.24.0)
function sinceYmd(){ return _rsel === 'logic' ? ((_dy && _dy.groups.logic && _dy.groups.logic.since) || '2026-12-09') : '2026-10-22'; }
function sinceTxt(){ return shortDate(sinceYmd()); }
// los de la forma de antes (por lógica, Champions del 9 dic): se ven y no cuentan
var APART_TAG = ' <span class="small muted" title="Champions del 9 dic: salió con su liga y la Champions revueltas (la forma de antes), por eso no cuenta">· forma de antes, no cuenta</span>';
function _ymdDate(ymd){ var p = String(ymd).split('-'); return new Date(Date.UTC(+p[0], +p[1] - 1, +p[2], 12)); }
function dayName(ymd){
  if (ymd === mxday()) return 'Hoy';
  if (ymd === mxday(new Date().getTime() - 86400000)) return 'Ayer';
  var d = _ymdDate(ymd);
  return DIAS[d.getUTCDay()] + ' ' + d.getUTCDate() + ' ' + MESES[d.getUTCMonth()];
}
function shortDay(ymd){ var d = _ymdDate(ymd); return DIAS[d.getUTCDay()].slice(0, 3).toLowerCase() + ' ' + d.getUTCDate(); }
function fullDay(ymd){ var d = _ymdDate(ymd); return DIAS[d.getUTCDay()] + ' ' + d.getUTCDate() + ' ' + MESES[d.getUTCMonth()]; }
function findDay(days, ymd){ for (var i = 0; i < days.length; i++) if (days[i].date === ymd) return days[i]; return null; }
function pickDay(ymd){ if (!ymd) return; _dyDay = ymd; _dyShown = 50; renderDays(); }
// v2.30.0 (20-dic-26). El dueño: "necesito que el total de resultados esté al inicio pero tenga el filtro de
// moverlos por día". Arriba, «Todo desde el 22 oct» con todos los resultados (del más nuevo); los botones y las
// flechas ‹ › del título mueven la lista a un solo día. _dyDay 'all' = el total.
function dyWith(days){ var out = [], i; for (i = days.length - 1; i >= 0; i--) if (days[i].n || days[i].pending) out.push(days[i].date); return out; }
// el día con algo más viejo (dir -1) o más nuevo (dir 1) que el elegido; después del más nuevo, el total
function dyNext(days, cur, dir){
  var w = dyWith(days), i;
  if (dir < 0) {
    if (cur === 'all') return w.length ? w[0] : null;
    for (i = 0; i < w.length; i++) if (w[i] < cur) return w[i];
    return null;
  }
  if (cur === 'all') return null;
  for (i = w.length - 1; i >= 0; i--) if (w[i] > cur) return w[i];
  return 'all';
}
function dyStep(dir){ if (!_dy) return; var d = dyNext(_dy.groups[_dyGroup].days, _dyDay, dir); if (d) pickDay(d); }
// v2.30.0 (20-dic-26). El dueño: "márcame en verde las letras de las ligas en los partidos, si es la liga Grecia que
// va muy bien, y también con los picks: si es un pick que gana bastante ponlo en verde, si es más o menos amarillo".
// Luego: "y en rojo las ligas que están en rojo en la gráfica". Con el dinero desde el 22 oct del mismo grupo (lo de
// «Ganadas y perdidas» y de la gráfica por liga): verde si deja 10 o más de cada 100 apostados, amarillo si deja algo
// (de 0 a 10); la liga que pierde, en rojo como su barra (v2.33.0, 21-dic-26: "ponle también rojo a los picks que
// pierden": el pick también). Con pocos partidos (menos
// de min_n) el color va tenue, como la barra tenue de la gráfica.
var DY_GOOD = 0.10;
function dyGrade(res, group, kind, name){
  var g = res && res.groups[group], arr = g && g[kind === 'league' ? 'by_league' : 'by_type'], i;
  if (!arr || !name) return null;
  for (i = 0; i < arr.length; i++) if (arr[i].name === name) return gradeRec(arr[i], kind);
  return null;
}
function gradeRec(x, kind){
  var n = x ? (x.won || 0) + (x.lost || 0) + (x.push || 0) : 0;
  if (!n) return null;
  var per = x.units / n;
  return { cls: per < 0 ? 'g-bad' : per >= DY_GOOD ? 'g-good' : 'g-mid', few: !!x.few,
           per: Math.round(per * 100), won: x.won, lost: x.lost };
}
// v2.31.0 (20-dic-26). El dueño: "ponle también los colores a las ligas en Próximos". Los mismos colores con los 🎯
// (lo que se apuesta y la gráfica por liga de Resultados al abrir), de los números por liga que trae el encabezado
function upLeague(name){
  var gr = gradeRec(_hdr && _hdr.leagues ? _hdr.leagues[name] : null, 'league'), t = esc(name);
  if (!gr || !gr.cls) return '<span class="small muted">' + t + '</span>';
  return '<span class="small ' + gr.cls + (gr.few ? ' g-few' : '') + '" title="' + t + ' con los 🎯 desde el 22 oct: ' + gr.won +
         ' ganados y ' + gr.lost + ' perdidos · deja ' + signed(gr.per) + ' de cada 100 apostados' +
         (gr.few ? ' · pocos partidos todavía' : '') + '">' + t + '</span>';
}
// v2.32.0 (21-dic-26). El dueño: "sí, pon también el color en los picks de Próximos". Con la regla de Resultados: el
// pick 🎯 con los 🎯 de su tipo, el pick sin 🎯 con todos los de su tipo («Todos los picks»); el que pierde, en rojo (v2.33.0)
function upPick(label, rule){
  var ty = _hdr && _hdr.types ? _hdr.types[rule ? 'rule' : 'all'] : null;
  var gr = gradeRec(ty ? ty[label] : null, 'type'), t = esc(label);
  if (!gr || !gr.cls) return t;
  return '<span class="' + gr.cls + (gr.few ? ' g-few' : '') + '" title="' + t + (rule ? ' con los 🎯' : ' con todos los picks') +
         ' desde el 22 oct: ' + gr.won + ' ganados y ' + gr.lost + ' perdidos · deja ' + signed(gr.per) + ' de cada 100 apostados' +
         (gr.few ? ' · pocos partidos todavía' : '') + '">' + t + '</span>';
}
function dyMark(kind, name){
  var gr = _dyGroup === 'parlays' ? null : dyGrade(_res, _dyGroup, kind, name);
  if (!gr || !gr.cls) return esc(name);
  return '<span class="' + gr.cls + (gr.few ? ' g-few' : '') + '" title="' + esc(name) + ' desde el ' + sinceTxt() + ': ' + gr.won +
         ' ganados y ' + gr.lost + ' perdidos · deja ' + signed(gr.per) + ' de cada 100 apostados' +
         (gr.few ? ' · pocos partidos todavía' : '') + '">' + esc(name) + '</span>';
}
function dayRes(i){
  if (i.apart) return dayRes1(i) + APART_TAG;
  return dayRes1(i);
}
function dayRes1(i){
  if (i.status === 'live') return '<span style="color:var(--yellow)">● ' + (i.family === 'Parlay' ? 'en juego' : 'en vivo' + (i.clock ? ' ' + esc(i.clock) : '')) + '</span>';
  if (i.status === 'waiting') return '⏳ <span class="muted">esperando el resultado</span>';
  if (i.status === 'postponed') return '⏸ <span class="muted">se pospuso</span>';
  if (i.status === 'upcoming') return '🕒 <span class="muted">' + esc(i.time) + ' · todavía no empieza</span>';
  var w = i.result === 'win' || i.result === 'half_win', l = i.result === 'loss' || i.result === 'half_loss';
  return (w ? '✅' : l ? '❌' : '↔️ devuelto') +
    (i.decided_live ? ' <span class="small muted" title="Ya se decidió con el partido en juego; se cobra cuando termine">ya se decidió (en vivo ' + esc(i.clock) + ')</span>' :
     i.provisional ? ' <span class="small muted" title="Ya terminó; se cobra en la noche (córners y tarjetas, en 1 o 2 días)">por confirmar</span>' : '');
}
function dayMoney(i){
  if (i.status !== 'done') return '';
  if (i.apart) return i.profit === null || i.profit === undefined ? '' : '<span class="muted" title="No cuenta: salió con la forma de antes">(' + money(i.profit) + ')</span>';
  return i.profit === null || i.profit === undefined ? '<span class="muted" title="Sin momio de PlayDoit">—</span>' : _units(i.profit);
}
function dyRow(it, isP, date){
  var dc = date ? '<td class="nw">' + shortDay(date) + ' ' + MESES[_ymdDate(date).getUTCMonth()] + '</td>' : '';
  return isP ? '<tr>' + dc + '<td class="nw">' + esc(it.time) + '</td><td>' + esc(it.match) + '</td><td class="small">' + esc(it.type) + '</td>' +
               '<td class="nw">' + esc(it.odds || '') + '</td><td>' + dayRes(it) + '</td><td>' + dayMoney(it) + '</td></tr>' :
    '<tr>' + dc + '<td class="hide-sm muted small">' + dyMark('league', it.league) + '</td><td>' + esc(it.match) + '</td>' +
    '<td class="sc">' + (it.score ? it.score[0] + ' - ' + it.score[1] : '') + '</td>' +
    '<td>' + (it.rule && _dyGroup === 'picks' ? '🎯 ' : '') + famIcon(it.family) + ' ' + dyMark('type', it.type) + '</td>' +
    '<td>' + dayRes(it) + '</td><td>' + dayMoney(it) + '</td></tr>';
}
function trendText(t){
  if (!t || !t.last) return '';
  var s = '<b>Últimos 7 días:</b> ' + (t.last.days ? _units(t.last.units) + ' · ' + t.last.won + ' ganados y ' + t.last.lost + ' perdidos · ' +
          t.last.green + (t.last.green === 1 ? ' día' : ' días') + ' en verde y ' + t.last.red + ' en rojo' : '<span class="muted">nada terminado</span>');
  if (t.prev.days) {
    var dir = t.direction === 'sube' ? ' → <span class="pos"><b>↗ va subiendo</b></span>' :
              t.direction === 'baja' ? ' → <span class="neg"><b>↘ va bajando</b></span>' : t.direction === 'igual' ? ' → <b>va igual</b>' : '';
    s += '<br><b>Los 7 anteriores:</b> ' + _units(t.prev.units) + ' · ' + t.prev.won + ' ganados y ' + t.prev.lost + ' perdidos' + dir;
  }
  if (t.best) s += '<br>Mejor día: <a onclick="pickDay(\'' + t.best.date + '\')">' + fullDay(t.best.date) + '</a> ' + _units(t.best.units) +
                   ' · peor día: <a onclick="pickDay(\'' + t.worst.date + '\')">' + fullDay(t.worst.date) + '</a> ' + _units(t.worst.units);
  if (t.streak >= 2) s += ' · <b>' + t.streak + ' días seguidos en ' + t.streak_sign + '</b>';
  return s;
}
function renderDays(){
  if (!_dy) return;
  if (!_dy.groups[_dyGroup]) _dyGroup = 'rule';
  var g = _dy.groups[_dyGroup], days = g.days, today = mxday(), i, h = '';
  var rp = el('dranges').getElementsByTagName('span');
  for (i = 0; i < rp.length; i++) rp[i].className = 'pill' + (rp[i].getAttribute('data-r') === _dyRange ? ' on' : '');
  el('dtrend').innerHTML = trendText(g.trend);
  if (!_dyDay) _dyDay = 'all';                           // al abrir: el total desde el 22 oct
  var all = _dyDay === 'all';
  // los botones: Todo, Hoy, Ayer y los últimos días con algo; cualquier otro, en el calendario
  var yest = mxday(new Date().getTime() - 86400000), list = [today, yest], n = 0;
  for (i = days.length - 1; i >= 0 && n < 8; i--) {
    var dd = days[i].date;
    if (dd !== today && dd !== yest && (days[i].n || days[i].pending)) { list.push(dd); n++; }
  }
  h = '<span class="pill all' + (all ? ' on' : '') + '" onclick="pickDay(\'all\')" title="Todos los resultados desde el ' + sinceTxt() + '">Todo desde el ' + sinceTxt() + '</span>';
  for (i = 0; i < list.length; i++)
    h += '<span class="pill' + (list[i] === _dyDay ? ' on' : '') + '" onclick="pickDay(\'' + list[i] + '\')">' +
         (i < 2 ? dayName(list[i]) : shortDay(list[i])) + '</span>';
  h += '<input type="date" id="dpick" min="' + esc(g.since || _dy.since) + '" max="' + today + '" value="' + (all ? '' : esc(_dyDay)) +
       '" onchange="pickDay(this.value)" title="Elige cualquier día desde el ' + sinceTxt() + '">';
  el('dchips').innerHTML = h;
  var x = all ? null : findDay(days, _dyDay), isP = _dyGroup === 'parlays', what = isP ? 'parlays' : 'picks';
  var older = dyNext(days, _dyDay, -1), newer = dyNext(days, _dyDay, 1);
  var title = all ? 'Todo desde el ' + sinceTxt() + ' · ' + g.total.n + ' ' + what + ' cobrados' :
              (dayName(_dyDay) === fullDay(_dyDay) ? '' : dayName(_dyDay) + ' · ') + fullDay(_dyDay);
  el('dtitle').innerHTML = '<span class="arr' + (older ? '' : ' off') + '" onclick="dyStep(-1)" title="El día anterior con ' + what + '">‹</span>' +
    '<span class="dname">' + esc(title) + '</span>' +
    '<span class="arr' + (newer ? '' : ' off') + '" onclick="dyStep(1)" title="' + (newer === 'all' ? 'Volver al total' : 'El día siguiente con ' + what) + '">›</span>';
  el('dhead').innerHTML = '<tr>' + (all ? '<th>Día</th>' : '') + (isP ? '<th>Hora</th><th>Parlay</th><th>Partidos</th><th>Momio</th><th>Resultado</th><th>Ganancia</th>' :
    '<th class="hide-sm">Liga</th><th>Partido</th><th>Marcador</th><th>Apuesta</th><th>Resultado</th><th>Ganancia</th>') + '</tr>';
  el('dmore').style.display = 'none';
  el('dlegend').innerHTML = isP ? '' : 'Desde el ' + sinceTxt() + ', liga o pick en <span class="g-good">verde</span>: deja 10 o más de cada 100 apostados · ' +
    'en <span class="g-mid">amarillo</span>: más o menos (deja de 0 a 10) · en <span class="g-bad">rojo</span>: pierde (la liga, como en la gráfica por liga) · ' +
    'tenue: pocos partidos';
  if (all) {
    var t = g.total, pend = 0, prov = 0, rows = [], k;
    for (i = days.length - 1; i >= 0; i--) {
      pend += days[i].pending || 0; prov += days[i].provisional || 0;
      for (k = 0; k < days[i].items.length; k++) rows.push([days[i].date, days[i].items[k]]);
    }
    el('dkpis').innerHTML = t.n || pend ? kpi(t.won, '✅ Ganados', 'pos') + kpi(t.lost, '❌ Perdidos', 'neg') +
      (t.push ? kpi(t.push, '↔️ Devueltos') : '') + kpi(p100(t.hit), '% de acierto') +
      kpi(money(t.units), 'Desde el ' + sinceTxt() + ', apostando ' + stakeTxt() + ' a cada uno', t.units >= 0 ? 'pos' : 'neg') +
      (pend ? kpi(pend, '⏳ Faltan (en juego o por empezar)') : '') +
      (prov ? kpi(prov, 'Por confirmar (se cobran en la noche)') : '') : '';
    h = '';
    for (i = 0; i < rows.length && i < _dyShown; i++) h += dyRow(rows[i][1], isP, rows[i][0]);
    el('ditems').innerHTML = h || '<tr><td colspan="7" class="muted">Todavía no hay ' + DY_NAMES[_dyGroup] + '.</td></tr>';
    if (rows.length > _dyShown) {
      el('dmore').style.display = '';
      el('dmore').textContent = 'Ver más · faltan ' + (rows.length - _dyShown) + ', del más nuevo al más viejo';
    }
  } else if (!x || !x.items.length) {
    el('dkpis').innerHTML = '';
    el('ditems').innerHTML = '<tr><td colspan="6" class="muted">Ese día no hubo ' + DY_NAMES[_dyGroup] + '.</td></tr>';
  } else {
    var cls = x.units >= 0 ? 'pos' : 'neg', ccls = x.cum >= 0 ? 'pos' : 'neg';
    el('dkpis').innerHTML = kpi(x.won, '✅ Ganados', 'pos') + kpi(x.lost, '❌ Perdidos', 'neg') +
      (x.push ? kpi(x.push, '↔️ Devueltos') : '') + kpi(p100(x.hit), '% de acierto') +
      kpi(money(x.units), 'Ese día, apostando ' + stakeTxt() + ' a cada uno', x.n ? cls : '') +
      kpi(money(x.cum), 'Acumulado desde el ' + sinceTxt() + ' hasta ese día', ccls) +
      (x.pending ? kpi(x.pending, '⏳ Faltan (en juego o por empezar)') : '') +
      (x.provisional ? kpi(x.provisional, 'Por confirmar (se cobran en la noche)') : '');
    h = '';
    for (i = 0; i < x.items.length; i++) h += dyRow(x.items[i], isP, null);
    el('ditems').innerHTML = h;
  }
  // la gráfica de cada día: solo los días con algo terminado, en el rango elegido
  var from = _dyRange === 'all' ? '' : mxday(new Date().getTime() - (+_dyRange - 1) * 86400000);
  var shown = [], labels = [], bars = [], colors = [], cum = [];
  for (i = 0; i < days.length; i++) if (days[i].n && days[i].date >= from) shown.push(days[i]);
  for (i = 0; i < shown.length; i++) {
    labels.push(shortDay(shown[i].date) + ' ' + MESES[_ymdDate(shown[i].date).getUTCMonth()]);
    bars.push(Math.round(shown[i].units * STAKE)); cum.push(Math.round(shown[i].cum * STAKE));
    colors.push(shown[i].date === _dyDay ? '#60a5fa' : shown[i].units >= 0 ? '#22c55e' : '#ef4444');
  }
  chart('cdays', { type: 'bar', data: { labels: labels, datasets: [
      { label: 'Ese día', data: bars, backgroundColor: colors, yAxisID: 'd' },
      { label: 'Acumulado desde el ' + sinceTxt(), data: cum, type: 'line', borderColor: '#fbbf24', fill: false, yAxisID: 'd', pointRadius: 2 }] },
    options: { legend: { labels: { fontColor: '#94a3b8', boxWidth: 12 } },
      // después del clic: redibujar la gráfica dentro de su propio evento la dejaba en null (setHoverStyle)
      onClick: function(evt, els){ if (els && els.length) { var dd = shown[els[0]._index].date; setTimeout(function(){ pickDay(dd); }, 0); } },
      scales: { xAxes: [{ ticks: { maxTicksLimit: 16, fontColor: '#94a3b8' } }],
                // desde el cero: con un solo día (los por lógica, v2.24.0) la escala iba de +30 a +32
                yAxes: [{ id: 'd', position: 'left', ticks: { fontColor: '#94a3b8', beginAtZero: true, callback: function(v){ return signed(v); } } }] },
      tooltips: { callbacks: {
        title: function(it){ return fullDay(shown[it[0].index].date); },
        label: function(it, data){
          var dd = shown[it.index];
          return it.datasetIndex === 0 ? 'Ese día: ' + signed(it.yLabel) + ' · ' + dd.won + ' ganados y ' + dd.lost + ' perdidos' :
                 'Acumulado: ' + signed(it.yLabel); } } } } });
  // por semana
  var wl = [], wv = [], wc = [];
  for (i = 0; i < g.weeks.length; i++) {
    if (g.weeks[i].week < from.slice(0, 10) && _dyRange !== 'all' && i < g.weeks.length - 5) continue;
    wl.push('sem. del ' + shortDate(g.weeks[i].week)); wv.push(Math.round(g.weeks[i].units * STAKE));
    wc.push(g.weeks[i].units >= 0 ? '#22c55e' : '#ef4444');
  }
  var wk = g.weeks.slice(g.weeks.length - wl.length);
  chart('cweeks', { type: 'bar', data: { labels: wl, datasets: [{ label: 'La semana', data: wv, backgroundColor: wc }] },
    options: { legend: { display: false },
      scales: { xAxes: [{ ticks: { fontColor: '#94a3b8' } }], yAxes: [{ ticks: { fontColor: '#94a3b8', beginAtZero: true, callback: function(v){ return signed(v); } } }] },
      tooltips: { callbacks: { label: function(it){ var w = wk[it.index];
        return signed(it.yLabel) + ' · ' + w.won + ' ganados y ' + w.lost + ' perdidos · acierto ' + p100(w.hit); } } } } });
  if (_dyGroup === 'logic') renderLogicCasas(g.casas || []);
  // todos los días, del más nuevo
  h = '';
  for (i = days.length - 1; i >= 0; i--) {
    var d = days[i];
    if (!d.n && !d.pending) continue;
    h += '<tr class="' + (d.date === _dyDay ? 'on' : '') + '" onclick="pickDay(\'' + d.date + '\')"><td class="nw">' + fullDay(d.date) +
         (d.pending ? ' <span class="small muted">· faltan ' + d.pending + '</span>' : '') + '</td>' +
         '<td class="sc">' + d.won + '-' + d.lost + '</td><td>' + p100(d.hit) + '</td><td>' + (d.n ? _units(d.units) : '') + '</td>' +
         '<td>' + _units(d.cum) + '</td></tr>';
  }
  el('dlist').innerHTML = h || '<tr><td colspan="5" class="muted">Todavía no hay ' + DY_NAMES[_dyGroup] + ' terminados.</td></tr>';
  renderStakes(g, all ? findDay(days, today) : x);
}
// lo más que se llegó a ir perdiendo desde el punto más alto del acumulado (1u)
function maxDrop(days){
  var peak = 0, worst = 0;
  for (var i = 0; i < days.length; i++) {
    if (days[i].cum > peak) peak = days[i].cum;
    if (peak - days[i].cum > worst) worst = peak - days[i].cum;
  }
  return worst;
}
// v2.20.0: lo mismo apostando 50, 100, 250, 500 o 1,000 a cada uno (toca una fila para ver todo así)
function renderStakes(g, x){
  var t = g.trend, dd = maxDrop(g.days), h = '', i;
  var money1 = function(u, s){ return u === null || u === undefined ? '<span class="muted">—</span>' :
                                 '<span class="' + (u >= 0 ? 'pos' : 'neg') + '">' + signed(u * s) + '</span>'; };
  el('xshead').innerHTML = '<tr><th>A cada uno</th><th>Desde el ' + sinceTxt() + '</th><th>Últimos 7 días</th><th>' + esc(dayName(_dyDay === 'all' ? mxday() : _dyDay)) + '</th>' +
    '<th class="hide-sm">Mejor día</th><th class="hide-sm">Peor día</th>' +
    '<th title="Lo más que se llegó a ir perdiendo desde el punto más alto del acumulado">Peor bajada</th></tr>';
  for (i = 0; i < STAKES.length; i++) {
    var s = STAKES[i];
    h += '<tr class="' + (s === STAKE ? 'on' : '') + '" onclick="setStake(' + s + ')" style="cursor:pointer" title="Ver toda la página apostando ' + stakeTxt(s) + '">' +
         '<td>💵 ' + stakeTxt(s) + '</td><td>' + money1(g.total.units, s) + '</td>' +
         '<td>' + money1(t.last.days ? t.last.units : null, s) + '</td><td>' + money1(x && x.n ? x.units : null, s) + '</td>' +
         '<td class="hide-sm">' + money1(t.best ? t.best.units : null, s) + '</td><td class="hide-sm">' + money1(t.worst ? t.worst.units : null, s) + '</td>' +
         '<td>' + (dd ? '<span class="neg">' + signed(-dd * s) + '</span>' : '0') + '</td></tr>';
  }
  el('xsbody').innerHTML = h;
  var n = g.total.n, what = _dyGroup === 'parlays' ? 'parlays' : 'apuestas';
  el('xsnote').innerHTML = n ? 'Desde el ' + sinceTxt() + ' se cobraron <b>' + n + '</b> ' + what + ': apostando ' + stakeTxt() + ' a cada uno se jugaron <b>' +
    stakeTxt(n * STAKE) + '</b> en total y quedan ' + _units(g.total.units) + '. "Peor bajada": lo que había que aguantar sin dejar de apostar, ' +
    'desde el mejor momento hasta el peor que vino después.' : '';
}
function loadDays(fresh){
  getJSON('/api/board/days' + (fresh ? '?fresh=1' : ''), function(d){ _dy = d; renderDays(); },
    function(msg){ el('ditems').innerHTML = '<tr><td class="muted">' + esc(msg) + '</td></tr>'; });
}
(function(){
  var rp = el('dranges').getElementsByTagName('span');
  for (var j = 0; j < rp.length; j++)
    rp[j].onclick = function(){ _dyRange = this.getAttribute('data-r'); _storeSet('drange', _dyRange); renderDays(); };
  el('dmore').onclick = function(){ _dyShown += 50; renderDays(); };
})();

// ── Por liga (v2.10.0, 7-nov-26) ──
// El dueño: "necesito que me des un resumen de los partidos que tenemos hasta
// hoy, pero me lo ordenes por ligas, dime cuántas se ganaron y cuántas se
// perdieron", y luego: "solamente quiero ver los partidos de hoy". Abre en Hoy
// (con lo que falta: en juego, esperando el resultado o por empezar); "Desde el
// 22 oct" es todo lo ya cobrado. Cada liga en orden alfabético, o por la
// columna que toque; al tocarla se ven sus partidos.
var _lg = null, _lgPeriod = _storeGet('lperiod', 'today'), _lgGroup = _storeGet('lgroup', 'picks'),
    _lgSort = _storeGet('lsort', 'name'), _lgOpen = {};
var LG_SORTS = ['name', 'n', 'won', 'lost', 'pending', 'hit', 'units'];
function wlBar(won, lost){
  var n = won + lost;
  return n ? '<span class="wl"><span class="w" style="width:' + (won / n * 100) + '%"></span>' +
             '<span class="l" style="width:' + (lost / n * 100) + '%"></span></span>' : '';
}
// "2026-11-07" → "sábado 7 nov"
function longDay(ymd){
  var p = String(ymd).split('-'), d = new Date(Date.UTC(+p[0], +p[1] - 1, +p[2], 12));
  return DIAS[d.getUTCDay()].toLowerCase() + ' ' + (+p[2]) + ' ' + MESES[+p[1] - 1];
}
// las columnas de la tabla; "⏳ Faltan" solo en Hoy
function lgCols(today){
  // en el celular solo el ícono (la tabla no cabe con las palabras)
  var c = [['name', 'Liga', ''], ['n', 'Partidos', 'sc'], ['won', '✅<span class="hide-sm"> Ganados</span>', 'sc'],
           ['lost', '❌<span class="hide-sm"> Perdidos</span>', 'sc']];
  if (today) c.push(['pending', '⏳<span class="hide-sm"> Faltan</span>', 'sc']);
  c.push(['hit', 'Ganados de cada 100', 'hide-sm'], ['units', 'Apostando ' + stakeTxt() + ' a cada uno', 'sc']);
  return c;
}
function lgIcon(r){
  if (r === 'win' || r === 'half_win') return '✅';
  if (r === 'loss' || r === 'half_loss') return '❌';
  return '↔️';
}
function lgSorted(list, key){
  var out = list.slice();
  if (key === 'name') return out;                          // ya viene en orden alfabético
  out.sort(function(a, b){
    var x = a[key] === null ? -1 : a[key], y = b[key] === null ? -1 : b[key];
    return (y - x) || (a.name < b.name ? -1 : 1);
  });
  return out;
}
function lgCells(x, today){
  var unpriced = x.n - x.pending - x.priced;
  return '<td class="sc">' + x.n + (x.push ? ' <span class="small muted">(' + x.push + (x.push === 1 ? ' anulado' : ' anulados') + ')</span>' : '') + '</td>' +
    '<td class="sc pos">' + x.won + '</td><td class="sc neg">' + x.lost + '</td>' +
    (today ? '<td class="sc">' + (x.pending ? x.pending : '<span class="muted">—</span>') + '</td>' : '') +
    '<td class="hide-sm nw">' + wlBar(x.won, x.lost) + (x.hit === null ? '—' : Math.round(x.hit * 100)) + '</td>' +
    '<td class="sc">' + _units(x.units) + (unpriced > 0 ? ' <span class="small muted" title="' + unpriced +
      (unpriced === 1 ? ' partido sin momio de PlayDoit: cuenta en ganados y perdidos, no en la ganancia'
                      : ' partidos sin momio de PlayDoit: cuentan en ganados y perdidos, no en la ganancia') + '">*</span>' : '') + '</td>';
}
function lgRow(lg, open, minN, today){
  var few = lg.few && !today;
  return '<tr class="r' + (few ? ' few' : '') + '" data-lg="' + esc(lg.name) + '" title="' +
    (few ? 'Pocos partidos: menos de ' + minN + ', todavía no dice mucho. ' : '') + 'Toca para ver sus partidos">' +
    '<td>' + (open ? '▾ ' : '▸ ') + esc(lg.name) + '</td>' + lgCells(lg, today) + '</tr>';
}
// un partido de la liga abierta: hoy, cómo va; desde el 22 oct, la fecha y lo que dejó
function lgMatch(m, showStar, today, span){
  var pick = esc(m.match) + ' · ' + (showStar && m.rule ? '🎯 ' : '') + esc(m.type), head, tail = '';
  if (m.status === 'live') {
    head = '<span style="color:var(--yellow)">●</span>';
    tail = ' · <span style="color:var(--yellow)">en vivo' + (m.clock ? ' ' + esc(m.clock) : '') + '</span>';
  } else if (m.status === 'waiting') {
    head = '⏳'; tail = ' · <span class="muted">esperando el resultado</span>';
  } else if (m.status === 'postponed') {
    head = '⏸'; tail = ' · <span class="muted">se pospuso: no se jugó a esta hora</span>';
  } else if (m.status === 'upcoming') {
    head = '🕒 <span class="muted">' + esc(m.time) + '</span>'; tail = ' · <span class="muted">todavía no empieza</span>';
  } else {
    head = lgIcon(m.result) + (today ? '' : ' <span class="muted">' + shortDate(m.date) + '</span> ·');
    tail = ' · ' + (m.profit === null || m.profit === undefined ? '<span class="muted" title="Sin momio de PlayDoit">—</span>' : _units(m.profit)) +
      (m.decided_live ? ' <span class="small muted" title="Ya se decidió con el partido en juego: se cobra cuando termine">· ya se decidió' +
        (m.clock ? ' (en vivo ' + esc(m.clock) + ')' : '') + '</span>' :
       m.provisional ? ' <span class="small muted" title="Ya terminó: se cobra en la noche (córners y tarjetas, en 1 o 2 días)">· por confirmar</span>' : '');
  }
  return '<tr class="sub"><td colspan="' + (span || 6) + '">' + head + ' ' + pick + tail + '</td></tr>';
}
function renderLeagues(){
  if (!_lg) return;
  if (!_lg.periods[_lgPeriod]) _lgPeriod = 'today';
  if (!_lg.periods[_lgPeriod][_lgGroup]) _lgGroup = 'picks';
  var today = _lgPeriod === 'today', cols = lgCols(today), i, j, h = '';
  if (LG_SORTS.indexOf(_lgSort) < 0 || (!today && _lgSort === 'pending')) _lgSort = 'name';
  var g = _lg.periods[_lgPeriod][_lgGroup], t = g.total;
  var pills = el('lperiods').getElementsByTagName('span');
  for (i = 0; i < pills.length; i++) pills[i].className = 'pill' + (pills[i].getAttribute('data-p') === _lgPeriod ? ' on' : '');
  el('lnote').innerHTML = (today
    ? 'Los partidos de hoy, <b>' + esc(longDay(_lg.today)) + '</b>. Los que ya terminaron cuentan aunque se cobren en la noche ' +
      '(córners y tarjetas, en 1 o 2 días): salen "por confirmar".'
    : (_lgGroup === 'logic' ? 'Desde el ' + sinceTxt() + ' (el primer pick por lógica)' : 'Desde el 22 oct (cuando se corrigió el programa)') +
      ', solo partidos ya terminados y cobrados.') +
    ' La ganancia es apostando ' + stakeTxt() + ' a cada pick al momio de PlayDoit. Toca una liga para ver sus partidos; toca un título para ordenar.';
  el('lkpis').innerHTML = kpi(t.n, today ? (t.n === 1 ? 'Partido hoy' : 'Partidos hoy') : (t.n === 1 ? 'Partido terminado' : 'Partidos terminados')) +
    kpi(t.won, '✅ Ganados', 'pos') + kpi(t.lost, '❌ Perdidos', 'neg') +
    (t.push ? kpi(t.push, '↔️ Anulados') : '') +
    (today ? kpi(t.pending, '⏳ Faltan: en juego o por empezar') : '') +
    kpi(t.hit === null ? '—' : Math.round(t.hit * 100), 'Ganados de cada 100') +
    kpi(money(t.units), 'Apostando ' + stakeTxt() + ' a cada uno', t.units >= 0 ? 'pos' : 'neg') +
    kpi(g.leagues.length, g.leagues.length === 1 ? 'Liga' : 'Ligas');
  for (i = 0; i < cols.length; i++)
    h += '<th data-s="' + cols[i][0] + '" class="' + cols[i][2] + (cols[i][0] === _lgSort ? ' on' : '') + '">' + cols[i][1] + '</th>';
  el('lhead').innerHTML = h;
  var ths = el('lhead').getElementsByTagName('th');
  for (i = 0; i < ths.length; i++)
    ths[i].onclick = function(){ _lgSort = this.getAttribute('data-s'); _storeSet('lsort', _lgSort); renderLeagues(); };
  h = '';
  var ls = lgSorted(g.leagues, _lgSort);
  for (i = 0; i < ls.length; i++) {
    var open = !!_lgOpen[ls[i].name];
    h += lgRow(ls[i], open, _lg.min_n, today);
    if (open) for (j = 0; j < ls[i].matches.length; j++) h += lgMatch(ls[i].matches[j], _lgGroup === 'picks', today, cols.length);
  }
  h = ls.length ? h + '<tr class="tot"><td>Total</td>' + lgCells(t, today) + '</tr>'
                : '<tr><td colspan="' + cols.length + '" class="muted">' +
                  (today ? 'Hoy no hay partidos con pick.' : 'Todavía no hay partidos terminados.') + '</td></tr>';
  el('lbody').innerHTML = h;
  var trs = el('lbody').getElementsByTagName('tr');
  for (i = 0; i < trs.length; i++) if (trs[i].getAttribute('data-lg') !== null)
    trs[i].onclick = function(){ var n = this.getAttribute('data-lg'); _lgOpen[n] = !_lgOpen[n]; renderLeagues(); };
}
function loadLeagues(fresh){
  getJSON('/api/board/leagues' + (fresh ? '?fresh=1' : ''), function(d){ _lg = d; renderLeagues(); },
    function(msg){ el('lbody').innerHTML = '<tr><td colspan="6" class="muted">' + esc(msg) + '</td></tr>'; });
}
(function(){
  var i, pills = el('lperiods').getElementsByTagName('span');
  for (i = 0; i < pills.length; i++)
    pills[i].onclick = function(){ _lgPeriod = this.getAttribute('data-p'); _storeSet('lperiod', _lgPeriod); renderLeagues(); };
})();

// ── Resultados (v2.20.0): un solo selector para Por día, Por liga y por tipo de apuesta ──
var _rsel = _storeGet('rsel', 'rule');
if (['rule', 'picks', 'parlays', 'logic'].indexOf(_rsel) < 0) _rsel = 'rule';
function applySel(){
  _dyGroup = _rsel;
  if (_rsel !== 'parlays') { _resGroup = _rsel; _lgGroup = _rsel; }
  var pills = el('rsel').getElementsByTagName('span'), lg = _rsel === 'logic';
  for (var i = 0; i < pills.length; i++) if (pills[i].getAttribute('data-g'))
    pills[i].className = 'pill' + (pills[i].getAttribute('data-g') === _rsel ? ' on' : '');
  el('rpicksonly').style.display = _rsel === 'parlays' ? 'none' : '';
  el('rparlaynote').style.display = _rsel === 'parlays' ? '' : 'none';
  // v2.24.0 (9-dic-26), el dueño: "necesito ver en el dashboard los resultados de los partidos por lógica,
  // necesito visibilidad con gráficas así como el otro": lo mismo que los del programa, desde su primer pick
  el('rlogicnote').style.display = lg ? '' : 'none';
  el('rlogiconly').style.display = lg ? '' : 'none';
  el('rlogicnote').innerHTML = '🧠 <b>Los picks por lógica</b> (un pick por partido solo con los datos y la lógica, sin el mercado): ' +
    '<b>solo para medir si le ganan a las casas, no son para apostar</b> y no cambian el 🎯. Cuentan desde el ' + sinceTxt() +
    ', apostando ' + stakeTxt() + ' a cada uno al momio aproximado de PlayDoit. Los 9 de Champions del 9 dic salieron con la forma de antes: se ven, pero no cuentan.';
  el('drall').textContent = 'Desde el ' + sinceTxt();
  el('lpsince').innerHTML = '📊 Desde el ' + sinceTxt();
  el('lpsince').title = 'Todos los partidos ya cobrados desde el ' + sinceTxt();
  el('lgsince').textContent = sinceTxt();
  el('rtsince').textContent = sinceTxt();
  el('rworsth').textContent = '❌ Fallos en los que ' + (lg ? 'la lógica estaba más segura' : 'el programa estaba más seguro');
}
// desde la pestaña Por lógica: Resultados con los picks por lógica
function openLogicResults(){ _rsel = 'logic'; _storeSet('rsel', _rsel); applySel(); showTab('resultados'); renderDays(); renderResults(); renderLeagues(); }
// cuántos ganó la lógica contra lo que esperaban las casas y ella misma, sumando desde el primero
function renderLogicCasas(c){
  var labels = [], won = [], casas = [], mine = [], i;
  for (i = 0; i < c.length; i++) {
    labels.push(shortDay(c[i].date) + ' ' + MESES[_ymdDate(c[i].date).getUTCMonth()]);
    won.push(c[i].won); casas.push(c[i].exp_c); mine.push(c[i].exp_logic);
  }
  chart('clogic', { type: 'line', data: { labels: labels, datasets: [
      { label: 'Ganó la lógica', data: won, borderColor: '#22c55e', backgroundColor: '#22c55e', fill: false, pointRadius: 3 },
      { label: 'Lo que esperaban las casas', data: casas, borderColor: '#94a3b8', backgroundColor: '#94a3b8', fill: false, pointRadius: 2 },
      { label: 'Lo que esperaba la lógica', data: mine, borderColor: '#a78bfa', backgroundColor: '#a78bfa', borderDash: [6, 4], fill: false, pointRadius: 0 }] },
    options: { legend: { labels: { fontColor: '#94a3b8', boxWidth: 12 } },
      scales: { xAxes: [{ ticks: { maxTicksLimit: 16, fontColor: '#94a3b8' } }], yAxes: [{ ticks: { fontColor: '#94a3b8', beginAtZero: true } }] },
      tooltips: { mode: 'index', intersect: false, callbacks: {
        title: function(it){ return fullDay(c[it[0].index].date) + ' · ' + c[it[0].index].n + ' cobrados hasta ese día'; },
        label: function(it, data){ return data.datasets[it.datasetIndex].label + ': ' + (it.datasetIndex ? Number(it.yLabel).toFixed(1) : it.yLabel); } } } } });
  var last = c.length ? c[c.length - 1] : null;
  el('clogicnote').innerHTML = last ? 'Van <b>' + last.n + '</b> cobrados con momio de las casas: la lógica ganó <b>' + last.won + '</b>, las casas esperaban ' +
    last.exp_c.toFixed(1) + ' y la lógica ' + last.exp_logic.toFixed(1) + '. ' + (last.won > last.exp_c ? 'Por ahora va arriba de las casas.' :
    last.won < last.exp_c ? 'Por ahora va abajo de las casas.' : 'Por ahora va igual que las casas.') +
    (last.n < 30 ? ' Con menos de 30 todavía no dice mucho.' : '') :
    'Todavía no hay picks por lógica cobrados con momio de las casas: los primeros se cobran en la noche.';
}
(function(){
  var pills = el('rsel').getElementsByTagName('span');
  for (var i = 0; i < pills.length; i++) if (pills[i].getAttribute('data-g'))
    pills[i].onclick = function(){ _rsel = this.getAttribute('data-g'); _storeSet('rsel', _rsel); applySel();
                                   renderDays(); renderResults(); renderLeagues(); };
  applySel();
  var more = el('rmore');                       // "Más gráficas": se dibujan al abrirlas
  if (more && more.addEventListener)
    more.addEventListener('toggle', function(){ _chartsOpen = more.open; if (more.open) loadCharts(); });
})();

// ── Parlay (v2.6.0, 3-nov-26; con bono desde v2.9.0, 6-nov-26) ──
// El dueño: "quiero agregar la función parley…". v2.9.0: favoritos de 65%+ con
// pago anticipado; el bono de PlayDoit se paga sobre la ganancia (3 = 5%,
// 4 = 7.5%, 5 = 10%, 6 = 15%, 9 = 35%). Entre semana, el del día (4 a 6) y el de
// un horario (3 o más que empiezan juntos, con las alineaciones de todos).
// v2.15.0 (16-nov-26): sábado y domingo, la escalera del fin de semana (de 3,
// de 6 y de 9, también con las ligas de 70+ sin pago anticipado).
// v2.34.0 (23-dic-26), el dueño: "veo múltiples picks ganados pero el parlay sigue
// sin mostrar nada" → ningún 🎯 fuera: de 3 a 5 de cualquier día ('corrido') y dos
// de 9 el fin de semana. Los que siguen en juego se quedan arriba hasta que terminan.
var _px = null;
function pxIcon(x){
  if (x.pa_paid && (x.result === 'win')) return '<span title="Pago anticipado: fue 2 goles arriba y PlayDoit la pagó como ganada">⚡✅</span>';
  if (x.result === 'win' || x.result === 'half_win') return '✅';
  if (x.result === 'loss' || x.result === 'half_loss') return '❌';
  if (x.result === 'push' || x.result === 'stale') return '<span title="Anulada: el parlay sigue con las demás">↔</span>';
  if (x.live && x.live.status === 'live') return '<span class="small muted">● ' + esc(x.live.clock || 'en vivo') + '</span>';
  if (x.live && x.live.status === 'postponed') return '<span class="muted" title="Se pospuso: no se jugó a esta hora">⏸</span>';
  return x.started ? '<span class="muted" title="Ya empezó">⏳</span>' : '<span class="muted">·</span>';
}
function pxStatus(p){
  if (!p) return '<span class="muted">—</span>';
  var prov = p.settled ? '' : ' <span class="small muted" title="Con el marcador final; cuenta en el historial cuando se liquide">provisional</span>';
  if (p.status === 'win') return '<span class="pos">✅ ' + money(p.profit) + '</span>' + prov;
  if (p.status === 'loss') return '<span class="neg">❌ ' + money(-1) + '</span>' + prov;
  if (p.status === 'push') return '↔ anulado' + prov;
  return '<span class="muted">⏳ ' + p.won_legs + ' de ' + p.k + ' ganados hasta ahora</span>';
}
function pxLineup(x){
  if (x.started) return '';
  if (x.lineup) return ' <span class="small" title="' + esc('Ya se revisó con la alineación (' + x.lineup + ')') + '">· 📋 con alineación</span>';
  if (x.no_lineups) return ' <span class="muted small" title="ESPN no publica alineaciones de esta liga: revísala antes de apostar.">· ESPN no publica alineación</span>';
  return ' <span class="muted small" title="La alineación sale ~1 h antes del partido.">· ⏳ falta la alineación</span>';
}
function pxReady(d){
  var p = d.parlay;
  if (!p || p.status !== 'pending') return '';
  if (p.locked) return '<span class="small muted">🔒 ya empezó: así quedó</span>';
  var one = d.kind !== 'horario', what = one ? 'la alineación del primer partido' : 'las alineaciones de todos';
  if (d.ready) return '<span class="small pos">📋 ya revisado con ' + what + '</span><span class="small muted">apuéstalo antes de las ' + mxtime(d.lock) + '</span>';
  return '<span class="small muted" title="Las alineaciones salen ~1 h antes; el parlay se revisa cada 30 min y Telegram lo manda en la última revisión antes de su primer partido">⏳ ' +
    (one ? 'falta ' : 'faltan ') + what + (one ? ' (sale' : ' (salen') + ' ~1 h antes) · puede cambiar hasta las ' + mxtime(d.lock) + '</span>';
}
// "~14%" → "1 de cada 7": la probabilidad de ganarlo dicha en veces
function pxOdds(p){
  if (!p) return '—';
  var n = Math.round(1 / p);
  return n > 1 ? 'más o menos 1 de cada ' + n + ' veces' : p100(p);
}
var PX_LADDER = {finde3: 3, finde6: 6, finde9: 9};
// los días de México de un parlay: [primero, último]
function pxDays(d){
  var a = mxday(d.slot), b = a;
  for (var i = 0; i < d.legs.length; i++) { var x = mxday(d.legs[i].kickoff); if (x > b) b = x; }
  return [a, b];
}
function pxDay(ymd){ var p = ymd.split('-'); return DIAS[new Date(Date.UTC(+p[0], +p[1] - 1, +p[2], 12)).getUTCDay()].toLowerCase() + ' ' + (+p[2]); }
function pxName(d){
  if (d.kind === 'corrido') {
    var ds = pxDays(d);
    return 'Parlay de ' + d.legs.length + ' del ' + pxDay(ds[0]) + (ds[1] !== ds[0] ? ' al ' + pxDay(ds[1]) : '') + (d.seq > 1 ? ' #' + d.seq : '');
  }
  if (d.kind === 'finde9' && d.seq > 1) return 'Segundo parlay de 9 del fin de semana';
  if (d.kind === 'dia') return 'Parlay del día' + (d.seq > 1 ? ' (' + d.seq + ')' : '');
  if (PX_LADDER[d.kind]) return 'Parlay de ' + PX_LADDER[d.kind] + ' del fin de semana' + (d.seq > 1 ? ' (' + d.seq + ')' : '');
  return 'Parlay de las ' + mxtime(d.slot);
}
function pxBonus(p){
  return p.bonus ? Math.round(p.bonus * 1000) / 10 + '%' : '';
}
// other (25-nov-26): el gemelo de otros mercados, solo para medir
function pxBlock(d, other){
  var p = d.parlay, ds = pxDays(d), several = ds[0] !== ds[1];
  var h = '<div class="small" style="margin:6px 0 4px"><b>' + pxName(d) + '</b> · ' + p.k + ' partidos' +
    (other ? ' <span class="muted">(con otros mercados: solo para medir)</span>' :
     (d.kind === 'horario' ? ' <span class="muted">(empiezan a la misma hora: se arma ya con todas las alineaciones)</span>' : '') +
     (d.kind === 'finde9' && d.seq > 1 ? ' <span class="muted">(8 partidos del otro de 9 y uno distinto: se apuesta aparte)</span>' : '') +
     (d.kind === 'corrido' && several ? ' <span class="muted">(de varios días: se apuesta completo antes del primero)</span>' : '')) + '</div>';
  h += '<div class="tbl" style="margin-bottom:8px"><table><thead><tr><th>Hora</th><th>Partido</th><th>Apuesta</th><th>Momio</th>' +
       (other ? '<th class="hide-sm" title="De cada 100 partidos así, cuántas veces sale según las casas, sin su margen">Sale</th>' :
        '<th class="hide-sm" title="De cada 100 partidos así, cuántos gana este equipo según Pinnacle">Gana</th>') + '<th></th></tr></thead><tbody>';
  for (var i = 0; i < d.legs.length; i++) {
    var x = d.legs[i];
    h += '<tr><td class="nw">' + (several ? pxDay(mxday(x.kickoff)).replace(/^(...)\S*/, '$1') + ' · ' : '') + mxtime(x.kickoff) + '</td><td>' + esc(x.match) + '<div class="small muted">' + esc(x.league) + '</div></td>' +
         '<td><b>' + esc(x.label) + '</b>' + (x.pa ? ' <span class="small" title="Pago anticipado: si va 2 goles arriba, PlayDoit la paga como ganada aunque luego le empaten">⚡</span>' : '') +
         pxLineup(x) + '</td><td class="nw">' + esc(x.odds_us || '') + '</td><td class="hide-sm nw" title="De cada 100 partidos así, cuántos gana según Pinnacle">' +
         (x.market === null || x.market === undefined ? '—' : Math.round(x.market * 100) + ' de 100') + '</td>' +
         '<td class="sc"' + (x.provisional ? ' title="Provisional: ya terminó; se confirma cuando se cobre"' : '') + '>' + pxIcon(x) + '</td></tr>';
  }
  h += '</tbody></table><div class="xsum"><span title="Momio del parlay en PlayDoit (el aproximado de cada partido, multiplicado)">paga <b>' + esc(p.odds_us || '—') + '</b></span>' +
       (p.bonus ? '<span title="PlayDoit suma este bono a la ganancia">con el bono de ' + pxBonus(p) + ': <b class="big">' + esc(p.odds_bonus_us || '—') + '</b></span>' : '') +
       '<span class="muted" title="Probabilidad de que salgan todos (según Pinnacle; el pago anticipado la sube un poco): ~' + p100(p.p_market) + '">se gana ' + pxOdds(p.p_market) + '</span>' +
       '<span>' + pxStatus(p) + '</span>' +
       (other ? '<span class="small muted">solo para medir: no es para apostar</span>' : pxReady(d)) + '</div></div>';
  return h;
}
// ¿va arriba? los de hoy en adelante y los de antes que siguen en juego (un parlay puede durar 3 días)
function pxOpen(d, today){ return d.day >= today || d.parlay.status === 'pending'; }
// los 🎯 por jugar que todavía no van en ningún parlay (v2.34.0)
function pxAlone(){
  var seen = {}, out = [], i, j, now = new Date().getTime();
  for (i = 0; i < _px.parlays.length; i++)
    for (j = 0; j < _px.parlays[i].legs.length; j++) { var x = _px.parlays[i].legs[j]; seen[x.key + '|' + mxday(x.kickoff)] = 1; }
  for (i = 0; i < _up.length; i++) {
    var m = _up[i], pk = m.pick || {};
    if (!pk.rule || !pk.label || pk.punished || new Date(m.match_date).getTime() <= now || seen[m.key + '|' + mxday(m.match_date)]) continue;
    out.push('<b>' + esc(pk.label) + '</b> <span class="muted">(' + pxDay(mxday(m.match_date)) + ' · ' + mxtime(m.match_date) + ')</span>');
  }
  if (!out.length) return '';
  return '<div class="small" style="margin:6px 0 10px">🎯 ' + (out.length === 1 ? 'Espera' : 'Esperan') + ' compañía: ' + out.join(', ') +
    '. <span class="muted">Un parlay necesita ' + _px.rules.flow_min + ' recomendados que empiecen en ' + _px.rules.flow_days +
    ' días; si no aparecen, ' + (out.length === 1 ? 'ese partido queda' : 'esos partidos quedan') + ' fuera.</span></div>';
}
// el historial de los parlays terminados (los que siguen en juego, arriba)
function pxHist(list, today){
  var h = '';
  for (var i = 0; i < list.length; i++) {
    var d = list[i], p = d.parlay;
    if (p.status === 'pending') continue;
    var legs = [];
    for (var j = 0; j < d.legs.length; j++)
      legs.push(pxIcon(d.legs[j]) + ' ' + esc(d.legs[j].label) + ' <span class="muted">· ' + esc(d.legs[j].match) + '</span>');
    h += '<tr><td class="nw">' + shortDate(d.day) + '</td><td class="nw">' + pxName(d) + '</td><td class="small">' + legs.join('<br>') +
         '</td><td class="nw">' + esc(p.odds_bonus_us || p.odds_us || '') + (p.bonus ? ' <span class="small muted">(' + pxBonus(p) + ')</span>' : '') +
         '</td><td class="nw">' + pxStatus(p) + '</td></tr>';
  }
  return h;
}
function renderParlay(){
  if (!_px) return;
  var i, h = '', today = mxday(), r = _px.rules;
  var more = el('xmore') && el('xmore').open;             // si lo abrió, se queda abierto al actualizar
  el('xrule').innerHTML = '<b>Todos los recomendados 🎯 van en un parlay</b>, del día que sea. Cada parlay se apuesta aparte, antes de su primer partido.<br>' +
    '<b>De ' + r.flow_min + ' a ' + r.flow_max + ' partidos:</b> los que empiezan en los mismos ' + r.flow_days + ' días, en orden de hora. ' +
    '<b>De ' + r.big + ', el fin de semana:</b> uno con los ' + r.big + ' más fuertes y, si hay ' + (r.big + 1) + ' recomendados o más, otro que cambia uno.' +
    '<details id="xmore"' + (more ? ' open' : '') + '><summary>Ver el detalle</summary>' +
    '🎯 = un equipo muy favorito (según Pinnacle gana ' + Math.round(r.strong * 100) + ' de cada 100 partidos así o más) que paga ' + esc(r.min_odds_us) + ' o mejor' +
    (r.price_band ? '; si gana menos de ' + Math.round(r.price_band * 100) + ' de cada 100, solo cuando su momio llega al mínimo' : '') +
    '. Ligas con pago anticipado ⚡ (si el equipo va 2 goles arriba, PlayDoit la paga como ganada aunque luego le empaten): ' + esc(r.leagues.join(', ')) +
    '. Con ' + Math.round(r.wide_fav * 100) + ' de cada 100 o más, también: ' + esc(r.wide_leagues.join(', ')) + '.<br>' +
    'El primer partido que queda se junta con los que siguen; si hay más de ' + r.flow_max + ' a la vista, van de ' + r.flow_min + ' en ' + r.flow_min +
    '. Los dos de ' + r.big + ' comparten ' + (r.big - 1) + ' partidos; los demás van en un solo parlay. ' +
    'Ningún parlay empieza antes de las ' + r.ladder_from_hour + ':00 de México.<br>' +
    'PlayDoit suma un bono a la ganancia: 3 partidos +5%, 4 +7.5%, 5 +10%, 9 +35%.</details>';
  var next = [], lastDay = '';
  for (i = _px.parlays.length - 1; i >= 0; i--) if (pxOpen(_px.parlays[i], today)) next.push(_px.parlays[i]);   // del más próximo
  for (i = 0; i < next.length; i++) {
    if (next[i].day !== lastDay) {
      h += '<div class="day">' + dayLabel(next[i].day) + (next[i].day < today ? ' <span class="small muted">· siguen en juego</span>' : '') + '</div>';
      lastDay = next[i].day;
    }
    h += pxBlock(next[i]);
  }
  el('xnext').innerHTML = (h || '<div class="muted" style="margin-bottom:6px">Por ahora no hay parlay: hacen falta ' + r.flow_min + ' recomendados 🎯 que empiecen en ' +
    r.flow_days + ' días. Se revisa cada 30 min; Telegram manda el parlay en la última revisión antes de su primer partido.</div>') + pxAlone();
  var t = _px.record.all, tc = _px.record.corrido || {n: 0}, t9 = _px.record.finde9 || {n: 0}, ta = _px.record.antes || {n: 0};
  el('xkpis').innerHTML = kpi(t.n, 'Parlays terminados') + kpi(t.won, '✅ Ganados', 'pos') + kpi(t.lost, '❌ Perdidos', 'neg') +
    kpi(money(t.units), 'Apostando ' + stakeTxt() + ' a cada parlay (con el bono)', t.units >= 0 ? 'pos' : 'neg') +
    kpi(t.legs ? t.legs_won + ' / ' + t.legs : '—', 'Partidos de los parlays que salieron (' + p100(t.legs_hit) + ')') +
    kpi(t.pa, '⚡ Cobrados por ir 2 goles arriba') +
    kpi(tc.n ? money(tc.units) + ' en ' + tc.n : '—', 'De ' + r.flow_min + ' a ' + r.flow_max + ' (desde el 24 dic)') +
    kpi(t9.n ? money(t9.units) + ' en ' + t9.n : '—', 'De 9') +
    kpi(ta.n ? money(ta.units) + ' en ' + ta.n : '—', 'Los de antes (del día, de un horario, de 3 y de 6)');
  el('xhist').innerHTML = pxHist(_px.parlays, today) ||
    '<tr><td colspan="5" class="muted">Todavía no hay parlays con bono terminados: se guardan desde el 6 de noviembre.</td></tr>';
}
// ── El gemelo de otros mercados, solo para medir (v2.16.0, 25-nov-26) ──
// El dueño: "podemos hacer diferentes, como un parlay de ganar y otro con los
// diferentes mercados". Cada parlay con bono tiene un gemelo con los mismos
// partidos y la apuesta más segura de otro mercado; se compara con él.
var _pm = null;
function renderOther(){
  if (!_pm) return;
  var i, h = '', today = mxday(), pr = _pm.pair || {}, o = pr.other || {n: 0}, b = pr.bono || {n: 0};
  el('mrule').innerHTML = 'Cada parlay de arriba tiene un <b>gemelo</b>: los mismos partidos, a la misma hora, pero en vez del ganador ' +
    'lleva la apuesta más segura de <b>otro mercado</b> de cada partido (goles, ambos anotan, córners o tarjetas): la que más sale según las casas, ' +
    'de ' + Math.round((_pm.other_min_prob || 0.6) * 100) + ' de cada 100 o más, a -500 o mejor. No tiene pago anticipado (ese es solo del ganador). ' +
    '<b>No es para apostar y no llega a Telegram:</b> sirve para ver con partidos reales qué sale más. En la historia, los parlays de goles ' +
    'pierden unos 3 de cada 100 apostados.';
  el('mkpis').innerHTML = kpi(o.n, 'Comparados (ya terminaron los dos)') +
    kpi(o.n ? o.won + ' de ' + o.n : '—', '✅ Ganados con otros mercados') +
    kpi(b.n ? b.won + ' de ' + b.n : '—', '✅ Los mismos con el ganador') +
    kpi(o.n ? money(o.units) : '—', 'Con otros mercados, apostando ' + stakeTxt() + ' a cada uno', o.units >= 0 ? 'pos' : 'neg') +
    kpi(b.n ? money(b.units) : '—', 'Los mismos con el ganador (con el bono)', b.units >= 0 ? 'pos' : 'neg') +
    kpi(o.legs ? o.legs_won + ' / ' + o.legs : '—', 'Partidos que salieron con otros mercados (' + p100(o.legs_hit) + ')') +
    kpi(b.legs ? b.legs_won + ' / ' + b.legs : '—', 'Con el ganador (' + p100(b.legs_hit) + ')');
  var next = [], lastDay = '';
  for (i = _pm.parlays.length - 1; i >= 0; i--) if (pxOpen(_pm.parlays[i], today)) next.push(_pm.parlays[i]);
  for (i = 0; i < next.length; i++) {
    if (next[i].day !== lastDay) { h += '<div class="day">' + dayLabel(next[i].day) + '</div>'; lastDay = next[i].day; }
    h += pxBlock(next[i], true);
  }
  el('mnext').innerHTML = h || '<div class="muted">Por ahora no hay gemelos por jugar: salen con cada parlay con bono que tenga 3 partidos o más ' +
    'con una apuesta segura de otro mercado.</div>';
  el('mhist').innerHTML = pxHist(_pm.parlays, today) ||
    '<tr><td colspan="5" class="muted">Todavía no hay gemelos terminados: se guardan desde el 25 de noviembre.</td></tr>';
}
function loadParlay(){
  getJSON('/api/board/parlay', function(d){ _px = d; renderParlay(); },
    function(msg){ el('xnext').innerHTML = '<div class="muted">' + esc(msg) + '</div>'; });
  getJSON('/api/board/parlay?rule=medir', function(d){ _pm = d; renderOther(); },
    function(msg){ el('mrule').innerHTML = esc(msg); });
}

// ── Por lógica (v2.23.0, 8-dic-26) ──
// El dueño: "una nueva pestaña … por lógica … le haremos más caso a los datos, nuestras funciones,
// simulaciones y la lógica de un especialista". Eligió 1a, todos los mercados, 3a, 4a y 5a: un pick por
// partido sin el mercado, solo para ver y medir; no cambia el 🎯 ni llega a Telegram.
// v2.29.0 (18-dic-26): con el diseño de Próximos y Partidos. El dueño: "necesito que sea parecido al de los
// partidos normales, con filtros y ordenados, también con sus estadísticas". Los filtros de arriba (liga, tipo de
// apuesta y equipo) cambian todo: las cuentas, lo por jugar, lo ya jugado y las tablas por tipo y por liga.
var _gk = null, _gkDet = {}, _gkPlayed = null, _gkPlayedMsg = '', _gkDay = '', _gkSort = 'hora', _gkRes = '',
    _gkShown = 100, _gkOrd = { type: ['n', -1], league: ['n', -1] };
function gkPct(v){ return v === null || v === undefined ? '—' : String(Math.round(v * 100)); }
function gkUs(v){ return v === null || v === undefined ? '—' : (v > 0 ? '+' : '') + v; }
function gkIsWon(res){ return res === 'win' || res === 'half_win'; }
function gkIsLost(res){ return res === 'loss' || res === 'half_loss'; }
function gkFilters(){
  return { lg: el('gkleague').value, fam: el('gkfam').value, q: String(el('gkteam').value || '').toLowerCase() };
}
function gkFiltered(){ var f = gkFilters(); return !!(f.lg || f.fam || f.q); }
function gkPass(f, league, family, teams){
  return (!f.lg || league === f.lg) && (!f.fam || family === f.fam) && (!f.q || String(teams).toLowerCase().indexOf(f.q) >= 0);
}
// Las cuentas de lo ya cobrado, con las reglas del veredicto (logic_board.record): sin los de la forma de antes;
// contra las casas, solo los ganados o perdidos con su probabilidad. Los "por confirmar" y los que se juegan van
// aparte (wait): cuentan cuando se cobran en la noche
function gkStats(rows){
  var s = { n: 0, won: 0, lost: 0, push: 0, priced: 0, units: 0, n_c: 0, won_c: 0, exp_c: 0, exp_logic: 0, wait: 0 }, i;
  for (i = 0; i < rows.length; i++) {
    var pk = rows[i].pick, res = pk.result, w = gkIsWon(res), l = gkIsLost(res);
    if (pk.apart) continue;
    if (pk.provisional || res === 'pending') { s.wait++; continue; }
    if (!w && !l && res !== 'push') continue;                      // anulado o sin datos
    s.n++;
    if (w) s.won++;
    if (l) s.lost++;
    if (res === 'push') s.push++;
    if (pk.profit !== null && pk.profit !== undefined) { s.priced++; s.units += pk.profit; }
    if ((w || l) && pk.market !== null && pk.market !== undefined) {
      s.n_c++; if (w) s.won_c++; s.exp_c += pk.market; s.exp_logic += pk.model || 0;
    }
  }
  s.hit = s.won + s.lost ? s.won / (s.won + s.lost) : null;
  s.extra = s.n_c ? Math.round(1000 * (s.won_c - s.exp_c) / s.n_c) / 10 : null;
  return s;
}
// ── Por jugar: como Próximos (la barra local / empate / visitante de la lógica y, delgada, la de las casas) ──
function gkRow(r, i, showDay){
  var t = String(r.match).split(' vs '), b = r.bar || {}, xg = r.xg;
  var started = new Date(r.match_date).getTime() <= new Date().getTime();
  var tip = b.logic ? 'La lógica: ' + p100(b.logic[0]) + ' / ' + p100(b.logic[1]) + ' / ' + p100(b.logic[2]) +
            (b.casas ? '  ·  Las casas: ' + p100(b.casas[0]) + ' / ' + p100(b.casas[1]) + ' / ' + p100(b.casas[2]) : '  ·  sin momios de las casas') +
            (xg ? '  ·  Goles esperados: ' + xg[0].toFixed(1) + ' - ' + xg[1].toFixed(1) : '') : '';
  var gap = r.casas === null || r.casas === undefined || r.logic === null || r.logic === undefined ? null :
            Math.round(r.logic * 100) - Math.round(r.casas * 100);
  return '<div class="m"><div class="mr gk" onclick="openLogic(' + i + ')">' +
    '<div class="time">' + (showDay ? '<span class="small muted">' + shortDay(mxday(r.match_date)) + '</span>' : '') + mxtime(r.match_date) +
    '<span class="small muted">' + esc(r.league) + '</span></div>' +
    '<div class="t h">' + esc(t[0]) + '</div>' +
    '<div class="pbw">' + (b.logic ? probBar(b.logic, false, tip) + probBar(b.casas, true, tip) : '') +
    (xg ? '<div class="small muted" style="margin-top:3px;text-align:center" title="Goles esperados según la lógica">⚽ ' + xg[0].toFixed(1) + ' - ' + xg[1].toFixed(1) + '</div>' : '') + '</div>' +
    '<div class="t">' + esc(t[1] || '') + '</div>' +
    '<div class="pk" title="' + esc(r.reason || '') + '">' + r.icon + ' <b>' + esc(r.label) + '</b>' +
    (r.us ? ' <span class="muted">' + esc(r.us) + '</span>' : '') +
    '<div class="small">🧠 <b>' + gkPct(r.logic) + '</b> de cada 100 <span class="muted">· las casas ' + gkPct(r.casas) +
    (gap === null ? '' : ' (<span class="' + (gap >= 0 ? 'pos' : 'neg') + '">' + (gap >= 0 ? '+' : '') + gap + '</span>)') + '</span></div>' +
    '<div class="small muted">lo normal ' + esc(r.normal || 'en su liga') + ' ' + gkPct(r.base) + '</div>' +
    (started ? '<div class="small muted">● ya empezó</div>' : '') + '</div></div>' +
    '<div class="det" id="gkd' + i + '"></div></div>';
}
function gkVenue(name, v, where){
  if (!v || !v.n) return '<tr><td>' + esc(name) + ' ' + where + '</td><td colspan="7" class="muted">sin partidos guardados</td></tr>';
  return '<tr><td>' + esc(name) + ' ' + where + '</td><td>' + v.n + '</td><td>' + v.w + '-' + v.d + '-' + v.l + '</td><td>' +
         v.gf.toFixed(1) + '</td><td>' + v.ga.toFixed(1) + '</td><td>' + v.scored + '</td><td>' + v.conceded + '</td><td>' + v.over25 + '</td></tr>';
}
function gkEurope(name, e, comp){
  // lo que lleva en la Champions esta temporada (9-dic-26): aparte de su liga
  if (!e || !e.n) return '<tr><td>' + esc(name) + ' en la ' + esc(comp) + ' esta temporada</td><td colspan="7" class="muted">todavía no juega</td></tr>';
  return '<tr><td>' + esc(name) + ' en la ' + esc(comp) + ' esta temporada</td><td>' + e.n + '</td><td>' + e.w + '-' + e.d + '-' + e.l + '</td><td>' +
         e.gf.toFixed(1) + '</td><td>' + e.ga.toFixed(1) + '</td><td colspan="3" class="muted">—</td></tr>';
}
function gkTimes(x){
  // 1.29 → "29 de cada 100 más"; 0.72 → "28 de cada 100 menos"
  var d = Math.round((x - 1) * 100);
  return d === 0 ? 'lo mismo' : Math.abs(d) + ' de cada 100 ' + (d > 0 ? 'más' : 'menos');
}
function gkLeagueLine(t){
  if (!t) return '';
  if (!t.league) return esc(t.league_name) + ': cuenta lo que lleva en Europa';
  return 'los de ' + esc(t.league_name) + ' meten ' + gkTimes(t.factor[0]) + ' y reciben ' + gkTimes(t.factor[1]);
}
function gkProp(f, prop, name){
  var p = (f.props || {})[prop];
  if (!p) return '';
  var team = function(n, t, verb){ return t ? esc(n) + ' ' + verb + ' ' + t[0].toFixed(1) + ' y ' + (prop === 'corners' ? 'le sacan ' : 'su rival ve ') + t[1].toFixed(1) : ''; };
  var who = [team(f.home, p.home, prop === 'corners' ? 'saca' : 've'), team(f.away, p.away, prop === 'corners' ? 'saca' : 've')];
  // v2.26.0: las tarjetas con el estilo (faltas de los dos y posesión del visitante), con lo que salía sin él
  var st = p.style !== null && p.style !== undefined && Math.abs(p.style - 1) >= 0.005 && p.mu_no_style !== undefined ?
           ' · por cómo juegan ' + (p.style > 1 ? 'sube ' : 'baja ') + Math.round(Math.abs(p.style - 1) * 100) + '% (sin eso, ' + p.mu_no_style.toFixed(1) + ')' : '';
  return '<div>' + (prop === 'corners' ? '⛳' : '🟨') + ' <b>' + name + '</b>: se esperan ' + p.mu.toFixed(1) + ' (lo normal en su liga ' +
         p.league_mu.toFixed(1) + ')' + st + (who[0] || who[1] ? ' · ' + who.join(' · ') + ' por partido' : '') + '</div>';
}
// cuánto pesa cada parte de los goles: los picks de antes del 22-dic-26 no traen data_w y fueron mitad y mitad
function gkShare(g, program){
  if (g.model && g.data && !g.data_w) return 'mitad ';
  if (!g.data_w) return '';
  return Math.round((program ? 1 - g.data_w : g.data_w) * 100) + ' de cada 100 ';
}
function logicDetailHtml(d, pick){
  var f = d.facts || {}, g = f.goals || {}, v = f.venue || {}, b = f.h2h, eu = f.europe, h = '<div class="small" style="margin-top:6px">', i;
  var inLeague = eu ? ' en su liga' : '';
  if (g.logic) {
    h += '<div>⚽ <b>Goles esperados</b>: ' + esc(f.home) + ' ' + g.logic[0].toFixed(1) + ' · ' + esc(f.away) + ' ' + g.logic[1].toFixed(1) +
         ' <span class="muted">(' + gkShare(g, 1) + 'el programa ' + (g.model ? g.model[0].toFixed(1) + '-' + g.model[1].toFixed(1) : '—') +
         ' y ' + gkShare(g, 0) + 'lo que mete y recibe cada uno ' + (g.data ? g.data[0].toFixed(1) + '-' + g.data[1].toFixed(1) : '—') +
         (eu ? ' en su liga y en la ' + esc(eu.comp_name) + ', con cómo les va en Europa a los de su liga' : '') +
         '; lo normal en ' + (eu ? 'la ' + esc(eu.comp_name) : 'su liga') + ' ' + g.base[0].toFixed(1) + '-' + g.base[1].toFixed(1) +
         (g.h2h_w ? '; entre ellos pesa ' + Math.round(g.h2h_w * 100) + ' de cada 100' : '') + ')</span></div>';
  }
  h += '<table style="margin-top:6px"><thead><tr><th>Equipo</th><th>Partidos</th><th title="Ganó-empató-perdió">G-E-P</th><th>Mete</th><th>Recibe</th>' +
       '<th>Anotó en</th><th>Recibió gol en</th><th>Más de 2.5</th></tr></thead><tbody>' +
       gkVenue(f.home, v.home, 'en casa' + inLeague) + gkVenue(f.away, v.away, 'de visitante' + inLeague) +
       (eu ? gkEurope(f.home, (eu.home || {}).eur, eu.comp_name) + gkEurope(f.away, (eu.away || {}).eur, eu.comp_name) : '') + '</tbody></table>';
  if (eu) h += '<div>🏟️ <b>Cómo les va en Europa a los de su liga</b>, contra lo que dice su liga: ' + gkLeagueLine(eu.home) +
               (eu.away && (eu.away.league !== eu.home.league || !eu.away.league) ? ' · ' + gkLeagueLine(eu.away) : '') + '</div>';
  h += gkProp(f, 'corners', 'Córners') + gkProp(f, 'cards', 'Tarjetas');
  if (b && b.n) {
    h += '<div>🤝 <b>Entre ellos</b>: ' + b.n + ' partidos · ' + esc(f.home) + ' ganó ' + b.w + ', empataron ' + b.d + ' y ' + esc(f.away) + ' ganó ' + b.l +
         ' · ' + b.goals.toFixed(1) + ' goles por partido · ambos anotaron en ' + b.btts +
         (b.corners !== null && b.corners !== undefined ? ' · ' + b.corners.toFixed(1) + ' córners' : '') +
         (b.cards !== null && b.cards !== undefined ? ' · ' + b.cards.toFixed(1) + ' tarjetas' : '') + '</div>';
  }
  var rows = '', ms = f.markets || [];
  for (i = 0; i < ms.length; i++) {
    var m = ms[i], on = pick && m[0] === pick.market, gap = Math.round(m[3] * 100) - Math.round(m[4] * 100);   // 66 y 45 → +21
    rows += '<tr' + (on ? ' style="font-weight:bold"' : '') + '><td>' + esc(m[1]) + (on ? ' <span class="small">← pick</span>' : '') + '</td><td>' + gkPct(m[3]) +
            '</td><td>' + gkPct(m[4]) + '</td><td class="' + (gap >= 0 ? 'pos' : 'neg') + '">' + (gap >= 0 ? '+' : '') + gap +
            '</td><td>' + gkPct(m[5]) + (m[7] ? '<span class="muted" title="Sin momio real de esta línea: lo de las casas se calcula de su línea de 2.5">*</span>' : '') +
            '</td><td>' + gkUs(m[6]) + '</td></tr>';
  }
  h += '<div style="margin-top:8px"><b>Cada apuesta según la lógica</b> <span class="muted">· de cada 100: la lógica, lo normal en ' +
       (eu ? 'la ' + esc(eu.comp_name) : 'su liga') + ' y las casas. ' +
       'Diferencia: cuánto se sale de lo normal. El pick es el que más se sale con 60 de cada 100 o más (hasta 85).</span></div>' +
       '<table><thead><tr><th>Apuesta</th><th>Lógica</th><th>Lo normal</th><th>Diferencia</th><th>Casas</th><th>PlayDoit</th></tr></thead><tbody>' +
       rows + '</tbody></table>';
  return h + '</div>';
}
// Al abrir un partido: el porqué y cada apuesta según la lógica (/api/board/logic/<id>) y, abajo, los últimos
// partidos de cada uno, su alineación y cómo juegan (/api/match, lo mismo que en Próximos)
function gkDetailHtml(d, pick){
  return (d.reason ? '<div class="small" style="margin-top:6px">💡 ' + esc(d.reason) + '</div>' : '') + logicDetailHtml(d, pick);
}
function gkMatchHtml(d){
  return '<div class="small" style="margin:12px 0 6px"><b>📋 Sus últimos partidos</b> <span class="muted">· como en Próximos, es solo información</span></div>' +
         '<div class="two">' + teamPanel(d.home) + teamPanel(d.away) + '</div>' + styleHtml(d);
}
function gkFill(boxId, id, pick, key, date){
  var parts = { logic: null, match: null }, ck = 'gk|' + key + '|' + date;
  var paint = function(){
    var b = el(boxId);
    if (b) b.innerHTML = (parts.logic === null ? '<div class="muted small">Cargando…</div>' : parts.logic) +
                         (parts.match === null ? '<div class="muted small" style="margin-top:10px">Cargando sus últimos partidos…</div>' : parts.match);
  };
  if (!id) parts.logic = '';
  else if (_gkDet[id]) parts.logic = _gkDet[id];
  else getJSON('/api/board/logic/' + id, function(d){ parts.logic = _gkDet[id] = gkDetailHtml(d, pick); paint(); },
               function(msg){ parts.logic = '<div class="muted small">' + esc(msg) + '</div>'; paint(); });
  if (_detCache[ck]) parts.match = _detCache[ck];
  else if (!key) parts.match = '';
  else {
    var p = String(key).split(' vs ');
    getJSON('/api/match?home=' + encodeURIComponent(p[0]) + '&away=' + encodeURIComponent(p[1] || '') + '&date=' + encodeURIComponent(date),
      function(d){ parts.match = _detCache[ck] = gkMatchHtml(d); paint(); }, function(){ parts.match = ''; paint(); });
  }
  paint();
}
function openLogic(i){
  var r = _gk && _gk.upcoming[i], box = el('gkd' + i);
  if (!r || !box) return;
  var row = box.parentNode;
  row.className = row.className.indexOf('open') >= 0 ? row.className.replace(' open', '') : row.className + ' open';
  if (row.className.indexOf('open') >= 0) gkFill('gkd' + i, r.id, r, r.key, r.match_date);
}
function gkUpRows(){
  var f = gkFilters(), now = new Date().getTime(), out = [], i;
  for (i = 0; _gk && i < _gk.upcoming.length; i++) {
    var u = _gk.upcoming[i];
    if (_gkPlayed && new Date(u.match_date).getTime() <= now) continue;    // ya empezó: está en «Ya jugados», con su marcador
    if (gkPass(f, u.league, u.family, u.match)) out.push(i);
  }
  return out;
}
function gkSortKey(u){
  if (_gkSort === 'firme') return -(u.logic || 0);
  if (_gkSort === 'casas') return u.casas === null || u.casas === undefined || u.logic === null || u.logic === undefined ? 9 : u.casas - u.logic;
  if (_gkSort === 'momio') return -(u.odds || 0);
  return 0;
}
function gkSetDay(d){ _gkDay = d; renderGkUp(); }
function renderGkUp(){
  if (!_gk) return;
  var idx = gkUpRows(), days = [], seen = {}, list = [], byTime = _gkSort === 'hora', h = '', last = '', i, d;
  for (i = 0; i < idx.length; i++) { d = mxday(_gk.upcoming[idx[i]].match_date); if (!(d in seen)) { seen[d] = 0; days.push(d); } seen[d]++; }
  if (_gkDay && !(_gkDay in seen)) _gkDay = '';
  var bar = '<span class="pill' + (_gkDay ? '' : ' on') + '" onclick="gkSetDay(\'\')">Todos · ' + idx.length + '</span>';
  for (i = 0; i < days.length; i++)
    bar += '<span class="pill' + (_gkDay === days[i] ? ' on' : '') + '" onclick="gkSetDay(\'' + days[i] + '\')">' + dayLabel(days[i]) + ' · ' + seen[days[i]] + '</span>';
  el('gkdays').innerHTML = idx.length ? bar : '';
  for (i = 0; i < idx.length; i++) if (!_gkDay || mxday(_gk.upcoming[idx[i]].match_date) === _gkDay) list.push(idx[i]);
  if (!byTime) list.sort(function(a, b){ return (gkSortKey(_gk.upcoming[a]) - gkSortKey(_gk.upcoming[b])) || (a - b); });
  for (i = 0; i < list.length; i++) {
    var u = _gk.upcoming[list[i]];
    d = mxday(u.match_date);
    if (byTime && d !== last) { h += '<div class="day">' + dayLabel(d) + '</div>'; last = d; }
    h += gkRow(u, list[i], !byTime);
  }
  el('gknext').innerHTML = h || '<div class="muted">' + (gkFiltered() ? 'Sin partidos por jugar con estos filtros.' :
    'No hay partidos por jugar con pick por lógica: se arman en el morning y en el evening.') + '</div>';
  el('gkupn').textContent = '· ' + list.length + (list.length === 1 ? ' partido' : ' partidos');
}
// ── Ya jugados: como Partidos (marcador, córners, tarjetas y el pick con ✅/❌) ──
function gkPlayedRows(){
  var f = gkFilters(), out = [], i;
  for (i = 0; _gkPlayed && i < _gkPlayed.length; i++) {
    var r = _gkPlayed[i];
    if (gkPass(f, r.league, r.pick.family, r.home + ' ' + r.away)) out.push(i);
  }
  return out;
}
function gkRowsOf(idx){ var out = [], i; for (i = 0; i < idx.length; i++) out.push(_gkPlayed[idx[i]]); return out; }
function gkResKey(pk){ return gkIsWon(pk.result) ? 'won' : gkIsLost(pk.result) ? 'lost' : pk.result === 'pending' ? 'wait' : 'other'; }
function gkPlayedPick(pk){
  var res = pk.result, w = gkIsWon(res), l = gkIsLost(res);
  var tip = (pk.kind || pk.label) + ' · de cada 100: la lógica ' + gkPct(pk.model) + ', las casas ' + gkPct(pk.market) +
            (pk.provisional ? (pk.decided_live ? ' · ya se decidió con el marcador en vivo: cuenta cuando se cobre en la noche' :
                                                 ' · por confirmar: ya terminó, cuenta cuando se cobre en la noche') : '') +
            (res === 'pending' ? ' · esperando el resultado' : '') +
            (pk.apart ? ' · salió con su liga y la Champions revueltas: no cuenta' : '');
  var cash = (w || l) && pk.profit !== null && pk.profit !== undefined ?
             ' <span class="' + (pk.profit >= 0 ? 'pos' : 'neg') + '">' + (pk.apart ? '(' + money(pk.profit) + ')' : money(pk.profit)) + '</span>' : '';
  return '<span title="' + esc(tip) + '">' + (w ? '✅' : l ? '❌' : res === 'push' ? '↩️' : '⏳') + ' ' + famIcon(pk.family) + ' ' + esc(pk.label) + cash +
         (pk.pa_paid ? ' <span title="PlayDoit la pagó por ir 2 goles arriba">⚡</span>' : '') + '</span>' +
         (pk.provisional ? '<div class="small muted">' + (pk.decided_live ? 'ya se decidió en juego' : 'por confirmar') + '</div>' : '') +
         (pk.apart ? '<div class="small muted">forma de antes, no cuenta</div>' : '');
}
function gkPlayedRow(r, i){
  var pk = r.pick, done = gkIsWon(pk.result) || gkIsLost(pk.result) || pk.result === 'push';
  var score = r.score ? r.score[0] + ' - ' + r.score[1] + liveTag(r.live) :
              r.live && r.live.status === 'postponed' ? liveTag(r.live) :
              done ? '<span class="muted" title="Su marcador no está en la lista de partidos">—</span>' :
              '<span class="muted" title="Ya empezó; el marcador llega en unos minutos">⏳</span>';
  return '<tr class="r" onclick="openGkPlayed(' + i + ')"><td class="hide-sm muted small">' + esc(r.league) + '</td><td style="text-align:right">' + esc(r.home) +
         '</td><td class="sc">' + score + '</td><td>' + esc(r.away) + '</td><td>' +
         (r.corners ? r.corners[0] + '-' + r.corners[1] : '<span class="muted">—</span>') + '</td><td class="hide-sm">' +
         (r.cards === null || r.cards === undefined ? '<span class="muted">—</span>' : r.cards) + '</td>' +
         '<td class="small">' + gkPlayedPick(pk) + '</td><td>' + gkPct(pk.model) + '</td><td>' + gkPct(pk.market) + '</td>' +
         '<td class="hide-sm nw">' + esc(pk.us || '—') + '</td></tr>' +
         '<tr id="gkpr' + i + '" style="display:none"><td colspan="10"><div id="gkpd' + i + '"></div></td></tr>';
}
function openGkPlayed(i){
  var row = el('gkpr' + i), r = _gkPlayed && _gkPlayed[i];
  if (!row || !r) return;
  var show = row.style.display === 'none';
  row.style.display = show ? '' : 'none';
  if (show) gkFill('gkpd' + i, r.pick.id, { market: r.pick.mkt }, r.key, r.date + 'T00:00:00Z');
}
function gkSetRes(v){ _gkRes = v; _gkShown = 100; renderGkPlayed(); }
function renderGkPlayed(){
  var body = el('gkplayed'), i, h = '', last = '';
  if (!_gkPlayed) {
    body.innerHTML = '<tr><td colspan="10" class="muted">' + esc(_gkPlayedMsg || 'Cargando…') + '</td></tr>';
    el('gkres').innerHTML = ''; el('gkmore').style.display = 'none'; el('gkpn').textContent = '';
    return;
  }
  var base = gkPlayedRows(), c = { '': base.length, won: 0, lost: 0, wait: 0 }, list = [];
  for (i = 0; i < base.length; i++) { var k = gkResKey(_gkPlayed[base[i]].pick); if (k in c) c[k]++; }
  if (_gkRes && !c[_gkRes]) _gkRes = '';
  for (i = 0; i < base.length; i++) if (!_gkRes || gkResKey(_gkPlayed[base[i]].pick) === _gkRes) list.push(base[i]);
  var pills = [['', 'Todos'], ['won', '✅ Ganados'], ['lost', '❌ Perdidos'], ['wait', '⏳ Jugándose o sin resultado']], bar = '';
  for (i = 0; i < pills.length; i++)
    if (!pills[i][0] || c[pills[i][0]])
      bar += '<span class="pill' + (_gkRes === pills[i][0] ? ' on' : '') + '" onclick="gkSetRes(\'' + pills[i][0] + '\')">' + pills[i][1] + ' · ' + c[pills[i][0]] + '</span>';
  el('gkres').innerHTML = base.length ? bar : '';
  for (i = 0; i < list.length && i < _gkShown; i++) {
    var r = _gkPlayed[list[i]];
    if (r.date !== last) { h += '<tr class="dh"><td colspan="10">' + dayLabel(r.date) + '</td></tr>'; last = r.date; }
    h += gkPlayedRow(r, list[i]);
  }
  body.innerHTML = h || '<tr><td colspan="10" class="muted">' + (gkFiltered() ? 'Sin partidos jugados con estos filtros.' :
    'Todavía no hay picks por lógica jugados.') + '</td></tr>';
  el('gkmore').style.display = list.length > _gkShown ? 'block' : 'none';
  el('gkpn').textContent = '· ' + list.length + (list.length === 1 ? ' partido' : ' partidos');
}
// ── Las cuentas: arriba (con los filtros) y por tipo de apuesta y por liga (los títulos ordenan) ──
function renderGkVerdict(){
  if (!_gk) return;
  var v = esc(_gk.verdict + (_gk.old && _gk.old.note ? ' ' + _gk.old.note : ''));
  if (gkFiltered() && _gkPlayed) {
    var s = gkStats(gkRowsOf(gkPlayedRows()));
    v = '<b>Con estos filtros:</b> ' + (s.n_c ? 'la lógica ganó ' + s.won_c + ' de ' + s.n_c + ' con momio de las casas y ellas esperaban ' +
        s.exp_c.toFixed(1) + ' (' + (s.extra > 0 ? '+' : '') + s.extra + ' de cada 100).' + (s.n_c < 30 ? ' Con menos de 30 todavía no dice mucho.' : '') :
        'todavía no hay cobrados con momio de las casas.') + ' <span class="muted">En total: ' + v + '</span>';
  }
  el('gkverdict').innerHTML = v;
}
function renderGkKpis(){
  var box = el('gkkpis');
  if (!_gkPlayed) { box.innerHTML = '<div class="muted small">' + esc(_gkPlayedMsg || 'Cargando…') + '</div>'; return; }
  var s = gkStats(gkRowsOf(gkPlayedRows()));
  box.innerHTML = kpi(s.n, 'Cobrados') + kpi(s.won, '✅ Ganados', 'pos') + kpi(s.lost, '❌ Perdidos', 'neg') + kpi(p100(s.hit), 'Acierto') +
    kpi(s.n_c ? s.won_c + ' de ' + s.n_c : '—', 'Ganados con momio de las casas (ellas esperaban ' + s.exp_c.toFixed(1) + ')') +
    kpi(s.extra === null ? '—' : (s.extra > 0 ? '+' : '') + s.extra, 'De cada 100, de más contra las casas', (s.extra || 0) >= 0 ? 'pos' : 'neg') +
    kpi(s.priced ? money(s.units) : '—', 'Apostando ' + stakeTxt() + ' a cada uno al momio de PlayDoit', s.units >= 0 ? 'pos' : 'neg') +
    (s.wait ? kpi(s.wait, '⏳ Jugándose o por confirmar: cuentan cuando se cobran en la noche') : '');
  el('gkfilt').textContent = gkFiltered() ? '· con los filtros' : '';
}
function gkGroups(rows, keyOf){
  var by = {}, order = [], out = [], i, k;
  for (i = 0; i < rows.length; i++) { k = keyOf(rows[i]); if (!(k in by)) { by[k] = []; order.push(k); } by[k].push(rows[i]); }
  for (i = 0; i < order.length; i++) { var s = gkStats(by[order[i]]); s.name = order[i]; if (s.n) out.push(s); }
  return out;
}
var GK_COLS = [['name', ''], ['n', 'G-P'], ['hit', 'Acierto'], ['extra', 'Contra las casas'], ['units', 'Apostando']];
function gkSortBy(t, col){
  var o = _gkOrd[t];
  _gkOrd[t] = [col, o[0] === col ? -o[1] : (col === 'name' ? 1 : -1)];
  renderGkTables();
}
function gkOrder(list, o){
  list.sort(function(a, b){
    var x = a[o[0]], y = b[o[0]];
    if (o[0] === 'name') return o[1] * String(x).localeCompare(String(y), 'es');
    if ((x === null || x === undefined) !== (y === null || y === undefined)) return x === null || x === undefined ? 1 : -1;   // sin dato, al final
    return o[1] * ((x || 0) - (y || 0)) || b.n - a.n;
  });
  return list;
}
function gkTable(t, list, title, headId, bodyId){
  var o = _gkOrd[t], i, h = '<tr>', b = '';
  for (i = 0; i < GK_COLS.length; i++) {
    var on = o[0] === GK_COLS[i][0];
    h += '<th class="' + (on ? 'on' : '') + '" onclick="gkSortBy(\'' + t + '\', \'' + GK_COLS[i][0] + '\')"' +
         (i === 1 ? ' title="Ganados - perdidos (ordena por cuántos)"' : i === 3 ? ' title="Cuántos ganó contra cuántos esperaban las casas"' : '') + '>' +
         (i ? GK_COLS[i][1] : title) + (i === 4 ? ' ' + stakeTxt() : '') + (on ? (o[1] > 0 ? ' ▲' : ' ▼') : '') + '</th>';
  }
  el(headId).innerHTML = h + '</tr>';
  gkOrder(list, o);
  for (i = 0; i < list.length; i++) {
    var s = list[i];
    b += '<tr' + (s.n < 5 ? ' class="few" title="Pocos: menos de 5 cobrados, todavía no dice mucho"' : '') + '><td>' +
         (t === 'type' ? famIcon(s.name) + ' ' : '') + esc(s.name) + '</td><td class="sc">' + s.won + '-' + s.lost + '</td><td>' + p100(s.hit) + '</td><td class="vs">' +
         (s.n_c ? s.won_c + ' de ' + s.n_c + ' <span class="muted">(esperaban ' + s.exp_c.toFixed(1) + ')</span>' : '—') + '</td><td>' +
         (s.priced ? _units(s.units) : '—') + '</td></tr>';
  }
  el(bodyId).innerHTML = b || '<tr><td colspan="5" class="muted">' + (_gkPlayed ? 'Todavía no hay cobrados' + (gkFiltered() ? ' con estos filtros.' : '.') : 'Cargando…') + '</td></tr>';
}
function renderGkTables(){
  var rows = _gkPlayed ? gkRowsOf(gkPlayedRows()) : [];
  gkTable('type', gkGroups(rows, function(r){ return r.pick.family || '—'; }), 'Por tipo de apuesta', 'gktypeh', 'gktype');
  gkTable('league', gkGroups(rows, function(r){ return r.league || '—'; }), 'Por liga', 'gkleagueh', 'gkleagues');
}
function gkFillLeagues(){
  var seen = {}, list = [], i, lg;
  for (i = 0; _gk && i < _gk.upcoming.length; i++) { lg = _gk.upcoming[i].league; if (lg && !seen[lg]) { seen[lg] = 1; list.push(lg); } }
  for (i = 0; _gkPlayed && i < _gkPlayed.length; i++) { lg = _gkPlayed[i].league; if (lg && !seen[lg]) { seen[lg] = 1; list.push(lg); } }
  fillSelect('gkleague', list.sort(function(a, b){ return a.localeCompare(b, 'es'); }));
}
function renderGkAll(){
  el('gkclear').style.display = gkFiltered() ? '' : 'none';
  renderGkVerdict(); renderGkKpis(); renderGkUp(); renderGkPlayed(); renderGkTables();
}
function renderLogic(){
  if (!_gk) return;
  var r = _gk.rules;
  el('gkrule').innerHTML = 'No mira lo que dicen las casas. Los goles salen de lo que mete y recibe cada uno en su cancha ' +
    '(el local en casa y el visitante fuera, sus últimos ' + r.venue_n + ') contra lo normal de su liga, que pesa ' + Math.round(r.data_w * 100) + ' de cada 100, y de lo que espera el programa, que pesa ' + Math.round((1 - r.data_w) * 100) + '; ' +
    'entre ellos (con ' + r.h2h_min + ' partidos o más) mueve un poco, nunca más de ' + Math.round(r.h2h_max * 100) + ' de cada 100. Con eso se simula el partido ' +
    '(todos los marcadores posibles): goles, ambos anotan, ganador y doble oportunidad. Córners y tarjetas: lo que saca y le sacan a cada uno contra su liga, ' +
    'y la rivalidad entre ellos. En la Champions, cada uno se mide contra su propia liga, se ajusta con cómo les va en Europa a los de esa liga ' +
    'y cuenta aparte lo que lleva en la Champions esta temporada. <b>El pick es el más firme:</b> de lo que sale ' + Math.round(r.firm_min * 100) + ' de cada 100 o más (hasta ' +
    Math.round(r.firm_max * 100) + ', y a ' + esc(r.min_odds_us) + ' o mejor si PlayDoit lo paga), donde el partido más se sale de lo normal de su liga. ' +
    'Las casas y el momio de PlayDoit se ven al lado solo para comparar.';
  gkFillLeagues();
  renderGkAll();
}
function loadLogic(fresh){
  getJSON('/api/board/logic', function(d){ _gk = d; _gkDet = {}; renderLogic(); },
    function(msg){ el('gknext').innerHTML = '<div class="muted">' + esc(msg) + '</div>'; });
  getJSON('/api/board/logic/played' + (fresh ? '?fresh=1' : ''), function(d){ _gkPlayed = d.rows || []; _gkPlayedMsg = ''; gkFillLeagues(); renderGkAll(); },
    function(msg){ _gkPlayedMsg = msg; if (!_gkPlayed) renderGkAll(); });
}
el('gkleague').onchange = el('gkfam').onchange = function(){ _gkShown = 100; renderGkAll(); };
el('gkteam').onkeyup = function(){ _gkShown = 100; renderGkAll(); };
el('gksort').onchange = function(){ _gkSort = this.value; renderGkUp(); };
el('gkmore').onclick = function(){ _gkShown += 100; renderGkPlayed(); };
el('gkclear').onclick = function(){ el('gkleague').value = ''; el('gkfam').value = ''; el('gkteam').value = ''; _gkShown = 100; renderGkAll(); };

// ── Castigados (v2.27.0, 10-dic-26) ──
// El dueño: "que ya no aparezcan en los resultados principales si no que en el dashboard aparezcan en los
// castigados, y que no afecte al dinero que se va ganando o perdiendo"
var _pu = null;
function puState(t){
  if (t.punished) return '<span class="neg">🚫 Castigado</span>' + (t.since ? ' <span class="muted small">desde el ' + shortDate(mxday(t.since)) + '</span>' : '');
  if (t.back) return '<span class="pos">✅ Regresó</span> <span class="muted small">el ' + shortDate(mxday(t.back)) + '</span>';
  return '<span class="muted">Normal</span>';
}
function puResult(x){
  if (x.result === 'pending') return '<span class="muted">⏳</span>';
  var won = x.result === 'win' || x.result === 'half_win';
  return (x.result === 'push' ? '↔' : won ? '✅' : '❌') + (x.provisional ? ' <span class="muted small">por cobrar</span>' :
         x.profit !== null ? ' ' + _units(x.profit) : '');
}
function renderPunished(){
  if (!_pu) return;
  var i, h = '', r = _pu.record, n = _pu.punished.length;
  el('purule').innerHTML = '<b>Cómo funciona:</b> un tipo de pick con ' + (_pu.min_picks || 10) + ' o más cobrados desde el ' +
    shortDate(_pu.counted_since || '2026-10-22') + ' que lleva <b>más perdidas que ganadas</b> se castiga. Sus picks se siguen guardando y cobrando, ' +
    'y el programa sigue aprendiendo de ellos, pero <b>no salen</b> en Próximos, Partidos, Resultados ni Telegram, y su dinero <b>no cuenta</b> en ' +
    'ninguna otra parte: solo aquí. Cuando el tipo vuelve a tener tantas ganadas como perdidas, regresa solo. El 🎯 nunca se castiga.';
  el('pukpis').innerHTML = kpi(n, n === 1 ? 'Tipo castigado' : 'Tipos castigados', n ? 'neg' : '') + kpi(r.n, 'Castigados ya cobrados') +
    kpi(r.won, '✅ Ganados', 'pos') + kpi(r.lost, '❌ Perdidos', 'neg') + kpi(p100(r.hit), 'Acierto') +
    kpi(money(r.units), 'Lo que habrían dejado apostando ' + stakeTxt() + ' a cada uno', r.units >= 0 ? 'pos' : 'neg');
  for (i = 0; i < _pu.types.length; i++) {
    var t = _pu.types[i];
    h += '<tr' + (t.punished ? '' : ' class="few"') + '><td>' + esc(t.name) + '</td><td class="sc">' + t.won + '-' + t.lost + '</td><td>' +
         p100(t.won + t.lost ? t.won / (t.won + t.lost) : null) + '</td><td>' + _units(t.units) + '</td><td>' + puState(t) + '</td></tr>';
  }
  el('putypes').innerHTML = h || '<tr><td colspan="5" class="muted">Todavía no hay récord: se arma con la primera corrida.</td></tr>';
  h = '';
  var last = '';
  for (i = 0; i < _pu.upcoming.length; i++) {
    var u = _pu.upcoming[i];
    if (u.date !== last) { h += '<tr class="dh"><td colspan="4">' + dayLabel(u.date) + '</td></tr>'; last = u.date; }
    h += '<tr><td class="nw">' + esc(u.time) + '</td><td>' + esc(u.match) + ' <span class="muted small">' + esc(u.league) + '</span></td><td>' +
         famIcon(u.family) + ' ' + esc(u.type) + '</td><td class="nw">' + esc(u.odds_us || '—') + '</td></tr>';
  }
  el('puup').innerHTML = h || '<tr><td colspan="4" class="muted">No hay picks castigados por jugar.</td></tr>';
  h = ''; last = '';
  for (i = 0; i < _pu.played.length && i < 200; i++) {
    var x = _pu.played[i];
    if (x.date !== last) { h += '<tr class="dh"><td colspan="4">' + dayLabel(x.date) + '</td></tr>'; last = x.date; }
    h += '<tr><td>' + esc(x.match) + ' <span class="muted small">' + esc(x.league) + '</span></td><td class="sc">' +
         (x.score ? x.score[0] + ' - ' + x.score[1] : '—') + '</td><td>' + famIcon(x.family) + ' ' + esc(x.type) + '</td><td class="nw">' + puResult(x) + '</td></tr>';
  }
  el('puplayed').innerHTML = h || '<tr><td colspan="4" class="muted">Todavía no hay picks castigados jugados: los primeros salen con esta versión.</td></tr>';
  h = '';
  for (i = 0; i < _pu.changes.length; i++) {
    var c = _pu.changes[i];
    h += '<div class="small">' + shortDate(mxday(c.at)) + ' · ' + esc(c.name) + ' ' + (c.what === 'castigado' ? '<span class="neg">se castigó</span>' : '<span class="pos">regresó</span>') +
         ' <span class="muted">(' + c.won + '-' + c.lost + ')</span></div>';
  }
  el('puchanges').innerHTML = h || '<div class="muted small">Sin cambios todavía.</div>';
}
function loadPunished(){
  getJSON('/api/board/punished', function(d){ _pu = d; renderPunished(); },
    function(msg){ el('putypes').innerHTML = '<tr><td colspan="5" class="muted">' + esc(msg) + '</td></tr>'; });
}

// ── Equipos ──
var _teams = [], _charts = {};
function chart(id, cfg){
  if (_charts[id]) _charts[id].destroy();
  _charts[id] = new Chart(el(id).getContext('2d'), cfg);
}
var _teamsAsked = false;
function renderTeams(){
  var box = el('teamlist'), q = el('pteam').value.toLowerCase(), lg = el('pleague').value, h = '', n = 0;
  if (q.length < 3) { box.innerHTML = ''; return; }
  if (!_teams.length) { if (!_teamsAsked) { _teamsAsked = true; loadTeams(); } return; }
  for (var i = 0; i < _teams.length && n < 12; i++) {
    var t = _teams[i];
    if (lg && t.league !== lg) continue;
    if (t.name.toLowerCase().indexOf(q) < 0) continue;
    h += '<span class="pill" onclick="loadTeam(_teams[' + i + '].key)">' + esc(t.name) + '</span>';
    n++;
  }
  box.innerHTML = h ? '<span class="small muted">Ver la historia de:</span> ' + h : '';
}
function loadTeams(){
  getJSON('/api/board/teams', function(d){ _teams = d.teams || []; renderTeams(); },
    function(msg){ el('teamlist').innerHTML = '<span class="muted">' + esc(msg) + '</span>'; });
}
function closeTeam(){ el('teamview').innerHTML = ''; }
function loadTeam(key){
  _storeSet('team', key);
  el('teamview').innerHTML = '<div class="muted">Cargando…</div>';
  getJSON('/api/board/team?name=' + encodeURIComponent(key), function(d){
    var r = d.record, a = d.avg || {}, h = '<div class="bar" style="margin-top:4px"><span style="font-size:1.2rem;font-weight:700;margin-right:8px">' + esc(d.team) + '</span>' +
      '<span class="chip"><b class="pos">' + r.w + '</b> G · <b>' + r.d + '</b> E · <b class="neg">' + r.l + '</b> P</span>' +
      (a.gf !== null && a.gf !== undefined ? '<span class="chip" title="Goles a favor - en contra por partido">⚽ ' + a.gf + ' - ' + a.ga + '</span>' : '') +
      (a.cf ? '<span class="chip" title="Córners a favor - en contra por partido">⛳ ' + a.cf + ' - ' + a.ca + '</span>' : '') +
      (a.cards ? '<span class="chip" title="Tarjetas por partido (roja = 1)">🟨 ' + a.cards + '</span>' : '') +
      '<span class="pill" style="margin-left:auto" onclick="closeTeam()">✕ Cerrar</span></div>';
    h += '<div class="grid2"><div class="cb"><h3>Goles por partido</h3><canvas id="tgoals"></canvas></div>' +
         '<div class="cb"><h3>Córners por partido</h3><canvas id="tcorners"></canvas></div></div>';
    if (d.upcoming.length) {
      h += '<div class="day">Próximos</div>';
      for (var u = 0; u < d.upcoming.length; u++) {
        var x = d.upcoming[u];
        h += '<div class="m"><div class="mr" style="cursor:default"><div class="time">' + mxtime(x.date) + '<span class="small muted">' + shortDate(mxday(x.date)) +
             '</span></div><div class="t h">' + esc(x.home) + '</div><div class="pbw">' + probBar(x.probs) + '</div><div class="t">' + esc(x.away) +
             '</div><div class="pk muted small">' + esc(x.league) + '</div><div></div></div></div>';
      }
    }
    h += '<div class="day">Desde septiembre</div><div class="tbl"><table><thead><tr><th>Fecha</th><th>Rival</th><th></th><th>Res.</th><th>Córners</th><th>Tarjetas</th><th class="hide-sm">Competición</th></tr></thead><tbody>';
    for (var i = d.matches.length - 1; i >= 0; i--) {
      var m = d.matches[i], cls = m.result === 'G' ? 'pos' : m.result === 'P' ? 'neg' : '';
      h += '<tr' + (m.friendly ? ' style="opacity:.55" title="Amistoso: no cuenta en el récord ni en los promedios"' : '') + '><td>' + shortDate(m.date) + '</td><td>' + esc(m.opponent) + '</td><td class="muted">' + (m.venue === 'L' ? 'Local' : 'Visita') +
           '</td><td class="' + cls + '"><b>' + m.result + ' ' + m.gf + '-' + m.ga + '</b></td><td>' + (m.cf === null ? '—' : m.cf + '-' + m.ca) +
           '</td><td>' + (m.cards === null ? '—' : m.cards) + '</td><td class="hide-sm muted small">' + esc(m.league) + '</td></tr>';
    }
    h += '</tbody></table></div>';
    el('teamview').innerHTML = h;
    var labels = [], gf = [], ga = [], cf = [], ca = [];
    for (var j = 0; j < d.matches.length; j++) {
      var mm = d.matches[j];
      if (mm.friendly) continue;                // las gráficas, sin amistosos
      labels.push(shortDate(mm.date) + ' ' + mm.opponent);
      gf.push(mm.gf); ga.push(mm.ga); cf.push(mm.cf); ca.push(mm.ca);
    }
    var xa = [{ ticks: { display: false }, gridLines: { display: false } }];
    chart('tgoals', { type: 'bar', data: { labels: labels, datasets: [
      { label: 'A favor', data: gf, backgroundColor: '#22c55e' }, { label: 'En contra', data: ga, backgroundColor: '#ef4444' }] },
      options: { legend: { labels: { fontColor: '#94a3b8', boxWidth: 12 } }, scales: { xAxes: xa, yAxes: [{ ticks: { beginAtZero: true, stepSize: 1, fontColor: '#94a3b8' } }] } } });
    chart('tcorners', { type: 'line', data: { labels: labels, datasets: [
      { label: 'A favor', data: cf, borderColor: '#60a5fa', fill: false, spanGaps: true },
      { label: 'En contra', data: ca, borderColor: '#f97316', fill: false, spanGaps: true }] },
      options: { legend: { labels: { fontColor: '#94a3b8', boxWidth: 12 } }, scales: { xAxes: xa, yAxes: [{ ticks: { beginAtZero: true, fontColor: '#94a3b8' } }] } } });
  }, function(msg){ el('teamview').innerHTML = '<div class="muted">' + esc(msg) + '</div>'; });
}

// ── Gráficas ──
var _chartsData = null, _chartsOpen = false;
function loadCharts(fresh){
  getJSON('/api/board/charts' + (fresh ? '?fresh=1' : ''), function(d){ _chartsData = d; renderCharts(); },
    function(msg){ err('Gráficas: ' + msg); });
}
function renderCharts(){
  var d = _chartsData;
  if (!d) return;
  var axes = { xAxes: [{ ticks: { maxTicksLimit: 8, fontColor: '#94a3b8' } }], yAxes: [{ ticks: { fontColor: '#94a3b8', callback: function(v){ return signed(v); } } }] };
  var nolegend = { display: false }, legend = { labels: { fontColor: '#94a3b8', boxWidth: 12 } };
  var pkl = [];
  for (var c = 0; c < d.picks.dates.length; c++) pkl.push(shortDate(d.picks.dates[c]));
  var wl = [], wm = [], wp = [];
  for (var i = 0; i < d.accuracy.length; i++) { wl.push(shortDate(d.accuracy[i].week)); wm.push(Math.round(d.accuracy[i].model * 100)); wp.push(Math.round(d.accuracy[i].pin * 100)); }
  chart('cacc', { type: 'line', data: { labels: wl, datasets: [
    { label: '🤖 Programa', data: wm, borderColor: '#60a5fa', fill: false }, { label: '🏦 Pinnacle', data: wp, borderColor: '#94a3b8', fill: false }] },
    options: { legend: legend, scales: { xAxes: axes.xAxes, yAxes: [{ ticks: { fontColor: '#94a3b8', callback: function(v){ return v + '%'; } } }] } } });
  chart('cpicks', { type: 'line', data: { labels: pkl, datasets: [
    { label: '↺ Antes del 22 oct (versión con error)', data: staked(d.picks.old), borderColor: '#94a3b8', pointRadius: 0, fill: false, spanGaps: false },
    { label: 'Todos los picks', data: staked(d.picks.fixed), borderColor: '#22c55e', fill: false, spanGaps: false },
    { label: '🎯 Recomendados', data: staked(d.picks.rule), borderColor: '#eab308', fill: false, spanGaps: false }] },
    options: { legend: legend, scales: axes } });
  var pl = [], pv = [], pc = [];
  for (var j = 0; j < d.proposals.length; j++) {
    var w = d.proposals[j];
    pl.push(shortDate(w.week) + (w.old_model ? ' *' : ''));
    pv.push(Math.round(w.profit_1u * STAKE));
    pc.push(w.old_model ? (w.profit_1u >= 0 ? 'rgba(34,197,94,.35)' : 'rgba(239,68,68,.35)') : (w.profit_1u >= 0 ? '#22c55e' : '#ef4444'));
  }
  chart('cprops', { type: 'bar', data: { labels: pl, datasets: [{ data: pv, backgroundColor: pc }] },
    options: { legend: nolegend, scales: axes, tooltips: { callbacks: { footer: function(it){ return d.proposals[it[0].index].old_model ? 'Versión del programa con error (antes del 22 oct)' : ''; } } } } });
}

// ── Encabezado ──
function loadHeader(){
  getJSON('/api/version', function(d){ el('ver').textContent = 'v' + d.current; }, function(){});
  // v2.11.0: los 🎯 desde el 22 oct, como la noche de Telegram (decía "Bankroll 63.4u",
  // de una tabla que dejó de moverse el 25-sep-26)
  getJSON('/api/board/header', function(d){
    // 11-nov-26: en modo ahorro o esencial del plan gratis de Neon, cada 15 min
    _saving = d.budget_level === 'ahorro' || d.budget_level === 'esencial';
    AUTO_MS = (_saving ? 15 : 5) * 60000;
    _hdr = d;
    renderHeader();
    if (_up.length) renderUp();                 // v2.31.0: los colores de las ligas llegan con el encabezado
  }, function(){});
}
var _hdr = null;
function renderHeader(){
    var d = _hdr, c = el('chiptarget');
    c.innerHTML = d.n ? '🎯 Desde el 22 oct: <b>' + d.won + '</b> de ' + d.n + ' ganados · <b class="' +
      (d.units >= 0 ? 'pos' : 'neg') + '">' + money(d.units) + '</b>' : '🎯 Desde el 22 oct: todavía ninguno terminado';
    c.title = 'Los 🎯 recomendados ya cobrados desde el 22 oct (cuando se corrigió el programa): cuántos se ganaron ' +
      'y lo que van dejando apostando ' + stakeTxt() + ' a cada uno al momio de PlayDoit. El resumen de la noche en Telegram lo dice apostando 50.';
}

// ── Cuánto se apuesta (v2.20.0): toda la página con la misma cantidad en cada uno ──
function paintStake(){
  var x = document.querySelectorAll ? document.querySelectorAll('.stk') : [], i;
  for (i = 0; i < x.length; i++) x[i].textContent = stakeTxt();
  var sp = el('stakes') ? el('stakes').getElementsByTagName('span') : [];
  for (i = 0; i < sp.length; i++) sp[i].className = 'sp' + (+sp[i].getAttribute('data-s') === STAKE ? ' on' : '');
}
function setStake(v){
  if (STAKES.indexOf(+v) < 0) return;
  STAKE = +v;
  _storeSet('stake', String(STAKE));
  paintStake();
  if (_hdr) renderHeader();
  if (_pastSum) { renderPastKpis(); renderPast(); }
  if (_dy) renderDays();
  if (_res) renderResults();
  if (_lg) renderLeagues();
  if (_px) renderParlay();
  if (_pm) renderOther();
  if (_gk) renderLogic();
  if (_pu) renderPunished();
  if (_chartsData && _chartsOpen) renderCharts();
}
(function(){
  var sp = el('stakes') ? el('stakes').getElementsByTagName('span') : [];
  for (var i = 0; i < sp.length; i++) sp[i].onclick = function(){ setStake(this.getAttribute('data-s')); };
  paintStake();
})();

// ── Arranque ──
if (window.Chart && Chart.defaults && Chart.defaults.global) {
  Chart.defaults.global.maintainAspectRatio = false;
  Chart.defaults.global.responsive = true;
  Chart.defaults.global.elements.line.tension = 0;      // rectas: la curva inventa valores entre puntos
}
if (el('refresh')) el('refresh').onclick = function(){ refreshAll(true); };
_refreshing = true;                                    // la primera carga también deja su hora
loadHeader();
loadUpcoming();
showTab((location.hash || '').replace('#', '') || _storeGet('tab2', 'proximos'));
refreshDone();
// datos cada 5 min, solo con la página a la vista (9-nov-26): Neon apaga la base tras
// 5 min sin consultas, y una pestaña abierta todo el día en segundo plano la tenía
// despierta las 24 h. Ese día se pasó la cuota del plan gratis
var AUTO_MS = 5 * 60000, _lastAuto = new Date().getTime();
// y solo mientras se usa (v2.34.1, 28-dic-26): del 23 al 26-dic la página se quedó abierta y a la vista,
// y siguió leyendo toda la noche. Tras 30 min sin tocarla espera; al volver, se actualiza enseguida
var IDLE_MS = 30 * 60000, _lastUse = new Date().getTime(), _mouseAt = '';
function isIdle(){ return new Date().getTime() - _lastUse >= IDLE_MS; }
function autoRefresh(){
  if (document.hidden || new Date().getTime() - _lastAuto < AUTO_MS - 1000) return;
  if (isIdle()) { showPaused(); return; }
  _lastAuto = new Date().getTime();
  refreshAll(false);
}
function showPaused(){
  var u = el('updated'), n = mx(_lastAuto);
  if (!u || _refreshing) return;
  u.textContent = 'En pausa · datos de las ' + p2(n.getUTCHours()) + ':' + p2(n.getUTCMinutes()) + ' · se actualiza sola al volver a usarla';
  u.className = 'small muted';
}
function usedNow(e){
  if (e && e.type === 'mousemove') {            // el navegador también lo manda sin mover el mouse, cuando cambia la página
    var at = e.screenX + ',' + e.screenY;
    if (at === _mouseAt) return;
    _mouseAt = at;
  }
  var was = isIdle();
  _lastUse = new Date().getTime();
  if (was) autoRefresh();
}
setInterval(autoRefresh, AUTO_MS);
if (document.addEventListener) {
  // sin 'scroll': también lo manda la página sola al volver a dibujarse
  var USES = ['mousemove', 'mousedown', 'keydown', 'wheel', 'touchstart'];
  for (var ui = 0; ui < USES.length; ui++) document.addEventListener(USES[ui], usedNow, true);
  document.addEventListener('visibilitychange', function(){ if (!document.hidden) usedNow(); });
  document.addEventListener('visibilitychange', autoRefresh);
}
