"""
La pestaña «Por lógica» con el diseño de Próximos y Partidos (v2.29.0, 18-dic-26).

El dueño: "necesito mejorar el diseño de la página de los partidos por lógica, necesito que sea parecido al de los
partidos normales, con filtros y ordenados, también con sus estadísticas". Lo por jugar con la barra local / empate /
visitante (la lógica gruesa, las casas delgada), días, liga, tipo de apuesta, equipo y orden; lo ya jugado como
Partidos (marcador, córners, tarjetas, ✅/❌); y las cuentas con los filtros, por tipo y por liga. Sin DB.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from dashboard import logic_board as LB
from tests.test_logic_results import NOW, PICKS, ROWS

X1X2 = [["home_win", 0.612, 0.621], ["draw", 0.213, 0.215], ["away_win", 0.176, 0.164]]


# ─── lo que manda el servidor ────────────────────────────────────────────────

def test_the_bar_and_the_expected_goals_come_out_of_facts():
    assert LB.bar_1x2(X1X2) == {"logic": [0.612, 0.213, 0.176], "casas": [0.621, 0.215, 0.164]}
    assert LB.bar_1x2(json.dumps(X1X2)) == LB.bar_1x2(X1X2)                     # jsonb que llega como texto
    no_casas = [X1X2[0], ["draw", 0.213, None], X1X2[2]]
    assert LB.bar_1x2(no_casas) == {"logic": [0.612, 0.213, 0.176], "casas": None}   # solo la de la lógica
    assert LB.bar_1x2(X1X2[:2]) is None and LB.bar_1x2(None) is None and LB.bar_1x2("{roto") is None
    assert LB._xg([1.84, 0.91]) == [1.84, 0.91] and LB._xg("[1.84, 0.91]") == [1.84, 0.91]
    assert LB._xg(None) is None and LB._xg([1.2]) is None and LB._xg([1.2, "x"]) is None
    r = LB.pick_row({"id": 3, "match": "Dortmund vs Augsburg", "match_date": NOW, "league": "soccer_germany_bundesliga",
                     "display": "Borussia Dortmund vs FC Augsburg", "market": "home_win", "label": "Gana Borussia Dortmund",
                     "family": "Ganador", "logic_prob": 0.66, "base_prob": 0.45, "casas_prob": 0.63, "playdoit_odds": 1.45,
                     "x1x2": X1X2, "xg": [2.1, 0.9]})
    assert r["key"] == "dortmund vs augsburg" and r["match"] == "Borussia Dortmund vs FC Augsburg"
    assert r["odds"] == 1.45 and r["us"] == "-222" and r["bar"]["logic"][0] == 0.612 and r["xg"] == [2.1, 0.9]


def test_only_eight_numbers_per_match_travel_not_the_whole_facts():
    # plan gratis de Neon: facts pesa ~3.4 KB por partido; la barra y los goles salen de él dentro de la base
    import dashboard.app as A
    sql = " ".join(A._LOGIC_UP_SQL.split())
    assert "jsonb_array_elements(facts->'markets')" in sql and "facts->'goals'->'logic' AS xg" in sql
    assert not re.search(r"(SELECT|,)\s*facts\s*(,|FROM)", sql)
    assert "result IS NULL" in sql and "INTERVAL '3 hours'" in sql


@pytest.fixture
def dash(monkeypatch):
    import dashboard.app as A
    monkeypatch.setitem(A._PAST_CACHE, "rows", None)
    monkeypatch.setattr(A, "_load_past_rows", lambda: ROWS)
    monkeypatch.setattr(A, "_LOGIC_ALL", {"ver": None, "at": 0.0, "rows": None})
    picks = [{**p, "id": i + 1, "pa_paid": None} for i, p in enumerate(PICKS)]
    state = {"reads": [], "fail": False}

    def fake_q(sql, params=None, optional=False):
        s = " ".join(str(sql).split())
        if "FROM program_parlays" in s or "FROM program_picks" in s:
            return pd.DataFrame()
        if s.startswith("SELECT COUNT(*) AS n, MAX(picked_at)"):
            state["reads"].append("ver")
            return pd.DataFrame([{"n": 9, "p": "a", "r": "b"}])
        if "FROM logic_picks WHERE match_date >=" in s:
            state["reads"].append("rows")
            assert "id," in s and "pa_paid" in s and "reason" not in s and "facts" not in s
            return pd.DataFrame() if state["fail"] else pd.DataFrame(picks)
        raise AssertionError(s[:90])
    monkeypatch.setattr(A, "_q", fake_q)
    monkeypatch.setattr(A.pd.Timestamp, "now", classmethod(lambda cls, tz=None: NOW))
    return A, state


def test_the_played_ones_look_like_partidos_newest_first_without_new_reads(dash):
    A, state = dash
    c = A.app.test_client()
    d = c.get("/api/board/logic/played").get_json()
    assert d["ok"] and d["since"] == "2026-12-09"
    assert [r["key"] for r in d["rows"]] == ["spurs vs villa", "leeds vs wolves", "everton vs fulham",
                                            "arsenal vs chelsea", "brighton vs bournemouth", "arsenal vs real madrid"]
    a = d["rows"][3]
    assert a["score"] == [2, 1] and a["corners"] == [6, 4] and a["cards"] == 3
    pk = a["pick"]
    assert (pk["id"], pk["mkt"], pk["us"], pk["kick"]) == (1, "home_win", "-111", "2026-12-10T20:00:00+00:00")
    assert d["rows"][1]["pick"]["decided_live"] is True and d["rows"][0]["pick"]["result"] == "pending"
    # la misma lectura guardada que Resultados: Por día no vuelve a leer la tabla
    c.get("/api/board/days")
    assert state["reads"] == ["ver", "rows"]


def test_if_the_played_ones_cannot_be_read_the_tab_says_so(dash):
    A, state = dash
    state["fail"] = True
    d = A.app.test_client().get("/api/board/logic/played").get_json()
    assert d["ok"] is False and "por lógica" in d["msg"]


def test_the_page_has_filters_order_and_both_tables():
    import dashboard.app as A
    html = A.app.test_client().get("/").get_data(as_text=True)
    pane = re.findall(r'<div class="pane" id="tab-logica">.*?<div class="pane" id="tab-resultados">', html, re.S)[0]
    for el_id in ("gkleague", "gkfam", "gkteam", "gkclear", "gkdays", "gksort", "gknext", "gkres", "gkplayed", "gkmore",
                  "gktypeh", "gktype", "gkleagueh", "gkleagues", "gkkpis", "gkverdict", "gkrule"):
        assert f'id="{el_id}"' in pane, el_id
    for opt in ('value="hora"', 'value="firme"', 'value="casas"', 'value="momio"', "<option>Doble oportunidad</option>"):
        assert opt in pane, opt
    assert "barra gruesa: la lógica · delgada: las casas" in pane and 'onclick="openLogicResults()"' in pane


# ─── la página (ui_es5.js con node) ──────────────────────────────────────────

FNS = ("esc", "signed", "money", "p100", "p2", "mx", "mxday", "gkPct", "gkIsWon", "gkIsLost", "gkFilters", "gkFiltered",
       "gkPass", "gkStats", "gkPlayedPick", "gkPlayedRow", "liveTag", "famIcon", "gkUpRows", "gkSortKey", "gkOrder",
       "gkResKey")


def _node(code: str):
    if not shutil.which("node"):
        pytest.skip("sin node")
    js = (Path(__file__).parent.parent / "dashboard" / "ui_es5.js").read_text(encoding="utf-8")
    parts = [re.search(r"^var FAM_ICON = \{.*?\};", js, re.S | re.M).group(0)]
    for n in FNS:
        m = re.search(r"^function " + n + r"\(.*\}[ \t]*\n", js, re.M) or re.search(r"^function " + n + r"\(.*?^}\n", js, re.S | re.M)
        assert m, n
        parts.append(m.group(0))
    head = ("var STAKE = 50, _gk = null, _gkPlayed = null, _gkSort = 'hora', store = {};\n"
            "function el(id){ return store[id] || (store[id] = {style: {}, value: ''}); }\n")
    out = subprocess.run(["node", "-e", head + "\n".join(parts) + "\n" + code], capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _row(result, profit=None, casas=0.6, logic=0.7, **kw):
    return {"pick": {"result": result, "profit": profit, "market": casas, "model": logic, **kw}}


def test_the_counts_follow_the_rules_of_the_verdict():
    rows = [_row("win", 0.8), _row("loss", -1.0, casas=0.55), _row("push", 0.0, casas=0.5),
            _row("half_win", 0.4, casas=None),                                   # sin las casas: no cuenta contra ellas
            _row("win", 0.9, provisional=True), _row("pending"),                 # por confirmar y jugándose
            _row("win", 0.5, apart=True), _row("stale")]                         # forma de antes y sin datos
    s = _node("console.log(JSON.stringify(gkStats(" + json.dumps(rows) + ")));")
    assert {k: s[k] for k in ("n", "won", "lost", "push", "priced", "n_c", "won_c", "wait")} == \
        {"n": 4, "won": 2, "lost": 1, "push": 1, "priced": 4, "n_c": 2, "won_c": 1, "wait": 2}
    assert s["units"] == pytest.approx(0.2) and s["exp_c"] == pytest.approx(1.15)
    assert s["hit"] == pytest.approx(2 / 3) and s["extra"] == -7.5


def test_the_counts_of_the_page_match_the_verdict_of_the_server():
    # las mismas filas: lo que cuenta la página (gkStats) y lo que cuenta el servidor (logic_board.record)
    rows = LB.logic_rows(ROWS, PICKS, now=NOW)["rows"]
    s = _node("console.log(JSON.stringify(gkStats(" + json.dumps(rows, default=str) + ")));")
    settled = [p for p in PICKS if p["result"] and not LB.is_old(p["league"], p["match_date"])
               and p["match_date"] >= pd.Timestamp(LB.LOGIC_SINCE, tz="UTC")]
    fams = [{"family": "x", "old": False, "n": len(settled), "won": sum(p["result"] == "win" for p in settled),
             "lost": sum(p["result"] == "loss" for p in settled), "push": 0,
             "units": sum(p["profit"] for p in settled), "priced": len(settled), "n_c": len(settled),
             "won_c": sum(p["result"] == "win" for p in settled), "exp_c": sum(p["casas_prob"] for p in settled),
             "exp_logic": sum(p["logic_prob"] for p in settled)}]
    a = LB.record(fams)["all"]
    assert (s["n"], s["won"], s["lost"], s["n_c"], s["won_c"]) == (a["n"], a["won"], a["lost"], a["n_c"], a["won_c"])
    assert s["units"] == pytest.approx(a["units"]) and s["extra"] == a["extra_pts"]
    assert s["wait"] == 3                                     # por confirmar, ya decidido en juego y esperando


def test_a_played_row_reads_like_partidos():
    rows = LB.logic_rows(ROWS, PICKS, now=NOW)["rows"]
    by = {r["key"]: r for r in rows}
    got = _node("var rs = " + json.dumps(by, default=str) + ";\nvar f = function(h){ return h.replace(/<[^>]+>/g, ' ').replace(/\\s+/g, ' ').trim(); };\n"
                "console.log(JSON.stringify([f(gkPlayedRow(rs['arsenal vs chelsea'], 3)), f(gkPlayedRow(rs['everton vs fulham'], 2)),"
                "f(gkPlayedRow(rs['spurs vs villa'], 0)), f(gkPlayedRow(rs['brighton vs bournemouth'], 4)),"
                "f(gkPlayedRow(rs['arsenal vs real madrid'], 5))]));")
    assert got[0] == "Premier League Arsenal 2 - 1 Chelsea 6-4 3 ✅ 🏆 Gana Arsenal +40 70 60 -111"
    assert "✅ ⚽ Menos de 2.5 goles +45 por confirmar" in got[1]
    assert got[2].startswith("Premier League Spurs ⏳ Villa — — ⏳ 🛡️ Villa o empate")
    assert "Brighton — Bournemouth" in got[3] and "❌ 🔁 Ambos anotan -50" in got[3]       # cobrado sin fila: —, no ⏳
    assert "(+25) forma de antes, no cuenta" in got[4]


def test_the_tables_sort_with_the_empty_ones_last_and_names_with_accents_in_place():
    got = _node("""
var l = [{name: 'Ganador', n: 9, extra: 2}, {name: 'Ámbos', n: 3, extra: null}, {name: 'Córners', n: 5, extra: -4}];
var names = function(x){ return x.map(function(s){ return s.name; }); };
console.log(JSON.stringify([names(gkOrder(l.slice(), ['extra', -1])), names(gkOrder(l.slice(), ['extra', 1])),
  names(gkOrder(l.slice(), ['name', 1])), names(gkOrder(l.slice(), ['n', -1]))]));""")
    assert got[0] == ["Ganador", "Córners", "Ámbos"] and got[1] == ["Córners", "Ganador", "Ámbos"]
    assert got[2] == ["Ámbos", "Córners", "Ganador"] and got[3] == ["Ganador", "Córners", "Ámbos"]


def test_to_play_hides_what_already_started_filters_and_sorts():
    up = [{"match": "A vs B", "league": "Premier League", "family": "Ganador", "match_date": "2000-01-01T00:00:00Z",
           "logic": 0.7, "casas": 0.6, "odds": 1.5},
          {"match": "C vs D", "league": "Premier League", "family": "Goles", "match_date": "2099-01-01T00:00:00Z",
           "logic": 0.62, "casas": 0.5, "odds": 1.9},
          {"match": "E vs F", "league": "La Liga", "family": "Ganador", "match_date": "2099-01-02T00:00:00Z",
           "logic": 0.8, "casas": 0.79, "odds": 1.2}]
    got = _node("_gk = {upcoming: " + json.dumps(up) + "};\n" + """
var a = gkUpRows(); _gkPlayed = []; var b = gkUpRows();
el('gkleague').value = 'Premier League'; var c = gkUpRows(); el('gkleague').value = '';
el('gkteam').value = 'f'; var d = gkUpRows(); el('gkteam').value = '';
var order = function(){ var l = gkUpRows(); l.sort(function(x, y){ return (gkSortKey(_gk.upcoming[x]) - gkSortKey(_gk.upcoming[y])) || x - y; }); return l; };
_gkSort = 'firme'; var e = order(); _gkSort = 'casas'; var f = order(); _gkSort = 'momio'; var g = order();
console.log(JSON.stringify([a, b, c, d, e, f, g]));""")
    assert got[0] == [0, 1, 2]           # sin «Ya jugados» todavía, el que empezó se queda (dice "ya empezó")
    assert got[1] == [1, 2]              # con «Ya jugados», se va ahí con su marcador
    assert got[2] == [1] and got[3] == [2]
    assert got[4] == [2, 1] and got[5] == [1, 2] and got[6] == [1, 2]
