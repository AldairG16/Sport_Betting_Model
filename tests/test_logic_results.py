"""
Los picks por lógica en Resultados (v2.24.0, 9-dic-26).

El dueño: "necesito ver en el dashboard los resultados de los partidos por lógica, necesito visibilidad con
gráficas así como el otro". Resultados tiene un cuarto botón, «🧠 Por lógica», con lo mismo que los del
programa (por día, la tendencia, por semana, por liga, por tipo de apuesta y sus gráficas), desde su primer
pick, y una gráfica más: cuántos ganó contra lo que esperaban las casas. Sin DB.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from dashboard import board as B
from dashboard import logic_board as LB

UCL = "soccer_uefa_champs_league"
NOW = pd.Timestamp("2026-12-12 02:00", tz="UTC")          # jueves 11 dic, 20:00 en México


def _prow(date, key, home, away, score=None, corners=None, cards=None, started=False, live=None):
    """Una fila de Partidos (board.past_matches) con el pick del programa."""
    return {"date": date, "league": "Premier League", "league_key": "soccer_epl", "home": home, "away": away,
            "key": key, "score": score, "corners": corners, "cards": cards, "started": started, "live": live,
            "fav": None, "pick": {"label": "Gana el local", "family": "Ganador", "result": "pending", "rule": True},
            "bets": []}


def _lp(match, when, market, label, family, result=None, profit=None, odds=1.9, league="soccer_epl", logic=0.7,
        casas=0.6, display=None):
    return {"match": match, "match_date": pd.Timestamp(when, tz="UTC"), "league": league, "display": display,
            "market": market, "label": label, "family": family, "logic_prob": logic, "casas_prob": casas,
            "playdoit_odds": odds, "result": result, "profit": profit}


ROWS = [_prow("2026-12-10", "arsenal vs chelsea", "Arsenal", "Chelsea", [2, 1], [6, 4], 3),
        _prow("2026-12-11", "everton vs fulham", "Everton", "Fulham", [0, 0], [5, 3], 2),
        _prow("2026-12-11", "leeds vs wolves", "Leeds", "Wolves", [2, 1], started=True,
              live={"status": "live", "clock": "70'"}),
        _prow("2026-12-11", "spurs vs villa", "Spurs", "Villa", started=True)]

PICKS = [
    _lp("arsenal vs chelsea", "2026-12-10 20:00", "home_win", "Gana Arsenal", "Ganador", "win", 0.8),
    _lp("everton vs fulham", "2026-12-11 20:00", "under25", "Menos de 2.5 goles", "Goles"),          # por confirmar
    _lp("leeds vs wolves", "2026-12-12 01:00", "over25", "Más de 2.5 goles", "Goles", odds=1.8),     # ya se decidió
    _lp("spurs vs villa", "2026-12-12 01:30", "dc_x2", "Villa o empate", "Doble oportunidad"),        # esperando
    _lp("brighton vs bournemouth", "2026-12-10 15:00", "btts", "Ambos anotan", "Ambos anotan", "loss", -1.0,
        display="Brighton vs Bournemouth", casas=0.55, logic=0.65),                                    # sin fila
    _lp("arsenal vs real madrid", "2026-12-09 20:00", "under_3.5", "Menos de 3.5 goles", "Goles", "win", 0.5,
        league=UCL),                                                                                    # forma de antes
    _lp("old vs pick", "2026-12-08 20:00", "home_win", "Gana Old", "Ganador", "win", 0.9),           # antes del primero
    _lp("newcastle vs brentford", "2026-12-12 03:00", "dc_1x", "Newcastle o empate", "Doble oportunidad",
        display="Newcastle vs Brentford"),                                                             # hoy, no empieza
    _lp("ipswich vs luton", "2026-12-13 15:00", "home_win", "Gana Ipswich", "Ganador")]              # mañana


def _logic():
    return LB.logic_rows(ROWS, PICKS, now=NOW)


def test_each_logic_pick_takes_the_shape_of_a_played_match():
    out = _logic()
    assert out["since"] == "2026-12-09" == LB.LOGIC_SINCE
    by = {r["key"]: r for r in out["rows"]}
    assert set(by) == {"arsenal vs chelsea", "everton vs fulham", "leeds vs wolves", "spurs vs villa",
                       "brighton vs bournemouth", "arsenal vs real madrid"}             # ni el de antes ni los que faltan
    a = by["arsenal vs chelsea"]
    assert a["score"] == [2, 1] and a["pick"]["label"] == "Gana Arsenal" and a["pick"]["result"] == "win"
    assert a["pick"]["kind"] == "Gana el local" and a["pick"]["rule"] is False and a["pick"]["model"] == 0.7
    # terminado y sin cobrar: por confirmar, con la misma regla de la liquidación
    e = by["everton vs fulham"]["pick"]
    assert (e["result"], e["profit"], e["provisional"]) == ("win", 0.9, True)
    # en juego: 3 goles ya pasaron la línea
    lw = by["leeds vs wolves"]["pick"]
    assert (lw["result"], lw["provisional"], lw["decided_live"]) == ("win", True, True)
    assert by["spurs vs villa"]["pick"]["result"] == "pending"
    assert by["spurs vs villa"]["pick"]["kind"] == "El visitante o empate"
    # sin fila de Partidos: cuenta igual, con el nombre que guardó
    b = by["brighton vs bournemouth"]
    assert (b["home"], b["away"], b["date"], b["started"]) == ("Brighton", "Bournemouth", "2026-12-10", False)
    assert by["arsenal vs real madrid"]["pick"]["apart"] is True and a["pick"]["apart"] is False
    assert out["upcoming"] == [{"match": "Newcastle vs Brentford", "league": "Premier League",
                                "type": "Newcastle o empate", "rule": False, "time": "21:00"}]


def test_by_day_like_the_others_and_the_old_ones_are_seen_but_do_not_count():
    g = B.days_board([], [], now=NOW, logic=_logic())["groups"]["logic"]
    assert g["since"] == "2026-12-09"
    days = {x["date"]: x for x in g["days"]}
    assert list(days) == ["2026-12-09", "2026-12-10", "2026-12-11"]
    d9 = days["2026-12-09"]
    assert d9["n"] == 0 and d9["items"][0]["apart"] is True and d9["items"][0]["result"] == "win"
    d10 = days["2026-12-10"]
    assert (d10["won"], d10["lost"], d10["units"], d10["cum"]) == (1, 1, -0.2, -0.2)
    d11 = days["2026-12-11"]
    assert (d11["won"], d11["pending"], d11["provisional"]) == (2, 2, 2)      # esperando + el que no empieza
    assert d11["cum"] == round(-0.2 + 0.9 + 0.8, 4)
    assert g["total"]["n"] == 4 and g["total"]["won"] == 3                    # sin el de la forma de antes
    assert {i["status"] for i in d11["items"]} == {"done", "waiting", "upcoming"}
    # sin el grupo, los del programa no cambian
    assert set(B.days_board([], [], now=NOW)["groups"]) == {"rule", "picks", "parlays"}


def test_by_league_and_by_type_of_bet_without_team_names():
    lg = B.league_board([], now=NOW, logic=_logic())
    since = lg["periods"]["since"]["logic"]
    assert lg["logic_since"] == "2026-12-09"
    assert since["total"]["n"] == 2 and since["total"]["won"] == 1 and since["total"]["lost"] == 1
    today = lg["periods"]["today"]["logic"]
    assert {k: today["total"][k] for k in ("n", "won", "pending")} == {"n": 4, "won": 2, "pending": 2}
    # el 9-dic, la Champions de la forma de antes no sale en Por liga con 0 partidos: se ve en Por día
    t9 = pd.Timestamp("2026-12-09 23:00", tz="UTC")
    nine = B.league_board([], now=t9, logic=LB.logic_rows(ROWS, PICKS, now=t9))
    assert nine["periods"]["today"]["logic"]["leagues"] == []
    assert B.days_board([], [], now=t9, logic=LB.logic_rows(ROWS, PICKS, now=t9))["groups"]["logic"]["days"][0]["items"]
    res = B.results_board([], logic_rows=_logic()["rows"])["groups"]["logic"]
    assert [t["name"] for t in res["by_type"]] == ["Gana el local", "Ambos anotan"]
    assert res["worst"][0]["match"] == "Brighton vs Bournemouth" and res["worst"][0]["model"] == 0.65
    assert "logic" not in B.results_board([])["groups"]


def test_wins_against_what_the_casas_expected_adding_up_from_the_first():
    s = LB.casas_series(PICKS)
    assert s == [{"date": "2026-12-10", "n": 2, "won": 1, "exp_c": 1.15, "exp_logic": 1.35}]
    assert LB.casas_series([]) == []


@pytest.fixture
def dash(monkeypatch):
    import dashboard.app as A
    monkeypatch.setitem(A._PAST_CACHE, "rows", None)
    monkeypatch.setattr(A, "_load_past_rows", lambda: ROWS)
    monkeypatch.setattr(A, "_LOGIC_ALL", {"ver": None, "at": 0.0, "rows": None})
    state = {"ver": [9, "a", "b"], "fail": False, "reads": [], "logic": PICKS}

    def fake_q(sql, params=None, optional=False):
        s = " ".join(str(sql).split())
        if "FROM program_parlays" in s or "FROM program_picks" in s:
            return pd.DataFrame()
        if s.startswith("SELECT COUNT(*) AS n, MAX(picked_at)"):
            state["reads"].append("ver")
            return pd.DataFrame([dict(zip(("n", "p", "r"), state["ver"]))])
        if "FROM logic_picks WHERE match_date >=" in s:
            state["reads"].append("rows")
            assert optional and params == {"s": "2026-12-09"} and "reason" not in s and "facts" not in s
            return pd.DataFrame() if state["fail"] else pd.DataFrame(state["logic"])
        raise AssertionError(s[:90])
    monkeypatch.setattr(A, "_q", fake_q)
    monkeypatch.setattr(A.pd.Timestamp, "now", classmethod(lambda cls, tz=None: NOW))
    return A, state


def test_the_three_parts_of_results_read_the_logic_picks_once(dash):
    A, state = dash
    c = A.app.test_client()
    d = c.get("/api/board/days").get_json()
    g = d["groups"]["logic"]
    assert g["since"] == "2026-12-09" and g["total"]["n"] == 4
    assert g["casas"] == LB.casas_series(PICKS)
    lg = c.get("/api/board/leagues").get_json()
    assert lg["periods"]["since"]["logic"]["total"]["n"] == 2
    res = c.get("/api/board/results").get_json()
    assert res["groups"]["logic"]["total"]["n"] == 2
    assert state["reads"] == ["ver", "rows"]                     # en el mismo minuto, ni siquiera se pregunta
    c.get("/api/board/days?fresh=1")                             # el botón Actualizar: pregunta, y es lo mismo
    assert state["reads"] == ["ver", "rows", "ver"]
    state["ver"] = [10, "a", "c"]                                # cambió la tabla: se vuelve a leer
    c.get("/api/board/days?fresh=1")
    assert state["reads"][-2:] == ["ver", "rows"]


def test_if_the_logic_picks_cannot_be_read_results_still_show_the_rest(dash):
    A, state = dash
    state["fail"] = True
    d = A.app.test_client().get("/api/board/days").get_json()
    assert d["ok"] and set(d["groups"]) == {"rule", "picks", "parlays"}
    assert A._LOGIC_ALL["rows"] is None                          # lo que falló no se guarda vacío
    state["fail"] = False
    d = A.app.test_client().get("/api/board/days").get_json()
    assert "logic" in d["groups"]


def test_the_page_has_the_fourth_button_and_the_logic_chart(dash):
    A, _ = dash
    html = A.app.test_client().get("/").get_data(as_text=True)
    sel = re.findall(r'id="rsel".*?</div>', html, re.S)[0]
    assert 'data-g="logic"' in sel and "🧠 Por lógica" in sel
    for el_id in ("rlogicnote", "rlogiconly", "clogic", "clogicnote", "drall", "lpsince", "lgsince", "rtsince", "rworsth"):
        assert f'id="{el_id}"' in html, el_id
    assert 'onclick="openLogicResults()"' in html                 # desde la pestaña Por lógica


def _node(code: str):
    if not shutil.which("node"):
        pytest.skip("sin node")
    js = (Path(__file__).parent.parent / "dashboard" / "ui_es5.js").read_text(encoding="utf-8")
    parts = [re.search(r"^var MESES = .*$", js, re.M).group(0), re.search(r"^var DIAS = .*$", js, re.M).group(0),
             re.search(r"^var APART_TAG = .*$", js, re.M).group(0)]
    for n in ("esc", "signed", "money", "_units", "shortDate", "_ymdDate", "shortDay", "fullDay", "sinceYmd",
              "sinceTxt", "dayRes", "dayRes1", "dayMoney", "renderLogicCasas"):
        m = re.search(r"^function " + n + r"\(.*\}[ \t]*\n", js, re.M) or re.search(r"^function " + n + r"\(.*?^}\n", js, re.S | re.M)
        assert m, n
        parts.append(m.group(0))
    head = ("var STAKE = 50, _rsel = 'logic', _dy = null, store = {}, drawn = null;\n"
            "function el(id){ return store[id] || (store[id] = {style: {}}); }\n"
            "function chart(id, cfg){ drawn = cfg; }\n")
    out = subprocess.run(["node", "-e", head + "\n".join(parts) + code], capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_page_says_since_dec_9_tags_the_old_ones_and_draws_the_casas_line():
    got = _node("""
var a = sinceTxt(); _rsel = 'picks'; var b = sinceTxt(); _rsel = 'logic';
var apart = {status: 'done', result: 'win', profit: 0.5, apart: true};
renderLogicCasas([{date: '2026-12-10', n: 2, won: 1, exp_c: 1.15, exp_logic: 1.35}]);
var labels = drawn.data.datasets.map(function(d){ return d.label; });
var note = store.clogicnote.innerHTML.replace(/<[^>]+>/g, '');
renderLogicCasas([]);
console.log(JSON.stringify([a, b, dayRes(apart).replace(/<[^>]+>/g, ''), dayMoney(apart).replace(/<[^>]+>/g, ''),
  labels, note, store.clogicnote.innerHTML]));""")
    assert got[0] == "9 dic" and got[1] == "22 oct"
    assert got[2] == "✅ · forma de antes, no cuenta" and got[3] == "(+25)"
    assert got[4] == ["Ganó la lógica", "Lo que esperaban las casas", "Lo que esperaba la lógica"]
    assert got[5] == ("Van 2 cobrados con momio de las casas: la lógica ganó 1, las casas esperaban 1.1 y la lógica 1.4. "
                      "Por ahora va abajo de las casas. Con menos de 30 todavía no dice mucho.")
    assert got[6].startswith("Todavía no hay picks por lógica cobrados")
