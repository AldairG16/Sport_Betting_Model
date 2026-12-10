"""
src/models/program_picks.py
===========================
El pick del programa en cada partido: una apuesta real, guardada y medida.

21-oct-26: el pick se calculaba al vuelo y no quedaba en ningún lado; desde
entonces se guarda (snapshot_picks) y se liquida (resolve_picks).

22-oct-26, regla nueva. El dueño, sobre los partidos de Champions: "no
siempre es gana local o gana visitante… está la opción de ambos anotan o
2.5 goles o 3.5, también están los córners o tarjetas", y quiere que el pick
sea "lo más real para ver las tendencias" aunque no se juegue dinero. La
regla vieja (el resultado del 1X2 donde el programa más se separaba del
mercado) perdió: 155 de 452, −38.85u. Mientras más se separaba, más perdía
(3-5 pts: 49% contra 44% que esperaba el mercado; más de 20 pts: 25% contra
28%). Ahora, entre todos los mercados con precio real:

  - el programa tiene que inclinarse por esa apuesta: su favorito del 1X2,
    o 50% o más en un mercado de dos (lo que de verdad cree que pasará);
  - ve entre 3 y 8 pts más que el mercado (MIN_GAP, MAX_GAP). Con más, casi
    siempre es un error del programa (datos que faltan, la liga, las
    alineaciones), no una ventaja;
  - el momio estimado de PlayDoit está entre MIN_ODDS y MAX_ODDS;
  - el mercado no se movió 3 pts o más en contra desde que el programa
    analizó el partido (MOVED_AGAINST): el Bayern–Arsenal del 21-oct, Pinnacle
    pasó del 46% al 40% por la rotación y el programa, que no usa
    alineaciones, siguió en 50%;
  - si es un partido entre ligas distintas (Champions, Europa League…), el
    programa lo analizó con la fuerza de cada liga (model_vs_sharp trae
    league_factor; src/features/clubelo.py): sin ese ajuste sobrevalora a
    quien golea en una liga débil (Viking 2.3 goles por partido en Noruega
    contra 1.6 del Aston Villa en la Premier).
De lo que pasa, el de mayor diferencia. Tiros al arco no tiene precio en
ninguna fuente: no es pick.

22-oct-26, pick en todos los partidos. El dueño: "quiero que todos tengan
picks no importa si se perdió o ganó, quiero saber para dónde tiende tu
aprendizaje". La regla ya no esconde el pick: lo marca. Si ninguna apuesta
pasa la regla, el pick es, de lo que el programa cree, donde más se separa
del mercado, guardado con el motivo por el que no la pasa (reason; NULL = la
pasa). Sin momios guardados, el 1X2 contra el Pinnacle de model_vs_sharp:
cuenta acierto, no unidades. Solo un partido que el programa no analizó se
queda sin pick.

5-nov-26 (v2.8.0), dos cosas. (1) El pick queda fijo también a la hora de
ESPN si es más temprana (started_early): el 1-nov dos picks se rehicieron
con el partido ya empezado porque The Odds API tenía la hora 1-1.5 h tarde.
(2) El pick de antes de la alineación (pre_lineup_*): la primera vez que el
pick ve la alineación se guarda el que había, con su momio, y se liquida
aparte (resolve_picks). El dueño: "mide si los cambios por alineación
ayudan o estorban" (src/models/lineup_changes.py, en el reporte semanal).

6-nov-26 (v2.9.0), el 🎯 solo a favoritos fuertes. La auditoría del 5-nov
encontró que el programa no le gana al mercado (los 🎯 del modelo esperaban
−6.8% al precio de PlayDoit) y que la única apuesta que no pierde al precio
promedio es el favorito fuerte: Pinnacle sin margen subestima a los de 65%+
por 2.5-4 pts en los tres periodos (2012-17, 2018-22, 2023-26; Europa 1ª
división 77.1% contra 74.3%, n=11,596), y con el Pago Anticipado de PlayDoit
(early_payout.py) suben 1.26 pts más. El dueño eligió (4a, 3a): el 🎯 solo
para el favorito de 65%+ según Pinnacle en las ligas con pago anticipado
(STRONG_FAV, early_payout.PA_LEAGUES), a −500 o más largo; en esos partidos el
pick es el favorito. Los demás partidos siguen mostrando su pick, sin 🎯
(NOT_STRONG), y el 🎯 de goles se quita. El favorito con 4+ titulares fuera
no es 🎯.

26-nov-26 (v2.17.0), la marca por el peso de los jugadores y la defensa
(lineup_alerts.mark_text). El dueño eligió (2): a cualquier equipo, favorito o
no, al que le faltan los que meten un tercio de sus goles o le cambian 3+ de
su defensa titular, se le marca (program_picks.lineup_mark: se ve en el
dashboard y en Telegram) y el pick "para seguir" no es que gane ese equipo
(si queda otra cosa); el 🎯 se queda, porque la casa ya lo cuenta en el momio
(medido en 66,292 equipo-partidos). La regla de 4+ fuera sigue igual y se mide
cada semana (lineup_changes).
"""

import math
from types import SimpleNamespace

import numpy as np
import pandas as pd
from sqlalchemy import text

from src.utils.log import get_logger
from src.utils.min_odds import min_american, to_american

log = get_logger(__name__)

MIN_GAP, MAX_GAP = 0.03, 0.08
MOVED_AGAINST = 0.03
MIN_ODDS, MAX_ODDS = 1.40, 3.80
# Promedio de las casas / mejor momio en mercados de dos (más/menos 2.5: 0.961,
# medido el 22-oct-26): el precio de PlayDoit donde solo hay mejor momio
TWO_WAY_AVG_RATIO = 0.96
RHO = -0.09                  # el del ajuste Dixon-Coles semanal
SNAPSHOT_HOURS = 72          # los mismos 3 días que muestra el dashboard
CROSS_LEAGUE = ("uefa_champs", "uefa_europa", "conference", "libertadores", "sudamericana",
                "concacaf_champions")

# (lado, columna de model_vs_sharp, columna de Pinnacle, mejor momio, promedio, mercado, nombre)
SIDES = (("home", "p_home", "pin_home", "home_odds", "consensus_home_odds", "home_win", "Gana el local"),
         ("draw", "p_draw", "pin_draw", "draw_odds", "consensus_draw_odds", "draw", "Empate"),
         ("away", "p_away", "pin_away", "away_odds", "consensus_away_odds", "away_win", "Gana el visitante"))

PICKS_DDL = """
    CREATE TABLE IF NOT EXISTS program_picks (
        id SERIAL PRIMARY KEY,
        match TEXT NOT NULL, match_date TIMESTAMPTZ NOT NULL, league TEXT, display TEXT,
        market TEXT NOT NULL, label TEXT, model_prob NUMERIC, market_prob NUMERIC,
        lean BOOLEAN, min_us INT, best_odds NUMERIC, playdoit_odds NUMERIC, value BOOLEAN,
        picked_at TIMESTAMPTZ DEFAULT NOW(),
        result TEXT, profit NUMERIC, resolved_at TIMESTAMPTZ,
        UNIQUE (match, match_date)
    )
"""
# source: 'reconstruido' = hecho después con lo guardado antes del partido
# (backfill_picks); NULL = guardado en su momento. family: Ganador, Goles,
# Ambos anotan, Córners, Tarjetas. reason: por qué el pick no pasa la regla
# (NULL = la pasa). Sin pick (el programa no se inclina por nada con
# precio): market NULL y reason. lineup: NULL = el pick todavía no vio la
# alineación; "confirmada" (y quién trae 4+ fuera) = se recalculó con ella.
PICKS_ALTERS = ("ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS source TEXT",
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS family TEXT",
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS reason TEXT",
                "ALTER TABLE program_picks ALTER COLUMN market DROP NOT NULL",
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS lineup TEXT",
                # el pick cambió al recalcularse (30-oct-26): cuál era y cuándo
                # cambió (lo usaba "Partidos de hoy" en Telegram hasta el 20-nov-26)
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS prev_label TEXT",
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS prev_star BOOLEAN",
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS changed_at TIMESTAMPTZ",
                # el pick de antes de la alineación (5-nov-26): cuál era, si era
                # 🎯, su momio, cuándo vio la alineación y cómo habría salido
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS pre_lineup_label TEXT",
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS pre_lineup_market TEXT",
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS pre_lineup_star BOOLEAN",
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS pre_lineup_odds NUMERIC",
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS pre_lineup_at TIMESTAMPTZ",
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS pre_lineup_result TEXT",
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS pre_lineup_profit NUMERIC",
                # v2.9.0: se cobró por el Pago Anticipado de PlayDoit (early_payout.py)
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS pa_paid BOOLEAN",
                # por qué no tiene 🎯, dicho por el favorito (star_note, 6-nov-26)
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS star_note TEXT",
                # aviso de que un grande de nombre viene mal (big_names, 13-nov-26). Solo informa
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS form_note TEXT",
                # las bajas que pesan (26-nov-26, lineup_marks): solo marca, no quita el 🎯
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS lineup_mark TEXT",
                # castigado (v2.27.0, 10-dic-26, pick_punish): se guarda y se cobra, pero no sale
                # en Próximos, Partidos, Resultados, el dinero ni Telegram; se ve en Castigados
                "ALTER TABLE program_picks ADD COLUMN IF NOT EXISTS punished BOOLEAN")
_COLS = ("match", "match_date", "league", "display", "market", "label", "family", "reason", "model_prob",
         "market_prob", "lean", "min_us", "best_odds", "playdoit_odds", "value", "lineup", "star_note",
         "form_note", "lineup_mark", "punished")

NO_EDGE = "Sin ventaja: el programa ve lo mismo que el mercado"
TOO_FAR = "El programa se separa demasiado del mercado: probablemente se equivoca"
MOVED = "El mercado se movió en contra después del análisis (alineaciones o noticias)"
CROSS = "Equipos de ligas distintas: falta ajustar por la fuerza de cada liga"
NO_PRICE = "Sin momio en rango para lo que el programa cree"
STALE = "El programa ya no lo evalúa: poca historia de estos equipos para opinar"
# 24-oct-26 (el dueño: "aunque tenga poca historia quiero ver el pick"): el
# partido se analiza igual y su pick se ve, nunca 🎯, con el detalle de
# model_vs_sharp.low_history
LOW_HISTORY = "Poca historia para apostar"
# 26-oct-26, el dueño: "ponemos los picks mucho antes de que la lista de
# alineaciones esté lista… no es correcto poner que un equipo ganará cuando no
# tiene a jugadores importantes o sale con equipo suplente". El closing guarda
# la alineación (~1 h antes) y DESPUÉS recalcula el pick: si al equipo que el
# pick da por ganador le faltan 4+ titulares habituales (el umbral de las
# alertas: contra el cierre su rival gana +2.6 pt con 4 fuera y +8.2 con 5+),
# ese pick no es 🎯 y el pick pasa a lo mejor que quede de lo que el programa cree.
WEAKENED = "Alineación: a {team} le faltan {n} titulares habituales ({names})"
LINEUP_OK = "confirmada"
# 2-nov-26, el dueño: "haz el filtro aprendido por región para América". Los
# 🎯 de América iban 25 de 59 contra 31.1 que esperaba el mercado (−14.15u)
# y perdían con cualquier ventaja (3-4 pt, 5-6, 6-8): pedir más ventaja no
# los arreglaba. Mientras el filtro está prendido (src/models/filter_learner.py,
# lo decide el weekly con resultados), el pick se ve igual, nunca 🎯.
REGION_PAUSED = "Región {region} en pausa: sus 🎯 pierden contra el mercado (filtro aprendido)"
REGION_NAMES = {"america": "América"}
STRONG_FAV = 0.65             # favorito fuerte: 65%+ en Pinnacle sin margen (v2.9.0)
MIN_FAV_ODDS = 1.20           # −500: más corto no entra al bono del parlay de PlayDoit
# Lo que el favorito fuerte gana de más sobre Pinnacle sin margen: el sesgo
# (+2.5-4 pts) y el pago anticipado (+1.26). Con 3.5 pts el momio mínimo queda
# ≈ el promedio de las casas, donde el historial da ≈ 0% sin pago anticipado.
FAV_EDGE = 0.035
# 12-nov-26, el dueño (1a): al favorito de 65 a 70 de cada 100, el 🎯 solo si su momio estimado
# de PlayDoit llega al mínimo. En el historial (ligas con pago anticipado, 2012-26) el de 65 a 70
# que no llegaba perdió 6.8 por cada 100 apostados en las tres épocas (−10.2, −3.6, −8.3) y con el
# pago anticipado sigue perdiendo ~4; el que sí llegaba dejó +0.5 (~+3 con pago anticipado). De 70
# para arriba no hay diferencia (+2.2 contra +1.7) y no se exige.
PRICE_BAND = 0.70
# 30-nov-26, el dueño (J1): le puede faltar hasta 1% para llegar al mínimo. En el historial (2,921
# favoritos de 65 a 70, 2012-26) el que se quedaba corto por menos de 1% ganó 73 de cada 100 cuando
# Pinnacle decía 67.4 (z +2.3) y dejó +2.6 de cada 100, como el que llegaba (+0.5); el que se quedaba
# corto por más perdió 13.6 de cada 100 (n=485; en las tres épocas). La regla con 1% de tolerancia
# deja +0.8 (+0.8, +1.7, −0.7 por época) contra +0.5, con 23 🎯 de 65 a 70 más por año; con los
# momios de hoy (el promedio de las casas va ~1.7% abajo de Pinnacle) casi todos los que se quedaban
# sin 🎯 eran de los de menos de 1% (9 de 11 del 17-oct al 29-nov).
PRICE_TOLERANCE = 0.01
NOT_STRONG = "No es el muy favorito: el 🎯 es solo para un equipo muy favorito en una liga con pago anticipado"
# Por qué un partido no tiene 🎯, dicho por el favorito (6-nov-26, el dueño:
# "no entiendo nada eso de al favorito de 65%"). El motivo guardado (reason)
# habla del pick que se ve; este, del 🎯: con la regla de v2.9.0 el 🎯 es solo
# del favorito, así que sin 🎯 siempre hay algo del favorito que no cumple.
# Antes de los dos puntos, lo corto que cabe en la tarjeta.
STAR_NO_ODDS = "No hay momios del ganador: sin ellos no se sabe quién es el favorito"
STAR_NO_FAV = ("No hay favorito claro: el 🎯 es solo para un equipo muy favorito, que según Pinnacle gana "
               "65 de cada 100 partidos así o más. Aquí el más favorito es {team}, con {pct} de cada 100")
STAR_NO_PA = ("{team} es muy favorito, pero esta liga no tiene pago anticipado: gana {pct} de cada 100 según "
              "Pinnacle, pero en esta liga PlayDoit no paga como ganada la apuesta cuando el equipo va 2 goles "
              "arriba. Sin eso, a la larga, apostarle al favorito sale tablas")
STAR_NO_PRICE = ("No hay momio de PlayDoit para {team}: es muy favorito ({pct} de cada 100 según Pinnacle), "
                 "pero sin su momio no se sabe si paga lo suficiente")
STAR_SHORT = ("{team} paga muy poco ({us}): es muy favorito ({pct} de cada 100 según Pinnacle), pero más "
              "corto que -500 casi no deja ganancia y no entra al bono del parlay")
# 14-nov-26 (v2.14.0), el dueño, después de ver que la regla del nombre dejaba 6 de cada 10 🎯: "no quiero que
# esto vaya dando menos por estricto… quiero tener más y que se ganen también". Eligió (1):
#  - el nombre ya no QUITA el 🎯: es una marca. El grande de su liga que viene ganando lleva ⭐ ("de los más
#    firmes": gana 81 de cada 100 contra 75 del resto de los favoritos). El pick es el mismo con marca o sin ella.
#  - el 🎯 se amplía al favorito de WIDE_FAV o más en las ligas de Europa y Asia sin pago anticipado que tienen
#    historial (WIDE_LEAGUES). Ahí gana 79 de cada 100 (Europa) y 83 (Asia), pero casi no deja (+0.1 y +0.6 por
#    cada 100): más picks con el mismo acierto, no más margen. América queda fuera (76 de cada 100 y −1.3).
# En el historial: de 13 a 16-17 🎯 por semana, 79 de cada 100, +0.7 por cada 100 (positivo en las tres épocas).
WIDE_LEAGUES = ("soccer_efl_champ", "soccer_england_league1", "soccer_england_league2", "soccer_france_ligue_two",
                "soccer_germany_bundesliga2", "soccer_italy_serie_b", "soccer_spain_segunda_division", "soccer_spl",
                "soccer_norway_eliteserien", "soccer_sweden_allsvenskan", "soccer_japan_j_league",
                "soccer_china_superleague")
WIDE_FAV = 0.70               # sin pago anticipado no hay con qué pagar al favorito de 65 a 70
STAR_WIDE_SHORT = ("{team} no llega a muy favorito para esta liga: gana {pct} de cada 100 según Pinnacle y, como "
                   "aquí no hay pago anticipado, el 🎯 pide 70 o más")
FIRM_NOTE = ("⭐ {team} es de los más firmes: es de los 4 grandes de su liga y viene ganando ({pts} puntos de sus "
             "últimos 30). Los favoritos así ganan 81 de cada 100")
STAR_LOW_PRICE = ("{team} paga poco para lo que gana ({us}): es muy favorito ({pct} de cada 100 según Pinnacle), "
                  "pero a ese precio, a la larga, se pierde. Vale la pena solo si PlayDoit lo paga a {min_us} o mejor")


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def devig2(a, b) -> float | None:
    """Probabilidad sin margen del primer lado de un mercado de dos."""
    a, b = _num(a), _num(b)
    if not a or not b or a <= 1 or b <= 1:
        return None
    return (1 / a) / (1 / a + 1 / b)


def fair_1x2(u) -> list | None:
    """1X2 de Pinnacle sin margen con la última recarga de momios."""
    if u is None:
        return None
    odds = [_num(getattr(u, c, None)) for c in ("pin_home_odds", "pin_draw_odds", "pin_away_odds")]
    if not all(o and o > 1 for o in odds):
        return None
    inv = [1 / o for o in odds]
    return [x / sum(inv) for x in inv]


def playdoit_estimate(consensus, ratio=None):
    """Momio estimado de PlayDoit: el promedio de las casas por lo que PlayDoit
    paga frente al promedio, aprendido de las capturas (playdoit_prices);
    sin capturas suficientes, el promedio tal cual. Decimal o None."""
    c = _num(consensus)
    if not c or c <= 1:
        return None
    r = _num(ratio) or 1.0
    return max(1.01, c * r)


def cross_league(league) -> bool:
    return any(k in str(league or "").lower() for k in CROSS_LEAGUE)


def goals_matrix(lam_h, lam_a, model_1x2, p_over25=None):
    """Matriz de marcadores del programa: la Poisson de sus goles esperados,
    escalada para dar su mismo más de 2.5 y repartida en su mismo 1X2. Así
    las líneas 1.5 y 3.5 cuadran con lo que ya dijo. None sin datos."""
    from src.models.asian_handicap_model import consistent_score_matrix
    lh, la = _num(lam_h), _num(lam_a)
    if not lh or not la or None in model_1x2:
        return None
    po = _num(p_over25)
    k = 1.0
    if po is not None and 0.05 < po < 0.95:
        lo, hi = 0.3, 3.0
        for _ in range(40):
            k = (lo + hi) / 2
            m = consistent_score_matrix(lh * k, la * k, model_1x2, rho=RHO)
            if _over(m, 2.5) < po:
                lo = k
            else:
                hi = k
    return consistent_score_matrix(lh * k, la * k, model_1x2, rho=RHO)


def _over(m, line: float) -> float:
    i, j = np.indices(m.shape)
    return float(m[(i + j) > line].sum())


def _cand(market, label, family, p, mk, best, playdoit):
    return {"market": market, "label": label, "family": family, "model": p, "market_prob": mk,
            "best_odds": _num(best), "playdoit_odds": _num(playdoit)}


def candidates(model: list, lam: tuple, p_over25, p_btts, u, props: dict | None = None, ratio=None) -> list:
    """Cada apuesta con precio real del partido: probabilidad del programa,
    la del mercado sin margen y el momio estimado de PlayDoit."""
    g = (lambda col: getattr(u, col, None) if u is not None else None)
    out = []
    pin = fair_1x2(u)
    if pin and None not in model:
        for (_, _, _, best_col, cons_col, market, label), p, mk in zip(SIDES, model, pin):
            out.append(_cand(market, label, "Ganador", p, mk, g(best_col), playdoit_estimate(g(cons_col), ratio)))
    po = _num(p_over25)
    mk = devig2(g("consensus_over25_odds"), g("consensus_under25_odds")) or devig2(g("over25_odds"), g("under25_odds"))
    if po is not None and mk is not None:
        out.append(_cand("over25", "Más de 2.5 goles", "Goles", po, mk, g("over25_odds"),
                         playdoit_estimate(g("consensus_over25_odds"), ratio)))
        out.append(_cand("under25", "Menos de 2.5 goles", "Goles", 1 - po, 1 - mk, g("under25_odds"),
                         playdoit_estimate(g("consensus_under25_odds"), ratio)))
    # 1.5 y 3.5: la línea principal de Pinnacle si es esa; si no (30-oct-26),
    # la línea alterna de las casas (alternate_totals, sin margen del promedio)
    pin_line, mat = _num(g("pin_total_line")), None
    est = lambda o: _num(o) * TWO_WAY_AVG_RATIO if _num(o) else None
    for line, k in ((1.5, "15"), (3.5, "35")):
        mk = devig2(g("pin_total_over_odds"), g("pin_total_under_odds")) if pin_line == line else None
        if mk is not None:
            best, pdo = (None, None), (est(g("pin_total_over_odds")), est(g("pin_total_under_odds")))
        else:
            cons = (g(f"consensus_over{k}_odds"), g(f"consensus_under{k}_odds"))
            best = (g(f"over{k}_odds"), g(f"under{k}_odds"))
            mk = devig2(*cons) or devig2(*best)
            pdo = tuple(playdoit_estimate(c, ratio) or est(b) for c, b in zip(cons, best))
        if mk is None:
            continue
        mat = goals_matrix(lam[0], lam[1], model, po) if mat is None else mat
        if mat is None:
            break
        pov = _over(mat, line)
        out.append(_cand(f"over_{line}", f"Más de {line} goles", "Goles", pov, mk, best[0], pdo[0]))
        out.append(_cand(f"under_{line}", f"Menos de {line} goles", "Goles", 1 - pov, 1 - mk, best[1], pdo[1]))
    pb = _num(p_btts)
    mk = devig2(g("btts_yes_odds"), g("btts_no_odds"))
    if pb is not None and mk is not None:
        out.append(_cand("btts", "Ambos anotan", "Ambos anotan", pb, mk, g("btts_yes_odds"),
                         _num(g("btts_yes_odds")) * TWO_WAY_AVG_RATIO))
        out.append(_cand("btts_no", "No anotan ambos", "Ambos anotan", 1 - pb, 1 - mk, g("btts_no_odds"),
                         _num(g("btts_no_odds")) * TWO_WAY_AVG_RATIO))
    for prop, fam, name in (("corners", "Córners", "córners"), ("cards", "Tarjetas", "tarjetas")):
        p_over = (props or {}).get(prop)              # fn(línea) → P(más de)
        line = _num(g(f"{prop}_line"))
        mk = devig2(g(f"{prop}_over_odds"), g(f"{prop}_under_odds"))
        if p_over is None or line is None or mk is None:
            continue
        pov = p_over(line)
        out.append(_cand(f"{prop}_over_{line}", f"Más de {line} {name}", fam, pov, mk, g(f"{prop}_over_odds"),
                         _num(g(f"{prop}_over_odds")) * TWO_WAY_AVG_RATIO))
        out.append(_cand(f"{prop}_under_{line}", f"Menos de {line} {name}", fam, 1 - pov, 1 - mk,
                         g(f"{prop}_under_odds"), _num(g(f"{prop}_under_odds")) * TWO_WAY_AVG_RATIO))
    return out


def _why(c: dict, then: dict | None, unadjusted_cross: bool) -> str | None:
    """Por qué el candidato no pasa la regla; None si la pasa."""
    if unadjusted_cross:
        return CROSS
    gap = c["model"] - c["market_prob"]
    if gap < MIN_GAP:
        return NO_EDGE
    if gap > MAX_GAP:
        return TOO_FAR
    before = (then or {}).get(c["market"])
    if before is not None and before - c["market_prob"] >= MOVED_AGAINST:
        return MOVED
    if c["playdoit_odds"] is None or not (MIN_ODDS <= c["playdoit_odds"] <= MAX_ODDS):
        return NO_PRICE
    return None


def choose(cands: list, then: dict | None = None, league=None, adjusted: bool = False,
           weak: dict | None = None) -> tuple:
    """(pick, motivo). then: {mercado: probabilidad del mercado cuando el
    programa analizó el partido}, para la regla del movimiento en contra.
    adjusted: el partido entre ligas se analizó con la fuerza de cada liga.
    weak: {mercado: motivo} de los ganadores con la alineación debilitada
    (lineup_check). De lo que pasa la regla, el de mayor diferencia (motivo
    None). Si nada la pasa, igual hay pick: de lo que el programa cree, donde
    más se separa del mercado, con el motivo por el que no pasa; el equipo
    debilitado solo si no queda otra cosa. Sin nada que el programa crea con
    precio: (None, NO_PRICE)."""
    weak = weak or {}
    fav = max((c["model"] for c in cands if c["family"] == "Ganador"), default=None)
    leaning = [c for c in cands if (c["model"] >= fav - 1e-9 if c["family"] == "Ganador" else c["model"] >= 0.5)]
    if not leaning:
        return None, NO_PRICE
    unadjusted = cross_league(league) and not adjusted
    why = [(c, weak.get(c["market"]) or _why(c, then, unadjusted)) for c in leaning]
    ok = [c for c, w in why if w is None]
    gap = (lambda c: c["model"] - c["market_prob"])
    if ok:
        return max(ok, key=gap), None
    rest = [cw for cw in why if cw[0]["market"] not in weak] or why
    return max(rest, key=lambda cw: gap(cw[0]))


def lineup_check(home: str, away: str, absent: dict | None) -> tuple:
    """(weak, nota) de un partido con la alineación publicada. absent:
    {"home": absences(), "away": absences()} (lineup_alerts.absences; un lado
    que falta = ese equipo no tiene alineación todavía). weak: {mercado:
    motivo} del ganador al que le faltan 4+ titulares habituales; nota: lo que
    se guarda en program_picks.lineup (None = el pick no vio la alineación)."""
    from src.models.lineup_alerts import TRIGGER_MISSING
    from dashboard.display import team_name
    if not absent or absent.get("home") is None or absent.get("away") is None:
        return {}, None
    weak, notes = {}, []
    for side, team, market in (("home", home, "home_win"), ("away", away, "away_win")):
        a = absent[side]
        if a.get("known") and len(a["missing"]) >= TRIGGER_MISSING:
            n = len(a["missing"])
            names = ", ".join(a["missing"][:6]) + ("…" if n > 6 else "")
            weak[market] = WEAKENED.format(team=team_name(team), n=n, names=names)
            notes.append(f"{team_name(team)} con {n} fuera")
    return weak, LINEUP_OK + (": " + "; ".join(notes) if notes else "")


def lineup_marks(home: str, away: str, absent: dict | None) -> dict:
    """{mercado: marca} del ganador al que le pesan las bajas (26-nov-26,
    lineup_alerts.mark_text): le faltan los que meten un tercio de sus goles
    o le cambia la defensa. Cualquier equipo, favorito o no. No quita el 🎯:
    solo cambia el pick para seguir (decide) y se ve (lineup_mark)."""
    from src.models.lineup_alerts import mark_text
    from dashboard.display import team_name
    if not absent or absent.get("home") is None or absent.get("away") is None:
        return {}
    out = {}
    for side, team, market in (("home", home, "home_win"), ("away", away, "away_win")):
        txt = mark_text(absent[side]) if absent[side].get("known") else None
        if txt:
            out[market] = f"A {team_name(team)} {txt}"
    return out


def lineup_view(home: str, away: str, absent: dict | None) -> tuple:
    """(weak, nota, marcas): lo que el pick ve de la alineación publicada."""
    weak, note = lineup_check(home, away, absent)
    return weak, note, lineup_marks(home, away, absent)


def lineup_parts(got) -> tuple:
    """(weak, nota, marcas) de lo que da lineups_for (dos o tres partes)."""
    got = tuple(got or ({}, None))
    return (got + ({},))[:3]


def mark_of(soft: dict | None) -> str | None:
    """La marca que se guarda (lineup_mark): la del local y la del visitante."""
    return " · ".join(soft[m] for m in ("home_win", "away_win") if m in (soft or {})) or None


def _row(r: dict, kick, display, pick_: dict | None, reason: str | None, source=None, lineup=None,
         star_note=None, form_note=None, lineup_mark=None, punished=()) -> dict:
    """punished: los tipos de pick castigados (pick_punish): el pick sin 🎯 de uno de ellos sale marcado."""
    from src.models.pick_punish import flag
    base = {"match": str(r["match"]).lower(), "match_date": pd.Timestamp(kick).to_pydatetime(),
            "league": r.get("league"), "display": display, "source": source, "lineup": lineup,
            "star_note": star_note if pick_ and reason else None,
            "form_note": form_note if pick_ else None,     # con 🎯 o sin él: es un aviso, no un motivo
            "lineup_mark": lineup_mark,                    # las bajas que pesan (26-nov-26): solo marca
            "punished": flag(pick_["market"] if pick_ else None, reason, punished)}
    if not pick_:
        return {**base, **{c: None for c in ("market", "label", "family", "model_prob", "market_prob", "lean",
                                             "min_us", "best_odds", "playdoit_odds", "value")}, "reason": reason}
    if pick_.get("strong"):           # v2.9.0: el mínimo sale del mercado, no del programa
        min_us = favourite_min_us(pick_["market_prob"])
    else:
        min_us = min_american(pick_["model"], pin_prob=pick_["market_prob"])
    est_us = to_american(pick_["playdoit_odds"]) if pick_["playdoit_odds"] else None
    return {**base, "market": pick_["market"], "label": pick_["label"], "family": pick_["family"], "reason": reason,
            "model_prob": round(pick_["model"], 3), "market_prob": round(pick_["market_prob"], 3), "lean": True,
            "min_us": min_us, "best_odds": pick_["best_odds"], "playdoit_odds": pick_["playdoit_odds"],
            "value": bool(min_us is not None and est_us is not None and est_us >= min_us)}


def match_key(home, away, normalize=None) -> str:
    if normalize:
        home, away = normalize(home), normalize(away)
    return f"{str(home).lower()} vs {str(away).lower()}"


def _market_then(r: dict, then_snap, ratio=None) -> dict:
    """{mercado: probabilidad del mercado} en la foto de cuando se analizó."""
    if then_snap is None:
        return {}
    model = [_num(r.get(c)) for _, c, *_ in SIDES]
    cs = candidates(model, (r.get("lam_home"), r.get("lam_away")), r.get("p_over25"), r.get("p_btts"),
                    SimpleNamespace(**then_snap) if isinstance(then_snap, dict) else then_snap, None, ratio)
    return {c["market"]: c["market_prob"] for c in cs}


def model_1x2(r: dict, bias: dict | None = None) -> list:
    """El 1X2 del programa de una fila de model_vs_sharp (que lo guarda CRUDO,
    para aprender el sesgo) con el sesgo de su región ya descontado, como lo
    usa el pipeline (side_bias.program_probs; 22-oct-26: el pick usaba el crudo)."""
    from src.models.side_bias import program_probs
    p = program_probs(r, bias)
    return [p["home_win"], p["draw"], p["away_win"]]


def favourite_min_us(market_prob: float, tolerance: float = PRICE_TOLERANCE) -> int:
    """El momio mínimo (americano) del favorito fuerte: su probabilidad de Pinnacle + FAV_EDGE, con
    PRICE_TOLERANCE (30-nov-26: le puede faltar hasta 1%). Es el que se ve en el dashboard y en
    Telegram; tolerance=0 da el de antes."""
    return to_american(1 / (market_prob + FAV_EDGE) * (1 - tolerance))


def reaches_minimum(c: dict, tolerance: float = PRICE_TOLERANCE) -> bool:
    """¿El momio estimado de PlayDoit del favorito llega a su mínimo? La misma
    cuenta, en momio americano, que el `value` que guarda el pick."""
    return bool(c.get("playdoit_odds")) and to_american(c["playdoit_odds"]) >= favourite_min_us(c["market_prob"], tolerance)


def strong_favourite(cs: list, league) -> dict | None:
    """El favorito fuerte de un partido: el ganador con momio de PlayDoit de
    MIN_FAV_ODDS o más y
    - en una liga con pago anticipado, STRONG_FAV o más en Pinnacle sin margen
      (v2.9.0); por debajo de PRICE_BAND, además, su momio estimado tiene que
      llegar al mínimo (12-nov-26);
    - en una liga de WIDE_LEAGUES (sin pago anticipado, v2.14.0), WIDE_FAV o más.
    None si no hay."""
    from src.models.early_payout import PA_LEAGUES
    lg = str(league or "")
    wide = lg in WIDE_LEAGUES and lg not in PA_LEAGUES
    if lg not in PA_LEAGUES and not wide:
        return None
    cut = WIDE_FAV if wide else STRONG_FAV
    fav = [c for c in cs or [] if c["market"] in ("home_win", "away_win") and c["market_prob"] is not None
           and c["market_prob"] >= cut and c["playdoit_odds"] and c["playdoit_odds"] >= MIN_FAV_ODDS]
    best = max(fav, key=lambda c: c["market_prob"]) if fav else None
    if best is not None and not wide and best["market_prob"] < PRICE_BAND and not reaches_minimum(best):
        return None
    return best


def shown_pct(p: float, *cuts) -> str:
    """Los "de cada 100" de una nota. Entero, salvo cuando el redondeo lo dejaría
    parado justo en un corte que el equipo NO alcanza: con 69.7 la nota diría
    "70 de cada 100" y a la vez que le falta precio por ganar menos de 70 (visto
    el 13-nov-26 al repetir partidos reales: Besiktas, 69.7). Ahí va con un
    decimal, hacia abajo, para que la nota no se contradiga. La regla no cambia."""
    whole = round(p * 100)
    if any(whole == round(c * 100) and p < c for c in cuts):
        return f"{math.floor(p * 1000) / 10:.1f}"
    return str(whole)


def firm_note(groups: dict | None, market, team) -> str | None:
    """La marca ⭐ del 🎯 (v2.14.0): su equipo es de los 4 grandes de su liga y
    viene ganando (big_names.groups_of_match: grupo "good"). None si no. Es una
    marca: no decide nada."""
    g = (groups or {}).get(market)
    return FIRM_NOTE.format(team=team, pts=g[1]) if g and g[0] == "good" else None


def no_star_note(cs: list, league, weak: dict | None = None, teams=("el local", "el visitante")) -> str | None:
    """Por qué el partido no tiene 🎯, dicho por su favorito y en palabras del
    dueño (6-nov-26). Revisa lo mismo que strong_favourite, en orden: que haya
    momios del ganador, que el favorito llegue a STRONG_FAV, la liga con pago
    anticipado, su momio de PlayDoit y su alineación. teams: (local, visitante)
    como se ven. Entre el momio corto y la alineación, el precio del favorito
    de menos de PRICE_BAND (12-nov-26). None si cumple todo (entonces es 🎯)."""
    from src.models.early_payout import PA_LEAGUES
    wins = [c for c in cs or [] if c["market"] in ("home_win", "away_win") and c["market_prob"] is not None]
    if not wins:
        return STAR_NO_ODDS
    fav = max(wins, key=lambda c: c["market_prob"])
    team = teams[0] if fav["market"] == "home_win" else teams[1]
    pct = shown_pct(fav["market_prob"], STRONG_FAV, PRICE_BAND)
    if fav["market_prob"] < STRONG_FAV:
        return STAR_NO_FAV.format(team=team, pct=pct)
    wide = str(league or "") in WIDE_LEAGUES and str(league or "") not in PA_LEAGUES
    if wide and fav["market_prob"] < WIDE_FAV:           # liga sin pago anticipado: pide 70 o más (v2.14.0)
        return STAR_WIDE_SHORT.format(team=team, pct=shown_pct(fav["market_prob"], WIDE_FAV))
    if str(league or "") not in PA_LEAGUES and not wide:
        return STAR_NO_PA.format(team=team, pct=pct)
    if not fav["playdoit_odds"]:
        return STAR_NO_PRICE.format(team=team, pct=pct)
    if fav["playdoit_odds"] < MIN_FAV_ODDS:
        from src.utils.min_odds import fmt_american
        return STAR_SHORT.format(team=team, pct=pct, us=fmt_american(to_american(fav["playdoit_odds"])))
    if not wide and fav["market_prob"] < PRICE_BAND and not reaches_minimum(fav):
        from src.utils.min_odds import fmt_american
        return STAR_LOW_PRICE.format(team=team, pct=pct, us=fmt_american(to_american(fav["playdoit_odds"])),
                                     min_us=fmt_american(favourite_min_us(fav["market_prob"])))
    return (weak or {}).get(fav["market"])


def decide(r: dict, u, then_snap=None, props=None, ratio=None, bias=None, weak=None, paused=(),
           soft=None) -> tuple:
    """(pick, motivo) para una fila de model_vs_sharp con los momios de ahora
    (u) y los de cuando se analizó (then_snap). bias: sesgo por lado aprendido.
    weak: los ganadores con la alineación debilitada (lineup_check). paused:
    regiones (side_bias.region_of) con el 🎯 en pausa por el filtro aprendido.
    soft: los ganadores marcados por el peso de las bajas (lineup_marks): no
    le quitan el 🎯 al favorito fuerte, pero el pick para seguir los evita
    como a weak (26-nov-26).
    v2.9.0: el 🎯 es solo el favorito fuerte (strong_favourite); los demás
    picks se ven sin 🎯."""
    from src.models.side_bias import is_skipped, region_of
    if is_skipped(r):                  # la última corrida ya no lo evaluó (22-oct-26)
        return None, STALE
    cs = _candidates_of(r, u, props, ratio, bias)
    if cs is None:
        return None, NO_EDGE
    weak = weak or {}
    fav = strong_favourite(cs, r.get("league"))
    if fav is not None and fav["market"] not in weak:
        return {**fav, "strong": True}, None
    pick, why = choose(cs, _market_then(r, then_snap, ratio), r.get("league"), _num(r.get("league_factor")) is not None,
                       {**(soft or {}), **weak})
    low = r.get("low_history")
    if pick and low and not (isinstance(low, float) and pd.isna(low)):
        why = f"{LOW_HISTORY}: {low}"                     # se ve el pick, nunca 🎯
    region = region_of(r.get("league"))
    if pick and why is None and region in paused:         # pasa la regla: se ve igual, sin 🎯
        why = REGION_PAUSED.format(region=REGION_NAMES.get(region, region))
    if pick and why is None:                              # v2.9.0: el 🎯 es solo del favorito fuerte
        why = (weak.get(fav["market"]) or NOT_STRONG) if fav is not None else NOT_STRONG
    return pick, why


def _candidates_of(r: dict, u, props=None, ratio=None, bias=None) -> list | None:
    """Los candidatos de un partido de model_vs_sharp con el modelo corregido
    (None sin 1X2 del programa). Los mismos para el pick y para la vista."""
    from src.models.side_bias import program_probs
    probs = program_probs(r, bias)                 # 1X2, goles y ambos anotan ya corregidos (23-oct-26)
    model = [probs["home_win"], probs["draw"], probs["away_win"]]
    if None in model:
        return None
    cs = candidates(model, (r.get("lam_home"), r.get("lam_away")), probs["over25"], probs["btts"], u, props, ratio)
    pin = [_num(r.get(c)) for _, _, c, *_ in SIDES]
    if not any(c["family"] == "Ganador" for c in cs) and None not in pin:
        # sin momios del 1X2: el Pinnacle de cuando se analizó, sin precio
        cs += [_cand(market, label, "Ganador", p, mk, None, None)
               for (_, _, _, _, _, market, label), p, mk in zip(SIDES, model, pin)]
    return cs


EST_LINES = (1.5, 3.5)


def _poisson_cdf(lam: float, k: int) -> float:
    term = total = math.exp(-lam)
    for i in range(1, k + 1):
        term *= lam / i
        total += term
    return total


def _market_goals_lambda(p_over25: float) -> float | None:
    """Los goles totales (Poisson) que dan el más de 2.5 del mercado."""
    if not 0.02 < p_over25 < 0.98:
        return None
    lo, hi = 0.1, 9.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if 1 - _poisson_cdf(mid, 2) < p_over25:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def estimated_lines(r: dict, u, bias=None, have=()) -> list:
    """Más y menos de 1.5 y 3.5 sin momio real (26-oct-26, el dueño: "también
    se deben valorar el 2.5, ambos anotan o el menos 3.5"). El programa, con su
    matriz de marcadores (la misma de los picks); el mercado, ESTIMADO de su
    más/menos 2.5 sin margen (Poisson con el mismo más de 2.5). Solo para
    verlos: sin precio real no son candidatos al pick. have: los mercados que
    ya tienen momio real (la línea principal de Pinnacle o, desde el 30-oct-26,
    la alterna de las casas)."""
    from src.models.side_bias import program_probs
    probs = program_probs(r, bias)
    model = [probs["home_win"], probs["draw"], probs["away_win"]]
    g = (lambda col: getattr(u, col, None) if u is not None else None)
    mk25 = devig2(g("consensus_over25_odds"), g("consensus_under25_odds")) or devig2(g("over25_odds"), g("under25_odds"))
    if None in model or probs["over25"] is None or mk25 is None:
        return []
    mat = goals_matrix(r.get("lam_home"), r.get("lam_away"), model, probs["over25"])
    lam_m = _market_goals_lambda(mk25)
    if mat is None or lam_m is None:
        return []
    out = []
    for line in EST_LINES:
        if f"over_{line}" in have:
            continue
        pov, mov = _over(mat, line), 1 - _poisson_cdf(lam_m, int(line))
        out += [{"label": f"Más de {line} goles", "family": "Goles", "market": f"over_{line}", "model": pov,
                 "market_prob": mov, "estimated": True},
                {"label": f"Menos de {line} goles", "family": "Goles", "market": f"under_{line}", "model": 1 - pov,
                 "market_prob": 1 - mov, "estimated": True}]
    return out


def market_view(r: dict, u, ratio=None, bias=None) -> list:
    """Lo que vio el programa en cada mercado de un partido (26-oct-26, el
    dueño: "pusiste que ganaba el local… yo hubiera propuesto ambos anotan"):
    programa, mercado sin margen y diferencia, de la más a favor a la más en
    contra, con el momio mínimo de PlayDoit donde el programa ve más que el
    mercado. El pick sale de los que el programa cree (choose); aquí se ven
    todos, también los que descartó, y las líneas 1.5 y 3.5 estimadas."""
    cs = _candidates_of(r, u, None, ratio, bias) or []
    cs = cs + estimated_lines(r, u, bias, {c["market"] for c in cs})
    out = []
    for c in cs:
        m, mk = float(c["model"]), float(c["market_prob"])
        out.append({"label": c["label"], "family": c["family"], "market": c["market"],
                    "model": round(m, 3), "market_prob": round(mk, 3), "gap": round(m - mk, 3),
                    "estimated": bool(c.get("estimated")),
                    "min_us": min_american(m, pin_prob=mk) if m > mk else None})
    return sorted(out, key=lambda c: -c["gap"])


def _snap_index(snaps: pd.DataFrame, normalize=None) -> dict:
    idx = {}
    for s in (snaps.to_dict("records") if not snaps.empty else []):
        h, _, a = str(s["match"]).partition(" vs ")
        idx.setdefault(match_key(h, a, normalize), []).append(s)
    return idx


def _snap_before(idx: dict, key: str, kick, before) -> dict | None:
    """La foto de momios más reciente del partido antes de `before`."""
    k, b = pd.Timestamp(kick), pd.Timestamp(before)
    c = [s for s in idx.get(key, []) if abs((pd.Timestamp(s["kickoff"]) - k).total_seconds()) <= 3 * 3600
         and pd.Timestamp(s["captured_at"]) < b and pd.Timestamp(s["captured_at"]) < pd.Timestamp(s["kickoff"])]
    return max(c, key=lambda s: pd.Timestamp(s["captured_at"])) if c else None


def build_picks(mvs: pd.DataFrame, upcoming: pd.DataFrame, snaps: pd.DataFrame | None = None, ratio=None,
                normalize=None, props_for=None, bias=None, lineups_for=None, paused=(), form_for=None,
                groups_for=None, punished=()) -> list:
    """Función pura: el pick (o "sin pick" con su motivo) de cada partido de
    model_vs_sharp (la fila más reciente) con la última fila de
    upcoming_matches. snaps: odds_history, para los momios de cuando se
    analizó. props_for(home, away, league, kickoff) → {prop: fn(línea)}.
    bias: sesgo aprendido (side_bias: por lado, región y goles).
    lineups_for(home, away, kickoff) → (weak, nota[, marcas]) de lineup_view.
    paused: regiones con el 🎯 en pausa (filter_learner.paused_regions).
    form_for(local, visitante, liga, nombres) → aviso de que un grande de nombre
    viene mal (big_names). No entra a decide: el pick no cambia.
    groups_for(local, visitante, liga) → el grupo de cada lado por su nombre y
    cómo viene (big_names.groups_of_match): de ahí sale la marca ⭐ del 🎯
    (firm_note). Tampoco decide: v2.13.0 quitaba el 🎯 con esto y el dueño no
    quiso menos picks (v2.14.0).
    punished: los tipos de pick castigados (pick_punish, v2.27.0): el pick sin 🎯
    de uno de ellos se guarda igual, marcado; el pick no cambia."""
    from src.models.side_bias import drop_phantoms
    up = {match_key(r.home_team_norm, r.away_team_norm, normalize): r for r in upcoming.itertuples(index=False)}
    idx = _snap_index(snaps if snaps is not None else pd.DataFrame(), normalize)
    latest = {}
    order = mvs.sort_values("created_at") if "created_at" in mvs.columns else mvs
    for r in order.to_dict("records"):
        h, _, a = str(r["match"]).partition(" vs ")
        latest[(match_key(h, a, normalize), str(r["match_date"]))] = r
    rows = []
    for (key, _), r in drop_phantoms(latest).items():       # sin el horario viejo de un reprogramado
        u = up.get(key)
        then = _snap_before(idx, key, r["match_date"], r["created_at"]) if r.get("created_at") is not None else None
        h, _, a = key.partition(" vs ")
        props = props_for(h, a, r.get("league"), r["match_date"]) if props_for else None
        weak, lineup, soft = lineup_parts(lineups_for(h, a, r["match_date"]) if lineups_for else None)
        pk, why = decide(r, u, then, props, ratio, bias, weak, paused, soft)
        note = form = None
        if pk and (why or form_for or groups_for):
            from dashboard.display import team_name
            teams = (u.home_team, u.away_team) if u is not None else (team_name(h), team_name(a))
            if why:                            # sin 🎯: qué le falta al favorito (6-nov-26)
                note = no_star_note(_candidates_of(r, u, props, ratio, bias), r.get("league"), weak, teams)
            if form_for:                       # un grande de nombre que viene mal (13-nov-26): solo avisa
                form = form_for(h, a, r.get("league"), teams)
            if groups_for and not why:         # el 🎯 de un grande que viene ganando lleva ⭐ (v2.14.0): solo marca
                firm = firm_note(groups_for(h, a, r.get("league")),
                                 pk["market"], teams[0] if pk["market"] == "home_win" else teams[1])
                form = " · ".join(x for x in (firm, form) if x) or None
        rows.append(_row(r, r["match_date"], f"{u.home_team} vs {u.away_team}" if u is not None else None, pk, why,
                         lineup=lineup, star_note=note, form_note=form, lineup_mark=mark_of(soft),
                         punished=punished))
    return rows


_UPCOMING_SQL = """
    SELECT DISTINCT ON (home_team_norm, away_team_norm) *
    FROM upcoming_matches
    WHERE match_date BETWEEN NOW() AND NOW() + make_interval(hours => :h)
    ORDER BY home_team_norm, away_team_norm, updated_at DESC NULLS LAST
"""
_SNAPS_SQL = """
    SELECT match, kickoff, captured_at, home_odds, draw_odds, away_odds, over25_odds, under25_odds,
           btts_yes_odds, btts_no_odds, pin_home_odds, pin_draw_odds, pin_away_odds,
           consensus_home_odds, consensus_draw_odds, consensus_away_odds,
           consensus_over25_odds, consensus_under25_odds
    FROM odds_history
    WHERE kickoff BETWEEN CAST(:a AS timestamptz) AND CAST(:b AS timestamptz) AND captured_at < kickoff
"""
# 1-dic-26 (plan gratis de Neon): build_picks solo usa, de cada partido, la foto más
# reciente antes de su último análisis (_snap_before con el created_at de esa fila).
# Con esas horas (pocas: una por corrida de morning o evening) la base manda la
# última foto de cada partido antes de cada una, no todas las de los próximos 3
# días (2,322 filas, 0.5 MB el sábado 28-nov, en cada closing).
_SNAPS_LATEST_SQL = (_SNAPS_SQL
                     .replace("SELECT match, kickoff,", "SELECT DISTINCT ON (match, kickoff, x.bound) match, kickoff,", 1)
                     .replace("FROM odds_history", "FROM odds_history CROSS JOIN unnest(CAST(:bounds AS timestamptz[])) AS x(bound)", 1)
                     .replace("AND captured_at < kickoff", "AND captured_at < kickoff AND captured_at < x.bound", 1)
                     + "    ORDER BY match, kickoff, x.bound, captured_at DESC\n")


def analysis_times(mvs: pd.DataFrame, normalize=None) -> list:
    """Las horas del último análisis de cada partido (la fila que usa build_picks)."""
    if mvs.empty or "created_at" not in mvs.columns:
        return []
    latest = {}
    for r in mvs.sort_values("created_at").to_dict("records"):
        h, _, a = str(r["match"]).partition(" vs ")
        latest[(match_key(h, a, normalize), str(r["match_date"]))] = r["created_at"]
    return sorted({_utc(t).to_pydatetime() for t in latest.values() if t is not None and not pd.isna(t)})


def load_snaps(engine, mvs: pd.DataFrame, now, hours: int, normalize=None) -> pd.DataFrame:
    """Las fotos de momios que build_picks necesita para `mvs` (_SNAPS_LATEST_SQL);
    sin horas de análisis, todas, como antes."""
    p = {"a": now.to_pydatetime(), "b": (now + pd.Timedelta(hours=hours)).to_pydatetime()}
    bounds = analysis_times(mvs, normalize)
    if not bounds:
        return pd.read_sql(text(_SNAPS_SQL), engine, params=p)
    snaps = pd.read_sql(text(_SNAPS_LATEST_SQL), engine, params={**p, "bounds": bounds})
    return snaps.drop_duplicates(["match", "kickoff", "captured_at"]).reset_index(drop=True)


def _props_for(engine, leagues=None, teams=None, kickoffs=None):
    """fn(home, away, league, kickoff) → {"corners"|"cards": fn(línea)} con el
    modelo calibrado de córners y tarjetas (props_fair), lo de antes del partido.
    leagues/teams: solo la historia que necesitan esos partidos (10-nov-26).
    kickoffs: [(liga, inicio)] de esos partidos (1-dic-26, plan gratis de Neon):
    el promedio de cada liga sale sumado de la base (load_league_averages) y de
    los equipos solo bajan sus últimos partidos; el resultado es el mismo. Un
    partido que no venía en la lista pide su promedio aparte."""
    from src.models import props_fair as PF
    naive = lambda k: pd.Timestamp(k).tz_localize(None) if pd.Timestamp(k).tzinfo else pd.Timestamp(k)
    try:
        if kickoffs is None:
            hist, avgs = PF.load_history(engine, leagues=leagues, teams=teams), None
        else:
            hist = PF.load_history(engine, leagues=[], teams=teams)
            avgs = PF.load_league_averages(engine, [(lg, naive(k)) for lg, k in kickoffs])
    except Exception as e:
        log.warning(f"⚠️  Córners y tarjetas sin historia: {type(e).__name__}")
        return None

    def fn(home, away, league, kickoff):
        b = naive(kickoff)
        la = None
        if avgs is not None:
            if league is None or (isinstance(league, float) and pd.isna(league)):
                la = {p: None for p in PF.PROPS}
            else:
                key = (str(league), PF._naive(b))
                if key not in avgs:
                    avgs.update(PF.load_league_averages(engine, [key]))
                la = avgs.get(key) or {p: None for p in PF.PROPS}
        mp = PF.match_props(hist, home, away, league, b, league_avgs=la)
        return {p: (lambda line, mu=v["mu"], p=p: PF.prob_over(mu, line, PF.PROPS[p]["dispersion"]))
                for p, v in mp.items()}
    return fn


def _utc(t) -> pd.Timestamp:
    t = pd.Timestamp(t)
    return t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")


_UPCOMING_LINEUPS_SQL = """
    SELECT team, opponent, is_home, kickoff, starters, positions FROM lineups
    WHERE NOT completed AND kickoff BETWEEN NOW() - INTERVAL '3 hours' AND NOW() + INTERVAL '1 day'
"""


def _lineups_for(engine, normalize=None):
    """fn(home, away, kickoff) → (weak, nota, marcas) con las alineaciones
    publicadas de los próximos partidos (lineups sin terminar: el closing las
    guarda ~1 h antes, justo antes de este paso). None si no hay ninguna."""
    import json
    from src.models import lineup_alerts as LA
    try:
        try:
            lu = pd.read_sql(text(_UPCOMING_LINEUPS_SQL), engine)
        except Exception as e:                     # sin la columna de posiciones todavía (v2.17.0)
            if "positions" not in str(e):
                raise
            lu = pd.read_sql(text(_UPCOMING_LINEUPS_SQL.replace(", positions FROM", ", NULL AS positions FROM")),
                             engine)
        if lu.empty:
            return None
        profiles = LA.load_profiles(engine, sorted(set(lu["team"])))
    except Exception as e:
        # sin alineaciones el pick sale igual, pero que se vea: el dueño cuenta con que el pick las vio
        log.error(f"❌ Picks sin alineaciones ({type(e).__name__}: {str(e)[:120]}): no se revisan las bajas")
        return None
    idx = {}
    for r in lu.itertuples(index=False):
        home, away = (r.team, r.opponent) if r.is_home else (r.opponent, r.team)
        xi = r.starters if isinstance(r.starters, list) else json.loads(r.starters or "[]")
        pos = (r.positions if isinstance(r.positions, dict)
               else json.loads(r.positions) if isinstance(r.positions, str) else None) or {}
        prof = profiles.get(r.team)
        ab = LA.absences(xi, prof, pos) if prof else {"missing": [], "top_out": None, "known": False}
        idx.setdefault(match_key(home, away, normalize), []).append((_utc(r.kickoff), "home" if r.is_home else "away", ab))

    def fn(home, away, kickoff):
        k = _utc(kickoff)
        got = {side: ab for t, side, ab in idx.get(match_key(home, away, normalize), [])
               if abs((t - k).total_seconds()) <= 3 * 3600}
        return lineup_view(home, away, got)
    return fn


def load_bias(engine=None) -> dict | None:
    """El sesgo que descuenta el pipeline (model_state side_bias: por lado,
    región y goles)."""
    import json
    from src.models.side_bias import STATE_KEY
    if engine is None:
        from config.database import engine
    try:
        with engine.connect() as conn:
            row = conn.execute(text("SELECT value FROM model_state WHERE key = :k"), {"k": STATE_KEY}).first()
    except Exception as e:
        log.warning(f"⚠️  Picks sin sesgo por lado ({type(e).__name__}): se usa el 1X2 crudo")
        return None
    if not row or row[0] is None:
        return None
    return json.loads(row[0]) if isinstance(row[0], str) else dict(row[0])


def _ratio(engine):
    from src.models.playdoit_prices import playdoit_ratio
    try:
        rows = pd.read_sql(text("""SELECT decimal, consensus_decimal, boosted FROM playdoit_prices
                                   WHERE captured_at >= NOW() - INTERVAL '60 days'"""), engine)
        return playdoit_ratio(rows.to_dict("records")) if not rows.empty else None
    except Exception as e:
        # sin capturas todavía (la tabla no existe): el promedio tal cual. Otro
        # error cambiaría en silencio el momio estimado de PlayDoit (6-nov-26)
        if "does not exist" not in str(e):
            log.warning(f"⚠️  Momio de PlayDoit sin su ajuste medido ({type(e).__name__}): se usa el promedio")
        return None


# 🎯 = pasa la regla (reason vacío) y hay pick
_STAR_OLD = "(program_picks.reason IS NULL AND program_picks.market IS NOT NULL)"
_STAR_NEW = "(EXCLUDED.reason IS NULL AND EXCLUDED.market IS NOT NULL)"
_CHANGED = f"(program_picks.label IS DISTINCT FROM EXCLUDED.label OR {_STAR_OLD} IS DISTINCT FROM {_STAR_NEW})"
# en ON CONFLICT DO UPDATE, program_picks.* es la fila de antes del cambio
_CHANGE_SETS = (f"prev_label = CASE WHEN {_CHANGED} THEN program_picks.label ELSE program_picks.prev_label END, "
                f"prev_star = CASE WHEN {_CHANGED} THEN {_STAR_OLD} ELSE program_picks.prev_star END, "
                f"changed_at = CASE WHEN {_CHANGED} THEN NOW() ELSE program_picks.changed_at END")
# la primera vez que el pick ve la alineación (5-nov-26): se guarda el de antes
# tal cual estaba (pick, 🎯 y momio de PlayDoit de ese momento). Una sola vez:
# si después la alineación no se pudo leer y vuelve, no se pisa.
_FIRST_LINEUP = (f"(program_picks.pre_lineup_at IS NULL AND program_picks.lineup IS NULL "
                 f"AND EXCLUDED.lineup LIKE '{LINEUP_OK}%')")
_PRE_LINEUP_SETS = ", ".join(
    f"pre_lineup_{c} = CASE WHEN {_FIRST_LINEUP} THEN {old} ELSE program_picks.pre_lineup_{c} END"
    for c, old in (("label", "program_picks.label"), ("market", "program_picks.market"), ("star", _STAR_OLD),
                   ("odds", "program_picks.playdoit_odds"), ("at", "NOW()")))


def _upsert(conn, rows: list, where: str, track_changes: bool = False) -> None:
    """track_changes: el pick en vivo (snapshot_picks) anota cuándo cambió y
    el pick de antes de la alineación; la reconstrucción de picks pasados no."""
    cols = _COLS + ("source",)
    for i in range(0, len(rows), 200):
        part = rows[i:i + 200]
        values, params = [], {}
        for k, r in enumerate(part):
            values.append("(" + ", ".join(f":{c}{k}" for c in cols) + ")")
            params.update({f"{c}{k}": r[c] for c in cols})
        sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c not in ("match", "match_date"))
        conn.execute(text(f"""
            INSERT INTO program_picks ({", ".join(cols)}) VALUES {", ".join(values)}
            ON CONFLICT (match, match_date) DO UPDATE SET {_CHANGE_SETS + ", " + _PRE_LINEUP_SETS + ", " if track_changes else ""}{sets}, picked_at = NOW(),
                result = NULL, profit = NULL, resolved_at = NULL
            WHERE {where}
        """), params)


def _ensure(conn) -> None:
    conn.execute(text(PICKS_DDL))
    for a in PICKS_ALTERS:
        conn.execute(text(a))


KICK_LOCK_MIN = 5            # un partido que empieza en 5 min ya no se toca (como el filtro de abajo)


def frozen_by_espn(kicks: list, now, normalize=None) -> set:
    """Función pura: match_key de los partidos que según ESPN empiezan antes
    de now + KICK_LOCK_MIN aunque la hora del sistema diga que falta (kicks:
    filas de espn_kickoffs con home, away, kickoff, espn_kickoff)."""
    lock = pd.Timestamp(now) + pd.Timedelta(minutes=KICK_LOCK_MIN)
    return {match_key(k["home"], k["away"], normalize) for k in kicks
            if _utc(k["espn_kickoff"]) <= lock < _utc(k["kickoff"])}


# 30-nov-26: The Odds API tuvo Instituto vs River Plate el 29-nov a las 15:00 UTC y se
# jugó a las 01:00 (0-1): el pick se rehizo a las 14:32, con el partido ya terminado.
# espn_kickoffs empareja a ±6 h y no lo vio; el final de ESPN (live_scores) sí lo tenía.
PLAYED_WINDOW_H = 36


def played_by_espn(live: list, fixtures: list, normalize=None) -> set:
    """Función pura: match_key de los partidos del sistema que según ESPN ya se
    están jugando o ya se jugaron, antes de su hora en el sistema y hasta
    PLAYED_WINDOW_H antes (live: filas de live_scores con home, away, kickoff,
    status; fixtures: home, away, match_date de upcoming_matches). Un pospuesto
    no cuenta: se juega otro día."""
    seen = {}
    for r in live or []:
        if r.get("status") not in ("live", "final") or r.get("kickoff") is None:
            continue
        seen.setdefault(match_key(r["home"], r["away"], normalize), []).append(_utc(r["kickoff"]))
    out = set()
    for f in fixtures or []:
        key, kick = match_key(f["home"], f["away"], normalize), _utc(f["match_date"])
        if any(pd.Timedelta(0) < kick - s <= pd.Timedelta(hours=PLAYED_WINDOW_H) for s in seen.get(key, [])):
            out.add(key)
    return out


def started_early(engine, normalize=None, now=None) -> set:
    """frozen_by_espn con lo que guardó el closing (live_scores.capture_live_scores),
    y desde el 30-nov-26 también played_by_espn: el que ESPN ya da por jugado
    aunque The Odds API lo tenga más de 6 h después.
    Vacío si las tablas todavía no existen o no se pudieron leer: entonces manda
    la hora del sistema, como antes."""
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    out = set()
    try:
        kicks = pd.read_sql(text("""
            SELECT home, away, kickoff, espn_kickoff FROM espn_kickoffs
            WHERE kickoff BETWEEN CAST(:a AS timestamptz) AND CAST(:b AS timestamptz)
        """), engine, params={"a": now.to_pydatetime(), "b": (now + pd.Timedelta(days=1)).to_pydatetime()})
        if {"home", "away", "kickoff", "espn_kickoff"} <= set(kicks.columns):
            out |= frozen_by_espn(kicks.to_dict("records"), now, normalize)
    except Exception as e:
        if "does not exist" not in str(e):        # nace con el primer closing de v2.8.0
            log.warning(f"⚠️  Sin la hora de ESPN ({type(e).__name__}): los picks se fijan con la hora del sistema")
    try:
        win = pd.Timedelta(hours=PLAYED_WINDOW_H)
        live = pd.read_sql(text("""
            SELECT home, away, kickoff, status FROM live_scores
            WHERE kickoff BETWEEN CAST(:a AS timestamptz) AND CAST(:b AS timestamptz) AND status IN ('live', 'final')
        """), engine, params={"a": (now - win).to_pydatetime(), "b": now.to_pydatetime()})
        if not live.empty:
            fx = pd.read_sql(text("""
                SELECT DISTINCT home_team_norm AS home, away_team_norm AS away, match_date FROM upcoming_matches
                WHERE match_date BETWEEN CAST(:a AS timestamptz) AND CAST(:b AS timestamptz)
            """), engine, params={"a": now.to_pydatetime(), "b": (now + win).to_pydatetime()})
            out |= played_by_espn(live.to_dict("records"), fx.to_dict("records"), normalize)
    except Exception as e:
        if "does not exist" not in str(e):        # live_scores nace con el primer closing de v2.4.4
            log.warning(f"⚠️  Sin los marcadores de ESPN ({type(e).__name__}): no se ve si ya se jugó con otra hora")
    return out


def props_scope(mvs: pd.DataFrame, normalize=None) -> tuple:
    """(ligas, equipos) de los partidos de model_vs_sharp, con los mismos nombres
    que build_picks le pasa a props_for: la historia de córners y tarjetas que
    hace falta para ellos (props_fair.load_history)."""
    leagues, teams = set(), set()
    for r in (mvs.to_dict("records") if not mvs.empty else []):
        h, _, a = str(r["match"]).partition(" vs ")
        kh, _, ka = match_key(h, a, normalize).partition(" vs ")
        teams |= {kh, ka}
        if r.get("league") is not None and not (isinstance(r.get("league"), float) and pd.isna(r.get("league"))):
            leagues.add(str(r["league"]))
    return sorted(leagues), sorted(teams)


def _row_key(r: dict, normalize=None) -> str:
    h, _, a = str(r["match"]).partition(" vs ")
    return match_key(h, a, normalize)


def snapshot_picks(hours: int = SNAPSHOT_HOURS, engine=None) -> int:
    """Guarda el pick (o "sin pick") de los partidos de las próximas `hours`
    horas con los momios de ahora. Un partido ya empezado no se toca: con la
    hora del sistema o, si es más temprana, con la de ESPN (v2.8.0)."""
    if engine is None:
        from config.database import engine
    from src.utils.team_normalizer import normalize_team
    try:
        mvs = pd.read_sql(text("""
            SELECT * FROM model_vs_sharp
            WHERE match_date BETWEEN NOW() + INTERVAL '5 minutes' AND NOW() + make_interval(hours => :h)
        """), engine, params={"h": hours})
        if mvs.empty:
            return 0
        up = pd.read_sql(text(_UPCOMING_SQL), engine, params={"h": hours})
        now = pd.Timestamp.now(tz="UTC")
        snaps = load_snaps(engine, mvs, now, hours, normalize_team)
        from src.models.big_names import picks_fns
        from src.models.filter_learner import paused_regions
        form_for, groups_for = picks_fns(engine, normalize_team)
        # los tipos de pick castigados (v2.27.0): con el récord de ahora; si no se pudo leer, los de antes
        from src.models import pick_punish as PUN
        punish = PUN.compute(engine)
        punished = tuple((punish or PUN.previous(engine) or {}).get("punished") or ())
        leagues, teams = props_scope(mvs, normalize_team)
        kicks = list(zip(mvs["league"], mvs["match_date"])) if "league" in mvs.columns else []
        rows = build_picks(mvs, up, snaps, _ratio(engine), normalize_team, _props_for(engine, leagues, teams, kicks),
                           load_bias(engine),
                           _lineups_for(engine, normalize_team), paused_regions(engine),
                           form_for=form_for, groups_for=groups_for, punished=punished)
        early = started_early(engine, normalize_team, now)
        frozen = [r for r in rows if _row_key(r, normalize_team) in early]
        rows = [r for r in rows if _row_key(r, normalize_team) not in early]
        for r in frozen:
            log.warning(f"⏰ {r['match']}: ESPN ya lo da por empezado — su pick queda como estaba")
        if not rows:
            return 0
        with engine.begin() as conn:
            _ensure(conn)
            _upsert(conn, rows, "program_picks.result IS NULL AND program_picks.match_date > NOW()", track_changes=True)
            if punish is not None:            # la lista y la marca de cada pick, en la misma transacción
                PUN.save(conn, punish)
    except Exception as e:
        log.error(f"❌ Picks del programa no guardados: {type(e).__name__}: {str(e)[:200]}")
        return 0
    n = sum(1 for r in rows if r["market"])
    hidden = sum(1 for r in rows if r.get("punished"))
    print(f"🎯 Picks del programa: {n} de {len(rows)} partidos"
          + (f" · {hidden} castigados ({', '.join(PUN.type_name(k) for k in punished)})" if hidden else "")
          + (f" · {len(frozen)} ya empezaron según ESPN (sin tocar)" if frozen else ""))
    return len(rows)


def resolve_picks(engine=None) -> dict:
    """Liquida los picks ya jugados con la misma función que las apuestas
    (stake 1, al momio estimado de PlayDoit). Sin datos a los
    SHADOW_STALE_DAYS días quedan 'stale'. "Sin pick" no se liquida."""
    if engine is None:
        from config.database import engine
    from src.models.save_bets import SHADOW_STALE_DAYS, _preload_matches, plan_shadow_resolutions
    with engine.begin() as conn:
        _ensure(conn)
    try:
        _resolve_pre_lineup(engine)
    except Exception as e:                        # la medición no detiene la liquidación del pick
        log.error(f"❌ Pick de antes de la alineación sin liquidar: {type(e).__name__}: {str(e)[:160]}")
    pending = pd.read_sql(text("""
        SELECT id, match, match_date, market, league, playdoit_odds FROM program_picks
        WHERE result IS NULL AND market IS NOT NULL AND match_date < NOW() - INTERVAL '3 hours'
    """), engine)
    if pending.empty:
        return {"pending": 0, "resolved": 0}
    no_price = set(pending.loc[pending["playdoit_odds"].isna(), "id"])
    # sin momio de PlayDoit el resultado cuenta igual; las unidades no
    priced = pending.assign(odds=pending["playdoit_odds"].fillna(2.0).astype(float))
    plan = plan_shadow_resolutions(priced, _preload_matches(pending["match_date"]))
    plan = _with_early_payout(engine, plan, priced)
    for p in plan:
        if p["id"] in no_price:
            p["profit"] = None
    with engine.begin() as conn:
        if plan:
            conn.execute(text("""
                UPDATE program_picks SET result = :result, profit = :profit, pa_paid = :pa_paid,
                                         resolved_at = NOW()
                WHERE id = :id AND result IS NULL
            """), plan)
        stale = conn.execute(text(f"""
            UPDATE program_picks SET result = 'stale', resolved_at = NOW()
            WHERE result IS NULL AND market IS NOT NULL AND match_date < NOW() - INTERVAL '{SHADOW_STALE_DAYS} days'
        """)).rowcount
    print(f"🎯 Picks del programa liquidados: {len(plan)}/{len(pending)}"
          + (f", {stale} sin datos → stale" if stale else ""))
    return {"pending": int(len(pending)), "resolved": len(plan), "stale": int(stale or 0)}


def _with_early_payout(engine, plan: list, rows: pd.DataFrame, what: str = "") -> list:
    """El Pago Anticipado de PlayDoit (v2.9.0) sobre lo liquidado: el ganador
    de una liga con pago anticipado que iba 2 goles arriba se cobra
    (early_payout.apply_to_plan). Lo usan los picks, el pick de antes de la
    alineación y el parlay. what: de qué es la línea del log."""
    from src.models import early_payout as EP
    from src.utils.team_normalizer import normalize_team
    if not plan:
        return plan
    idx = EP.load_leads(engine, pd.to_datetime(rows["match_date"], utc=True).min() - pd.Timedelta(days=1),
                        normalize_team)
    by_id = {r["id"]: r for r in rows.to_dict("records")}
    out = EP.apply_to_plan(plan, by_id, idx, normalize_team)
    paid, waiting = sum(1 for p in out if p["pa_paid"]), len(plan) - len(out)
    if paid or waiting:
        print(f"⚡ Pago anticipado{what}: {paid} cobrada(s) por ir 2 goles arriba"
              + (f", {waiting} esperan la ventaja de ESPN" if waiting else ""))
    return out


def _resolve_pre_lineup(engine) -> int:
    """Liquida el pick de antes de la alineación (pre_lineup_*) igual que el
    pick: misma función, stake 1, su momio de PlayDoit de ese momento (sin
    momio: el resultado cuenta, las unidades no) y, desde el 6-nov-26, el
    mismo pago anticipado: sin él, un ganador que fue 2 goles arriba contaba
    perdido antes de la alineación y ganado después, y la medición de los
    cambios con la alineación salía cargada. Devuelve cuántos liquidó."""
    from src.models.save_bets import SHADOW_STALE_DAYS, _preload_matches, plan_shadow_resolutions
    pending = pd.read_sql(text("""
        SELECT id, match, match_date, league, pre_lineup_market AS market, pre_lineup_odds AS playdoit_odds
        FROM program_picks
        WHERE pre_lineup_market IS NOT NULL AND pre_lineup_result IS NULL
          AND match_date < NOW() - INTERVAL '3 hours'
    """), engine)
    plan = []
    if not pending.empty:
        no_price = set(pending.loc[pending["playdoit_odds"].isna(), "id"])
        priced = pending.assign(odds=pending["playdoit_odds"].fillna(2.0).astype(float))
        plan = plan_shadow_resolutions(priced, _preload_matches(pending["match_date"]))
        plan = _with_early_payout(engine, plan, priced, " (antes de la alineación)")
        for p in plan:
            if p["id"] in no_price:
                p["profit"] = None
    with engine.begin() as conn:
        if plan:
            conn.execute(text("""
                UPDATE program_picks SET pre_lineup_result = :result, pre_lineup_profit = :profit
                WHERE id = :id AND pre_lineup_result IS NULL
            """), plan)
        conn.execute(text(f"""
            UPDATE program_picks SET pre_lineup_result = 'stale'
            WHERE pre_lineup_market IS NOT NULL AND pre_lineup_result IS NULL
              AND match_date < NOW() - INTERVAL '{SHADOW_STALE_DAYS} days'
        """))
    if plan:
        print(f"🔁 Pick de antes de la alineación liquidado: {len(plan)}/{len(pending)}")
    return len(plan)


# ─────────────────────────────────────────────────────────────────────────────
# Picks reconstruidos (22-oct-26)
# ─────────────────────────────────────────────────────────────────────────────
# El dueño: "por qué ninguno de los partidos anteriores tiene un pick". Se
# guardan desde el 21-oct. Con lo que había ANTES de cada partido (la
# predicción de model_vs_sharp y las fotos de odds_history) se aplica la
# misma regla, sin mirar el resultado. model_vs_sharp guarda goles y ambos
# anotan solo desde el 21-oct: antes, solo el 1X2. odds_history guarda el
# promedio de las casas desde el 12-oct: antes no hay momio de PlayDoit y,
# sin precio, no hay pick. Córners y tarjetas no tienen momio guardado.

def build_past_picks(mvs: pd.DataFrame, snaps: pd.DataFrame, normalize=None) -> list:
    """Función pura: el pick de cada partido ya jugado con la última foto
    ANTERIOR al inicio y la de cuando el programa lo analizó."""
    idx = _snap_index(snaps, normalize)
    rows = []
    for r in (mvs.to_dict("records") if not mvs.empty else []):
        kick = pd.Timestamp(r["match_date"])
        h, _, a = str(r["match"]).partition(" vs ")
        key = match_key(h, a, normalize)
        snap = _snap_before(idx, key, kick, kick)
        then = _snap_before(idx, key, kick, r["created_at"]) if r.get("created_at") is not None else None
        pk, why = decide(r, SimpleNamespace(**snap) if snap else None, then)
        rows.append(_row(r, kick, snap["match"] if snap else None, pk, why, source="reconstruido"))
    return rows


def backfill_picks(since: str = "2026-09-01", engine=None, overwrite: bool = False) -> int:
    """Rehace con la regla de hoy los picks de los partidos ya jugados y los
    liquida. Solo toca partidos ya jugados: los que no tienen pick o, con
    overwrite, todos (para pisar los de una regla vieja)."""
    if engine is None:
        from config.database import engine
    from src.utils.team_normalizer import normalize_team
    # sin los análisis que ya no valen (skipped_at): los que la última corrida
    # ya no evaluó y la fecha vieja de un reprogramado (src/models/rescheduled.py)
    mvs = pd.read_sql(text("""
        SELECT * FROM model_vs_sharp
        WHERE match_date >= CAST(:s AS date) AND match_date < NOW() - INTERVAL '3 hours'
          AND skipped_at IS NULL
    """), engine, params={"s": since})
    snaps = pd.read_sql(text(_SNAPS_SQL), engine, params={
        "a": pd.Timestamp(since, tz="UTC").to_pydatetime(), "b": pd.Timestamp.now(tz="UTC").to_pydatetime()})
    rows = build_past_picks(mvs, snaps, normalize_team)
    if not rows:
        return 0
    with engine.begin() as conn:
        _ensure(conn)
        _upsert(conn, rows, "program_picks.match_date < NOW() - INTERVAL '3 hours'"
                + ("" if overwrite else " AND program_picks.market IS NULL"))
    print(f"🎯 Picks reconstruidos: {sum(1 for r in rows if r['market'])} de {len(rows)} partidos desde {since}")
    resolve_picks(engine=engine)
    return len(rows)
