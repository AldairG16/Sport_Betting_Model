"""
El estilo en «Por lógica» y el choque de estilos vigilado (v2.26.0, 10-dic-26). El dueño eligió (1a) meter el
estilo en los córners y tarjetas de «Por lógica» para medir si le gana a las casas sin tocar el 🎯 (la prueba
limpia dejó solo las tarjetas) y (2a) vigilar cada semana la pista del contragolpe. Sin red ni DB.
"""

import math

import pytest

from src.models import logic_picks as L
from src.models import style_watch as SW
from tests.test_logic_picks import KICK, _mvs

HOT = {"team": "dortmund", "labels": "presion", "z_fouls": 2.0, "z_ppda": 0.0, "z_possession": 0.0}
CALM = {"team": "augsburg", "labels": "contragolpe", "z_fouls": 1.5, "z_ppda": 0.0, "z_possession": 1.0}


# ─── 1a: las tarjetas con el estilo ──────────────────────────────────────────

def test_fouls_and_the_visitors_ball_raise_the_cards_and_it_is_capped():
    f = L.style_factor("cards", HOT, CALM)
    assert f == pytest.approx(math.exp(0.0198 * 2.0 + 0.0219 * 1.5 + 0.0206 * 1.0))
    wild = {**HOT, "z_fouls": 9.0}                                            # z topado a 3 y factor a ±10%
    assert L.style_factor("cards", wild, {**CALM, "z_fouls": 9.0, "z_possession": 9.0}) <= L.STYLE_CAP[1]
    calm = {**HOT, "z_fouls": -3.0}
    assert L.style_factor("cards", calm, {**CALM, "z_fouls": -3.0, "z_possession": -3.0}) < 1
    # córners: la prueba limpia no lo sostuvo; sin perfil de alguno o sin un z: como antes
    assert L.style_factor("corners", HOT, CALM) is None
    assert L.style_factor("cards", HOT, None) is None
    assert L.style_factor("cards", HOT, {**CALM, "z_fouls": None}) is None


def test_the_logic_pick_keeps_what_the_cards_were_without_the_style():
    styles = {"dortmund": HOT, "augsburg": CALM}

    def cards(h, a, league, kickoff):
        return {"cards": {"mu": 4.1, "league_mu": 4.3, "home": [2.6, 2.1, 10], "away": [2.5, 1.9, 10]}}
    mvs = _mvs(p_home=.36, p_draw=.30, p_away=.34, lam_home=1.3, lam_away=1.1)
    plain = L.build_logic(mvs, _up_no_cards(), {}, {}, cards, [], ratio=0.97, names=lambda x: x.title())[0]
    styled = L.build_logic(mvs, _up_no_cards(), {}, {}, cards, [], ratio=0.97, names=lambda x: x.title(),
                           styles=styles)[0]
    p0, p1 = plain["facts"]["props"]["cards"], styled["facts"]["props"]["cards"]
    f = L.style_factor("cards", HOT, CALM)
    assert p0["style"] is None and p0["mu"] == p0["mu_no_style"] == 4.1
    assert p1["mu_no_style"] == 4.1 and p1["mu"] == pytest.approx(4.1 * f, abs=0.01) and p1["style"] == round(f, 3)
    over = {m[0]: m[3] for m in styled["facts"]["markets"]}["cards_over_4.5"]
    over0 = {m[0]: m[3] for m in plain["facts"]["markets"]}["cards_over_4.5"]
    assert over > over0                                                       # más tarjetas esperadas
    if styled["family"] == "Tarjetas":
        assert "por cómo juegan" in styled["reason"]


def _up_no_cards():
    from tests.test_logic_picks import _up
    return _up(cards_line=None, corners_line=None)


def test_the_reason_says_it_only_when_the_style_moves_three_or_more():
    pick = {"family": "Tarjetas", "market": "cards_over_4.5", "label": "Más de 4.5 tarjetas", "logic": .6, "base": .45}
    base = {"home": "A", "away": "B", "venue": {}, "props": {"cards": {"mu": 4.6, "league_mu": 4.2, "style": 1.06,
                                                                         "mu_no_style": 4.34}}}
    assert "las tarjetas suben 6 de cada 100" in L.reason_text(pick, base)
    base["props"]["cards"]["style"] = 1.02
    assert "por cómo juegan" not in L.reason_text(pick, base)


# ─── 2a: el estilo de antes del partido y la vigilancia ──────────────────────

def test_the_labels_before_the_match_are_saved_once_and_never_after_kickoff():
    rows = [{"match": "dortmund vs augsburg", "match_date": KICK}, {"match": "x vs y", "match_date": KICK}]
    tags = SW.tag_rows(rows, {"dortmund": HOT, "augsburg": CALM})
    assert tags == [{"match": "dortmund vs augsburg", "match_date": KICK, "home_labels": "presion",
                     "away_labels": "contragolpe"}]                         # sin perfiles de ninguno: no se guarda
    from tests.fake_db import FakeEngine
    eng = FakeEngine()
    with eng.begin() as conn:
        SW.save_tags(conn, tags)
    (sql, params), = eng.statements("INSERT INTO style_snapshots")
    assert "WHERE style_snapshots.match_date > NOW()" in sql and params == tags


def _r(home_labels, away_labels, hg, ag, ph=.57):
    return {"match": "a vs b", "match_date": KICK, "home_labels": home_labels, "away_labels": away_labels,
            "pin_home": ph, "pin_draw": .25, "pin_away": .18, "mkt_over25": .45, "hg": hg, "ag": ag}


def test_each_clash_bets_that_the_home_side_does_not_win():
    price = {"home": 1.7, "draw": 3.8, "away": 5.0}
    (name, p, won, odds), = SW.bets_of(_r("presion,posesion", "contragolpe,balon_largo", 1, 1), price)
    assert name == "presiona_contra" and p == pytest.approx(.43) and won is True
    assert odds == pytest.approx(1 / (1 / 3.8 + 1 / 5.0))
    (name, _, won, _), = SW.bets_of(_r("contragolpe", "posesion", 2, 0))
    assert name == "contra_posesion" and won is False
    assert SW.bets_of(_r("posesion", "contragolpe", 0, 1)) == []              # al revés no es la señal
    assert SW.bets_of(_r("presion", "contragolpe", None, 1)) == []           # sin marcador todavía


def test_two_teams_that_sit_back_bet_the_draw_and_few_goals():
    # 10-dic-26, el dueño: "puede ser empate o pocos goles"
    price = {"home": 2.6, "draw": 3.0, "away": 3.1, "over": 2.2, "under": 1.7}
    got = {b[0]: b[1:] for b in SW.bets_of(_r("atras,balon_largo", "atras", 1, 1), price)}
    assert got == {"atras_empate": (.25, True, 3.0), "atras_menos": (pytest.approx(.55), True, 1.7)}
    got = {b[0]: b[1:] for b in SW.bets_of(_r("atras", "atras", 2, 1), price)}
    assert got["atras_empate"][1] is False and got["atras_menos"][1] is False         # 3 goles: más de 2.5
    assert SW.bets_of(_r("atras", "posesion", 0, 0)) == []                  # solo uno atrás: no es la señal
    no_total = {**_r("atras", "atras", 0, 0), "mkt_over25": None}
    assert [b[0] for b in SW.bets_of(no_total)] == ["atras_empate"]         # sin mercado de goles, solo el empate
    st = SW.evaluate([_r("atras", "atras", 0, 0)] * 10)
    text = "\n".join(SW.weekly_lines(st))
    assert "Los dos atrás, a empate: 10 partidos, empataron 100 de cada 100 y las casas decían 25" in text
    assert "Los dos atrás, a menos de 2.5: 10 partidos, hubo menos de 2.5 goles 100 de cada 100 y las casas decían 55" in text
    assert "(en 2023-26 salió 49.7 y decían 52.5; al momio promedio perdía 11 de cada 100 apostados)" in text


def test_the_verdict_needs_enough_matches_and_money_beyond_luck():
    few = SW.evaluate([_r("presion", "contragolpe", 0, 1)] * 20)
    assert few["signals"]["presiona_contra"]["verdict"] == "insuficiente"
    # 120 partidos donde el local casi nunca gana (las casas decían 57): a favor, con dinero
    rows = [_r("presion", "contragolpe", 0, 1)] * 100 + [_r("presion", "contragolpe", 2, 0)] * 20
    prices = {"a vs b": [(KICK, {"home": 1.7, "draw": 3.8, "away": 5.0})]}
    st = SW.evaluate(rows, prices)
    s = st["signals"]["presiona_contra"]
    assert s["n"] == 120 and s["verdict"] == "a favor" and s["money"]["per_100"] > 0
    assert SW.changed({}, st) == ["presiona_contra"] and SW.changed(st, st) == []
    assert "Presión de local contra contragolpe" in SW.alert_text(st, ["presiona_contra"])


def test_the_weekly_block_reads_in_plain_words():
    st = SW.evaluate([_r("presion", "contragolpe", 0, 1)] * 10)
    lines = SW.weekly_lines(st)
    text = "\n".join(lines)
    assert "♟️ <b>CHOQUE DE ESTILOS (solo se mide)</b>" in text and "desde el 10-dic" in text
    assert "Presión de local contra contragolpe: 10 partidos, no ganó el local 100 de cada 100 y las casas decían 43" in text
    assert "Contragolpe de local contra posesión: todavía ninguno (en 2023-26 salió 78.9 y decían 74.4" in text
    assert "para opinar faltan 90 partidos" in text
    assert SW.weekly_lines({}) == []


def test_the_weekly_run_saves_the_watch_and_the_daily_check_watches_it(monkeypatch):
    from tests.test_program_picks import _steps
    from src.utils import output_checks as oc
    names, steps, O = _steps(monkeypatch, "run_weekly")
    assert names.index("Choque de estilos (vigilancia)") == names.index("Entre ellos (vigilancia)") + 1
    assert steps["Choque de estilos (vigilancia)"] is O.step_style_watch
    # si deja de correr, el chequeo diario avisa; antes de su primer weekly no es alarma
    assert SW.STATE_KEY in oc.WEEKLY_KEYS and oc.WEEKLY_KEYS_SINCE[SW.STATE_KEY] == SW.SINCE


def test_with_nothing_played_yet_the_watch_still_reports():
    st = SW.evaluate([])
    assert {k: v["verdict"] for k, v in st["signals"].items()} == {k: "insuficiente" for k in
                                                                   ("presiona_contra", "contra_posesion",
                                                                    "atras_empate", "atras_menos")}
    assert "para opinar faltan 100 partidos" in "\n".join(SW.weekly_lines(st))
