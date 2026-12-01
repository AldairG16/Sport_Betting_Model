"""
src/features/espn_lineups.py
============================
Alineaciones de ESPN (API pública, gratis, sin key) → tabla `lineups`
(20-oct-26).

ESPN publica los 11 titulares, la formación y, al terminar, los goles de cada
jugador (`/summary?event=`). Para un partido por jugar aparecen ~1 h antes del
kickoff. Se usan para dos cosas:
  - historial (partidos terminados): quién es titular habitual y quién es el
    goleador de cada equipo (`backfill_lineups`, weekly);
  - partidos por empezar (`capture_upcoming`, closing cada 30 min): con quién
    sale cada equipo, para las alertas de src/models/lineup_alerts.py.

Medido el 20-oct en 4,389 partidos de 2024-26: el momio de CIERRE ya cuenta
las bajas (al local con 2+ titulares fuera la casa le dio 3 pt de más). Lo que
queda por medir es si una casa como PlayDoit tarda en ajustar después de que
sale la alineación.

Los nombres se guardan con normalize_team; en un partido por jugar, con los
nombres y la hora del sistema.

Posición de cada titular (26-nov-26, peso de cada jugador): ESPN dice dónde
juega cada titular (G portero, CD/LB/RB defensa, M medio, F delantero…). Se
guarda en `positions` ({id: posición}) para saber cuál es la defensa titular
de cada equipo y si hoy falta o se movió (src/models/lineup_alerts.py). La
historia ya guardada sin posición la llena fill_positions (weekly): solo los
últimos partidos de cada equipo, que es lo que usa el perfil.

Emparejamiento estricto (23-oct-26): el de Kalshi sumaba el parecido de los
dos nombres y una palabra larga compartida contaba como nombre igual. El
23-oct la alineación de Gimnasia Mendoza vs Platense se guardó también como
la de Gimnasia LP vs Sarmiento ("gimnasia" = "gimnasia", Platense ~
Sarmiento 0.26: suma 1.26) y el dueño recibió avisos de 8 y 9 titulares
fuera que eran de otro partido; en el historial había 9 partidos de
Argentina guardados con el equipo equivocado. Ahora cada nombre tiene que
parecerse por separado (MIN_SIDE_SCORE), las palabras que comparten clubes
distintos (central, independiente, gimnasia…) no bastan, y cada partido de
ESPN va a un solo partido del sistema y viceversa (assign_events).
"""

import json
from datetime import datetime, timedelta, timezone

import pandas as pd
from sqlalchemy import text

from src.utils.log import get_logger

log = get_logger(__name__)

BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/{what}"
HEADERS = {"User-Agent": "SportBettingModel/1.0"}
TABLE = "lineups"
UNNAMED_RETRY_DAYS = 3      # partido terminado sin su resultado en matches todavía: se reintenta
MIN_SIDE_SCORE = 0.75       # parecido mínimo de CADA nombre (local y visitante)
KICK_WINDOW_S = 90 * 60     # inicio de ESPN contra el del sistema
# palabras que comparten clubes distintos: no alcanzan para decir "es el mismo"
GENERIC_WORDS = {"central", "independiente", "estudiantes", "gimnasia", "racing", "atletico", "athletic",
                 "deportivo", "sporting", "united", "union", "olympique", "dynamo", "dinamo", "rapid",
                 "borussia", "wanderers", "rovers", "albion", "county", "academico", "nacional",
                 "universidad", "america", "santa", "saint", "inter"}
DDL = f"""
    CREATE TABLE IF NOT EXISTS {TABLE} (
        id BIGSERIAL PRIMARY KEY,
        sport_key TEXT NOT NULL,
        kickoff TIMESTAMPTZ NOT NULL,
        team TEXT NOT NULL,
        opponent TEXT NOT NULL,
        is_home BOOLEAN NOT NULL,
        event_id TEXT,
        formation TEXT,
        starters JSONB NOT NULL,
        names JSONB,
        goals JSONB,
        positions JSONB,
        completed BOOLEAN NOT NULL DEFAULT FALSE,
        captured_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        UNIQUE (sport_key, kickoff, team)
    )
"""
ALTER = f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS positions JSONB"
POSITIONS_PER_TEAM = 20     # partidos terminados de cada equipo que fill_positions completa (el perfil usa 15)


def espn_leagues() -> dict:
    """sport_key → slug de ESPN (una sola fuente: el backfill de resultados)."""
    from scripts.backfill_espn_results import ESPN_LEAGUES
    return dict(ESPN_LEAGUES)


def _get(slug: str, what: str, query: str, get=None):
    """JSON de ESPN o None. `get` inyectable para los tests."""
    if get is None:
        import requests
        get = requests.get
    try:
        r = get(BASE.format(slug=slug, what=what) + "?" + query, headers=HEADERS, timeout=20)
        if r.status_code != 200:
            return None
        return r.json()
    except Exception as e:
        log.warning(f"⚠️  ESPN {slug} {what}: {type(e).__name__}: {str(e)[:120]}")
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Funciones puras
# ─────────────────────────────────────────────────────────────────────────────

def parse_scoreboard(data: dict | None) -> list:
    """Eventos del scoreboard: id, inicio, local, visitante, terminado."""
    out = []
    for e in (data or {}).get("events", []):
        comp = (e.get("competitions") or [{}])[0]
        teams = {c.get("homeAway"): c.get("team", {}).get("displayName") for c in comp.get("competitors", [])}
        if not teams.get("home") or not teams.get("away") or not e.get("date"):
            continue
        # el partido de estrellas (MLS vs Liga MX) no es de ningún equipo nuestro
        if any("all star" in str(teams[s]).lower() or "all-star" in str(teams[s]).lower() for s in ("home", "away")):
            continue
        out.append({"event": str(e.get("id")), "kick": pd.Timestamp(e["date"]).to_pydatetime(),
                    "home": teams["home"], "away": teams["away"],
                    "completed": bool(e.get("status", {}).get("type", {}).get("completed"))})
    return out


def parse_summary(data: dict | None) -> dict | None:
    """{"home"|"away": {"starters", "names", "goals", "formation", "positions"}}
    o None si todavía no hay 11 titulares de cada lado (alineación sin
    publicar). positions: {id: posición de ESPN} de los titulares."""
    out = {}
    for r in (data or {}).get("rosters", []):
        side = r.get("homeAway")
        roster = r.get("roster") or []
        starters = [str(p["athlete"]["id"]) for p in roster if p.get("starter") and p.get("athlete")]
        if side not in ("home", "away") or len(starters) < 11:
            return None
        goals = {}
        for p in roster:
            g = next((s.get("value") for s in p.get("stats", []) if s.get("name") == "totalGoals"), 0)
            if p.get("athlete") and g:
                goals[str(p["athlete"]["id"])] = int(g)
        positions = {str(p["athlete"]["id"]): (p.get("position") or {}).get("abbreviation")
                     for p in roster if p.get("starter") and p.get("athlete")
                     and (p.get("position") or {}).get("abbreviation")}
        out[side] = {"starters": starters,
                     "names": {str(p["athlete"]["id"]): p["athlete"].get("displayName")
                               for p in roster if p.get("athlete")},
                     "goals": goals, "formation": r.get("formation"), "positions": positions}
    return out if {"home", "away"} <= set(out) else None


def name_score(a: str, b: str) -> float:
    """Parecido de dos nombres de equipo (0-1): igual, una palabra propia de
    5+ letras contenida en el otro ("sarmiento" en "sarmiento junin"), o el
    parecido de las letras. Las palabras genéricas no cuentan como propias."""
    import difflib
    a, b = str(a or "").lower(), str(b or "").lower()
    if a == b:
        return 1.0
    own = (lambda name, other: any(len(w) >= 5 and w not in GENERIC_WORDS and w in other.split()
                                   for w in name.split()))
    if own(a, b) or own(b, a):
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def pair_score(home: str, away: str, h: str, a: str) -> float | None:
    """Parecido de un partido con otro (suma de los dos nombres) o None si
    alguno de los dos nombres no se parece (MIN_SIDE_SCORE)."""
    sh, sa = name_score(home, h), name_score(away, a)
    return sh + sa if min(sh, sa) >= MIN_SIDE_SCORE else None


def system_names(event: dict, candidates: list) -> tuple | None:
    """(local, visitante) con los nombres de `matches` del partido de ESPN, o
    None. candidates: [(fecha, local, visitante)] de la liga. Misma fecha ±1
    día y los dos nombres parecidos (pair_score); si dos partidos se parecen
    casi igual, no se adivina."""
    from src.utils.team_normalizer import normalize_team
    h, a = normalize_team(event["home"]), normalize_team(event["away"])
    day = pd.Timestamp(event["kick"]).date()
    scored = sorted(((sc, ch, ca) for d, ch, ca in candidates
                     if abs((pd.Timestamp(d).date() - day).days) <= 1
                     for sc in [pair_score(h, a, ch, ca)] if sc is not None), reverse=True)
    if not scored or (len(scored) > 1 and scored[0][0] - scored[1][0] < 0.3):
        return None
    return scored[0][1], scored[0][2]


def assign_events(sport_key: str, events: list, fixtures: list, window_s: int = KICK_WINDOW_S) -> dict:
    """{id de ESPN: (local, visitante, inicio)} con los partidos del sistema
    (fixtures: [(liga, local, visitante, inicio)]): misma liga, inicio a
    ±window_s (90 min de base), los dos nombres parecidos, y cada partido de
    ESPN con un solo partido del sistema y viceversa (gana el más parecido)."""
    from src.utils.team_normalizer import normalize_team
    pairs = []
    for ev in events:
        eh, ea = normalize_team(ev["home"]), normalize_team(ev["away"])
        for lg, h, a, k in fixtures:
            if lg != sport_key or abs((pd.Timestamp(k) - pd.Timestamp(ev["kick"])).total_seconds()) > window_s:
                continue
            sc = pair_score(eh, ea, h, a)
            if sc is not None:
                pairs.append((sc, ev["event"], (h, a, k)))
    out, taken = {}, set()
    for sc, eid, fx in sorted(pairs, key=lambda x: -x[0]):
        if eid in out or fx[:2] in taken:
            continue
        out[eid] = fx
        taken.add(fx[:2])
    return out


def lineup_rows(sport_key: str, event: dict, summary: dict, home: str, away: str, kick) -> list:
    """Dos filas (una por equipo) para la tabla."""
    rows = []
    for side, team, opp in (("home", home, away), ("away", away, home)):
        s = summary[side]
        rows.append({"sport_key": sport_key, "kickoff": kick, "team": team, "opponent": opp,
                     "is_home": side == "home", "event_id": event["event"], "formation": s["formation"],
                     "starters": json.dumps(s["starters"]), "names": json.dumps(s["names"], ensure_ascii=False),
                     "goals": json.dumps(s["goals"]), "positions": json.dumps(s.get("positions") or {}),
                     "completed": bool(event["completed"])})
    return rows


# ─────────────────────────────────────────────────────────────────────────────
# DB
# ─────────────────────────────────────────────────────────────────────────────

def save_lineups(engine, rows: list) -> int:
    """Upsert: una alineación por partido y equipo; la del partido terminado
    (con goles) reemplaza a la previa."""
    # la columna de posiciones nace aquí (cada closing pasa por aquí, aunque no haya filas):
    # el perfil y los picks la leen después
    with engine.begin() as conn:
        conn.execute(text(DDL))
        conn.execute(text(ALTER))
    if not rows:
        return 0
    with engine.begin() as conn:
        for r in rows:
            conn.execute(text(f"""
                INSERT INTO {TABLE} (sport_key, kickoff, team, opponent, is_home, event_id, formation,
                                     starters, names, goals, positions, completed)
                VALUES (:sport_key, :kickoff, :team, :opponent, :is_home, :event_id, :formation,
                        CAST(:starters AS jsonb), CAST(:names AS jsonb), CAST(:goals AS jsonb),
                        CAST(:positions AS jsonb), :completed)
                ON CONFLICT (sport_key, kickoff, team) DO UPDATE SET
                    starters = EXCLUDED.starters, names = EXCLUDED.names, goals = EXCLUDED.goals,
                    positions = EXCLUDED.positions,
                    formation = EXCLUDED.formation, completed = EXCLUDED.completed,
                    event_id = EXCLUDED.event_id, captured_at = NOW()
                WHERE NOT {TABLE}.completed
            """), r)
    if any(r.get("completed") for r in rows):     # cambió el historial de titulares: perfiles de nuevo
        from src.models.lineup_alerts import forget_profiles
        forget_profiles()
    return len(rows)


def _days(start, end):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def backfill_lineups(days: int = 10, leagues: dict | None = None, engine=None, get=None,
                     verbose: bool = True) -> int:
    """Partidos TERMINADOS de los últimos `days` días: titulares y goles, para
    saber quién es titular habitual y quién es el goleador. Se salta los que
    ya están guardados como terminados."""
    from src.utils.team_normalizer import normalize_team
    if engine is None:
        from config.database import engine
    leagues = leagues or espn_leagues()
    today = datetime.now(timezone.utc).date()
    with engine.begin() as conn:
        conn.execute(text(DDL))
        conn.execute(text(ALTER))
        have = {r[0] for r in conn.execute(text(
            f"SELECT DISTINCT event_id FROM {TABLE} WHERE completed AND event_id IS NOT NULL"))}
    months = sorted({d.strftime("%Y%m") for d in _days(today - timedelta(days=days), today)})
    saved, unnamed = 0, 0
    for sport_key, slug in leagues.items():
        # nombres del sistema: los de `matches` (canónicos), para que el
        # historial de un equipo se encuentre con el nombre de upcoming_matches
        with engine.connect() as conn:
            cands = [(r[0], r[1], r[2]) for r in conn.execute(text("""
                SELECT date, LOWER(home_team), LOWER(away_team) FROM matches
                WHERE league = :lg AND date >= CURRENT_DATE - :d
            """), {"lg": sport_key, "d": days + 2}).fetchall()]
        rows = []
        for ym in months:
            for ev in parse_scoreboard(_get(slug, "scoreboard", f"dates={ym}", get)):
                if (not ev["completed"] or ev["event"] in have
                        or ev["kick"].date() < today - timedelta(days=days)):
                    continue
                names = system_names(ev, cands)
                if names is None:
                    # recién jugado: su resultado todavía no está en matches; se
                    # reintenta en la próxima corrida en vez de guardarlo con el
                    # nombre de ESPN (que partía la historia del equipo, 23-oct-26)
                    if ev["kick"].date() >= today - timedelta(days=UNNAMED_RETRY_DAYS):
                        continue
                    unnamed += 1
                    names = (normalize_team(ev["home"]), normalize_team(ev["away"]))
                summ = parse_summary(_get(slug, "summary", f"event={ev['event']}", get))
                if summ:
                    rows += lineup_rows(sport_key, ev, summ, names[0], names[1], ev["kick"])
        saved += save_lineups(engine, rows)
    if verbose:
        print(f"📋 Alineaciones (historial ESPN): {saved // 2} partidos nuevos en {len(leagues)} ligas"
              + (f" ({unnamed} sin su partido en matches: nombre de ESPN)" if unnamed else ""))
    return saved


_NO_POSITIONS_SQL = f"""
    SELECT DISTINCT sport_key, event_id FROM (
        SELECT sport_key, event_id, positions,
               ROW_NUMBER() OVER (PARTITION BY team ORDER BY kickoff DESC) AS rn
        FROM {TABLE} WHERE completed AND event_id IS NOT NULL
    ) x
    WHERE rn <= :n AND positions IS NULL
"""


def fill_positions(engine=None, per_team: int = POSITIONS_PER_TEAM, leagues: dict | None = None, get=None,
                   workers: int = 4, verbose: bool = True) -> int:
    """La posición de los titulares de los partidos TERMINADOS ya guardados sin
    ella (26-nov-26): solo los últimos `per_team` de cada equipo, que es lo que
    usa el perfil (team_profile). Una consulta a ESPN por partido; si ESPN ya
    no lo da, se guarda {} para no volver a pedirlo. Devuelve los equipo-partido
    completados."""
    from concurrent.futures import ThreadPoolExecutor
    if engine is None:
        from config.database import engine
    leagues = leagues or espn_leagues()
    with engine.begin() as conn:
        conn.execute(text(DDL))
        conn.execute(text(ALTER))
        todo = [(r[0], str(r[1])) for r in conn.execute(text(_NO_POSITIONS_SQL), {"n": per_team}).fetchall()
                if r[0] in leagues]
    if not todo:
        return 0

    def one(item):
        sport_key, eid = item
        return item, parse_summary(_get(leagues[sport_key], "summary", f"event={eid}", get))
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        got = list(ex.map(one, todo))
    filled = 0
    with engine.begin() as conn:
        for (sport_key, eid), summ in got:
            for side, is_home in (("home", True), ("away", False)):
                pos = (summ or {}).get(side, {}).get("positions") or {}
                n = conn.execute(text(f"""
                    UPDATE {TABLE} SET positions = CAST(:p AS jsonb)
                    WHERE sport_key = :s AND event_id = :e AND is_home = :h AND positions IS NULL
                """), {"p": json.dumps(pos), "s": sport_key, "e": eid, "h": is_home}).rowcount
                filled += n if pos else 0
    if verbose:
        print(f"📋 Alineaciones: posición de los titulares en {filled} equipo-partidos "
              f"({len(todo)} partidos revisados en ESPN)")
    return filled


def capture_upcoming(window_min: tuple = (5, 80), engine=None, get=None) -> list:
    """Alineaciones publicadas de los partidos del sistema que arrancan en la
    ventana (minutos). Devuelve las filas guardadas."""
    if engine is None:
        from config.database import engine
    leagues = espn_leagues()
    now = datetime.now(timezone.utc)
    lo, hi = now + timedelta(minutes=window_min[0]), now + timedelta(minutes=window_min[1])
    with engine.connect() as conn:
        fixtures = [(r[0], r[1], r[2], r[3]) for r in conn.execute(text("""
            SELECT DISTINCT sport_key, home_team_norm, away_team_norm, match_date
            FROM upcoming_matches WHERE match_date BETWEEN :lo AND :hi
        """), {"lo": lo, "hi": hi}).fetchall() if r[0] in leagues]
    rows = []
    for sport_key in sorted({f[0] for f in fixtures}):
        slug = leagues[sport_key]
        events = []
        for day in {lo.date(), hi.date(), (lo - timedelta(days=1)).date()}:   # ESPN usa su propia fecha
            events += parse_scoreboard(_get(slug, "scoreboard", f"dates={day:%Y%m%d}", get))
        uniq = {ev["event"]: ev for ev in events
                if lo - timedelta(minutes=90) <= ev["kick"] <= hi + timedelta(minutes=90)}
        for eid, m in assign_events(sport_key, list(uniq.values()), fixtures).items():
            summ = parse_summary(_get(slug, "summary", f"event={eid}", get))
            if summ:
                rows += lineup_rows(sport_key, uniq[eid], summ, m[0], m[1], m[2])
    save_lineups(engine, rows)
    return rows


def identity_problems(rows: list, min_rows: int = 4, max_shared: int = 3) -> dict:
    """Alineaciones guardadas con el partido o el equipo equivocado (23-oct-26):
    shared_events = el mismo partido de ESPN guardado en más de un partido del
    sistema; foreign = alineaciones (terminadas o por jugar) que comparten
    max_shared o menos titulares con las terminadas de su equipo (con min_rows
    o más).
    rows: [{id, event_id, sport_key, kickoff, team, opponent, completed, starters}]."""
    by_event = {}
    for r in rows:
        if r.get("event_id"):
            # los equipos guardados con ese partido de ESPN: más de dos = está en
            # más de un partido (el mismo guardado antes del inicio con la hora del
            # sistema y ya terminado con la de ESPN no es un error)
            by_event.setdefault(str(r["event_id"]), set()).add((r["sport_key"], r["team"]))
    shared = sorted(e for e, teams in by_event.items() if len(teams) > 2)
    done, by_team = {}, {}
    for r in rows:
        by_team.setdefault(r["team"], []).append(r)
        if r.get("completed"):
            done.setdefault(r["team"], []).append(r)
    foreign = []
    for team, rs in by_team.items():
        for r in rs:
            others = [o for o in done.get(team, []) if o["id"] != r["id"]]
            if len(others) < min_rows - 1:
                continue
            pool = {p for o in others for p in (o["starters"] or [])}
            if len(set(r["starters"] or []) & pool) <= max_shared:
                foreign.append(r["id"])
    return {"shared_events": shared, "foreign": sorted(foreign)}


def load_identity_rows(engine) -> list:
    with engine.connect() as conn:
        if conn.execute(text(f"SELECT to_regclass('{TABLE}')")).scalar() is None:
            return []
        rows = conn.execute(text(
            f"SELECT id, event_id, sport_key, kickoff, team, opponent, completed, starters FROM {TABLE}")).mappings().all()
    load = (lambda v: v if isinstance(v, list) else json.loads(v or "[]"))
    return [{**dict(r), "starters": load(r["starters"])} for r in rows]
