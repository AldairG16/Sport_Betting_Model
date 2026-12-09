"""
src/features/pair_history.py
============================
Entre ellos (v2.22.0, 7-dic-26). El dueño: "necesito que aprendas a analizar encuentros entre rivales, cómo
les va con ciertos equipos, cantidad de goles que hay cada vez que se enfrentan, … cómo les va de visitante o
de local … en qué campeonato se enfrentan". Se midió en 133 mil partidos (2012-26, 992 combinaciones de
entre ellos, por liga, cancha, goleadores y temporada en curso) y nada de entre ellos le gana a los momios:
las casas ya lo cuentan. Por eso esto es solo información (el dashboard y una línea en Telegram) y el pick
no cambia; el modelo dejó de mezclar sus goles (prediction_pipeline) y src/models/h2h_watch.py vigila cada
semana si alguna señal empieza a ganarle al mercado.

Todos los partidos entre los dos (de liga en `matches` y de copa en `espn_matches`; los amistosos se ven
pero no cuentan), desde el punto de vista del partido de hoy: cuántos ganó cada uno y cuántos empataron,
los de la cancha de hoy, los goles, más de 2.5, ambos anotan y el último.

Fuga del propio partido (lección de 7-dic-26, docs/15): `matches.date` es la medianoche del día del partido.
Con "antes de la hora del partido" un partido ya jugado se cuenta en su propio historial (en el estudio dio
efectos falsos de ±11 de cada 100). Aquí solo cuenta lo jugado GAP horas o más antes: dos equipos no se
enfrentan dos veces en día y medio.

Funciones puras; las consultas son load_pairs (Telegram) y las de dashboard/app.py.
"""

import math

import pandas as pd
from sqlalchemy import text

GAP = pd.Timedelta(hours=36)
MIN_LINE = 3                # Telegram: la línea sale con 3 partidos o más
LAST_N = 5
DUP_WINDOW = pd.Timedelta(days=1)


def _ts(v) -> pd.Timestamp | None:
    try:
        t = pd.Timestamp(v)
    except (TypeError, ValueError):
        return None
    if pd.isna(t):
        return None
    return t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")


def _int(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if math.isfinite(f) else None


def cutoff(before) -> pd.Timestamp:
    """Lo que cuenta como historial de un partido que empieza en `before`."""
    return _ts(before) - GAP


def meetings(rows: list, home: str, away: str, before) -> list:
    """Los partidos entre los dos jugados antes del corte, sin repetir el mismo partido de dos fuentes (±1 día)
    y sin amistosos, del más nuevo al más viejo. rows: dicts con date, h, a, home_goals, away_goals y, si los
    hay, label/league y kind."""
    b, pair = cutoff(before), {home, away}
    out = []
    for m in sorted(rows, key=lambda r: _ts(r.get("date")) or pd.Timestamp.min.tz_localize("UTC"), reverse=True):
        d = _ts(m.get("date"))
        hg, ag = _int(m.get("home_goals")), _int(m.get("away_goals"))
        if d is None or hg is None or ag is None or {m.get("h"), m.get("a")} != pair or d >= b:
            continue
        if m.get("kind") == "amistoso":
            continue
        if any(abs(d - x["_d"]) <= DUP_WINDOW for x in out):       # el mismo partido en liga y en ESPN
            continue
        out.append({**m, "_d": d, "_hg": hg, "_ag": ag})
    return out


def summary(rows: list, home: str, away: str, before, names=None) -> dict | None:
    """El resumen de entre ellos visto desde el partido de hoy (home de local). None sin ningún partido.
    names: función para mostrar el nombre del equipo (dashboard.display.team_name)."""
    if names is None:
        from dashboard.display import team_name as names
    ms = meetings(rows, home, away, before)
    if not ms:
        return None
    w = d = l = 0
    here = {"n": 0, "w": 0, "d": 0, "l": 0}
    gh = ga = over = btts = 0
    comps = {}
    for m in ms:
        mine, theirs = (m["_hg"], m["_ag"]) if m["h"] == home else (m["_ag"], m["_hg"])
        res = "w" if mine > theirs else ("d" if mine == theirs else "l")
        w, d, l = w + (res == "w"), d + (res == "d"), l + (res == "l")
        if m["h"] == home:                                  # en la cancha de hoy
            here["n"] += 1
            here[res] += 1
        gh, ga = gh + mine, ga + theirs
        over += mine + theirs > 2.5
        btts += mine > 0 and theirs > 0
        label = str(m.get("label") or m.get("league") or "").strip()
        if label:
            comps[label] = comps.get(label, 0) + 1
    n = len(ms)
    last = ms[0]
    return {"n": n, "since": int(ms[-1]["_d"].year), "home": names(home), "away": names(away),
            "w": w, "d": d, "l": l, "here": here,
            "goals": round((gh + ga) / n, 1), "goals_home": round(gh / n, 1), "goals_away": round(ga / n, 1),
            "over25": over, "btts": btts,
            "competitions": [{"name": k, "n": v} for k, v in sorted(comps.items(), key=lambda kv: -kv[1])[:3]],
            "last": {"date": last["_d"].isoformat(), "match": f"{names(last['h'])} vs {names(last['a'])}",
                     "score": f"{last['_hg']}-{last['_ag']}",
                     "league": str(last.get("label") or last.get("league") or "")}}


def _won(name: str, k: int) -> str:
    return f"{name} ganó {k}" if k else f"{name} no ganó ninguno"


def result_words(s: dict) -> str:
    """'Dortmund ganó 13, empataron 5 y Augsburg ganó 4'."""
    draws = f"empataron {s['d']}" if s["d"] else "ningún empate"
    return f"{_won(s['home'], s['w'])}, {draws} y {_won(s['away'], s['l'])}"


def telegram_line(s: dict | None) -> str | None:
    """Una línea para el mensaje del partido; None con menos de MIN_LINE partidos."""
    if not s or s["n"] < MIN_LINE:
        return None
    import html
    return (f"🤝 Entre ellos: {html.escape(result_words(s))} ({s['n']} partidos desde {s['since']}) · "
            f"{s['goals']:g} goles por partido · ambos anotaron en {s['btts']} · <i>solo información</i>")


# ─── consultas ───────────────────────────────────────────────────────────────

def _pairs_sql(table: str, cols: str, h: str, a: str, k: int) -> str:
    values = ", ".join(f"(:h{i}, :a{i})" for i in range(k))
    return f"""
        WITH p(h, a) AS (VALUES {values})
        SELECT {cols} FROM {table} m JOIN p
          ON ({h} = p.h AND {a} = p.a) OR ({h} = p.a AND {a} = p.h)
        WHERE m.home_goals IS NOT NULL AND m.away_goals IS NOT NULL"""


_MATCH_PROPS = (", m.home_corners, m.away_corners, m.home_yellow + COALESCE(m.home_red, 0) AS home_cards, "
                "m.away_yellow + COALESCE(m.away_red, 0) AS away_cards")
_ESPN_PROPS = ", m.home_corners, m.away_corners, m.home_cards, m.away_cards"


def load_pairs(engine, pairs: list, props: bool = False) -> list:
    """Todos los partidos (liga y copa) de esas parejas [(home, away)] en minúsculas. Una consulta por tabla:
    pocas filas por pareja (la de más, ~60). props (8-dic-26, «Por lógica»): también los córners y las
    tarjetas de cada partido (home_corners, away_corners, home_cards, away_cards; tarjetas = amarillas +
    rojas, como props_fair)."""
    pairs = sorted({(str(h).lower(), str(a).lower()) for h, a in pairs if h and a})
    if not pairs:
        return []
    p = {}
    for i, (h, a) in enumerate(pairs):
        p[f"h{i}"], p[f"a{i}"] = h, a
    rows = pd.read_sql(text(_pairs_sql(
        "matches", "m.date, m.league, LOWER(m.home_team) AS h, LOWER(m.away_team) AS a, m.home_goals, m.away_goals"
        + (_MATCH_PROPS if props else ""),
        "LOWER(m.home_team)", "LOWER(m.away_team)", len(pairs))), engine, params=p).to_dict("records")
    try:
        cups = pd.read_sql(text(_pairs_sql(
            "espn_matches", "m.kickoff AS date, m.competition AS league, m.kind, m.home AS h, m.away AS a, "
            "m.home_goals, m.away_goals" + (_ESPN_PROPS if props else ""), "m.home", "m.away", len(pairs))),
            engine, params=p).to_dict("records")
    except Exception as e:
        if "does not exist" not in str(e):           # la tabla nace con la primera carga de copas
            raise
        cups = []
    from dashboard.display import league_name
    for r in rows:
        r["label"] = league_name(r.get("league")) if r.get("league") else ""
    for r in cups:
        r["label"] = r.get("league") or ""
    return rows + cups      # meetings() quita el mismo partido de las dos fuentes
