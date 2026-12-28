"""
tests/test_dashboard_saves_reads.py
===================================
El dashboard no vuelve a gastar la base (v2.34.1, 28-dic-26).

Del 23 al 26-dic la página se quedó abierta en "Resultados". Cada actualización automática mandaba
fresh=1 y volvía a bajar todo tres veces: 4.8 MB cada vez, 19 MB por hora, hasta 500 MB en un día. La
base entró en modo esencial y el weekly se saltó 12 pasos. Cuatro cosas lo impiden: la página sola no
manda fresh=1, "Resultados" lee una vez, sin uso se pausa, y el servidor tiene un tope por día.
"""

import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pandas as pd
import pytest

JS = (Path(__file__).parent.parent / "dashboard" / "ui_es5.js").read_text(encoding="utf-8")


def _function(name: str) -> str:
    """La función `name` de ui_es5.js, hasta su llave de cierre en la primera columna."""
    start = JS.index(f"function {name}(")
    line = JS[start:JS.index("\n", start)]
    return line if line.rstrip().endswith("}") else JS[start:JS.index("\n}", start) + 2]


def _node(body: str):
    if not shutil.which("node"):
        pytest.skip("sin node")
    out = subprocess.run(["node", "-e", body], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr[-1500:]
    return json.loads(out.stdout.strip().splitlines()[-1])


PAGE = """
var clock = 1000 * 3600000, sent = [], store = 'resultados', els = {updated: {}, refresh: {}};
Date = (function(D){ function F(x){ return x === undefined ? new D(clock) : new D(x); } F.UTC = D.UTC; return F; })(Date);
var document = { hidden: false };
function el(id){ return els[id]; } function _storeGet(){ return store; } function tabName(x){ return x; }
function mx(t){ return new Date(t); } function p2(n){ return (n < 10 ? '0' : '') + n; } function serverDown(){}
var _loaded = {}, _detCache = {}, _chartsOpen = false, _firstDone = false, _saving = false, _refreshing = false;
var headers = {};
function XMLHttpRequest(){ this.readyState = 0; }
XMLHttpRequest.prototype.open = function(m, u){ this.u = u; };
XMLHttpRequest.prototype.getResponseHeader = function(k){ return headers[k] || null; };
var queue = [];                 // como en el navegador: la respuesta llega después
XMLHttpRequest.prototype.send = function(){ sent.push(this.u); queue.push(this); };
function flush(){ while (queue.length) { var x = queue.shift(); x.readyState = 4; x.status = 200; x.responseText = '{"ok":true}'; x.onreadystatechange(); } }
function load(u){ return function(fresh){ getJSON(u + (fresh ? '?fresh=1' : ''), function(){}); }; }
var loadHeader = load('/api/board/header'), loadUpcoming = load('/api/predictions'), loadPast = load('/api/board/past'),
    loadDays = load('/api/board/days'), loadResults = load('/api/board/results'), loadLeagues = load('/api/board/leagues'),
    loadCharts = load('/api/board/charts'), loadPunished = load('/api/board/punished'), loadLogic = load('/api/board/logic');
function loadParlay(){ getJSON('/api/board/parlay', function(){}); getJSON('/api/board/parlay?rule=medir', function(){}); }
var _pending = 0, _lastResp = {}, _changed = 0, _manual = false, _oldData = 0;
var AUTO_MS = 5 * 60000, _lastAuto = clock, IDLE_MS = 30 * 60000, _lastUse = clock, _mouseAt = '';
function go(min){ sent = []; for (var i = 0; i < min; i += 5) { clock += 5 * 60000; autoRefresh(); flush(); } return sent; }
""" + "\n".join(_function(n) for n in ("getJSON", "refreshAll", "refreshDone", "isIdle", "autoRefresh", "showPaused",
                                        "usedNow"))


def test_the_page_alone_never_asks_to_skip_the_saved_copy():
    alone, partidos, button, parlay = _node(PAGE + """
        var a = go(5); store = 'partidos'; var b = go(5); sent = []; store = 'resultados'; refreshAll(true); flush(); var c = sent;
        sent = []; store = 'parlay'; refreshAll(true); flush(); console.log(JSON.stringify([a, b, c, sent]));""")
    assert len(alone) == 5 and not [u for u in alone + partidos if "fresh" in u]
    assert "/api/board/past" in partidos
    assert len(button) == 5 and all(u.endswith("?fresh=1") for u in button)       # el botón, todo
    assert "/api/board/parlay?rule=medir&fresh=1" in parlay and "/api/board/parlay?fresh=1" in parlay


def test_without_use_the_page_waits_and_comes_back_at_once():
    first, night, text, same, back, after = _node(PAGE + """
        var first = go(30).length, night = go(600).length, text = els.updated.textContent;
        usedNow({type: 'mousemove', screenX: 5, screenY: 5}); flush(); var back = sent.length;      // vuelve
        go(35); sent = [];                                                                  // otra vez en pausa
        usedNow({type: 'mousemove', screenX: 5, screenY: 5}); flush(); var same = sent.length;      // el mouse no se movió
        usedNow({type: 'keydown'}); flush(); var key = sent.length; var after = go(10).length;
        console.log(JSON.stringify([first, night, text, same, [back, key], after]));""")
    assert first == 25                              # 5, 10, 15, 20 y 25 min; a los 30 ya espera
    assert night == 0 and text.startswith("En pausa · datos de las ")
    assert same == 0
    assert back == [5, 5] and after == 10           # se actualiza enseguida y sigue cada 5 min


def test_the_page_says_when_it_shows_saved_data():
    text = _node(PAGE + """
        headers['X-Datos-De'] = String((clock - 3600000 * 2) / 1000); go(5); console.log(JSON.stringify(els.updated.textContent));""")
    assert "hoy ya se leyó mucho de la base" in text and "Actualizar" in text


def test_the_real_page_wires_the_pause():
    assert "var USES = ['mousemove', 'mousedown', 'keydown', 'wheel', 'touchstart'];" in JS
    assert "IDLE_MS = 30 * 60000" in JS and "document.addEventListener(USES[ui], usedNow, true)" in JS
    for f in ("loadPast(true)", "loadDays(true)", "loadResults(true)", "loadLeagues(true)"):
        assert f not in _function("refreshAll")


@pytest.fixture
def app(monkeypatch):
    from dashboard import app as A
    monkeypatch.setattr(A, "_PAST_CACHE", {"at": 0.0, "rows": None, "print": None, "checked": 0.0})
    monkeypatch.setattr(A, "_AUTO", {"day": None, "bytes": 0, "seen": 0, "last": {}})
    return A


def test_the_three_parts_of_results_share_one_read_even_at_the_same_time(app, monkeypatch):
    loads = []
    monkeypatch.setattr(app, "_past_print", lambda: "h1")
    monkeypatch.setattr(app, "_load_past_rows", lambda: (loads.append(1), time.sleep(.2), [{"match": "a vs b"}])[-1])

    def ask():
        with app.app.test_request_context("/api/board/days?fresh=1"):
            assert app._past_rows() == [{"match": "a vs b"}]
    threads = [threading.Thread(target=ask) for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(loads) == 1


def test_past_the_daily_ceiling_only_the_button_reads(app, monkeypatch):
    from src.utils.db_budget import DASH_AUTO_MB_DAY
    reads, used = [], {"bytes": 0}
    monkeypatch.setattr(app, "_q", lambda *a, **k: reads.append(1) or pd.DataFrame())
    monkeypatch.setattr(app, "_budget_status", lambda: {"level": "normal"})
    monkeypatch.setattr(app._meter, "totals", lambda: {"queries": 1, "rows": 0, "cells": 0, "awake_s": 0, **used})
    monkeypatch.setitem(app._METER_FLUSH, "last", time.time())
    c = app.app.test_client()
    first = c.get("/api/board/header")
    n = len(reads)
    assert n and first.get_json()["ok"] and "X-Datos-De" not in first.headers
    used["bytes"] = int(DASH_AUTO_MB_DAY * 1e6) + 1
    c.get("/api/board/header")                                          # la que pasa el tope todavía lee
    n = len(reads)
    again = c.get("/api/board/header")
    assert len(reads) == n and again.get_json() == first.get_json()     # lo último que se leyó
    assert abs(int(again.headers["X-Datos-De"]) - time.time()) < 60
    c.get("/api/board/header?fresh=1")                                  # el botón
    assert len(reads) > n
    n = len(reads)
    monkeypatch.setattr(app.time, "strftime", lambda *a: "2099-01-01")  # otro día: vuelve a leer sola
    c.get("/api/board/header")
    assert len(reads) > n


def test_what_the_meter_saved_still_counts_for_the_day(app):
    assert app._read_today(10) == 10 and app._read_today(25) == 25
    assert app._read_today(30, flushed=True) == 30                      # se guardó y el medidor volvió a cero
    assert app._read_today(4) == 34 and app._read_today() == 34


def test_only_what_the_page_repeats_is_saved(app):
    def key(url, method="GET"):
        with app.app.test_request_context(url, method=method):
            return app._auto_key()
    assert key("/api/board/parlay?rule=medir&fresh=1") == key("/api/board/parlay?rule=medir") == "/api/board/parlay?rule=medir"
    assert key("/api/board/past?fresh=1") == key("/api/board/past")
    assert key("/api/board/team?team=arsenal") is None and key("/api/board/logic/12") is None
    assert key("/api/health") is None and key("/api/match?home=a") is None and key("/api/board/past", "POST") is None


def test_a_failed_or_empty_answer_is_never_the_saved_one(app, monkeypatch):
    monkeypatch.setattr(app, "_budget_status", lambda: {"level": "normal"})

    def broken(*a, **k):
        app.g.partial = True
        return pd.DataFrame()
    monkeypatch.setattr(app, "_q", broken)
    c = app.app.test_client()
    assert c.get("/api/board/header").get_json()["ok"] is False
    monkeypatch.setattr(app, "_q", lambda *a, **k: pd.DataFrame())
    assert c.get("/api/predictions").get_json()["ok"] is False          # "todavía no analizó"
    assert app._AUTO["last"] == {}


def test_check_30_says_when_the_dashboard_reads_too_much():
    import inspect
    from src.utils import output_checks as OC
    from src.utils.db_budget import DASH_ALERT_MB_DAY, DASH_AUTO_MB_DAY
    assert OC.dashboard_reads(25) == [] == OC.dashboard_reads(DASH_ALERT_MB_DAY)
    (msg,) = OC.dashboard_reads(467)
    assert "467 MB" in msg
    assert DASH_AUTO_MB_DAY < DASH_ALERT_MB_DAY                         # el tope frena antes de avisar
    src = inspect.getsource(OC.run_output_checks)
    assert "mode = 'dashboard'" in src and "dashboard_reads(mb)" in src
