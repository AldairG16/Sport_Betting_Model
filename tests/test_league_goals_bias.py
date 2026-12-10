"""
Goles por liga (10-dic-26, el dueño: "corrige los goles por liga empezando por
Argentina"; src/models/side_bias.py).

Medido el 10-dic: dentro de América el modelo contra el mercado en más de 2.5
iba de −7.0 (Brasil) y −5.5 (Argentina) a −0.9 (Liga MX) con una sola
corrección de −3.3; en Europa, Eredivisie +4.4 y Allsvenskan −6.3 contra −1.6.
El promedio de la región escondía el error de cada liga: Argentina se quedaba
con el modelo bajo en goles (17 de sus 19 picks de goles al "menos").
"""

import pandas as pd
import pytest

import src.models.side_bias as SB

ARG, MLS, MEX, NED = ("soccer_argentina_primera_division", "soccer_usa_mls",
                      "soccer_mexico_ligamx", "soccer_netherlands_eredivisie")


def _row(league, over_bias=0.0, btts_bias=0.0, i=0, date="2026-12-01"):
    return {"match": f"m{league}{i}", "match_date": date, "league": league,
            "p_home": 0.50, "p_draw": 0.25, "p_away": 0.25, "pin_home": 0.50, "pin_draw": 0.25, "pin_away": 0.25,
            "p_over25": 0.50 + over_bias, "mkt_over25": 0.50, "p_btts": 0.50 + btts_bias, "mkt_btts": 0.50}


def _rows(league, n, **kw):
    return [_row(league, i=i, **kw) for i in range(n)]


def test_a_league_with_its_own_goals_bias_separates_from_its_region():
    rows = _rows(MLS, 60, over_bias=-0.01) + _rows(ARG, 60, over_bias=-0.06, btts_bias=-0.04)
    prev = {"over25": -0.03, "btts": -0.03,
            "regions": {"america": {"home": 0.0, "draw": 0.0, "away": 0.0, "over25": -0.03, "btts": -0.03}}}
    st = SB.learn(pd.DataFrame(rows), prev)
    reg, arg = st["regions"]["america"], st["leagues"][ARG]
    assert arg["over25"] < reg["over25"] and arg["btts"] < reg["btts"]       # Argentina, más abajo que América
    assert st["leagues"][MLS]["over25"] > reg["over25"]                     # la MLS, más arriba
    # su región + (su media − lo de la región)·n/(n + LEAGUE_SHRINK_N), paso desde lo que se le aplicaba
    want = reg["over25"] + (-0.06 - reg["over25"]) * 60 / (60 + SB.LEAGUE_SHRINK_N)
    assert arg["over25"] == pytest.approx(max(want, -0.03 - SB.MAX_STEP), abs=1e-5)
    assert arg["n_over25"] == 60 and arg["measured"]["over25"] == pytest.approx(-0.06)


def test_only_the_goals_of_a_league_change_not_its_1x2():
    st = {"home": 0.01, "draw": -0.005, "away": -0.005, "over25": -0.01, "btts": -0.02,
          "regions": {"america": {"home": -0.01, "draw": 0.0, "away": 0.01, "over25": -0.03, "btts": -0.03}},
          "leagues": {ARG: {"over25": -0.05, "n_over25": 60}}}
    b = SB.bias_for(st, ARG)
    assert (b["home"], b["away"]) == (-0.01, 0.01)                          # el 1X2, el de su región
    assert (b["over25"], b["btts"]) == (-0.05, -0.03)                       # ambos anotan sin liga: la región
    assert SB.bias_for(st, MEX)["over25"] == -0.03                          # otra liga de América: la región
    p = SB.program_probs({"league": ARG, "p_home": 0.5, "p_draw": 0.25, "p_away": 0.25,
                          "p_over25": 0.40, "p_btts": 0.40}, st)
    assert p["over25"] == pytest.approx(0.45) and p["btts"] == pytest.approx(0.43)


def test_a_league_with_few_matches_keeps_what_it_learned_or_uses_its_region():
    prev = {"over25": -0.02, "btts": -0.02, "leagues": {ARG: {"over25": -0.05, "btts": -0.04}}}
    rows = _rows(MLS, 60, over_bias=-0.02) + _rows(ARG, 5, over_bias=0.10) + _rows(MEX, 5, over_bias=0.10)
    st = SB.learn(pd.DataFrame(rows), prev)
    assert (st["leagues"][ARG]["over25"], st["leagues"][ARG]["btts"]) == (-0.05, -0.04)   # en pausa: lo conserva
    assert st["leagues"][ARG]["n_over25"] == 5
    assert MEX not in st["leagues"]                                          # nunca lo tuvo: su región
    assert SB.bias_for(st, MEX)["over25"] == st["regions"]["america"]["over25"]


def test_with_little_data_the_leagues_are_kept_too():
    prev = {"over25": -0.01, "leagues": {ARG: {"over25": -0.05}}}
    st = SB.learn(pd.DataFrame(_rows(ARG, 5)), previous=prev)
    assert st["source"] == "anterior" and st["leagues"] == {ARG: {"over25": -0.05}}


def test_leagues_learn_from_the_long_window():
    short = _rows(MLS, 40) + _rows(ARG, 5, over_bias=-0.06)
    long = short + _rows(ARG, 40, over_bias=-0.06, date="2026-10-25")
    st = SB.learn(pd.DataFrame(short), {}, league_df=pd.DataFrame(long))
    assert st["leagues"][ARG]["n_over25"] == 45 and st["leagues"][ARG]["over25"] < st["regions"]["america"]["over25"]
    assert st["regions"]["america"]["n"] == 45                               # la región, solo la ventana corta
    assert st["policy"]["league_window_days"] == SB.LEAGUE_WINDOW_DAYS > SB.WINDOW_DAYS


def test_the_weekly_reads_once_the_long_window(monkeypatch):
    now = pd.Timestamp.now(tz="UTC")
    rows = [_row(ARG, i=i, date=(now - pd.Timedelta(days=d)).isoformat()) for i, d in enumerate((1, 5, 30, 50))]
    asked, seen = [], {}
    monkeypatch.setattr(SB, "read_pairs", lambda days=SB.WINDOW_DAYS: asked.append(days) or pd.DataFrame(rows))
    monkeypatch.setattr(SB, "load_side_bias", lambda: {})
    monkeypatch.setattr(SB, "learn", lambda df, prev, league_df=None: seen.update(df=df, long=league_df) or {})
    import src.utils.model_state as MS
    monkeypatch.setattr(MS, "save_state", lambda k, v: None)
    SB.run_side_bias(verbose=False)
    assert asked == [SB.LEAGUE_WINDOW_DAYS]
    assert len(seen["df"]) == 2 and len(seen["long"]) == 4                   # lo demás, sus últimos 21 días


def test_the_cap_lets_brazil_reach_its_bias():
    assert SB.GOAL_MAX_ABS == 0.08
    prev = {"over25": -0.03, "regions": {"america": {"over25": -0.03}}, "leagues": {ARG: {"over25": -0.07}}}
    st = SB.learn(pd.DataFrame(_rows(ARG, 400, over_bias=-0.30)), prev)
    assert st["leagues"][ARG]["over25"] == pytest.approx(-SB.GOAL_MAX_ABS)  # nunca más que el tope


def test_telegram_and_the_report_see_a_league_change():
    prev = {"over25": -0.02, "btts": -0.02,
            "regions": {"america": {"home": 0.0, "draw": 0.0, "away": 0.0, "over25": -0.033, "btts": -0.03}}}
    new = {**prev, "leagues": {ARG: {"over25": -0.048, "btts": -0.04, "n_over25": 60}}, "n": 500, "source": "datos"}
    assert SB.moved(new, prev) and not SB.moved(new, dict(new))
    text = SB.format_report(new, prev)
    assert "Goles por liga" in text and "Argentina (n=60): -3.3 → -4.8 · -3.0 → -4.0 pt" in text


def test_the_audit_watches_what_is_left_in_each_league():
    from scripts.system_audit import bias_problems
    df = pd.DataFrame(_rows(NED, 40, over_bias=0.05))
    raw = {(r["scope"], r["market"]): r for r in SB.residuals(df, None)}
    assert raw[(NED, "over25")]["mean"] == pytest.approx(0.05) and (NED, "home_win") not in raw
    out = bias_problems([{**raw[(NED, "over25")], "se": 0.01}], {"updated_at": pd.Timestamp.now(tz="UTC").isoformat()})
    assert any("(Eredivisie)" in o for o in out)
    fixed = {(r["scope"], r["market"]): r for r in SB.residuals(df, {"leagues": {NED: {"over25": 0.05}}})}
    assert fixed[(NED, "over25")]["mean"] == pytest.approx(0.0, abs=1e-9)
