"""
Tests del xG real de Understat (partes puras y la descarga con fakes, sin
red ni DB). Hasta el 25-sep-26 la carga dependía de `soccerdata`, cuyo
import fallaba en CI: el paso decía OK y nunca hubo xG real.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from datetime import datetime, timedelta, timezone

import src.features.soccerdata_feed as sf
from src.features.soccerdata_feed import current_season, parse_understat
from src.utils.log import RUN_ISSUES

import pandas as pd
import pytest

LEAGUE_DATA = {
    "teams": {
        "1": {"id": "1", "title": "Arsenal", "history": [
            {"h_a": "h", "xG": "2.1", "xGA": "0.7"}, {"h_a": "a", "xG": "1.4", "xGA": "1.1"}]},
        "2": {"id": "2", "title": "Chelsea", "history": [{"h_a": "a", "xG": "0.9", "xGA": "1.8"}]},
        "3": {"id": "3", "title": "Sin partidos", "history": []},
    },
    "players": [
        {"player_name": "Bukayo Saka", "team_title": "Arsenal", "goals": "2", "games": "2", "xG": "1.3"},
        {"player_name": "Sin Goles", "team_title": "Chelsea", "goals": "0", "games": "1", "xG": "0.1"},
    ],
}


def _no_fotmob(league_id, season):
    raise ConnectionError("sin red en las pruebas")


class TestUnderstat:

    def test_parse_teams_and_scorers(self):
        teams, players = parse_understat(LEAGUE_DATA)
        assert teams == [
            {"team": "Arsenal", "xg_for": 3.5, "xg_against": 1.8, "matches": 2},
            {"team": "Chelsea", "xg_for": 0.9, "xg_against": 1.8, "matches": 1},
        ]
        assert players == [{"player": "Bukayo Saka", "team": "Arsenal", "goals": 2,
                            "matches": 2, "xg": 1.3}]

    def _refresh(self, monkeypatch, fetch):
        import src.features.soccerdata_feed as sf
        from tests.fake_db import FakeEngine
        eng = FakeEngine()
        monkeypatch.setattr(sf, "engine", eng)
        monkeypatch.setattr(sf, "fetch_understat", fetch)
        # el respaldo de FotMob (6-nov-26) sin red: aquí se prueba Understat solo
        return sf.refresh_understat(verbose=False, fotmob=_no_fotmob), eng

    def test_all_leagues_load(self, monkeypatch):
        res, eng = self._refresh(monkeypatch, lambda league, season: LEAGUE_DATA)
        assert res["status"] == "ok" and res["team_rows"] == 10     # 2 equipos × 5 ligas
        assert len(eng.statements("INSERT INTO player_club_goals")) == 5

    def test_total_failure_is_reported_not_hidden(self, monkeypatch):
        def down(league, season):
            raise ConnectionError("403")
        res, eng = self._refresh(monkeypatch, down)
        assert res["status"] == "failed" and not eng.executed

    def test_partial(self, monkeypatch):
        res, _ = self._refresh(monkeypatch, lambda league, season:
                               LEAGUE_DATA if league == "EPL" else {"teams": {}})
        assert res["status"] == "partial" and res["team_rows"] == 2

    def test_a_site_that_does_not_connect_is_asked_once(self, monkeypatch):
        # 2-nov-26: Understat no respondía; el weekly esperó 30 s por cada liga
        import requests
        asked = []

        def down(league, season):
            asked.append(league)
            raise requests.exceptions.ConnectTimeout("understat.com")
        res, eng = self._refresh(monkeypatch, down)
        assert asked == ["EPL"] and res["status"] == "failed" and not eng.executed
        assert "sin conexión" in " ".join(res["errors"])

    def test_after_one_league_loads_the_others_are_still_tried(self, monkeypatch):
        import requests

        def flaky(league, season):
            if league == "La_liga":
                raise requests.exceptions.ConnectionError("reset")
            return LEAGUE_DATA
        res, _ = self._refresh(monkeypatch, flaky)
        assert res["status"] == "partial" and res["team_rows"] == 8      # 4 ligas de 5


# ─── sin xG nuevo: qué se avisa y el reintento del morning (2-nov-26) ────────

NOW = datetime(2026, 11, 2, 19, 12, tzinfo=timezone.utc)


@pytest.mark.parametrize("age,level,says", [
    (7, "warning", "sirve hasta el"),
    (sf.STALE_DAYS - 5, "error", "vence el"),
    (sf.STALE_DAYS + 5, "error", "NO disponible"),
    (None, "error", "NO disponible")])
def test_without_new_xg_it_warns_and_errors_only_before_it_expires(age, level, says):
    # el weekly del 2-nov decía "el modelo usa el xG sustituto esta semana"
    # con el xG del 26-oct todavía al día: sirve 21 días
    RUN_ISSUES.reset()
    last = None if age is None else NOW - timedelta(days=age)
    sf.report_stale({"status": "failed", "errors": ["EPL/2026: ConnectTimeout"]}, last, NOW)
    # RUN_ISSUES y no caplog: caplog no ve el log en CI (PR #85)
    errors = [e for e in RUN_ISSUES.errors() if "xG real" in e]
    warnings = [w for w in RUN_ISSUES.warnings() if "xG real" in w]
    assert bool(errors) is (level == "error") and bool(warnings) is (level == "warning")
    msg = (errors or warnings)[0]
    assert says in msg and "ConnectTimeout" in msg
    if age == 7:
        assert "esta semana" not in msg and "16-Nov" in msg      # 26-oct + 21 días
    RUN_ISSUES.reset()


@pytest.mark.parametrize("age,force,asks", [(3, False, False), (sf.RETRY_AFTER_DAYS + 1, False, True),
                                            (None, False, True), (3, True, True)])
def test_the_morning_retries_only_when_the_weekly_could_not(monkeypatch, age, force, asks):
    RUN_ISSUES.reset()
    last = None if age is None else NOW - timedelta(days=age)
    monkeypatch.setattr(sf, "last_refresh", lambda: last)
    called = []
    monkeypatch.setattr(sf, "refresh_understat",
                        lambda verbose=True: called.append(1) or {"status": "failed", "errors": ["x"]})
    res = sf.refresh_if_stale(now=NOW, force=force)
    assert bool(called) is asks and (res is None) is (not asks)
    if asks:
        assert any("xG real" in m for m in RUN_ISSUES.warnings() + RUN_ISSUES.errors())   # lo que falló se avisa
    RUN_ISSUES.reset()


def test_the_weekly_forces_the_read_and_the_morning_retries_before_the_picks(monkeypatch):
    from tests.test_program_picks import _steps
    names, steps, O = _steps(monkeypatch, "run_morning")
    assert names.index("xG real (si el weekly no pudo)") < names.index("Predictions")
    assert steps["xG real (si el weekly no pudo)"] is O.step_understat_retry
    calls = []
    monkeypatch.setattr(sf, "refresh_if_stale", lambda **kw: calls.append(kw))
    O.step_soccerdata_refresh()
    O.step_understat_retry()
    assert calls == [{"force": True}, {}]


def test_the_warning_says_the_backup_source_also_failed(monkeypatch):
    # 7-dic-26: Understat daba JSONDecodeError y FotMob 401; el aviso mostraba
    # solo los 5 primeros errores (los de Understat) y el respaldo caído no se veía
    import json
    import requests
    from tests.fake_db import FakeEngine
    monkeypatch.setattr(sf, "engine", FakeEngine())

    def understat(league, season):
        raise json.JSONDecodeError("Expecting value", "", 0)

    def fotmob(league_id, season):
        r = requests.Response()
        r.status_code = 401
        raise requests.exceptions.HTTPError("401 Client Error", response=r)
    monkeypatch.setattr(sf, "fetch_understat", understat)
    RUN_ISSUES.reset()
    res = sf.refresh_understat(verbose=False, fotmob=fotmob)
    assert res["status"] == "failed"
    assert res["why"] == "Understat: JSONDecodeError en 5 ligas; FotMob: HTTPError 401 en 5 ligas"
    sf.report_stale(res, NOW - timedelta(days=7), NOW)
    (msg,) = [w for w in RUN_ISSUES.warnings() if "xG real" in w]
    assert "FotMob: HTTPError 401" in msg and "Understat: JSONDecodeError" in msg
    RUN_ISSUES.reset()
    # la nota de "sin conexión" sigue saliendo tal cual
    assert sf.error_summary(["EPL/2026: ConnectTimeout", "sin conexión: no se pidieron las demás ligas"]) == \
        "Understat: ConnectTimeout en 1 liga; sin conexión: no se pidieron las demás ligas"


def test_the_daily_data_check_waits_as_long_as_the_xg_lasts():
    from src.utils.output_checks import FEED_MAX_AGE_DAYS
    assert FEED_MAX_AGE_DAYS["team_xg_real"][1] == sf.STALE_DAYS


class TestSeason:

    def test_season_format(self):
        s = current_season()
        assert len(s) == 4 and s.isdigit()
        # en sep-dic la temporada empezó este año; en ene-jul el año pasado
        from datetime import datetime, timezone
        year = datetime.now(timezone.utc).year
        assert s in (str(year), str(year - 1))


class TestScorerModelClubMerge:
    """
    load_scorer_rates suma los goleadores de clubes (player_club_goals) a
    los de selecciones (match_events). Hasta el 23-sep-26 los escribía en
    el caché ANTERIOR y dos líneas después lo reemplazaba: ningún goleador
    de club llegaba a los picks. El test viejo solo buscaba "setdefault" y
    "player_club_goals" en el fuente — y pasaba.
    """

    EVENTS = pd.DataFrame([{
        "date": "2026-09-01", "home_team": "Spain", "away_team": "Italy",
        "home_scorers": '[{"player": "Lamine Yamal"}, {"player": "Pedri"}]',
        "away_scorers": '[{"player": "Retegui"}]',
    }])
    CLUB = pd.DataFrame([
        {"player": "Erling Haaland", "team": "Manchester City", "goals": 12, "matches": 10},
        {"player": "Pedri", "team": "Barcelona", "goals": 3, "matches": 9},   # ya en selecciones
        {"player": "Sin Goles", "team": "Getafe", "goals": 0, "matches": 5},
    ])

    def _rates(self, monkeypatch, events, club):
        from src.models import scorer_model as sm

        def fake_read_sql(sql, con=None, **kw):
            s = str(sql)
            if "FROM match_events" in s:
                return events.copy()
            if "FROM player_club_goals" in s:
                return club.copy()
            raise AssertionError(s[:80])

        monkeypatch.setattr(sm.pd, "read_sql", fake_read_sql)
        return sm.load_scorer_rates(force=True)

    def test_club_scorers_reach_the_rates(self, monkeypatch):
        from src.utils.team_normalizer import normalize_team
        rates = self._rates(monkeypatch, self.EVENTS, self.CLUB)
        haaland = rates["erling haaland"]
        assert haaland["source"] == "club" and haaland["goals"] == 12
        assert haaland["team"] == normalize_team("Manchester City")
        assert haaland["rate_raw"] == pytest.approx(1.2)
        assert "sin goles" not in rates

    def test_national_entry_wins_on_the_same_name(self, monkeypatch):
        rates = self._rates(monkeypatch, self.EVENTS, self.CLUB)
        assert "source" not in rates["pedri"] and rates["pedri"]["goals"] == 1

    def test_clubs_load_even_without_national_events(self, monkeypatch):
        rates = self._rates(monkeypatch, self.EVENTS.iloc[0:0], self.CLUB)
        assert set(rates) == {"erling haaland", "pedri"}
