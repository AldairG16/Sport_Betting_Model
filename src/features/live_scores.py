"""
src/features/live_scores.py
===========================
Marcadores del día desde ESPN (24-oct-26, a pedido del dueño: "también
quiero ver si se ganó o perdió").

El marcador oficial entra a `matches` en la noche (evening y late_results):
durante el día, los partidos que ya empezaron salían en el dashboard con ⏳.
Cada closing (cada 30 min) lee de ESPN (gratis, sin créditos) el marcador de
los partidos del sistema que empezaron en las últimas horas y lo guarda en
`live_scores`, aparte: `matches` y la liquidación oficial no cambian. El
dashboard muestra el marcador ("en vivo" o "final") y, con el final, si el
pick se ganó o se perdió, como resultado provisional (con la misma regla de
liquidación, save_bets.resolve_market) hasta que la noche lo confirma.

El emparejamiento es el estricto de las alineaciones (espn_lineups.assign_events).

5-nov-26 (v2.8.0), la hora real de inicio: el 1-nov The Odds API tenía
Panathinaikos–AEK y Vancouver–Seattle 1-1.5 h más tarde de lo real y el
closing siguió rehaciendo su pick con momios EN JUEGO (el sistema creía que
faltaba). Cada closing guarda también la hora de ESPN de los partidos que
empiezan en las próximas AHEAD_H horas (`espn_kickoffs`): el pick y el parlay
quedan fijos a la más temprana de las dos (program_picks.started_early).

26-oct-26, el dueño: "¿por qué solo los de hoy tienen tarjetas y córners y
los de ayer no? ni los del pasado". `matches` no los trae en MLS, Liga MX,
Argentina, Brasil, Noruega, Suecia, Japón, China ni la Champions (football-data
no los publica) y en las ligas grandes llegan con días de atraso. ESPN sí, en
todas sus ligas: backfill_finals guarda el final de los partidos ya jugados
(evening, últimos 3 días; la primera carga desde septiembre) con los nombres de
`matches`, y el dashboard los usa donde `matches` no los tiene
(board.fill_from_espn).
"""

from datetime import datetime, timedelta, timezone

import pandas as pd
from sqlalchemy import text

from src.utils.log import get_logger

log = get_logger(__name__)

TABLE = "live_scores"
DDL = f"""
    CREATE TABLE IF NOT EXISTS {TABLE} (
        sport_key TEXT NOT NULL,
        kickoff TIMESTAMPTZ NOT NULL,
        home TEXT NOT NULL,
        away TEXT NOT NULL,
        home_goals INT, away_goals INT,
        home_corners INT, away_corners INT,
        home_cards INT, away_cards INT,
        status TEXT,
        clock TEXT,
        espn_id TEXT,
        fetched_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        home_max_lead INT, away_max_lead INT,
        PRIMARY KEY (sport_key, kickoff, home)
    )
"""
# v2.9.0 (6-nov-26): la ventaja más grande de cada equipo durante el partido,
# para liquidar el Pago Anticipado de PlayDoit (src/models/early_payout.py)
ALTERS = ("ALTER TABLE live_scores ADD COLUMN IF NOT EXISTS home_max_lead INT",
          "ALTER TABLE live_scores ADD COLUMN IF NOT EXISTS away_max_lead INT")
SCORE_COLS = ("home_goals", "away_goals", "home_corners", "away_corners", "home_cards", "away_cards",
              "status", "clock", "home_max_lead", "away_max_lead")
POSTPONED = "postponed"     # ESPN lo da por terminado sin jugarse (9-nov-26): sin marcador
POSTPONED_TEXT = "se pospuso"
LOOKBACK_H = 6              # partidos que empezaron en las últimas horas
# 17-nov-26: la hora de ESPN de los que empiezan en las próximas AHEAD_H, emparejada a ±KICKS_WINDOW_S. El
# 8-nov The Odds API tenía Iraklis–Panathinaikos a las 18:00 y empezó a las 15:30 (2.5 h antes). Con 3 h y el
# ±90 min de las alineaciones no se emparejó: el closing rehízo su pick con momios en juego hasta las 17:33 y el
# 🎯 de Panathinaikos (ganó 2-1) se volvió "Menos de 3.5". Con 6 h alcanza un inicio hasta ~5.5 h antes de lo
# que dice el sistema; los nombres se siguen pidiendo parecidos y los mismos dos equipos no juegan dos veces en
# 6 h. Los marcadores siguen con la hora del sistema y sus ±90 min.
AHEAD_H = 6
KICKS_WINDOW_S = 6 * 3600
KICK_DIFF_MIN = 5           # más diferencia que esto con la hora del sistema se avisa en el log

# La hora de inicio de ESPN de cada partido del sistema (kickoff = la del
# sistema, upcoming_matches.match_date; home/away = sus nombres).
KICKOFFS_TABLE = "espn_kickoffs"
KICKOFFS_DDL = f"""
    CREATE TABLE IF NOT EXISTS {KICKOFFS_TABLE} (
        sport_key TEXT NOT NULL,
        kickoff TIMESTAMPTZ NOT NULL,
        home TEXT NOT NULL,
        away TEXT NOT NULL,
        espn_kickoff TIMESTAMPTZ NOT NULL,
        espn_id TEXT,
        fetched_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (sport_key, kickoff, home)
    )
"""


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def parse_live(data: dict | None) -> list:
    """Función pura: los partidos de un scoreboard que ya empezaron, con su
    marcador, córners y tarjetas (amarilla o roja = 1, como PlayDoit) y si
    terminó ('final') o sigue ('live'). Desde v2.9.0 también la ventaja más
    grande de cada equipo (early_payout.max_leads; None si los goles no dan
    el marcador). Desde el 9-nov-26, el que ESPN da por terminado sin jugarse
    (pospuesto o cancelado) sale como POSTPONED, sin marcador."""
    from src.models.early_payout import max_leads
    out = []
    for ev in (data or {}).get("events", []):
        c = (ev.get("competitions") or [{}])[0]
        st = (c.get("status") or ev.get("status") or {}).get("type", {})
        if st.get("state") not in ("in", "post"):
            continue
        side = {t.get("homeAway"): t for t in c.get("competitors", [])}
        if "home" not in side or "away" not in side or not ev.get("date"):
            continue
        if st.get("state") == "post" and not st.get("completed"):
            # Pospuesto o cancelado (9-nov-26): ESPN lo da por terminado sin
            # jugarse ("Postponed", 0-0). Se guardaba 'live' 0-0: el dashboard
            # lo mostraba en vivo, y el horario viejo de Nacional vs Académico
            # de Viseu (7-nov) pasó por la fecha que vale de un reprogramado
            # (rescheduled.void_rescheduled): se anuló el partido real del 8.
            out.append({"event": str(ev.get("id")), "kick": pd.Timestamp(ev["date"]).to_pydatetime(),
                        "status": POSTPONED, "clock": POSTPONED_TEXT,
                        "home": side["home"].get("team", {}).get("displayName", ""),
                        "away": side["away"].get("team", {}).get("displayName", ""),
                        **{col: None for col in SCORE_COLS if col not in ("status", "clock")}})
            continue
        details = c.get("details") or []
        cards = {}
        for d in details:
            kind = str(d.get("type", {}).get("text", ""))
            if "Yellow" in kind or "Red" in kind:
                tid = str(d.get("team", {}).get("id", ""))
                cards[tid] = cards.get(tid, 0) + 1
        row = {"event": str(ev.get("id")), "kick": pd.Timestamp(ev["date"]).to_pydatetime(),
               "status": "final" if st.get("completed") else "live",
               "clock": st.get("shortDetail") or st.get("detail") or ""}
        for s in ("home", "away"):
            t = side[s]
            score = t.get("score")
            stats = {x.get("name"): x.get("displayValue") for x in t.get("statistics", []) or []}
            tid = str(t.get("team", {}).get("id", ""))
            row.update({s: t.get("team", {}).get("displayName", ""),
                        f"{s}_goals": _int(score.get("value") if isinstance(score, dict) else score),
                        f"{s}_corners": _int(stats.get("wonCorners")),
                        f"{s}_cards": cards.get(tid, 0) if details else None})
        if row["home_goals"] is None or row["away_goals"] is None:
            continue
        row["home_max_lead"], row["away_max_lead"] = max_leads(
            details, str(side["home"].get("team", {}).get("id", "")), row["home_goals"], row["away_goals"])
        out.append(row)
    return out


def capture_live_scores(engine=None, get=None, now=None) -> int:
    """Closing: guarda el marcador de ESPN de los partidos del sistema que
    empezaron en las últimas LOOKBACK_H horas y la hora de inicio de ESPN de
    esos y de los que empiezan en las próximas AHEAD_H (espn_kickoffs).
    Devuelve cuántos marcadores guardó."""
    from src.features.espn_lineups import _get, assign_events, espn_leagues, parse_scoreboard
    if engine is None:
        from config.database import engine
    now = now or datetime.now(timezone.utc)
    leagues = espn_leagues()
    with engine.connect() as conn:
        fixtures = [(r[0], r[1], r[2], r[3]) for r in conn.execute(text("""
            SELECT DISTINCT sport_key, home_team_norm, away_team_norm, match_date FROM upcoming_matches
            WHERE match_date BETWEEN :a AND :b
        """), {"a": now - timedelta(hours=LOOKBACK_H), "b": now + timedelta(hours=AHEAD_H)}).fetchall()
            if r[0] in leagues]
    if not fixtures:
        return 0
    begun = [f for f in fixtures if pd.Timestamp(f[3]) <= pd.Timestamp(now)]   # con la hora del sistema
    rows, kicks, read, asked = [], [], 0, 0
    for sport_key in sorted({f[0] for f in fixtures}):
        live, events = [], []
        days = {pd.Timestamp(f[3]).tz_convert("UTC").date() for f in fixtures if f[0] == sport_key}
        for day in days | {d - timedelta(days=1) for d in days}:       # ESPN usa su propia fecha
            asked += 1
            data = _get(leagues[sport_key], "scoreboard", f"dates={day:%Y%m%d}", get)
            if data is not None:
                read += 1
            live += parse_live(data)
            events += parse_scoreboard(data)
        uniq = {e["event"]: e for e in live}
        for eid, (h, a, k) in assign_events(sport_key, list(uniq.values()), begun).items():
            e = uniq[eid]
            rows.append({"sport_key": sport_key, "kickoff": k, "home": h, "away": a, "espn_id": eid,
                         **{c: e.get(c) for c in SCORE_COLS}})
        every = {e["event"]: e for e in events}
        for eid, (h, a, k) in assign_events(sport_key, list(every.values()), fixtures, KICKS_WINDOW_S).items():
            kicks.append({"sport_key": sport_key, "kickoff": k, "home": h, "away": a,
                          "espn_kickoff": every[eid]["kick"], "espn_id": eid})
    if asked and not read:
        log.error("❌ Marcadores del día (ESPN): no respondió ninguna liga — el dashboard se queda con ⏳")
        return 0
    _save(engine, rows)
    _save_kicks(engine, kicks)
    for d in kick_differences(kicks):
        log.warning(f"⏰ {d['home']} vs {d['away']}: ESPN dice {d['espn_kickoff']:%d-%m %H:%M} UTC y el sistema "
                    f"{d['kickoff']:%H:%M} — el pick y el parlay quedan fijos a la más temprana")
    final = sum(1 for r in rows if r["status"] == "final")
    off = sum(1 for r in rows if r["status"] == POSTPONED)
    print(f"⚽ Marcadores del día (ESPN): {len(rows)} partidos ({final} terminados, {len(rows) - final - off} en juego"
          + (f", {off} pospuesto{'s' if off != 1 else ''}" if off else "") + f") · hora de ESPN de {len(kicks)}")
    return len(rows)


def kick_differences(kicks: list) -> list:
    """Función pura: los partidos cuya hora de ESPN se separa de la del
    sistema más de KICK_DIFF_MIN minutos."""
    return [k for k in kicks
            if abs((pd.Timestamp(k["espn_kickoff"]) - pd.Timestamp(k["kickoff"])).total_seconds()) > KICK_DIFF_MIN * 60]


def _save_kicks(engine, kicks: list) -> None:
    if not kicks:
        return
    with engine.begin() as conn:
        conn.execute(text(KICKOFFS_DDL))
        conn.execute(text(f"""
            INSERT INTO {KICKOFFS_TABLE} (sport_key, kickoff, home, away, espn_kickoff, espn_id)
            VALUES (:sport_key, :kickoff, :home, :away, :espn_kickoff, :espn_id)
            ON CONFLICT (sport_key, kickoff, home) DO UPDATE SET
                away = EXCLUDED.away, espn_kickoff = EXCLUDED.espn_kickoff, espn_id = EXCLUDED.espn_id,
                fetched_at = NOW()
        """), kicks)


def _save(engine, rows: list) -> None:
    if not rows:
        return
    rows = [{**{c: None for c in SCORE_COLS}, **r} for r in rows]
    with engine.begin() as conn:
        conn.execute(text(DDL))
        for sql in ALTERS:
            conn.execute(text(sql))
        conn.execute(text(f"""
            INSERT INTO {TABLE} (sport_key, kickoff, home, away, home_goals, away_goals, home_corners,
                                 away_corners, home_cards, away_cards, status, clock, espn_id,
                                 home_max_lead, away_max_lead)
            VALUES (:sport_key, :kickoff, :home, :away, :home_goals, :away_goals, :home_corners,
                    :away_corners, :home_cards, :away_cards, :status, :clock, :espn_id,
                    :home_max_lead, :away_max_lead)
            ON CONFLICT (sport_key, kickoff, home) DO UPDATE SET
                away = EXCLUDED.away, home_goals = EXCLUDED.home_goals, away_goals = EXCLUDED.away_goals,
                home_corners = EXCLUDED.home_corners, away_corners = EXCLUDED.away_corners,
                home_cards = EXCLUDED.home_cards, away_cards = EXCLUDED.away_cards,
                status = EXCLUDED.status, clock = EXCLUDED.clock, espn_id = EXCLUDED.espn_id,
                home_max_lead = COALESCE(EXCLUDED.home_max_lead, {TABLE}.home_max_lead),
                away_max_lead = COALESCE(EXCLUDED.away_max_lead, {TABLE}.away_max_lead),
                fetched_at = NOW()
        """), rows)


def final_rows(sport_key: str, events: list, candidates: list, have: set, start) -> list:
    """Función pura: las filas de live_scores de los partidos TERMINADOS de un
    scoreboard (parse_live) desde `start`, con los nombres de `matches`
    (candidates: [(fecha, local, visitante)], espn_lineups.system_names: misma
    fecha ±1 día y los dos nombres parecidos). Sin su partido en matches no se
    guarda (no se inventan nombres); have: los de ESPN ya guardados."""
    from src.features.espn_lineups import system_names
    out = []
    for e in events:
        if e["status"] != "final" or e["event"] in have or pd.Timestamp(e["kick"]).date() < start:
            continue
        names = system_names(e, candidates)
        if names is None:
            continue
        out.append({"sport_key": sport_key, "kickoff": e["kick"], "home": names[0], "away": names[1],
                    "espn_id": e["event"], **{c: e.get(c) for c in SCORE_COLS}})
    return out


def backfill_finals(days: int = 3, engine=None, get=None, since=None) -> int:
    """Evening: el final de ESPN (marcador, córners y tarjetas) de los partidos
    ya jugados de los últimos `days` días (o desde `since`) que todavía no
    están en live_scores. Una llamada por liga y mes. Devuelve cuántos guardó."""
    from src.features.espn_lineups import _get, espn_leagues
    if engine is None:
        from config.database import engine
    today = datetime.now(timezone.utc).date()
    start = pd.Timestamp(since).date() if since else today - timedelta(days=days)
    with engine.begin() as conn:
        conn.execute(text(DDL))
        have = {r[0] for r in conn.execute(text(f"""
            SELECT espn_id FROM {TABLE} WHERE status = 'final' AND espn_id IS NOT NULL""")).fetchall()}
    months = sorted({(start + timedelta(days=i)).strftime("%Y%m") for i in range((today - start).days + 1)})
    rows, asked, read = [], 0, 0
    for sport_key, slug in espn_leagues().items():
        with engine.connect() as conn:
            cands = [(r[0], r[1], r[2]) for r in conn.execute(text("""
                SELECT date, LOWER(home_team), LOWER(away_team) FROM matches
                WHERE league = :lg AND date >= CAST(:s AS date) - 2 AND home_goals IS NOT NULL
            """), {"lg": sport_key, "s": start}).fetchall()]
        if not cands:
            continue
        for ym in months:
            asked += 1
            data = _get(slug, "scoreboard", f"dates={ym}", get)
            if data is not None:
                read += 1
            rows += final_rows(sport_key, parse_live(data), cands, have, start)
    if asked and not read:
        log.error("❌ Córners y tarjetas (ESPN): no respondió ninguna liga")
        return 0
    _save(engine, rows)
    print(f"⚽ Córners y tarjetas (ESPN): {len(rows)} partidos terminados nuevos desde {start}")
    return len(rows)


def provisional_result(market: str, score: dict, odds=None) -> tuple[str | None, float | None]:
    """Función pura: (resultado, ganancia por unidad) del pick con el marcador
    final de ESPN, con la misma regla de liquidación (save_bets.resolve_market).
    Sin momio de PlayDoit la ganancia es None (como en program_picks)."""
    from src.models.save_bets import resolve_market
    if not market or score.get("home_goals") is None or score.get("away_goals") is None:
        return None, None
    row = {"home_goals": score["home_goals"], "away_goals": score["away_goals"],
           "home_corners": score.get("home_corners"), "away_corners": score.get("away_corners"),
           "home_yellow": score.get("home_cards"), "away_yellow": score.get("away_cards"),
           "home_red": 0 if score.get("home_cards") is not None else None,
           "away_red": 0 if score.get("away_cards") is not None else None}
    try:
        price = float(odds) if odds is not None and not pd.isna(odds) else None
    except (TypeError, ValueError):
        price = None
    try:
        outcome, profit = resolve_market(market, row, price or 2.0, 1.0)
    except (TypeError, ValueError, KeyError):
        return None, None
    if outcome == "unresolved":
        return None, None
    return outcome, (round(float(profit), 2) if price else None)


# Lo que ya no cambia con el partido en juego (v2.18.0, 27-nov-26, el dueño eligió F1:
# Marítimo 0-2 al 87' seguía con ⏳ en "Más de 1.5 goles", que ya se había cumplido).
# Solo goles: un gol más nunca deshace un "más de" ni un "ambos anotan" ganado, ni
# salva un "menos de" o un "no anotan ambos" perdido.
WON_FOR_GOOD = ("over25", "over_1.5", "over_3.5", "btts")
LOST_FOR_GOOD = ("under25", "under_1.5", "under_3.5", "btts_no")


def decided_result(market: str, score: dict, odds=None) -> tuple[str | None, float | None]:
    """Función pura: (resultado, ganancia por unidad) del pick que ya se decidió
    con el partido en juego (WON_FOR_GOOD ganado, LOST_FOR_GOOD perdido), con la
    regla de liquidación; (None, None) si todavía puede cambiar."""
    if market not in WON_FOR_GOOD + LOST_FOR_GOOD:
        return None, None
    outcome, profit = provisional_result(market, {"home_goals": score.get("home_goals"),
                                                  "away_goals": score.get("away_goals")}, odds)
    if (market in WON_FOR_GOOD and outcome == "win") or (market in LOST_FOR_GOOD and outcome == "loss"):
        return outcome, profit
    return None, None
