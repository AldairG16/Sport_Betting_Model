"""
tests/test_free_plan_reads.py
=============================
Lo que se dejó de leer para caber en el plan gratis de Neon (1-dic-26). El 1-dic
el programa volvió al plan gratis y, al ritmo de noviembre (~179 MB al día), el
mes llegaba al 108-128% de los 5 GB: entró solo al modo esencial. El dueño: "el 1
y debemos cambiar a plan gratis sin que afecte nada". Cada recorte da lo mismo
que antes; estas pruebas lo cuidan con las reglas de cada consulta escritas en
pandas (las consultas reales se compararon contra la base el 1-dic: 142 partidos,
1,124 Elo y "Partidos" del dashboard, sin una sola diferencia).
"""

from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest


# ── Córners y tarjetas: los últimos partidos de cada equipo y el promedio sumado ──

def _hist(today):
    rng = np.random.default_rng(11)
    teams = {"liga_a": ["a1", "a2", "a3", "a4"], "liga_b": ["b1", "b2", "b3", "b4"]}
    rows, i = [], 0
    for d in range(1, 880, 2):
        for lg, ts in teams.items():
            h, a = rng.choice(ts, 2, replace=False)
            no_corners = rng.random() < 0.15                 # partidos con tarjetas y sin córners
            rows.append({"id": i, "date": today - pd.Timedelta(days=d), "league": lg, "home": h, "away": a,
                         "home_corners": np.nan if no_corners else float(rng.integers(2, 9)),
                         "away_corners": np.nan if no_corners else float(rng.integers(1, 7)),
                         "home_cards": float(rng.integers(0, 4)), "away_cards": float(rng.integers(0, 4))})
            i += 1
    rows.append({"id": i, "date": today - pd.Timedelta(days=3), "league": "liga_b", "home": "a1", "away": "b1",
                 "home_corners": 11.0, "away_corners": 2.0, "home_cards": 4.0, "away_cards": 1.0})   # copa
    return pd.DataFrame(rows).sort_values("date", ascending=False).reset_index(drop=True)


def _trimmed(full, teams, window):
    """La regla de load_history con equipos: de cada equipo, sus últimos `window`
    partidos con cada mercado (con los empates de fecha del borde)."""
    from src.models import props_fair as PF
    keep = set()
    for t in teams:
        mine = full[(full["home"] == t) | (full["away"] == t)]
        for p, cfg in PF.PROPS.items():
            ok = mine.dropna(subset=list(cfg["cols"]))
            for _, r in ok.iterrows():
                if (ok["date"] > r["date"]).sum() < window:
                    keep.add(r["id"])
    return full[full["id"].isin(keep)].drop(columns="id").reset_index(drop=True)


def _league_sums(full, league, before):
    from src.models import props_fair as PF
    b = pd.Timestamp(before)
    out = {}
    for p, cfg in PF.PROPS.items():
        hc, ac = cfg["cols"]
        m = full[(full["league"] == league) & (full["date"] < b)
                 & (full["date"] >= b - pd.Timedelta(days=PF.LEAGUE_DAYS))].dropna(subset=[hc, ac])
        n = len(m)
        out[p] = (float(m[hc].sum()) / n, float(m[ac].sum()) / n) if n >= PF.MIN_LEAGUE_MATCHES else None
    return out


def test_the_last_matches_of_each_team_and_the_summed_league_average_give_the_same_props():
    from src.models import props_fair as PF
    today = pd.Timestamp(datetime.now(timezone.utc).date())
    full = _hist(today)
    trim = _trimmed(full, ["a1", "a2", "a3", "b1"], PF.WINDOW)
    assert len(trim) < len(full) / 4
    for home, away, lg in (("a1", "a2", "liga_a"), ("a1", "b1", "liga_b"), ("a3", "x9", "liga_a")):
        for kick in (today + pd.Timedelta(hours=20), today + pd.Timedelta(days=3)):
            want = PF.match_props(full.drop(columns="id"), home, away, lg, kick)
            got = PF.match_props(trim, home, away, lg, kick, league_avgs=_league_sums(full, lg, kick))
            assert got == want and want                       # exactamente lo mismo, no "parecido"
    # sin promedio de la liga (menos de 30 partidos): sin precio, como antes
    assert PF.match_props(trim, "a1", "a2", "liga_a", today, league_avgs={p: None for p in PF.PROPS}) == {}


def test_the_league_averages_come_back_in_the_order_they_were_asked(monkeypatch):
    from src.models import props_fair as PF
    seen = []

    def read_sql(sql, con=None, params=None):
        seen.append((" ".join(str(sql).split()), params))
        return pd.DataFrame([{"i": 2, "n_corners": 40, "h_corners": 200, "a_corners": 160, "n_cards": 10,
                              "h_cards": 20, "a_cards": 25},
                             {"i": 1, "n_corners": 0, "h_corners": None, "a_corners": None, "n_cards": 31,
                              "h_cards": 62, "a_cards": 31}])
    monkeypatch.setattr(PF.pd, "read_sql", read_sql)
    k1, k2 = pd.Timestamp("2026-12-02 19:30"), pd.Timestamp("2026-12-03 00:30", tz="UTC")
    out = PF.load_league_averages(object(), [("soccer_epl", k1), ("soccer_brazil", k2), ("soccer_epl", k1),
                                             (None, k1), (np.nan, k1)])
    sql, params = seen[-1]
    assert "WITH ORDINALITY AS v(league, bf, i)" in sql and f"INTERVAL '{PF.LEAGUE_DAYS} days'" in sql
    assert params["lg"] == ["soccer_epl", "soccer_brazil"]            # sin repetidos ni ligas vacías
    assert out[("soccer_epl", k1)] == {"corners": None, "cards": (2.0, 1.0)}
    assert out[("soccer_brazil", k2.tz_localize(None))] == {"corners": (5.0, 4.0), "cards": None}
    assert PF.load_league_averages(object(), []) == {}


def test_picks_ask_each_match_for_its_league_average_and_only_the_teams_history(monkeypatch):
    from src.models import program_picks as PP
    from src.models import props_fair as PF
    asked = {}
    cols = ["date", "league", "home", "away", "home_corners", "away_corners", "home_cards", "away_cards"]
    monkeypatch.setattr(PF, "load_history", lambda engine, leagues=None, teams=None: asked.setdefault(
        "hist", (leagues, teams)) and pd.DataFrame(columns=cols))

    def avgs(engine, pairs):
        asked.setdefault("pairs", []).append(list(pairs))
        return {(str(lg), PF._naive(b)): {"corners": (5.0, 4.0), "cards": None} for lg, b in pairs}
    monkeypatch.setattr(PF, "load_league_averages", avgs)
    k = pd.Timestamp("2026-12-02 19:30", tz="UTC")
    fn = PP._props_for(object(), ["soccer_epl"], ["arsenal", "chelsea"], [("soccer_epl", k)])
    assert asked["hist"] == ([], ["arsenal", "chelsea"])                # la liga no se baja entera
    assert set(fn("arsenal", "chelsea", "soccer_epl", k)) == {"corners"}
    assert len(asked["pairs"]) == 1
    fn("arsenal", "chelsea", "soccer_epl", k + pd.Timedelta(days=1))     # uno que no venía: lo pide aparte
    assert len(asked["pairs"]) == 2
    assert fn("arsenal", "chelsea", None, k) == {}                       # sin liga, sin precio


# ── Titulares: una consulta por equipo y por corrida ─────────────────────────

def test_the_profiles_are_asked_once_per_team_in_a_run(monkeypatch):
    from src.models import lineup_alerts as LA
    calls = []

    def query(engine, teams):
        calls.append(tuple(teams))
        return {t: {"n": 15, "team": t} for t in teams if t != "sin_historia"}
    monkeypatch.setattr(LA, "_query_profiles", query)
    clock = [100.0]
    monkeypatch.setattr("time.monotonic", lambda: clock[0])
    LA.forget_profiles()
    eng = object()
    assert LA.load_profiles(eng, ["b", "a"]) == {"a": {"n": 15, "team": "a"}, "b": {"n": 15, "team": "b"}}
    got = LA.load_profiles(eng, ["a", "c", "sin_historia"])              # parlays: solo pide lo nuevo
    got["a"]["n"] = 0                                                    # quien lo use no cambia la copia
    assert LA.load_profiles(eng, ["a", "sin_historia"]) == {"a": {"n": 15, "team": "a"}}
    assert calls == [("b", "a"), ("c", "sin_historia")]
    LA.forget_profiles()                                                 # se guardó un partido terminado
    LA.load_profiles(eng, ["a"])
    clock[0] += LA.PROFILE_MEMO_S + 1                                    # un proceso largo: se vencen
    LA.load_profiles(eng, ["a"])
    LA.load_profiles(object(), ["a"])                                    # otra base
    assert calls[2:] == [("a",), ("a",), ("a",)]
    assert LA.load_profiles(eng, []) == {}
    LA.forget_profiles()


def test_saving_a_finished_match_forgets_the_profiles(monkeypatch):
    from src.features import espn_lineups as EL
    from src.models import lineup_alerts as LA
    from tests.fake_db import FakeEngine
    forgot = []
    monkeypatch.setattr(LA, "forget_profiles", lambda: forgot.append(1))
    row = {"sport_key": "soccer_epl", "kickoff": "2026-12-02T19:30:00Z", "team": "arsenal", "opponent": "chelsea",
           "is_home": True, "event_id": "1", "formation": "4-3-3", "starters": "[]", "names": "{}",
           "goals": "{}", "positions": "{}", "completed": False}
    EL.save_lineups(FakeEngine(), [row])
    assert forgot == []                                                  # la alineación de hoy: el historial no cambia
    EL.save_lineups(FakeEngine(), [row, {**row, "team": "chelsea", "completed": True}])
    assert forgot == [1]


# ── Fotos de momios: la última antes de cada análisis ────────────────────────

def test_the_latest_photo_before_each_analysis_is_the_one_the_pick_uses():
    from src.models import program_picks as PP
    rng = np.random.default_rng(3)
    k1, k2 = pd.Timestamp("2026-12-03 00:30", tz="UTC"), pd.Timestamp("2026-12-02 19:30", tz="UTC")
    run1, run2 = pd.Timestamp("2026-12-01 03:05", tz="UTC"), pd.Timestamp("2026-12-01 12:01", tz="UTC")
    snaps = pd.DataFrame([{"match": m, "kickoff": k, "captured_at": run1 - pd.Timedelta(hours=10) + pd.Timedelta(minutes=30 * j),
                           "home_odds": float(rng.uniform(1.5, 3))}
                          for m, k in (("Palmeiras vs Coritiba", k1), ("Hull City vs Nottm Forest", k2),
                                       ("Palmeiras vs Coritiba", k1 + pd.Timedelta(hours=1)))   # otra hora (±3 h)
                          for j in range(40)])
    mvs = pd.DataFrame([{"match": "palmeiras vs coritiba", "match_date": k1, "created_at": run1},
                        {"match": "palmeiras vs coritiba", "match_date": k1, "created_at": run2},
                        {"match": "hull city vs nottm forest", "match_date": k2, "created_at": run1}])
    bounds = PP.analysis_times(mvs)
    assert bounds == [run1.to_pydatetime(), run2.to_pydatetime()]       # la última fila de cada partido
    # lo que manda _SNAPS_LATEST_SQL: por partido, hora y análisis, la foto más reciente antes
    sent = pd.concat([g[(g["captured_at"] < b) & (g["captured_at"] < g["kickoff"])].nlargest(1, "captured_at")
                      for b in bounds for _, g in snaps.groupby(["match", "kickoff"])]).drop_duplicates()
    assert len(sent) < len(snaps) / 10
    full, few = PP._snap_index(snaps), PP._snap_index(sent)
    for r in mvs.sort_values("created_at").groupby("match").tail(1).to_dict("records"):
        key = PP.match_key(*r["match"].split(" vs "))
        want = PP._snap_before(full, key, r["match_date"], r["created_at"])
        assert want is not None and PP._snap_before(few, key, r["match_date"], r["created_at"]) == want
    sql = " ".join(PP._SNAPS_LATEST_SQL.split())
    assert "DISTINCT ON (match, kickoff, x.bound)" in sql and "captured_at < x.bound" in sql
    assert sql.endswith("ORDER BY match, kickoff, x.bound, captured_at DESC")
    assert PP.analysis_times(pd.DataFrame()) == []


# ── Elo: lo guardado más los partidos nuevos ─────────────────────────────────

def _games(n=400, seed=5):
    rng = np.random.default_rng(seed)
    teams = [f"t{i}" for i in range(12)]
    rows = []
    for i in range(n):
        h, a = rng.choice(teams, 2, replace=False)
        rows.append({"home_team": h, "away_team": a, "home_goals": int(rng.integers(0, 5)),
                     "away_goals": int(rng.integers(0, 4)),
                     "date": (pd.Timestamp("2026-06-01") + pd.Timedelta(days=i // 2)).date()})
    return pd.DataFrame(rows)


@pytest.fixture
def elo_db(monkeypatch):
    from src.features import elo_rating as ER
    import src.utils.model_state as MS
    db = {"games": _games(), "state": {}, "reads": []}

    def rows(extra=""):
        db["reads"].append(extra)
        g = db["games"]
        if extra:
            op, day = extra.split("date ")[1].split(" ")
            day = pd.Timestamp(day.strip("'")).date()
            g = g[g["date"] > day] if op == ">" else g[g["date"] <= day]
        return g.sort_values("date", kind="stable").reset_index(drop=True)

    def fingerprint(cut):
        g = db["games"][db["games"]["date"] <= pd.Timestamp(cut).date()]
        return len(g), str(int(pd.util.hash_pandas_object(g, index=False).astype("int64").sum()))
    monkeypatch.setattr(ER, "_rows", rows)
    monkeypatch.setattr(ER, "_fingerprint", fingerprint)
    monkeypatch.setattr(ER, "normalize_team", lambda n: n)
    monkeypatch.setattr(MS, "load_state", lambda k: db["state"].get(k))
    monkeypatch.setattr(MS, "save_state", lambda k, v, history=True: db["state"].update({k: v}) or True)
    return db


def _full(games):
    from src.features import elo_rating as ER
    return ER._play({}, games.sort_values("date", kind="stable").reset_index(drop=True))


def test_the_saved_elo_plus_the_new_matches_is_the_same_as_counting_everything(elo_db):
    from src.features import elo_rating as ER
    last = elo_db["games"]["date"].max()
    today = pd.Timestamp(last) + pd.Timedelta(days=1)
    assert ER.compute_elo(today=today) == _full(elo_db["games"])        # la primera vez, todo
    assert elo_db["reads"] == [""] and elo_db["state"][ER.STATE_KEY]["cut"] == str((today - pd.Timedelta(days=ER.SAFE_DAYS)).date())
    more = _games(30, seed=9).assign(date=lambda d: [(today + pd.Timedelta(days=i // 10)).date() for i in range(30)])
    elo_db["games"] = pd.concat([elo_db["games"], more], ignore_index=True)
    later = today + pd.Timedelta(days=4)
    assert ER.compute_elo(today=later) == _full(elo_db["games"])        # lo guardado + los nuevos: igual
    assert elo_db["reads"][-1].startswith(" AND date > ")               # solo los partidos de después
    assert ER.compute_elo(today=later) == _full(elo_db["games"])        # otra corrida el mismo día


def test_an_old_match_that_changes_makes_the_elo_count_everything_again(elo_db):
    from src.features import elo_rating as ER
    today = pd.Timestamp(elo_db["games"]["date"].max()) + pd.Timedelta(days=1)
    ER.compute_elo(today=today)
    elo_db["games"].loc[5, "home_goals"] += 3                           # un marcador viejo corregido
    assert ER.compute_elo(today=today) == _full(elo_db["games"])
    assert elo_db["reads"][-1] == ""                                    # todo otra vez
    late = elo_db["games"].iloc[[0]].assign(date=elo_db["games"]["date"].min())   # uno que llegó tarde
    elo_db["games"] = pd.concat([elo_db["games"], late], ignore_index=True)
    assert ER.compute_elo(today=today) == _full(elo_db["games"]) and elo_db["reads"][-1] == ""


def test_other_rules_or_names_do_not_use_the_saved_elo(elo_db, monkeypatch):
    from src.features import elo_rating as ER
    today = pd.Timestamp(elo_db["games"]["date"].max()) + pd.Timedelta(days=1)
    ER.compute_elo(today=today)
    elo_db["state"][ER.STATE_KEY]["version"] = "otra"                   # otra constante u otro alias
    assert ER.compute_elo(today=today) == _full(elo_db["games"]) and elo_db["reads"][-1] == ""
    monkeypatch.setattr(ER, "_version", lambda: None)                   # no se puede saber: todo, sin guardar
    elo_db["state"].clear()
    assert ER.compute_elo(today=today) == _full(elo_db["games"]) and elo_db["state"] == {}


def test_the_elo_cut_is_a_validated_date():
    from src.features import elo_rating as ER
    assert ER._cut_sql("<=", "2026-11-28") == " AND date <= '2026-11-28'"
    with pytest.raises(ValueError):
        ER._cut_sql(">", "2026-11-28'; DROP TABLE matches; --")


# ── Dashboard: "Partidos" se relee solo si algo cambió ───────────────────────

def test_past_matches_are_read_again_only_when_the_database_changed(monkeypatch):
    from dashboard import app as A
    loads, prints = [], ["h1"]
    monkeypatch.setattr(A, "_load_past_rows", lambda: loads.append(1) or [{"match": "a vs b"}])
    monkeypatch.setattr(A, "_past_print", lambda: prints[-1])
    clock = [1000.0]
    monkeypatch.setattr("time.time", lambda: clock[0])
    monkeypatch.setitem(A._PAST_CACHE, "rows", None)

    def get(url="/api/board/past"):
        with A.app.test_request_context(url):
            return A._past_rows()
    get()
    clock[0] += 360; get()                                               # la recarga sola: misma huella
    clock[0] += 900; get()
    assert len(loads) == 1
    prints.append("h2"); clock[0] += 360; get()                          # entró un resultado
    assert len(loads) == 2
    clock[0] += A.PAST_MAX_S + 1; get()                                  # 3 horas: se relee igual
    assert len(loads) == 3
    clock[0] += 60; get("/api/board/past?fresh=1")                       # el botón: pregunta, y nada cambió
    assert len(loads) == 3
    prints.append("h3"); clock[0] += 60; get("/api/board/past?fresh=1")  # el botón no espera los 5 min
    assert len(loads) == 4
    prints.append(None); clock[0] += 360; get()                          # sin huella: la copia de 5 min
    assert len(loads) == 5
    clock[0] += 60; get()
    assert len(loads) == 5
    clock[0] += 60; get("/api/board/past?fresh=1")                       # el botón sin huella: lee
    assert len(loads) == 6
    monkeypatch.setitem(A._PAST_CACHE, "rows", None)


def test_the_past_fingerprint_covers_everything_the_tab_reads():
    from dashboard import app as A
    sql = " ".join(A._PAST_PRINT_SQL.split())
    for table in ("FROM matches m", "FROM model_vs_sharp v", "FROM program_picks p", "FROM bets_history b",
                  "FROM live_scores l"):
        assert table in sql
    assert "NOW() - INTERVAL '48 hours' AND NOW()" in sql                 # un partido que empieza entra
