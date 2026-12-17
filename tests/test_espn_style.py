"""
Cómo juega cada equipo (src/features/espn_style.py, v2.25.0, 9-dic-26). El
dueño, tras el Arsenal 2-4 Real Madrid: "hay equipos que juegan a posesión,
contragolpe, defensivos, pases largos, todo eso debemos de tomarlo en
cuenta". Eligió medir primero y ver el estilo en el dashboard como
información. Sin red ni DB.
"""

import json

import re

import pandas as pd

from src.features import espn_style as ST
from src.utils.log import RUN_ISSUES
from tests.fake_db import FakeEngine, FakeResult

BOX = {"possessionPct": "62.5", "totalPasses": "600", "accuratePasses": "540", "totalLongBalls": "30",
       "accurateLongBalls": "18", "totalCrosses": "20", "accurateCrosses": "5", "totalTackles": "15",
       "effectiveTackles": "10", "interceptions": "8", "totalClearance": "12", "foulsCommitted": "9",
       "totalShots": "16", "shotsOnTarget": "6", "blockedShots": "3", "wonCorners": "7", "yellowCards": "2",
       "redCards": "0", "offsides": "1", "saves": "2"}


def _summary(eid="401", completed=True, home_box=None, away_box=None, hg=2, ag=4):
    def comp(where, tid, name, goals):
        return {"homeAway": where, "team": {"id": tid, "displayName": name}, "score": str(goals)}
    def team(where, box):
        return {"homeAway": where, "statistics": [{"name": k, "displayValue": v} for k, v in box.items()]}
    return {"header": {"id": eid, "competitions": [{"date": "2026-12-09T20:00Z",
                                                    "status": {"type": {"completed": completed}},
                                                    "competitors": [comp("home", "359", "Arsenal", hg),
                                                                    comp("away", "86", "Real Madrid", ag)]}]},
            "boxscore": {"teams": [team("home", BOX if home_box is None else home_box),
                                   team("away", {**BOX, "possessionPct": "37.5", "totalPasses": "300",
                                                 "totalLongBalls": "44"} if away_box is None else away_box)]}}


class _Get:
    def __init__(self, data):
        self.data, self.urls = data, []

    def __call__(self, url, headers=None, timeout=None):
        self.urls.append(url)
        data = self.data(url)
        return type("R", (), {"status_code": 200 if data is not None else 503, "json": lambda s: data})()


# ─── lectura ─────────────────────────────────────────────────────────────────

def test_a_finished_match_gives_one_row_with_the_numbers_of_both_teams():
    r = ST.parse_summary(_summary(), "uefa.champions")
    assert (r["espn_id"], r["slug"], r["home_id"], r["away_id"], r["home_goals"], r["away_goals"]) == \
        ("401", "uefa.champions", "359", "86", 2, 4)
    assert (r["h_possession"], r["h_passes"], r["h_long_balls"], r["h_clearances"]) == (62.5, 600, 30, 12)
    assert (r["a_possession"], r["a_passes"], r["a_long_balls"]) == (37.5, 300, 44)


def test_unfinished_or_without_passes_gives_no_row():
    assert ST.parse_summary(_summary(completed=False), "eng.1") is None
    # las ligas chicas antes de 2024-25 solo traen tiros y córners: sin pases no hay estilo
    assert ST.parse_summary(_summary(away_box={"totalShots": "9", "wonCorners": "3"}), "gre.1") is None
    assert ST.parse_summary(None, "eng.1") is None


def test_only_finished_ids_from_a_scoreboard():
    sb = {"events": [{"id": "1", "competitions": [{"status": {"type": {"completed": True}}}]},
                     {"id": "2", "competitions": [{"status": {"type": {"completed": False}}}]}]}
    assert ST.finished_ids(sb) == ["1"] and ST.finished_ids(None) == []


# ─── el perfil de cada equipo ────────────────────────────────────────────────

def _league(n_teams=8, matches=6, slug="esp.1", start="2026-09-01", special=None):
    """Una liga de n_teams equipos iguales salvo `special` {id: {stat: valor}} (para los dos lados)."""
    rows, k = [], 0
    for r in range(matches):
        for i in range(0, n_teams, 2):
            h, a = str(i + r % 2), str((i + 1 - r % 2))
            k += 1
            row = {"espn_id": f"{slug}{k}", "slug": slug, "home_id": h, "away_id": a,
                   "home_name": f"Team {h}", "away_name": f"Team {a}", "home_goals": 1, "away_goals": 1,
                   "kickoff": pd.Timestamp(start, tz="UTC") + pd.Timedelta(days=7 * r)}
            for side, tid in (("h", h), ("a", a)):
                base = {"possession": 50.0 + (i % 3), "passes": 450 + 5 * (i % 3), "passes_ok": 380, "long_balls": 50,
                        "crosses": 15 + (i % 3), "tackles": 15, "interceptions": 10, "clearances": 20 + (i % 3),
                        "fouls": 11, "shots": 12, "yellow": 2, "red": 0, "corners": 5}
                base.update((special or {}).get(tid, {}))
                for c, v in base.items():
                    row[f"{side}_{c}"] = v
            rows.append(row)
    return rows


def test_a_team_that_keeps_the_ball_and_presses_is_labelled_against_its_league():
    # el 0 tiene la pelota y le quita el balón al rival enseguida; el 1 se defiende atrás y juega largo
    rows = _league(special={"0": {"possession": 66.0, "passes": 650, "tackles": 30, "interceptions": 20},
                            "1": {"possession": 35.0, "passes": 300, "long_balls": 90, "clearances": 40}})
    df = pd.DataFrame(rows)
    P = {p["espn_id"]: p for p in ST.profiles(df, {"0": "barcelona"})}
    assert P["0"]["team"] == "barcelona" and P["0"]["slug"] == "esp.1" and P["0"]["n"] == 6
    assert "posesion" in P["0"]["labels"].split(",")
    assert "atras" in P["1"]["labels"].split(",") and "balon_largo" in P["1"]["labels"].split(",")
    assert P["1"]["team"] == "team 1"                          # sin id conocido: normalize_team del nombre de ESPN
    assert P["1"]["long_share"] == 30.0                         # 90 de 300 pases


def test_too_few_matches_or_a_tiny_league_gives_no_profile_or_no_labels():
    assert ST.profiles(pd.DataFrame(_league(matches=4)), {}) == []                 # menos de PROFILE_MIN
    tiny = ST.profiles(pd.DataFrame(_league(n_teams=4, special={"0": {"possession": 70.0}})), {})
    assert tiny and all(p["labels"] == "" for p in tiny)                          # 4 equipos no alcanzan para comparar
    assert ST.profiles(pd.DataFrame(), {}) == []


def test_the_league_is_the_domestic_one_even_after_european_nights():
    rows = _league() + [{**r, "espn_id": "c" + r["espn_id"], "slug": "uefa.champions",
                         "kickoff": r["kickoff"] + pd.Timedelta(days=3)} for r in _league(matches=5)]
    P = {p["espn_id"]: p for p in ST.profiles(pd.DataFrame(rows), {})}
    assert P["0"]["slug"] == "esp.1" and P["0"]["n"] == ST.PROFILE_N


# ─── la tarjeta del dashboard ────────────────────────────────────────────────

def test_the_card_says_in_words_where_they_differ():
    home = {"n": 10, "labels": "posesion,presion", "possession": 59.4, "ppda": 9.0, "long_share": 9.6,
            "crosses": 16.7, "clearances": 14.0}
    away = {"n": 10, "labels": "contragolpe", "possession": 44.0, "ppda": 14.0, "long_share": 18.0,
            "crosses": 7.0, "clearances": 22.0}
    v = ST.style_view(home, away, "Arsenal", "Real Madrid")
    assert v["home"]["labels"] == ["Juega a la posesión", "Presiona arriba"] and v["away"]["labels"] == ["Contragolpe"]
    text = " ".join(v["vs"])
    assert "Arsenal tiene más la pelota: 59% contra 44%." in text
    assert "Arsenal presiona más: le deja al rival 9 pases" in text
    assert "Real Madrid juega más directo: 18% de sus pases son largos; Arsenal, 10%." in text
    assert "Arsenal centra más" in text and "Real Madrid se defiende más cerca de su área" in text
    assert ST.style_view(None, None) is None
    one = ST.style_view(home, None, "Arsenal", "X")
    assert one["away"] is None and one["vs"] == []


def test_small_differences_are_not_said():
    a = {"n": 8, "labels": "", "possession": 52.0, "ppda": 11.0, "long_share": 10.0, "crosses": 15.0, "clearances": 20.0}
    b = {**a, "possession": 49.0, "ppda": 12.0}
    assert ST.style_view(a, b, "A", "B")["vs"] == []


# ─── lo de cada noche ────────────────────────────────────────────────────────

def test_the_night_fetches_only_new_finished_matches_and_rebuilds_the_profiles(monkeypatch):
    sb = {"events": [{"id": "401", "competitions": [{"status": {"type": {"completed": True}}}]},
                     {"id": "400", "competitions": [{"status": {"type": {"completed": True}}}]}]}
    monkeypatch.setattr(ST, "STYLE_SLUGS", ("eng.1",))
    get = _Get(lambda url: sb if "scoreboard" in url else _summary("401"))
    eng = FakeEngine(lambda sql, p: FakeResult(rows=[("400",)]) if sql.startswith("SELECT espn_id FROM espn_style")
                     else FakeResult())
    seen = {}
    monkeypatch.setattr(ST, "refresh_profiles", lambda engine, now=None: seen.setdefault("n", 7))
    n = ST.refresh_styles(eng, days=4, get=get, today=pd.Timestamp("2026-12-10", tz="UTC"), pause=0)
    assert n == 1 and seen["n"] == 7
    assert "dates=202612&" in get.urls[0]          # por mes: ESPN rechaza los rangos de días (16-dic-26)
    summaries = [u for u in get.urls if "summary" in u]
    assert len(summaries) == 1 and summaries[0].endswith("event=401")             # el 400 ya estaba
    (sql, params), = eng.statements("INSERT INTO espn_style")
    assert params[0]["espn_id"] == "401" and params[0]["h_passes"] == 600


def test_the_night_never_asks_espn_for_a_range_of_days(monkeypatch):
    """16-dic-26: ESPN contesta 400 a dates=AAAAMMDD-AAAAMMDD y ninguna liga se leía. Se pide
    el mes (o los dos meses si la ventana cruza el cambio de mes) y se queda con lo de la ventana."""
    def ev(i, date):
        return {"id": i, "date": date, "competitions": [{"status": {"type": {"completed": True}}}]}
    nov = {"events": [ev("301", "2026-11-20T15:00Z"), ev("302", "2026-11-29T15:00Z")]}
    dec = {"events": [ev("401", "2026-12-02T20:00Z"), ev("402", "2026-12-02T20:00Z")]}
    monkeypatch.setattr(ST, "STYLE_SLUGS", ("eng.1", "nor.1"))
    get = _Get(lambda url: (nov if "dates=202611" in url else dec) if "scoreboard" in url else None)
    monkeypatch.setattr(ST, "fetch_rows", lambda pairs, get=None, pause=0: seen.setdefault("pairs", pairs) and [])
    monkeypatch.setattr(ST, "save_rows", lambda rows, engine: None)
    monkeypatch.setattr(ST, "refresh_profiles", lambda engine, now=None: 0)
    seen = {}
    ST.refresh_styles(FakeEngine(), days=8, get=get, today=pd.Timestamp("2026-12-03 03:00", tz="UTC"), pause=0)
    boards = [u for u in get.urls if "scoreboard" in u]
    assert len(boards) == 4                                    # 2 ligas × noviembre y diciembre
    assert all(re.search(r"dates=\d{6}&", u) for u in boards)
    assert ("eng.1", "301") not in seen["pairs"]               # antes de la ventana (25-nov en adelante)
    assert seen["pairs"][:3] == [("eng.1", "302"), ("eng.1", "401"), ("eng.1", "402")]
    assert len(seen["pairs"]) == 6 and len(set(seen["pairs"])) == 6


def test_without_espn_it_is_an_error_that_reaches_telegram(monkeypatch):
    RUN_ISSUES.reset()
    monkeypatch.setattr(ST, "STYLE_SLUGS", ("eng.1",))
    assert ST.refresh_styles(FakeEngine(), get=_Get(lambda url: None), pause=0) == 0
    assert any("Cómo juegan (ESPN)" in e for e in RUN_ISSUES.errors())
    RUN_ISSUES.reset()


def test_profiles_replace_the_table(monkeypatch):
    rows = _league()
    monkeypatch.setattr(ST.pd, "read_sql", lambda sql, *a, **k: pd.DataFrame(rows) if "espn_style" in str(sql)
                        else pd.DataFrame([{"espn_id": "0", "team": "barcelona"}]))
    eng = FakeEngine()
    assert ST.refresh_profiles(eng, pd.Timestamp("2026-12-10", tz="UTC")) == 8
    assert eng.statements("DELETE FROM team_style")
    (sql, params), = eng.statements("INSERT INTO team_style")
    assert {p["team"] for p in params} >= {"barcelona", "team 1"}


def test_the_history_file_loads_as_rows(tmp_path):
    f = tmp_path / "style.jsonl"
    f.write_text(json.dumps(ST.parse_summary(_summary(), "eng.1")) + "\n\n", encoding="utf-8")
    assert [r["espn_id"] for r in ST.load_cache(str(f))] == ["401"]


def test_the_evening_builds_the_styles_after_the_espn_stats(monkeypatch):
    from tests.test_program_picks import _steps
    names, steps, O = _steps(monkeypatch, "run_evening")
    assert names.index("Cómo juegan (ESPN)") == names.index("Tiros y córners (ESPN)") + 1
    assert steps["Cómo juegan (ESPN)"] is O.step_espn_style


# ─── el dashboard ────────────────────────────────────────────────────────────

def _profile(team, labels, **nums):
    base = {m: 10.0 for m in ST.METRICS}
    return {"team": team, "espn_id": "1", "slug": "eng.1", "n": 10, "labels": labels, **base, **nums}


def test_the_match_endpoint_carries_how_both_teams_play(monkeypatch):
    import dashboard.app as dash
    seen = []

    def fake_q(sql, params=None, optional=False):
        s = " ".join(str(sql).split())
        seen.append((s, params, optional))
        if "FROM team_style" in s:
            return pd.DataFrame([_profile("arsenal", "posesion,presion", possession=59.0, ppda=9.0),
                                 _profile("real madrid", "contragolpe", possession=44.0, ppda=14.0)])
        if "FROM matches" in s:
            return pd.DataFrame([{"date": pd.Timestamp("2026-12-01"), "league": "soccer_epl", "h": "arsenal",
                                  "a": "everton", "home_goals": 2, "away_goals": 0}])
        return pd.DataFrame(columns=["team"])
    monkeypatch.setattr(dash, "_q", fake_q)
    d = dash.app.test_client().get("/api/match?home=arsenal&away=real madrid&date=2026-12-09T20:00:00%2B00:00").get_json()
    assert d["ok"] and d["style"]["home"]["labels"] == ["Juega a la posesión", "Presiona arriba"]
    assert d["style"]["away"]["labels"] == ["Contragolpe"]
    assert any("tiene más la pelota: 59% contra 44%" in v for v in d["style"]["vs"])
    (sql, params, optional), = [x for x in seen if "FROM team_style" in x[0]]
    assert params == {"h": "arsenal", "a": "real madrid"} and optional            # tabla nueva: no rompe la página


def test_without_profiles_the_match_has_no_style(monkeypatch):
    import dashboard.app as dash
    monkeypatch.setattr(dash, "_q", lambda sql, params=None, optional=False: pd.DataFrame(
        [{"date": pd.Timestamp("2026-12-01"), "league": "x", "h": "a", "a": "b", "home_goals": 1, "away_goals": 0}])
        if "FROM matches" in str(sql) else pd.DataFrame(columns=["team"]))
    d = dash.app.test_client().get("/api/match?home=a&away=b&date=2026-12-09T20:00:00%2B00:00").get_json()
    assert d["ok"] and d["style"] is None


def test_the_card_reads_in_plain_words_and_says_the_pick_does_not_change():
    import re
    import shutil
    import subprocess
    from pathlib import Path
    import pytest
    if not shutil.which("node"):
        pytest.skip("sin node")
    js = (Path(__file__).parent.parent / "dashboard" / "ui_es5.js").read_text(encoding="utf-8")
    fns = [re.search(r"^function " + n + r"\(.*?^}\n", js, re.S | re.M).group(0) if n != "esc" else
           re.search(r"^function esc\(.*\n", js, re.M).group(0) for n in ("esc", "nfix", "styleSide", "styleHtml")]
    v = ST.style_view(_profile("arsenal", "posesion,presion", possession=59.4, ppda=9.0, long_share=9.6, cards=1.8),
                      None, "Arsenal", "Real Madrid")
    code = ("var d = " + json.dumps({"style": v, "home": {"team": "Arsenal"}, "away": {"team": "Real Madrid"}}) +
            ";\nconsole.log(JSON.stringify([styleHtml(d).replace(/<[^>]+>/g, ''), styleHtml({})]));")
    out = subprocess.run(["node", "-e", "\n".join(fns) + code], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    text, empty = json.loads(out.stdout)
    assert "♟️ Cómo juegan" in text
    assert "Arsenal: Juega a la posesión · Presiona arriba" in text
    assert "Posesión 59% · 10 pases (10% buenos) · 10% de sus pases son largos" in text
    assert "le deja al rival 9 pases por cada balón que recupera" in text and "1.8 tarjetas" in text
    assert "Real Madrid: sin datos de estilo todavía" in text
    assert "el pick no cambia por esto" in text
    assert empty == ""
