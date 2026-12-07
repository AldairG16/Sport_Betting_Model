"""
src/models/h2h_watch.py
=======================
Entre ellos, vigilado cada semana (v2.22.0, 7-dic-26).

El dueño pidió analizar los duelos entre rivales ("cómo les va con ciertos equipos, cantidad de goles que hay
cada vez que se enfrentan…"). En 133 mil partidos (2012-26) ninguna señal de entre ellos le ganó a los momios:
las casas ya la cuentan. Aprobó (7-dic, "el 1, 2 y 3"): quitar del modelo el 15% de goles de entre ellos,
mostrarlo como información (src/features/pair_history.py) y VIGILAR cada semana si alguna señal empieza a
ganarle al mercado. Esto es lo tercero: solo mide, no cambia ningún pick.

Las cinco señales, con los partidos que el programa analizó (model_vs_sharp, con pick o sin él) desde SINCE:
  - domina: el que ganó 60 de cada 100 o más de 5+ partidos entre ellos → a que gana;
  - bestia negra: el no favorito (menos de 35 de cada 100) que ganó la mitad o más de 4+ → a que gana;
  - maldición: el favorito (60 o más) que ganó 25 de cada 100 o menos de 4+ → a que no gana;
  - goleadores: 3.25+ goles por partido en 4+ → más de 2.5;
  - cerrados: 2 goles o menos por partido en 4+ → menos de 2.5.
Cada una se compara con lo que decían las casas sin margen (Pinnacle en 1X2; el mercado de goles en más/menos)
y con lo que deja apostando 50 a cada uno al momio PROMEDIO de las casas (el más parecido a PlayDoit). Entre
ellos cuenta solo lo jugado 36 h o más antes (pair_history.GAP: `matches.date` es la medianoche y el propio
partido se colaba).

Veredicto por señal: con MIN_N partidos o más, "a favor" si gana más de lo que decían las casas Y deja dinero
al precio promedio, los dos más allá del azar (Z, corregido por mirar cinco a la vez). Entonces llega un aviso
por Telegram, una vez. Mientras no, el reporte semanal dice cómo va cada una en una línea.
"""

import math

import pandas as pd
from sqlalchemy import text

from src.models.favourite_watch import _money, _stats
from src.utils.log import get_logger

log = get_logger(__name__)

STATE_KEY = "h2h_watch"
SINCE = "2026-09-26"         # el primer partido analizado con Pinnacle guardado (model_vs_sharp)
MIN_N = 100
Z = 2.58                     # cinco señales a la vez: 0.05 / 5 a dos colas
PRICE_HOURS = 6              # la foto de momios es de ese partido si su hora cuadra
DOMINA_N, DOMINA_SHARE = 5, 0.60
MIN_MEETINGS = 4
BESTIA_SHARE, BESTIA_P = 0.50, 0.35
MALDICION_SHARE, MALDICION_P = 0.25, 0.60
GOLEADORES, CERRADOS = 3.25, 2.0

SIGNALS = (
    ("domina", "El que domina el duelo (ganó 60 de cada 100 o más de 5+ partidos entre ellos), a que gana"),
    ("bestia", "La bestia negra (no favorito que ganó la mitad o más de 4+), a que gana"),
    ("maldicion", "La maldición (favorito que ganó 25 de cada 100 o menos de 4+), a que no gana"),
    ("goleadores", "Duelos goleadores (3.25+ goles por partido), más de 2.5"),
    ("cerrados", "Duelos cerrados (2 goles o menos por partido), menos de 2.5"),
)
SHORT = {"domina": "El que domina el duelo", "bestia": "La bestia negra", "maldicion": "La maldición",
         "goleadores": "Duelos goleadores", "cerrados": "Duelos cerrados"}
# 133 mil partidos de 2012-26 (h2h1207/w2_hist.py, 7-dic-26): de cada 100 salieron / decían las casas, y lo que
# dejó apostar siempre al momio promedio por cada 100 apostados
HISTORY = {"domina": {"n": 20301, "won": 52.3, "said": 50.9, "per_100": -3.6},
           "bestia": {"n": 14132, "won": 25.5, "said": 26.4, "per_100": -11.7},
           "maldicion": {"n": 1286, "won": 31.5, "said": 34.4, "per_100": -18.9},
           "goleadores": {"n": 9991, "won": 55.9, "said": 55.5, "per_100": -5.3},
           "cerrados": {"n": 10155, "won": 54.3, "said": 54.5, "per_100": -6.2}}
VERDICTS = {"a favor": "le está ganando a las casas y deja dinero al precio promedio",
            "sin evidencia": "todavía no se distingue del azar",
            "insuficiente": "todavía son pocos partidos para opinar"}

# Un renglón por partido analizado ya jugado, con su resultado y lo de entre ellos de antes (sumado en la base:
# pocos bytes). Las dos uniones en vez de un OR dejan que Postgres use hash join.
ROWS_SQL = """
    WITH m AS (
        SELECT DISTINCT ON (match, match_date) match, match_date, league, pin_home, pin_draw, pin_away, mkt_over25,
               split_part(match, ' vs ', 1) AS h, split_part(match, ' vs ', 2) AS a
        FROM model_vs_sharp
        WHERE skipped_at IS NULL AND pin_home IS NOT NULL AND match_date >= :since
          AND match_date < NOW() - INTERVAL '30 hours'
        ORDER BY match, match_date, created_at DESC
    ), res AS (
        SELECT DISTINCT ON (m.match, m.match_date) m.match, m.match_date, x.home_goals AS hg, x.away_goals AS ag
        FROM m JOIN matches x ON LOWER(x.home_team) = m.h AND LOWER(x.away_team) = m.a
        WHERE x.home_goals IS NOT NULL AND x.away_goals IS NOT NULL
          AND x.date BETWEEN CAST(m.match_date AS date) - 1 AND CAST(m.match_date AS date) + 1
        ORDER BY m.match, m.match_date, x.date
    ), past AS (
        SELECT m.match, m.match_date, x.home_goals AS gf, x.away_goals AS ga
        FROM m JOIN matches x ON LOWER(x.home_team) = m.h AND LOWER(x.away_team) = m.a
        WHERE x.home_goals IS NOT NULL AND x.away_goals IS NOT NULL AND x.date < m.match_date - INTERVAL '36 hours'
        UNION ALL
        SELECT m.match, m.match_date, x.away_goals, x.home_goals
        FROM m JOIN matches x ON LOWER(x.home_team) = m.a AND LOWER(x.away_team) = m.h
        WHERE x.home_goals IS NOT NULL AND x.away_goals IS NOT NULL AND x.date < m.match_date - INTERVAL '36 hours'
    )
    SELECT m.match, m.match_date, m.league, m.pin_home, m.pin_draw, m.pin_away, m.mkt_over25, res.hg, res.ag,
           COUNT(*) AS n, SUM((p.gf > p.ga)::int) AS w, SUM((p.gf = p.ga)::int) AS d,
           SUM((p.gf < p.ga)::int) AS l, AVG(p.gf + p.ga) AS goals
    FROM m JOIN res ON res.match = m.match AND res.match_date = m.match_date
    JOIN past p ON p.match = m.match AND p.match_date = m.match_date
    GROUP BY m.match, m.match_date, m.league, m.pin_home, m.pin_draw, m.pin_away, m.mkt_over25, res.hg, res.ag
    HAVING COUNT(*) >= :k
"""
PRICES_SQL = """
    SELECT DISTINCT ON (match_key) match, kickoff, consensus_home_odds, consensus_draw_odds, consensus_away_odds,
           consensus_over25_odds, consensus_under25_odds
    FROM odds_history
    WHERE kickoff >= :since AND kickoff < NOW() AND captured_at <= kickoff
    ORDER BY match_key, captured_at DESC
"""


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _dc(a, b):
    """Momio de "uno de los dos" (no gana el favorito) con los momios promedio de esos dos resultados."""
    a, b = _num(a), _num(b)
    return 1.0 / (1.0 / a + 1.0 / b) if a and b and a > 1 and b > 1 else None


def bets_of(r: dict, price: dict | None = None) -> list:
    """Función pura. Las señales que tiene un partido: [(señal, probabilidad de las casas, ¿salió?, momio
    promedio o None)]. r: un renglón de ROWS_SQL (n, w, d, l desde el local de hoy; goals por partido)."""
    n = int(r.get("n") or 0)
    hg, ag = _num(r.get("hg")), _num(r.get("ag"))
    if n < MIN_MEETINGS or hg is None or ag is None:
        return []
    pr = price or {}
    ph, pa = _num(r.get("pin_home")), _num(r.get("pin_away"))
    w, l, goals, po = int(r.get("w") or 0), int(r.get("l") or 0), _num(r.get("goals")), _num(r.get("mkt_over25"))
    home_won, away_won = hg > ag, ag > hg
    out = []
    if ph is not None and pa is not None:
        for share, p, won, odds, dc_odds in (
                (w / n, ph, home_won, pr.get("home"), _dc(pr.get("draw"), pr.get("away"))),
                (l / n, pa, away_won, pr.get("away"), _dc(pr.get("draw"), pr.get("home")))):
            if n >= DOMINA_N and share >= DOMINA_SHARE:
                out.append(("domina", p, won, odds))
            if share >= BESTIA_SHARE and p < BESTIA_P:
                out.append(("bestia", p, won, odds))
            if share <= MALDICION_SHARE and p >= MALDICION_P:
                out.append(("maldicion", 1.0 - p, not won, dc_odds))
    if goals is not None and po is not None:
        total = hg + ag
        if goals >= GOLEADORES:
            out.append(("goleadores", po, total > 2.5, pr.get("over")))
        if goals <= CERRADOS:
            out.append(("cerrados", 1.0 - po, total < 2.5, pr.get("under")))
    return out


def verdict(s: dict, money: dict) -> str:
    if s.get("n", 0) < MIN_N:
        return "insuficiente"
    if s.get("z", 0) >= Z and money.get("n", 0) >= MIN_N and money.get("z", 0) >= Z and money.get("per_100", 0) > 0:
        return "a favor"
    return "sin evidencia"


def evaluate(rows: list, prices: dict | None = None, now=None) -> dict:
    """Función pura. rows: renglones de ROWS_SQL; prices: {(partido, hora): {"home", "draw", "away", "over",
    "under"}} (price_index)."""
    by = {name: [] for name, _ in SIGNALS}
    seen = 0
    for r in rows:
        bets = bets_of(r, price_for(prices or {}, r))
        seen += 1
        for name, p, won, odds in bets:
            by[name].append({"p": float(p), "won": bool(won), "odds": odds})
    signals = {}
    for name, _ in SIGNALS:
        b = by[name]
        st = _stats(b)
        money = _money([x for x in b if x["odds"]])
        signals[name] = {**st, "money": money, "verdict": verdict(st, money)}
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    return {"since": SINCE, "matches": seen, "signals": signals,
            "policy": {"min_n": MIN_N, "z": Z, "history": HISTORY}, "updated_at": now.isoformat()}


def price_index(snaps: list, normalize=None) -> dict:
    """{"local vs visitante": [(hora, {"home", "draw", "away", "over", "under"})]} con la última foto de momios
    promedio antes de empezar (odds_history, nombres como los manda la API)."""
    norm = (lambda t: normalize(str(t)).lower()) if normalize else (lambda t: str(t).lower())
    idx: dict = {}
    for s in snaps:
        home, sep, away = str(s["match"]).partition(" vs ")
        if not sep:
            continue
        idx.setdefault(f"{norm(home)} vs {norm(away)}", []).append(
            (pd.Timestamp(s["kickoff"]), {"home": _num(s.get("consensus_home_odds")),
                                          "draw": _num(s.get("consensus_draw_odds")),
                                          "away": _num(s.get("consensus_away_odds")),
                                          "over": _num(s.get("consensus_over25_odds")),
                                          "under": _num(s.get("consensus_under25_odds"))}))
    return idx


def price_for(prices: dict, r: dict) -> dict | None:
    k = pd.Timestamp(r["match_date"])
    k = k.tz_convert("UTC") if k.tzinfo else k.tz_localize("UTC")
    for t, p in prices.get(str(r["match"]).lower(), []):
        t = t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")
        if abs((t - k).total_seconds()) <= PRICE_HOURS * 3600:
            return p
    return None


def changed(previous: dict | None, state: dict) -> list:
    """Las señales que pasaron a "a favor" (el aviso de Telegram es solo para eso)."""
    before = {k: (v or {}).get("verdict") for k, v in ((previous or {}).get("signals") or {}).items()}
    return [k for k, v in (state.get("signals") or {}).items()
            if v.get("verdict") == "a favor" and before.get(k) != "a favor"]


def _pesos(v) -> str:
    return f"{'+' if v >= 0 else '−'}{abs(int(round(v)))} pesos"


def signal_line(name: str, s: dict) -> str:
    h = HISTORY[name]
    hist = (f"(en el historial {'perdía' if h['per_100'] < 0 else 'dejaba'} {abs(h['per_100']):g} de cada 100 "
            f"apostados)")
    if not s.get("n"):
        return f"• {SHORT[name]}: todavía ninguno {hist}"
    per, said = round(100 * s["won"] / s["n"]), round(100 * s["expected"] / s["n"])
    money = s.get("money") or {}
    cash = f"; apostando 50 a cada uno, {_pesos(money['profit_50'])}" if money.get("n") else ""
    return f"• {SHORT[name]}: {s['n']} partidos, salió {per} de cada 100 y las casas decían {said}{cash} {hist}"


def weekly_lines(state: dict | None) -> list:
    """El bloque del reporte semanal (vacío si todavía no corrió)."""
    if not state or not state.get("signals"):
        return []
    sig = state["signals"]
    good = [k for k, _ in SIGNALS if (sig.get(k) or {}).get("verdict") == "a favor"]
    since = pd.Timestamp(state.get("since") or SINCE)
    lines = ["", "🤝 <b>ENTRE ELLOS (solo se mide)</b>",
             f"<i>Partidos analizados desde el {since.day}-{_MES[since.month - 1]} con historial entre los dos; "
             f"de cada 100, lo que salió y lo que decían las casas</i>"]
    lines += [signal_line(k, sig.get(k) or {}) for k, _ in SIGNALS]
    if good:
        lines.append("🚨 " + ", ".join(SHORT[k] for k in good) + ": " + VERDICTS["a favor"]
                     + ". El pick todavía no lo usa; se puede proponer.")
    else:
        short = min(max(0, MIN_N - (sig.get(k) or {}).get("n", 0)) for k, _ in SIGNALS)
        lines.append("Ninguna le gana a las casas" + (f" (para opinar faltan {short} partidos en la que más lleva)"
                                                     if short else "") + ": el pick no las usa.")
    return lines


_MES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def alert_text(state: dict, names: list) -> str:
    sig = state["signals"]
    lines = ["🤝 <b>Entre ellos: una señal le está ganando a las casas</b>"]
    lines += [signal_line(k, sig[k]) for k in names]
    lines.append(f"Con {MIN_N}+ partidos, gana más de lo que decían las casas y deja dinero al precio promedio, "
                 f"más allá del azar. El pick todavía no la usa: es para decidir si se prueba.")
    return "\n".join(lines)


def read_rows(engine=None) -> tuple:
    if engine is None:
        from config.database import engine
    from src.utils.team_normalizer import normalize_team
    rows = pd.read_sql(text(ROWS_SQL), engine, params={"since": SINCE, "k": MIN_MEETINGS}).to_dict("records")
    snaps = pd.read_sql(text(PRICES_SQL), engine, params={"since": SINCE}).to_dict("records") if rows else []
    return rows, price_index(snaps, normalize_team)


def load_h2h_watch() -> dict:
    from src.utils.model_state import load_state
    return load_state(STATE_KEY) or {}


def run_h2h_watch(verbose: bool = True, engine=None) -> dict:
    from src.utils.model_state import save_state
    rows, prices = read_rows(engine)
    state = evaluate(rows, prices)
    save_state(STATE_KEY, state)
    if verbose:
        for x in weekly_lines(state)[1:]:
            print(x.replace("<b>", "").replace("</b>", "").replace("<i>", "").replace("</i>", ""))
    return state
