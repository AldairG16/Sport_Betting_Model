"""
Por lógica (v2.23.0, 8-dic-26). El dueño: "necesito que agreguemos una nueva pestaña … por lógica … si 2
equipos tienen muchos goles por ende meterán goles … si un equipo es muy defensivo pues no recibe goles …
rivalidades, historial entre ellos, pero no nos vamos a basar tanto en el mercado". Eligió 1a (solo para ver y
medir, aparte del 🎯), todos los mercados, 3a (el mercado no pesa nada), 4a (un pick por partido, el más
firme) y 5a (sin Telegram).
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from src.models import logic_picks as L

KICK = pd.Timestamp("2026-12-12T14:30Z")
LEAGUE = "soccer_germany_bundesliga"


def _mvs(**kw):
    r = {"match": "Dortmund vs Augsburg", "match_date": KICK, "league": LEAGUE, "p_home": .66, "p_draw": .19,
         "p_away": .15, "pin_home": .64, "pin_draw": .20, "pin_away": .16, "lam_home": 2.1, "lam_away": 1.0,
         "p_over25": .62, "p_btts": .55, "skipped_at": None, "created_at": pd.Timestamp("2026-12-08T12:00Z")}
    r.update(kw)
    return pd.DataFrame([r])


def _up(**kw):
    u = {"home_team": "Borussia Dortmund", "away_team": "FC Augsburg", "home_team_norm": "dortmund",
         "away_team_norm": "augsburg", "pin_home_odds": 1.5, "pin_draw_odds": 4.6, "pin_away_odds": 6.0,
         "consensus_home_odds": 1.48, "consensus_draw_odds": 4.5, "consensus_away_odds": 5.8,
         "home_odds": 1.52, "draw_odds": 4.7, "away_odds": 6.2, "consensus_over25_odds": 1.55,
         "consensus_under25_odds": 2.45, "over25_odds": 1.58, "under25_odds": 2.5, "btts_yes_odds": 1.65,
         "btts_no_odds": 2.15, "corners_line": 9.5, "corners_over_odds": 1.85, "corners_under_odds": 1.95,
         "cards_line": 4.5, "cards_over_odds": 2.0, "cards_under_odds": 1.8}
    u.update(kw)
    return pd.DataFrame([u])


VENUE = {("dortmund", True): {"n": 10, "gf": 2.6, "ga": 1.1, "w": 7, "d": 2, "l": 1, "scored": 10, "conceded": 7,
                              "over25": 7, "btts": 6},
         ("augsburg", False): {"n": 10, "gf": 1.0, "ga": 2.0, "w": 2, "d": 2, "l": 6, "scored": 6, "conceded": 9,
                               "over25": 6, "btts": 5}}
LEAGUES = {LEAGUE: (1.75, 1.40)}


def _props(h, a, league, kickoff):
    return {"corners": {"mu": 10.4, "league_mu": 9.8, "home": [6.1, 3.9, 10], "away": [4.2, 5.5, 10]},
            "cards": {"mu": 4.1, "league_mu": 4.3, "home": [1.8, 2.1, 10], "away": [2.2, 1.9, 10]}}


PAIRS = [{"date": f"202{y}-0{m}-10", "h": "dortmund", "a": "augsburg", "home_goals": 3, "away_goals": 1,
          "home_corners": 6, "away_corners": 4, "home_cards": 2, "away_cards": 3} for y in (3, 4, 5) for m in (2, 8)]


def _build(mvs=None, up=None, venue=VENUE, props=_props, pairs=PAIRS):
    return L.build_logic(mvs if mvs is not None else _mvs(), up if up is not None else _up(), venue, LEAGUES,
                         props, pairs, ratio=0.97, names=lambda x: x.title())


# ─── la lógica ───────────────────────────────────────────────────────────────

def test_a_team_that_scores_at_home_against_a_leaky_visitor_expects_more_goals():
    league = (1.5, 1.2)
    normal = L.data_lambdas({"n": 10, "gf": 1.5, "ga": 1.2}, {"n": 10, "gf": 1.2, "ga": 1.5}, league)
    assert normal == pytest.approx(league)                                       # dos equipos normales: lo normal
    attack = L.data_lambdas({"n": 10, "gf": 2.5, "ga": 1.2}, {"n": 10, "gf": 1.2, "ga": 2.4}, league)
    assert attack[0] > 2.0                                                       # goleador contra defensa que recibe
    wall = L.data_lambdas({"n": 10, "gf": 1.5, "ga": 0.5}, {"n": 10, "gf": 1.2, "ga": 1.5}, league)
    assert wall[1] < 0.8                                                         # un local muy defensivo no recibe
    few = L.data_lambdas({"n": 1, "gf": 5.0, "ga": 1.2}, {"n": 1, "gf": 1.2, "ga": 1.5}, league)
    assert few[0] < 2.2                                                          # un solo partido se parece a su liga
    assert L.data_lambdas(None, {"n": 0}, league) is None


def test_between_them_moves_a_little_and_never_more_than_a_quarter():
    assert L.h2h_weight(2) == 0 and L.h2h_weight(None) == 0                      # menos de 3: nada
    assert 0 < L.h2h_weight(3) < L.h2h_weight(10) < L.h2h_weight(100) < L.H2H_MAX_W
    lh, la, w = L.logic_lambdas((1.5, 1.0), (1.5, 1.0), h2h_goals=6.0, h2h_n=50)
    assert 2.5 < lh + la < 2.5 + 0.25 * 3.5 and lh / la == pytest.approx(1.5)    # sube el total, igual reparto
    # 22-dic-26: "baja los promedios de Por lógica a una cuarta parte"
    assert L.DATA_WEIGHT == 0.25
    assert L.logic_lambdas((2.0, 1.0), (1.0, 1.0))[:2] == pytest.approx((1.75, 1.0))
    assert L.logic_lambdas(None, (1.0, 1.0))[:2] == pytest.approx((1.0, 1.0))
    assert L.logic_lambdas(None, None) is None


def test_the_firmest_pick_is_where_the_match_leaves_normal_the_most():
    ms = [{"market": "home_win", "logic": .66, "base": .45, "odds": 1.43},
          {"market": "over25", "logic": .62, "base": .55, "odds": 1.6},
          {"market": "dc_1x", "logic": .86, "base": .70, "odds": None},             # más de 85: no paga nada
          {"market": "corners_over_8.5", "logic": .70, "base": .40, "odds": 1.15},   # a -667: más corto que -500
          {"market": "btts", "logic": .58, "base": .30, "odds": 1.9}]                # no llega a 60
    assert L.firmest(ms)["market"] == "home_win"
    low = [{"market": "btts", "logic": .55, "base": .52, "odds": 1.9},
           {"market": "under25", "logic": .58, "base": .45, "odds": None}]
    assert L.firmest(low)["market"] == "under25"                                 # nada llega a 60: lo más probable


def test_every_analyzed_match_gets_one_pick_with_its_reason_in_plain_words():
    rows = _build()
    assert len(rows) == 1
    r = rows[0]
    assert (r["market"], r["label"], r["family"]) == ("home_win", "Gana Borussia Dortmund", "Ganador")
    assert r["display"] == "Borussia Dortmund vs FC Augsburg"
    assert 0.60 <= r["logic_prob"] <= 0.85 and r["base_prob"] < 0.5
    assert r["reason"].startswith("Borussia Dortmund en casa: ganó 7, empató 2 y perdió 1 de sus últimos 10")
    assert "entre ellos: Borussia Dortmund ganó 6" in r["reason"]
    assert r["reason"].endswith("65 de cada 100 según la lógica (lo normal en su liga: 45).")
    f = r["facts"]
    json.dumps(f)                                                                # se guarda como JSONB
    fams = {m[2] for m in f["markets"]}
    assert fams == {"Ganador", "Doble oportunidad", "Goles", "Ambos anotan", "Córners", "Tarjetas"}   # todos (2)
    assert {m[0] for m in f["markets"]} >= {"over_1.5", "over25", "over_3.5", "btts_no", "dc_x2",
                                             "corners_under_9.5", "cards_over_4.5"}


def test_every_market_it_can_pick_is_one_the_program_knows_how_to_settle():
    from src.utils.output_checks import settle_independent
    score = {"home_goals": 2, "away_goals": 1, "home_corners": 6, "away_corners": 4, "home_yellow": 2,
             "away_yellow": 3, "home_red": 0, "away_red": 1}
    for m in _build()[0]["facts"]["markets"]:
        assert settle_independent(m[0], score) in ("win", "loss"), m[0]


def test_the_market_does_not_move_the_logic_pick():
    # 3a: las casas solo se ven al lado; con otros momios el pick y su probabilidad son los mismos
    a = _build()[0]
    b = _build(up=_up(pin_home_odds=2.6, pin_draw_odds=3.3, pin_away_odds=2.9, consensus_home_odds=2.5,
                      consensus_over25_odds=2.3, consensus_under25_odds=1.6, corners_line=11.5))[0]
    assert (a["market"], a["logic_prob"], a["base_prob"]) == (b["market"], b["logic_prob"], b["base_prob"])
    assert a["casas_prob"] != b["casas_prob"]


def test_goals_and_corners_follow_the_teams():
    goals = _build(mvs=_mvs(p_home=.36, p_draw=.30, p_away=.34, lam_home=1.9, lam_away=1.8),
                   venue={("dortmund", True): {**VENUE[("dortmund", True)], "gf": 2.9, "ga": 2.2},
                          ("augsburg", False): {**VENUE[("augsburg", False)], "gf": 2.0, "ga": 2.6}})[0]
    assert goals["family"] == "Goles" and goals["label"].startswith("Más de")
    assert "Borussia Dortmund mete 2.9 y recibe 2.2 goles por partido en casa" in goals["reason"]

    def corners(h, a, league, kickoff):
        return {"corners": {"mu": 13.0, "league_mu": 9.5, "home": [8.0, 5.0, 10], "away": [6.5, 6.0, 10]}}
    c = _build(mvs=_mvs(p_home=.36, p_draw=.30, p_away=.34, lam_home=1.3, lam_away=1.1), venue={}, props=corners,
               pairs=[])[0]
    assert c["family"] == "Córners" and c["label"].startswith("Más de")
    assert "Borussia Dortmund saca 8.0 córners por partido y le sacan 5.0 (sus últimos 10)" in c["reason"]
    assert "se esperan 13.0 córners; en su liga lo normal es 9.5" in c["reason"]


def test_a_rivalry_with_many_cards_raises_the_cards():
    calm = L.h2h_facts([], "dortmund", "augsburg", KICK)
    hot = L.h2h_facts([{**p, "home_cards": 5, "away_cards": 4} for p in PAIRS], "dortmund", "augsburg", KICK)
    assert calm is None and hot["cards"] == 9.0 and hot["cards_n"] == 6
    mu, w = L.nudge(4.1, hot["cards"], hot["cards_n"])
    assert 4.1 < mu < 4.1 + 0.25 * (9.0 - 4.1) and w > 0
    # un partido de hoy ya cargado no cuenta en su propio historial (36 h, pair_history)
    today = {**PAIRS[0], "date": "2026-12-12"}
    assert L.h2h_facts([today], "dortmund", "augsburg", KICK) is None


def test_without_history_or_model_goals_it_still_picks():
    rows = _build(mvs=_mvs(lam_home=None, lam_away=None), venue={}, props=None, pairs=[])
    assert len(rows) == 1 and rows[0]["market"]                                  # nunca se esconde
    assert rows[0]["facts"]["goals"]["logic"] == [1.75, 1.4]                     # los de su liga


def test_double_chance_has_the_casas_and_an_estimated_playdoit_price():
    from src.models.program_picks import _num
    c = L.casas_view(_mvs().iloc[0].to_dict(), next(_up().itertuples(index=False)), ratio=1.0)
    pin = [1 / 1.5, 1 / 4.6, 1 / 6.0]
    assert c["dc_1x"]["casas"] == pytest.approx((pin[0] + pin[1]) / sum(pin))
    assert _num(c["dc_1x"]["odds"]) == pytest.approx(1 / (1 / 1.48 + 1 / 4.5))
    assert c["corners_over_9.5"]["odds"] == pytest.approx(1.85 * 0.96)
    assert c["over_1.5"]["estimated"] and c["over_1.5"]["odds"] is None          # sin momio real: no cuenta dinero


# ─── guardar y cobrar ────────────────────────────────────────────────────────

class _Conn:
    def __init__(self, log):
        self.log = log

    def execute(self, sql, params=None):
        self.log.append((" ".join(str(sql).split()), params))
        return type("R", (), {"rowcount": 0})()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Engine:
    def __init__(self):
        self.log = []

    def begin(self):
        return _Conn(self.log)


def test_a_match_espn_already_started_keeps_its_logic_pick(monkeypatch):
    from src.features import pair_history as PH
    from src.models import program_picks as PP
    mvs = pd.concat([_mvs(), _mvs(match="Bayern vs Mainz", league=LEAGUE)], ignore_index=True)
    up = pd.concat([_up(), _up(home_team="Bayern", away_team="Mainz", home_team_norm="bayern",
                               away_team_norm="mainz")], ignore_index=True)
    reads = []

    def read_sql(sql, engine, params=None):
        s = " ".join(str(sql).split())
        reads.append(s)
        if "FROM model_vs_sharp" in s:
            return mvs
        if "FROM upcoming_matches" in s:
            return up
        if "GROUP BY team, at_home" in s:
            assert params["n"] == 10 and len(params["teams"]) == 4                  # los 4 equipos, normalizados
            return pd.DataFrame([{"team": "dortmund", "at_home": True, "n": 10, "gf": 2.6, "ga": 1.1, "w": 7, "d": 2,
                                  "l": 1, "scored": 10, "conceded": 7, "over25": 7, "btts": 6}])
        if "GROUP BY league" in s:
            return pd.DataFrame([{"league": LEAGUE, "n": 300, "h": 1.75, "a": 1.40}])
        raise AssertionError(s)
    monkeypatch.setattr(L.pd, "read_sql", read_sql)
    monkeypatch.setattr(L, "_props_for", lambda engine, teams, kicks: None)
    monkeypatch.setattr(PH, "load_pairs", lambda engine, pairs, props=False: [] if props else 1 / 0)
    monkeypatch.setattr(PP, "_ratio", lambda engine: 0.97)
    from src.utils.team_normalizer import normalize_team
    monkeypatch.setattr(PP, "started_early", lambda engine, normalize, now: {PP.match_key("Bayern", "Mainz", normalize_team)})
    saved = []
    monkeypatch.setattr(L, "_upsert", lambda conn, rows: saved.extend(rows))
    assert L.snapshot_logic(engine=_Engine()) == 1
    assert [r["match"] for r in saved] == ["Dortmund vs Augsburg"]
    mvs_sql = next(s for s in reads if "FROM model_vs_sharp" in s)
    assert "SELECT *" not in mvs_sql and "lam_home" in mvs_sql                   # solo las columnas que usa


def test_the_upsert_never_touches_a_settled_or_started_pick():
    log = []
    row = {**_build()[0]}
    L._upsert(_Conn(log), [row])
    sql, params = log[0]
    assert "WHERE logic_picks.result IS NULL AND logic_picks.match_date > NOW()" in sql
    assert json.loads(params["facts0"])["home"] == "Borussia Dortmund"


def test_it_settles_at_the_playdoit_price_and_without_price_only_the_result(monkeypatch):
    from src.models import program_picks as PP
    from src.models import save_bets as SB
    pending = pd.DataFrame([{"id": 1, "match": "Dortmund vs Augsburg", "match_date": KICK, "market": "home_win",
                             "league": LEAGUE, "playdoit_odds": 1.45},
                            {"id": 2, "match": "Bayern vs Mainz", "match_date": KICK, "market": "over_1.5",
                             "league": LEAGUE, "playdoit_odds": None}])
    monkeypatch.setattr(L.pd, "read_sql", lambda sql, engine, params=None: pending)
    monkeypatch.setattr(SB, "_preload_matches", lambda dates: pd.DataFrame())
    monkeypatch.setattr(SB, "plan_shadow_resolutions",
                        lambda p, m: [{"id": r["id"], "result": "win", "profit": r["odds"] - 1} for r in p.to_dict("records")])
    monkeypatch.setattr(PP, "_with_early_payout", lambda engine, plan, rows, what="": [{**x, "pa_paid": False} for x in plan])
    eng = _Engine()
    st = L.resolve_logic(engine=eng)
    assert st["resolved"] == 2
    upd = next(p for s, p in eng.log if s.startswith("UPDATE logic_picks SET result = :result"))
    assert [(x["id"], x["profit"]) for x in upd] == [(1, pytest.approx(0.45)), (2, None)]


def test_it_runs_after_the_program_picks_every_morning_and_evening(monkeypatch):
    from tests.test_program_picks import _steps
    for fn in ("run_morning", "run_evening"):
        names, steps, O = _steps(monkeypatch, fn)
        assert steps["Picks por lógica"] is O.step_logic_picks
        assert names.index("Picks por lógica") == names.index("Picks del programa") + 1
    names, _, _ = _steps(monkeypatch, "run_closing")
    assert "Picks por lógica" not in names                                       # cada 30 min sería leer de más


# ─── el chequeo diario ───────────────────────────────────────────────────────

def test_the_daily_check_flags_a_match_without_its_logic_pick():
    from src.utils.output_checks import missing_logic
    rows = [{"match": "dortmund vs augsburg", "match_date": KICK, "has_logic": True},
            {"match": "bayern vs mainz", "match_date": KICK, "has_logic": False}]
    assert missing_logic(rows) == ["bayern vs mainz 2026-12-12 14:30"]
    assert missing_logic(rows[:1]) == []


# ─── el dashboard ────────────────────────────────────────────────────────────

def _db_row(i, result=None, profit=None, family="Ganador", casas=0.63, logic=0.66, odds=1.45):
    return {"id": i, "match": "dortmund vs augsburg", "match_date": KICK, "league": LEAGUE,
            "display": "Borussia Dortmund vs FC Augsburg", "market": "home_win", "label": "Gana Borussia Dortmund",
            "family": family, "logic_prob": logic, "base_prob": 0.45, "casas_prob": casas, "playdoit_odds": odds,
            "result": result, "profit": profit, "pa_paid": None, "reason": "Porque sí."}


def test_the_board_says_how_it_goes_against_the_casas():
    from dashboard import logic_board as LB
    fams = [{"family": "Ganador", "n": 40, "won": 26, "lost": 14, "push": 0, "units": -1.2, "priced": 38, "n_c": 40,
             "won_c": 26, "exp_c": 27.0, "exp_logic": 28.4},
            {"family": "Goles", "n": 0, "won": 0, "lost": 0, "push": 0, "units": None, "priced": 0, "n_c": 0,
             "won_c": 0, "exp_c": None, "exp_logic": None}]
    b = LB.logic_board([_db_row(1)], fams)
    a = b["record"]["all"]
    assert (a["n"], a["won"], a["hit"], a["extra_pts"], a["per_100"]) == (40, 26, 0.65, -2.5, -3.2)
    assert [x["family"] for x in b["record"]["by_family"]] == ["Ganador"]       # sin cobrados no sale
    assert b["verdict"].startswith("Por ahora la lógica no le gana a las casas: acierta -2.5 de cada 100")
    assert b["upcoming"][0]["us"] == "-222" and b["upcoming"][0]["icon"] == "🏆"
    assert b["upcoming"][0]["league"] == "Bundesliga" and "history" not in b      # lo jugado: /api/board/logic/played
    few = LB.logic_board([], [{**fams[0], "n_c": 12}])
    assert "hacen falta 30" in few["verdict"]


def test_the_tab_reads_the_table_again_only_when_it_changed(monkeypatch):
    import dashboard.app as dash
    seen, ver = [], {"v": ("5", "2026-12-08 12:00", "None")}

    def fake_q(sql, params=None, optional=False):
        s = " ".join(str(sql).split())
        seen.append(s)
        if s.startswith("SELECT COUNT(*) AS n, MAX(picked_at)"):
            return pd.DataFrame([dict(zip(("n", "p", "r"), ver["v"]))])
        if "AS xg FROM logic_picks" in s:
            return pd.DataFrame([_db_row(1)])
        if "FROM logic_picks GROUP BY 1, 2" in s:
            assert params == {"cross": list(L.CROSS_LEAGUES), "old": "2026-12-10"}     # los de antes, en la misma
            return pd.DataFrame(columns=["family", "old"])
        if "WHERE id = :i" in s:
            assert params == {"i": 7}
            return pd.DataFrame([{"reason": "Porque sí.", "facts": json.dumps({"home": "Borussia Dortmund"})}])
        return pd.DataFrame(columns=list(_db_row(0)))
    monkeypatch.setattr(dash, "_q", fake_q)
    monkeypatch.setitem(dash._LOGIC_CACHE, "ver", None)
    c = dash.app.test_client()
    d = c.get("/api/board/logic").get_json()
    assert d["ok"] and d["upcoming"][0]["label"] == "Gana Borussia Dortmund" and d["rules"]["min_odds_us"] == "-500"
    assert d["rules"]["data_w"] == L.DATA_WEIGHT                                 # la página dice cuánto pesa
    n = len(seen)
    c.get("/api/board/logic")
    assert len(seen) == n + 1                                                    # solo la versión
    ver["v"] = ("6", "2026-12-08 18:00", "None")
    c.get("/api/board/logic")
    assert len(seen) == n + 1 + 3                                                # cambió: vuelve a leer
    one = c.get("/api/board/logic/7").get_json()
    assert one["ok"] and one["facts"]["home"] == "Borussia Dortmund"


def test_the_page_has_the_tab():
    import dashboard.app as dash
    html = dash.app.test_client().get("/").get_data(as_text=True)
    assert 'data-tab="logica"' in html and 'id="tab-logica"' in html and 'id="gknext"' in html


def _node(code: str):
    if not shutil.which("node"):
        pytest.skip("sin node")
    js = (Path(__file__).parent.parent / "dashboard" / "ui_es5.js").read_text(encoding="utf-8")
    fns = []
    for n in ("esc", "p100", "signed", "stakeTxt", "money", "gkPct", "gkUs", "gkVenue", "gkProp",
              "gkEurope", "gkTimes", "gkLeagueLine", "gkShare",
              "logicDetailHtml"):
        m = re.search(r"^function " + n + r"\(.*\}[ \t]*\n", js, re.M) or re.search(r"^function " + n + r"\(.*?^}\n", js, re.S | re.M)
        assert m, n
        fns.append(m.group(0))
    out = subprocess.run(["node", "-e", "var STAKE = 100;\n" + "\n".join(fns) + code],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_detail_shows_every_market_with_the_logic_the_normal_and_the_casas():
    f = _build()[0]["facts"]
    got = _node("var d = " + json.dumps({"facts": f}) + ";\nconsole.log(JSON.stringify(["
                "logicDetailHtml(d, {market: 'home_win'}).replace(/<[^>]+>/g, ' ').replace(/\\s+/g, ' ')]));")
    text = got[0]
    assert "Goles esperados : Borussia Dortmund 2.3 · FC Augsburg 1.0" in text
    assert "Borussia Dortmund en casa 10 7-2-1 2.6 1.1" in text
    assert "Córners : se esperan 10.4 (lo normal en su liga 9.8) · Borussia Dortmund saca 6.1 y le sacan 3.9" in text
    assert "Entre ellos : 6 partidos" in text
    assert "Gana Borussia Dortmund ← pick 65 45 +20 63 -230" in text


def test_the_detail_says_how_much_each_part_of_the_goals_weighed_in_that_pick():
    # 22-dic-26: los promedios bajaron de la mitad a una cuarta parte; un pick de antes sigue diciendo mitad y mitad
    f = _build()[0]["facts"]
    assert f["goals"]["data_w"] == 0.25
    old = {**f, "goals": {k: v for k, v in f["goals"].items() if k != "data_w"}}
    alone = _build(venue={})[0]["facts"]                                         # sin historia: solo el programa
    assert alone["goals"]["data"] is None and alone["goals"]["data_w"] is None
    new, before, only = _node("var show = function(f){ return logicDetailHtml({facts: f}, {market: 'home_win'})"
                              ".replace(/<[^>]+>/g, ' ').replace(/\\s+/g, ' '); };\nconsole.log(JSON.stringify(["
                              + ", ".join(f"show({json.dumps(x)})" for x in (f, old, alone)) + "]));")
    assert "(75 de cada 100 el programa 2.1-1.0 y 25 de cada 100 lo que mete y recibe cada uno " in new
    assert "(mitad el programa 2.1-1.0 y mitad lo que mete y recibe cada uno " in before
    assert "(el programa 2.1-1.0 y lo que mete y recibe cada uno —" in only


def test_the_page_takes_the_weights_from_the_rules():
    js = (Path(__file__).parent.parent / "dashboard" / "ui_es5.js").read_text(encoding="utf-8")
    rule = js[js.index("el('gkrule').innerHTML"):js.index("gkFillLeagues();\n  renderGkAll();")]
    assert "Math.round(r.data_w * 100)" in rule and "Math.round((1 - r.data_w) * 100)" in rule
    assert "mitad" not in rule                                                   # un número escrito a mano se queda viejo


def test_the_old_date_of_a_rescheduled_match_is_voided_here_too(monkeypatch):
    # el 27-oct un reprogramado contaba dos veces en los picks (rescheduled.py): el pick por lógica tampoco
    from src.models import rescheduled as R
    old, new = pd.Timestamp("2026-12-12T14:30Z"), pd.Timestamp("2026-12-13T14:30Z")

    def read_sql(sql, engine, params=None):
        s = " ".join(str(sql).split())
        if "FROM logic_picks" in s and "GROUP BY" in s:
            return pd.DataFrame([{"match": "a vs b", "match_date": old, "written": old - pd.Timedelta(days=2)},
                                 {"match": "a vs b", "match_date": new, "written": old}])
        if "FROM live_scores" in s:
            return pd.DataFrame([{"home": "a", "away": "b", "kickoff": new}])
        raise RuntimeError('relation "x" does not exist')
    monkeypatch.setattr(R.pd, "read_sql", read_sql)
    eng = _Engine()
    out = R.void_rescheduled(engine=eng)
    assert out["logic_picks"] == 0                                               # _Conn devuelve rowcount 0
    voids = [p for s, p in eng.log if s.startswith("UPDATE logic_picks SET result = 'stale'")]
    assert [p["match_date"] for p in voids] == [old.to_pydatetime()]            # solo el horario que no se jugó



# ─── la Champions: su liga y su Champions, aparte (9-dic-26) ─────────────────
# El dueño: "¿también en los partidos de Champions se revisa cómo andan esos equipos en liga y en Champions?";
# eligió 1: cada uno contra su propia liga, ajustado con cómo les va en Europa a los de esa liga, y lo que lleva
# en la Champions esta temporada aparte.

UCL = "soccer_uefa_champs_league"
UCL_GOALS = (2.05, 1.63)
EPL = {"league": "soccer_epl", "lg": (1.60, 1.30)}
LIGA = {"league": "soccer_spain_la_liga", "lg": (1.45, 1.15)}
NOR = {"league": "soccer_norway_eliteserien", "lg": (1.70, 1.30)}


def _v(n, gf, ga, w=5, d=3, l=2):
    return {"n": n, "gf": gf, "ga": ga, "w": w, "d": d, "l": l, "scored": 8, "conceded": 7, "over25": 6, "btts": 5}


def test_europe_form_counts_what_it_did_against_what_is_normal_in_each_match():
    assert L.europe_form(None) == {"n": 0, "att": 1.0, "def": 1.0}
    e = L.europe_form([{"league": UCL, "at_home": True, "n": 3, "gf": 9, "ga": 3, "w": 3, "d": 0, "l": 0},
                       {"league": UCL, "at_home": False, "n": 2, "gf": 4, "ga": 2, "w": 1, "d": 1, "l": 0}])
    assert (e["n"], e["w"], e["d"], e["l"], e["gf"], e["ga"]) == (5, 4, 1, 0, 2.6, 1.0)
    assert e["att"] > 1.2 and e["def"] < 0.9                    # mete mucho más y recibe menos que lo normal
    assert L.europe_form([{"league": UCL, "at_home": True, "n": 5, "gf": 0, "ga": 19, "w": 0, "d": 0, "l": 5}])["att"] < 0.6


def test_in_the_champions_its_league_is_compared_with_its_league_not_with_the_champions():
    # Arsenal y Real Madrid como el promedio de su liga: antes, sus números de liga contra los 3.7 goles de la
    # Champions daban un partido cerrado; ahora salen cerca de lo normal de la Champions
    home = {**EPL, "venue": _v(10, 1.60, 1.30), "europe": L.europe_form(None)}
    away = {**LIGA, "venue": _v(10, 1.15, 1.45), "europe": L.europe_form(None)}
    new = sum(L.cross_lambdas(home, away, UCL_GOALS))
    old = sum(L.data_lambdas(_v(10, 1.60, 1.30), _v(10, 1.15, 1.45), UCL_GOALS))
    assert old < 3.0 and abs(new - sum(UCL_GOALS)) < 0.4 and new > old + 0.6


def test_a_giant_of_an_easy_league_does_not_come_inflated():
    # Bodø/Glimt arrasa en Noruega; contra un equipo como el promedio de la Premier ya no sale favorito
    bodo = {**NOR, "venue": _v(10, 2.6, 0.9, w=8, d=1, l=1), "europe": L.europe_form(None)}
    epl = {**EPL, "venue": _v(10, 1.60, 1.30), "europe": L.europe_form(None)}
    lh, la = L.cross_lambdas(epl, bodo, UCL_GOALS)
    old_h, old_a = L.data_lambdas(_v(10, 1.60, 1.30), _v(10, 2.6, 0.9), UCL_GOALS)
    assert la < old_a and lh > la                                # el de la Premier en casa espera más goles
    assert L.league_strength(L.LEAGUE_EUROPE["soccer_norway_eliteserien"]) == "peor"
    assert L.league_strength(L.LEAGUE_EUROPE["soccer_epl"]) == "mejor"


def test_a_team_whose_league_we_do_not_follow_counts_its_europe():
    # Slovan Bratislava: no seguimos la liga de Eslovaquia; perdió sus 5 de Champions metiendo 1
    lost = L.europe_form([{"league": UCL, "at_home": True, "n": 2, "gf": 0, "ga": 5, "w": 0, "d": 0, "l": 2},
                          {"league": UCL, "at_home": False, "n": 3, "gf": 1, "ga": 14, "w": 0, "d": 0, "l": 3}])
    rival = {"league": None, "lg": None, "venue": None, "europe": L.europe_form(None)}
    with_europe = L.cross_lambdas({"league": None, "lg": None, "venue": None, "europe": lost}, rival, UCL_GOALS)
    blank = L.cross_lambdas({"league": None, "lg": None, "venue": None, "europe": L.europe_form(None)}, rival, UCL_GOALS)
    assert with_europe[0] < blank[0] and with_europe[1] > blank[1]


def _cross():
    eu = L.europe_form([{"league": UCL, "at_home": True, "n": 3, "gf": 6, "ga": 2, "w": 3, "d": 0, "l": 0},
                        {"league": UCL, "at_home": False, "n": 2, "gf": 4, "ga": 2, "w": 1, "d": 0, "l": 1}])
    return {"dortmund": {"league": "soccer_germany_bundesliga", "lg": (1.75, 1.40), "home": _v(10, 2.4, 1.0, 7, 1, 2),
                         "away": None, "europe": eu},
            "augsburg": {"europe": L.europe_form([{"league": UCL, "at_home": False, "n": 3, "gf": 1, "ga": 9,
                                                   "w": 0, "d": 0, "l": 3}])}}


def test_a_champions_pick_shows_its_league_and_its_champions_apart():
    leagues = {**LEAGUES, UCL: UCL_GOALS}
    r = L.build_logic(_mvs(league=UCL), _up(), VENUE, leagues, None, [], ratio=0.97, names=lambda x: x.title(),
                      cross=_cross())[0]
    f = r["facts"]
    assert f["venue"]["home"]["gf"] == 2.4                       # solo su liga, no los 10 revueltos de VENUE
    eu = f["europe"]
    assert eu["comp_name"] == "Champions League" and eu["home"]["league_name"] == "Bundesliga"
    assert eu["away"]["league"] is None and eu["away"]["eur"]["n"] == 3
    assert f["goals"]["base"] == list(UCL_GOALS)
    assert "en casa en su liga" in r["reason"] and "en la Champions League esta temporada: ganó 4" in r["reason"]
    assert "de FC Augsburg el programa no sigue su liga" in r["reason"]
    assert "(lo normal en la Champions League:" in r["reason"]
    # sin poder leer su liga (cross None) sale como antes, nunca sin pick
    old = L.build_logic(_mvs(league=UCL), _up(), VENUE, leagues, None, [], ratio=0.97, names=lambda x: x.title())[0]
    assert old["facts"]["europe"] is None and old["facts"]["venue"]["home"]["gf"] == 2.6


def test_the_champions_reads_its_league_and_europe_only_when_there_is_champions(monkeypatch):
    seen = []

    def read_sql(sql, engine, params=None):
        s = " ".join(str(sql).split())
        seen.append((s, params))
        if "GROUP BY team, league, at_home" in s and "LIKE ANY" in s:
            assert params["cups"] == ["soccer_uefa_%", "soccer_fifa_%", "soccer_conmebol_%", "soccer_concacaf_%"]
            assert params["n"] == 10 and params["min_n"] == 5 and params["teams"] == ["augsburg", "dortmund"]
            return pd.DataFrame([{"team": "dortmund", "league": "soccer_germany_bundesliga", "at_home": True,
                                  **_v(10, 2.4, 1.0)}])
        if "league = ANY(:comps)" in s:
            assert params["comps"] == list(L.CROSS_LEAGUES) and params["since"] == L.season_start()
            return pd.DataFrame([{"team": "augsburg", "league": UCL, "at_home": False, "n": 3, "gf": 1, "ga": 9,
                                  "w": 0, "d": 0, "l": 3}])
        if "GROUP BY league" in s:
            assert params["leagues"] == ["soccer_germany_bundesliga"]                 # solo la que falta
            return pd.DataFrame([{"league": "soccer_germany_bundesliga", "n": 300, "h": 1.75, "a": 1.40}])
        raise AssertionError(s)
    monkeypatch.setattr(L.pd, "read_sql", read_sql)
    assert L._cross_for(None, _mvs(), {}, None) is None and not seen              # sin Champions, nada
    c = L._cross_for(None, _mvs(league=UCL), {UCL: UCL_GOALS}, None)
    assert c["dortmund"]["lg"] == (1.75, 1.40) and c["dortmund"]["home"]["n"] == 10
    assert c["augsburg"]["europe"]["n"] == 3 and "league" not in c["augsburg"]

    def broken(sql, engine, params=None):
        raise RuntimeError("se cayó")
    monkeypatch.setattr(L.pd, "read_sql", broken)
    assert L._cross_for(None, _mvs(league=UCL), {}, None) is None                  # entonces como antes


def test_the_old_champions_picks_are_counted_apart():
    from dashboard import logic_board as LB
    row = {"family": "Goles", "n": 9, "won": 4, "lost": 5, "push": 0, "units": -1.0, "priced": 9, "n_c": 9,
           "won_c": 4, "exp_c": 5.0, "exp_logic": 6.3, "total": 9}
    fams = [{**row, "old": True}, {**row, "old": False, "n": 2, "won": 2, "lost": 0, "n_c": 2, "won_c": 2,
                                   "exp_c": 1.2, "total": 2}]
    b = LB.logic_board([], fams)
    assert b["record"]["all"]["n"] == 2 and b["record"]["all"]["won"] == 2           # los de antes no cuentan
    assert b["old"]["total"] == 9 and b["old"]["note"].startswith(
        "Aparte: 9 de Champions hasta el 9 de diciembre salieron con la forma de antes")
    assert b["old"]["note"].endswith(": 4 ganados y 5 perdidos.")
    assert LB.logic_board([], [fams[1]])["old"]["note"] is None
    one = LB.logic_board([], [{**row, "old": True, "won": 1, "lost": 1, "n": 2}])["old"]["note"]
    assert one.endswith(": 1 ganado y 1 perdido.")                               # singular (v2.9.3)
    assert LB.is_old(UCL, "2026-12-09T20:00Z") and not LB.is_old(UCL, "2026-12-10T20:00Z")
    assert not LB.is_old(LEAGUE, "2026-12-09T20:00Z")
    ucl = LB.pick_row({**_db_row(1), "league": UCL, "match_date": pd.Timestamp("2026-12-09T20:00Z")})
    assert ucl["old"] and ucl["normal"] == "en la Champions League"
    assert LB.pick_row(_db_row(1))["normal"] == "en su liga"


def test_the_detail_of_a_champions_match_shows_its_league_and_its_champions():
    leagues = {**LEAGUES, UCL: UCL_GOALS}
    f = L.build_logic(_mvs(league=UCL), _up(), VENUE, leagues, None, [], ratio=0.97, names=lambda x: x.title(),
                      cross=_cross())[0]["facts"]
    got = _node("var d = " + json.dumps({"facts": f}) + ";\nconsole.log(JSON.stringify(["
                "logicDetailHtml(d, {market: 'home_win'}).replace(/<[^>]+>/g, ' ').replace(/\\s+/g, ' ')]));")
    text = got[0]
    assert "Borussia Dortmund en casa en su liga 10 7-1-2 2.4 1.0" in text
    assert "Borussia Dortmund en la Champions League esta temporada 5 4-0-1 2.0 0.8" in text
    assert "FC Augsburg en la Champions League esta temporada 3 0-0-3 0.3 3.0" in text
    assert "lo normal en la Champions League 2.0-1.6" in text
    assert "de cada 100: la lógica, lo normal en la Champions League y las casas" in text
    assert "los de Bundesliga meten 13 de cada 100 más y reciben 14 de cada 100 menos" in text
    assert "una liga que el programa no sigue: cuenta lo que lleva en Europa" in text
