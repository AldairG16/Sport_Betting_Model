"""
Esperar la alineación de la primera hora del parlay (v2.18.0, 28-nov-26). El de 3
de las 8:00 (Frosinone, Bayern, Mainz) y el de 9 se fijaron a las 7:31 sin la
alineación del Bayern (Kane, Olise, Upamecano y Laimer fuera, llegó a las 8:01) y
perdieron solo por él (Hamburgo 0-0). El dueño eligió esperarla (G1) y arreglar
tres detalles de pantalla (F1).
"""

import inspect
from datetime import datetime, timedelta, timezone

import pandas as pd

from src.models import parlay_wait as PW

UTC = lambda s: datetime.fromisoformat(s).replace(tzinfo=timezone.utc)   # noqa: E731
COVERED = {"soccer_italy_serie_a", "soccer_germany_bundesliga", "soccer_efl_champ"}
SLOT = UTC("2026-11-28 14:00")


def _leg(match, kick, league, lineup=None, rank=1, kind="finde3", seq=1, picked=None):
    return {"slot": SLOT, "kind": kind, "seq": seq, "rank": rank, "match": match, "display": match,
            "match_date": UTC(kick), "league": league, "label": "Gana", "market": "home_win",
            "model_prob": 0.7, "market_prob": 0.72, "playdoit_odds": 1.3, "lineup": lineup, "pa": True,
            "picked_at": picked}


def _bayern_parlay(picked=None):
    return [_leg("frosinone vs parma", "2026-11-28 14:00", "soccer_italy_serie_a", "confirmada", 1, picked=picked),
            _leg("hamburg vs bayern munchen", "2026-11-28 14:30", "soccer_germany_bundesliga", None, 2, picked=picked),
            _leg("mainz vs union berlin", "2026-11-28 14:30", "soccer_germany_bundesliga", None, 3, picked=picked)]


def test_the_legs_of_the_first_hour_without_lineup_wait():
    legs = _bayern_parlay()
    nine = [dict(x, kind="finde9") for x in legs] + [
        _leg("leeds united vs coventry city", "2026-11-28 15:01", "soccer_efl_champ", None, 4, kind="finde9"),
        _leg("vasteras sk vs hammarby if", "2026-11-28 14:15", "soccer_sweden_allsvenskan", None, 5, kind="finde9")]
    w = PW.waiting_legs(legs + nine, COVERED)
    assert len(w) == 2
    for ls in w.values():
        # Leeds empieza 61 min después del primero (no se puede esperar) y Suecia no la tiene en ESPN
        assert sorted(x["match"] for x in ls) == ["hamburg vs bayern munchen", "mainz vs union berlin"]
    # el parlay se fija con su primer partido (14:00), aunque los que esperan empiecen a las 14:30
    assert set(PW.parlay_firsts(legs + nine).values()) == {SLOT}
    # con todas las alineaciones, nadie espera
    seen = [dict(x, lineup="confirmada: Bayern Múnich con 4 fuera") for x in legs]
    assert PW.waiting_legs(seen, COVERED) == {}


def test_the_wait_stops_before_the_first_match_and_inside_the_run_budget():
    # la corrida de las 7:30 (13:30 UTC) arrancó a las 13:30:50: GitHub la corta a los 20 min
    started = UTC("2026-11-28 13:30:50")
    assert PW.deadline([SLOT], started) == started + timedelta(minutes=PW.RUN_BUDGET_MIN)
    # un parlay de las 14:15 que fija la de las 14:00: hasta 10 min antes de su primer partido
    assert PW.deadline([UTC("2026-11-28 14:15")], UTC("2026-11-28 14:00:40")) == UTC("2026-11-28 14:05")
    assert PW.deadline([], started) is None


def test_a_lineup_counts_when_both_teams_arrived():
    rows = [{"team": "hamburg", "opponent": "bayern munchen", "is_home": True},
            {"team": "bayern munchen", "opponent": "hamburg", "is_home": False},
            {"team": "mainz", "opponent": "union berlin", "is_home": True}]
    assert PW.arrived(rows) == {"hamburg vs bayern munchen"}


class _Clock:
    def __init__(self, t):
        self.t = t
        self.naps = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.naps.append(s)
        self.t += timedelta(seconds=s)


def _fake_db(monkeypatch, state):
    def fake_read_sql(sql, engine, params=None):
        assert "FROM program_parlays" in str(sql)
        return pd.DataFrame(state["legs"])
    monkeypatch.setattr(pd, "read_sql", fake_read_sql)


def test_the_closing_waits_for_bayern_and_rebuilds_the_parlay(monkeypatch):
    clock = _Clock(UTC("2026-11-28 13:31:30"))
    state = {"legs": _bayern_parlay()}
    _fake_db(monkeypatch, state)
    rows = [{"team": "hamburg", "opponent": "bayern munchen", "is_home": True},
            {"team": "bayern munchen", "opponent": "hamburg", "is_home": False},
            {"team": "mainz", "opponent": "union berlin", "is_home": True},
            {"team": "union berlin", "opponent": "mainz", "is_home": False}]
    rebuilt = []

    def rebuild():
        # sale el Bayern (4+ fuera) y entra otro de la primera hora que ya vio su alineación
        rebuilt.append(clock.now())
        state["legs"] = [dict(x, lineup="confirmada") for x in _bayern_parlay() if "bayern" not in x["match"]]

    got = PW.run_wait(engine=object(), started=UTC("2026-11-28 13:30:50"), now_fn=clock.now, sleep=clock.sleep,
                      capture=lambda: rows, rebuild=rebuild, covered=COVERED, normalize=None, tz=timezone.utc)
    assert got == {"waited": 1, "rebuilt": 1, "missing": []}
    assert clock.naps == [PW.POLL_SEC] and rebuilt == [UTC("2026-11-28 13:34:00")]


def test_without_lineups_it_waits_until_the_deadline_and_rebuilds_once(monkeypatch):
    clock = _Clock(UTC("2026-11-28 13:31:30"))
    _fake_db(monkeypatch, {"legs": _bayern_parlay()})
    rebuilt = []
    got = PW.run_wait(engine=object(), started=UTC("2026-11-28 13:30:50"), now_fn=clock.now, sleep=clock.sleep,
                      capture=lambda: [], rebuild=lambda: rebuilt.append(clock.now()), covered=COVERED,
                      normalize=None, tz=timezone.utc)
    until = UTC("2026-11-28 13:30:50") + timedelta(minutes=PW.RUN_BUDGET_MIN)
    assert rebuilt == [until] and clock.now() == until                 # nunca pasa del presupuesto
    assert got["rebuilt"] == 1 and got["missing"] == ["hamburg vs bayern munchen", "mainz vs union berlin"]
    assert all(s <= PW.POLL_SEC for s in clock.naps)


def test_the_wait_ends_with_the_parlays_first_match_not_with_the_legs_that_wait(monkeypatch):
    # Bayern y Mainz empiezan a las 14:30, pero el parlay se fija con Frosinone (14:00):
    # aunque la corrida tenga tiempo, se deja de esperar a las 13:50
    clock = _Clock(UTC("2026-11-28 13:41"))
    _fake_db(monkeypatch, {"legs": _bayern_parlay()})
    rebuilt = []
    PW.run_wait(engine=object(), started=UTC("2026-11-28 13:40"), now_fn=clock.now, sleep=clock.sleep,
                capture=lambda: [], rebuild=lambda: rebuilt.append(clock.now()), covered=COVERED, normalize=None,
                tz=timezone.utc)
    assert rebuilt == [UTC("2026-11-28 13:50")] and clock.now() == UTC("2026-11-28 13:50")


def test_espn_down_while_waiting_does_not_stop_the_parlay(monkeypatch):
    clock = _Clock(UTC("2026-11-28 13:31:30"))
    _fake_db(monkeypatch, {"legs": _bayern_parlay()})

    def boom():
        raise ConnectionError("ESPN")
    rebuilt = []
    got = PW.run_wait(engine=object(), started=UTC("2026-11-28 13:30:50"), now_fn=clock.now, sleep=clock.sleep,
                      capture=boom, rebuild=lambda: rebuilt.append(1), covered=COVERED, normalize=None,
                      tz=timezone.utc)
    assert rebuilt == [1] and got["missing"]


def test_nothing_to_wait_for_means_no_sleep(monkeypatch):
    clock = _Clock(UTC("2026-11-28 13:31:30"))
    _fake_db(monkeypatch, {"legs": [dict(x, lineup="confirmada") for x in _bayern_parlay()]})
    got = PW.run_wait(engine=object(), started=clock.now(), now_fn=clock.now, sleep=clock.sleep,
                      capture=lambda: [], rebuild=lambda: None, covered=COVERED, normalize=None, tz=timezone.utc)
    assert got == {"waited": 0, "rebuilt": 0, "missing": []} and clock.naps == []


def test_a_late_run_does_not_wait(monkeypatch):
    # la corrida arrancó tarde: ya pasó la hora de dejar de esperar
    clock = _Clock(UTC("2026-11-28 13:51"))
    _fake_db(monkeypatch, {"legs": _bayern_parlay()})
    got = PW.run_wait(engine=object(), started=UTC("2026-11-28 13:50:30"), now_fn=clock.now, sleep=clock.sleep,
                      capture=lambda: [], rebuild=lambda: None, covered=COVERED, normalize=None, tz=timezone.utc)
    assert got["waited"] == 0 and clock.naps == [] and got["missing"]


def test_the_closing_waits_before_sending_the_final_parlays():
    from scripts import orchestrator as O
    src = inspect.getsource(O.run_closing)
    assert src.index("step_match_blocks") < src.index("step_wait_parlay_lineups") < src.index("step_final_alerts")
    assert "_RUN_STARTED" in inspect.getsource(O.step_wait_parlay_lineups)


def test_the_daily_check_flags_a_parlay_fixed_without_waiting():
    # chequeo 24: rehecho a las 7:31 para un primer partido de las 8:00, con el Bayern sin alineación
    early = _bayern_parlay(picked=UTC("2026-11-29 13:31"))
    early = [dict(x, slot=x["slot"] + timedelta(days=1), match_date=x["match_date"] + timedelta(days=1))
             for x in early]
    bad = PW.unwaited(early, COVERED)
    assert len(bad) == 1 and "hamburg vs bayern munchen" in bad[0] and "13:31" in bad[0]
    # si esperó (rehecho a las 7:46), no; ni lo de antes de que existiera la espera (el 28-nov)
    waited = [dict(x, picked_at=UTC("2026-11-29 13:46")) for x in early]
    assert PW.unwaited(waited, COVERED) == []
    assert PW.unwaited(_bayern_parlay(picked=UTC("2026-11-28 13:31")), COVERED) == []


def test_the_daily_check_reads_the_fixed_parlays():
    from src.utils import output_checks as OC
    src = inspect.getsource(OC.run_output_checks)
    assert "unwaited(" in src and "picked_at FROM program_parlays" in src
