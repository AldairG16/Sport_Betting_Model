"""
src/models/logic_picks.py
=========================
Por lógica (v2.23.0, 8-dic-26). El dueño: "necesito que agreguemos una nueva pestaña muy diferente a lo que ya
tenemos, que se llame por lógica … si 2 equipos tienen muchos goles por ende meterán goles, si un equipo hace
muchos tiros de esquina por partido … tomando en cuenta a su rival, que si un equipo es muy defensivo pues no
recibe goles … sus rivalidades, historial entre ellos, pero no nos vamos a basar tanto en el mercado, le haremos
más caso a los datos, nuestras funciones, simulaciones y la lógica de un especialista".
Eligió (1a, todos los mercados, 3a, 4a, 5a): solo para ver y medir, aparte del 🎯 (no cambia cuántos hay);
todos los mercados (goles 1.5, 2.5 y 3.5, ambos anotan, ganador, doble oportunidad, córners y tarjetas); el
mercado no pesa nada en el pick; un pick por partido, el más firme; sin Telegram.

Cómo piensa, mercado por mercado:
  - Goles: lo que mete y recibe cada uno en su cancha (el local en casa y el visitante fuera, sus últimos
    VENUE_N), encogido hacia el promedio de su liga y cruzado contra el rival (ataque × defensa del otro ÷ lo
    normal de la liga). Eso pesa una cuarta parte (DATA_WEIGHT; la mitad hasta el 22-dic-26) y el resto los goles
    esperados del modelo del programa (Dixon-Coles, Elo y xG, SIN la corrección contra el mercado), con un toque de entre ellos: los goles de sus partidos,
    con más peso cuantos más partidos haya y nunca más de H2H_MAX_W.
  - Con esos goles se simula el partido (todos los marcadores, Dixon-Coles): más y menos de 1.5, 2.5 y 3.5 y
    ambos anotan. El ganador: la mitad el modelo del programa y la mitad la simulación; la doble oportunidad
    sale de ahí.
  - Córners y tarjetas: el modelo calibrado de props_fair (lo que saca y le sacan a cada uno, contra su liga)
    y el mismo toque de entre ellos (una rivalidad con muchas tarjetas sube las tarjetas). Las tarjetas, además,
    con cómo juega cada uno (10-dic-26, v2.26.0, ver CARDS_STYLE).
  - Lo normal de su liga: el mismo cálculo con dos equipos promedio de esa liga.
  - En la Champions (9-dic-26): la liga de cada uno y su Champions, aparte (ver CROSS_LEAGUES).
  - El más firme: de lo que sale FIRM_MIN de cada 100 o más (y no más de FIRM_MAX, que ya no paga nada), donde
    el partido más se sale de lo normal de su liga; si PlayDoit lo paga, a -500 o mejor. Si nada llega a
    FIRM_MIN, lo más probable.

Las casas (Pinnacle sin margen o su promedio) y el momio estimado de PlayDoit se guardan al lado solo para
comparar. Lo que ya se sabe (auditorías del 5 y 26-nov y el análisis de viabilidad del 8-dic): la lógica de
goles atina lo mismo que las casas y al momio promedio pierde 4 a 8 de cada 100 apostados; cuando se separa de
las casas por 10 o más, pierde más. Por eso es para medir: el 🎯 no cambia y nada de esto llega a Telegram.

Lecturas (plan gratis de Neon): dos veces al día (morning y evening), solo de los partidos de los próximos 3
días, con los promedios sumados en la base. Unos cientos de KB por corrida.
"""

import json
import math

import numpy as np
import pandas as pd
from sqlalchemy import text

from src.utils.log import get_logger

log = get_logger(__name__)

SNAPSHOT_HOURS = 72           # los mismos 3 días que los picks del programa
VENUE_N = 10                  # los últimos 10 del local en casa y del visitante fuera
SHRINK_N = 5                  # con pocos partidos se parece a su liga (5 partidos "de liga" de más)
# Lo que mete y recibe cada uno contra los goles del modelo (22-dic-26: de la mitad a una cuarta parte; el dueño:
# "baja los promedios de Por lógica a una cuarta parte"). El modelo ya sabe eso con un año de memoria y ajustado por
# rival (dc_mle_fitter, 22-dic-26); 10 partidos sueltos traen mucha suerte. Historia y Champions: docs/08.
DATA_WEIGHT = 0.25
MODEL_1X2_WEIGHT = 0.5        # el ganador: mitad el modelo del programa, mitad la simulación
H2H_MIN = 3                   # entre ellos cuenta con 3 partidos o más
H2H_PRIOR = 8
H2H_MAX_W = 0.25              # entre ellos nunca mueve más de una cuarta parte
VENUE_DAYS = 730
LEAGUE_DAYS = 365
MIN_LEAGUE_N = 30
DEFAULT_GOALS = (1.50, 1.20)  # sin promedio de su liga (copas): lo de una liga europea típica
FIRM_MIN, FIRM_MAX = 0.60, 0.85
MIN_ODDS = 1.20               # -500: más corto paga muy poco (el mismo tope del 🎯)
GOAL_LINES = (1.5, 2.5, 3.5)

# ── La Champions: la liga de cada uno y su Champions, aparte (9-dic-26) ──
# El dueño: "¿también en los partidos de Champions se revisa cómo andan esos equipos en liga y en Champions?";
# eligió 1. Antes, los últimos 10 en casa revolvían su liga y la Champions y se comparaban con lo normal de la
# Champions (3.7 goles por partido): en su liga meten y reciben menos, así que todo parecía cerrado (4 de los 9
# picks del 9-dic eran "menos de goles") y no sabía que Noruega u Holanda son más fáciles que la Premier (Bodø,
# PSV). Ahora cada uno se mide contra su propia liga (cuánto mejor o peor que lo normal ahí), eso se pasa a la
# Champions con lo que les ha pasado en Europa a los equipos de esa liga (LEAGUE_EUROPE) y lo que llevan en
# Europa esta temporada cuenta aparte. Ajustado (Poisson, encogido) con 1,700 partidos de Champions, Europa y
# Conference de ESPN de 2021-22 a 2024-25 y probado con 288 de Champions de 2025-26 y 2026-27 que no vio: el
# ganador atina mejor (error 1.013 → 0.938; la forma de antes no atinaba más que el promedio de la Champions) y
# los goles también (esperaba 3.10 por partido y hubo 3.57; ahora 3.58; "menos de 3.5" lo daba en 63 de cada
# 100 y pasó en 52; ahora 52). Mejor en las dos temporadas por separado (+0.12 ± 0.10 y +0.16 ± 0.16 por
# partido). Con los 45 que tienen goles del modelo, la lógica completa (mitad y mitad) no se distingue (-0.07 ±
# 0.08): son muy pocos.
CROSS_LEAGUES = ("soccer_uefa_champs_league", "soccer_uefa_europa_league", "soccer_uefa_europa_conference_league")
NOT_DOMESTIC = ("soccer_uefa_%", "soccer_fifa_%", "soccer_conmebol_%", "soccer_concacaf_%")
EUROPE_W = (0.27, 0.112, 0.326, 0.161)   # cuánto pesa: ataque en su liga, defensa en su liga, y lo mismo en Europa
# cómo les va en Europa a los de cada liga (mete, recibe) contra lo que dice su liga; 'otra': la que no seguimos
LEAGUE_EUROPE = {
    "soccer_epl": (1.290, 0.724), "soccer_spain_la_liga": (1.155, 0.859),
    "soccer_germany_bundesliga": (1.128, 0.860), "soccer_italy_serie_a": (1.097, 0.767),
    "soccer_france_ligue_one": (1.114, 0.906), "soccer_portugal_primeira_liga": (1.054, 0.983),
    "soccer_netherlands_eredivisie": (1.098, 1.027), "soccer_belgium_first_div": (0.899, 0.992),
    "soccer_turkey_super_league": (0.963, 1.222), "soccer_greece_super_league": (0.908, 1.037),
    "soccer_norway_eliteserien": (0.994, 1.120), "soccer_spl": (0.872, 1.215),
    "soccer_sweden_allsvenskan": (0.791, 1.264),
}
OTHER_LEAGUE = (0.781, 1.235)            # Ucrania, Chequia, Austria, Eslovaquia…: el programa no sigue su liga
# lo normal de cada copa por lado en 2021-25: la vara de "lo que lleva en Europa"
EUROPE_GOALS = {"soccer_uefa_champs_league": (1.727, 1.367), "soccer_uefa_europa_league": (1.656, 1.202),
                "soccer_uefa_europa_conference_league": (1.613, 1.243)}
EUROPE_NORM = (1.046, 1.044)             # el promedio de todo lo de arriba en la Champions: un partido típico = lo normal
EUROPE_K, EUROPE_AVG = 4, 1.4            # lo de Europa con 4 partidos "normales" de más
DOMESTIC_MIN = 5                         # su liga: la que más jugó en el año, con 5 partidos o más
# los 9 de Champions del 9-dic salieron con la forma de antes (revuelta): se cuentan aparte
OLD_CROSS_UNTIL = "2026-12-10"
# Las tarjetas con el estilo (10-dic-26, v2.26.0). El dueño eligió (1a) meter el estilo en los córners y las
# tarjetas de «Por lógica» para medir si le gana a las casas sin tocar el 🎯. Prueba limpia en 18 mil partidos
# (todo con lo anterior al partido, aprende en una época y se prueba en la otra, y al revés): en tarjetas las
# faltas de los dos y la posesión del visitante mejoran el cálculo en las dos direcciones; en córners no (en
# una época mejora y en la otra empeora), así que los córners quedan como estaban. Coeficientes por z del perfil
# de team_style (src/features/espn_style.py), ya pasados a su escala: en faltas, presión y posesión el z del
# estudio es 0.86, 0.63 y 0.80 veces el del perfil. El factor va topado a ±10%: en la historia, del 5 al 95 por
# ciento de los partidos queda entre 0.93 y 1.07.
CARDS_STYLE = {"home": {"fouls": 0.0198, "ppda": 0.0028, "possession": 0.0034},
               "away": {"fouls": 0.0219, "ppda": 0.0023, "possession": 0.0206}}
STYLE_CAP = (0.90, 1.10)

DDL = """
    CREATE TABLE IF NOT EXISTS logic_picks (
        id SERIAL PRIMARY KEY,
        match TEXT NOT NULL, match_date TIMESTAMPTZ NOT NULL, league TEXT, display TEXT,
        market TEXT NOT NULL, label TEXT, family TEXT,
        logic_prob NUMERIC, base_prob NUMERIC, casas_prob NUMERIC, playdoit_odds NUMERIC,
        reason TEXT, facts JSONB,
        picked_at TIMESTAMPTZ DEFAULT NOW(),
        result TEXT, profit NUMERIC, pa_paid BOOLEAN, resolved_at TIMESTAMPTZ,
        UNIQUE (match, match_date)
    )
"""
COLS = ("match", "match_date", "league", "display", "market", "label", "family", "logic_prob", "base_prob",
        "casas_prob", "playdoit_odds", "reason", "facts")


# ─────────────────────────────────────────────────────────────────────────────
# Funciones puras
# ─────────────────────────────────────────────────────────────────────────────

def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _ok_pair(x) -> bool:
    return x is not None and len(x) == 2 and all(_num(v) is not None and _num(v) > 0 for v in x)


def _shrunk(avg, n, prior: float) -> float:
    """El promedio del equipo con SHRINK_N partidos "de liga" de más: con pocos partidos, se parece a su liga."""
    n, avg = int(n or 0), _num(avg)
    if not n or avg is None:
        return prior
    return (n * avg + SHRINK_N * prior) / (n + SHRINK_N)


def data_lambdas(home_v: dict | None, away_v: dict | None, league: tuple) -> tuple | None:
    """Los goles de cada uno con los datos: lo que mete el local en casa por lo que recibe el visitante fuera,
    entre lo normal de los locales de su liga (y al revés). home_v: el local en casa {n, gf, ga}; away_v: el
    visitante fuera. None sin datos de ninguno."""
    lh, la = league
    if not (home_v or {}).get("n") and not (away_v or {}).get("n"):
        return None
    hv, av = home_v or {}, away_v or {}
    att_h = _shrunk(hv.get("gf"), hv.get("n"), lh)      # lo que mete el local en casa
    def_h = _shrunk(hv.get("ga"), hv.get("n"), la)      # lo que recibe el local en casa
    att_a = _shrunk(av.get("gf"), av.get("n"), la)      # lo que mete el visitante fuera
    def_a = _shrunk(av.get("ga"), av.get("n"), lh)      # lo que recibe el visitante fuera
    return att_h * def_a / lh, att_a * def_h / la


def season_start(now=None) -> str:
    """El 1 de julio de la temporada europea en curso."""
    t = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    return f"{t.year if t.month >= 7 else t.year - 1}-07-01"


def europe_form(rows: list | None) -> dict:
    """Lo que lleva en Europa esta temporada. rows: [{league, at_home, n, gf, ga, w, d, l}] (goles SUMADOS).
    att/def: lo que metió y recibió contra lo normal de cada partido que jugó, con EUROPE_K partidos normales de
    más (sin partidos, 1 y 1)."""
    rows = [r for r in (rows or []) if int(r.get("n") or 0) and r.get("league") in EUROPE_GOALS]
    n = sum(int(r["n"]) for r in rows)
    gf = sum(float(r["gf"] or 0) for r in rows)
    ga = sum(float(r["ga"] or 0) for r in rows)
    xf = sum(int(r["n"]) * EUROPE_GOALS[r["league"]][0 if r["at_home"] else 1] for r in rows)
    xa = sum(int(r["n"]) * EUROPE_GOALS[r["league"]][1 if r["at_home"] else 0] for r in rows)
    k = EUROPE_K * EUROPE_AVG
    out = {"n": n, "att": round((gf + k) / (xf + k), 4), "def": round((ga + k) / (xa + k), 4)}
    if n:
        out.update(gf=round(gf / n, 2), ga=round(ga / n, 2),
                   **{x: sum(int(r.get(x) or 0) for r in rows) for x in ("w", "d", "l")})
    return out


def _rel(v: dict | None, key: str, prior) -> float:
    """Cuánto mejor o peor que lo normal de su liga (1 = como el promedio)."""
    p = _num(prior)
    if not p or p <= 0:
        return 1.0
    v = v or {}
    return _shrunk(v.get(key), v.get("n"), p) / p


def cross_lambdas(home: dict, away: dict, comp: tuple) -> tuple:
    """Los goles de cada uno en la Champions (o en otra copa de CROSS_LEAGUES). home/away: {"league": su liga o
    None, "lg": (goles del local, del visitante) de su liga o None, "venue": el local en casa / el visitante
    fuera EN SU LIGA {n, gf, ga}, "europe": europe_form(...)}; comp: lo normal de la copa (local, visitante).
    Un equipo de una liga que no seguimos (Slovan, Shakhtar) va como 'otra' con su Europa."""
    def side(t):
        lg = t.get("lg") if t.get("league") and _ok_pair(t.get("lg")) else None
        f = LEAGUE_EUROPE.get(t.get("league"), OTHER_LEAGUE) if lg else OTHER_LEAGUE
        return lg, f, t.get("venue"), t.get("europe") or europe_form(None)
    hl, hf, hv, he = side(home)
    al, af, av, ae = side(away)
    w0, w1, w2, w3 = EUROPE_W
    att_h = _rel(hv, "gf", hl[0]) if hl else 1.0         # el local en casa, contra los locales de su liga
    def_h = _rel(hv, "ga", hl[1]) if hl else 1.0         # lo que recibe en casa, contra lo que meten ahí los visitantes
    att_a = _rel(av, "gf", al[1]) if al else 1.0         # el visitante fuera, contra los visitantes de su liga
    def_a = _rel(av, "ga", al[0]) if al else 1.0         # lo que recibe fuera, contra lo que meten ahí los locales
    lh = (comp[0] * att_h ** w0 * def_a ** w1 * hf[0] * af[1] * he["att"] ** w2 * ae["def"] ** w3 / EUROPE_NORM[0])
    la = (comp[1] * att_a ** w0 * def_h ** w1 * af[0] * hf[1] * ae["att"] ** w2 * he["def"] ** w3 / EUROPE_NORM[1])
    return lh, la


def h2h_weight(n) -> float:
    """Cuánto pesa entre ellos: nada con menos de H2H_MIN partidos y nunca más de H2H_MAX_W."""
    n = int(n or 0)
    return 0.0 if n < H2H_MIN else H2H_MAX_W * n / (n + H2H_PRIOR)


def nudge(value: float, h2h_avg, n) -> tuple:
    """(valor movido hacia lo de entre ellos, peso usado)."""
    w = h2h_weight(n) if _num(h2h_avg) is not None else 0.0
    return value + w * (_num(h2h_avg) - value) if w else value, w


def logic_lambdas(model_lam, data_lam, h2h_goals=None, h2h_n=0) -> tuple | None:
    """(goles del local, goles del visitante, peso de entre ellos). DATA_WEIGHT los datos y el resto el modelo;
    con uno solo, ese. Entre ellos mueve el total sin cambiar cómo se reparte."""
    if _ok_pair(model_lam) and _ok_pair(data_lam):
        lh = (1 - DATA_WEIGHT) * float(model_lam[0]) + DATA_WEIGHT * float(data_lam[0])
        la = (1 - DATA_WEIGHT) * float(model_lam[1]) + DATA_WEIGHT * float(data_lam[1])
    elif _ok_pair(model_lam):
        lh, la = float(model_lam[0]), float(model_lam[1])
    elif _ok_pair(data_lam):
        lh, la = float(data_lam[0]), float(data_lam[1])
    else:
        return None
    total, w = nudge(lh + la, h2h_goals, h2h_n)
    k = total / (lh + la)
    return lh * k, la * k, w


def score_matrix(lh: float, la: float):
    """Todos los marcadores posibles con esos goles (Dixon-Coles, el mismo rho de los picks)."""
    from src.models.asian_handicap_model import _score_matrix
    from src.models.program_picks import RHO
    m = _score_matrix(float(lh), float(la), rho=RHO)
    return m / m.sum()


def goal_key(side: str, line: float) -> str:
    """El nombre del mercado como lo cobra el programa: over25 para 2.5 y over_1.5 para las otras líneas."""
    return f"{side}25" if line == 2.5 else f"{side}_{line}"


def matrix_markets(m) -> dict:
    """{mercado: probabilidad} de la simulación: ganador, goles y ambos anotan."""
    i, j = np.indices(m.shape)
    out = {"home_win": float(m[i > j].sum()), "draw": float(m[i == j].sum()), "away_win": float(m[i < j].sum())}
    for line in GOAL_LINES:
        p = float(m[(i + j) > line].sum())
        out[goal_key("over", line)], out[goal_key("under", line)] = p, 1.0 - p
    b = float(m[(i > 0) & (j > 0)].sum())
    out["btts"], out["btts_no"] = b, 1.0 - b
    return out


def with_double_chance(p: dict) -> dict:
    """Agrega la doble oportunidad a un 1X2."""
    return {**p, "dc_1x": p["home_win"] + p["draw"], "dc_x2": p["away_win"] + p["draw"],
            "dc_12": p["home_win"] + p["away_win"]}


def blend_1x2(model: list, sim: dict) -> dict:
    """El ganador: MODEL_1X2_WEIGHT el modelo del programa y el resto la simulación."""
    raw = [MODEL_1X2_WEIGHT * float(a) + (1 - MODEL_1X2_WEIGHT) * sim[k]
           for a, k in zip(model, ("home_win", "draw", "away_win"))]
    s = sum(raw)
    return dict(zip(("home_win", "draw", "away_win"), (x / s for x in raw)))


def prop_markets(prop: str, mu: float, league_mu: float, extra_line=None) -> dict:
    """{mercado: (lógica, lo normal)} de córners o tarjetas en sus líneas de siempre y en la de las casas."""
    from src.models import props_fair as PF
    cfg = PF.PROPS[prop]
    lines = set(cfg["lines"])
    x = _num(extra_line)
    if x is not None and abs(x % 1 - 0.5) < 1e-9:      # una línea entera puede quedar en empate: no se compara
        lines.add(x)
    out = {}
    for line in sorted(lines):
        p, b = PF.prob_over(mu, line, cfg["dispersion"]), PF.prob_over(league_mu, line, cfg["dispersion"])
        out[f"{prop}_over_{line}"], out[f"{prop}_under_{line}"] = (p, b), (1.0 - p, 1.0 - b)
    return out


PROP_WORDS = {"corners": ("Córners", "córners"), "cards": ("Tarjetas", "tarjetas")}


def style_factor(prop: str, home: dict | None, away: dict | None) -> float | None:
    """Cuánto mueve el estilo las tarjetas esperadas (1.05 = 5% más), con los z de team_style de los dos; None
    si no es tarjetas o falta el perfil de alguno."""
    if prop != "cards" or not home or not away:
        return None
    eta = 0.0
    for side, t in (("home", home), ("away", away)):
        for m, b in CARDS_STYLE[side].items():
            z = _num(t.get(f"z_{m}"))
            if z is None:
                return None
            eta += b * max(-3.0, min(3.0, z))
    return max(STYLE_CAP[0], min(STYLE_CAP[1], math.exp(eta)))


def market_label(market: str, home: str, away: str) -> tuple:
    """(texto, familia) de un mercado, con los nombres de los equipos."""
    fixed = {"home_win": (f"Gana {home}", "Ganador"), "away_win": (f"Gana {away}", "Ganador"),
             "draw": ("Empate", "Ganador"),
             "dc_1x": (f"{home} o empate", "Doble oportunidad"), "dc_x2": (f"{away} o empate", "Doble oportunidad"),
             "dc_12": ("Gana cualquiera, sin empate", "Doble oportunidad"),
             "btts": ("Ambos anotan", "Ambos anotan"), "btts_no": ("No anotan ambos", "Ambos anotan")}
    if market in fixed:
        return fixed[market]
    for prop, (fam, name) in PROP_WORDS.items():
        if market.startswith(prop + "_"):
            _, side, line = market.split("_")
            return f"{'Más' if side == 'over' else 'Menos'} de {line} {name}", fam
    side = "Más" if market.startswith("over") else "Menos"
    line = 2.5 if market in ("over25", "under25") else float(market.split("_")[1])
    return f"{side} de {line} goles", "Goles"


def casas_view(r: dict, u, ratio=None) -> dict:
    """{mercado: {"casas": probabilidad sin margen, "odds": momio estimado de PlayDoit (decimal) o None,
    "estimated": sin momio real de esa línea}}. Solo para comparar: no entra al pick (el dueño, 3a)."""
    from src.models import program_picks as PP
    g = (lambda col: getattr(u, col, None) if u is not None else None)
    out = {}
    for c in PP._candidates_of(r, u, None, ratio, None) or []:
        out[c["market"]] = {"casas": c["market_prob"], "odds": c["playdoit_odds"], "estimated": False}
    for c in PP.estimated_lines(r, u, None, set(out)):
        out.setdefault(c["market"], {"casas": c["market_prob"], "odds": None, "estimated": True})
    pin = PP.fair_1x2(u) or [_num(r.get(c)) for c in ("pin_home", "pin_draw", "pin_away")]
    if pin and None not in pin:
        cons = [_num(g(c)) for c in ("consensus_home_odds", "consensus_draw_odds", "consensus_away_odds")]
        for key, (a, b) in (("dc_1x", (0, 1)), ("dc_x2", (2, 1)), ("dc_12", (0, 2))):
            odds = None
            if cons[a] and cons[b] and cons[a] > 1 and cons[b] > 1:
                # el momio de la doble oportunidad sale de los dos lados del promedio de las casas
                odds = PP.playdoit_estimate(1 / (1 / cons[a] + 1 / cons[b]), ratio)
            out[key] = {"casas": pin[a] + pin[b], "odds": odds, "estimated": False}
    for prop in PROP_WORDS:
        line = _num(g(f"{prop}_line"))
        mk = PP.devig2(g(f"{prop}_over_odds"), g(f"{prop}_under_odds"))
        if line is None or mk is None:
            continue
        for side, p in (("over", mk), ("under", 1 - mk)):
            o = _num(g(f"{prop}_{side}_odds"))
            out[f"{prop}_{side}_{line}"] = {"casas": p, "odds": o * PP.TWO_WAY_AVG_RATIO if o else None,
                                            "estimated": False}
    return out


def firmest(markets: list) -> dict:
    """El más firme (4a): de lo que sale FIRM_MIN de cada 100 o más y no pasa de FIRM_MAX (con momio de
    PlayDoit, a -500 o mejor), donde el partido más se sale de lo normal de su liga. Si nada llega a FIRM_MIN,
    lo más probable de lo que paga. markets: [{"market", "logic", "base", "odds"}]."""
    pool = [m for m in markets if m["logic"] <= FIRM_MAX and (m.get("odds") is None or m["odds"] >= MIN_ODDS)]
    firm = [m for m in pool if m["logic"] >= FIRM_MIN]
    if firm:
        return max(firm, key=lambda m: (round(m["logic"] - m["base"], 6), m["logic"], m["market"]))
    return max(pool or markets, key=lambda m: (m["logic"], m["market"]))


def h2h_facts(rows: list, home: str, away: str, before) -> dict | None:
    """Entre ellos visto desde el partido de hoy: partidos, goles, córners y tarjetas por partido."""
    from src.features.pair_history import meetings
    ms = meetings(rows, home, away, before)
    if not ms:
        return None
    n = len(ms)
    w = d = l = 0
    for m in ms:
        mine, theirs = (m["_hg"], m["_ag"]) if m["h"] == home else (m["_ag"], m["_hg"])
        w, d, l = w + (mine > theirs), d + (mine == theirs), l + (mine < theirs)
    out = {"n": n, "goals": round(sum(m["_hg"] + m["_ag"] for m in ms) / n, 2),
           "over25": sum(m["_hg"] + m["_ag"] > 2.5 for m in ms),
           "btts": sum(m["_hg"] > 0 and m["_ag"] > 0 for m in ms), "w": w, "d": d, "l": l}
    for prop in PROP_WORDS:
        vals = []
        for m in ms:
            a, b = _num(m.get(f"home_{prop}")), _num(m.get(f"away_{prop}"))
            if a is None or b is None or (prop == "corners" and a + b == 0):     # 0-0 en córners = sin dato
                continue
            vals.append(a + b)
        out[prop] = round(sum(vals) / len(vals), 2) if vals else None
        out[f"{prop}_n"] = len(vals)
    return out


def _p100(p) -> int:
    return int(round(100 * float(p)))


def _g(x) -> str:
    return f"{float(x):.1f}"


def _venue_words(name: str, v: dict | None, where: str) -> str | None:
    if not v or not v.get("n"):
        return None
    # cuántos partidos son (8-dic-26): de un equipo de copa como Slovan solo hay 2 de local guardados
    n = v["n"]
    return (f"{name} mete {_g(v['gf'])} y recibe {_g(v['ga'])} goles por partido {where} "
            f"({'su único partido' if n == 1 else f'sus últimos {n}'})")


def league_strength(factor) -> str | None:
    """'mejor' si a los de esa liga les va en Europa mejor de lo que dice su liga, 'peor' si peor, None si igual."""
    if not factor:
        return None
    k = float(factor[0]) / float(factor[1])        # lo que meten entre lo que reciben
    return "mejor" if k >= 1.2 else "peor" if k <= 0.95 else None


def _europe_words(f: dict) -> list:
    """Lo que lleva cada uno en la Champions esta temporada y cómo les va en Europa a los de su liga."""
    eu = f.get("europe")
    if not eu:
        return []
    out = []
    for name, side in ((f["home"], "home"), (f["away"], "away")):
        t = eu.get(side) or {}
        e = t.get("eur") or {}
        if e.get("n"):
            out.append(f"{name} en la {eu['comp_name']} esta temporada: ganó {e['w']}, empató {e['d']} y perdió "
                       f"{e['l']} de {e['n']} (mete {_g(e['gf'])} y recibe {_g(e['ga'])} por partido)")
        if not t.get("league"):
            out.append(f"de {name} el programa no sigue su liga: cuenta lo que lleva en Europa")
    said = []
    for word in ("mejor", "peor"):
        names = list(dict.fromkeys((eu.get(s) or {}).get("league_name") for s in ("home", "away")
                                   if (eu.get(s) or {}).get("league")
                                   and league_strength(eu[s].get("factor")) == word))
        if names:
            said.append(f"a los de {' y '.join(names)} les va {word}")
    if said:
        out.append("en Europa, " + " y ".join(said) + " de lo que dice su liga")
    return out


def reason_text(pick: dict, f: dict) -> str:
    """El por qué del pick en palabras sencillas, con los datos que lo sostienen."""
    home, away, fam, mk = f["home"], f["away"], pick["family"], pick["market"]
    hv, av = (f.get("venue") or {}).get("home"), (f.get("venue") or {}).get("away")
    h2h = f.get("h2h") or {}
    eu = f.get("europe")                       # la Champions (9-dic-26): su liga y su Champions, aparte
    at_home, away_s = ("en casa en su liga", "de visitante en su liga") if eu else ("en casa", "de visitante")
    normal = f"en la {eu['comp_name']}" if eu else "en su liga"
    parts = []
    tail = (f"{pick['label']}: {_p100(pick['logic'])} de cada 100 según la lógica "
            f"(lo normal {normal}: {_p100(pick['base'])}).")
    if fam in ("Goles", "Ambos anotan"):
        if mk.startswith("btts"):
            if hv and hv.get("n"):
                parts.append(f"{home} anotó en {hv['scored']} de sus últimos {hv['n']} {at_home} y recibió gol en "
                             f"{hv['conceded']}")
            if av and av.get("n"):
                parts.append(f"{away} anotó en {av['scored']} de sus últimos {av['n']} {away_s} y recibió gol "
                             f"en {av['conceded']}")
        else:
            parts += [x for x in (_venue_words(home, hv, at_home), _venue_words(away, av, away_s)) if x]
        parts += _europe_words(f)
        g = f.get("goals") or {}
        if g.get("logic") and g.get("base"):
            parts.append(f"simulando el partido salen {_g(sum(g['logic']))} goles; {normal} lo normal es "
                         f"{_g(sum(g['base']))}")
        if h2h.get("n", 0) >= H2H_MIN:
            parts.append(f"entre ellos: {_g(h2h['goals'])} goles por partido en {h2h['n']} partidos "
                         f"(ambos anotaron en {h2h['btts']})")
    elif fam in ("Ganador", "Doble oportunidad"):
        for name, v, where in ((home, hv, at_home), (away, av, away_s)):
            if v and v.get("n"):
                parts.append(f"{name} {where}: ganó {v['w']}, empató {v['d']} y perdió {v['l']} de sus últimos "
                             f"{v['n']}")
        parts += _europe_words(f)
        g = f.get("goals") or {}
        if g.get("logic"):
            parts.append(f"con los goles de cada uno se esperan {_g(g['logic'][0])} de {home} y "
                         f"{_g(g['logic'][1])} de {away}")
        if h2h.get("n", 0) >= H2H_MIN:
            parts.append(f"entre ellos: {home} ganó {h2h['w']}, empataron {h2h['d']} y {away} ganó {h2h['l']}")
    else:
        prop = "corners" if fam == "Córners" else "cards"
        p = (f.get("props") or {}).get(prop) or {}
        name = PROP_WORDS[prop][1]
        verb = ("saca", "le sacan") if prop == "corners" else ("ve", "su rival ve")
        for team, t in ((home, p.get("home")), (away, p.get("away"))):
            if t:
                parts.append(f"{team} {verb[0]} {_g(t[0])} {name} por partido y {verb[1]} {_g(t[1])} "
                             f"(sus últimos {t[2]})")
        if p.get("mu") is not None:
            parts.append(f"se esperan {_g(p['mu'])} {name}; en su liga lo normal es {_g(p['league_mu'])}")
        sf = p.get("style")
        if sf is not None and abs(sf - 1) >= 0.03:
            parts.append(f"por cómo juegan (las faltas que hacen y cuánto tiene la pelota el visitante) las "
                         f"tarjetas {'suben' if sf > 1 else 'bajan'} {abs(round((sf - 1) * 100))} de cada 100")
        if h2h.get(f"{prop}_n", 0) >= H2H_MIN and h2h.get(prop) is not None:
            rival = " (rivalidad)" if prop == "cards" and h2h[prop] > (p.get("league_mu") or 99) + 0.5 else ""
            parts.append(f"entre ellos salen {_g(h2h[prop])} {name} por partido en {h2h[f'{prop}_n']} "
                         f"partidos{rival}")
    text_ = "; ".join(parts)
    return (text_[:1].upper() + text_[1:] + ". " if text_ else "") + tail


def _r(x, k=4):
    return None if x is None else round(float(x), k)


def evaluate_match(r: dict, u, names: tuple, venue: dict, league_goals: dict, props: dict | None,
                   h2h: dict | None, ratio=None, keys: tuple | None = None, cross: dict | None = None,
                   styles: dict | None = None) -> dict | None:
    """El pick por lógica de un partido. r: fila de model_vs_sharp (el modelo crudo); u: upcoming_matches;
    names: (local, visitante) para mostrar; venue: {(equipo, de local): {...}}; league_goals: {liga: (local,
    visitante)}; props: {prop: {"mu", "league_mu", "home", "away"}}; keys: (local, visitante) normalizados;
    cross: en la Champions, {equipo: {"league", "lg", "home", "away", "europe"}} de cross_index (None: como antes);
    styles: {equipo: fila de team_style} (v2.26.0: las tarjetas con el estilo; None: como antes)."""
    from src.models.side_bias import program_probs
    probs = program_probs(r, None)                       # 3a: el modelo SIN la corrección contra el mercado
    model = [probs["home_win"], probs["draw"], probs["away_win"]]
    if None in model:
        return None
    h, a = keys or names
    comp = r.get("league") if r.get("league") in CROSS_LEAGUES else None
    lg = league_goals.get(r.get("league")) if r.get("league") is not None else None
    league = tuple(lg) if _ok_pair(lg) else (EUROPE_GOALS[comp] if comp else DEFAULT_GOALS)
    europe = None
    if comp and cross is not None:
        # la Champions (9-dic-26): cada uno contra su propia liga + cómo les va en Europa a los de esa liga +
        # lo que lleva en Europa esta temporada; lo que se muestra "en casa" es solo de su liga
        from dashboard.display import league_name
        ht, at = cross.get(h) or {}, cross.get(a) or {}
        home = {"league": ht.get("league"), "lg": ht.get("lg"), "venue": ht.get("home"), "europe": ht.get("europe")}
        away = {"league": at.get("league"), "lg": at.get("lg"), "venue": at.get("away"), "europe": at.get("europe")}
        hv, av = home["venue"], away["venue"]
        data = cross_lambdas(home, away, league)

        def _side(t):
            known = t.get("league") and _ok_pair(t.get("lg"))
            return {"league": t.get("league") if known else None,
                    "league_name": league_name(t["league"]) if known else "una liga que el programa no sigue",
                    "factor": list(LEAGUE_EUROPE.get(t["league"], OTHER_LEAGUE) if known else OTHER_LEAGUE),
                    "eur": t.get("europe") or europe_form(None)}
        europe = {"comp": comp, "comp_name": league_name(comp), "home": _side(home), "away": _side(away)}
    else:
        hv, av = venue.get((h, True)), venue.get((a, False))
        data = data_lambdas(hv, av, league)
    model_lam = (r.get("lam_home"), r.get("lam_away"))
    # sin goles del modelo ni historia de los equipos, los de su liga: el pick sale igual (nunca se esconde)
    fallback = None if data or _ok_pair(model_lam) else league
    lam = logic_lambdas(model_lam, data or fallback, (h2h or {}).get("goals"), (h2h or {}).get("n", 0))
    sim = matrix_markets(score_matrix(lam[0], lam[1]))
    logic = {**sim, **with_double_chance(blend_1x2(model, sim))}
    base = matrix_markets(score_matrix(*league))
    base = {**base, **with_double_chance(base)}
    pairs = {k: (logic[k], base[k]) for k in logic}
    casas = casas_view(r, u, ratio)
    pfacts = {}
    for prop, v in (props or {}).items():
        mu, wp = nudge(v["mu"], (h2h or {}).get(prop), (h2h or {}).get(f"{prop}_n", 0))
        sf = style_factor(prop, (styles or {}).get(h), (styles or {}).get(a))
        before = mu
        if sf is not None:
            mu *= sf
        line = _num(getattr(u, f"{prop}_line", None)) if u is not None else None
        pairs.update(prop_markets(prop, mu, v["league_mu"], line))
        pfacts[prop] = {"mu": round(mu, 2), "league_mu": round(v["league_mu"], 2), "h2h_w": round(wp, 3),
                        "home": v.get("home"), "away": v.get("away"),
                        # para medir (1a): cuánto movió el estilo y lo que salía sin él
                        "style": round(sf, 3) if sf is not None else None, "mu_no_style": round(before, 2)}
    markets = [{"market": k, "logic": p, "base": b, "odds": (casas.get(k) or {}).get("odds")}
               for k, (p, b) in pairs.items()]
    pick = firmest(markets)
    pick["label"], pick["family"] = market_label(pick["market"], *names)
    c = casas.get(pick["market"]) or {}
    from src.utils.min_odds import to_american
    facts = {"home": names[0], "away": names[1],
             "venue": {"home": hv, "away": av}, "league_goals": list(lg) if _ok_pair(lg) else None,
             "goals": {"model": [_r(x, 2) for x in model_lam] if _ok_pair(model_lam) else None,
                       "data": [_r(x, 2) for x in data] if data else None,
                       "logic": [_r(lam[0], 2), _r(lam[1], 2)], "base": [_r(x, 2) for x in league],
                       "h2h_w": _r(lam[2], 3),
                       # cuánto pesó "data" en este pick: los de antes del 22-dic-26 no lo traen y fueron mitad y mitad
                       "data_w": DATA_WEIGHT if data and _ok_pair(model_lam) else None},
             "model_1x2": [_r(x, 3) for x in model], "sim_1x2": [_r(sim[k], 3) for k in ("home_win", "draw", "away_win")],
             "h2h": h2h, "props": pfacts, "europe": europe,
             # [mercado, texto, familia, lógica, normal, casas, momio americano, estimado]
             "markets": sorted(([k, *market_label(k, *names), _r(p, 3), _r(b, 3),
                                 _r((casas.get(k) or {}).get("casas"), 3),
                                 to_american((casas.get(k) or {}).get("odds")) if (casas.get(k) or {}).get("odds") else None,
                                 bool((casas.get(k) or {}).get("estimated"))]
                                for k, (p, b) in pairs.items()), key=lambda x: -(x[3] - x[4]))}
    return {"market": pick["market"], "label": pick["label"], "family": pick["family"],
            "logic_prob": _r(pick["logic"]), "base_prob": _r(pick["base"]),
            "casas_prob": _r(c.get("casas")), "playdoit_odds": _r(c.get("odds")),
            "reason": reason_text(pick, facts), "facts": facts}


def build_logic(mvs: pd.DataFrame, upcoming: pd.DataFrame, venue: dict, league_goals: dict, props_for=None,
                pairs: list | None = None, ratio=None, normalize=None, names=None, cross: dict | None = None,
                styles: dict | None = None) -> list:
    """Función pura: el pick por lógica de cada partido de model_vs_sharp (su fila más reciente, sin el
    horario viejo de un reprogramado) con la última fila de upcoming_matches. props_for(home, away, league,
    kickoff) → {prop: {"mu", "league_mu", "home", "away"}}; pairs: pair_history.load_pairs(..., props=True)."""
    from src.models.program_picks import match_key
    from src.models.side_bias import drop_phantoms
    if names is None:
        from dashboard.display import team_name as names
    up = {match_key(x.home_team_norm, x.away_team_norm, normalize): x for x in upcoming.itertuples(index=False)}
    latest = {}
    order = mvs.sort_values("created_at") if "created_at" in mvs.columns else mvs
    for r in order.to_dict("records"):
        h, _, a = str(r["match"]).partition(" vs ")
        latest[(match_key(h, a, normalize), str(r["match_date"]))] = r
    rows = []
    for (key, _), r in drop_phantoms(latest).items():
        u = up.get(key)
        h, _, a = key.partition(" vs ")
        shown = (u.home_team, u.away_team) if u is not None else (names(h), names(a))
        props = props_for(h, a, r.get("league"), r["match_date"]) if props_for else None
        h2h = h2h_facts(pairs or [], h, a, r["match_date"])
        try:
            got = evaluate_match(r, u, shown, venue, league_goals, props, h2h, ratio, (h, a), cross, styles)
        except Exception as e:                  # un partido raro no tumba a los demás
            log.warning(f"⚠️  Por lógica: {r['match']} sin pick ({type(e).__name__}: {str(e)[:120]})")
            continue
        if got is None:
            continue
        rows.append({"match": r["match"], "match_date": r["match_date"], "league": r.get("league"),
                     "display": f"{u.home_team} vs {u.away_team}" if u is not None else None, **got})
    return rows


def _avg_pair(hist: list) -> list | None:
    """[a favor, en contra, partidos] de los últimos VENUE_N."""
    h = [x for x in hist if x[0] is not None and x[1] is not None][:VENUE_N]
    if not h:
        return None
    return [round(sum(x[0] for x in h) / len(h), 2), round(sum(x[1] for x in h) / len(h), 2), len(h)]


# ─────────────────────────────────────────────────────────────────────────────
# DB
# ─────────────────────────────────────────────────────────────────────────────

_MVS_SQL = """
    SELECT match, match_date, league, p_home, p_draw, p_away, pin_home, pin_draw, pin_away,
           lam_home, lam_away, p_over25, p_btts, skipped_at, created_at
    FROM model_vs_sharp
    WHERE match_date BETWEEN NOW() + INTERVAL '5 minutes' AND NOW() + make_interval(hours => :h)
"""
# los últimos VENUE_N de cada equipo de local y de visitante, sumados en la base: 2 filas por equipo
_VENUE_SQL = """
    WITH sides AS (
        SELECT LOWER(home_team) AS team, TRUE AS at_home, date, home_goals AS gf, away_goals AS ga
        FROM matches
        WHERE LOWER(home_team) = ANY(:teams) AND home_goals IS NOT NULL AND away_goals IS NOT NULL
          AND date >= CURRENT_DATE - CAST(:days AS int)
        UNION ALL
        SELECT LOWER(away_team), FALSE, date, away_goals, home_goals
        FROM matches
        WHERE LOWER(away_team) = ANY(:teams) AND home_goals IS NOT NULL AND away_goals IS NOT NULL
          AND date >= CURRENT_DATE - CAST(:days AS int)
    ), ranked AS (
        SELECT *, ROW_NUMBER() OVER (PARTITION BY team, at_home ORDER BY date DESC) AS k FROM sides
    )
    SELECT team, at_home, COUNT(*) AS n, AVG(gf) AS gf, AVG(ga) AS ga,
           SUM((gf > ga)::int) AS w, SUM((gf = ga)::int) AS d, SUM((gf < ga)::int) AS l,
           SUM((gf > 0)::int) AS scored, SUM((ga > 0)::int) AS conceded,
           SUM((gf + ga > 2)::int) AS over25, SUM((gf > 0 AND ga > 0)::int) AS btts
    FROM ranked WHERE k <= :n
    GROUP BY team, at_home
"""
_LEAGUE_SQL = """
    SELECT league, COUNT(*) AS n, AVG(home_goals) AS h, AVG(away_goals) AS a
    FROM matches
    WHERE league = ANY(:leagues) AND home_goals IS NOT NULL AND away_goals IS NOT NULL
      AND date >= CURRENT_DATE - CAST(:days AS int)
    GROUP BY league
"""


# la Champions (9-dic-26): la liga de cada uno (la que más jugó en el año) y sus últimos VENUE_N en casa y fuera
# en esa liga, sumados en la base; sin copas de selecciones ni de clubes. Solo con partidos de CROSS_LEAGUES.
_DOMESTIC_SQL = """
    WITH sides AS (
        SELECT LOWER(home_team) AS team, league, TRUE AS at_home, date, home_goals AS gf, away_goals AS ga
        FROM matches
        WHERE LOWER(home_team) = ANY(:teams) AND home_goals IS NOT NULL AND away_goals IS NOT NULL
          AND date >= CURRENT_DATE - CAST(:days AS int) AND NOT (league LIKE ANY(:cups))
        UNION ALL
        SELECT LOWER(away_team), league, FALSE, date, away_goals, home_goals
        FROM matches
        WHERE LOWER(away_team) = ANY(:teams) AND home_goals IS NOT NULL AND away_goals IS NOT NULL
          AND date >= CURRENT_DATE - CAST(:days AS int) AND NOT (league LIKE ANY(:cups))
    ), own AS (
        SELECT team, league, ROW_NUMBER() OVER (PARTITION BY team ORDER BY COUNT(*) DESC, MAX(date) DESC) AS k
        FROM sides WHERE date >= CURRENT_DATE - CAST(:ldays AS int)
        GROUP BY team, league HAVING COUNT(*) >= :min_n
    ), ranked AS (
        SELECT s.*, ROW_NUMBER() OVER (PARTITION BY s.team, s.at_home ORDER BY s.date DESC) AS k
        FROM sides s JOIN own o ON o.team = s.team AND o.league = s.league AND o.k = 1
    )
    SELECT team, league, at_home, COUNT(*) AS n, AVG(gf) AS gf, AVG(ga) AS ga,
           SUM((gf > ga)::int) AS w, SUM((gf = ga)::int) AS d, SUM((gf < ga)::int) AS l,
           SUM((gf > 0)::int) AS scored, SUM((ga > 0)::int) AS conceded,
           SUM((gf + ga > 2)::int) AS over25, SUM((gf > 0 AND ga > 0)::int) AS btts
    FROM ranked WHERE k <= :n
    GROUP BY team, league, at_home
"""
# lo que lleva cada uno en Europa esta temporada (goles SUMADOS), de local y de visitante
_EUROPE_SQL = """
    SELECT team, league, at_home, COUNT(*) AS n, SUM(gf) AS gf, SUM(ga) AS ga,
           SUM((gf > ga)::int) AS w, SUM((gf = ga)::int) AS d, SUM((gf < ga)::int) AS l
    FROM (SELECT LOWER(home_team) AS team, league, TRUE AS at_home, home_goals AS gf, away_goals AS ga
          FROM matches WHERE league = ANY(:comps) AND date >= CAST(:since AS date) AND home_goals IS NOT NULL
            AND away_goals IS NOT NULL AND LOWER(home_team) = ANY(:teams)
          UNION ALL
          SELECT LOWER(away_team), league, FALSE, away_goals, home_goals
          FROM matches WHERE league = ANY(:comps) AND date >= CAST(:since AS date) AND home_goals IS NOT NULL
            AND away_goals IS NOT NULL AND LOWER(away_team) = ANY(:teams)) x
    GROUP BY team, league, at_home
"""


def cross_index(dom: pd.DataFrame, eur: pd.DataFrame, league_goals: dict) -> dict:
    """{equipo: {"league", "lg", "home", "away", "europe"}} de _DOMESTIC_SQL y _EUROPE_SQL. Sin su liga (no la
    seguimos), league None; sin Europa, europe con 0 partidos."""
    out = {}
    v = venue_index(dom)
    for r in (dom.to_dict("records") if not dom.empty else []):
        t = out.setdefault(str(r["team"]), {})
        t["league"] = str(r["league"])
        t["lg"] = league_goals.get(str(r["league"]))
        t["home" if bool(r["at_home"]) else "away"] = v.get((str(r["team"]), bool(r["at_home"])))
    rows = {}
    for r in (eur.to_dict("records") if not eur.empty else []):
        rows.setdefault(str(r["team"]), []).append({**r, "at_home": bool(r["at_home"])})
    for team in set(out) | set(rows):
        out.setdefault(team, {})["europe"] = europe_form(rows.get(team))
    return out


def cross_teams(mvs: pd.DataFrame, normalize=None) -> list:
    """Los equipos de los partidos de CROSS_LEAGUES, con los nombres de build_logic."""
    from src.models.program_picks import match_key
    out = set()
    for r in (mvs.to_dict("records") if not mvs.empty else []):
        if r.get("league") in CROSS_LEAGUES:
            h, _, a = str(r["match"]).partition(" vs ")
            out |= set(match_key(h, a, normalize).split(" vs ", 1))
    return sorted(out)


def _cross_for(engine, mvs: pd.DataFrame, lg: dict, normalize) -> dict | None:
    """cross_index de los partidos de Champions (None sin ellos o si no se pudo leer: entonces como antes)."""
    teams = cross_teams(mvs, normalize)
    if not teams:
        return None
    try:
        dom = pd.read_sql(text(_DOMESTIC_SQL), engine, params={
            "teams": teams, "days": VENUE_DAYS, "ldays": LEAGUE_DAYS, "n": VENUE_N, "min_n": DOMESTIC_MIN,
            "cups": list(NOT_DOMESTIC)})
        eur = pd.read_sql(text(_EUROPE_SQL), engine, params={
            "teams": teams, "comps": list(CROSS_LEAGUES), "since": season_start()})
        need = sorted({str(x) for x in dom["league"]} - set(lg)) if not dom.empty else []
        if need:
            lg = {**lg, **league_index(pd.read_sql(text(_LEAGUE_SQL), engine,
                                                   params={"leagues": need, "days": LEAGUE_DAYS}))}
    except Exception as e:
        log.warning(f"⚠️  Por lógica: la Champions sin separar su liga ({type(e).__name__}: {str(e)[:120]})")
        return None
    return cross_index(dom, eur, lg)


def venue_index(df: pd.DataFrame) -> dict:
    """{(equipo, de local): {n, gf, ga, w, d, l, scored, conceded, over25, btts}} de _VENUE_SQL."""
    out = {}
    for r in (df.to_dict("records") if not df.empty else []):
        out[(str(r["team"]), bool(r["at_home"]))] = {
            "n": int(r["n"]), "gf": round(float(r["gf"]), 2), "ga": round(float(r["ga"]), 2),
            **{k: int(r[k] or 0) for k in ("w", "d", "l", "scored", "conceded", "over25", "btts")}}
    return out


def league_index(df: pd.DataFrame) -> dict:
    """{liga: (goles del local, goles del visitante)} con MIN_LEAGUE_N partidos o más."""
    return {str(r["league"]): (float(r["h"]), float(r["a"]))
            for r in (df.to_dict("records") if not df.empty else []) if int(r["n"] or 0) >= MIN_LEAGUE_N}


def _props_for(engine, teams: list, kickoffs: list):
    """fn(home, away, league, kickoff) → {prop: {"mu", "league_mu", "home", "away"}} con props_fair (lo mismo
    que usan los picks del programa) y lo que saca y le sacan a cada uno. None si no se pudo leer."""
    from src.models import props_fair as PF
    try:
        hist = PF.load_history(engine, leagues=[], teams=teams)
        avgs = PF.load_league_averages(engine, [(lg, PF._naive(k)) for lg, k in kickoffs])
    except Exception as e:
        log.warning(f"⚠️  Por lógica: córners y tarjetas sin historia ({type(e).__name__})")
        return None

    def fn(home, away, league, kickoff):
        if league is None or (isinstance(league, float) and pd.isna(league)):
            return {}
        b = PF._naive(kickoff)
        la = avgs.get((str(league), b)) or {p: None for p in PF.PROPS}
        out = {}
        for p, v in PF.match_props(hist, home, away, league, b, league_avgs=la).items():
            out[p] = {"mu": v["mu"], "league_mu": v["league_mu"],
                      "home": _avg_pair(PF.team_history(hist, home, p, b)),
                      "away": _avg_pair(PF.team_history(hist, away, p, b))}
        return out
    return fn


_STYLE_SQL = "SELECT team, labels, z_fouls, z_ppda, z_possession FROM team_style WHERE team = ANY(:teams)"


def _styles_for(engine, teams: list) -> dict | None:
    """{equipo: fila de team_style} (v2.26.0). None si la tabla no existe todavía o no se pudo leer: las
    tarjetas salen como antes."""
    try:
        df = pd.read_sql(text(_STYLE_SQL), engine, params={"teams": list(teams)})
    except Exception as e:
        log.warning(f"⚠️  Por lógica: sin el estilo de los equipos ({type(e).__name__})")
        return None
    return {r["team"]: r for r in df.to_dict("records")}


def _ensure(conn) -> None:
    conn.execute(text(DDL))


def _upsert(conn, rows: list) -> None:
    """Un partido ya cobrado o ya empezado no se toca."""
    for i in range(0, len(rows), 100):
        part = rows[i:i + 100]
        values, params = [], {}
        for k, r in enumerate(part):
            values.append("(" + ", ".join(f"CAST(:{c}{k} AS jsonb)" if c == "facts" else f":{c}{k}"
                                          for c in COLS) + ")")
            params.update({f"{c}{k}": (json.dumps(r[c], ensure_ascii=False) if c == "facts" else r[c]) for c in COLS})
        sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in COLS if c not in ("match", "match_date"))
        conn.execute(text(f"""
            INSERT INTO logic_picks ({", ".join(COLS)}) VALUES {", ".join(values)}
            ON CONFLICT (match, match_date) DO UPDATE SET {sets}, picked_at = NOW(),
                result = NULL, profit = NULL, pa_paid = NULL, resolved_at = NULL
            WHERE logic_picks.result IS NULL AND logic_picks.match_date > NOW()
        """), params)


def snapshot_logic(hours: int = SNAPSHOT_HOURS, engine=None) -> int:
    """Guarda el pick por lógica de los partidos de las próximas `hours` horas (morning y evening). Un partido
    ya empezado no se toca: con la hora del sistema o, si es más temprana, con la de ESPN."""
    if engine is None:
        from config.database import engine
    from src.features.pair_history import load_pairs
    from src.models import program_picks as PP
    from src.utils.team_normalizer import normalize_team
    try:
        mvs = pd.read_sql(text(_MVS_SQL), engine, params={"h": hours})
        if mvs.empty:
            return 0
        up = pd.read_sql(text(PP._UPCOMING_SQL), engine, params={"h": hours})
        leagues, teams = PP.props_scope(mvs, normalize_team)
        venue = venue_index(pd.read_sql(text(_VENUE_SQL), engine,
                                        params={"teams": teams, "days": VENUE_DAYS, "n": VENUE_N}))
        lg = league_index(pd.read_sql(text(_LEAGUE_SQL), engine, params={"leagues": leagues, "days": LEAGUE_DAYS}))
        props_for = _props_for(engine, teams, list(zip(mvs["league"], mvs["match_date"])))
        keys = {PP._row_key(r, normalize_team) for r in mvs.to_dict("records")}
        pairs = load_pairs(engine, [tuple(k.split(" vs ", 1)) for k in keys], props=True)
        cross = _cross_for(engine, mvs, lg, normalize_team)
        styles = _styles_for(engine, teams)
        rows = build_logic(mvs, up, venue, lg, props_for, pairs, PP._ratio(engine), normalize_team, cross=cross,
                           styles=styles)
        now = pd.Timestamp.now(tz="UTC")
        early = PP.started_early(engine, normalize_team, now)
        frozen = [r for r in rows if PP._row_key(r, normalize_team) in early]
        rows = [r for r in rows if PP._row_key(r, normalize_team) not in early]
        if not rows:
            return 0
        from src.models import style_watch as SW
        tags = SW.tag_rows(rows, styles, lambda r: PP._row_key(r, normalize_team))
        with engine.begin() as conn:
            _ensure(conn)
            _upsert(conn, rows)
            SW.save_tags(conn, tags)          # el estilo de antes del partido, para la vigilancia (v2.26.0)
    except Exception as e:
        log.error(f"❌ Picks por lógica no guardados: {type(e).__name__}: {str(e)[:200]}")
        return 0
    fams = pd.Series([r["family"] for r in rows]).value_counts().to_dict()
    print(f"🧠 Picks por lógica: {len(rows)} partidos ("
          + ", ".join(f"{k} {v}" for k, v in fams.items()) + ")"
          + (f" · {len(frozen)} ya empezaron según ESPN (sin tocar)" if frozen else ""))
    return len(rows)


def resolve_logic(engine=None) -> dict:
    """Cobra los picks por lógica ya jugados con la misma función que las apuestas (stake 1, al momio estimado
    de PlayDoit, con su pago anticipado). Sin momio, el resultado cuenta y el dinero no. Sin datos a los
    SHADOW_STALE_DAYS días quedan 'stale'."""
    if engine is None:
        from config.database import engine
    from src.models.program_picks import _with_early_payout
    from src.models.save_bets import SHADOW_STALE_DAYS, _preload_matches, plan_shadow_resolutions
    with engine.begin() as conn:
        _ensure(conn)
    pending = pd.read_sql(text("""
        SELECT id, match, match_date, market, league, playdoit_odds FROM logic_picks
        WHERE result IS NULL AND match_date < NOW() - INTERVAL '3 hours'
    """), engine)
    if pending.empty:
        return {"pending": 0, "resolved": 0}
    no_price = set(pending.loc[pending["playdoit_odds"].isna(), "id"])
    priced = pending.assign(odds=pending["playdoit_odds"].astype(float).fillna(2.0))
    plan = plan_shadow_resolutions(priced, _preload_matches(pending["match_date"]))
    plan = _with_early_payout(engine, plan, priced, " (por lógica)")
    for p in plan:
        if p["id"] in no_price:
            p["profit"] = None
    with engine.begin() as conn:
        if plan:
            conn.execute(text("""
                UPDATE logic_picks SET result = :result, profit = :profit, pa_paid = :pa_paid, resolved_at = NOW()
                WHERE id = :id AND result IS NULL
            """), plan)
        stale = conn.execute(text(f"""
            UPDATE logic_picks SET result = 'stale', resolved_at = NOW()
            WHERE result IS NULL AND match_date < NOW() - INTERVAL '{SHADOW_STALE_DAYS} days'
        """)).rowcount
    print(f"🧠 Picks por lógica cobrados: {len(plan)}/{len(pending)}"
          + (f", {stale} sin datos → stale" if stale else ""))
    return {"pending": int(len(pending)), "resolved": len(plan), "stale": int(stale or 0)}
