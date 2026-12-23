"""
El parlay (v2.6.0, 3-nov-26) con bono (v2.9.0, 6-nov-26).

La extensión de Claude revisó PlayDoit el 5-nov sin apostar: el boleto paga un
bono sobre la ganancia (3 = 5%, 4 = 7.5%, 5 = 10%, 6 = 15%), cada selección a
−500 o más largo, y el Pago Anticipado (2 goles de ventaja) vale en el parlay.
El dueño eligió (1b, 2c, 4a): favoritos de 65%+ (Pinnacle sin margen) en las
ligas con pago anticipado; el parlay del día de 4 a 6 y el de un horario (3 o
más que empiezan juntos, con alineación); reemplaza al de "la apuesta más
segura". Sin DB.
"""

from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from dashboard import parlay as X
from src.models import early_payout as EP
from src.models import parlay_alerts as PA
from src.models import program_parlays as PL
from src.models import program_picks as PP
from src.utils.log import RUN_ISSUES
from tests.fake_db import FakeEngine

NOW = pd.Timestamp("2030-01-08 15:00", tz="UTC")


def _mvs(match="napoli vs lecce", kick="2030-01-08 19:45", league="soccer_italy_serie_a", **kw):
    return {"match": match, "match_date": pd.Timestamp(kick, tz="UTC"), "league": league,
            "p_home": 0.70, "p_draw": 0.18, "p_away": 0.12, "pin_home": 0.69, "pin_draw": 0.19, "pin_away": 0.12,
            "lam_home": 2.2, "lam_away": 0.7, "p_over25": 0.62, "p_btts": None,
            "created_at": pd.Timestamp("2030-01-08 12:00", tz="UTC"), **kw}


def _up(home="napoli", away="lecce", **kw):
    # Pinnacle 1.40 / 5.0 / 8.0 → el local 68.7% sin margen, mínimo -260; el promedio de las casas paga
    # 1.39 (-256): llega. Hasta el 12-nov-26 era 1.36 (-278), que con la regla del precio ya no es 🎯
    return {"home_team_norm": home, "away_team_norm": away, "home_team": home.title(), "away_team": away.title(),
            "pin_home_odds": 1.40, "pin_draw_odds": 5.0, "pin_away_odds": 8.0,
            "home_odds": 1.42, "draw_odds": 5.2, "away_odds": 8.5,
            "consensus_home_odds": 1.39, "consensus_draw_odds": 4.8, "consensus_away_odds": 7.6,
            "over25_odds": 1.70, "under25_odds": 2.20, "consensus_over25_odds": 1.66, "consensus_under25_odds": 2.15,
            "btts_yes_odds": None, "btts_no_odds": None, **kw}


# ─── la pierna: el favorito fuerte con pago anticipado ──────────────────────

def test_a_leg_is_the_65pct_favourite_with_early_payout_at_minus_500_or_longer():
    leg = PL.strong_leg(_mvs(), SimpleNamespace(**_up()))
    assert leg["market"] == "home_win" and leg["market_prob"] == pytest.approx(0.687, abs=1e-3)
    assert leg["playdoit_odds"] == pytest.approx(1.39)
    # 12-nov-26 (el dueño, 1a): de 65 a 70, solo si el momio estimado llega al mínimo (-278 no llega a -260)
    assert PL.strong_leg(_mvs(), SimpleNamespace(**_up(consensus_home_odds=1.36))) is None
    # de 70 para arriba no se exige: Pinnacle 1.30 / 5.5 / 10 → 73 de cada 100, mínimo -329, y paga -357
    top = PL.strong_leg(_mvs(), SimpleNamespace(**_up(pin_home_odds=1.30, pin_draw_odds=5.5, pin_away_odds=10.0,
                                                      consensus_home_odds=1.28)))
    assert top["market"] == "home_win" and top["market_prob"] == pytest.approx(0.732, abs=1e-3)
    # Pinnacle 1.65 / 4.0 / 5.5: el local 58%, no es favorito fuerte
    assert PL.strong_leg(_mvs(), SimpleNamespace(**_up(pin_home_odds=1.65, pin_draw_odds=4.0, pin_away_odds=5.5))) is None
    # MLS: sin pago anticipado en la lista; Escocia tampoco (sin la etiqueta "PA")
    assert PL.strong_leg(_mvs(league="soccer_usa_mls"), SimpleNamespace(**_up())) is None
    assert PL.strong_leg(_mvs(league="soccer_spl"), SimpleNamespace(**_up())) is None
    # más corto que -500 no entra al bono del boleto
    assert PL.strong_leg(_mvs(), SimpleNamespace(**_up(consensus_home_odds=1.15))) is None
    # el favorito con 4+ titulares fuera no es pierna
    assert PL.strong_leg(_mvs(), SimpleNamespace(**_up()), weak={"home_win": "Alineación: …"}) is None
    # la Champions sí (la etiqueta "PA" salió en Bodø/Glimt–LASK)
    assert PL.strong_leg(_mvs(league="soccer_uefa_champs_league", league_factor=1.0), SimpleNamespace(**_up()))


def test_the_bonus_is_paid_on_the_profit_by_number_of_legs():
    assert [PL.bonus_for(n) for n in (1, 2, 3, 4, 5, 6, 7, 8, 9, 12)] == \
        [0, 0, 0.05, 0.075, 0.10, 0.15, 0.20, 0.25, 0.35, 0.35]
    pay = PL.payout([1.5, 1.5, 1.5, 1.5])
    assert pay["odds"] == pytest.approx(5.0625) and pay["bonus"] == 0.075
    assert pay["with_bonus"] == pytest.approx(1 + 4.0625 * 1.075)      # sobre la ganancia, no sobre el pago
    # lo que vio la extensión: 5 selecciones a +779 con 10 → bono 7.79
    assert (PL.payout([8.79 ** 0.2] * 5)["with_bonus"] - 8.79) * 10 == pytest.approx(7.79, abs=0.01)


def _leg(match, kick, p=0.70, odds=1.40, league="soccer_italy_serie_a"):
    return {"match": match, "match_date": pd.Timestamp(kick, tz="UTC").to_pydatetime(), "league": league,
            "market": "home_win", "label": "Gana X", "family": "Ganador", "market_prob": p, "model_prob": p,
            "safety": p, "playdoit_odds": odds, "lineup": None, "pa": True}


# ─── el corrido: ningún 🎯 fuera (v2.34.0, 23-dic-26) ───────────────────────
# El dueño: "veo múltiples picks ganados pero el parlay sigue sin mostrar nada": del 1 al 22-dic, 21 de 46 🎯
# no iban en ninguno y ganaron 17. Eligió "la de ningún recomendado fuera y el segundo de 9".
# 2030-01-05 es sábado y 2030-01-06 domingo; México es UTC-6

SAT, SUN, MON, TUE = "2030-01-05", "2030-01-06", "2030-01-07", "2030-01-08"


def _names(p):
    return [x["match"] for x in sorted(p["legs"], key=lambda x: x["match_date"])]


def test_two_on_tuesday_and_one_on_wednesday_already_make_a_parlay():
    # 2-dic-26: Real Madrid, Liverpool y Barcelona ganaron y no iban en ningún parlay (no eran 4 el mismo día)
    legs = [_leg("a vs b", f"{TUE} 20:00"), _leg("c vs d", f"{TUE} 17:45"), _leg("e vs f", "2030-01-09 20:00")]
    (p,) = PL.group_parlays(legs)
    assert (p["kind"], p["seq"]) == ("corrido", 1) and _names(p) == ["c vs d", "a vs b", "e vs f"]
    assert p["slot"] == pd.Timestamp(f"{TUE} 17:45", tz="UTC")                       # se fija con su primer partido
    assert {x["day"] for x in p["legs"]} == {pd.Timestamp(TUE).date()} and {x["rank"] for x in p["legs"]} == {1, 2, 3}
    # con menos de 3 en 3 días no hay parlay (sin bono): 73 h después ya no se juntan
    assert PL.group_parlays(legs[:2]) == []
    assert PL.group_parlays(legs[:2] + [_leg("e vs f", "2030-01-11 18:46")]) == []
    assert len(PL.group_parlays(legs[:2] + [_leg("e vs f", "2030-01-11 17:45")])) == 1


def test_three_to_five_go_together_and_six_or_more_in_threes_by_hour():
    legs = [_leg(f"m{i} vs r{i}", f"{TUE} {14 + i}:00", p=0.66 + i / 100) for i in range(9)]
    sizes = lambda n: [len(p["legs"]) for p in PL.group_parlays(legs[:n])]
    assert [sizes(n) for n in range(2, 10)] == [[], [3], [4], [5], [3, 3], [3, 4], [3, 5], [3, 3, 3]]
    out = PL.group_parlays(legs[:8])
    assert _names(out[0]) == ["m0 vs r0", "m1 vs r1", "m2 vs r2"] and [p["seq"] for p in out] == [1, 2]
    assert len({x["match"] for p in out for x in p["legs"]}) == 8                     # cada partido en uno solo


def test_every_league_with_a_target_enters_any_day():
    # hasta v2.33.1, entre semana solo las de pago anticipado
    fri = [_leg(f"f{i} vs g{i}", f"2030-01-04 {13 + i}:00") for i in range(2)]
    wide = {**_leg("h vs i", "2030-01-04 18:00", p=0.80, league="soccer_sweden_allsvenskan"), "pa": False}
    (p,) = PL.group_parlays(fri + [wide])
    assert "h vs i" in _names(p)


def test_a_dawn_match_enters_but_never_opens_a_parlay():
    dawn = _leg("j vs k", f"{TUE} 10:30")                                             # 4:30 de México
    legs = [_leg(f"m{i} vs r{i}", f"{TUE} {14 + i}:00") for i in range(3)]
    (p,) = PL.group_parlays([dawn] + legs)
    assert "j vs k" not in _names(p)                                                  # el boleto sería de madrugada
    (p,) = PL.group_parlays([_leg("n vs o", f"{MON} 20:00"), dawn] + legs[:2])
    assert _names(p) == ["n vs o", "j vs k", "m0 vs r0", "m1 vs r1"]
    assert PL.ladder_hour_ok(pd.Timestamp(f"{SAT} 11:00", tz="UTC"))                  # 5:00 sí


def test_a_late_match_in_mexico_counts_on_its_mexican_day():
    legs = [_leg(f"m{i} vs r{i}", "2030-01-09 03:00") for i in range(3)]              # 21:00 del martes en México
    (p,) = PL.group_parlays(legs)
    assert p["legs"][0]["day"] == pd.Timestamp(TUE).date()
    assert not PL.is_weekend(pd.Timestamp(f"{SAT} 05:00", tz="UTC"))                  # 23:00 del viernes en México
    assert PL.weekend_of(pd.Timestamp(f"{MON} 05:00", tz="UTC")) == pd.Timestamp(SAT).date()   # 23:00 del domingo


def test_a_match_in_a_fixed_parlay_does_not_enter_another():
    legs = [_leg(f"m{i} vs r{i}", f"{TUE} {14 + i}:00") for i in range(8)]
    out = PL.group_parlays(legs, {f"m{i} vs r{i}" for i in range(3)}, fixed_seq={pd.Timestamp(TUE).date(): 1})
    assert [(p["seq"], len(p["legs"])) for p in out] == [(2, 5)]                      # sigue la numeración del día
    assert not {f"m{i} vs r{i}" for i in range(3)} & set(_names(out[0]))


# ─── los dos de 9 del fin de semana ─────────────────────────────────────────

def _weekend_legs():
    """10 piernas de sábado y domingo (de 7:00 a 11:00 de México): la más fuerte es la última."""
    legs = [_leg(f"s{i} vs t{i}", f"{SAT} {13 + i}:00", p=0.66 + i / 100) for i in range(5)] + \
           [_leg(f"u{i} vs v{i}", f"{SUN} {13 + i}:00", p=0.71 + i / 100) for i in range(5)]
    legs[1] = {**legs[1], "league": "soccer_sweden_allsvenskan", "pa": False, "market_prob": 0.72}
    return legs


def _weak_legs():
    """3 piernas más débiles (65), el sábado en la noche y el domingo en la noche."""
    return [_leg("w0 vs x0", f"{SAT} 20:00", p=0.65), _leg("w1 vs x1", f"{SUN} 20:00", p=0.65),
            _leg("w2 vs x2", f"{SUN} 21:00", p=0.65)]


def test_the_weekend_has_two_nines_that_share_the_eight_strongest():
    legs = _weekend_legs() + _weak_legs()
    out = PL.group_parlays(legs)
    assert [(p["kind"], p["seq"], len(p["legs"])) for p in out] == [("corrido", 1, 3), ("finde9", 1, 9), ("finde9", 2, 9)]
    one, two = {x["match"] for x in out[1]["legs"]}, {x["match"] for x in out[2]["legs"]}
    ranked = [x["match"] for x in PL._ranked(legs)]
    assert one == set(ranked[:9]) and two == set(ranked[:8]) | {ranked[9]}            # los 8 más fuertes y el décimo
    assert set(_names(out[0])) == {"w0 vs x0", "w1 vs x1", "w2 vs x2"}                # los demás, en su corrido
    # 9: uno solo; 8: ninguno de 9, de 3 en orden de hora
    assert [(p["kind"], len(p["legs"])) for p in PL.group_parlays(_weekend_legs()[1:])] == [("finde9", 9)]
    assert [(p["kind"], len(p["legs"])) for p in PL.group_parlays(_weekend_legs()[2:])] == [("corrido", 3), ("corrido", 5)]


def test_with_one_nine_fixed_the_other_takes_its_eight_left_and_the_strongest_free():
    legs = _weekend_legs()
    sat = pd.Timestamp(SAT).date()
    nine = {x["match"] for x in PL._ranked(legs)[:9]}
    left = [x for x in legs if x["match"] != "s1 vs t1"]                              # su primer partido ya empezó
    out = PL.group_parlays(left, nine, fixed_big={sat: {1: nine}})
    (two,) = [p for p in out if p["kind"] == "finde9"]
    assert two["seq"] == 2 and {x["match"] for x in two["legs"]} == (nine - {"s1 vs t1"}) | {"s0 vs t0"}
    # si el que quedó fijo fue el segundo, falta el primero
    (one,) = [p for p in PL.group_parlays(left, nine, fixed_big={sat: {2: nine}}) if p["kind"] == "finde9"]
    assert one["seq"] == 1
    # ya empezaron 2 de los 9: no hay segundo, y el que sobra no se queda en ninguno de 9
    assert PL.group_parlays([x for x in left if x["match"] != "s2 vs t2"], nine, fixed_big={sat: {1: nine}}) == []
    # los dos fijos: no hay un tercero, y sus partidos no entran al corrido
    more = [_leg(f"n{i} vs o{i}", f"{SUN} 14:{10 + i}", p=0.80) for i in range(9)]
    out = PL.group_parlays(left + more, nine | {"s0 vs t0"}, fixed_big={sat: {1: nine, 2: nine}})
    assert {p["kind"] for p in out} == {"corrido"} and not nine & {x["match"] for p in out for x in p["legs"]}


def test_a_nine_never_opens_at_dawn():
    legs = _weekend_legs()
    legs[4] = {**legs[4], "match_date": pd.Timestamp(f"{SAT} 09:00", tz="UTC").to_pydatetime()}   # 3:00 de México
    (nine,) = PL.group_parlays(legs)                                                  # quedan 9 sin él
    assert nine["kind"] == "finde9" and "s4 vs t4" not in _names(nine)
    legs[4] = {**legs[4], "match_date": pd.Timestamp(f"{SUN} 09:00", tz="UTC").to_pydatetime()}   # no es el primero
    assert all("s4 vs t4" in _names(p) for p in PL.group_parlays(legs)) and len(PL.group_parlays(legs)) == 2


def test_the_daily_check_finds_a_match_in_two_bonus_parlays():
    # v2.21.0 (30-nov-26): desde SHARED_SINCE cada partido va en un solo parlay con bono
    leg = lambda m, kind, seq=1, day="2026-12-05": {"day": pd.Timestamp(day), "slot": f"{day} 13:00", "kind": kind,
                                                     "seq": seq, "match": m, "match_date": pd.Timestamp(f"{day} 15:00", tz="UTC")}
    rows = [leg("west ham vs preston", "finde3"), leg("west ham vs preston", "finde9"),
            leg("roma vs monza", "finde3"), leg("inter vs genoa", "finde3", 2),
            leg("bayern vs hsv", "finde3", day="2026-11-28"), leg("bayern vs hsv", "finde9", day="2026-11-28")]
    assert PL.shared_legs(rows) == ["west ham vs preston en 2 parlays (finde3, finde9)"]   # el 28-nov era la regla de antes
    assert PL.shared_legs(rows[2:4]) == []
    # v2.34.0: los dos de 9 del mismo fin de semana comparten; tres parlays, o con otro tipo, no
    nines = [leg("arsenal vs leeds", "finde9", day="2026-12-26"), leg("arsenal vs leeds", "finde9", 2, day="2026-12-26")]
    assert PL.shared_legs(nines) == []
    assert len(PL.shared_legs(nines + [leg("arsenal vs leeds", "corrido", day="2026-12-26")])) == 1


def test_the_daily_check_finds_targets_left_out_that_could_go_together():
    star = lambda m, t, **k: {"match": m, "match_date": pd.Timestamp(t, tz="UTC"), "changed_at": None, **k}
    stars = [star("a vs b", f"{TUE} 17:45"), star("c vs d", f"{TUE} 20:00"), star("e vs f", "2030-01-09 20:00")]
    assert PL.left_out(stars, []) == ["08-01: a vs b, c vs d, e vs f"]
    assert PL.left_out(stars, stars[:1]) == []                                        # quedan 2: no alcanzan
    assert PL.left_out(stars[:2] + [star("e vs f", "2030-01-11 12:00")], []) == []    # a 66 h: quizá no se conocía
    # el tercero se volvió 🎯 cuando el parlay del primero ya se había cerrado (17:15, 30 min antes)
    late = lambda t: stars[:2] + [{**stars[2], "changed_at": pd.Timestamp(t, tz="UTC")}]
    assert PL.left_out(late("2030-01-09 19:00"), []) == PL.left_out(late(f"{TUE} 17:31"), []) == []
    assert len(PL.left_out(late(f"{TUE} 17:01"), [])) == 1
    # el primero de madrugada no abre parlay
    assert PL.left_out([star("a vs b", f"{TUE} 10:00")] + stars[1:], []) == []


def test_the_check_reads_the_targets_and_warns(monkeypatch):
    import inspect
    from src.utils import output_checks as OC
    src = inspect.getsource(OC.run_output_checks)
    assert "PL.left_out(stars, legs)" in src and "fuera de los parlays que sí se podían juntar" in src


def test_ladder_names_sizes_and_the_bonus_of_nine():
    t = pd.Timestamp("2030-01-05 08:00", tz="UTC").tz_convert(ZoneInfo("America/Mexico_City"))
    assert PL.parlay_name("finde3", 2, t) == "Parlay de 3 del fin de semana #2"
    assert PL.parlay_name("finde9", 1, t) == "Parlay de 9 del fin de semana"
    assert PL.parlay_name("dia", 1, t) == "Parlay del día" and PL.parlay_name("horario", 1, t) == "Parlay de las 02:00"
    assert [PL.min_legs(k) for k in ("dia", "horario", "finde3", "finde6", "finde9")] == [4, 3, 3, 6, 9]
    assert PL.payout([1.4] * 9)["bonus"] == 0.35
    # v2.34.0: el corrido dice cuántos partidos y sus días; el otro de 9 es el segundo
    assert PL.parlay_name("finde9", 2, t) == "Segundo parlay de 9 del fin de semana"
    assert PL.parlay_name("corrido", 1, t, 3, t + pd.Timedelta(hours=20)) == "Parlay de 3 del sábado 5"
    assert PL.parlay_name("corrido", 2, t, 4, t + pd.Timedelta(days=2)) == "Parlay de 4 del sábado 5 al lunes 7 #2"
    assert PL.min_legs("corrido") == 3 and PL.STORED_DAYS * 24 > PL.FLOW_HOURS


def _ladder_reads(stored=None):
    names = [(f"h{i}", f"a{i}") for i in range(6)]
    mvs = pd.DataFrame([_mvs(f"{h} vs {a}", kick=f"{SAT} {14 + i}:00") for i, (h, a) in enumerate(names)])
    up = pd.DataFrame([_up(h, a) for h, a in names])
    return {"FROM model_vs_sharp": mvs, "FROM upcoming_matches": up,
            "FROM program_parlays": stored if stored is not None else
            pd.DataFrame(columns=["slot", "day", "match", "rule", "kind", "seq"]),
            "playdoit_prices": pd.DataFrame(), "FROM matches": pd.DataFrame(), "FROM lineups": pd.DataFrame()}


def test_the_snapshot_saves_the_weekend_parlays_and_a_fixed_match_is_not_reused(monkeypatch):
    monkeypatch.setattr(PL.pd.Timestamp, "now", classmethod(lambda cls, tz=None: pd.Timestamp(f"{SAT} 12:00", tz="UTC")))
    eng = FakeEngine()
    reads = _ladder_reads()
    monkeypatch.setattr(PL.pd, "read_sql", lambda sql, con=None, params=None, **kw: next(
        df for k, df in reads.items() if k in str(sql)))
    assert PL.snapshot_parlays(engine=eng) == 6                            # 6 piernas: dos de 3 (no alcanza el de 9)
    (_, params), = eng.statements("INSERT INTO program_parlays")
    assert {params[f"kind{k}"] for k in range(6)} == {"corrido"} and params["day0"] == pd.Timestamp(SAT).date()
    # uno ya quedó fijo con h0 (su primer partido empezó): h0 no entra a otro y el que queda es el #2
    eng = FakeEngine()
    stored = pd.DataFrame([{"slot": pd.Timestamp(f"{SAT} 11:58", tz="UTC"), "day": pd.Timestamp(SAT),
                            "match": "h0 vs a0", "rule": "bono", "kind": "corrido", "seq": 1}])
    reads = _ladder_reads(stored)
    monkeypatch.setattr(PL.pd, "read_sql", lambda sql, con=None, params=None, **kw: next(
        df for k, df in reads.items() if k in str(sql)))
    assert PL.snapshot_parlays(engine=eng) == 5
    (_, params), = eng.statements("INSERT INTO program_parlays")
    assert {params[f"match{k}"] for k in range(5)} == {f"h{i} vs a{i}" for i in range(1, 6)}
    assert {params[f"seq{k}"] for k in range(5)} == {2}


def test_on_sunday_the_snapshot_still_knows_saturdays_fixed_parlays(monkeypatch):
    # 8-dic-26: el de 9 quedó fijo el sábado 12:30 y el domingo a las 12:45 se
    # leía solo 1 día de parlays guardados: el de 9 ya no estaba, Ajax y
    # Besiktas (sus partidos del domingo) entraron también a uno de 3, y el de
    # 3 del sábado se olvidaba igual (su número se repetía).
    import re
    now = pd.Timestamp(f"{SUN} 13:00", tz="UTC")
    monkeypatch.setattr(PL.pd.Timestamp, "now", classmethod(lambda cls, tz=None: now))
    names = [(f"h{i}", f"a{i}") for i in range(5)]
    mvs = pd.DataFrame([_mvs(f"{h} vs {a}", kick=f"{SUN} {13 + i}:30") for i, (h, a) in enumerate(names)])
    nine = pd.Timestamp(f"{SAT} 12:30", tz="UTC")                          # 24.5 h antes
    three = pd.Timestamp(f"{SAT} 12:45", tz="UTC")                         # 24.25 h antes
    row = lambda slot, m, kind, seq=1: {"slot": slot, "day": pd.Timestamp(SAT), "match": m, "rule": "bono",
                                        "kind": kind, "seq": seq}
    stored = pd.DataFrame([row(nine, "h0 vs a0", "finde9"), row(nine, "h1 vs a1", "finde9")]
                          + [row(nine, f"s{i} vs t{i}", "finde9") for i in range(7)]
                          + [row(three, f"u{i} vs v{i}", "corrido") for i in range(3)])
    reads = {"FROM model_vs_sharp": mvs, "FROM upcoming_matches": pd.DataFrame([_up(h, a) for h, a in names]),
             "FROM program_parlays": stored, "playdoit_prices": pd.DataFrame(), "FROM matches": pd.DataFrame(),
             "FROM lineups": pd.DataFrame()}

    def read(sql, con=None, params=None, **kw):                            # la base: solo la ventana que se pide
        df = next(df for k, df in reads.items() if k in str(sql))
        if "FROM program_parlays" in str(sql):
            days = (params or {}).get("d") or int(re.search(r"INTERVAL '(\d+) day", str(sql)).group(1))
            df = df[df["slot"] >= now - pd.Timedelta(days=days)]
        return df
    monkeypatch.setattr(PL.pd, "read_sql", read)
    eng = FakeEngine()
    assert PL.snapshot_parlays(engine=eng) == 3
    (_, params), = eng.statements("INSERT INTO program_parlays")
    assert {params[f"match{k}"] for k in range(3)} == {"h2 vs a2", "h3 vs a3", "h4 vs a4"}   # h0 y h1 van en el de 9
    assert {params[f"kind{k}"] for k in range(3)} == {"corrido"}
    assert {params[f"seq{k}"] for k in range(3)} == {1}                    # el #1 del domingo: el fijo es del sábado


def test_the_ladder_announcement_and_the_daily_check():
    from src.utils import output_checks as OC
    slot = pd.Timestamp(f"{SAT} 15:00", tz="UTC")
    rows = [_alert(i + 1, f"m{i} vs r{i}", kind="finde9", slot=slot, kick=slot + pd.Timedelta(hours=i))
            for i in range(9)]
    t = PA.alert_text(rows, MX)
    assert "Parlay de 9 del fin de semana" in t and "9 partidos" in t and "9 +35%" in t and "comparten 8 partidos" in t
    assert PA.needs(rows) == rows[:1]                                       # alineación: la del primer horario
    good = [{**r, "match_date": r["match_date"]} for r in rows]
    assert OC.bono_parlay_problems(good) == []
    assert any("8 piernas" in x for x in OC.bono_parlay_problems(good[:8]))
    monday = [{**good[0], "match_date": pd.Timestamp("2030-01-07 15:00", tz="UTC")}] + good[1:]
    assert any("fuera del fin de semana" in x for x in OC.bono_parlay_problems(monday))
    wide = [{**good[0], "league": "soccer_sweden_allsvenskan", "market_prob": 0.72}] + good[1:]
    assert OC.bono_parlay_problems(wide) == []                              # 70+ de una liga nueva: sí
    assert OC.bono_parlay_problems([{**wide[0], "market_prob": 0.67}] + good[1:])   # 67 de una liga nueva: no


def test_a_parlay_of_several_days_says_the_day_of_each_match():
    slot = pd.Timestamp(f"{SAT} 15:00", tz="UTC")
    rows = [_alert(i + 1, f"m{i} vs r{i}", kind="corrido", slot=slot, kick=slot + pd.Timedelta(days=i)) for i in range(3)]
    t = PA.alert_text(rows, MX)
    assert "🧩 <b>Parlay de 3 del sábado 5 al lunes 7</b> · 3 partidos" in t and "apuéstalo antes de las 08:55" in t
    assert "<b>sáb 5 09:00</b>" in t and "<b>lun 7 09:00</b>" in t and "se apuesta completo antes del primero" in t
    assert PA.needs(rows) == rows[:1]
    same = PA.alert_text([{**x, "match_date": slot + pd.Timedelta(hours=i)} for i, x in enumerate(rows)], MX)
    assert "Parlay de 3 del sábado 5</b>" in same and "<b>09:00</b>" in same and "varios días" not in same


def test_the_daily_check_knows_the_new_parlay():
    from src.utils import output_checks as OC
    slot = pd.Timestamp(f"{TUE} 18:00", tz="UTC")
    rows = [{**_alert(i + 1, f"m{i} vs r{i}", kind="corrido", slot=slot, kick=slot + pd.Timedelta(days=i)),
             "league": "soccer_sweden_allsvenskan", "market_prob": 0.72} for i in range(3)]
    assert OC.bono_parlay_problems(rows) == []                              # de 70+ de una liga nueva, entre semana
    assert any("2 piernas" in x for x in OC.bono_parlay_problems(rows[:2]))
    assert any("6 piernas" in x for x in OC.bono_parlay_problems(rows + [{**x, "match": x["match"] + "b"} for x in rows]))
    far = [{**rows[2], "match_date": slot + pd.Timedelta(hours=73)}]
    assert any("72 h" in x for x in OC.bono_parlay_problems(rows[:2] + far))
    dawn = [{**rows[0], "slot": pd.Timestamp(f"{TUE} 09:00", tz="UTC"),
             "match_date": pd.Timestamp(f"{TUE} {9 + i}:00", tz="UTC"), "match": f"z{i} vs y{i}"} for i in range(3)]
    assert any("madrugada" in x for x in OC.bono_parlay_problems(dawn))


def test_the_board_counts_the_ladder_apart():
    rows = [_row(i, result="win", kind="finde3", slot=f"{SAT} 15:00", kick=f"{SAT} 15:00", match=f"q{i} vs w{i}")
            for i in range(1, 4)]
    b = _board(rows)
    assert b["parlays"][0]["kind"] == "finde3" and b["record"]["finde"]["n"] == 1
    assert b["record"]["finde"]["units"] == pytest.approx((1.5 ** 3 - 1) * 1.05, abs=0.01)
    assert b["record"]["antes"]["n"] == 1 and b["record"]["corrido"]["n"] == b["record"]["finde9"]["n"] == 0
    new = _board([{**x, "kind": "corrido"} for x in rows])                  # v2.34.0: lo nuevo, aparte de lo de antes
    assert new["record"]["corrido"]["n"] == 1 and new["record"]["antes"]["n"] == 0


def test_the_table_moves_once_to_the_bonus_parlays_and_keeps_the_old_rule():
    from tests.fake_db import FakeResult
    old = FakeEngine(lambda sql, p: FakeResult())                   # sin columnas: las dos migraciones
    with old.begin() as conn:
        PL._ensure(conn)
    sqls = [s for s, _ in old.executed]
    assert any("ADD COLUMN IF NOT EXISTS slot" in s for s in sqls)
    assert any("SET rule = 'seguro'" in s for s in sqls)            # lo guardado: la regla anterior
    assert any("DROP CONSTRAINT IF EXISTS program_parlays_slot_rank_key" in s for s in sqls)
    assert any("UNIQUE (slot, rule, kind, seq, rank)" in s and "ADD CONSTRAINT" in s for s in sqls)
    new = FakeEngine(lambda sql, p: FakeResult(rows=[("slot",), ("rule",)]) if "information_schema" in sql
                     else FakeResult())
    with new.begin() as conn:
        PL._ensure(conn)
    assert not any("ALTER TABLE" in s for s, _ in new.executed)     # ya migrada: nada


def _four():
    names = [("napoli", "lecce"), ("roma", "como"), ("inter", "genoa"), ("milan", "torino")]
    mvs = pd.DataFrame([_mvs(f"{h} vs {a}", kick=f"2030-01-08 {17 + i}:45") for i, (h, a) in enumerate(names)])
    up = pd.DataFrame([_up(h, a) for h, a in names])
    return mvs, up


def _reads(stored=None):
    mvs, up = _four()
    return {"FROM model_vs_sharp": mvs, "FROM upcoming_matches": up,
            "FROM program_parlays": stored if stored is not None else
            pd.DataFrame(columns=["slot", "day", "match", "rule", "kind", "seq"]),
            "playdoit_prices": pd.DataFrame(), "FROM matches": pd.DataFrame(), "FROM lineups": pd.DataFrame()}


def _patch(monkeypatch, reads):
    monkeypatch.setattr(PL.pd, "read_sql", lambda sql, con=None, params=None, **kw: next(
        df for k, df in reads.items() if k in str(sql)))
    monkeypatch.setattr(PL.pd.Timestamp, "now", classmethod(lambda cls, tz=None: NOW))


def test_the_snapshot_saves_the_day_parlay_until_its_first_leg_starts(monkeypatch):
    eng = FakeEngine()
    _patch(monkeypatch, _reads())
    assert PL.snapshot_parlays(engine=eng) == 4
    (sql, params), = eng.statements("DELETE FROM program_parlays")
    assert "result IS NULL" in sql and "slot > :lock" in sql         # un borrador, nunca algo fijo ni liquidado
    (sql, params), = eng.statements("INSERT INTO program_parlays")
    assert "ON CONFLICT (slot, rule, kind, seq, rank)" in sql
    assert params["rule0"] == "bono" and params["kind0"] == "corrido" and params["seq0"] == 1 and params["pa0"] is True
    assert params["slot0"] == pd.Timestamp("2030-01-08 17:45", tz="UTC")
    assert params["market0"] == "home_win" and params["label0"] == "Gana Napoli"


def test_a_fixed_day_parlay_keeps_its_matches(monkeypatch):
    eng = FakeEngine()
    stored = pd.DataFrame([{"slot": pd.Timestamp("2030-01-08 15:04", tz="UTC"), "day": pd.Timestamp("2030-01-08"),
                            "match": "napoli vs lecce", "rule": "bono", "kind": "dia", "seq": 1}])
    _patch(monkeypatch, _reads(stored))
    assert PL.snapshot_parlays(engine=eng) == 3                      # quedan 3: hacen el suyo, sin el fijo
    (_, params), = eng.statements("INSERT INTO program_parlays")
    assert "napoli vs lecce" not in {params[f"match{k}"] for k in range(3)}
    (sql, _), = eng.statements("DELETE FROM program_parlays")
    assert "slot > :lock" in sql                                     # el fijo no se borra


def test_a_failed_parlay_snapshot_is_an_error_that_reaches_telegram(monkeypatch):
    RUN_ISSUES.reset()

    def boom(*a, **k):
        raise RuntimeError("neon caído")
    monkeypatch.setattr(PL.pd, "read_sql", boom)
    assert PL.snapshot_parlays(engine=FakeEngine()) == 0
    assert any("Parlays no guardados" in e for e in RUN_ISSUES.errors())
    RUN_ISSUES.reset()


def _settle(monkeypatch, score, idx, kick="2030-01-08 19:45", market="home_win"):
    import src.models.save_bets as sb
    eng = FakeEngine()
    kick = pd.Timestamp(kick, tz="UTC")
    pending = pd.DataFrame([{"id": 7, "match": "napoli vs lecce", "match_date": kick, "market": market,
                             "league": "soccer_italy_serie_a", "playdoit_odds": 1.5}])
    matches = pd.DataFrame([{"home_team_l": "napoli", "away_team_l": "lecce", "date": kick.tz_convert(None),
                             "home_goals": score[0], "away_goals": score[1], "home_corners": None, "away_corners": None,
                             "home_yellow": None, "away_yellow": None, "home_goals_ht": None, "away_goals_ht": None,
                             "home_goals_h2": None, "away_goals_h2": None, "home_shots_target": None,
                             "away_shots_target": None}])
    monkeypatch.setattr(PL.pd, "read_sql", lambda *a, **k: pending)
    monkeypatch.setattr(sb, "_preload_matches", lambda dates: matches)
    monkeypatch.setattr(sb, "normalize_team", lambda t: t)
    monkeypatch.setattr(EP, "load_leads", lambda *a, **k: idx)
    out = PL.resolve_parlays(engine=eng)
    stmts = eng.statements("UPDATE program_parlays SET result = :result")
    return out, (stmts[0][1] if stmts else [])


def test_a_leg_that_went_two_goals_up_is_paid_early(monkeypatch):
    kick = pd.Timestamp("2030-01-08 19:45", tz="UTC")
    idx = {"napoli vs lecce": [(kick, 2, 0)]}                        # iba 2-0 y acabó 2-2
    out, plan = _settle(monkeypatch, (2, 2), idx)
    assert out["resolved"] == 1 and plan[0]["result"] == "win" and plan[0]["pa_paid"] is True
    assert plan[0]["profit"] == pytest.approx(0.5)
    _, plan = _settle(monkeypatch, (2, 2), {"napoli vs lecce": [(kick, 1, 0)]})     # solo 1 arriba: perdida
    assert plan[0]["result"] == "loss" and plan[0]["pa_paid"] is False
    _, plan = _settle(monkeypatch, (2, 0), {})                                     # ganada: nada que esperar
    assert plan[0]["result"] == "win" and plan[0]["pa_paid"] is False


def test_a_lost_leg_waits_for_espn_before_settling_without_early_payout(monkeypatch):
    soon = (pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=5)).strftime("%Y-%m-%d %H:%M")
    out, plan = _settle(monkeypatch, (0, 1), {}, kick=soon)
    assert out["resolved"] == 0 and plan == []                      # sigue pendiente: falta la ventaja de ESPN
    old = (pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=2)).strftime("%Y-%m-%d %H:%M")
    _, plan = _settle(monkeypatch, (0, 1), {}, kick=old)
    assert plan[0]["result"] == "loss" and plan[0]["pa_paid"] is False      # pasadas 30 h: perdida


def test_the_closing_saves_the_parlay_right_after_the_picks(monkeypatch):
    from scripts import orchestrator as O
    called = []
    monkeypatch.setattr(O, "_void_rescheduled", lambda: called.append("void"))     # v2.9.1: antes, el horario viejo
    monkeypatch.setattr(PP, "snapshot_picks", lambda: called.append("picks"))
    monkeypatch.setattr(PL, "snapshot_parlays", lambda: called.append("parlay"))
    O.step_program_picks()
    assert called == ["void", "picks", "parlay"]


def test_the_closing_warns_after_redoing_the_parlay_with_the_lineups(monkeypatch):
    from tests.test_program_picks import _steps
    names, steps, O = _steps(monkeypatch, "run_closing")
    # v2.11.0: el parlay va en los picks finales (src/models/final_alerts.py); desde el 20-nov-26, "Parlays
    # finales", y los partidos por bloques (src/models/match_blocks.py), también después de rehacer los picks
    assert names.index("Parlays finales (Telegram)") > names.index("Picks del programa")
    assert names.index("Partidos por bloques (Telegram)") > names.index("Picks del programa")
    assert names.index("Picks del programa") > names.index("Alineaciones publicadas")
    assert steps["Parlays finales (Telegram)"] is O.step_final_alerts and "Parlay listo (Telegram)" not in names
    assert steps["Partidos por bloques (Telegram)"] is O.step_match_blocks


def test_a_rescheduled_match_voids_its_parlay_leg_too():
    from src.models import rescheduled as R
    assert "program_parlays" in R.WRITTEN and "SET result = 'stale'" in R.VOID_SQL["program_parlays"]


# ─── el pago anticipado: la ventaja más grande de ESPN ─────────────────────

def _goal(team, shown):
    return {"scoringPlay": True, "team": {"id": team}, "clock": {"displayValue": shown, "value": 0}}


def test_the_biggest_lead_comes_from_espn_goals_and_must_add_up_to_the_score():
    det = [_goal("1", "10'"), _goal("1", "30'"), _goal("2", "60'"), _goal("2", "88'")]
    assert EP.max_leads(det, "1", 2, 2) == (2, 0)
    # el descuento del primer tiempo va antes del 46'
    det = [_goal("2", "46'"), _goal("1", "45'+2'"), _goal("1", "20'")]
    assert EP.max_leads(det, "1", 2, 1) == (2, 0)
    assert EP.max_leads(det, "1", 3, 1) == (None, None)             # no da el marcador: sin dato
    assert EP.max_leads([], "1", 0, 0) == (0, 0)


def test_live_scores_keep_the_biggest_lead_of_each_team():
    from src.features.live_scores import parse_live
    data = {"events": [{"id": "9", "date": "2030-01-08T19:45Z", "competitions": [{
        "status": {"type": {"state": "post", "completed": True}},
        "competitors": [{"homeAway": "home", "team": {"id": "1", "displayName": "Napoli"}, "score": "2"},
                        {"homeAway": "away", "team": {"id": "2", "displayName": "Lecce"}, "score": "2"}],
        "details": [_goal("1", "10'"), _goal("1", "30'"), _goal("2", "60'"), _goal("2", "88'")]}]}]}
    (row,) = parse_live(data)
    assert (row["home_max_lead"], row["away_max_lead"]) == (2, 0)


def test_only_the_winner_in_a_league_with_the_pa_tag_gets_it():
    assert EP.applies("soccer_epl", "home_win") and EP.applies("soccer_uefa_champs_league", "away_win")
    assert not EP.applies("soccer_epl", "draw") and not EP.applies("soccer_spl", "home_win")
    assert not EP.applies("soccer_mexico_ligamx", "home_win")       # el súper PA de México es otro mercado


# ─── la pestaña ────────────────────────────────────────────────────────────

def _row(rank, odds=1.5, result=None, kick="2030-01-08 19:45", match=None, kind="dia", seq=1, slot="2030-01-08 19:45",
         lineup=None, league="soccer_italy_serie_a", rule="bono", pa_paid=None, market="home_win"):
    return {"day": pd.Timestamp("2030-01-08").date(), "rank": rank, "match": match or f"team{rank} vs rival{rank}",
            "match_date": pd.Timestamp(kick, tz="UTC"), "league": league, "market": market,
            "label": f"Gana Team{rank}", "family": "Ganador", "model_prob": 0.72, "market_prob": 0.70,
            "safety": 0.70, "playdoit_odds": odds, "lineup": lineup, "result": result, "profit": None,
            "slot": pd.Timestamp(slot, tz="UTC"), "rule": rule, "kind": kind, "seq": seq, "pa": True,
            "pa_paid": pa_paid}


def _board(rows, live=None, now=NOW, official=None, covered=None):
    return X.parlay_board(pd.DataFrame(rows), pd.DataFrame(live or []), now=now,
                          official=pd.DataFrame(official) if official else None, covered=covered)


def test_each_parlay_shows_its_bonus_and_what_it_pays():
    b = _board([_row(i) for i in range(1, 5)] + [_row(9, rule="seguro")])
    (d,) = b["parlays"]                                              # el de la regla anterior no sale
    p = d["parlay"]
    assert d["kind"] == "dia" and p["k"] == 4 and p["bonus"] == 0.075
    assert p["odds_us"] == "+406" and p["odds_bonus_us"] == "+437"   # 5.0625 → con 7.5% sobre la ganancia
    assert p["p_market"] == pytest.approx(0.7 ** 4, abs=1e-3) and p["status"] == "pending"


def test_a_won_parlay_gets_the_bonus_and_a_void_leg_lowers_it():
    won = _board([_row(i, result="win") for i in range(1, 5)])["parlays"][0]["parlay"]
    assert won["status"] == "win" and won["profit"] == pytest.approx(4.0625 * 1.075, abs=1e-3)
    one_void = _board([_row(i, result="win") for i in range(1, 4)] + [_row(4, result="stale")])["parlays"][0]["parlay"]
    assert one_void["profit"] == pytest.approx((1.5 ** 3 - 1) * 1.05, abs=1e-3)     # 3 válidas: 5%
    lost = _board([_row(1, result="loss")] + [_row(i, result="win") for i in range(2, 5)])["parlays"][0]["parlay"]
    assert lost["status"] == "loss" and lost["profit"] == -1.0


def test_a_leg_two_goals_up_is_a_provisional_win_by_early_payout():
    live = [{"home": "team1", "away": "rival1", "kickoff": pd.Timestamp("2030-01-08 19:45", tz="UTC"),
             "home_goals": 2, "away_goals": 2, "status": "final", "clock": "FT", "home_max_lead": 2, "away_max_lead": 0}]
    d = _board([_row(i) for i in range(1, 5)], live=live, now=pd.Timestamp("2030-01-09 03:00", tz="UTC"))["parlays"][0]
    leg = next(x for x in d["legs"] if x["rank"] == 1)
    assert leg["result"] == "win" and leg["provisional"] and leg["pa_paid"]


def test_the_record_counts_only_settled_parlays_by_kind():
    rows = [_row(i, result="win") for i in range(1, 5)] + \
           [_row(i, result="loss" if i == 1 else "win", kind="horario", slot="2030-01-07 19:45",
                 kick="2030-01-07 19:45", match=f"x{i} vs y{i}") for i in range(1, 4)] + \
           [_row(i, kind="dia", seq=2, slot="2030-01-09 19:45", kick="2030-01-09 19:45", match=f"z{i} vs w{i}")
            for i in range(1, 5)]
    r = _board(rows)["record"]
    assert (r["all"]["n"], r["all"]["won"], r["all"]["lost"]) == (2, 1, 1)
    assert r["dia"]["units"] == pytest.approx(4.37, abs=0.01) and r["horario"]["units"] == -1.0


def test_parlay_endpoint_and_tab(monkeypatch):
    import dashboard.app as A
    legs = pd.DataFrame([_row(i) for i in range(1, 5)])

    def fake_q(sql, params=None, optional=False):
        s = " ".join(sql.split())
        if "FROM program_parlays" in s:
            return legs
        if "FROM live_scores" in s or "FROM matches" in s:
            return pd.DataFrame()
        raise AssertionError(s[:90])
    monkeypatch.setattr(A, "_q", fake_q)
    c = A.app.test_client()
    d = c.get("/api/board/parlay").get_json()
    assert d["ok"] and d["parlays"][0]["parlay"]["odds_bonus_us"] == "+437"
    assert d["rules"]["min_odds_us"] == "-500" and d["rules"]["strong"] == 0.65 and d["rules"]["bonus"]["6"] == 0.15
    assert d["rules"]["price_band"] == 0.70                           # la página dice que de 65 a 70 pide precio
    assert (d["rules"]["flow_min"], d["rules"]["flow_max"], d["rules"]["flow_days"], d["rules"]["big"]) == (3, 5, 3, 9)
    assert "Champions League" in " ".join(d["rules"]["leagues"]) or d["rules"]["leagues"]
    html = c.get("/").get_data(as_text=True)
    for el_id in ('data-tab="parlay"', 'id="tab-parlay"', 'id="xrule"', 'id="xnext"', 'id="xkpis"', 'id="xhist"'):
        assert el_id in html
    assert 'id="xsize"' not in html                                  # ya no hay botón de 2, 3 o 4
    from pathlib import Path
    js = (Path(A.__file__).parent / "ui_es5.js").read_text(encoding="utf-8")
    assert "/api/board/parlay" in js and "_px.parlays" in js and "odds_bonus_us" in js and "_pxK" not in js


# ─── el gemelo de otros mercados, solo para medir (25-nov-26) ─────────────
# El dueño: "podemos hacer diferentes, como un parlay de ganar y otro con los
# diferentes mercados". Eligió dejar los parlays como están y medirlo (1 y 4).

def _goals_up(home="napoli", away="lecce", **kw):
    # más de 1.5 del promedio de las casas 1.18 / 4.40 → 79 de cada 100, pero PlayDoit ≈ 1.18: más corto que -500
    # menos de 3.5 1.36 / 3.10 → 69.5 de cada 100, PlayDoit ≈ 1.36 (-278): esa es la pierna
    return _up(home, away, consensus_over15_odds=1.18, consensus_under15_odds=4.40,
               consensus_over35_odds=3.10, consensus_under35_odds=1.36, **kw)


def test_the_other_leg_is_the_safest_other_market_at_minus_500_or_longer():
    leg = PL.other_leg(_mvs(), SimpleNamespace(**_goals_up()))
    assert leg["market"] == "under_3.5" and leg["market_prob"] == pytest.approx(0.695, abs=1e-3)
    assert leg["playdoit_odds"] >= PL.MIN_LEG_ODDS                    # el más de 1.5 paga menos que -500: fuera
    # nunca el ganador ni el empate, aunque sea lo más seguro
    assert PL.other_leg(_mvs(), SimpleNamespace(**_up())) is None     # más de 2.5 a 56 de cada 100: no llega a 60
    # córners y tarjetas con lo que dan las casas, sin el modelo
    corners = PL.other_leg(_mvs(), SimpleNamespace(**_up(corners_line=8.5, corners_over_odds=1.36,
                                                         corners_under_odds=3.30)))
    assert corners["market"] == "corners_over_8.5" and corners["family"] == "Córners"
    assert corners["label"] == "Más de 8.5 córners" and corners["model"] is None
    assert corners["playdoit_odds"] == pytest.approx(1.36 * PP.TWO_WAY_AVG_RATIO)


def test_each_bonus_parlay_has_a_twin_with_the_same_matches_and_slot():
    mvs, _ = _four()
    up = pd.DataFrame([_goals_up(h, a) for h, a in [("napoli", "lecce"), ("roma", "como"),
                                                    ("inter", "genoa"), ("milan", "torino")]])
    plain = PL.build_parlays(mvs, up)
    assert [p["rule"] for p in plain] == ["bono"]                     # sin twins: como siempre
    built = PL.build_parlays(mvs, up, twins=True)
    (real,), (twin,) = [p for p in built if p["rule"] == "bono"], [p for p in built if p["rule"] == "medir"]
    assert (twin["kind"], twin["seq"], twin["slot"]) == (real["kind"], real["seq"], real["slot"])
    assert {x["match"] for x in twin["legs"]} == {x["match"] for x in real["legs"]}
    assert all(x["market"] == "under_3.5" and x["rule"] == "medir" and x["pa"] is False for x in twin["legs"])
    assert [x["rank"] for x in twin["legs"]] == [1, 2, 3, 4] and twin["legs"][0]["day"] == real["legs"][0]["day"]
    # el segundo de 9 repite 8 partidos del primero: sin gemelo
    nines = [{**real, "kind": "finde9", "seq": n} for n in (1, 2)]
    assert [t["seq"] for t in PL.twin_parlays(nines, {x["match"]: {**x, "market": "under_3.5"} for x in twin["legs"]})] == [1]


def test_a_twin_skips_matches_without_a_safe_other_market_and_needs_three():
    legs = [_leg(f"m{i} vs r{i}", f"2030-01-08 {17 + i}:45") for i in range(4)]
    (real,) = PL.group_parlays(legs)
    other = lambda m: {**_leg(m, "2030-01-08 18:45", p=0.66), "market": "under_3.5", "family": "Goles",
                       "label": "Menos de 3.5 goles", "pa": False}
    three = {m: other(m) for m in ("m0 vs r0", "m1 vs r1", "m3 vs r3")}
    (twin,) = PL.twin_parlays([real], three)
    assert len(twin["legs"]) == 3 and twin["slot"] == real["slot"]  # se fija junto con su parlay
    assert PL.twin_parlays([real], {m: three[m] for m in list(three)[:2]}) == []


def test_the_snapshot_saves_the_twin_and_telegram_never_reads_it(monkeypatch):
    eng = FakeEngine()
    reads = _reads()
    reads["FROM upcoming_matches"] = pd.DataFrame([_goals_up(h, a) for h, a in [
        ("napoli", "lecce"), ("roma", "como"), ("inter", "genoa"), ("milan", "torino")]])
    _patch(monkeypatch, reads)
    assert PL.snapshot_parlays(engine=eng) == 8                      # 4 piernas con bono + 4 del gemelo
    (_, params), = eng.statements("INSERT INTO program_parlays")
    assert sorted(params[f"rule{k}"] for k in range(8)) == ["bono"] * 4 + ["medir"] * 4
    # los avisos y los mensajes leen solo los parlays con bono
    assert "rule = :rule" in PA._SQL
    from src.models import final_alerts as FA, telegram_reports as TR
    import inspect
    assert "PL.RULE" in inspect.getsource(FA.run_final_alerts) and "rule = 'bono'" in TR.PARLAYS_SQL


def test_the_board_compares_each_twin_with_its_bonus_parlay():
    real = [_row(i, result="loss" if i == 1 else "win") for i in range(1, 5)]
    twin = [{**_row(i, result="win", market="under_3.5", rule="medir"), "label": "Menos de 3.5 goles", "pa": False}
            for i in range(1, 4)]
    b = _board(real + twin)
    assert len(b["parlays"]) == 1 and b["parlays"][0]["parlay"]["status"] == "loss"      # la pestaña: solo bono
    o = X.parlay_board(pd.DataFrame(real + twin), pd.DataFrame(), now=NOW, rule="medir")
    (d,) = o["parlays"]
    assert d["parlay"]["status"] == "win" and d["parlay"]["k"] == 3 and d["parlay"]["bonus"] == 0.05
    pair = X.paired(o["parlays"], b["parlays"])
    assert (pair["other"]["n"], pair["other"]["won"], pair["bono"]["n"], pair["bono"]["won"]) == (1, 1, 1, 0)
    assert pair["other"]["units"] == pytest.approx((1.5 ** 3 - 1) * 1.05, abs=0.01) and pair["bono"]["units"] == -1.0
    # un gemelo sin su parlay con bono liquidado no se compara
    assert X.paired(o["parlays"], [])["other"]["n"] == 0


def test_the_twin_endpoint_and_its_section(monkeypatch):
    import dashboard.app as A
    real = [_row(i, result="win") for i in range(1, 5)]
    twin = [{**_row(i, result="win", market="under_3.5", rule="medir"), "label": "Menos de 3.5 goles"}
            for i in range(1, 4)]
    seen = []

    def fake_q(sql, params=None, optional=False):
        s = " ".join(sql.split())
        if "FROM program_parlays" in s:
            seen.append(params)
            rules = set((params or {}).values())
            return pd.DataFrame([r for r in real + twin if r["rule"] in rules])
        if "FROM live_scores" in s or "FROM matches" in s:
            return pd.DataFrame()
        raise AssertionError(s[:90])
    monkeypatch.setattr(A, "_q", fake_q)
    c = A.app.test_client()
    main = c.get("/api/board/parlay").get_json()
    assert main["rule"] == "bono" and len(main["parlays"]) == 1 and "pair" not in main
    assert seen[-1] == {"a": "bono", "b": "bono"}                     # ya no lee los de la regla vieja
    d = c.get("/api/board/parlay?rule=medir").get_json()
    assert d["rule"] == "medir" and d["parlays"][0]["legs"][0]["label"] == "Menos de 3.5 goles"
    assert d["pair"]["other"]["n"] == 1 and d["pair"]["bono"]["n"] == 1 and d["other_min_prob"] == 0.60
    assert c.get("/api/board/parlay?rule=seguro").get_json()["rule"] == "bono"   # otra regla: la de siempre
    html = c.get("/").get_data(as_text=True)
    for el_id in ('id="mrule"', 'id="mkpis"', 'id="mnext"', 'id="mhist"', "solo para medir"):
        assert el_id in html
    from pathlib import Path
    js = (Path(A.__file__).parent / "ui_es5.js").read_text(encoding="utf-8")
    assert "/api/board/parlay?rule=medir" in js and "renderOther" in js and "no es para apostar" in js


def test_the_daily_check_catches_a_twin_outside_its_rule():
    from src.utils import output_checks as OC
    slot = pd.Timestamp("2030-01-08 18:00", tz="UTC")
    real = [{"slot": slot, "kind": "dia", "seq": 1, "match": f"m{i} vs r{i}", "market": "home_win",
             "league": "soccer_epl", "market_prob": 0.70, "playdoit_odds": 1.40} for i in range(4)]
    twin = [{**x, "market": "under_3.5", "market_prob": 0.66, "playdoit_odds": 1.35} for x in real[:3]]
    assert OC.other_parlay_problems(twin, real) == []
    assert any("no tiene su parlay" in x for x in OC.other_parlay_problems(twin, []))
    assert any("2 piernas" in x for x in OC.other_parlay_problems(twin[:2], real))
    assert any("home_win" in x for x in OC.other_parlay_problems([{**twin[0], "market": "home_win"}] + twin[1:], real))
    assert any("0.55" in x for x in OC.other_parlay_problems([{**twin[0], "market_prob": 0.55}] + twin[1:], real))
    assert any("1.1" in x for x in OC.other_parlay_problems([{**twin[0], "playdoit_odds": 1.10}] + twin[1:], real))
    assert any("x vs y" in x for x in OC.other_parlay_problems([{**twin[0], "match": "x vs y"}] + twin[1:], real))


# ─── el aviso de Telegram ──────────────────────────────────────────────────

MX = ZoneInfo("America/Mexico_City")
SLOT = pd.Timestamp("2030-01-08 18:00", tz="UTC")


def _alert(rank, match, lineup="confirmada", odds=1.5, kick=None, kind="horario", seq=1, slot=SLOT,
           league="soccer_italy_serie_a"):
    return {"slot": slot, "rank": rank, "kind": kind, "seq": seq, "match": match, "display": match.title(),
            "match_date": kick or slot, "league": league, "label": f"Gana {match.split(' vs ')[0].title()}",
            "market": "home_win", "model_prob": 0.72, "market_prob": 0.70, "playdoit_odds": odds, "lineup": lineup,
            "pa": True}


def test_the_announcement_shows_the_bonus_the_early_payout_and_american_odds():
    rows = [_alert(1, "napoli vs lecce", kind="dia"), _alert(2, "roma vs como", kind="dia", odds=1.4,
                                                            kick=SLOT + pd.Timedelta(hours=2), lineup=None),
            _alert(3, "inter vs genoa", kind="dia", odds=1.3), _alert(4, "milan vs torino", kind="dia", odds=1.6)]
    t = PA.alert_text(rows, MX)
    assert "Parlay del día" in t and "4 partidos" in t and "antes de las 11:55" in t
    assert "Gana Napoli · -200 · ⚡" in t and "📋" in t and "⏳" in t
    assert "Paga <b>+337</b>" in t and "con el bono de 7.5%: <b>+362</b>" in t
    assert "Se gana más o menos 1 de cada 4 veces (según Pinnacle)" in t and "4.3" not in t
    assert "Salen todas" not in t and "PA =" not in t and "⚡ = pago anticipado" in t
    assert PA.times_text(0.14) == "más o menos 1 de cada 7 veces" and PA.times_text(0.7) == "70 de cada 100 veces"
    assert "Cambió el parlay del día" in PA.alert_text(rows, MX, changed=True)
    assert "Faltan alineaciones" in PA.alert_text(rows, MX, late=True)


# ─── el chequeo diario ─────────────────────────────────────────────────────

def test_the_daily_check_catches_a_parlay_outside_the_rule_and_unbacked_early_payouts():
    from src.utils import output_checks as OC
    good = [{"slot": SLOT, "kind": "dia", "seq": 1, "match": f"m{i} vs r{i}", "market": "home_win",
             "league": "soccer_epl", "market_prob": 0.70, "playdoit_odds": 1.40} for i in range(4)]
    assert OC.bono_parlay_problems(good) == []
    bad = good[:3] + [{**good[3], "market_prob": 0.60}, {**good[0], "slot": SLOT + pd.Timedelta(hours=1),
                                                         "kind": "horario", "playdoit_odds": 1.10}]
    found = OC.bono_parlay_problems(bad)
    assert any("0.6" in x for x in found) and any("1 piernas" in x for x in found) and any("1.1" in x for x in found)
    kick = pd.Timestamp("2030-01-08 19:45", tz="UTC")
    live = [{"home": "napoli", "away": "lecce", "kickoff": kick, "status": "final", "home_max_lead": 1,
             "away_max_lead": 0}]
    paid = [{"table": "program_parlays", "id": 1, "match": "napoli vs lecce", "match_date": kick,
             "market": "home_win", "league": "soccer_italy_serie_a", "result": "win", "pa_paid": True}]
    assert len(OC.early_payout_problems(paid, live)) == 1            # solo fue 1 arriba
    live[0]["home_max_lead"] = 2
    assert OC.early_payout_problems(paid, live) == []
    # la liquidación independiente no lo cuenta como error
    m = [{"h": "napoli", "a": "lecce", "d": kick.date(), "home_goals": 2, "away_goals": 2}]
    assert OC.settlement_mismatches(paid, m) == []
    assert len(OC.settlement_mismatches([{**paid[0], "pa_paid": None}], m)) == 1
