"""
Modelo con memoria de un año (22-dic-26)
=================================================
Lo aprobó el dueño ("Vamos por la 2"): el modelo olvidaba en meses, se movía de
más en los goles y se quedaba corto con la fuerza de las ligas en la Champions.
Medido en 102 mil partidos de 2015-26 (docs/07-modelo.md).
"""

import math
from types import SimpleNamespace

import pandas as pd
import pytest

from tests.pipeline_harness import _row, run_pipeline


# ─── la memoria ──────────────────────────────────────────────────────────────

def test_a_match_from_a_year_ago_still_weighs_about_half():
    from src.models.dc_mle_fitter import DECAY_PER_DAY, MAX_SEASONS
    assert 0.40 < math.exp(-DECAY_PER_DAY * 365) < 0.60
    assert math.exp(-DECAY_PER_DAY * 365 * MAX_SEASONS) < 0.15          # lo que se corta a los 3 años ya casi no pesa


def test_params_from_another_memory_are_refit_once_before_the_predictions(monkeypatch):
    import src.models.dc_mle_fitter as F
    saved = {"value": {"teams": {"a": {}}, "fitted_at": "2026-12-21T19:11:03"}}      # el ajuste viejo no dice su memoria
    fits = []

    def fit(verbose=True, save=True):
        fits.append(1)
        saved["value"] = {"teams": {"a": {}}, "decay": F.DECAY_PER_DAY}
        return saved["value"]
    monkeypatch.setattr(F, "_load_params_from_db", lambda: saved["value"])
    monkeypatch.setattr(F, "fit_dc_parameters", fit)
    monkeypatch.setattr(F, "_cached_params", {"viejo": True})
    assert F.refit_if_outdated(verbose=False) is True
    assert F._cached_params is None                                     # el pipeline lee lo recién guardado
    assert F.refit_if_outdated(verbose=False) is False and len(fits) == 1
    saved["value"] = {}                                                 # base ilegible: no se ajusta a ciegas
    assert F.refit_if_outdated(verbose=False) is False and len(fits) == 1


@pytest.mark.parametrize("fn,predict", [("run_morning", "Predictions"), ("run_evening", "Predictions (mañana)")])
def test_the_refit_runs_before_the_predictions(monkeypatch, fn, predict):
    from tests.test_program_picks import _steps
    names, steps, O = _steps(monkeypatch, fn)
    step = "Dixon-Coles (si cambió su memoria)"
    assert names.index(step) < names.index(predict) and steps[step] is O.step_dc_outdated


def test_the_audit_sees_params_from_another_memory():
    from scripts.system_audit import memory_problems
    from src.models.dc_mle_fitter import DECAY_PER_DAY
    assert memory_problems({"decay": DECAY_PER_DAY}) == [] == memory_problems({})
    assert "otra memoria" in memory_problems({"teams": {}})[0]


# ─── las señales del ganador ─────────────────────────────────────────────────

def test_the_winner_uses_dixon_coles_and_elo_not_the_raw_form():
    from src.models.ensemble_model import _adaptive_weights, ensemble_predict
    for agreement in (0.1, 0.6, 0.95):
        w = _adaptive_weights(agreement, True)
        assert w == (0.60, 0.40, 0.0) and sum(w) == pytest.approx(1)
    assert _adaptive_weights(0.9, False) == (0.70, 0.00, 0.30)          # sin Elo, como antes
    base = dict(dc_probs=(0.5, 0.27, 0.23), elo_home=1550, elo_away=1500)
    calm = ensemble_predict(**base, home_attack=1.35, home_defense=1.35, away_attack=1.35, away_defense=1.35)
    streak = ensemble_predict(**base, home_attack=3.0, home_defense=0.4, away_attack=0.5, away_defense=2.8)
    assert streak["home_win"] == pytest.approx(calm["home_win"])        # una racha de goles ya no mueve al ganador
    assert streak["agreement"] != calm["agreement"]                     # pero sí el acuerdo (la confianza)


# ─── los goles, cerca de los de la liga ──────────────────────────────────────

def test_the_total_moves_towards_the_league_and_keeps_the_split():
    from src.pipeline.prediction_pipeline import goal_level_factor
    high, low = goal_level_factor(2.6, 1.4, 2.7), goal_level_factor(1.0, 0.8, 2.7)
    assert 2.7 < 4.0 * high < 4.0 and 1.8 < 1.8 * low < 2.7             # ni se queda ni se pasa del promedio
    assert goal_level_factor(1.5, 1.2, 2.7) == pytest.approx(1.0, abs=0.02)
    for bad in (None, 0, -1):
        assert goal_level_factor(1.5, 1.2, bad) is None                 # sin promedio de la liga: no se toca
    assert goal_level_factor(0, 0, 2.7) is None


def _one(league="soccer_epl"):
    return pd.DataFrame([_row("lam", "mu", league, home_odds=1.60, draw_odds=4.0, away_odds=5.5,
                              over25_odds=1.70, under25_odds=2.15, btts_yes_odds=1.80, btts_no_odds=1.95,
                              pin_home_odds=1.62, pin_draw_odds=4.1, pin_away_odds=5.6)])


def _run(monkeypatch, league, goals):
    out = run_pipeline(monkeypatch, matches=_one(league), mle_lambdas=lambda h, a, n: (2.4, 1.5),
                       overrides={"_safe_league_goals": lambda df: goals})
    return out["model_sharp"][0]


def test_the_pipeline_pulls_the_goals_to_the_league_level(monkeypatch):
    plain, near = _run(monkeypatch, "soccer_epl", {}), _run(monkeypatch, "soccer_epl", {"soccer_epl": 2.5})
    assert near["lam_home"] + near["lam_away"] < plain["lam_home"] + plain["lam_away"]
    assert near["lam_home"] / near["lam_away"] == pytest.approx(plain["lam_home"] / plain["lam_away"], rel=1e-3)
    assert near["p_over25"] < plain["p_over25"]
    other = _run(monkeypatch, "soccer_epl", {"soccer_italy_serie_a": 2.5})                   # el promedio de otra liga no cuenta
    assert (other["lam_home"], other["p_over25"]) == (plain["lam_home"], plain["p_over25"])


def test_the_fixed_league_rate_is_not_added_on_top(monkeypatch):
    """La tasa fija de más de 2.5 (20%) hacía lo mismo con números viejos: con el
    nivel reciente de la liga ya no entra; sin él, sigue como antes."""
    import src.pipeline.prediction_pipeline as pp
    from src.models.poisson_markets import totals_and_btts
    for goals, moves in (({"soccer_epl": 2.8}, False), ({}, True)):
        got = []
        for rate in (0.30, 0.70):
            out = run_pipeline(monkeypatch, matches=_one(), mle_lambdas=lambda h, a, n: (1.6, 1.2),
                               overrides={"_safe_league_goals": lambda df: goals, "get_over25_rate": lambda lg: rate})
            got.append(out["model_sharp"][0]["p_over25"])
        assert (abs(got[0] - got[1]) > 0.05) is moves
    assert pp.OVER25_SHRINK > 0 and totals_and_btts(1.6, 1.2, rho=0.0)["over25"] > 0


def test_cups_and_neutral_tournaments_keep_their_goals(monkeypatch):
    import src.pipeline.prediction_pipeline as pp
    asked = []
    monkeypatch.setattr(pp, "load_league_goals", lambda lgs: asked.append(set(lgs)) or {})
    leagues = ["soccer_epl", "soccer_uefa_champs_league", "soccer_fifa_world_cup"]
    pp._safe_league_goals(pd.DataFrame({"sport_key": leagues, "league": leagues}))
    assert asked == [{"soccer_epl"}]


def test_without_the_database_the_goals_stay_as_they_are(monkeypatch):
    import src.pipeline.prediction_pipeline as pp

    def broken(_):
        raise RuntimeError("sin base")
    monkeypatch.setattr(pp, "load_league_goals", broken)
    assert pp._safe_league_goals(pd.DataFrame({"sport_key": ["soccer_epl"], "league": ["soccer_epl"]})) == {}


# ─── lo aprendido del modelo anterior ────────────────────────────────────────

def test_the_side_bias_learns_only_from_the_new_model(monkeypatch):
    import config.database as DB
    import config.settings as S
    import src.models.anchor_learner as al
    import src.models.side_bias as sb
    seen = {}

    class Conn:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, *a, **k): return None
    monkeypatch.setattr(DB, "engine", SimpleNamespace(begin=lambda: Conn()))
    monkeypatch.setattr(sb.pd, "read_sql", lambda sql, con=None, params=None, **k: seen.update(params) or pd.DataFrame())
    sb.read_pairs()
    assert seen["since"] == max(S.MODEL_SINCE, S.SIDE_BIAS_SINCE) == S.SIDE_BIAS_SINCE
    assert al.SINCE == max(S.LEARNING_SINCE, S.MODEL_SINCE) < S.SIDE_BIAS_SINCE              # el peso del ancla no se reinicia
    kept = sb.learn(pd.DataFrame({"p_home": [], "league": []}), {"home": 0.02, "draw": -0.01, "away": -0.01})
    assert (kept["home"], kept["source"]) == (0.02, "anterior")         # sin partidos nuevos conserva lo aprendido


# ─── el 🎯 no depende del modelo ─────────────────────────────────────────────

def test_the_recommended_pick_does_not_change_with_the_model():
    """El 🎯 sale de Pinnacle y del momio: otra opinión del modelo no lo quita ni lo pone."""
    from src.models import program_picks as PP
    from tests.test_program_picks import _mvs, _u
    u = _u(home_odds=1.30, draw_odds=5.6, away_odds=10.0, pin_home_odds=1.28, pin_draw_odds=6.0, pin_away_odds=11.5,
           consensus_home_odds=1.27, consensus_draw_odds=5.5, consensus_away_odds=9.8)
    got = set()
    for model, over in (((0.80, 0.13, 0.07), 0.70), ((0.60, 0.22, 0.18), 0.55), ((0.45, 0.28, 0.27), 0.40)):
        row = {**_mvs(model=model, over=over), "league": "soccer_spain_la_liga"}
        pk, why = PP.decide(row, u)
        got.add((pk["market"], why))
    assert got == {("home_win", None)}
