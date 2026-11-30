"""
Auditoría del 30-nov-26 (el dueño: "corre auditoría y dime si existe algún error").

1. The Odds API tuvo Instituto vs River Plate el 29-nov a las 15:00 UTC y se jugó a las
   01:00 (0-1): el pick se rehizo a las 14:32 con el partido ya terminado (chequeo 14).
   espn_kickoffs empareja a ±6 h; el final de ESPN (live_scores) sí lo tenía.
2. Varbergs BoIS (promoción con Örgryte, 3-dic) tenía su historia como "varberg".
"""

import pandas as pd

from src.models import program_picks as PP

UTC = lambda s: pd.Timestamp(s, tz="UTC")                                     # noqa: E731
FINAL = {"home": "instituto", "away": "river plate", "kickoff": UTC("2026-11-29 01:00"), "status": "final"}
FIX = {"home": "instituto", "away": "river plate", "match_date": UTC("2026-11-29 15:00")}


def test_a_match_espn_already_played_is_frozen_even_if_the_feed_says_later():
    assert PP.played_by_espn([FINAL], [FIX]) == {"instituto vs river plate"}
    assert PP.played_by_espn([{**FINAL, "status": "live"}], [FIX]) == {"instituto vs river plate"}


def test_what_is_not_the_same_match_is_not_frozen():
    assert PP.played_by_espn([{**FINAL, "status": "postponed"}], [FIX]) == set()       # se juega otro día
    far = {**FIX, "match_date": FINAL["kickoff"] + pd.Timedelta(hours=PP.PLAYED_WINDOW_H + 1)}
    assert PP.played_by_espn([FINAL], [far]) == set()                                 # otra jornada
    back = {"home": "river plate", "away": "instituto", "match_date": UTC("2026-11-29 15:00")}
    assert PP.played_by_espn([FINAL], [back]) == set()                                # la vuelta, al revés
    before = {**FIX, "match_date": UTC("2026-11-28 23:00")}
    assert PP.played_by_espn([FINAL], [before]) == set()                              # el sistema ya lo cuenta
    assert PP.played_by_espn([FINAL], [{**FIX, "match_date": FINAL["kickoff"]}]) == set()


def test_started_early_reads_espn_finals_and_upcoming(monkeypatch):
    def fake_read_sql(sql, engine, params=None):
        s = str(sql)
        if "FROM espn_kickoffs" in s:
            return pd.DataFrame(columns=["home", "away", "kickoff", "espn_kickoff"])
        if "FROM live_scores" in s:
            assert "status IN ('live', 'final')" in s
            return pd.DataFrame([FINAL])
        if "FROM upcoming_matches" in s:
            return pd.DataFrame([FIX])
        raise AssertionError(s[:80])
    monkeypatch.setattr(pd, "read_sql", fake_read_sql)
    assert PP.started_early(object(), now=UTC("2026-11-29 14:32")) == {"instituto vs river plate"}


def test_started_early_without_the_tables_keeps_the_system_time(monkeypatch):
    def fake_read_sql(sql, engine, params=None):
        raise RuntimeError('relation "live_scores" does not exist')
    monkeypatch.setattr(pd, "read_sql", fake_read_sql)
    assert PP.started_early(object(), now=UTC("2026-11-29 14:32")) == set()


def test_varbergs_bois_is_varberg():
    from src.utils.team_normalizer import normalize_team
    assert normalize_team("Varbergs BoIS") == normalize_team("Varbergs BoIS FC") == normalize_team("varberg") == "varberg"
