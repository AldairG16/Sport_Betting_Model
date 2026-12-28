"""
Por día (v2.19.0, 30-nov-26). El dueño: "necesito tener mayor visibilidad, por
ejemplo resultados de ciertos días, de ayer, del sábado, ver las gráficas también
por día, ver la tendencia que hemos tenido a través de los días, si baja o suben
las ganancias o las pérdidas, necesito monitorear por día también los resultados".
"""

from pathlib import Path

import pandas as pd
import pytest

from dashboard import board as B

NOW = pd.Timestamp("2026-11-30 18:00", tz="UTC")          # lunes 30, 12:00 de México


def _row(date, home, away, label, result, profit, rule=True, **kw):
    pick = {"label": label, "family": kw.pop("family", "Ganador"), "result": result, "profit": profit,
            "rule": rule, "old_model": kw.pop("old_model", False), "low": kw.pop("low", False),
            "provisional": kw.pop("provisional", False), "decided_live": kw.pop("decided_live", False)}
    return {"date": date, "league": "Premier League", "home": home, "away": away, "score": kw.pop("score", [1, 0]),
            "pick": pick, "live": kw.pop("live", None), "started": kw.pop("started", False), "bets": []}


ROWS = [
    # semana anterior: dos días malos
    _row("2026-11-18", "A", "B", "Gana el local", "loss", -1.0),
    _row("2026-11-20", "C", "D", "Gana el local", "loss", -1.0),
    _row("2026-11-20", "E", "F", "Gana el local", "win", 0.3),
    # esta semana
    _row("2026-11-28", "G", "H", "Gana el local", "win", 0.3),
    _row("2026-11-28", "I", "J", "Gana el local", "win", 0.25),
    _row("2026-11-28", "K", "L", "Más de 2.5 goles", "loss", -1.0, rule=False, family="Goles"),
    _row("2026-11-29", "M", "N", "Gana el visitante", "win", 0.4, provisional=True),         # por confirmar
    _row("2026-11-29", "O", "P", "Ambos anotan", "win", 0.8, rule=False, low=True),          # poca historia: no
    _row("2026-10-20", "Q", "R", "Gana el local", "win", 0.5, old_model=True),               # modelo viejo: no
    # hoy: uno en vivo que ya se decidió y uno en vivo que todavía no
    _row("2026-11-30", "S", "T", "Más de 1.5 goles", "win", 0.33, rule=False, family="Goles",
         provisional=True, decided_live=True, started=True, live={"status": "live", "clock": "87'"}, score=[0, 2]),
    _row("2026-11-30", "U", "V", "Gana el local", "pending", None, started=True,
         live={"status": "live", "clock": "30'"}, score=[0, 0]),
]
PARLAYS = [
    {"day": "2026-11-28", "slot": "2026-11-28T14:00:00+00:00", "kind": "finde3", "seq": 1, "legs": [],
     "parlay": {"k": 3, "won_legs": 2, "status": "loss", "profit": -1.0, "settled": True, "odds_bonus_us": "+190",
                "locked": True}},
    {"day": "2026-11-28", "slot": "2026-11-28T17:30:00+00:00", "kind": "finde3", "seq": 3, "legs": [],
     "parlay": {"k": 3, "won_legs": 3, "status": "win", "profit": 1.1751, "settled": True, "odds_bonus_us": "+217",
                "locked": True}},
    {"day": "2026-11-30", "slot": "2026-11-30T19:45:00+00:00", "kind": "dia", "seq": 1, "legs": [],
     "parlay": {"k": 4, "won_legs": 0, "status": "pending", "profit": None, "settled": False, "odds_bonus_us": "+150",
                "locked": False}},
]
UPCOMING = [{"match": "W vs X", "league": "LaLiga", "type": "Gana el local", "rule": True, "time": "14:00"}]


def _board():
    return B.days_board(ROWS, PARLAYS, now=NOW, upcoming=UPCOMING)


def test_each_day_with_its_record_profit_and_running_total():
    d = _board()
    assert d["today"] == "2026-11-30" and d["since"] == "2026-10-22"
    days = {x["date"]: x for x in d["groups"]["rule"]["days"]}
    assert "2026-10-20" not in days                               # el modelo viejo no cuenta
    sat = days["2026-11-28"]
    assert (sat["weekday"], sat["won"], sat["lost"], sat["units"]) == ("Sábado", 2, 0, 0.55)
    assert days["2026-11-20"]["cum"] == -1.7 and sat["cum"] == -1.15
    sun = days["2026-11-29"]
    assert sun["won"] == 1 and sun["provisional"] == 1            # por confirmar: cuenta y se dice
    today = days["2026-11-30"]
    assert today["n"] == 0 and today["pending"] == 2              # uno en vivo y uno que no empieza
    allp = {x["date"]: x for x in d["groups"]["picks"]["days"]}
    assert allp["2026-11-28"]["lost"] == 1 and allp["2026-11-28"]["units"] == -0.45
    assert all(i["match"] != "O vs P" for i in allp["2026-11-29"]["items"])   # sin los de poca historia
    live = [i for i in allp["2026-11-30"]["items"] if i["match"] == "S vs T"][0]
    assert live["result"] == "win" and live["decided_live"] and live["clock"] == "87'"


def test_the_trend_compares_the_last_7_days_with_the_7_before():
    t = _board()["groups"]["rule"]["trend"]
    assert t["last"] == {"units": 0.95, "days": 2, "green": 2, "red": 0, "won": 3, "lost": 0}
    assert t["prev"]["units"] == -1.7 and t["prev"]["red"] == 2
    assert t["direction"] == "sube"
    assert t["best"]["date"] == "2026-11-28" and t["worst"]["date"] in ("2026-11-18", "2026-11-20")
    assert (t["streak"], t["streak_sign"]) == (2, "verde")
    # al revés: va bajando
    flip = [dict(r, pick={**r["pick"], "result": "loss", "profit": -1.0}) if r["date"] >= "2026-11-28" else r
            for r in ROWS]
    t2 = B.days_board(flip, [], now=NOW)["groups"]["rule"]["trend"]
    assert t2["direction"] == "baja" and t2["streak_sign"] == "rojo"


def test_weeks_go_from_monday_to_sunday():
    w = {x["week"]: x for x in _board()["groups"]["rule"]["weeks"]}
    assert set(w) == {"2026-11-16", "2026-11-23"}
    assert w["2026-11-23"]["won"] == 3 and w["2026-11-23"]["units"] == 0.95
    assert w["2026-11-16"]["units"] == -1.7


def test_parlays_by_their_day_with_name_and_bonus_odds():
    g = _board()["groups"]["parlays"]
    days = {x["date"]: x for x in g["days"]}
    sat = days["2026-11-28"]
    assert (sat["won"], sat["lost"], sat["units"]) == (1, 1, 0.1751)          # 4 decimales (v2.20.0)
    names = [i["match"] for i in sat["items"]]
    assert "Parlay de 3 del fin de semana" in names and "Parlay de 3 del fin de semana #3" in names
    assert {i["odds"] for i in sat["items"]} == {"+190", "+217"}
    today = days["2026-11-30"]
    assert today["pending"] == 1 and today["items"][0]["status"] == "upcoming" and today["items"][0]["time"] == "13:45"


def test_a_day_without_anything_still_shows_today():
    d = B.days_board([], [], now=NOW)
    g = d["groups"]["rule"]
    assert [x["date"] for x in g["days"]] == ["2026-11-30"] and g["trend"]["best"] is None
    assert g["trend"]["direction"] is None


@pytest.fixture
def dash(monkeypatch):
    import dashboard.app as A
    monkeypatch.setitem(A._PAST_CACHE, "rows", None)
    monkeypatch.setattr(A, "_load_past_rows", lambda: ROWS)

    def fake_q(sql, params=None, optional=False):
        s = " ".join(str(sql).split())
        if "FROM program_parlays" in s or "FROM program_picks" in s or "FROM logic_picks" in s:
            return pd.DataFrame()             # sin la tabla de los por lógica: Resultados sale sin su grupo
        raise AssertionError(s[:90])
    monkeypatch.setattr(A, "_q", fake_q)
    return A


def test_the_days_endpoint_and_tab(dash):
    c = dash.app.test_client()
    r = c.get("/api/board/days").get_json()
    assert r["ok"] and set(r["groups"]) == {"rule", "picks", "parlays"}
    for g in r["groups"].values():
        assert set(g) == {"days", "trend", "weeks", "total", "since"}
    html = c.get("/").get_data(as_text=True)
    # v2.20.0: dentro de Resultados, con el selector de arriba
    for el_id in ('data-tab="resultados"', 'id="tab-resultados"', 'id="rsel"', 'id="dtrend"', 'id="dchips"', 'id="dkpis"',
                  'id="ditems"', 'id="dranges"', 'id="cdays"', 'id="cweeks"', 'id="dlist"', 'id="xsbody"'):
        assert el_id in html
    js = (Path(dash.__file__).parent / "ui_es5.js").read_text(encoding="utf-8")
    assert "dias: 'resultados'" in js and "loadDays(manual)" in js and "'/api/board/days'" in js
    assert "'Ayer'" in js and 'type="date"' in js                # ayer y cualquier día
    assert "=>" not in js                                        # el JS sigue siendo ES5


def test_the_parlay_tab_still_works_after_sharing_its_reader(dash):
    r = dash.app.test_client().get("/api/board/parlay").get_json()
    assert r["ok"] and r["parlays"] == [] and r["rule"] == "bono"
