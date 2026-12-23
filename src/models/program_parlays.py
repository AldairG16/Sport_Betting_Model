"""
src/models/program_parlays.py
=============================
El parlay del día, guardado y medido (3-nov-26).

El dueño: "quiero agregar la función parley, donde seleccione los partidos más
seguros, de las mejores ligas, de los que más se ganan y los agrupe en una
pestaña". v2.6.0 tomaba la apuesta más segura de cada partido de las ligas
donde los picks iban ganando; v2.7.0 (4-nov-26) hizo un parlay por horario
para que viera las alineaciones; v2.8.0 (5-nov-26) lo deja fijo también a la
hora de inicio de ESPN si es más temprana (PP.started_early).

El parlay se rehace en cada snapshot (morning, evening, cada closing) hasta
que empieza su primera pierna; desde ahí queda fijo (es la apuesta que se
pudo hacer). El closing guarda la alineación de 80 a 5 min antes de cada
partido y rehace el parlay con ella.

6-nov-26 (v2.9.0), el parlay con bono. La extensión de Claude revisó PlayDoit
el 5-nov (sin apostar): el boleto paga un bono sobre la GANANCIA del parlay,
3 selecciones 5%, 4 7.5%, 5 10%, 6 15%, 7 20%, 8 25%, 9 35% (la barra llega
a 40%), cada selección a −500 o más largo; y el Pago Anticipado (2 goles de
ventaja) también vale dentro del parlay (src/models/early_payout.py). El
favorito de 65%+ en Pinnacle sin margen sale ≈ 0% al precio promedio (el
sesgo del favorito, 2012-2026) y ≈ +1-2% con el pago anticipado: el bono
queda casi entero de ganancia. En el historial (Europa 1ª división, ligas
con pago anticipado, precio = promedio de las casas, semana por semana) el
de 4 dejó +17%, el de 5 +21% y el de 6 +33%, positivos en 2012-17, 2018-22
y 2023-26; si PlayDoit pagara 3% menos que el promedio, +4% a +10%. El parlay
anterior (la apuesta más segura de cada partido) esperaba ≈ −19% con 3
piernas y con 2 no tiene bono. El dueño eligió (1b, 2c, 4a):
  - las piernas: el ganador de 65%+ (Pinnacle sin margen) en una liga con
    pago anticipado, a −500 o más largo (PP.strong_favourite), sin 4+
    titulares fuera;
  - el parlay del día: los más fuertes del día, de 4 a 6 (DAY_MIN_LEGS,
    MAX_LEGS); si sobran 4 o más, otro con esos. Se fija 5 min antes de su
    primer partido: solo los de ese horario llevan alineación (con alineaciones
    para todos casi nunca se juntan 4: 0 horarios en 3 semanas);
  - además, el parlay de un horario: 3 o más que empiezan juntos (hasta
    BLOCK_MINUTES), con las alineaciones de todos (bono 5%: +10% en el
    historial). Repite partidos del del día; si son los mismos, es uno solo;
  - reemplaza al anterior: lo guardado sigue en la tabla (rule 'seguro').
Escocia no tiene pago anticipado y la Europa League no la baja el sistema:
no entran.

16-nov-26 (v2.15.0), la escalera del fin de semana. El dueño: "necesito que
investigues de qué manera podemos potencializar lo de los parlays porque de ahí
podemos sacar más ventaja". En 14 años de favoritos reales, con el bono, un
parlay por fin de semana con los más fuertes de sábado y domingo juntos dejó
+10 (3 piernas), +28 (6) y +58 (9) por cada 100, positivo en las tres épocas;
hasta entonces se armaba por día y solo con las ligas de pago anticipado.
Eligió (A1):
  - sábado y domingo (días de México) ya no tienen parlay del día ni de un
    horario: tienen la escalera (LADDER). Entre semana todo sigue igual;
  - las piernas son los 🎯 de las ligas con pago anticipado y también los de
    las 12 ligas de Europa y Asia (PP.WIDE_LEAGUES, 70+ sin pago anticipado);
  - todos los parlays de 3 que quepan, en orden de hora ('finde3': así cada
    uno se fija tarde y más piernas ven su alineación); uno de 6 con las 6 más
    fuertes ('finde6') y uno de 9 con las 9 más fuertes ('finde9') cuando
    alcanza. Cada uno se fija 5 min antes de su primer partido; el de 6 y el
    de 9 son uno por fin de semana;
  - una pierna que empieza antes de las LADDER_FROM_HOUR de México no entra:
    el parlay se tendría que apostar de madrugada (Japón y China casi siempre).
En el historial (audit/m43_ladder.py, 577 fines de semana): 5 parlays por fin
de semana, deja +19.8 por cada 100 apostados (±4.6; +23, +20, +15 por época) y
en 85 de cada 100 fines de semana se gana al menos uno; el parlay del día de
sábado y domingo dejaba +27.6 pero en 41 de cada 100. Apostando 50 a cada uno:
+49.6 por fin de semana contra +23.4.

25-nov-26, el gemelo de otros mercados, solo para medir (RULE_OTHER 'medir').
El dueño: "podemos hacer diferentes, como un parlay de ganar y otro con los
diferentes mercados". En la historia (2019-26) las apuestas de goles de 65+
pierden 3.5 de cada 100 solas y un parlay de 3 de goles −3; desde el 22-oct,
las seguras que no eran de ganador ganaron 35 de 53 (−10 de cada 100). Eligió
dejar los parlays como están y medirlo (1 y 4): cada parlay con bono tiene un
gemelo con los mismos partidos y el mismo horario, pero con la apuesta más
segura de otro mercado de cada partido (other_leg: goles, ambos anotan,
córners o tarjetas; OTHER_MIN_PROB o más según las casas, a −500 o más
largo). No se recomienda ni va a Telegram (los avisos leen rule 'bono'); se
ve en la pestaña Parlay, comparado con su parlay con bono.

30-nov-26 (v2.21.0), cada 🎯 en un solo parlay. El dueño: "la causa de que los
parlays vayan mal es porque pierde el mismo equipo en varios de ellos, si
pierde uno pierden todos". Con la escalera, un 🎯 iba en el de 3, el de 6 y el
de 9 (West Ham el 21-nov y Hammarby el 28-nov tumbaron 3 cada uno). En 14 años
(parlays1126/q_overlap.py y q_overlap2.py, 555 semanas) el de 9 con los 9 más
fuertes y los demás de 3 dejó +40 de cada 100 apostados contra +28 de la
escalera y +26 del de 6 con los demás de 3 (le gana al de 6 en 97 de cada 100
remuestreos de semanas; +28, +31 y +66 por época), y aguanta que PlayDoit
pague 2% menos (+24). A cambio, el de 9 gana 13 de cada 100 fines de semana.
Eligió (K2):
  - el fin de semana: un parlay de 9 (BIG) con los 9 más fuertes, uno por fin
    de semana, y los demás 🎯 en parlays de 3 en orden de hora; ya no hay de
    6 ('finde6' queda en LADDER solo para leer los guardados);
  - entre semana: el parlay de un horario solo lleva partidos que no van en
    un parlay del día;
  - un partido que ya está en un parlay fijo no entra a ningún otro con bono.
Desde SHARED_SINCE, output_checks (25) avisa si un partido sale en dos.

23-dic-26 (v2.34.0), ningún 🎯 fuera y el segundo parlay de 9. El dueño: "veo
múltiples picks ganados pero el parlay sigue sin mostrar nada". Del 1 al 22-dic,
21 de los 46 🎯 no estaban en ningún parlay y ganaron 17 (los que sí, 13 de 25):
entre semana hacían falta 4 el mismo día o 3 a la misma hora y de una liga con
pago anticipado, el fin de semana sobraban los que no completaban 3, y ningún
parlay pasaba de un día al otro. Eligió "la de ningún recomendado fuera y el
segundo de 9":
  - el corrido (FLOW): todos los 🎯 que no van en un parlay de 9, de cualquier
    liga y cualquier día, en orden de hora. El primero que queda manda: con él
    van los que empiezan en las FLOW_HOURS siguientes; si son de 3 a 5, entran
    todos; si son 6 o más, los 3 primeros. Reemplaza al del día, al de un
    horario y a los de 3 del fin de semana (sus tipos quedan para leer lo
    guardado);
  - los de 9 (BIG): con 10 🎯 o más en el fin de semana salen dos, uno con los
    9 más fuertes y otro con los 8 más fuertes y el décimo. Es la única pareja
    que repite partidos;
  - un partido antes de las LADDER_FROM_HOUR ya entra, si no es el primero de
    su parlay (el boleto se tendría que hacer de madrugada).
En la historia (639 semanas de 2012 a 2026, los 🎯 al precio de PlayDoit y solo
con los partidos que el programa conoce a cada hora) deja unos +44 por semana
apostando 50 a cada uno, contra +20 de antes, con 149 apostados en vez de 90.
Quedan fuera los que no tienen otros 2 en 3 días al cerrar el boleto: en los
partidos reales del 7-nov al 22-dic, con los momios de cada hora, 14 de 98 (con
la regla de antes, 31 de 92), casi todos porque se volvieron 🎯 en la última
hora. output_checks (29) avisa si quedan fuera 3 que sí se podían juntar.
"""

import math
from datetime import timedelta

import pandas as pd
from sqlalchemy import text

from src.models import early_payout as EP
from src.models import program_picks as PP
from src.utils.log import get_logger

log = get_logger(__name__)

RULE = "bono"                 # v2.9.0; lo de antes queda como 'seguro'
STRONG_FAV = PP.STRONG_FAV
PRICE_BAND = PP.PRICE_BAND     # por debajo, la pierna exige que su momio llegue al mínimo (12-nov-26)
MIN_LEG_ODDS = PP.MIN_FAV_ODDS
# El bono del boleto de PlayDoit sobre la ganancia, por número de selecciones (5-nov-26)
BONUS = {3: 0.05, 4: 0.075, 5: 0.10, 6: 0.15, 7: 0.20, 8: 0.25, 9: 0.35}
MAX_LEGS = 6                  # el dueño: de 4 a 6 (el del día, hasta el 23-dic-26)
DAY_MIN_LEGS = 4
SLOT_MIN_LEGS = 3
MIN_BLOCK_LEGS = SLOT_MIN_LEGS
LEAGUES = EP.PA_LEAGUES
FIXED_SINCE = "2026-10-22"   # el modelo corregido (= dashboard.board.MODEL_FIXED)
# La escalera del fin de semana (v2.15.0, 16-nov-26)
WEEKEND = (5, 6)                     # sábado y domingo, día de México
LADDER = {"finde3": 3, "finde6": 6, "finde9": 9}   # 'finde6': hasta el 30-nov-26 (v2.21.0), para leer los guardados
BIG = "finde9"                       # v2.21.0 (el dueño, K2): el de 9 con los 9 más fuertes; los demás, de 3
SHARED_SINCE = "2026-12-01"          # desde aquí cada partido va en un solo parlay con bono (output_checks 25)
LADDER_FROM_HOUR = 5                 # antes de las 5:00 de México no entra (12:30 de Londres en verano = 5:30)
LADDER_LEAGUES = tuple(LEAGUES) + tuple(x for x in PP.WIDE_LEAGUES if x not in LEAGUES)
# El corrido (v2.34.0, 23-dic-26, el dueño: "ningún recomendado fuera"): los 🎯 que no van en uno de 9
FLOW = "corrido"
FLOW_LEGS = 3                        # de 3 a 5: con 6 o más a la vista, los 3 primeros y sigue el siguiente
FLOW_MAX = 2 * FLOW_LEGS - 1
FLOW_HOURS = 72                      # lo que ve el programa hacia adelante (PP.SNAPSHOT_HOURS)
FLOW_SINCE = "2026-12-24"            # desde aquí el chequeo 29 busca 🎯 que quedaron fuera (día de México)
FLOW_KNOWN_HOURS = 60                # lo que ya se conocía al fijarse: las corridas de la mañana y la noche ven 72 h
FLOW_LAST_RUN = 35                   # minutos: la última revisión antes de un partido es 5-35 min antes (:00 y :30)
KIND_ORDER = ("dia", "horario", "corrido", "finde3", "finde6", "finde9")
DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
LOCK_MINUTES = 5             # la misma ventana de snapshot_picks: un partido a 5 min ya no se toca
# 8-dic-26: snapshot_parlays lee los parlays guardados de STORED_DAYS días
# para saber qué partidos ya van en uno fijo. Con 1 día, el de 9 del sábado
# 12:30 (UTC) se olvidaba el domingo a las 12:45 aunque dos de sus partidos
# jugaban el domingo, y entraron también a uno de 3 (Ajax y Besiktas, 6-dic;
# lo vio output_checks 25). Un fin de semana va del sábado a las 5:00 de
# México al lunes 6:00 UTC (43 h): 3 días lo cubrían. Desde el 23-dic-26 un
# corrido llega a FLOW_HOURS (3 días) de su primer partido: 4 días.
STORED_DAYS = 4
BLOCK_MINUTES = 30           # mismo horario: hasta 30 min después del primero (el dueño, 4-nov-26)
MX_OFFSET = pd.Timedelta(hours=6)    # México, UTC-6 fijo
SETTLED = ("win", "loss", "push", "half_win", "half_loss")
LINEUP_OK = "confirmada"     # = program_picks.LINEUP_OK: la pierna se eligió con la alineación
LEAGUE_MIN_N = 10            # (v2.6.0) picks liquidados para juzgar una liga en winning_leagues
# El gemelo de otros mercados, solo para medir (25-nov-26)
RULE_OTHER = "medir"
OTHER_MIN_PROB = 0.60        # la apuesta más segura de otro mercado: 60 de cada 100 o más según las casas
OTHER_MIN_LEGS = 3           # con menos no hay bono: el gemelo no se guarda
WINNER_MARKETS = ("home_win", "draw", "away_win")
PROPS = (("corners", "Córners", "córners"), ("cards", "Tarjetas", "tarjetas"))

PARLAYS_DDL = """
    CREATE TABLE IF NOT EXISTS program_parlays (
        id SERIAL PRIMARY KEY,
        day DATE NOT NULL, slot TIMESTAMPTZ, rank INT NOT NULL,
        match TEXT NOT NULL, match_date TIMESTAMPTZ NOT NULL, league TEXT, display TEXT,
        market TEXT NOT NULL, label TEXT, family TEXT,
        model_prob NUMERIC, market_prob NUMERIC, safety NUMERIC, playdoit_odds NUMERIC NOT NULL,
        lineup TEXT, picked_at TIMESTAMPTZ DEFAULT NOW(),
        result TEXT, profit NUMERIC, resolved_at TIMESTAMPTZ,
        rule TEXT, kind TEXT, seq INT, pa BOOLEAN, pa_paid BOOLEAN,
        CONSTRAINT program_parlays_parlay_rank_key UNIQUE (slot, rule, kind, seq, rank)
    )
"""
# v2.6.0 → v2.7.0 (4-nov-26): de un parlay por día a uno por horario. Corre una vez (sin la columna).
MIGRATE_SQL = (
    "ALTER TABLE program_parlays ADD COLUMN IF NOT EXISTS slot TIMESTAMPTZ",
    """UPDATE program_parlays p SET slot = f.first
       FROM (SELECT day, MIN(match_date) AS first FROM program_parlays GROUP BY day) f
       WHERE p.slot IS NULL AND p.day = f.day""",
    "ALTER TABLE program_parlays DROP CONSTRAINT IF EXISTS program_parlays_day_rank_key",
    "ALTER TABLE program_parlays ADD CONSTRAINT program_parlays_slot_rank_key UNIQUE (slot, rank)",
)
# v2.7.0 → v2.9.0 (6-nov-26): varios parlays por horario (del día y del horario).
# Lo guardado queda como la regla anterior ('seguro'). Corre una vez (sin la columna rule).
MIGRATE_BONO_SQL = (
    "ALTER TABLE program_parlays ADD COLUMN IF NOT EXISTS rule TEXT",
    "ALTER TABLE program_parlays ADD COLUMN IF NOT EXISTS kind TEXT",
    "ALTER TABLE program_parlays ADD COLUMN IF NOT EXISTS seq INT",
    "ALTER TABLE program_parlays ADD COLUMN IF NOT EXISTS pa BOOLEAN",
    "ALTER TABLE program_parlays ADD COLUMN IF NOT EXISTS pa_paid BOOLEAN",
    "UPDATE program_parlays SET rule = 'seguro', kind = 'horario', seq = 1 WHERE rule IS NULL",
    "ALTER TABLE program_parlays DROP CONSTRAINT IF EXISTS program_parlays_slot_rank_key",
    "ALTER TABLE program_parlays ADD CONSTRAINT program_parlays_parlay_rank_key UNIQUE (slot, rule, kind, seq, rank)",
)
_COLS = ("day", "slot", "rank", "match", "match_date", "league", "display", "market", "label", "family",
         "model_prob", "market_prob", "safety", "playdoit_odds", "lineup", "rule", "kind", "seq", "pa")


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def mx_day(t) -> pd.Timestamp:
    """El día de México (UTC-6) de una hora de partido."""
    return (PP._utc(t) - MX_OFFSET).tz_localize(None).normalize()


def is_weekend(t) -> bool:
    """¿El partido es de sábado o domingo en México?"""
    return mx_day(t).dayofweek in WEEKEND


def weekend_of(t):
    """El sábado (fecha) del fin de semana de México de una hora de partido."""
    d = mx_day(t)
    return (d - pd.Timedelta(days=int(d.dayofweek) - WEEKEND[0])).date()


def ladder_hour_ok(t) -> bool:
    """¿Empieza a una hora en que se puede apostar (LADDER_FROM_HOUR o más tarde en México)?"""
    return (PP._utc(t) - MX_OFFSET).hour >= LADDER_FROM_HOUR


def min_legs(kind) -> int:
    """Las piernas que necesita un parlay de ese tipo."""
    if kind in LADDER:
        return LADDER[kind]
    return DAY_MIN_LEGS if kind == "dia" else SLOT_MIN_LEGS


def parlay_name(kind, seq, slot_local, k=None, last_local=None) -> str:
    """El nombre que lee el dueño: "Parlay de 3 del sábado 26 al domingo 27",
    "Parlay de 4 del martes 29 #2" (el corrido: k partidos, el último empieza en
    last_local), "Parlay de 9 del fin de semana" y "Segundo parlay de 9 del fin
    de semana"; los de antes, "Parlay del día", "Parlay de las 13:00" y
    "Parlay de 3 del fin de semana #2"."""
    seq = int(seq or 1)
    if kind == FLOW:
        first, last = slot_local, last_local if last_local is not None else slot_local
        return ("Parlay" + (f" de {k}" if k else "") + f" del {DIAS[first.weekday()]} {first.day}"
                + (f" al {DIAS[last.weekday()]} {last.day}" if (last.month, last.day) != (first.month, first.day) else "")
                + (f" #{seq}" if seq > 1 else ""))
    if kind == BIG and seq > 1:
        return "Segundo parlay de 9 del fin de semana"
    if kind == "dia":
        return "Parlay del día" + (f" #{seq}" if seq > 1 else "")
    if kind in LADDER:
        return f"Parlay de {LADDER[kind]} del fin de semana" + (f" #{seq}" if seq > 1 else "")
    return f"Parlay de las {slot_local:%H:%M}"


def bonus_for(n: int) -> float:
    """El bono de PlayDoit sobre la ganancia de un parlay de n selecciones."""
    if n < min(BONUS):
        return 0.0
    return BONUS.get(n, max(BONUS.values()))


def payout(odds: list) -> dict:
    """Momio del parlay (decimal) sin y con el bono, que se paga sobre la ganancia."""
    dec = math.prod(odds) if odds else None
    if not dec:
        return {"odds": None, "bonus": 0.0, "with_bonus": None}
    b = bonus_for(len(odds))
    return {"odds": dec, "bonus": b, "with_bonus": 1 + (dec - 1) * (1 + b)}


def lineup_ready(lineup, league, covered=None) -> bool:
    """¿La pierna ya se eligió con la alineación? Sí si la vio ("confirmada…")
    o si su liga no la tiene en ESPN (covered: las ligas que sí; ahí nunca
    llega y esperarla dejaría el parlay sin aviso)."""
    if isinstance(lineup, str) and lineup.startswith(LINEUP_OK):
        return True
    return covered is not None and league not in covered


def blocks_of(legs: list) -> list:
    """Los partidos que empiezan juntos: cada horario arranca con el primer
    partido que queda y junta los que empiezan hasta BLOCK_MINUTES después."""
    out, cur = [], []
    for x in sorted(legs, key=lambda x: PP._utc(x["match_date"])):
        if cur and PP._utc(x["match_date"]) - PP._utc(cur[0]["match_date"]) > timedelta(minutes=BLOCK_MINUTES):
            out.append(cur)
            cur = []
        cur.append(x)
    if cur:
        out.append(cur)
    return out


def winning_leagues(picks: pd.DataFrame, before=None) -> list:
    """(v2.6.0) Las ligas donde los picks del programa van ganando: unidades a
    favor con LEAGUE_MIN_N picks liquidados o más, del modelo corregido y sin
    los de poca historia. Desde v2.9.0 el parlay ya no las usa."""
    if picks is None or picks.empty:
        return []
    p = picks[picks["result"].isin(SETTLED) & picks["league"].notna()].copy()
    when = pd.to_datetime(p["match_date"], utc=True)
    keep = when >= pd.Timestamp(FIXED_SINCE, tz="UTC")
    if before is not None:
        keep &= when < PP._utc(before)
    p = p[keep & ~p["reason"].fillna("").astype(str).str.startswith(PP.LOW_HISTORY)]
    out = []
    for league, g in p.groupby("league"):
        units = round(float(pd.to_numeric(g["profit"], errors="coerce").fillna(0).sum()), 2)
        won = int(g["result"].isin(("win", "half_win")).sum())
        lost = int(g["result"].isin(("loss", "half_loss")).sum())
        if len(g) >= LEAGUE_MIN_N and units > 0:
            out.append({"league": league, "n": int(len(g)), "won": won, "lost": lost, "units": units})
    return sorted(out, key=lambda x: (-x["units"], -x["n"]))


def strong_leg(r: dict, u, ratio=None, bias=None, weak=None, leagues=LEAGUES) -> dict | None:
    """El favorito fuerte de un partido de model_vs_sharp con los momios de
    ahora (u): el 🎯 de PP.strong_favourite (65%+ en Pinnacle sin margen con
    pago anticipado, 70+ en PP.WIDE_LEAGUES), −500 o más largo y sin 4+
    titulares fuera (weak). Solo en `leagues`: los parlays usan LADDER_LEAGUES,
    las de pago anticipado y las de PP.WIDE_LEAGUES."""
    if str(r.get("league") or "") not in leagues:
        return None
    fav = PP.strong_favourite(PP._candidates_of(r, u, None, ratio, bias), r.get("league"))
    if fav is None or fav["market"] in (weak or {}):
        return None
    return fav


def _market_props(u) -> list:
    """Córners y tarjetas con lo que dan las casas, sin el modelo (25-nov-26):
    la línea, su probabilidad sin margen y el momio estimado de PlayDoit (como
    PP.candidates). El gemelo no necesita al modelo: elige por el mercado."""
    g = (lambda col: getattr(u, col, None) if u is not None else None)
    out = []
    for prop, fam, name in PROPS:
        line, over, under = _num(g(f"{prop}_line")), _num(g(f"{prop}_over_odds")), _num(g(f"{prop}_under_odds"))
        mk = PP.devig2(over, under)
        if line is None or mk is None:
            continue
        out.append(PP._cand(f"{prop}_over_{line}", f"Más de {line} {name}", fam, None, mk, over,
                            over * PP.TWO_WAY_AVG_RATIO))
        out.append(PP._cand(f"{prop}_under_{line}", f"Menos de {line} {name}", fam, None, 1 - mk, under,
                            under * PP.TWO_WAY_AVG_RATIO))
    return out


def other_leg(r: dict, u, ratio=None, bias=None) -> dict | None:
    """La apuesta más segura de otro mercado de un partido (25-nov-26, solo
    para medir): goles (1.5, 2.5, 3.5), ambos anotan, córners o tarjetas, la de
    más probabilidad sin margen, de OTHER_MIN_PROB o más, que PlayDoit pague a
    −500 o más largo (lo que pide el bono). Nunca el ganador ni el empate."""
    cs = (PP._candidates_of(r, u, None, ratio, bias) or []) + _market_props(u)
    ok = [c for c in cs if c["market"] not in WINNER_MARKETS and c["market_prob"] is not None
          and c["market_prob"] >= OTHER_MIN_PROB and c["playdoit_odds"] and c["playdoit_odds"] >= MIN_LEG_ODDS]
    return max(ok, key=lambda c: (c["market_prob"], c["market"])) if ok else None


def _ranked(legs: list) -> list:
    return sorted(legs, key=lambda x: (-x["market_prob"], PP._utc(x["match_date"]), x["match"]))


def _by_time(legs: list) -> list:
    return sorted(legs, key=lambda x: (PP._utc(x["match_date"]), -x["market_prob"], x["match"]))


def _parlay(kind: str, seq: int, day, legs: list) -> dict:
    slot = min(PP._utc(x["match_date"]) for x in legs)        # se fija 5 min antes de su primer partido
    day = mx_day(slot).date() if day is None else day
    return {"kind": kind, "seq": seq, "slot": slot, "rule": RULE,
            "legs": [{**x, "day": day, "slot": slot.to_pydatetime(), "rank": i + 1, "rule": RULE, "kind": kind,
                      "seq": seq} for i, x in enumerate(_ranked(legs))]}


def twin_parlays(parlays: list, others: dict) -> list:
    """Función pura (25-nov-26): el gemelo de otros mercados de cada parlay con
    bono, solo para medir. Los mismos partidos, el mismo horario, tipo y número
    (se fija junto con él); en cada partido, su apuesta más segura de otro
    mercado (others: {partido: pierna de other_leg}). El partido que no tiene
    una se queda fuera; con menos de OTHER_MIN_LEGS no hay gemelo."""
    out = []
    for p in parlays:
        if p["kind"] == BIG and p["seq"] > 1:      # repite 8 partidos del primero: su gemelo no mide nada nuevo
            continue
        legs = [others[x["match"]] for x in p["legs"] if x["match"] in others]
        if len(legs) < OTHER_MIN_LEGS:
            continue
        day, slot = p["legs"][0]["day"], PP._utc(p["slot"])
        out.append({"kind": p["kind"], "seq": p["seq"], "slot": slot, "rule": RULE_OTHER,
                    "legs": [{**x, "day": day, "slot": slot.to_pydatetime(), "rank": i + 1, "rule": RULE_OTHER,
                              "kind": p["kind"], "seq": p["seq"]} for i, x in enumerate(_ranked(legs))]})
    return out


def _starts_late(legs: list) -> bool:
    """¿El primer partido del parlay empieza a una hora en que se puede apostar?"""
    return ladder_hour_ok(_by_time(legs)[0]["match_date"])


def big_parlays(legs: list, used=None, fixed: dict | None = None) -> list:
    """Función pura (v2.34.0): los parlays de 9 (BIG) de un fin de semana. El
    primero, con los 9 🎯 más fuertes; el segundo, con los 8 más fuertes y el
    décimo (con menos de 10 no hay). used: los partidos que ya van en un parlay
    fijo; fixed: {número: partidos} de los de 9 que ya quedaron fijos. Con uno
    fijo, el otro se arma con sus 8 que no empiezan y el más fuerte de los
    libres (si ya empezaron 2 o más, no). Uno que empieza antes de las
    LADDER_FROM_HOUR no puede ser el primero."""
    n, used, fixed = LADDER[BIG], set(used or ()), fixed or {}
    free = _ranked([x for x in legs if x["match"] not in used])
    if len(fixed) >= 2:
        return []
    if fixed:
        (done, matches), = fixed.items()
        base = _ranked([x for x in legs if x["match"] in matches])
        nine = next((base + [x] for x in free if _starts_late(base + [x])), None) if len(base) == n - 1 else None
        return [_parlay(BIG, 1 if int(done) != 1 else 2, None, nine)] if nine else []
    while len(free) >= n:
        top = free[:n]
        if not _starts_late(top):
            free.remove(_by_time(top)[0])
            continue
        second = next((top[:n - 1] + [x] for x in free[n:] if _starts_late(top[:n - 1] + [x])), None)
        return [_parlay(BIG, i + 1, None, nine) for i, nine in enumerate((top, second)) if nine]
    return []


def flow_parlays(legs: list, fixed_seq: dict | None = None) -> list:
    """Función pura (v2.34.0): el corrido. Los 🎯 en orden de hora, de cualquier
    día: con el primero que queda van los que empiezan en las FLOW_HOURS
    siguientes. De 3 a FLOW_MAX, todos juntos; con más, los FLOW_LEGS primeros y
    se sigue con el siguiente. Si no hay otros 2 (o empieza antes de las
    LADDER_FROM_HOUR), ese queda fuera y manda el siguiente. fixed_seq: {día:
    cuántos corridos de ese día ya quedaron fijos} (para numerarlos)."""
    rest, out, seq = _by_time(legs), [], dict(fixed_seq or {})
    while rest:
        first = PP._utc(rest[0]["match_date"])
        near = [x for x in rest if PP._utc(x["match_date"]) - first <= pd.Timedelta(hours=FLOW_HOURS)]
        if len(near) < FLOW_LEGS or not ladder_hour_ok(first):
            rest = rest[1:]
            continue
        take = near if len(near) <= FLOW_MAX else near[:FLOW_LEGS]
        day = mx_day(first).date()
        seq[day] = seq.get(day, 0) + 1
        out.append(_parlay(FLOW, seq[day], day, take))
        rest = rest[len(take):]
    return out


def shared_legs(rows: list, since: str = SHARED_SINCE) -> list:
    """Función pura (v2.21.0): los partidos que salen en más de un parlay con
    bono desde `since` (día de México), que la regla ya no permite. Los dos de
    9 del mismo fin de semana sí comparten (v2.34.0). rows: las piernas
    guardadas (day, slot, kind, seq, match, match_date)."""
    def pair(ps):
        return len(ps) == 2 and all(k == BIG for k, _, _ in ps) and len({q for _, q, _ in ps}) == 2 \
            and len({weekend_of(t) for _, _, t in ps}) == 1
    seen = {}
    for r in rows:
        if r.get("day") is None or str(pd.Timestamp(r["day"]).date()) < since:
            continue
        key = (str(r["match"]).lower(), str(PP._utc(r["match_date"]).date()) if r.get("match_date") is not None else "")
        seen.setdefault(key, set()).add((r.get("kind"), int(r.get("seq") or 1), str(r.get("slot"))))
    return sorted(f"{m} en {len(ps)} parlays ({', '.join(sorted(k for k, _, _ in ps))})"
                  for (m, _), ps in seen.items() if len(ps) > 1 and not pair(ps))


def left_out(stars: list, legs: list) -> list:
    """Función pura (v2.34.0, chequeo 29): los 🎯 que ya empezaron, no fueron en
    ningún parlay con bono y sí se podían juntar: 3 o más en FLOW_KNOWN_HOURS,
    el primero desde las LADDER_FROM_HOUR. Uno que se volvió 🎯 (changed_at)
    después de la última revisión del primero no cuenta: su parlay ya se había
    cerrado. Pasa seguido: el momio de la última hora cruza un corte.
    stars: match, match_date, changed_at; legs: las piernas guardadas (match,
    match_date)."""
    key = (lambda r: (str(r["match"]).lower(), mx_day(r["match_date"])))
    inside = {key(x) for x in legs}
    alone = sorted((r for r in stars if key(r) not in inside), key=lambda r: PP._utc(r["match_date"]))
    out, i = [], 0
    while i < len(alone):
        t = PP._utc(alone[i]["match_date"])
        near = [r for r in alone[i:] if PP._utc(r["match_date"]) - t <= pd.Timedelta(hours=FLOW_KNOWN_HOURS)
                and (r is alone[i] or r.get("changed_at") is None or pd.isna(r["changed_at"])
                     or PP._utc(r["changed_at"]) < t - pd.Timedelta(minutes=FLOW_LAST_RUN))]
        if len(near) < FLOW_LEGS or not ladder_hour_ok(t):
            i += 1
            continue
        out.append(f"{t - MX_OFFSET:%d-%m}: " + ", ".join(str(r["match"]) for r in near))
        i = max(alone.index(r) for r in near) + 1
    return out


def group_parlays(found: list, used=None, fixed_seq: dict | None = None, fixed_big: dict | None = None) -> list:
    """Función pura: los parlays de las piernas encontradas (v2.34.0): por cada
    fin de semana (día de México) los de 9 (big_parlays), y con todos los demás
    🎯, de cualquier día y de todas las ligas, el corrido (flow_parlays).
    used: los partidos que ya van en un parlay fijo, que no entran a otro (solo
    la pareja de 9 comparte); fixed_seq: {día: cuántos corridos ya quedaron
    fijos}; fixed_big: {sábado: {número: partidos}} de los de 9 ya fijos.
    Cada parlay: {kind, seq, slot (hora UTC de su primer partido), legs con rank}."""
    used, weekends, out = set(used or ()), {}, []
    for x in found:
        if is_weekend(x["match_date"]):
            weekends.setdefault(weekend_of(x["match_date"]), []).append(x)
    for saturday in sorted(weekends):
        out += big_parlays(weekends[saturday], used, (fixed_big or {}).get(saturday))
    taken = used | {x["match"] for p in out for x in p["legs"]}
    return flow_parlays([x for x in found if x["match"] not in taken], fixed_seq) + out


def build_parlays(mvs: pd.DataFrame, upcoming: pd.DataFrame, ratio=None, normalize=None, bias=None,
                  lineups_for=None, used=None, fixed_seq: dict | None = None,
                  fixed_big: dict | None = None, twins: bool = False) -> list:
    """Función pura: los parlays con bono (group_parlays) de los partidos de
    model_vs_sharp que todavía no empiezan (la fila más reciente de cada uno)
    con sus momios de ahora (upcoming). Las piernas salen de LADDER_LEAGUES
    cualquier día (v2.34.0). twins: también el gemelo de otros mercados de cada
    uno (twin_parlays, rule RULE_OTHER)."""
    from src.models.side_bias import is_skipped
    up = {PP.match_key(r.home_team_norm, r.away_team_norm, normalize): r for r in upcoming.itertuples(index=False)}
    latest = {}
    order = mvs.sort_values("created_at") if "created_at" in mvs.columns else mvs
    for r in order.to_dict("records"):
        # un análisis que ya no vale (skipped_at: la última corrida no lo
        # evaluó, o es el horario viejo de un reprogramado) no es pierna: su
        # pick sale sin 🎯 (decide) y el mismo partido entraba dos veces
        if r.get("league") not in LADDER_LEAGUES or is_skipped(r):
            continue
        h, _, a = str(r["match"]).partition(" vs ")
        latest[(PP.match_key(h, a, normalize), str(r["match_date"]))] = r
    found, others = [], {}
    for (key, _), r in latest.items():
        u = up.get(key)
        if u is None:
            continue
        h, _, a = key.partition(" vs ")
        # la marca por el peso de las bajas (26-nov-26) no quita el 🎯: tampoco la pierna
        weak, lineup, _ = PP.lineup_parts(lineups_for(h, a, r["match_date"]) if lineups_for else None)
        leg = strong_leg(r, u, ratio, bias, weak, LADDER_LEAGUES)
        if not leg:
            continue
        team = u.home_team if leg["market"] == "home_win" else u.away_team
        base = {"match": str(r["match"]).lower(), "match_date": PP._utc(r["match_date"]).to_pydatetime(),
                "league": r.get("league"), "display": f"{u.home_team} vs {u.away_team}", "lineup": lineup}
        found.append({
            **base, "market": leg["market"], "label": f"Gana {team}", "family": "Ganador",
            "model_prob": round(float(leg["model"]), 3) if leg.get("model") is not None else None,
            "market_prob": round(float(leg["market_prob"]), 3), "safety": round(float(leg["market_prob"]), 3),
            "playdoit_odds": round(float(leg["playdoit_odds"]), 4),
            "pa": EP.applies(r.get("league"), leg["market"])})
        other = other_leg(r, u, ratio, bias) if twins else None
        if other:
            others[base["match"]] = {
                **base, "market": other["market"], "label": other["label"], "family": other["family"],
                "model_prob": round(float(other["model"]), 3) if other.get("model") is not None else None,
                "market_prob": round(float(other["market_prob"]), 3),
                "safety": round(float(other["market_prob"]), 3),
                "playdoit_odds": round(float(other["playdoit_odds"]), 4), "pa": False}
    built = group_parlays(found, used, fixed_seq, fixed_big)
    return built + twin_parlays(built, others) if twins else built


def _ensure(conn) -> None:
    conn.execute(text(PARLAYS_DDL))
    cols = {r[0] for r in conn.execute(text("""SELECT column_name FROM information_schema.columns
                                               WHERE table_name = 'program_parlays'""")).fetchall()}
    if "slot" not in cols:
        for sql in MIGRATE_SQL:
            conn.execute(text(sql))
    if "rule" not in cols:
        for sql in MIGRATE_BONO_SQL:
            conn.execute(text(sql))


def snapshot_parlays(hours: int = PP.SNAPSHOT_HOURS, engine=None) -> int:
    """Rehace los parlays con bono de las próximas `hours` horas con los momios
    y las alineaciones de ahora. Un parlay cuyo primer partido ya empezó (o
    empieza en LOCK_MINUTES) no se toca: quedó fijo, y sus partidos no entran
    a otro (solo la pareja de 9 comparte). Lo mismo si ESPN da por empezado alguno de sus
    partidos antes de la hora del sistema (v2.8.0, PP.started_early).
    Devuelve cuántas piernas guardó."""
    if engine is None:
        from config.database import engine
    from src.utils.team_normalizer import normalize_team
    built, rows, locked = [], [], set()
    try:
        now = pd.Timestamp.now(tz="UTC")
        lock = now + pd.Timedelta(minutes=LOCK_MINUTES)
        mvs = pd.read_sql(text("""
            SELECT * FROM model_vs_sharp
            WHERE match_date BETWEEN NOW() + make_interval(mins => :m) AND NOW() + make_interval(hours => :h)
        """), engine, params={"h": hours, "m": LOCK_MINUTES})
        with engine.begin() as conn:
            _ensure(conn)
        stored = pd.read_sql(text("""SELECT slot, day, match, rule, kind, seq FROM program_parlays
                                     WHERE slot >= NOW() - make_interval(days => :d)"""),
                             engine, params={"d": STORED_DAYS})
        # v2.8.0: también queda fijo el horario con un partido que según ESPN
        # ya empezó aunque la hora del sistema diga que falta
        early = PP.started_early(engine, normalize_team, now)
        stored = stored.to_dict("records")
        started = {PP._utc(r["slot"]) for r in stored
                   if pd.notna(r.get("slot")) and PP._row_key(r, normalize_team) in early}
        fixed = [r for r in stored if pd.notna(r.get("slot")) and (PP._utc(r["slot"]) <= lock
                                                                   or PP._utc(r["slot"]) in started)]
        locked = {PP._utc(r["slot"]) for r in fixed}
        mine = [r for r in fixed if r.get("rule") == RULE]
        used = {str(r["match"]).lower() for r in mine}
        fixed_seq, fixed_big = {}, {}
        for r in mine:
            n = int(r.get("seq") or 1)
            if r.get("kind") == FLOW:
                d = pd.Timestamp(r["day"]).date()
                fixed_seq[d] = max(fixed_seq.get(d, 0), n)
            elif r.get("kind") == BIG:
                fixed_big.setdefault(weekend_of(r["slot"]), {}).setdefault(n, set()).add(str(r["match"]).lower())
        if not mvs.empty:
            up = pd.read_sql(text(PP._UPCOMING_SQL), engine, params={"h": hours})
            gone = {str(m).lower() for m in mvs["match"] if PP._row_key({"match": m}, normalize_team) in early}
            mvs = mvs[~mvs["match"].astype(str).str.lower().isin(gone)]
            built = build_parlays(mvs, up, PP._ratio(engine), normalize_team, PP.load_bias(engine),
                                  PP._lineups_for(engine, normalize_team), used, fixed_seq, fixed_big,
                                  twins=True)
        built = [p for p in built if p["slot"] > lock and p["slot"] not in locked]
        rows = [leg for p in built for leg in p["legs"]]
        keep = sorted(s for s in locked if s > lock)
        with engine.begin() as conn:
            # un parlay sin empezar es un borrador: se reemplazan todos (menos los fijos por ESPN)
            conn.execute(text("DELETE FROM program_parlays WHERE result IS NULL AND slot > :lock"
                              + "".join(f" AND slot <> :keep{i}" for i in range(len(keep)))),
                         {"lock": lock.to_pydatetime(), **{f"keep{i}": s.to_pydatetime() for i, s in enumerate(keep)}})
            if rows:
                values, params = [], {}
                for k, r in enumerate(rows):
                    values.append("(" + ", ".join(f":{c}{k}" for c in _COLS) + ")")
                    params.update({f"{c}{k}": r[c] for c in _COLS})
                conn.execute(text(f"""INSERT INTO program_parlays ({", ".join(_COLS)}) VALUES {", ".join(values)}
                                      ON CONFLICT (slot, rule, kind, seq, rank) DO NOTHING"""), params)
    except Exception as e:
        log.error(f"❌ Parlays no guardados: {type(e).__name__}: {str(e)[:200]}")
        return 0
    bono = [p for p in built if p.get("rule", RULE) == RULE]
    twins = len(built) - len(bono)
    big = sum(1 for p in bono if p["kind"] == BIG)
    print(f"🧩 Parlays con bono: {len(bono) - big} de 3 a {FLOW_MAX} y {big} de {LADDER[BIG]} del fin de semana "
          f"({len({leg['match'] for p in bono for leg in p['legs']})} 🎯, cada uno en su parlay)"
          + (f" · {twins} gemelo(s) de otros mercados, solo para medir" if twins else "")
          + (f" · {len(locked)} horario(s) ya fijos, sin tocar" if locked else ""))
    return len(rows)


def resolve_parlays(engine=None) -> dict:
    """Liquida cada pierna ya jugada con la misma función que los picks
    (stake 1, al momio estimado de PlayDoit) y el Pago Anticipado (v2.9.0:
    el favorito que fue 2 goles arriba se cobra). El parlay y su bono salen
    de sus piernas (dashboard/parlay.py). Sin datos a los SHADOW_STALE_DAYS
    días: 'stale'."""
    if engine is None:
        from config.database import engine
    from src.models.save_bets import SHADOW_STALE_DAYS, _preload_matches, plan_shadow_resolutions
    with engine.begin() as conn:
        _ensure(conn)
    pending = pd.read_sql(text("""
        SELECT id, match, match_date, market, league, playdoit_odds FROM program_parlays
        WHERE result IS NULL AND match_date < NOW() - INTERVAL '3 hours'
    """), engine)
    if pending.empty:
        return {"pending": 0, "resolved": 0}
    priced = pending.assign(odds=pending["playdoit_odds"].astype(float))
    plan = plan_shadow_resolutions(priced, _preload_matches(pending["match_date"]))
    plan = PP._with_early_payout(engine, plan, priced)
    with engine.begin() as conn:
        if plan:
            conn.execute(text("""
                UPDATE program_parlays SET result = :result, profit = :profit, pa_paid = :pa_paid,
                                           resolved_at = NOW()
                WHERE id = :id AND result IS NULL
            """), plan)
        stale = conn.execute(text(f"""
            UPDATE program_parlays SET result = 'stale', resolved_at = NOW()
            WHERE result IS NULL AND match_date < NOW() - INTERVAL '{SHADOW_STALE_DAYS} days'
        """)).rowcount
    print(f"🧩 Piernas del parlay liquidadas: {len(plan)}/{len(pending)}"
          + (f", {stale} sin datos → stale" if stale else ""))
    return {"pending": int(len(pending)), "resolved": len(plan), "stale": int(stale or 0)}
