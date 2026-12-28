"""
src/utils/output_checks.py
==========================
Chequeo diario de las SALIDAS del sistema (21-oct-26).

Las auditorías revisaban que cada paso corriera (flujos en verde, sin
excepciones) y los errores graves corrían "bien" con números equivocados:
el xG de Understat como total de la temporada tuvo 3 semanas el modelo en
el tope de goles en las 5 grandes ligas sin que nada fallara. Esto revisa
que lo que sale tenga sentido y avisa como ERROR (llega a Telegram como
"errores tolerados") el mismo día:

  - modelo: goles esperados en el tope, distancia a Pinnacle (pipeline_invariants,
    al final de cada corrida del pipeline);
  - liquidación: cada resultado de los últimos días se vuelve a calcular con
    una implementación propia, sin resolve_market (settlement_mismatches);
  - resultados: partidos analizados que ya se jugaron y no tienen marcador;
  - pendientes atorados más allá de la ventana de 'stale';
  - xG real fuera de escala;
  - lo aprendido: claves del weekly sin actualizar en 9+ días;
  - cierres: partidos de ayer con un cierre válido (29-oct-26);
  - picks o parlays rehechos con el partido ya empezado según ESPN (5-nov-26).

Las funciones de revisión son puras; run_output_checks hace las consultas.
"""

import json
import math
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from src.utils.log import get_logger

log = get_logger(__name__)

LAMBDA_CAP_HIT = 3.49
MAX_CAP_SHARE = 0.05          # partidos con goles esperados en el tope
FAR_FROM_PIN = 0.20           # un resultado del 1X2 a 20+ pts de Pinnacle
MAX_FAR_SHARE = 0.10
MAX_MEDIAN_DIST = 0.09
MIN_ROWS = 20                 # con menos partidos no se juzga
MAX_MISSING_RESULTS = 0.15
MAX_XG_PER_MATCH = 4.0
# favourite_watch (11-nov-26): los supuestos del 🎯, src/models/favourite_watch.py
# h2h_watch (7-dic-26, v2.22.0): entre ellos vigilado, src/models/h2h_watch.py
# style_watch (10-dic-26, v2.26.0): el choque de estilos vigilado, src/models/style_watch.py
WEEKLY_KEYS = ("anchor_weights", "side_bias", "calibration_factors", "dc_params",
               "sharp_reference", "strategy_lab", "rule_evidence", "favourite_watch",
               "big_names", "h2h_watch", "style_watch")   # diario (morning y evening): con 9 días sin refrescarse, algo se rompió
WEEKLY_MAX_AGE_DAYS = 9
# 8-dic-26: una clave nueva no existe hasta el primer weekly después de que
# entra: 'h2h_watch' (v2.22.0) entró el lunes 7 después del weekly y cada
# evening decía "no existe". Cada clave nueva va aquí con el día que entró:
# sin ella, no es alarma hasta WEEKLY_MAX_AGE_DAYS días después.
WEEKLY_KEYS_SINCE = {"h2h_watch": "2026-12-07", "style_watch": "2026-12-10"}
RESOLVED =("win", "loss", "push", "half_win", "half_loss")


# ─────────────────────────────────────────────────────────────────────────────
# Modelo
# ─────────────────────────────────────────────────────────────────────────────

def pipeline_invariants(records: list) -> list:
    """records: filas de model_vs_sharp de una corrida (p_*, pin_*, lam_*).
    Devuelve los avisos (vacío = todo en orden)."""
    rows = [r for r in records or [] if r]
    if len(rows) < MIN_ROWS:
        return []
    out = []
    lams = [r for r in rows if r.get("lam_home") is not None and r.get("lam_away") is not None]
    if len(lams) >= MIN_ROWS:
        capped = sum(1 for r in lams if max(r["lam_home"], r["lam_away"]) >= LAMBDA_CAP_HIT)
        if capped / len(lams) > MAX_CAP_SHARE:
            out.append(f"Modelo: {capped} de {len(lams)} partidos con goles esperados en el tope "
                       f"(3.5) — algún dato de entrada está fuera de escala")
    dists = []
    for r in rows:
        try:
            dists.append(max(abs(float(r[f"p_{s}"]) - float(r[f"pin_{s}"])) for s in ("home", "draw", "away")))
        except (KeyError, TypeError, ValueError):
            pass
    if len(dists) >= MIN_ROWS:
        far = sum(1 for d in dists if d > FAR_FROM_PIN)
        med = sorted(dists)[len(dists) // 2]
        if far / len(dists) > MAX_FAR_SHARE:
            out.append(f"Modelo: {far} de {len(dists)} partidos a más de {FAR_FROM_PIN * 100:.0f} pts de Pinnacle")
        if med > MAX_MEDIAN_DIST:
            out.append(f"Modelo: distancia típica a Pinnacle de {med * 100:.1f} pts (normal: ~6)")
    return out


# Cobertura mínima de cada feature (23-oct-26). Por debajo, algo dejó de
# llegar. (H2H salió el 7-dic-26: el modelo ya no lo usa, v2.22.0.) xG,
# córners y tiros solo existen en las ligas que traen tiros en `matches`
# (with_shots, 27-oct-26): medidos sobre todos, una noche de Brasil y MLS
# daba "xG en 10 de 42" con los 10 de Serie A cubiertos. En esas ligas,
# desde agosto: xG 98% (la peor semana 90%), córners 93% (la peor 82%).
MIN_EVALUATED = 20
MIN_WITH_SHOTS = 10
MIN_COVERAGE = {"xg_used": ("xG", 0.60),
                "corners_used": ("córners", 0.50), "shots_used": ("tiros al arco", 0.50)}
NEEDS_SHOTS = ("xg_used", "corners_used", "shots_used")
MIN_XG_REAL_BIG5 = 0.80


def feature_coverage(stats: dict) -> list:
    """stats: contadores de una corrida del pipeline. Avisos de las features
    que casi no llegaron (vacío = en orden)."""
    n = int(stats.get("evaluated", 0))
    if n < MIN_EVALUATED:
        return []
    shots = int(stats.get("with_shots") or 0)
    out = []
    for key, (name, floor) in MIN_COVERAGE.items():
        base, where = (shots, "partidos de ligas con tiros") if key in NEEDS_SHOTS else (n, "partidos evaluados")
        if base < (MIN_WITH_SHOTS if key in NEEDS_SHOTS else MIN_EVALUATED):
            continue
        k = int(stats.get(key, 0))
        if k < floor * base:
            out.append(f"Entrada: {name} en {k} de {base} {where} (lo normal es mucho más) — "
                       f"revisar su consulta o sus nombres")
    b5 = int(stats.get("big5", 0))
    if "with_shots" in stats and shots < b5:       # las 5 grandes traen tiros: el conjunto se rompió
        out.append(f"Entrada: {shots} partidos de ligas con tiros y {b5} de las 5 grandes — "
                   f"revisar xg_proxy.leagues_with_shots")
    # Con el xG de Understat vencido (3-nov-26: el sitio no responde desde el
    # 31-oct), 0 de N es lo esperado y la causa no son los nombres ni la
    # carga: la avisan report_stale y FEED_MAX_AGE_DAYS["team_xg_real"].
    real = int(stats.get("xg_real_big5", 0))
    if b5 >= 10 and real < MIN_XG_REAL_BIG5 * b5 and not stats.get("xg_real_expired"):
        out.append(f"Entrada: xG real (Understat o FotMob) en {real} de {b5} partidos de las 5 grandes — "
                   f"nombres de team_xg_real o la carga semanal")
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Liquidación independiente
# ─────────────────────────────────────────────────────────────────────────────

def _num(v):
    try:
        f = float(v)
        return None if math.isnan(f) else f
    except (TypeError, ValueError):
        return None


def _ou(total, line, side):
    def one(L):
        if abs(total - L) < 1e-9:
            return 0
        return 1 if ((total > L) if side == "over" else (total < L)) else -1
    if abs(line * 4 - round(line * 4)) < 1e-9 and abs(line * 2 - round(line * 2)) > 1e-9:
        return {2: "win", 1: "half_win", 0: "push", -1: "half_loss", -2: "loss"}[one(line - 0.25) + one(line + 0.25)]
    return {1: "win", 0: "push", -1: "loss"}[one(line)]


def _ah(margin, line, side):
    def one(L):
        d = margin + L
        if abs(d) < 1e-9:
            return 0
        return 1 if ((d > 0) == (side == "home")) else -1
    if abs(line * 4 - round(line * 4)) < 1e-9 and abs(line * 2 - round(line * 2)) > 1e-9:
        return {2: "win", 1: "half_win", 0: "push", -1: "half_loss", -2: "loss"}[one(line - 0.25) + one(line + 0.25)]
    return {1: "win", 0: "push", -1: "loss"}[one(line)]


def settle_independent(market: str, r: dict) -> str | None:
    """Resultado de un mercado con una implementación propia (sin
    resolve_market). None si falta el dato o el mercado no está cubierto.
    Tarjetas: amarilla = 1 y roja = 1, como la liquidación (21-oct-26)."""
    hg, ag = int(r["home_goals"]), int(r["away_goals"])
    simple = {"home_win": hg > ag, "draw": hg == ag, "away_win": hg < ag,
              "btts": hg > 0 and ag > 0, "btts_no": not (hg > 0 and ag > 0),
              "dc_1x": hg >= ag, "dc_x2": hg <= ag, "dc_12": hg != ag}
    if market in simple:
        return "win" if simple[market] else "loss"
    if market in ("dnb_home", "dnb_away"):
        return "push" if hg == ag else ("win" if (hg > ag) == (market == "dnb_home") else "loss")
    g = re.fullmatch(r"(over|under)(\d)(\d)", market)
    if g:
        return _ou(hg + ag, float(f"{g.group(2)}.{g.group(3)}"), g.group(1))
    g = re.fullmatch(r"(over|under)_(\d+(?:\.\d+)?)", market)
    if g:
        return _ou(hg + ag, float(g.group(2)), g.group(1))
    g = re.fullmatch(r"ah_(home|away)_([-+]?\d+(?:\.\d+)?)", market)
    if g:
        return _ah(hg - ag, float(g.group(2)), g.group(1))
    g = re.fullmatch(r"h1_(home|draw|away)", market)
    if g:
        h1, a1 = _num(r.get("home_goals_ht")), _num(r.get("away_goals_ht"))
        if h1 is None or a1 is None:
            return None
        res = "home" if h1 > a1 else ("draw" if h1 == a1 else "away")
        return "win" if res == g.group(1) else "loss"
    for prop, cols in (("corners", ("home_corners", "away_corners")), ("cards", ("home_yellow", "away_yellow"))):
        g = re.fullmatch(prop + r"_(over|under)_(\d+(?:\.\d+)?)", market)
        if g:
            a, b = _num(r.get(cols[0])), _num(r.get(cols[1]))
            if a is None or b is None or (prop == "corners" and a + b == 0):    # 0-0 en córners = sin dato
                return None
            reds = (_num(r.get("home_red")) or 0) + (_num(r.get("away_red")) or 0) if prop == "cards" else 0
            return _ou(a + b + reds, float(g.group(2)), g.group(1))
    return None


def _match_index(matches: list) -> dict:
    idx = defaultdict(list)
    for m in matches:
        idx[(str(m["h"]).lower(), str(m["a"]).lower())].append(m)
    return idx


def _find(idx, match: str, when, normalize=None):
    if " vs " not in str(match):
        return None
    h, a = str(match).split(" vs ", 1)
    if normalize:
        h, a = normalize(h), normalize(a)
    import pandas as pd
    d = pd.Timestamp(when)
    if pd.isna(d):
        return None
    d = (d.tz_convert("UTC") if d.tzinfo else d).date()
    cand = [m for m in idx.get((h.lower(), a.lower()), []) if abs((pd.Timestamp(m["d"]).date() - d).days) <= 1]
    if len({(m["home_goals"], m["away_goals"]) for m in cand}) != 1:
        return None
    return cand[0]


def settlement_mismatches(rows: list, matches: list, normalize=None) -> list:
    """rows: [{"table", "id", "match", "match_date", "market", "result"}] ya
    liquidadas; matches: [{"h", "a", "d", goles, 1T, córners, tarjetas}].
    Devuelve las que no coinciden con la liquidación independiente."""
    idx = _match_index(matches)
    bad = []
    for r in rows:
        m = _find(idx, r["match"], r["match_date"], normalize)
        if m is None:
            continue
        mine = settle_independent(r["market"], m)
        if mine == "loss" and r["result"] == "win" and _is_true(r.get("pa_paid")):
            continue                      # v2.9.0: pago anticipado, lo revisa early_payout_problems
        if mine is not None and mine != r["result"]:
            bad.append({**r, "expected": mine, "score": f"{m['home_goals']}-{m['away_goals']}"})
    return bad


def _is_true(v) -> bool:
    """Un booleano de la base (bool, numpy.bool_, None o NaN)."""
    try:
        return v is not None and v == v and bool(v)
    except (TypeError, ValueError):
        return False


def early_payout_problems(rows: list, live: list, normalize=None) -> list:
    """v2.9.0: cada pick o pierna cobrada por el Pago Anticipado tiene que
    tener en live_scores que su equipo fue 2 goles arriba (o más). rows:
    [{table, id, match, match_date, market, league, result, pa_paid}]."""
    from src.models import early_payout as EP
    idx = EP.lead_index(live, normalize)
    bad = []
    for r in rows:
        if not _is_true(r.get("pa_paid")):
            continue
        lead = EP.lead_of(idx, r["match"], r["match_date"], r["market"], normalize)
        if not EP.applies(r.get("league"), r["market"]) or lead is None or lead < EP.PA_LEAD:
            bad.append(f"{r['table']} #{r['id']} {r['match']} {r['market']} (ventaja {lead})")
    return bad


def bono_parlay_problems(rows: list) -> list:
    """v2.9.0: cada parlay con bono guardado cumple la regla: del día de 4 a 6
    piernas y de un horario de 3 a 6, cada una el favorito de 65%+ a −500 o más
    largo en una liga con pago anticipado, sin partidos repetidos. v2.15.0: la
    escalera del fin de semana tiene justo 3, 6 o 9 piernas, todas de sábado o
    domingo (día de México) del mismo fin de semana, desde las
    LADDER_FROM_HOUR, y también puede llevar el favorito de 70+ de las ligas
    nuevas (PP.WIDE_LEAGUES). v2.34.0: el corrido lleva de FLOW_LEGS a FLOW_MAX,
    de cualquier día y también de las ligas nuevas, hasta FLOW_HOURS después del
    primero; en él y en los de 9 solo el primero tiene que empezar desde las
    LADDER_FROM_HOUR. rows: las piernas (slot, kind, seq, match, market,
    league, market_prob, playdoit_odds; match_date si se tiene)."""
    from src.models import program_parlays as PL
    from src.models import program_picks as PP
    groups = defaultdict(list)
    for r in rows:
        groups[(str(r["slot"]), r.get("kind"), r.get("seq"))].append(r)
    bad = []
    for (slot, kind, seq), legs in groups.items():
        ladder = kind in PL.LADDER
        lo = PL.min_legs(kind)
        hi = PL.LADDER[kind] if ladder else PL.FLOW_MAX if kind == PL.FLOW else PL.MAX_LEGS
        kicks = [PP._utc(x.get("match_date") if x.get("match_date") is not None else x["slot"]) for x in legs]
        name = f"{kind} {seq} de {slot[:16]}"
        if not lo <= len(legs) <= hi:
            bad.append(f"{name}: {len(legs)} piernas")
        if len({x["match"] for x in legs}) != len(legs):
            bad.append(f"{name}: un partido repetido")
        if ladder:
            if not all(PL.is_weekend(k) for k in kicks) or len({PL.weekend_of(k) for k in kicks}) != 1:
                bad.append(f"{name}: un partido fuera del fin de semana")
        if kind == PL.FLOW and max(kicks) - min(kicks) > timedelta(hours=PL.FLOW_HOURS):
            bad.append(f"{name}: un partido a más de {PL.FLOW_HOURS} h del primero")
        if (ladder or kind == PL.FLOW) and not PL.ladder_hour_ok(min(kicks)):
            bad.append(f"{name}: empieza de madrugada")
        for x in legs:
            p, o = _num(x.get("market_prob")), _num(x.get("playdoit_odds"))
            lg = x.get("league")
            if lg in PL.LEAGUES:
                cut = PL.STRONG_FAV
            elif (ladder or kind == PL.FLOW) and lg in PL.LADDER_LEAGUES:
                cut = PP.WIDE_FAV
            else:
                cut = None
            if (x.get("market") not in ("home_win", "away_win") or cut is None
                    or p is None or p < cut - 1e-9 or o is None or o < PL.MIN_LEG_ODDS - 1e-9):
                bad.append(f"{name}: {x['match']} {x.get('market')} ({p}, {o}, {lg})")
    return bad


def other_parlay_problems(rows: list, bono: list) -> list:
    """25-nov-26: cada gemelo de otros mercados (rule 'medir', solo para
    medir) es el de un parlay con bono guardado: el mismo horario, tipo y
    número, de OTHER_MIN_LEGS piernas o más y no más que él, con partidos de
    ese parlay y sin repetir; cada pierna de otro mercado (nunca el ganador ni
    el empate) de OTHER_MIN_PROB o más a −500 o más largo. rows / bono: las
    piernas de cada regla (slot, kind, seq, match, market, market_prob,
    playdoit_odds)."""
    from src.models import program_parlays as PL
    key = (lambda r: (str(r["slot"]), r.get("kind"), r.get("seq")))
    real, twins = defaultdict(set), defaultdict(list)
    for r in bono:
        real[key(r)].add(r["match"])
    for r in rows:
        twins[key(r)].append(r)
    bad = []
    for k, legs in twins.items():
        name = f"{k[1]} {k[2]} de {k[0][:16]}"
        if k not in real:
            bad.append(f"{name}: no tiene su parlay con bono")
            continue
        if not PL.OTHER_MIN_LEGS <= len(legs) <= len(real[k]):
            bad.append(f"{name}: {len(legs)} piernas")
        if len({x["match"] for x in legs}) != len(legs):
            bad.append(f"{name}: un partido repetido")
        for x in legs:
            p, o = _num(x.get("market_prob")), _num(x.get("playdoit_odds"))
            if (x["match"] not in real[k] or x.get("market") in PL.WINNER_MARKETS or p is None
                    or p < PL.OTHER_MIN_PROB - 1e-9 or o is None or o < PL.MIN_LEG_ODDS - 1e-9):
                bad.append(f"{name}: {x['match']} {x.get('market')} ({p}, {o})")
    return bad


def legs_off_target(legs: list, picks: list) -> list:
    """Función pura (6-nov-26): las piernas de un parlay con bono por jugar que
    no son el 🎯 de su partido (el pick guardado con ese mercado y sin motivo).
    Picks y parlay salen del mismo paso con los mismos momios: si no
    coinciden, el parlay recomienda algo que el pick no. legs/picks: filas
    con match, match_date, market (y reason los picks)."""
    import pandas as pd
    key = lambda r: (str(r["match"]), pd.Timestamp(r["match_date"]).tz_convert("UTC")
                     if pd.Timestamp(r["match_date"]).tzinfo else pd.Timestamp(r["match_date"]).tz_localize("UTC"))
    target = {key(p): p.get("market") for p in picks
              if p.get("market") and not (isinstance(p.get("reason"), str) and p.get("reason"))}
    return sorted({f"{x['match']} {x['market']}" for x in legs if target.get(key(x)) != x.get("market")})


# Lo analizado que sí se jugó en ese horario (9-nov-26): sin el horario viejo de
# un reprogramado (skipped_at) ni uno que ESPN dio por pospuesto. Contaban como
# marcadores que faltan y hacían pedir su liga en cada corrida (fetch_results).
PLAYED_ANALYSIS_SQL = """
    AND skipped_at IS NULL
    AND NOT EXISTS (SELECT 1 FROM live_scores s
                    WHERE s.home || ' vs ' || s.away = model_vs_sharp.match AND s.kickoff = model_vs_sharp.match_date
                      AND (s.status = 'postponed' OR COALESCE(s.clock, '') ILIKE 'postponed%%'))
"""


def missing_results(analyzed: list, matches: list, normalize=None) -> list:
    """Partidos analizados (model_vs_sharp: match, match_date) sin marcador."""
    idx = _match_index(matches)
    return [a for a in analyzed if _find(idx, a["match"], a["match_date"], normalize) is None]


LEAGUE_MISSING_MIN_N = 4
LEAGUE_MISSING_SHARE = 0.50


def leagues_without_results(analyzed: list, missing: list) -> list:
    """Ligas a las que les falta la mitad o más de los marcadores (29-oct-26):
    el total puede pasar con una liga entera sin resultados (si se cae su
    fuente) porque las demás la diluyen. Devuelve [(liga, faltan, total)]."""
    total, miss = defaultdict(int), defaultdict(int)
    for a in analyzed:
        total[a.get("league")] += 1
    for m in missing:
        miss[m.get("league")] += 1
    return sorted((lg, miss[lg], n) for lg, n in total.items()
                  if n >= LEAGUE_MISSING_MIN_N and miss[lg] >= LEAGUE_MISSING_SHARE * n)


def stale_learning(updated: dict, now: datetime | None = None) -> list:
    """{clave: updated_at} → claves del weekly sin actualizar en 9+ días. Una
    clave nueva (WEEKLY_KEYS_SINCE) que todavía no existe no es alarma en sus
    primeros 9 días: el weekly aún no la corre."""
    now = now or datetime.now(timezone.utc)
    out = []
    for k in WEEKLY_KEYS:
        ts = updated.get(k)
        if ts is None:
            since = WEEKLY_KEYS_SINCE.get(k)
            if since and now - datetime.fromisoformat(since).replace(tzinfo=timezone.utc) \
                    <= timedelta(days=WEEKLY_MAX_AGE_DAYS):
                continue
            out.append(f"Aprendizaje: '{k}' no existe")
            continue
        ts = ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
        if now - ts > timedelta(days=WEEKLY_MAX_AGE_DAYS):
            out.append(f"Aprendizaje: '{k}' sin actualizar desde {ts:%d-%b} (el weekly no lo corrió)")
    return out


# Datos que alimentan al modelo (23-oct-26): cada clase de error que ya pasó,
# revisada cada día en vez de esperar a la próxima auditoría.
MAX_MIRROR_PAIRS = 3          # 2 partidos reales con fechas espejo y mismo marcador pasan (Belgica 2023)
FEED_MAX_AGE_DAYS = {         # tabla: (columna de fecha, días)
    "team_xg_real": ("updated_at", 21),     # Understat (o FotMob), weekly; sirve 21 días (= soccerdata_feed.STALE_DAYS)
    "club_elo": ("fetched_on", 120),        # ClubElo, semanal; bloqueado desde el 29-oct (= clubelo.MAX_AGE_DAYS)
    "espn_matches": ("fetched_at", 3),      # copas, Europa, amistosos: evening
    # lo que producen las corridas de cada día (morning, evening, closing)
    "upcoming_matches": ("updated_at", 1),  # momios, cada closing
    "odds_history": ("captured_at", 1),     # fotos de momios
    "kalshi_history": ("captured_at", 2),   # referencia de Kalshi
    "model_vs_sharp": ("created_at", 2),    # el análisis del modelo
    "program_picks": ("picked_at", 1),      # los picks del dashboard
}

_NOT_BASEBALL = "COALESCE(a.league, '') NOT LIKE 'baseball%%' AND COALESCE(b.league, '') NOT LIKE 'baseball%%'"

DATA_HEALTH_SQL = {
    # la fecha espejo (6-feb ↔ 2-jun) con los mismos equipos y marcador: el
    # cargador de FBref dejó 2,271 así en Argentina
    "mirror": """SELECT COUNT(*) FROM matches a JOIN matches b
                   ON LOWER(a.home_team) = LOWER(b.home_team) AND LOWER(a.away_team) = LOWER(b.away_team)
                  AND a.id < b.id AND EXTRACT(YEAR FROM a.date) = EXTRACT(YEAR FROM b.date)
                  AND EXTRACT(DAY FROM a.date) = EXTRACT(MONTH FROM b.date)
                  AND EXTRACT(MONTH FROM a.date) = EXTRACT(DAY FROM b.date)
                  AND EXTRACT(DAY FROM a.date) <> EXTRACT(MONTH FROM a.date)
                  AND a.home_goals = b.home_goals AND a.away_goals = b.away_goals
                 WHERE a.date >= CURRENT_DATE - 400""",
    # partido con resultado y fecha futura: día y mes cruzados
    "future": "SELECT COUNT(*) FROM matches WHERE home_goals IS NOT NULL AND date > CURRENT_DATE + 1",
    # el mismo partido dos veces (±1 día, mismo marcador, mismos equipos).
    # Toda la historia desde el 9-nov-26: miraba 120 días por la fecha del
    # partido y una carga de historia con fechas viejas quedaba fuera (~20-oct:
    # 19 partidos de China de 2023-25 repetidos como "China" y "China PR";
    # junio: 8 del Mundial). Sin béisbol: una serie juega días seguidos y un
    # doble juego el mismo día, con los mismos equipos. ~1 s
    "duplicate": f"""SELECT COUNT(*) FROM matches a JOIN matches b
                      ON LOWER(a.home_team) = LOWER(b.home_team) AND LOWER(a.away_team) = LOWER(b.away_team)
                     AND a.id < b.id AND ABS(a.date::date - b.date::date) <= 1
                     AND a.home_goals = b.home_goals AND a.away_goals = b.away_goals
                    WHERE {_NOT_BASEBALL}""",
    # el mismo partido con UN equipo escrito distinto (6-nov-26: Preston vs
    # "sheffield utd" junto a Preston vs Sheffield United): misma liga, ±1 día,
    # mismo marcador y solo uno de los dos nombres igual. "duplicate" no lo veía
    # (pide los dos nombres iguales) y la fusión del evening lo deja en 0. ~6 s
    "renamed": f"""SELECT COUNT(*) FROM matches a JOIN matches b
                    ON a.id < b.id AND ABS(a.date::date - b.date::date) <= 1
                   AND COALESCE(a.league, '') = COALESCE(b.league, '')
                   AND a.home_goals = b.home_goals AND a.away_goals = b.away_goals
                   AND ((LOWER(a.home_team) = LOWER(b.home_team)) <> (LOWER(a.away_team) = LOWER(b.away_team)))
                  WHERE a.home_goals IS NOT NULL AND {_NOT_BASEBALL}""",
}


# Lo que solo escribe el pipeline cuando hay partidos que analizar (11-nov-26)
ANALYSIS_TABLES = ("model_vs_sharp", "program_picks")
IDLE_MAX_AGE_H = 36                 # la corrida "sin partidos" tiene que ser reciente para valer


def analysis_idle(coverage: dict | None, now=None) -> bool:
    """La última corrida del pipeline (morning o evening) corrió y no tenía
    partidos en los próximos 3 días (prediction_pipeline guarda idle=True en
    pipeline_coverage). En una fecha FIFA no hay picks que guardar y no es un
    error; si el pipeline deja de correr, la marca envejece y se vuelve a avisar."""
    import pandas as pd
    if not coverage or not coverage.get("idle") or not coverage.get("at"):
        return False
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    at = pd.Timestamp(coverage["at"])
    at = at.tz_localize("UTC") if at.tzinfo is None else at
    return (now - at).total_seconds() / 3600 <= IDLE_MAX_AGE_H


def data_health(counts: dict, ages: dict, idle: bool = False) -> list:
    """counts: {"mirror", "future", "duplicate", "renamed"}; ages: {tabla: días desde lo
    último, o None si está vacía o no se pudo leer}; una tabla que todavía no
    existe (instalación nueva) no viene en ages. idle: la última corrida no tenía
    partidos que analizar (analysis_idle): model_vs_sharp y program_picks no se
    escriben y no es un error. Avisos (vacío = en orden)."""
    out = []
    if int(counts.get("mirror") or 0) > MAX_MIRROR_PAIRS:
        out.append(f"Datos: {counts['mirror']} partidos repetidos con el día y el mes cruzados "
                   f"(algún cargador lee mal las fechas; ver src/utils/dates.py)")
    if int(counts.get("future") or 0) > 0:
        out.append(f"Datos: {counts['future']} partidos con resultado y fecha futura (día y mes cruzados)")
    if int(counts.get("duplicate") or 0) > 0:
        out.append(f"Datos: {counts['duplicate']} partidos repetidos (la fusión no los unió: scripts/weekly_sanity_audit.find_duplicate_pairs)")
    if int(counts.get("renamed") or 0) > 0:
        out.append(f"Datos: {counts['renamed']} partidos repetidos con un equipo escrito distinto "
                   f"(la fusión no los unió: falta el alias en src/utils/team_alias_map.py)")
    for table, age in ages.items():
        if table not in FEED_MAX_AGE_DAYS or (idle and table in ANALYSIS_TABLES):
            continue
        max_age = FEED_MAX_AGE_DAYS[table][1]
        if age is None:
            out.append(f"Datos: {table} vacía o ilegible")
        elif age > max_age:
            out.append(f"Datos: {table} sin actualizar hace {age} días (máximo {max_age})")
    return out


# Las ligas que toman tiros y córners de ESPN (src/features/espn_stats.py,
# 2-nov-26): hasta entonces la MLS no tenía un tiro en un año y nada lo decía.
ESPN_SHOTS_DAYS = 30
ESPN_SHOTS_MIN_SHARE = 0.5
ESPN_SHOTS_MIN_ROWS = 10


def espn_shots_gaps(rows: list) -> list:
    """Función pura. rows: [{league, n, with_shots}] de los partidos jugados
    en ESPN_SHOTS_DAYS días. Avisos de las ligas donde menos de la mitad
    tiene tiros (vacío = en orden)."""
    out = []
    for r in rows:
        n, k = int(r.get("n") or 0), int(r.get("with_shots") or 0)
        if n >= ESPN_SHOTS_MIN_ROWS and k < ESPN_SHOTS_MIN_SHARE * n:
            out.append(f"Datos: {r['league']} con tiros en {k} de {n} partidos de {ESPN_SHOTS_DAYS} días — "
                       f"el paso 'Tiros y córners (ESPN)' no los está llenando")
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Corrida diaria (evening)
# ─────────────────────────────────────────────────────────────────────────────

def live_score_mismatches(live: list, matches: list, normalize=None) -> list:
    """Función pura (26-oct-26): los marcadores finales de ESPN del día
    (live_scores, el resultado provisional del dashboard) que no coinciden con
    el oficial de matches del mismo partido (±1 día). Uno distinto es un
    partido de ESPN emparejado con otro o un dato malo: el dashboard habría
    dado por ganado o perdido un pick con el marcador equivocado."""
    import pandas as pd
    norm = normalize or (lambda t: t)
    idx = {}
    for m in matches:
        idx.setdefault((norm(m["h"]), norm(m["a"])), []).append(m)
    out = []
    for r in live:
        if r.get("status") != "final" or r.get("home_goals") is None:
            continue
        day = pd.Timestamp(r["kickoff"]).tz_convert("UTC").date() if pd.Timestamp(r["kickoff"]).tzinfo \
            else pd.Timestamp(r["kickoff"]).date()
        for m in idx.get((norm(r["home"]), norm(r["away"])), []):
            if abs((pd.Timestamp(m["d"]).date() - day).days) > 1:
                continue
            if (int(m["home_goals"]), int(m["away_goals"])) != (int(r["home_goals"]), int(r["away_goals"])):
                out.append({"match": f"{r['home']} vs {r['away']}", "espn": f"{r['home_goals']}-{r['away_goals']}",
                            "oficial": f"{m['home_goals']}-{m['away_goals']}"})
            break
    return out


ESPN_FINALS_MIN = 0.85          # partidos de ligas de ESPN con su final (córners y tarjetas) guardado


def espn_final_coverage(matches: list, finals: list, leagues: set, normalize=None) -> dict:
    """Función pura (v2.5.1, 26-oct-26, el dueño: "¿por qué solo los de hoy
    tienen tarjetas y córners?"): de los partidos jugados de las ligas que
    cubre ESPN, cuántos tienen su final en live_scores (mismo partido ±1 día):
    de ahí salen los córners y las tarjetas que `matches` no trae."""
    import pandas as pd
    norm = normalize or (lambda t: t)
    have = {}
    for f in finals:
        have.setdefault((norm(f["home"]), norm(f["away"])), []).append(pd.Timestamp(f["kickoff"]))
    out = {"total": 0, "covered": 0, "missing": []}
    for m in matches:
        if m.get("league") not in leagues:
            continue
        out["total"] += 1
        d = pd.Timestamp(m["d"]).date()
        ks = have.get((norm(m["h"]), norm(m["a"])), [])
        if any(abs(((k.tz_convert("UTC") if k.tzinfo else k).date() - d).days) <= 1 for k in ks):
            out["covered"] += 1
        else:
            out["missing"].append(f"{m['h']} vs {m['a']}")
    return out


def counted_twice(rows: list, window_days: int = 3) -> list:
    """Función pura (27-oct-26, PSG vs Lyon pasó del 25 al 26): el mismo
    partido con fila válida en dos fechas a window_days días o menos, en la
    misma tabla. rows: [{"table", "match", "match_date"}] liquidadas (o
    válidas, en model_vs_sharp). bets_history no: dos apuestas son dos."""
    import pandas as pd
    by = {}
    for r in rows:
        if r.get("table") == "bets_history":
            continue
        t = pd.Timestamp(r["match_date"])
        by.setdefault((r["table"], r["match"]), set()).add(t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC"))
    out = []
    for (table, match), ds in sorted(by.items()):
        ds = sorted(ds)
        if any(b - a <= pd.Timedelta(days=window_days) for a, b in zip(ds, ds[1:])):
            out.append(f"{table}: {match} ({', '.join(f'{d:%d-%b %H:%M}' for d in ds)})")
    return out


STAR_MIN_N = 30                  # con menos picks 🎯 liquidados una familia no se juzga
STAR_SHOW_N = 10                 # desde aquí sale en la línea de ✅
# desviaciones por debajo de lo que esperaba el mercado. Medido el 28-oct-26
# sobre toda la historia, el z más bajo con 30+ picks fue +0.35 (Ambos
# anotan) y +1.18 (Ganador); Goles iba en -0.78 con 28.
STAR_Z_ALARM = -2.5


def star_vs_market(picks: list) -> list:
    """Función pura (28-oct-26: los goles 🎯 iban 12 de 27 contra 54%
    esperado y nada lo vigilaba). Por familia, los picks 🎯 liquidados
    (reason NULL, win/loss) contra la probabilidad del mercado sin margen
    (market_prob). Devuelve [{"family", "n", "won", "expected", "z"}], de más
    a menos picks. Un z muy negativo con suficientes picks: el 🎯 de esa
    familia elige peor que el mercado, o una probabilidad salió volteada."""
    by = {}
    for p in picks:
        mp = _num(p.get("market_prob"))
        if isinstance(p.get("reason"), str) or p.get("result") not in ("win", "loss") or mp is None:
            continue
        s = by.setdefault(p.get("family") or "?", {"n": 0, "won": 0, "expected": 0.0, "var": 0.0})
        s["n"] += 1
        s["won"] += p["result"] == "win"
        s["expected"] += mp
        s["var"] += mp * (1 - mp)
    out = [{"family": f, "n": s["n"], "won": s["won"], "expected": s["expected"],
            "z": (s["won"] - s["expected"]) / math.sqrt(s["var"]) if s["var"] > 0 else 0.0}
           for f, s in by.items()]
    return sorted(out, key=lambda s: -s["n"])


ODDS_FEEDS = ("upcoming_matches", "odds_history")   # se quedan quietas sin créditos de The Odds API


def credits_out_today(load_state=None, now: datetime | None = None) -> bool:
    """¿Ya salió hoy el aviso de "sin créditos" (credit_budget.alert_once)?
    Lo que falta por eso (cuotas, cierres) ya se avisó: no es otro error.
    Un día después de la renovación ya no vale, y en cuanto el saldo vuelve
    arriba del umbral el preflight borra la marca (credit_budget.clear_stop,
    1-nov-26)."""
    try:
        if load_state is None:
            from src.utils.model_state import load_state
        from src.utils.credit_budget import ALERT_KEY
        now = now or datetime.now(timezone.utc)
        return (load_state(ALERT_KEY) or {}).get("stop") == now.strftime("%Y-%m-%d")
    except Exception:
        return False


CREDIT_SHORT_DAYS = 1.0          # cruzar el umbral 1+ días antes de la renovación es ERROR

CLOSING_MIN_SHARE = 0.80         # normal medido: 98-100% (9-23 oct); 24-25 oct cayó a 15-19%
CLOSING_MIN_N = 10


def closing_coverage(rows: list) -> dict:
    """Partidos sombra jugados con un cierre válido (descargado poco antes del
    kickoff, closing_quality). `rows`: {match, valid} por candidata; un
    partido cuenta como cubierto si alguna de sus candidatas lo tiene."""
    by = defaultdict(bool)
    for r in rows:
        by[r["match"]] |= bool(r.get("valid"))
    missing = sorted(m for m, ok in by.items() if not ok)
    return {"total": len(by), "covered": len(by) - len(missing), "missing": missing}


LINEUP_SINCE = "2026-10-27"      # desde aquí el pick se recalcula con la alineación (v2.5.0)
UNSEEN_MAX = 0.30                # más picks sin ver su alineación publicada que esto: el paso falla
# La marca de las bajas que pesan (v2.17.0, lineup_alerts.mark_text). Medido en ESPN 2019-26: ~12% de los
# equipo-partidos la traen (≈ 1 de cada 5 partidos). Sin ninguna en MARK_MIN_SEEN partidos que vieron su
# alineación, algo no llega (goles o posiciones en lineups): 0.8^30 ≈ 0.1%.
MARK_SINCE = "2026-11-27"
MARK_MIN_SEEN = 30
POSITIONS_MAX_MISSING = 0.20     # alineaciones de la ventana sin la posición de los titulares


def positions_coverage(rows: list) -> dict:
    """Función pura (26-nov-26): las alineaciones de la ventana sin la
    posición de los titulares (positions vacío): sin ella la marca de la
    defensa no ve a nadie. rows: lineups (sport_key, team, positions)."""
    import json
    by = {}
    for r in rows:
        pos = r.get("positions")
        pos = json.loads(pos) if isinstance(pos, str) else pos
        lg = by.setdefault(str(r.get("sport_key")), [0, 0])
        lg[0] += 1
        lg[1] += not (isinstance(pos, dict) and pos)
    total, missing = sum(v[0] for v in by.values()), sum(v[1] for v in by.values())
    worst = sorted((lg for lg, v in by.items() if v[1]), key=lambda lg: -by[lg][1] / by[lg][0])
    return {"total": total, "missing": missing, "leagues": worst}


def lineup_pick_problems(picks: list, lineups: list, profiles: dict) -> dict:
    """Función pura (26-oct-26, el dueño: "no es correcto poner que un equipo
    ganará cuando no tiene a jugadores importantes"). picks: program_picks
    jugados (match, match_date, market, reason, lineup); lineups: filas de
    `lineups` (team, opponent, is_home, kickoff, starters) de esos partidos;
    profiles: {equipo: team_profile}. Devuelve {"weak_rule": picks 🎯 a que
    gana un equipo al que le faltaron 4+ titulares habituales, "unseen": picks
    con las dos alineaciones publicadas que no las vieron, "with_lineup": de
    cuántos}."""
    import json
    import pandas as pd
    from src.models.lineup_alerts import TRIGGER_MISSING, absences
    idx = {}
    for r in lineups:
        home, away = (r["team"], r["opponent"]) if r["is_home"] else (r["opponent"], r["team"])
        xi = r["starters"] if isinstance(r["starters"], list) else json.loads(r["starters"] or "[]")
        idx.setdefault(f"{home} vs {away}", []).append((pd.Timestamp(r["kickoff"]), r["team"], xi))
    out = {"weak_rule": [], "unseen": [], "with_lineup": 0, "marked": 0, "mark_seen": 0}
    since = pd.Timestamp(MARK_SINCE, tz="UTC")
    for p in picks:
        k = pd.Timestamp(p["match_date"])
        got = {t: xi for kk, t, xi in idx.get(p["match"], []) if abs((kk - k).total_seconds()) <= 3 * 3600}
        home, _, away = str(p["match"]).partition(" vs ")
        if home not in got or away not in got:
            continue
        out["with_lineup"] += 1
        if not isinstance(p.get("lineup"), str):
            out["unseen"].append(p["match"])
        elif (k.tz_convert("UTC") if k.tzinfo else k.tz_localize("UTC")) >= since:
            # la marca de las bajas que pesan (v2.17.0): cuántos picks que vieron la alineación la traen
            out["mark_seen"] += 1
            out["marked"] += isinstance(p.get("lineup_mark"), str) and bool(p["lineup_mark"].strip())
        team = {"home_win": home, "away_win": away}.get(p.get("market"))
        if team and not isinstance(p.get("reason"), str) and team in profiles:
            a = absences(got[team], profiles[team])
            if a["known"] and len(a["missing"]) >= TRIGGER_MISSING:
                out["weak_rule"].append(f"{p['match']} ({team} sin {len(a['missing'])})")
    return out


REPICK_GRACE_MIN = 2             # el closing tarda; más que esto después del inicio = momios en juego
FINALS_WINDOW_H = 36             # el final de ESPN del mismo partido: los mismos dos equipos, a ±36 h


def repicked_after_start(picks: list, kicks: list, normalize=None, finals: list | None = None) -> list:
    """Función pura (5-nov-26): el 1-nov dos picks se rehicieron con el
    partido ya empezado (The Odds API con la hora 1-1.5 h tarde). picks:
    filas de program_picks / program_parlays (match, match_date, picked_at;
    market y result si los hay); kicks: espn_kickoffs (home, away, kickoff,
    espn_kickoff); finals: live_scores (home, away, kickoff) — el final que
    guarda el evening trae la hora de ESPN aunque el closing no la haya
    emparejado (17-nov-26: Iraklis–Panathinaikos del 8-nov empezó 2.5 h antes
    de lo que decía The Odds API y espn_kickoffs no lo tenía, así que este
    chequeo no lo vio). Devuelve los que se guardaron más de REPICK_GRACE_MIN
    después del inicio real (la hora más temprana entre la del sistema y la
    de ESPN). Sin pick (market vacío) o anulados ('stale': el horario viejo
    de un reprogramado) no cuentan."""
    import pandas as pd
    from src.models.program_picks import match_key
    utc = lambda t: (lambda x: x.tz_convert("UTC") if x.tzinfo else x.tz_localize("UTC"))(pd.Timestamp(t))
    idx, fin = defaultdict(list), defaultdict(list)
    for k in kicks:
        idx[match_key(k["home"], k["away"], normalize)].append((utc(k["kickoff"]), utc(k["espn_kickoff"])))
    for f in finals or []:
        fin[match_key(f["home"], f["away"], normalize)].append(utc(f["kickoff"]))
    out = []
    for p in picks:
        if p.get("picked_at") is None or pd.isna(p.get("picked_at")):
            continue
        if ("market" in p and not isinstance(p.get("market"), str)) or p.get("result") == "stale":
            continue
        h, _, a = str(p["match"]).partition(" vs ")
        kick = utc(p["match_date"])
        key = match_key(h, a, normalize)
        espn = [e for s, e in idx.get(key, []) if abs((s - kick).total_seconds()) <= 3 * 3600]
        espn += [e for e in fin.get(key, []) if abs((e - kick).total_seconds()) <= FINALS_WINDOW_H * 3600]
        real = min([kick] + espn)
        if utc(p["picked_at"]) > real + timedelta(minutes=REPICK_GRACE_MIN):
            out.append(f"{p['match']} (guardado {utc(p['picked_at']):%d-%m %H:%M}, empezó {real:%H:%M} UTC)")
    return out


# 21) lecturas de la base (10-nov-26): el 9-nov Neon cortó la base por pasarse
#     de la transferencia del plan gratis (5.58 de 5 GB en 9 días, con 236 MB de
#     base). Cada closing guarda lo que leyó (pipeline_runs.cells_read, db_meter);
#     un cambio que multiplica las lecturas (la fusión de repetidos de la PR #124
#     leía todo el historial en cada corrida) se ve al día siguiente.
READS_JUMP = 2.0              # el closing de hoy lee el doble o más que el de la semana
READS_MIN_CELLS = 50_000      # por debajo de esto, aunque suba, no gasta nada que importe
READS_MIN_RUNS = 6            # corridas de cada lado para comparar
# 18-nov-26: lo que lee un closing crece con las ligas que juegan en las próximas 72 h (de cada una, un año de
# córners y tarjetas: props_fair.load_history). Al volver las ligas después de la fecha FIFA pasó de 2 a 11-17
# ligas y de ~27 mil a ~83 mil celdas, con MENOS celdas por liga (13 mil → 4.9 mil), y el chequeo avisó cada
# noche como si el código leyera de más. Ahora compara celdas por liga; READS_BASE_LEAGUES cuenta lo que todo
# closing lee aunque no haya partidos (~15 mil celdas).
READS_BASE_LEAGUES = 2
READS_LEAGUES_SQL = """
    SELECT r.ran_at, r.cells_read,
           (SELECT COUNT(DISTINCT p.league) FROM program_picks p
             WHERE p.match_date > r.ran_at AND p.match_date <= r.ran_at + INTERVAL '72 hours') AS leagues
    FROM pipeline_runs r
    WHERE r.mode = 'closing' AND r.ran_at >= NOW() - INTERVAL '8 days' AND r.cells_read IS NOT NULL
"""


def reads_jump(runs: list, now: datetime | None = None) -> list:
    """runs: [{"ran_at", "cells_read", "leagues"}] del closing. Problema si la
    mediana de las últimas 24 h es READS_JUMP veces la de los 7 días anteriores,
    en celdas por liga de las próximas 72 h (sin "leagues", en celdas)."""
    import statistics

    import pandas as pd
    now = pd.Timestamp(now if now is not None else datetime.now(timezone.utc))
    now = now.tz_localize("UTC") if now.tzinfo is None else now
    today, before, raw_today = [], [], []
    for r in runs:
        c, t = r.get("cells_read"), r.get("ran_at")
        if c is None or t is None or (isinstance(c, float) and pd.isna(c)):
            continue
        lg = _num(r.get("leagues"))
        per = float(c) / (lg + READS_BASE_LEAGUES) if lg is not None else float(c)
        t = pd.Timestamp(t)
        t = t.tz_localize("UTC") if t.tzinfo is None else t
        age = (now - t).total_seconds() / 86400
        if 0 <= age < 1:
            today.append(per)
            raw_today.append(float(c))
        elif 1 <= age < 8:
            before.append(per)
    if len(today) < READS_MIN_RUNS or len(before) < READS_MIN_RUNS:
        return []
    m_today, m_before = statistics.median(today), statistics.median(before)
    if statistics.median(raw_today) < READS_MIN_CELLS or m_today < READS_JUMP * max(m_before, 1.0):
        return []
    per_league = any(_num(r.get("leagues")) is not None for r in runs)
    return [f"Lecturas de la base: cada closing de hoy lee {m_today / max(m_before, 1.0):.1f} veces más "
            + ("por liga que juega en las próximas 72 h " if per_league else "")
            + f"que la semana pasada ({m_today:,.0f} celdas contra {m_before:,.0f}"
            + (", por liga" if per_league else "") + "). Eso gasta la transferencia del plan de Neon; el log "
            "del closing dice qué consultas leen más"]


def budget_problems(st: dict, measured_24h: int) -> list:
    """Chequeo 22: el medidor guarda algo y el mes no va al límite."""
    out = []
    if measured_24h == 0:
        out.append("Presupuesto de la base: ninguna corrida guardó lo que leyó en las últimas 24 h "
                   "(db_meter): el freno del plan gratis de Neon no ve el gasto")
    if st.get("level") == "esencial":
        from src.utils.db_budget import describe
        out.append(f"Presupuesto de la base: modo esencial, el mes va al {st['pct']:.0f}% del plan gratis de "
                   f"Neon y solo corre lo esencial. {describe(st)}")
    return out


def dashboard_reads(mb: float) -> list:
    """Chequeo 30 (28-dic-26): lo que leyó el dashboard en las últimas 24 h, en MB."""
    from src.utils.db_budget import DASH_ALERT_MB_DAY
    if mb <= DASH_ALERT_MB_DAY:
        return []
    return [f"Dashboard: leyó {mb:.0f} MB de la base en 24 h (usándolo son unos 25). Una página abierta está "
            "volviendo a bajar lo mismo: así se gastó el mes del 23 al 26-dic-26"]


def _recent_measured_runs(engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text("SELECT COUNT(*) FROM pipeline_runs WHERE ran_at >= NOW() - INTERVAL '24 hours' "
                                     "AND bytes_read IS NOT NULL")).scalar() or 0)


def missing_logic(rows: list) -> list:
    """Los partidos con pick del programa sin pick por lógica (check 26). rows: {match, match_date, has_logic}."""
    return [f"{r['match']} {str(r['match_date'])[:16]}" for r in rows if not _is_true(r.get("has_logic"))]


def mixed_cross(rows: list) -> list:
    """Los picks por lógica de Champions que salieron con su liga y la Champions revueltas (check 27). rows:
    {match, match_date, separated}."""
    return [f"{r['match']} {str(r['match_date'])[:16]}" for r in rows if not _is_true(r.get("separated"))]


def run_output_checks(engine=None, normalize=None, days: int = 3) -> list:
    """Corre todo y avisa cada problema como ERROR. Devuelve los avisos."""
    import pandas as pd
    if engine is None:
        from config.database import engine
    if normalize is None:
        from src.utils.team_normalizer import normalize_team as normalize
    problems = []

    def q(sql, **p):
        return pd.read_sql(text(sql), engine, params=p)

    def state(key):
        """model_state[key] con esta misma conexión (None si no está o falla)."""
        try:
            df = q("SELECT value FROM model_state WHERE key = :k", k=key)
            v = df.iloc[0]["value"] if len(df) else None
            return json.loads(v) if isinstance(v, str) else (dict(v) if v is not None else None)
        except Exception:
            return None

    matches = q("""
        SELECT LOWER(home_team) AS h, LOWER(away_team) AS a, date::date AS d, home_goals, away_goals,
               home_goals_ht, away_goals_ht, home_corners, away_corners, home_yellow, away_yellow,
               home_red, away_red
        FROM matches WHERE home_goals IS NOT NULL AND date >= CURRENT_DATE - make_interval(days => :d)
    """, d=days + 3).to_dict("records")

    # 1) liquidación de lo resuelto en los últimos días
    rows = []
    # v2.23.0 (8-dic-26): también los picks por lógica, que se cobran con la misma función
    for table in ("bets_history", "shadow_bets", "model_proposals", "program_picks", "program_parlays", "logic_picks"):
        try:
            # v2.9.0: los picks y el parlay traen si se cobraron por el pago anticipado
            extra = ", league, pa_paid" if table in ("program_picks", "program_parlays", "logic_picks") else ""
            try:
                df = q(f"""SELECT id, match, match_date, market, result{extra} FROM {table}
                           WHERE result IN {RESOLVED} AND match_date >= NOW() - make_interval(days => :d)""", d=days)
            except Exception as e:
                if not extra or "pa_paid" not in str(e):
                    raise
                df = q(f"""SELECT id, match, match_date, market, result FROM {table}
                           WHERE result IN {RESOLVED} AND match_date >= NOW() - make_interval(days => :d)""", d=days)
            rows += [{**r, "table": table} for r in df.to_dict("records")]
        except Exception as e:
            if table in ("program_picks", "program_parlays", "logic_picks") and "does not exist" in str(e):
                continue                  # nacen con el primer pick (21-oct-26), parlay (3-nov-26) y por lógica (8-dic-26)
            problems.append(f"Liquidación: no se pudo leer {table} ({type(e).__name__})")
    bad = settlement_mismatches(rows, matches, normalize)
    if bad:
        ex = "; ".join(f"{b['table']} #{b['id']} {b['market']} {b['score']}: {b['result']}≠{b['expected']}"
                       for b in bad[:3])
        problems.append(f"Liquidación: {len(bad)} resultados no coinciden con el cálculo independiente ({ex})")

    # 2) resultados que faltan
    try:
        head = """SELECT match, match_date, league FROM model_vs_sharp
                  WHERE match_date BETWEEN NOW() - make_interval(days => :d) AND NOW() - INTERVAL '8 hours'"""
        try:
            an = q(head + PLAYED_ANALYSIS_SQL, d=days).to_dict("records")
        except Exception as e:                       # instalación nueva: live_scores nace con el closing
            if "live_scores" not in str(e) or "does not exist" not in str(e):
                raise
            an = q(head + " AND skipped_at IS NULL", d=days).to_dict("records")
        miss = missing_results(an, matches, normalize)
        if len(an) >= MIN_ROWS and len(miss) / len(an) > MAX_MISSING_RESULTS:
            problems.append(f"Resultados: {len(miss)} de {len(an)} partidos analizados sin marcador "
                            f"({', '.join(m['match'] for m in miss[:3])}…)")
        for lg, n_miss, n in leagues_without_results(an, miss):
            problems.append(f"Resultados: a {lg} le faltan {n_miss} de {n} marcadores (¿se cayó su fuente?)")
    except Exception as e:
        problems.append(f"Resultados: no se pudo revisar ({type(e).__name__})")

    # 3) pendientes atorados más allá de la ventana de 'stale'
    try:
        st = q("""SELECT
            (SELECT COUNT(*) FROM bets_history WHERE result IN ('pending', 'unresolved')
                AND match_date < NOW() - INTERVAL '8 days') AS bets,
            (SELECT COUNT(*) FROM shadow_bets WHERE result IS NULL AND match_date < NOW() - INTERVAL '11 days') AS shadow,
            (SELECT COUNT(*) FROM model_proposals WHERE result IS NULL AND match_date < NOW() - INTERVAL '11 days') AS props
        """).iloc[0]
        for name, n in (("apuestas reales", st.bets), ("sombra", st.shadow), ("propuestas", st.props)):
            if int(n or 0) > 0:
                problems.append(f"Pendientes: {int(n)} {name} atoradas más allá de su ventana")
    except Exception as e:
        problems.append(f"Pendientes: no se pudo revisar ({type(e).__name__})")
    # los picks también pasan a 'stale' a los 10 días (29-oct-26), y las piernas del parlay (3-nov-26)
    for table, stuck, what, extra in (
            ("program_picks", "picks del programa atorados", "los picks", " AND market IS NOT NULL"),
            ("program_parlays", "piernas del parlay atoradas", "las piernas del parlay", ""),
            ("logic_picks", "picks por lógica atorados", "los picks por lógica", "")):
        try:
            n = int(q(f"""SELECT COUNT(*) AS n FROM {table} WHERE result IS NULL{extra}
                          AND match_date < NOW() - INTERVAL '11 days'""").iloc[0]["n"] or 0)
            if n > 0:
                problems.append(f"Pendientes: {n} {stuck} más allá de su ventana")
        except Exception as e:
            if "does not exist" not in str(e):    # la tabla nace con lo primero que se guarda
                problems.append(f"Pendientes: no se pudo revisar {what} ({type(e).__name__})")

    # 4) xG real fuera de escala
    try:
        mx = q("""SELECT MAX(xg_for / NULLIF(matches, 0)) AS m FROM team_xg_real
                  WHERE season = (SELECT MAX(season) FROM team_xg_real)""").iloc[0]["m"]
        if mx is not None and float(mx) > MAX_XG_PER_MATCH:
            problems.append(f"xG real: {float(mx):.1f} por partido (fuera de escala)")
    except Exception:
        pass

    # 5) lo aprendido por el weekly
    try:
        st = q("SELECT key, updated_at FROM model_state WHERE key = ANY(:k)", k=list(WEEKLY_KEYS))
        problems += stale_learning({r.key: pd.Timestamp(r.updated_at).to_pydatetime() for r in st.itertuples()})
    except Exception as e:
        problems.append(f"Aprendizaje: no se pudo revisar ({type(e).__name__})")

    # 6) los datos que alimentan al modelo
    idle_note = False
    try:
        counts = {k: int(q(sql).iloc[0, 0]) for k, sql in DATA_HEALTH_SQL.items()}
        ages = {}
        for table, (col, _) in FEED_MAX_AGE_DAYS.items():
            try:
                last = q(f"SELECT MAX({col}) AS t FROM {table}").iloc[0]["t"]
                ages[table] = None if last is None or pd.isna(last) else                     (pd.Timestamp.now(tz="UTC") - (pd.Timestamp(last).tz_convert("UTC") if pd.Timestamp(last).tzinfo
                                                   else pd.Timestamp(last).tz_localize("UTC"))).days
            except Exception as e:
                if "does not exist" not in str(e):     # la tabla nace con su primera corrida
                    ages[table] = None
        try:
            cov = q("SELECT value FROM model_state WHERE key = 'pipeline_coverage'")
            v = cov.iloc[0]["value"] if not cov.empty else None
            idle = analysis_idle(json.loads(v) if isinstance(v, str) else v)
        except Exception:
            idle = False
        found = data_health(counts, ages, idle)
        idle_note = idle                           # va en la línea de ✅ (seen nace más abajo)
        quiet = [p for p in found if any(f"Datos: {t} sin actualizar" in p for t in ODDS_FEEDS)]
        if quiet and credits_out_today(state):         # 29-oct-26: la causa ya se avisó una vez hoy
            for p in quiet:
                log.warning(f"⚠️  Chequeo de salidas — {p}: sin créditos de The Odds API (ya avisado)")
            found = [p for p in found if p not in quiet]
        problems += found
    except Exception as e:
        problems.append(f"Datos: no se pudo revisar ({type(e).__name__})")

    # 6b) tiros de las ligas que los toman de ESPN (2-nov-26)
    try:
        from src.features.espn_stats import STATS_LEAGUES
        sh = q("""SELECT league, COUNT(*) AS n, SUM((home_shots_target > 0)::int) AS with_shots FROM matches
                  WHERE league = ANY(:l) AND home_goals IS NOT NULL
                    AND date BETWEEN CURRENT_DATE - make_interval(days => :d) AND CURRENT_DATE - 1
                  GROUP BY league""", l=list(STATS_LEAGUES), d=ESPN_SHOTS_DAYS).to_dict("records")
        problems += espn_shots_gaps(sh)
    except Exception as e:
        problems.append(f"Tiros de ESPN: no se pudo revisar ({type(e).__name__})")

    # 7) el marcador provisional del dashboard (ESPN) contra el oficial
    try:
        live = q("""SELECT home, away, kickoff, home_goals, away_goals, status FROM live_scores
                    WHERE kickoff >= NOW() - make_interval(days => :d)""", d=days).to_dict("records")
        bad = live_score_mismatches(live, matches, normalize)
        if bad:
            problems.append(f"Marcadores del día: {len(bad)} de ESPN no coinciden con el oficial ("
                            + "; ".join(f"{b['match']} {b['espn']}≠{b['oficial']}" for b in bad[:3]) + ")")
    except Exception as e:
        if "does not exist" not in str(e):              # la tabla nace con el primer closing
            problems.append(f"Marcadores del día: no se pudo revisar ({type(e).__name__})")

    # 8) el pick con la alineación (v2.5.0): ningún 🎯 a un equipo con 4+
    #    titulares fuera, y los picks ven la alineación cuando ESPN la publica
    seen = []                                     # lo revisado, para la línea de ✅
    if idle_note:
        seen.append("sin partidos que analizar en los próximos 3 días")
    try:
        pk = q("""SELECT match, match_date, market, reason, lineup, lineup_mark FROM program_picks
                  WHERE match_date BETWEEN GREATEST(NOW() - make_interval(days => :d), CAST(:since AS timestamptz))
                                       AND NOW() AND market IS NOT NULL""", d=days, since=LINEUP_SINCE).to_dict("records")
        if pk:
            lu = q("""SELECT sport_key, team, opponent, is_home, kickoff, starters, positions FROM lineups
                      WHERE kickoff BETWEEN GREATEST(NOW() - make_interval(days => :d), CAST(:since AS timestamptz))
                                        - INTERVAL '3 hours' AND NOW()""", d=days, since=LINEUP_SINCE).to_dict("records")
            from src.models.lineup_alerts import load_profiles
            lp = lineup_pick_problems(pk, lu, load_profiles(engine, sorted({r["team"] for r in lu})))
            seen.append(f"alineaciones ({lp['with_lineup'] - len(lp['unseen'])} de {lp['with_lineup']} picks la vieron)")
            if lp["weak_rule"]:
                problems.append(f"Picks y alineaciones: {len(lp['weak_rule'])} 🎯 a que gana un equipo con 4+ "
                                f"titulares fuera ({'; '.join(lp['weak_rule'][:3])})")
            if lp["with_lineup"] >= 10 and len(lp["unseen"]) > UNSEEN_MAX * lp["with_lineup"]:
                problems.append(f"Picks y alineaciones: {len(lp['unseen'])} de {lp['with_lineup']} picks no vieron "
                                f"la alineación publicada (el closing no los recalculó; p. ej. {lp['unseen'][0]})")
            # la marca de las bajas que pesan (v2.17.0): que salga, y que la defensa tenga posiciones
            if lp["mark_seen"]:
                seen.append(f"marcas de bajas que pesan ({lp['marked']} de {lp['mark_seen']})")
            if lp["mark_seen"] >= MARK_MIN_SEEN and not lp["marked"]:
                problems.append(f"Picks y alineaciones: ninguna marca de bajas que pesan en {lp['mark_seen']} picks "
                                "con alineación (¿faltan los goles o las posiciones en lineups?)")
            pc = positions_coverage([r for r in lu if pd.Timestamp(r["kickoff"]) >= pd.Timestamp(MARK_SINCE, tz="UTC")])
            if pc["total"] >= 20 and pc["missing"] > POSITIONS_MAX_MISSING * pc["total"]:
                problems.append(f"Alineaciones sin posición: {pc['missing']} de {pc['total']} "
                                f"({', '.join(pc['leagues'][:3])}): la marca de la defensa no los ve")
    except Exception as e:
        if "does not exist" not in str(e):        # la tabla y la columna lineup nacen con el closing
            problems.append(f"Picks y alineaciones: no se pudo revisar ({type(e).__name__})")

    # 9) córners y tarjetas de ESPN de lo jugado (v2.5.1): el evening los guarda
    try:
        from src.features.espn_lineups import espn_leagues
        played = q("""SELECT LOWER(home_team) AS h, LOWER(away_team) AS a, date::date AS d, league FROM matches
                      WHERE home_goals IS NOT NULL AND date BETWEEN CURRENT_DATE - make_interval(days => :d)
                                                               AND CURRENT_DATE - 1""", d=days).to_dict("records")
        fin = q("""SELECT home, away, kickoff FROM live_scores WHERE status = 'final'
                   AND kickoff >= CURRENT_DATE - make_interval(days => :d)""", d=days + 2).to_dict("records")
        # solo las ligas que el sistema analiza (6-nov-26): Japón y China están en
        # ESPN pero bloqueadas en SPORT_KEYS desde mayo; sus partidos no tienen
        # pick ni salen en el dashboard, y contaban como finales que faltan
        from config.settings import SPORT_KEYS
        cov = espn_final_coverage(played, fin, set(espn_leagues()) & set(SPORT_KEYS), normalize)
        seen.append(f"finales de ESPN ({cov['covered']} de {cov['total']})")
        if cov["total"] >= 10 and cov["covered"] < ESPN_FINALS_MIN * cov["total"]:
            problems.append(f"Córners y tarjetas (ESPN): solo {cov['covered']} de {cov['total']} partidos jugados "
                            f"tienen su final de ESPN (p. ej. {', '.join(cov['missing'][:3])})")
    except Exception as e:
        if "does not exist" not in str(e):
            problems.append(f"Córners y tarjetas (ESPN): no se pudo revisar ({type(e).__name__})")

    # 10) un partido reprogramado no cuenta dos veces (27-oct-26): la fecha
    #     vieja se llevaba el resultado del real (src/models/rescheduled.py)
    try:
        valid = q("""SELECT match, match_date FROM model_vs_sharp WHERE skipped_at IS NULL
                     AND match_date >= NOW() - make_interval(days => :d)""", d=days + 3).to_dict("records")
        twice = counted_twice(rows + [{**r, "table": "model_vs_sharp"} for r in valid])
        seen.append(f"reprogramados contados doble ({len(twice)})")
        if twice:
            problems.append(f"Reprogramados: {len(twice)} partidos cuentan en dos fechas ({'; '.join(twice[:3])})")
    except Exception as e:
        problems.append(f"Reprogramados: no se pudo revisar ({type(e).__name__})")

    # 11) el 🎯 contra el mercado (28-oct-26): una familia que gana muy por
    #     debajo de lo que esperaba el mercado está eligiendo peor que él
    try:
        st = star_vs_market(q("""SELECT family, reason, result, market_prob FROM program_picks
                                 WHERE market IS NOT NULL AND result IN ('win', 'loss')""").to_dict("records"))
        shown = [f"{s['family']} {s['won']} de {s['n']} (esperado {s['expected']:.1f})"
                 for s in st if s["n"] >= STAR_SHOW_N]
        if shown:
            seen.append("🎯 contra el mercado: " + ", ".join(shown))
        for s in st:
            if s["n"] >= STAR_MIN_N and s["z"] <= STAR_Z_ALARM:
                problems.append(f"🎯 contra el mercado: {s['family']} ganó {s['won']} de {s['n']} y el mercado "
                                f"esperaba {s['expected']:.1f} ({s['z']:+.1f} desviaciones): el 🎯 de esa familia "
                                f"elige peor que el mercado")
    except Exception as e:
        if "does not exist" not in str(e):        # la tabla nace con el primer pick guardado
            problems.append(f"🎯 contra el mercado: no se pudo revisar ({type(e).__name__})")

    # 12) cierres guardados (29-oct-26): del 24 al 28 de oct solo 0-53% de los
    #     partidos tuvo un cierre válido y nada avisó; sin cierres el
    #     aprendizaje del peso del modelo no recibe datos
    try:
        from src.utils.closing_quality import valid_closing_sql
        cc = closing_coverage(q(f"""SELECT match, (closing_odds IS NOT NULL AND {valid_closing_sql()}
                                                   AND closing_fetched_at > created_at) AS valid
                                    FROM shadow_bets
                                    WHERE match_date BETWEEN NOW() - INTERVAL '27 hours'
                                                         AND NOW() - INTERVAL '3 hours'""").to_dict("records"))
        seen.append(f"cierres ({cc['covered']} de {cc['total']} partidos)")
        if cc["total"] >= CLOSING_MIN_N and cc["covered"] < CLOSING_MIN_SHARE * cc["total"]:
            msg = (f"Cierres: solo {cc['covered']} de {cc['total']} partidos de ayer tienen un cierre válido "
                   f"(p. ej. {', '.join(cc['missing'][:3])})")
            if credits_out_today(state):               # el closing manda el aviso desde las 00:00 UTC
                log.warning(f"⚠️  Chequeo de salidas — {msg}: sin créditos de The Odds API (ya avisado)")
            else:
                problems.append(msg)
    except Exception as e:
        problems.append(f"Cierres: no se pudo revisar ({type(e).__name__})")

    # 13) el ritmo de créditos de The Odds API (29-oct-26): en octubre el saldo
    #     cruzó el umbral 3.5 días antes de la renovación y nada midió el ritmo
    try:
        from src.utils.credit_budget import STATE_KEY, credit_pace
        pc = credit_pace(state(STATE_KEY), datetime.now(timezone.utc))
        if pc:
            y = pc["yesterday"] or {}
            if y.get("allowance"):
                seen.append(f"créditos ayer: {y['spent']} de {y['allowance']:.0f}")
            if pc["short_days"] >= CREDIT_SHORT_DAYS:
                msg = (f"Créditos: al ritmo de los últimos {pc['days']} días (~{pc['pace']:.0f} por día) el saldo "
                       f"cruza el umbral de parada {pc['short_days']:.1f} días antes de la renovación "
                       f"del {pc['reset']:%d-%m}")
                if credits_out_today(state):
                    log.warning(f"⚠️  Chequeo de salidas — {msg} (ya sin créditos, ya avisado)")
                else:
                    problems.append(msg)
    except Exception as e:
        problems.append(f"Créditos: no se pudo revisar el ritmo ({type(e).__name__})")

    # 14) ni el pick ni el parlay se rehacen con el partido ya empezado (5-nov-26):
    #     el 1-nov Panathinaikos–AEK y Vancouver–Seattle se rehicieron con momios
    #     en juego porque The Odds API tenía la hora 1-1.5 h tarde
    try:
        kicks = q("""SELECT home, away, kickoff, espn_kickoff FROM espn_kickoffs
                     WHERE kickoff >= NOW() - make_interval(days => :d) - INTERVAL '3 hours'""", d=days)
        try:                                       # el final de ESPN, con su hora (17-nov-26)
            finals = q("""SELECT home, away, kickoff FROM live_scores
                          WHERE kickoff >= NOW() - make_interval(days => :d) - INTERVAL '2 days'
                            AND status <> 'postponed'""", d=days).to_dict("records")
        except Exception as e:
            if "does not exist" not in str(e):
                raise
            finals = []
        played = """SELECT match, match_date, picked_at, market, result FROM {t}
                    WHERE match_date BETWEEN NOW() - make_interval(days => :d) AND NOW() {extra}"""
        # los reconstruidos (backfill_picks) se guardan después del partido a propósito
        rows14 = q(played.format(t="program_picks", extra="AND source IS DISTINCT FROM 'reconstruido'"),
                   d=days).to_dict("records")
        for t in ("program_parlays", "logic_picks"):         # logic_picks: v2.23.0
            try:
                rows14 += q(played.format(t=t, extra=""), d=days).to_dict("records")
            except Exception as e:
                if "does not exist" not in str(e):
                    raise
        late = repicked_after_start(rows14, kicks.to_dict("records"), normalize, finals)
        seen.append(f"picks rehechos ya empezado el partido ({len(late)})")
        if late:
            problems.append(f"Picks en juego: {len(late)} picks o piernas de parlay se guardaron con el partido ya "
                            f"empezado según ESPN, con momios en vivo ({'; '.join(late[:3])})")
    except Exception as e:
        if "does not exist" not in str(e):        # espn_kickoffs nace con el primer closing de v2.8.0
            problems.append(f"Picks en juego: no se pudo revisar ({type(e).__name__})")

    # 15) el Pago Anticipado (v2.9.0): lo cobrado tiene que haber ido 2 goles arriba
    try:
        paid = [r for r in rows if _is_true(r.get("pa_paid"))]
        if paid:
            live = q("""SELECT home, away, kickoff, status, home_max_lead, away_max_lead FROM live_scores
                        WHERE kickoff >= NOW() - make_interval(days => :d) - INTERVAL '1 day'""", d=days)
            bad = early_payout_problems(paid, live.to_dict("records"), normalize)
            if bad:
                problems.append(f"Pago anticipado: {len(bad)} cobradas sin que ESPN diga que fueron 2 goles arriba "
                                f"({'; '.join(bad[:3])})")
        seen.append(f"pago anticipado ({len(paid)} cobradas)")
    except Exception as e:
        problems.append(f"Pago anticipado: no se pudo revisar ({type(e).__name__})")

    # 16) la regla del parlay con bono (v2.9.0) y la de su gemelo de otros
    #     mercados, solo para medir (25-nov-26)
    try:
        rows16 = q("""SELECT rule, slot, kind, seq, match, match_date, market, league, market_prob, playdoit_odds
                      FROM program_parlays
                      WHERE rule IN ('bono', 'medir') AND slot >= NOW() - make_interval(days => :d)""",
                   d=days).to_dict("records")
        legs = [x for x in rows16 if x.get("rule") == "bono"]
        twins = [x for x in rows16 if x.get("rule") == "medir"]
        bad = bono_parlay_problems(legs)
        seen.append(f"parlays con bono ({len({(str(x['slot']), x['kind'], x['seq']) for x in legs})})")
        if bad:
            problems.append(f"Parlay con bono: {len(bad)} fuera de la regla ({'; '.join(bad[:3])})")
        bad = other_parlay_problems(twins, legs)
        if twins:
            seen.append(f"gemelos de otros mercados ({len({(str(x['slot']), x['kind'], x['seq']) for x in twins})})")
        if bad:
            problems.append(f"Parlay de otros mercados (solo para medir): {len(bad)} fuera de su regla "
                            f"({'; '.join(bad[:3])})")
    except Exception as e:
        if "does not exist" not in str(e):        # la columna rule nace con el primer snapshot de v2.9.0
            problems.append(f"Parlay con bono: no se pudo revisar ({type(e).__name__})")

    # 17) lo que se ve por jugar, una vez (6-nov-26): el horario viejo de un
    #     reprogramado seguía en Próximos, en "Partidos de hoy" y podía entrar
    #     al parlay (Tigres vs Cruz Azul a las 23:00 y a la 01:00)
    try:
        ahead = q("""SELECT 'program_picks' AS "table", match, match_date FROM program_picks
                     WHERE match_date >= NOW() - INTERVAL '1 day' AND result IS DISTINCT FROM 'stale'""").to_dict("records")
        try:
            ahead += q("""SELECT 'program_parlays' AS "table", match, match_date FROM program_parlays
                          WHERE rule = 'bono' AND match_date >= NOW() - INTERVAL '1 day'
                            AND result IS DISTINCT FROM 'stale'""").to_dict("records")
        except Exception as e:
            if "does not exist" not in str(e):
                raise
        twice = counted_twice(ahead)
        seen.append(f"por jugar a dos horas ({len(twice)})")
        if twice:
            problems.append(f"Por jugar: {len(twice)} partidos se ven a dos horas distintas ({'; '.join(twice[:3])})")
    except Exception as e:
        if "does not exist" not in str(e):
            problems.append(f"Por jugar: no se pudo revisar ({type(e).__name__})")

    # 18) cada pierna de un parlay por jugar es el 🎯 de su partido (6-nov-26).
    #     Solo los que no se han fijado: después, el pick de un partido de más
    #     tarde puede cambiar con su alineación y el parlay ya está apostado
    try:
        legs = q("""SELECT match, match_date, market FROM program_parlays
                    WHERE rule = 'bono' AND result IS NULL AND slot > NOW() + INTERVAL '5 minutes'""").to_dict("records")
        if legs:
            picks = q("""SELECT match, match_date, market, reason FROM program_picks
                         WHERE match = ANY(:m) AND result IS NULL""", m=sorted({x["match"] for x in legs})).to_dict("records")
            off = legs_off_target(legs, picks)
            if off:
                problems.append(f"Parlay con bono: {len(off)} piernas que no son el 🎯 de su partido ({'; '.join(off[:3])})")
        seen.append(f"piernas del parlay = 🎯 ({len(legs)})")
    except Exception as e:
        if "does not exist" not in str(e):
            problems.append(f"Parlay con bono: no se pudo revisar sus piernas ({type(e).__name__})")

    # 19) el canal de los partidos (8-nov-26): si hay uno guardado, le llega
    #     lo de cada día. Una falla suya no pone la corrida en rojo; aquí sí sale
    try:
        from src.models import telegram_channel as TC
        ch = state(TC.KEY)
        bad = TC.problems(ch)
        problems += bad
        if ch and ch.get("chat_id") and not bad:
            seen.append(f"canal «{ch.get('title')}» al día")
    except Exception as e:
        problems.append(f"Canal: no se pudo revisar ({type(e).__name__})")

    # 20) un reprogramado con la fecha que vale (9-nov-26): Nacional vs Académico
    #     de Viseu (del 7 al 8-nov) se quedó con el horario pospuesto y anuló el
    #     real; Kristiansund vs Vålerenga perdió sus candidatas de la fecha real.
    #     Nada lo veía: el 10 solo revisa que no cuente dos veces
    try:
        from src.models import rescheduled as RS
        bad = RS.check_dates(engine, days=max(days, 30))
        problems += bad
        if not bad:
            seen.append("reprogramados en su fecha")
    except Exception as e:
        problems.append(f"Reprogramados en su fecha: no se pudo revisar ({type(e).__name__})")

    # 21) lecturas de la base (10-nov-26): ver reads_jump
    try:
        try:                                       # por liga de las próximas 72 h (18-nov-26)
            runs = pd.read_sql(text(READS_LEAGUES_SQL), engine)
        except Exception as e:
            if "program_picks" not in str(e) or "does not exist" not in str(e):
                raise
            runs = pd.read_sql(text("""
                SELECT ran_at, cells_read FROM pipeline_runs
                WHERE mode = 'closing' AND ran_at >= NOW() - INTERVAL '8 days' AND cells_read IS NOT NULL
            """), engine)
        bad = reads_jump(runs.to_dict("records"))
        problems += bad
        if not bad:
            seen.append("lecturas de la base")
    except Exception as e:
        if "cells_read" not in str(e) and "does not exist" not in str(e):   # la columna nace con el primer closing
            problems.append(f"Lecturas de la base: no se pudo revisar ({type(e).__name__})")

    # 22) el presupuesto del plan gratis de Neon (11-nov-26, src/utils/db_budget.py):
    #     sin medición de las últimas 24 h el freno no ve nada; en modo esencial
    #     el programa ya está recortado
    try:
        from src.utils import db_budget
        st = db_budget.status(engine)
        # sin la columna todavía (nace con el primer closing de v2.12.0) no hay qué revisar
        bad = [] if st.get("error") else budget_problems(st, _recent_measured_runs(engine))
        problems += bad
        if not bad and st.get("measured"):
            seen.append(f"plan gratis de Neon {st['pct']:.0f}% (modo {st['level']})")
            if st.get("bill_usd") is not None:
                seen.append(f"cuenta de Neon estimada ${st['bill_proj_usd']:.2f} de ${st['bill_cap_usd']:.0f}")
    except Exception as e:
        problems.append(f"Presupuesto de la base: no se pudo revisar ({type(e).__name__})")

    # 23) el respaldo semanal en la PC del dueño (11-nov-26, src/utils/db_backup.py):
    #     sin copia, un bloqueo de la base vuelve a dejar todo atrapado
    try:
        from src.utils.db_backup import backup_late
        if not hasattr(engine, "connect"):                  # pruebas con engine falso
            raise LookupError("pipeline_runs does not exist")
        with engine.connect() as conn:
            last = conn.execute(text("SELECT MAX(ran_at) FROM pipeline_runs WHERE mode = 'respaldo'")).scalar()
        late = backup_late(last)
        if late:
            problems.append(late)
        else:
            seen.append("respaldo semanal")
    except Exception as e:
        if "does not exist" not in str(e):
            problems.append(f"Respaldo de la base: no se pudo revisar ({type(e).__name__})")

    # 24) el parlay espera la alineación de su primera hora (v2.18.0, 28-nov-26): el
    #     de 3 de las 8:00 y el de 9 se fijaron a las 7:31 sin la del Bayern (Kane,
    #     Olise, Upamecano y Laimer fuera) y perdieron solo por él (Hamburgo 0-0)
    try:
        from src.features.espn_lineups import espn_leagues
        from src.models.parlay_wait import unwaited
        rows24 = q("""SELECT slot, kind, seq, match, match_date, league, lineup, picked_at FROM program_parlays
                      WHERE rule = 'bono' AND slot >= NOW() - make_interval(days => :d) AND slot <= NOW()""",
                   d=days).to_dict("records")
        bad = unwaited(rows24, set(espn_leagues()))
        seen.append(f"parlays que esperan la alineación de su primera hora ({len(rows24)} piernas)")
        if bad:
            problems.append(f"Parlay fijado sin esperar la alineación de su primera hora: {len(bad)} "
                            f"({'; '.join(bad[:3])})")
    except Exception as e:
        if "does not exist" not in str(e):
            problems.append(f"Parlay y alineaciones: no se pudo revisar ({type(e).__name__})")

    # 25) cada partido en un solo parlay con bono (v2.21.0, 30-nov-26, el dueño K2): West
    #     Ham el 21-nov y Hammarby el 28-nov iban en el de 3, el de 6 y el de 9, y tumbaron los tres.
    #     Desde el 23-dic-26 (v2.34.0) solo comparten los dos de 9 del mismo fin de semana
    try:
        from src.models.program_parlays import shared_legs
        rows25 = q("""SELECT day, slot, kind, seq, match, match_date FROM program_parlays
                      WHERE rule = 'bono' AND slot >= NOW() - make_interval(days => :d)""", d=days).to_dict("records")
        bad = shared_legs(rows25)
        seen.append(f"cada partido en un solo parlay ({len(rows25)} piernas)")
        if bad:
            problems.append(f"Un partido en dos parlays con bono: {len(bad)} ({'; '.join(bad[:3])})")
    except Exception as e:
        if "does not exist" not in str(e):
            problems.append(f"Partidos repetidos entre parlays: no se pudo revisar ({type(e).__name__})")

    # 26) cada partido con pick del programa tiene su pick por lógica (v2.23.0, 8-dic-26): los dos salen del
    #     mismo análisis en el morning y el evening; si falta, el paso "Picks por lógica" falló
    try:
        rows26 = q("""SELECT p.match, p.match_date, (l.id IS NOT NULL) AS has_logic
                      FROM program_picks p LEFT JOIN logic_picks l ON l.match = p.match AND l.match_date = p.match_date
                      WHERE p.market IS NOT NULL AND p.match_date BETWEEN NOW() + INTERVAL '5 minutes'
                                                                    AND NOW() + INTERVAL '48 hours'
                        AND EXISTS (SELECT 1 FROM logic_picks WHERE picked_at IS NOT NULL)""").to_dict("records")
        # EXISTS: el evening del día de la instalación cobra (y crea la tabla) antes de su primer pick por
        # lógica; sin ninguno guardado todavía no falta nada (la lección de h2h_watch, 8-dic-26)
        miss = missing_logic(rows26)
        seen.append(f"picks por lógica ({len(rows26) - len(miss)} de {len(rows26)})")
        if miss:
            problems.append(f"Picks por lógica: {len(miss)} partidos con pick del programa no tienen el suyo "
                            f"({'; '.join(miss[:3])})")
    except Exception as e:
        if "does not exist" not in str(e):        # logic_picks nace con el primer morning de v2.23.0
            problems.append(f"Picks por lógica: no se pudo revisar ({type(e).__name__})")

    # 27) los picks por lógica de Champions salen con su liga y su Champions aparte (9-dic-26): si la lectura de
    #     su liga falla, el pick sale igual pero revuelto, como antes (comparaba su liga contra los 3.7 goles de
    #     la Champions y todo parecía cerrado). Solo lee un sí o no por partido, no el detalle
    try:
        from src.models.logic_picks import CROSS_LEAGUES, OLD_CROSS_UNTIL
        rows27 = q("""SELECT match, match_date, jsonb_typeof(facts -> 'europe') = 'object' AS separated
                      FROM logic_picks
                      WHERE league = ANY(:cross) AND result IS NULL AND match_date >= CAST(:old AS timestamptz)
                        AND match_date BETWEEN NOW() + INTERVAL '5 minutes' AND NOW() + INTERVAL '48 hours'""",
                   cross=list(CROSS_LEAGUES), old=OLD_CROSS_UNTIL).to_dict("records")
        mixed = mixed_cross(rows27)
        if rows27:
            seen.append(f"Champions con su liga aparte ({len(rows27) - len(mixed)} de {len(rows27)})")
        if mixed:
            problems.append(f"Picks por lógica de Champions: {len(mixed)} salieron con su liga y la Champions "
                            f"revueltas, falló la lectura de su liga ({'; '.join(mixed[:3])})")
    except Exception as e:
        if "does not exist" not in str(e):
            problems.append(f"Picks por lógica de Champions: no se pudo revisar ({type(e).__name__})")

    # 28) los picks castigados (v2.27.0, 10-dic-26, pick_punish): la marca de cada pick por jugar cuadra con
    #     la lista de castigados guardada en la misma corrida, y ningún 🎯 sale castigado. Si no cuadra, un
    #     castigado saldría en Próximos, Telegram y el dinero, o un pick normal se escondería
    try:
        from src.models import pick_punish as PUN
        st28 = state(PUN.STATE_KEY)
        if st28 and st28.get("updated"):
            rows28 = q("""SELECT match, market, reason, punished FROM program_picks
                          WHERE market IS NOT NULL AND result IS NULL
                            AND match_date BETWEEN NOW() + INTERVAL '5 minutes' AND NOW() + INTERVAL '72 hours'
                            AND picked_at >= CAST(:u AS timestamptz) - INTERVAL '1 minute'""",
                       u=st28["updated"]).to_dict("records")
            bad = PUN.mismatches(rows28, st28.get("punished") or [])
            hidden = sum(1 for r in rows28 if PUN.is_true(r.get("punished")))
            seen.append(f"castigados ({hidden} de {len(rows28)} por jugar"
                        + (f": {', '.join(PUN.type_name(k) for k in st28.get('punished') or [])}" if hidden else "") + ")")
            if bad:
                problems.append(f"Picks castigados: {len(bad)} no cuadran con la lista de castigados "
                                f"({'; '.join(bad[:3])})")
    except Exception as e:
        if "does not exist" not in str(e):        # la columna nace con el primer pick de v2.27.0
            problems.append(f"Picks castigados: no se pudo revisar ({type(e).__name__})")

    # 29) ningún 🎯 fuera de los parlays (v2.34.0, 23-dic-26): del 1 al 22-dic, 21 de 46 🎯 no iban en ninguno y
    #     ganaron 17. Si 3 o más ya empezaron sin parlay y se podían juntar, la regla no se cumplió
    try:
        from src.models import program_parlays as PL
        since29 = {"d": days, "s": PL.FLOW_SINCE}
        stars = q("""SELECT match, match_date, changed_at FROM program_picks
                     WHERE market IN ('home_win', 'away_win') AND reason IS NULL AND punished IS NOT TRUE
                       AND league = ANY(:lg) AND result IS DISTINCT FROM 'stale' AND match_date <= NOW()
                       AND match_date >= GREATEST(NOW() - make_interval(days => :d),
                                                  CAST(:s AS date) + INTERVAL '6 hours')""",
                  lg=list(PL.LADDER_LEAGUES), **since29).to_dict("records")
        legs = q("""SELECT match, match_date FROM program_parlays
                    WHERE rule = 'bono' AND match_date >= NOW() - make_interval(days => :d)""",
                 d=days + 1).to_dict("records") if stars else []
        bad = PL.left_out(stars, legs)
        seen.append(f"🎯 en su parlay ({len(stars)})")
        if bad:
            problems.append(f"🎯 fuera de los parlays que sí se podían juntar: {len(bad)} grupo(s) ({'; '.join(bad[:3])})")
    except Exception as e:
        if "does not exist" not in str(e):
            problems.append(f"🎯 fuera de los parlays: no se pudo revisar ({type(e).__name__})")

    # 30) el dashboard no vuelve a gastar la base (v2.34.1, 28-dic-26): del 23 al 26-dic leyó hasta 500 MB en un día
    #     con la página abierta y nadie avisó hasta que el mes iba al 94%
    try:
        df = q("""SELECT COALESCE(SUM(bytes_read), 0) / 1e6 AS mb FROM pipeline_runs
                  WHERE mode = 'dashboard' AND ran_at >= NOW() - INTERVAL '24 hours'""")
        if "mb" not in df.columns:                          # pruebas con engine falso
            raise LookupError("pipeline_runs does not exist")
        mb = float(df["mb"].iloc[0])
        bad = dashboard_reads(mb)
        problems += bad
        if not bad:
            seen.append(f"dashboard {mb:.0f} MB en 24 h")
    except Exception as e:
        if "bytes_read" not in str(e) and "does not exist" not in str(e):
            problems.append(f"Lecturas del dashboard: no se pudo revisar ({type(e).__name__})")

    for p in problems:
        log.error(f"❌ Chequeo de salidas — {p}")
    if not problems:
        print(f"✅ Chequeo de salidas: liquidación ({len(rows)} revisadas), resultados, pendientes, "
              f"xG, aprendizaje y datos de entrada en orden" + "".join(f" · {x}" for x in seen))
    return problems
