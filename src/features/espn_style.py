"""
src/features/espn_style.py
==========================
Cómo juega cada equipo (9-dic-26): posesión, pases, balones largos, centros,
entradas, intercepciones y despejes de cada partido, del resumen público de
ESPN (sin llave, una petición por partido).

El dueño, tras el Arsenal 2-4 Real Madrid (el programa y la lógica dijeron
«menos de 3.5 goles»): "el arsenal es un equipo que presiona muy arriba y el
madrid con mourinho juega al contragolpe ... hay equipos que juegan a
posesión, contragolpe, defensivos, pases largos, todo eso debemos de tomarlo
en cuenta". Eligió medir primero (1a), ver el estilo en el dashboard como
información (2a) y, si el choque de estilos sirve, usarlo en el programa y
en «Por lógica» (3c).

Aquí: los números de cada partido (tabla espn_style) y el perfil de cada
equipo con sus últimos partidos, comparado con su liga (style_profile). El
modelo y los picks NO lo leen: solo la tarjeta «Cómo juegan» del dashboard,
hasta que la medición diga si sirve.

ESPN no dice en qué parte de la cancha recupera cada equipo: la presión se
estima con cuántos pases deja dar al rival por cada entrada, intercepción o
falta (como el PPDA, pero en toda la cancha). Es aproximado.

Uso:
    python -m src.features.espn_style --days 4            # en seco
    python -m src.features.espn_style --days 4 --apply    # lo que corre cada noche
"""

import argparse
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
from sqlalchemy import text

from src.features.espn_history import _int
from src.utils.log import get_logger

log = get_logger(__name__)

# nombre de ESPN → columna (por equipo; en la tabla van con h_ y a_)
STATS = {
    "possessionPct": "possession", "totalPasses": "passes", "accuratePasses": "passes_ok",
    "totalLongBalls": "long_balls", "accurateLongBalls": "long_ok",
    "totalCrosses": "crosses", "accurateCrosses": "crosses_ok",
    "totalTackles": "tackles", "effectiveTackles": "tackles_ok", "interceptions": "interceptions",
    "totalClearance": "clearances", "foulsCommitted": "fouls", "totalShots": "shots",
    "shotsOnTarget": "shots_target", "blockedShots": "blocked", "wonCorners": "corners",
    "yellowCards": "yellow", "redCards": "red", "offsides": "offsides", "saves": "saves",
}
COLS = tuple(STATS.values())
FLOAT_COLS = ("possession",)

# las ligas que predecimos y las copas de Europa (el partido abierto de la
# Champions también lleva su tarjeta); el perfil se arma con todas
STYLE_SLUGS = ("eng.1", "eng.2", "esp.1", "ger.1", "ita.1", "fra.1", "ned.1", "bel.1", "por.1", "tur.1",
               "gre.1", "sco.1", "swe.1", "nor.1", "mex.1", "bra.1", "arg.1", "usa.1", "chn.1", "jpn.1",
               "uefa.champions", "uefa.europa")
CUPS = ("uefa.champions", "uefa.europa")
# Cada noche: los partidos terminados de los últimos DAILY_DAYS días que falten. Se pide el mes entero
# (lo que falta se lee aparte), así que una ventana más larga no cuesta más peticiones: 8 días
# alcanzan para ponerse al día si el evening deja de correr unos días (16-dic-26: 6 noches sin él).
DAILY_DAYS = 8
WORKERS = 4                    # peticiones a la vez (públicas, con pausa)

DDL = (
    "CREATE TABLE IF NOT EXISTS espn_style ("
    " espn_id TEXT PRIMARY KEY, slug TEXT NOT NULL, kickoff TIMESTAMPTZ NOT NULL,"
    " home_id TEXT, away_id TEXT, home_name TEXT, away_name TEXT, home_goals INT, away_goals INT, "
    + ", ".join(f"{s}_{c} {'REAL' if c in FLOAT_COLS else 'INT'}" for s in ("h", "a") for c in COLS)
    + ", fetched_at TIMESTAMPTZ DEFAULT NOW())",
    "CREATE INDEX IF NOT EXISTS espn_style_home ON espn_style (home_id, kickoff)",
    "CREATE INDEX IF NOT EXISTS espn_style_away ON espn_style (away_id, kickoff)",
)


def _num(v, col):
    if col in FLOAT_COLS:
        try:
            return float(v)
        except (TypeError, ValueError):
            return None
    return _int(v)


def parse_summary(data: dict | None, slug: str) -> dict | None:
    """Una fila de espn_style del resumen de un partido terminado, o None si
    no terminó o ESPN no trae sus pases (las ligas chicas antes de 2024-25
    solo traen tiros y córners: sin pases no hay estilo, mejor sin fila)."""
    head = ((data or {}).get("header") or {})
    comp = (head.get("competitions") or [{}])[0]
    if not comp.get("status", {}).get("type", {}).get("completed"):
        return None
    side = {t.get("homeAway"): t for t in comp.get("competitors", [])}
    box = {t.get("homeAway"): {x.get("name"): x.get("displayValue") for x in t.get("statistics", []) or []}
           for t in ((data or {}).get("boxscore") or {}).get("teams", []) or []}
    if "home" not in side or "away" not in side or not all(box.get(s, {}).get("totalPasses") for s in ("home", "away")):
        return None
    row = {"espn_id": str(head.get("id")), "slug": slug, "kickoff": comp.get("date")}
    for s, p in (("home", "h"), ("away", "a")):
        t = side[s]
        score = t.get("score")
        row[f"{s}_id"] = str(t.get("team", {}).get("id", ""))
        row[f"{s}_name"] = t.get("team", {}).get("displayName", "")
        row[f"{s}_goals"] = _int(score.get("value") if isinstance(score, dict) else score)
        for name, col in STATS.items():
            row[f"{p}_{col}"] = _num(box[s].get(name), col)
    if row["home_goals"] is None or row["away_goals"] is None or not row["kickoff"]:
        return None
    return row


def finished_ids(data: dict | None, since=None) -> list:
    """Ids de los partidos terminados de un scoreboard; con `since` (fecha UTC),
    solo los que empezaron ese día o después (el scoreboard del mes trae todo el mes)."""
    out = []
    if since is not None:
        since = pd.Timestamp(since)
        since = (since.tz_localize("UTC") if since.tzinfo is None else since.tz_convert("UTC")).normalize()
    for ev in (data or {}).get("events", []):
        c = (ev.get("competitions") or [{}])[0]
        if not (c.get("status", {}).get("type", {}).get("completed") and ev.get("id")):
            continue
        if since is not None and ev.get("date"):
            start = pd.to_datetime(ev["date"], utc=True, errors="coerce")
            if not pd.isna(start) and start < since:
                continue
        out.append(str(ev["id"]))
    return out


def fetch_rows(pairs, get=None, workers: int = WORKERS, pause: float = 0.2) -> list:
    """Filas de espn_style de [(slug, espn_id)]; un resumen que falla se salta."""
    from src.features.espn_lineups import _get

    def one(p):
        slug, eid = p
        data = _get(slug, "summary", f"event={eid}", get)
        if pause:
            time.sleep(pause)
        return parse_summary(data, slug)

    if workers <= 1:
        rows = [one(p) for p in pairs]
    else:
        with ThreadPoolExecutor(workers) as ex:
            rows = list(ex.map(one, pairs))
    return [r for r in rows if r]


# ─────────────────────────────────────────────────────────────────────────────
# El perfil de cada equipo: sus últimos partidos comparados con su liga
# ─────────────────────────────────────────────────────────────────────────────
PROFILE_N = 10                 # los últimos 10 partidos con datos (liga y copas de Europa)
PROFILE_MIN = 5                # con menos, no hay perfil
WINDOW_DAYS = 300              # lo que se lee cada noche (cubre la pausa entre temporadas)
MIN_LEAGUE_TEAMS = 6           # para comparar con la liga hacen falta varios equipos con perfil

# los números del perfil (promedio por partido; pass_acc, long_share y direct en %, ppda = pases que deja dar al rival por recuperación)
METRICS = ("possession", "passes", "pass_acc", "long_share", "crosses", "ppda", "clearances", "direct",
           "shots", "shots_against", "fouls", "cards", "corners")

# etiqueta → (texto para el dueño, regla con los z de la liga). Las mismas de la medición del 9-dic-26.
LABELS = (
    ("posesion", "Juega a la posesión", lambda z: z["possession"] >= 0.7),
    ("presion", "Presiona arriba", lambda z: z["ppda"] <= -0.5),
    ("contragolpe", "Contragolpe", lambda z: z["possession"] <= -0.5 and (z["long_share"] >= 0.3 or z["direct"] >= 0.3)),
    ("atras", "Se defiende atrás", lambda z: z["clearances"] >= 0.5 and z["possession"] <= -0.3),
    ("balon_largo", "Balón largo", lambda z: z["long_share"] >= 0.7),
    ("bandas", "Juega por las bandas", lambda z: z["crosses"] >= 0.7),
)


def team_matches(df: pd.DataFrame) -> pd.DataFrame:
    """Una fila por equipo y partido con sus números (y los del rival que
    hacen falta: los pases que le dejó dar y los tiros que le hicieron)."""
    out = []
    for me, op, home in (("h", "a", True), ("a", "h", False)):
        s = "home" if home else "away"
        x = pd.DataFrame({"team_id": df[f"{s}_id"].astype(str), "team_name": df[f"{s}_name"], "slug": df["slug"],
                          "kickoff": pd.to_datetime(df["kickoff"], utc=True)})
        g = lambda c, p=me: pd.to_numeric(df[f"{p}_{c}"], errors="coerce").astype(float)
        passes = g("passes")
        x["possession"] = g("possession")
        x["passes"] = passes
        x["pass_acc"] = 100 * g("passes_ok") / passes
        x["long_share"] = 100 * g("long_balls") / passes
        x["crosses"] = g("crosses")
        x["ppda"] = g("passes", op) / (g("tackles") + g("interceptions") + g("fouls")).clip(lower=1)
        x["clearances"] = g("clearances")
        x["direct"] = 100 * g("shots") / passes
        x["shots"] = g("shots")
        x["shots_against"] = g("shots", op)
        x["fouls"] = g("fouls")
        x["cards"] = g("yellow").fillna(0) + g("red").fillna(0)
        x["corners"] = g("corners")
        out.append(x)
    return pd.concat(out, ignore_index=True)


def profiles(df: pd.DataFrame, names: dict | None = None) -> list:
    """Filas de team_style: el promedio de los últimos PROFILE_N partidos de
    cada equipo, su liga (la de liga más frecuente en esos partidos), los z
    contra los equipos de esa liga y sus etiquetas. names: {id de ESPN:
    nombre de nuestro sistema} (espn_teams); sin él, normalize_team."""
    from src.utils.team_normalizer import normalize_team
    if df is None or df.empty:
        return []
    t = team_matches(df).sort_values("kickoff")
    last = t.groupby("team_id", sort=False).tail(PROFILE_N)
    agg = last.groupby("team_id").agg(n=("kickoff", "size"), last_match=("kickoff", "max"),
                                      espn_name=("team_name", "last"),
                                      **{m: (m, "mean") for m in METRICS})
    leagues = last[~last.slug.isin(CUPS)].groupby("team_id")["slug"].agg(lambda s: s.mode().iloc[0])
    agg["slug"] = leagues
    agg = agg[(agg.n >= PROFILE_MIN) & agg.slug.notna()]
    ref = agg.groupby("slug")[list(METRICS)].agg(["mean", "std", "size"])
    rows = []
    for tid, r in agg.iterrows():
        lg = ref.loc[r.slug]
        enough = lg[(METRICS[0], "size")] >= MIN_LEAGUE_TEAMS
        z = {m: (float((r[m] - lg[(m, "mean")]) / lg[(m, "std")])
                 if enough and pd.notna(r[m]) and pd.notna(lg[(m, "std")]) and lg[(m, "std")] > 0 else 0.0)
             for m in METRICS}
        labels = [k for k, _, rule in LABELS if enough and rule(z)]
        rows.append({"team": (names or {}).get(tid) or normalize_team(r.espn_name), "espn_id": tid,
                     "slug": r.slug, "n": int(r.n), "last_match": r.last_match.to_pydatetime(),
                     **{m: (round(float(r[m]), 1) if pd.notna(r[m]) else None) for m in METRICS},
                     **{f"z_{m}": round(z[m], 2) for m in METRICS},
                     "labels": ",".join(labels), "league_teams": int(lg[(METRICS[0], "size")])})
    # un nombre con dos ids (un club y su homónimo de otra liga): queda el de más partidos recientes
    best = {}
    for r in rows:
        if r["team"] not in best or (r["last_match"], r["n"]) > (best[r["team"]]["last_match"], best[r["team"]]["n"]):
            best[r["team"]] = r
    return list(best.values())


PROFILE_DDL = (
    "CREATE TABLE IF NOT EXISTS team_style (team TEXT PRIMARY KEY, espn_id TEXT, slug TEXT, n INT,"
    " last_match TIMESTAMPTZ, "
    + ", ".join(f"{m} REAL, z_{m} REAL" for m in METRICS)
    + ", labels TEXT, league_teams INT, updated_at TIMESTAMPTZ DEFAULT NOW())",
)
_READ_COLS = (["espn_id", "slug", "kickoff", "home_id", "away_id", "home_name", "away_name"]
              + [f"{s}_{c}" for s in ("h", "a") for c in ("possession", "passes", "passes_ok", "long_balls",
                                                          "crosses", "tackles", "interceptions", "clearances",
                                                          "fouls", "shots", "yellow", "red", "corners")])


def save_rows(rows: list, engine) -> int:
    """Upsert de filas de espn_style (crea la tabla si falta)."""
    if not rows:
        return 0
    cols = ("espn_id", "slug", "kickoff", "home_id", "away_id", "home_name", "away_name", "home_goals", "away_goals") \
        + tuple(f"{s}_{c}" for s in ("h", "a") for c in COLS)
    with engine.begin() as conn:
        for d in DDL:
            conn.execute(text(d))
        for i in range(0, len(rows), 500):
            conn.execute(text(f"""INSERT INTO espn_style ({", ".join(cols)}) VALUES ({", ".join(":" + c for c in cols)})
                                  ON CONFLICT (espn_id) DO UPDATE SET
                                  {", ".join(f"{c} = EXCLUDED.{c}" for c in cols[1:])}, fetched_at = NOW()"""),
                         [{c: r.get(c) for c in cols} for r in rows[i:i + 500]])
    return len(rows)


def refresh_profiles(engine, now=None) -> int:
    """Rehace team_style con los partidos de los últimos WINDOW_DAYS días."""
    now = pd.Timestamp(now or pd.Timestamp.now(tz="UTC"))
    df = pd.read_sql(text(f"SELECT {', '.join(_READ_COLS)} FROM espn_style WHERE kickoff >= :s AND kickoff < :n"),
                     engine, params={"s": (now - pd.Timedelta(days=WINDOW_DAYS)).to_pydatetime(),
                                     "n": now.to_pydatetime()})
    try:
        names = dict(pd.read_sql(text("SELECT espn_id, team FROM espn_teams"), engine).values)
    except Exception:
        names = {}
    rows = profiles(df, names)
    if not rows:
        return 0
    cols = tuple(rows[0].keys())
    with engine.begin() as conn:
        for d in PROFILE_DDL:
            conn.execute(text(d))
        conn.execute(text("DELETE FROM team_style"))
        conn.execute(text(f"INSERT INTO team_style ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})"),
                     rows)
    return len(rows)


def refresh_styles(engine=None, days: int = DAILY_DAYS, get=None, today=None, pause: float = 0.2) -> int:
    """Lo de cada noche: los partidos terminados de los últimos `days` días
    que falten en espn_style y luego el perfil de cada equipo. Una liga que
    falla se salta; si no se pudo leer ninguna es ERROR (llega a Telegram)."""
    from src.features.espn_lineups import _get
    if engine is None:
        from config.database import engine
    today = pd.Timestamp(today or pd.Timestamp.now(tz="UTC"))
    start = today - pd.Timedelta(days=days)
    # Por mes (YYYYMM), como espn_stats, espn_history y live_scores. Hasta el 16-dic-26 se pedía un rango
    # de días (dates=AAAAMMDD-AAAAMMDD) y ESPN lo empezó a rechazar con 400 ("Failed to get events
    # endpoint"): ninguna liga se leía y la tarjeta se quedó con lo del 9-dic. Un día suelto o un mes, sí.
    months = sorted({d.strftime("%Y%m") for d in pd.date_range(start.normalize(), today.normalize(), freq="D")})
    with engine.begin() as conn:
        for d in DDL:
            conn.execute(text(d))
        have = {r[0] for r in conn.execute(text("SELECT espn_id FROM espn_style WHERE kickoff >= :s"),
                                           {"s": (today - pd.Timedelta(days=days + 2)).to_pydatetime()}).fetchall()}
    pairs, read = [], 0
    for slug in STYLE_SLUGS:
        ok = False
        for ym in months:
            data = _get(slug, "scoreboard", f"dates={ym}&limit=500", get)
            if pause:
                time.sleep(pause)
            if data is None:
                continue
            ok = True
            pairs += [(slug, i) for i in finished_ids(data, since=start) if i not in have]
        read += ok
    pairs = list(dict.fromkeys(pairs))
    if not read:
        log.error("❌ Cómo juegan (ESPN): no se pudo leer ninguna liga — la tarjeta del dashboard se queda con lo de ayer")
        return 0
    rows = fetch_rows(pairs, get=get, pause=pause)
    save_rows(rows, engine)
    n = refresh_profiles(engine, today)
    print(f"♟️ Cómo juegan: {len(rows)} partidos nuevos con estilo ({len(pairs)} terminados, {read} ligas) · "
          f"{n} equipos con perfil")
    return len(rows)



# ─────────────────────────────────────────────────────────────────────────────
# La tarjeta «Cómo juegan» del dashboard (pura)
# ─────────────────────────────────────────────────────────────────────────────
LABEL_TEXT = {k: t for k, t, _ in LABELS}


def _side(r: dict | None) -> dict | None:
    if not r:
        return None
    labels = [x for x in str(r.get("labels") or "").split(",") if x]
    return {"n": int(r.get("n") or 0), "labels": [LABEL_TEXT[x] for x in labels if x in LABEL_TEXT],
            **{m: r.get(m) for m in METRICS}}


def style_view(home: dict | None, away: dict | None, home_name: str = "", away_name: str = "") -> dict | None:
    """Lo que muestra la tarjeta: el estilo de cada uno (etiquetas y números)
    y en qué se diferencian, en palabras. None si ninguno tiene perfil."""
    h, a = _side(home), _side(away)
    if not h and not a:
        return None
    vs = []
    if h and a:
        def cmp(m, gap, more, fmt):
            x, y = h.get(m), a.get(m)
            if x is None or y is None or abs(x - y) < gap:
                return
            top, low, tv, lv = (home_name, away_name, x, y) if x > y else (away_name, home_name, y, x)
            vs.append(more.format(top=top, low=low, tv=fmt(tv), lv=fmt(lv)))
        cmp("possession", 5, "{top} tiene más la pelota: {tv}% contra {lv}%.", lambda v: f"{v:.0f}")
        # ppda: menos pases del rival por recuperación = presiona más (va al revés)
        x, y = h.get("ppda"), a.get("ppda")
        if x is not None and y is not None and abs(x - y) >= 2:
            top, tv, lv, low = (home_name, x, y, away_name) if x < y else (away_name, y, x, home_name)
            vs.append(f"{top} presiona más: le deja al rival {tv:.0f} pases por cada balón que recupera; {low}, {lv:.0f}.")
        cmp("long_share", 4, "{top} juega más directo: {tv}% de sus pases son largos; {low}, {lv}%.", lambda v: f"{v:.0f}")
        cmp("crosses", 5, "{top} centra más: {tv} centros por partido; {low}, {lv}.", lambda v: f"{v:.0f}")
        cmp("clearances", 6, "{top} se defiende más cerca de su área: {tv} despejes por partido; {low}, {lv}.",
            lambda v: f"{v:.0f}")
    return {"home": h, "away": a, "vs": vs}


def load_cache(path: str) -> list:
    """Filas guardadas por la carga de la historia (una por línea, JSON)."""
    import json
    with open(path, encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def main():
    ap = argparse.ArgumentParser(description="Cómo juega cada equipo, de ESPN")
    ap.add_argument("--days", type=int, default=DAILY_DAYS)
    ap.add_argument("--from-cache", help="JSONL con la historia ya bajada (se guarda tal cual)")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    if a.from_cache:
        rows = load_cache(a.from_cache)
        print(f"{len(rows)} partidos en el archivo")
        if a.apply:
            from config.database import engine
            save_rows(rows, engine)
            print(f"guardados; {refresh_profiles(engine)} equipos con perfil")
        return
    if a.apply:
        refresh_styles(days=a.days)
    else:
        print("en seco: usa --apply para guardar")


if __name__ == "__main__":
    main()
