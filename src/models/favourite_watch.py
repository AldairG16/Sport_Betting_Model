"""
src/models/favourite_watch.py
=============================
Los supuestos del 🎯, vigilados cada semana (11-nov-26).

El 🎯 (v2.9.0) no descansa en los pocos 🎯 ya cobrados sino en dos cosas
medidas en el historial grande (historical_odds, ligas con pago anticipado,
2012-26, 21 mil favoritos):

1. El muy favorito gana más de lo que dice Pinnacle sin margen: +3.6 puntos
   el de 70 de cada 100 o más (deja +1.3% al precio promedio de las casas) y
   +1.3 el de 65 a 70 (deja −1.6%: con el pago anticipado queda en tablas).
2. El pago anticipado de PlayDoit (2 goles arriba = ganada) agrega ~1.3 de
   cada 100.

El 11-nov había 17 🎯 de esta regla ya cobrados: por ganados y perdidos haría
falta años para saber si algo dejó de cumplirse. Aquí se mide con TODOS los
muy favoritos que el programa analizó (model_vs_sharp, con pick o sin él), que
son muchos más, y se guarda en model_state. Telegram solo cuando el veredicto
cambia; el chequeo diario avisa si esto deja de correr (output_checks 5,
WEEKLY_KEYS).

Desde el 11-nov-26 mide además dos señales que salieron de repetir el
historial (137 mil partidos, tres épocas):

3. El precio: el favorito de 65 a 70 cuyo momio estimado de PlayDoit no llega
   al mínimo (probabilidad + FAV_EDGE) perdió 6.8 por cada 100 apostados en
   las tres épocas; el que sí llega quedó en +0.5. Desde el 12-nov-26 esto SÍ
   decide (el dueño, 1a: ese favorito no lleva 🎯, program_picks.PRICE_BAND).
   Aquí se siguen midiendo los dos grupos, con 🎯 o sin él, con la última
   foto de momios antes del partido (odds_history). Los que no llegan tienen
   su propio veredicto (13-nov-26, price_verdict): si con 100 partidos o más
   están dejando dinero, la regla les está quitando el 🎯 a apuestas buenas y
   el weekly lo avisa por Telegram, una vez. Antes era una promesa ("si siguen
   sin perder, te aviso") sin nada que la cumpliera.
4. La "suerte de gol": goles de más contra lo que justifican los tiros a
   puerta en los últimos 10 partidos de liga, favorito menos rival. El
   favorito de 70+ que venía sin suerte ganó 4.8 más de cada 100 de lo que
   decía Pinnacle; el que venía con suerte, 2.6 (prometedor, no probado).

5. Los grandes de nombre (13-nov-26, big_names): el dueño pidió una "lista
   negra" de equipos grandes que vienen en decadencia. En el historial el
   grande que viene bien gana 3.9 más de cada 100 de lo que dice Pinnacle, el
   que viene mal 0.8 y el favorito sin gran nombre 0.1; pero lo del que viene
   mal salió de 2012-23 y en 2023-26 fue al revés. El nombre no decide: el
   🎯 de un grande que viene ganando lleva una marca (⭐), y aquí se miden los
   cuatro grupos con los partidos nuevos.
6. Las ligas nuevas (14-nov-26, program_picks.WIDE_LEAGUES): el dueño no quiso
   menos picks y el 🎯 se amplió al favorito de 70+ en 12 ligas de Europa y
   Asia sin pago anticipado. En el historial ganan 79 y 83 de cada 100 pero
   casi no dejan (+0.1 y +0.6). Tienen veredicto propio (wide.verdict): si
   con 100 partidos o más PIERDEN dinero más allá del azar, el weekly avisa.

No cambia ningún pick: mide y avisa.
"""

import math

import pandas as pd
from sqlalchemy import text

from src.utils.log import get_logger

log = get_logger(__name__)

STATE_KEY = "favourite_watch"
WINDOW_DAYS = 120
STRONG = 0.65                               # el corte del 🎯 (program_picks.STRONG_FAV)
WIDE_P = 0.70                               # el corte del 🎯 en las ligas nuevas (program_picks.WIDE_FAV)
BANDS = (("65-70", 0.65, 0.70), ("70+", 0.70, 1.01))
HISTORY = {"65-70": 1.3, "70+": 3.6}        # puntos de más en el historial (r2_fav60, 11-nov-26)
PA_HISTORY = 1.3                            # de cada 100 apuestas al favorito, las que rescata el pago anticipado
MIN_N = 100
Z = 1.96
# 65-70: lo que deja por cada 100 apostados en el historial. "close": le faltaba menos de 1% (🎯 desde el 30-nov-26,
# program_picks.PRICE_TOLERANCE); "short": le faltaba más (sin 🎯). Medido el 30-nov-26 (short1130/s3_history.py)
PRICE_HISTORY = {"pays": 0.5, "close": 2.6, "short": -13.6}
PRICE_VERDICTS = {"en contra": "los que no llegan al mínimo están dejando dinero: la regla del precio les quita el "
                               "🎯 a apuestas buenas",
                  "a favor": "los que no llegan al mínimo pierden, como en el historial",
                  "sin evidencia": "con los que no llegan al mínimo todavía no se distingue del azar",
                  "insuficiente": "los que no llegan al mínimo todavía son pocos para opinar"}
LUCK_K = 0.31                               # goles por tiro a puerta (media de historical_odds)
LUCK_GAMES, LUCK_MIN = 10, 8                # últimos partidos de liga; con menos de 8 no hay dato
LUCK_DAYS = 200                             # cuánto hacia atrás se leen los partidos para esos 10
LUCK_CUT = 0.33                             # favorito menos rival, en goles por partido: más = "con suerte"
LUCK_HISTORY = {"low": 4.8, "high": 2.6}    # 70+: puntos de más sin suerte y con suerte (m5, 11-nov-26)
# puntos de más del muy favorito según su nombre y cómo viene (m20, 13-nov-26; big_names.group_of)
NAMES_HISTORY = {"poor": 0.8, "normal": 2.8, "good": 3.9, "rest": 0.1}
WIDE_HISTORY = {"europa": 79, "asia": 83}   # de cada 100 que gana el favorito de 70+ en las ligas nuevas (m36)
WIDE_VERDICTS = {"en contra": "los favoritos de las ligas nuevas están PERDIENDO dinero: la ampliación del 🎯 a esas "
                              "ligas no está funcionando",
                 "a favor": "los favoritos de las ligas nuevas están dejando dinero",
                 "sin evidencia": "con las ligas nuevas todavía no se distingue del azar",
                 "insuficiente": "las ligas nuevas todavía tienen pocos partidos para opinar"}
VERDICTS = {"en contra": "ganan MENOS de lo que dice Pinnacle: la base del 🎯 dejó de cumplirse",
            "a favor": "ganan más de lo que dice Pinnacle, como en el historial",
            "sin evidencia": "van como dice Pinnacle; todavía no se distingue del azar",
            "insuficiente": "todavía son pocos para opinar"}

ROWS_SQL = """
    SELECT DISTINCT ON (match, match_date) match, match_date, league, pin_home, pin_away
    FROM model_vs_sharp
    WHERE skipped_at IS NULL AND match_date < NOW() - INTERVAL '30 hours'
      AND match_date >= NOW() - make_interval(days => :d) AND GREATEST(pin_home, pin_away) >= :p
    ORDER BY match, match_date, created_at DESC
"""


def _stats(rows: list) -> dict:
    """n, ganados, lo que esperaba Pinnacle, los puntos de más y su z."""
    n = len(rows)
    if not n:
        return {"n": 0}
    won, exp = sum(1 for r in rows if r["won"]), sum(r["p"] for r in rows)
    sd = math.sqrt(sum(r["p"] * (1 - r["p"]) for r in rows))
    return {"n": n, "won": won, "expected": round(exp, 1), "extra_pts": round(100 * (won - exp) / n, 1),
            "z": round((won - exp) / sd, 2) if sd > 0 else 0.0}


def _money(rows: list) -> dict:
    """Lo que dejaron al momio estimado de PlayDoit: por cada 100 apostados y
    en pesos apostando 50 a cada uno."""
    n = len(rows)
    if not n:
        return {"n": 0}
    rets = [(r["odds"] if r["won"] else 0.0) - 1.0 for r in rows]
    net = sum(rets)
    mean = net / n
    var = sum((x - mean) ** 2 for x in rets) / (n - 1) if n > 1 else 0.0
    return {"n": n, "won": sum(1 for r in rows if r["won"]), "per_100": round(100 * net / n, 1),
            "profit_50": round(50 * net), "z": round(mean / math.sqrt(var / n), 2) if var > 0 else 0.0}


def price_verdict(short: dict) -> str:
    """El veredicto de una regla que quita el 🎯, con lo que dejaron los
    favoritos que se quedaron sin él (_money): "en contra" si dejan dinero más
    allá del azar, "a favor" si pierden. Sirve a la regla del precio (los de
    65 a 70 que no llegaban al mínimo) y a la del nombre (los que no son un
    grande que viene bien)."""
    if short.get("n", 0) < MIN_N:
        return "insuficiente"
    return "en contra" if short["z"] >= Z else "a favor" if short["z"] <= -Z else "sin evidencia"


def luck_index(history: list, normalize=None) -> dict:
    """{(liga, equipo): [(fecha, goles de más contra sus tiros a puerta)]} en
    orden de fecha. history: filas de matches con league, date, home, away,
    goles y tiros a puerta. Lo de un partido es (diferencia de goles) −
    LUCK_K × (diferencia de tiros a puerta), visto desde cada equipo."""
    norm = (lambda t: normalize(str(t)).lower()) if normalize else (lambda t: str(t).lower())
    idx: dict = {}
    for r in history:
        try:
            hst, ast = float(r["home_shots_target"]), float(r["away_shots_target"])
            over = float(r["home_goals"]) - float(r["away_goals"]) - LUCK_K * (hst - ast)
            day = pd.Timestamp(r["date"]).tz_localize(None).normalize()
        except (TypeError, ValueError):
            continue
        if over != over or hst + ast <= 0:             # NaN: sin goles o sin tiros; 0 y 0: tiros sin capturar
            continue
        idx.setdefault((r["league"], norm(r["home"])), []).append((day, over))
        idx.setdefault((r["league"], norm(r["away"])), []).append((day, -over))
    for games in idx.values():
        games.sort(key=lambda g: g[0])
    return idx


def luck_of(idx: dict, league, team, before, normalize=None) -> float | None:
    """La suerte de gol de un equipo: la media de sus últimos LUCK_GAMES
    partidos de liga ANTERIORES al día `before`. None con menos de LUCK_MIN."""
    key = (league, normalize(str(team)).lower() if normalize else str(team).lower())
    day = pd.Timestamp(before)
    day = (day.tz_convert("UTC").tz_localize(None) if day.tzinfo else day).normalize()
    last = [over for d, over in idx.get(key, []) if d < day][-LUCK_GAMES:]
    return sum(last) / len(last) if len(last) >= LUCK_MIN else None


def gain_verdict(money: dict) -> str:
    """El veredicto de una regla que AGREGA 🎯 (las ligas nuevas), con lo que
    dejaron (_money): "en contra" si pierden dinero más allá del azar, "a
    favor" si lo dejan. Al revés que price_verdict, que juzga lo que se quitó."""
    if money.get("n", 0) < MIN_N:
        return "insuficiente"
    return "en contra" if money["z"] <= -Z else "a favor" if money["z"] >= Z else "sin evidencia"


def _verdict(s: dict) -> str:
    if s.get("n", 0) < MIN_N:
        return "insuficiente"
    return "en contra" if s["z"] <= -Z else "a favor" if s["z"] >= Z else "sin evidencia"


def evaluate(rows: list, pa_leagues=None, now=None) -> dict:
    """Función pura. rows: [{"p": probabilidad de Pinnacle sin margen del
    favorito, "won": ganó, "league", "lead": su mayor ventaja en el partido o
    None}]. El veredicto es el de los favoritos de las ligas con pago
    anticipado (donde vive el 🎯); los de las demás ligas van aparte."""
    if pa_leagues is None:
        from src.models.early_payout import PA_LEAGUES as pa_leagues
    pa = [r for r in rows if r.get("league") in set(pa_leagues)]
    rest = [r for r in rows if r.get("league") not in set(pa_leagues)]
    scope = _stats(pa)
    known = [r for r in pa if r.get("lead") is not None]
    rescued = sum(1 for r in known if not r["won"] and r["lead"] >= 2)
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    priced = [r for r in pa if r["p"] < 0.70 and r.get("pays") is not None and r.get("odds")]
    lucky = [r for r in pa if r["p"] >= 0.70 and r.get("luck") is not None]
    return {"window_days": WINDOW_DAYS, "strong": STRONG, "verdict": _verdict(scope), "scope": scope,
            "bands": {name: _stats([r for r in pa if lo <= r["p"] < hi]) for name, lo, hi in BANDS},
            "other_leagues": _stats(rest),
            "price": (lambda pays, close, short: {"pays": pays, "close": close, "short": short,
                                                  "verdict": price_verdict(short)})(
                _money([r for r in priced if r["pays"] and not r.get("close")]),
                _money([r for r in priced if r["pays"] and r.get("close")]), _money([r for r in priced if not r["pays"]])),
            "luck": {"cut": LUCK_CUT, "low": _stats([r for r in lucky if r["luck"] <= LUCK_CUT]),
                     "high": _stats([r for r in lucky if r["luck"] > LUCK_CUT]),
                     # el visitante aparte (12-nov-26): en el historial es donde más se nota; aquí se confirma o no
                     "away_low": _stats([r for r in lucky if r.get("away") and r["luck"] <= LUCK_CUT]),
                     "away_high": _stats([r for r in lucky if r.get("away") and r["luck"] > LUCK_CUT])},
            # los grandes de nombre según cómo vienen (13-nov-26): en observación, nadie decide con esto
            "names": {g: _stats([r for r in pa if r.get("name") == g]) for g in ("poor", "normal", "good", "rest")},
            # las ligas nuevas del 🎯 (14-nov-26): favoritos de 70+ sin pago anticipado, con veredicto propio
            "wide": (lambda rows: (lambda money: {**_stats(rows), "money": money, "verdict": gain_verdict(money)})(
                _money([r for r in rows if r.get("odds")])))(
                [r for r in rest if r.get("wide") and r["p"] >= WIDE_P]),
            "early_payout": {"n": len(known), "rescued": rescued,
                             "per_100": round(100 * rescued / len(known), 1) if known else None},
            "policy": {"min_n": MIN_N, "z": Z, "history": HISTORY, "pa_history": PA_HISTORY,
                       "price_history": PRICE_HISTORY, "luck_history": LUCK_HISTORY, "names_history": NAMES_HISTORY},
            "updated_at": now.isoformat()}


def changed(previous: dict | None, state: dict) -> bool:
    """El veredicto cambió (la primera vez no cuenta salvo que ya salga en
    contra), o cambió el de la regla del precio hacia o desde "en contra" o
    "a favor" (pasar de pocos datos a sin evidencia no es noticia)."""
    before = (previous or {}).get("verdict")
    main = state.get("verdict") == "en contra" if before is None else before != state.get("verdict")

    def moved(key):                    # el veredicto de una regla (precio, ligas nuevas)
        was = ((previous or {}).get(key) or {}).get("verdict")
        now = (state.get(key) or {}).get("verdict")
        return now != was and bool({was, now} & {"en contra", "a favor"}) and not (was is None and now != "en contra")
    return main or moved("price") or moved("wide")


def _line(name: str, s: dict, hist: float | None) -> str:
    if not s.get("n"):
        return f"• {name}: todavía ninguno"
    per, said = round(100 * s["won"] / s["n"]), round(100 * s["expected"] / s["n"])
    tail = f" (en el historial ganan {hist:g} más de cada 100)" if hist is not None else ""
    return f"• {name}: ganaron {per} de cada 100 y Pinnacle decía {said}, en {s['n']} partidos{tail}"


def _pesos(v) -> str:
    return f"{'+' if v >= 0 else '−'}{abs(int(v))} pesos"


def _extra_lines(state: dict) -> list:
    """El precio (que decide desde el 12-nov) y la suerte de gol (en observación), en palabras del dueño."""
    lines = []
    price = state.get("price") or {}
    pays, close, short = price.get("pays") or {}, price.get("close") or {}, price.get("short") or {}
    if pays.get("n") or close.get("n") or short.get("n"):
        parts = []
        if pays.get("n"):
            parts.append(f"cuando el momio estimado de PlayDoit llegaba al mínimo, {pays['n']} partidos: "
                         f"{_pesos(pays['profit_50'])} apostando 50 a cada uno")
        if close.get("n"):
            parts.append(f"cuando le faltaba menos de 1% (🎯 desde el 30-nov), {close['n']} partidos: "
                         f"{_pesos(close['profit_50'])}")
        if short.get("n"):
            parts.append(f"cuando le faltaba más, {short['n']} partidos: {_pesos(short['profit_50'])}")
        lines.append("• El precio (favoritos de 65 a 70; el que no llega al mínimo va sin 🎯, y desde el 30-nov le puede "
                     "faltar hasta 1%): " + "; ".join(parts)
                     + f" (en el historial, a los que les faltaba menos de 1% les fue como a los que llegaban, "
                       f"+{PRICE_HISTORY['close']:g} por cada 100; los que se quedaban más lejos perdían "
                       f"{abs(PRICE_HISTORY['short']):g})")
        verdict = price.get("verdict")
        if verdict in ("en contra", "a favor"):
            lines.append(f"• La regla del precio: {PRICE_VERDICTS[verdict]}."
                         + (" Conviene revisarla." if verdict == "en contra" else ""))
    luck = state.get("luck") or {}
    low, high = luck.get("low") or {}, luck.get("high") or {}
    if low.get("n") or high.get("n"):
        def said(s):
            return (f"ganaron {round(100 * s['won'] / s['n'])} de cada 100 y Pinnacle decía "
                    f"{round(100 * s['expected'] / s['n'])}, en {s['n']} partidos")
        parts = []
        if low.get("n"):
            parts.append("los que venían sin suerte " + said(low))
        if high.get("n"):
            parts.append("los que venían con suerte " + said(high))
        lines.append("• En observación, la suerte de gol (favoritos de 70 o más; goles de más contra sus tiros a "
                     "puerta): " + "; ".join(parts)
                     + f" (en el historial ganan {LUCK_HISTORY['low']:g} y {LUCK_HISTORY['high']:g} más de cada 100)")
    names = state.get("names") or {}
    if any((names.get(g) or {}).get("n") for g in ("poor", "good", "rest")):
        def said(s):
            return (f"ganaron {round(100 * s['won'] / s['n'])} de cada 100 y Pinnacle decía "
                    f"{round(100 * s['expected'] / s['n'])}, en {s['n']} partidos")
        parts = [f"{label} {said(names[g])}" for g, label in (("poor", "los grandes de nombre que venían mal"),
                                                              ("good", "los que venían bien"),
                                                              ("rest", "los favoritos sin gran nombre"))
                 if (names.get(g) or {}).get("n")]
        lines.append("• En observación, el nombre y cómo viene (muy favoritos; el grande que viene bien lleva ⭐): "
                     + "; ".join(parts)
                     + f" (en el historial ganan {NAMES_HISTORY['poor']:g}, {NAMES_HISTORY['good']:g} y "
                       f"{NAMES_HISTORY['rest']:g} más de cada 100)")
    wide = state.get("wide") or {}
    if wide.get("n"):
        money = wide.get("money") or {}
        lines.append(f"• Las ligas nuevas (favoritos de 70 o más sin pago anticipado, con 🎯 desde el 14-nov): ganaron "
                     f"{round(100 * wide['won'] / wide['n'])} de cada 100 y Pinnacle decía "
                     f"{round(100 * wide['expected'] / wide['n'])}, en {wide['n']} partidos"
                     + (f"; apostando 50 a cada uno: {_pesos(money['profit_50'])}" if money.get("n") else "")
                     + f" (en el historial ganan {WIDE_HISTORY['europa']} de cada 100 en Europa y {WIDE_HISTORY['asia']} "
                       f"en Asia, y quedan casi tablas)")
        if wide.get("verdict") in ("en contra", "a favor"):
            lines.append(f"• La ampliación del 🎯: {WIDE_VERDICTS[wide['verdict']]}."
                         + (" Conviene revisarla." if wide["verdict"] == "en contra" else ""))
    return lines


def format_report(state: dict, previous: dict | None = None, html: bool = False) -> str:
    """El texto para el dueño (Telegram y log): palabras, no estadística."""
    b = (lambda t: f"<b>{t}</b>") if html else (lambda t: t)
    lines = [b("🔎 Los supuestos del 🎯"),
             f"Todos los muy favoritos que el programa analizó en los últimos {state['window_days']} días, en las "
             f"ligas con pago anticipado (con 🎯 o sin él):",
             _line("Favoritos de 70 de cada 100 o más", state["bands"]["70+"], HISTORY["70+"]),
             _line("Favoritos de 65 a 70", state["bands"]["65-70"], HISTORY["65-70"])]
    ep = state["early_payout"]
    if ep["n"]:
        lines.append(f"• Pago anticipado: en {ep['n']} partidos con la ventaja guardada, {ep['rescued']} veces el "
                     f"favorito iba 2 goles arriba y no ganó (ahí PlayDoit paga igual): {ep['per_100']:g} de cada "
                     f"100; en el historial, {PA_HISTORY:g}")
    lines += _extra_lines(state)
    said = VERDICTS[state["verdict"]]
    scope = state["scope"]
    if state["verdict"] == "sin evidencia":       # la dirección sí se dice; que todavía puede ser suerte, también
        extra = scope["extra_pts"]
        said = (f"ganan {abs(extra):g} {'más' if extra >= 0 else 'menos'} de cada 100 de lo que dice Pinnacle, pero "
                f"con {scope['n']} partidos todavía puede ser suerte")
    lines.append(f"{b('Veredicto')}: los muy favoritos {said}.")
    before = (previous or {}).get("verdict")
    if before and before != state["verdict"]:
        lines.append(f"Antes: {VERDICTS[before]}.")
    if state["verdict"] == "en contra":
        lines.append("El 🎯 sigue saliendo igual; conviene revisar la regla antes de seguir apostándole.")
    return "\n".join(lines)


PRICE_HOURS = 6                              # la foto de momios es de ese partido si su hora cuadra


def price_index(snaps: list, normalize=None) -> dict:
    """{"local vs visitante": [(hora, promedio local, promedio visitante,
    Pinnacle local, empate, visitante)]} con la última foto de momios de cada
    partido antes de empezar (odds_history, nombres como los manda la API)."""
    norm = (lambda t: normalize(str(t)).lower()) if normalize else (lambda t: str(t).lower())
    idx: dict = {}
    for r in snaps:
        home, sep, away = str(r["match"]).partition(" vs ")
        if not sep:
            continue
        idx.setdefault(f"{norm(home)} vs {norm(away)}", []).append(
            (pd.Timestamp(r["kickoff"]), r["consensus_home_odds"], r["consensus_away_odds"],
             r.get("pin_home_odds"), r.get("pin_draw_odds"), r.get("pin_away_odds")))
    return idx


def _price_of(prices: dict, match, kickoff, market, p: float, ratio=None, normalize=None) -> tuple:
    """(momio estimado de PlayDoit del favorito, ¿llegaba al mínimo?, ¿solo con
    la tolerancia?) con la última foto antes del partido y la misma cuenta que
    la regla del 🎯 (program_picks.reaches_minimum). La probabilidad es la de
    Pinnacle en esa foto; sin ella, la del análisis (p). (None, None, None) sin
    foto. El tercero (30-nov-26): llega gracias a PRICE_TOLERANCE, le faltaba
    menos de 1%."""
    from types import SimpleNamespace
    from src.models.program_picks import fair_1x2, playdoit_estimate, reaches_minimum
    home, _, away = str(match).partition(" vs ")
    norm = (lambda t: normalize(str(t)).lower()) if normalize else (lambda t: str(t).lower())
    k = pd.Timestamp(kickoff)
    k = k.tz_convert("UTC") if k.tzinfo else k.tz_localize("UTC")
    for t, ch, ca, ph, pd_, pa in prices.get(f"{norm(home)} vs {norm(away)}", []):
        t = t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")
        if abs((t - k).total_seconds()) > PRICE_HOURS * 3600:
            continue
        odds = playdoit_estimate(ch if market == "home_win" else ca, ratio)
        if odds is None:
            continue
        fair = fair_1x2(SimpleNamespace(pin_home_odds=ph, pin_draw_odds=pd_, pin_away_odds=pa))
        prob = (fair[0] if market == "home_win" else fair[2]) if fair else p
        c = {"playdoit_odds": odds, "market_prob": float(prob)}
        pays = reaches_minimum(c)
        return float(odds), pays, bool(pays and not reaches_minimum(c, tolerance=0))
    return None, None, None


def _read_prices(engine, leagues) -> list:
    """La última foto de momios antes de empezar de cada partido de esas ligas."""
    leagues = sorted({str(x) for x in leagues if x})
    if not leagues:
        return []
    marks = ", ".join(f":l{i}" for i in range(len(leagues)))
    snaps = pd.read_sql(text(f"""
        SELECT DISTINCT ON (match_key) match, kickoff, consensus_home_odds, consensus_away_odds,
               pin_home_odds, pin_draw_odds, pin_away_odds
        FROM odds_history
        WHERE league IN ({marks}) AND kickoff >= NOW() - make_interval(days => :d) AND kickoff < NOW()
          AND captured_at <= kickoff AND consensus_home_odds > 1 AND consensus_away_odds > 1
        ORDER BY match_key, captured_at DESC"""), engine,
        params={"d": WINDOW_DAYS + 2, **{f"l{i}": x for i, x in enumerate(leagues)}})
    return snaps.to_dict("records")


def _read_history(engine, since, leagues) -> list:
    """Los partidos de liga ya jugados desde `since`, con sus tiros a puerta si
    los hay: la suerte de gol usa los que los traen (luck_index) y cómo viene
    cada grande, todos (big_names.points_index)."""
    leagues = sorted({str(x) for x in leagues if x})
    if not leagues:
        return []
    marks = ", ".join(f":l{i}" for i in range(len(leagues)))
    hist = pd.read_sql(text(f"""
        SELECT league, date, LOWER(home_team) AS home, LOWER(away_team) AS away, home_goals, away_goals,
               home_shots_target, away_shots_target
        FROM matches
        WHERE date >= :s AND league IN ({marks}) AND home_goals IS NOT NULL AND away_goals IS NOT NULL"""), engine,
        params={"s": pd.Timestamp(since).strftime("%Y-%m-%d"), **{f"l{i}": x for i, x in enumerate(leagues)}})
    return hist.to_dict("records")


def read_rows(engine=None) -> list:
    """Los muy favoritos ya jugados con su resultado, su mayor ventaja, si su
    momio estimado llegaba al mínimo y su suerte de gol (favorito menos rival)."""
    if engine is None:
        from config.database import engine
    from src.models import early_payout as EP
    from src.models.save_bets import _preload_matches, plan_shadow_resolutions
    from src.utils.team_normalizer import normalize_team
    favs = pd.read_sql(text(ROWS_SQL), engine, params={"d": WINDOW_DAYS, "p": STRONG})
    if favs.empty:
        return []
    home = favs["pin_home"].astype(float) >= favs["pin_away"].astype(float)
    favs = favs.assign(id=range(len(favs)), market=home.map({True: "home_win", False: "away_win"}), odds=2.0,
                       p=favs[["pin_home", "pin_away"]].astype(float).max(axis=1))
    plan = {p["id"]: p["result"] for p in plan_shadow_resolutions(favs, _preload_matches(favs["match_date"]))}
    first = pd.to_datetime(favs["match_date"], utc=True).min()
    leads = EP.load_leads(engine, first - pd.Timedelta(days=1), normalize_team)
    from src.models.program_picks import _ratio
    from src.models.program_picks import WIDE_LEAGUES
    pa_leagues = [x for x in favs["league"].unique() if x in EP.PA_LEAGUES]
    wide_leagues = [x for x in favs["league"].unique() if x in WIDE_LEAGUES and x not in EP.PA_LEAGUES]
    prices, ratio = price_index(_read_prices(engine, pa_leagues + wide_leagues), normalize_team), _ratio(engine)
    from src.models import big_names as BN
    history = _read_history(engine, first - pd.Timedelta(days=LUCK_DAYS), pa_leagues)
    luck, points = luck_index(history, normalize_team), BN.points_index(history, normalize_team)
    try:
        names = BN.load_big_names()
    except Exception as e:
        log.warning(f"⚠️  Vigilancia sin los grandes de nombre ({type(e).__name__}): ese renglón no se mide")
        names = {}
    rows = []
    for r in favs.to_dict("records"):
        if plan.get(r["id"]) not in ("win", "loss"):
            continue
        home, _, away = str(r["match"]).partition(" vs ")
        fav, rival = (home, away) if r["market"] == "home_win" else (away, home)
        mine = luck_of(luck, r["league"], fav, r["match_date"], normalize_team)
        theirs = luck_of(luck, r["league"], rival, r["match_date"], normalize_team)
        odds, pays, close = _price_of(prices, r["match"], r["match_date"], r["market"], float(r["p"]), ratio, normalize_team)
        big = BN.is_big(names, r["league"], fav, normalize_team)
        pts = BN.points_last(points, r["league"], fav, r["match_date"], normalize_team) if big else None
        rows.append({"p": float(r["p"]), "won": plan[r["id"]] == "win", "league": r["league"],
                     "lead": EP.lead_of(leads, r["match"], r["match_date"], r["market"], normalize_team),
                     "odds": odds, "pays": pays, "close": close, "away": r["market"] == "away_win",
                     "name": BN.group_of(big, pts),
                     "wide": r["league"] in wide_leagues,
                     "luck": round(mine - theirs, 3) if mine is not None and theirs is not None else None})
    return rows


def load_favourite_watch() -> dict:
    from src.utils.model_state import load_state
    return load_state(STATE_KEY) or {}


def run_favourite_watch(verbose: bool = True, engine=None) -> dict:
    from src.utils.model_state import save_state
    state = evaluate(read_rows(engine))
    save_state(STATE_KEY, state)
    if verbose:
        print(format_report(state))
    return state
