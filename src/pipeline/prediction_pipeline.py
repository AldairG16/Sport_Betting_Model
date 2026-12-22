import math
import sys
import os
import traceback
from types import SimpleNamespace
import pandas as pd
from scipy.stats import poisson as _poisson

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from sqlalchemy import text as _sql_text

from config.database import engine


# ─────────────────────────────────────────────────────────────
# COVERAGE GATE — evita generar bets en mercados sin data
# ─────────────────────────────────────────────────────────────
# Umbral mínimo de cobertura para permitir bets de un mercado stats-based.
# Si la liga no tiene al menos N% de partidos con córners (o tarjetas) en los
# últimos 30 días, NO generar bets de ese mercado: quedarían siempre en
# 'unresolved' por falta de fuente de datos y contaminan la calibración.
_COVERAGE_MIN_PCT      = 0.50
_COVERAGE_WINDOW_DAYS  = 30
_COVERAGE_CACHE: dict  = {}   # key=(league, market_kind) → bool


def _has_coverage(league: str, market_kind: str) -> bool:
    """
    Devuelve True si la liga tiene >= _COVERAGE_MIN_PCT de partidos con datos
    fuente en los últimos _COVERAGE_WINDOW_DAYS días. Cachea por (liga, kind).

    market_kind: "corners" | "cards" | "shots" | "ht"
    """
    if not league:
        return False
    key = (league, market_kind)
    if key in _COVERAGE_CACHE:
        return _COVERAGE_CACHE[key]

    cols_map = {
        "corners": ("home_corners", "away_corners"),
        "cards":   ("home_yellow",  "away_yellow"),
        "shots":   ("home_shots_target", "away_shots_target"),
        "ht":      ("home_goals_ht", "away_goals_ht"),
    }
    if market_kind not in cols_map:
        _COVERAGE_CACHE[key] = False
        return False

    c1, c2 = cols_map[market_kind]
    try:
        df = pd.read_sql(
            _sql_text(f"""
                SELECT
                    COUNT(*) FILTER (WHERE {c1} IS NOT NULL AND {c2} IS NOT NULL) AS with_data,
                    COUNT(*) AS total
                FROM matches
                WHERE date >= (NOW() - INTERVAL '{_COVERAGE_WINDOW_DAYS} days')::date
                  AND league = :league
            """),
            engine,
            params={"league": league},
        )
        total = int(df.iloc[0]["total"]) if not df.empty else 0
        with_data = int(df.iloc[0]["with_data"]) if not df.empty else 0
        pct = (with_data / total) if total > 0 else 0.0
        _COVERAGE_CACHE[key] = (pct >= _COVERAGE_MIN_PCT)
    except Exception as e:
        # Si la query falla, asumimos que la liga NO tiene cobertura
        # (conservador: no usar señales no validables). Logueamos para que
        # el orchestrator vea el warning en el log de GH Actions.
        log.error(f"⚠️  league_coverage_ok({league}): error en query — asumiendo sin cobertura. {e}")
        _COVERAGE_CACHE[key] = False
    return _COVERAGE_CACHE[key]

from src.features.elo_rating import compute_elo
from src.features.team_form import get_team_form, KALMAN_BASELINE
from src.features.xg_proxy import get_team_xg, leagues_with_shots
from src.features.league_calibration import get_lambda_multipliers
from src.utils.team_normalizer import normalize_team


def _row_league_of(row) -> str:
    """
    Liga de una fila de upcoming_matches con fallback real a sport_key.

    row.get("league", default) en una Series pandas solo usa el default si la
    columna NO existe; si existe pero vale NULL devuelve NaN, que rompe
    get_league_factors y evade los kill-switches por liga.
    """
    lg = row.get("league")
    if lg is None or (isinstance(lg, float) and pd.isna(lg)) or str(lg).strip() == "":
        sk = row.get("sport_key")
        if sk is None or (isinstance(sk, float) and pd.isna(sk)):
            return ""
        return str(sk)
    return str(lg)

from src.models.dixon_coles_model import match_outcomes, RHO as RHO_DC_LITERATURE
from src.models.poisson_markets import totals_and_btts, totals_extended
from src.models.ensemble_model import ensemble_predict

from src.models.betting_engine import find_value_bets, kelly_stake, calculate_edges

from src.features.market_odds import market_probabilities
from src.features.pinnacle import no_reference_group, pinnacle_prob, pinnacle_probs
from src.utils.min_odds import MIN_EDGE_TO_PLACE
from src.models.bet_ranker import rank_bets
from src.models.save_bets import save_bets, persist_shadow_bets
from src.models.bet_filters import bet_quality_filter

from src.features.market_calibration import calibrate_probability
from src.features.market_intelligence import market_intelligence_filter, add_market_score
from src.features.line_movement import get_line_movement, apply_line_movement_signal, line_moved_against, movement_for, should_skip_low_liquidity

from src.features.corners_stats import get_team_corners
from src.features.shots_stats import get_team_shots
from src.features.cards_stats import get_team_cards
from src.models.corners_model import predict_corners, corners_to_confidence_signal
from src.models.shots_model import predict_shots, shots_to_confidence_signal
from src.models.cards_model import predict_cards

from src.features.table_lies import get_luck
from src.features.soccerdata_feed import get_real_xg
from src.features.fixture_congestion import get_fixture_congestion
from src.features.motivation_factor import get_motivation_factor, is_unreliable_match
from src.models.asian_handicap_model import (prob_ah, get_dnb_probs, consistent_score_matrix,
                                             prob_ah_from_matrix)
from src.features.weather_impact import get_weather_multiplier
from src.models.monte_carlo_simulator import simulate_match, mc_confidence_vs_analytical
from src.models.bankroll_manager import get_current_bankroll, ensure_bankroll_schema
from src.models.calibration_monitor import (
    load_calibration_factors,
    apply_calibration,
    MIN_BETS_FOR_CALIBRATION,
    _ah_group,
)
from src.models.dc_mle_fitter import get_dc_lambdas, is_params_fresh
from src.models.anchor_learner import model_weight_for, market_family, FAMILIES as ANCHOR_FAMILIES
from src.models.shade_learner import shade_scale_for, family_scale
from config.settings import PAPER_ONLY_LEAGUES
from collections import Counter


def only_fetched_leagues(df: pd.DataFrame, keys=None) -> pd.DataFrame:
    """Solo los partidos de las ligas de SPORT_KEYS (30-oct-26). Una liga
    quitada (MLS, Championship) deja sus filas en upcoming_matches hasta 7
    días después de su fecha: sin esto se seguía analizando con las últimas
    cuotas que se le descargaron."""
    if keys is None:
        from config.settings import SPORT_KEYS as keys
    if df.empty or "sport_key" not in df.columns:
        return df
    out = df[df["sport_key"].isin(keys)].reset_index(drop=True)
    if len(out) < len(df):
        gone = sorted(set(df["sport_key"]) - set(keys))
        print(f"   Ligas quitadas de SPORT_KEYS, no se analizan: {', '.join(gone)} ({len(df) - len(out)} partidos)")
    return out


# Torneos donde la mayoría de partidos se juegan en sede neutral.
# Se usa para anular el `home_adv` del MLE en estos partidos — sin esto,
# el modelo aplica una ventaja artificial al "local" del bracket que no
# existe en la realidad (Brasil vs Argentina en USA = 50/50 de venue).
NEUTRAL_VENUE_LEAGUES = {
    "soccer_fifa_world_cup",
    "soccer_uefa_euro",
    "soccer_conmebol_copa_america",
    "soccer_concacaf_gold_cup",
    "soccer_afcon",
    "soccer_afc_asian_cup",
}
from src.features.league_calibration import get_over25_rate, get_btts_rate, OVER25_SHRINK, BTTS_SHRINK, LEAGUE_FACTORS_VERSION
from src.utils.log import get_logger

log = get_logger(__name__)

# ─────────────────────────────────────────────────────────────
# CONSTANTES DE PIPELINE (módulo-level para no recrearlas en cada llamada)
# ─────────────────────────────────────────────────────────────

# Versión de la LÓGICA de decisión (viaja en el decision_log de cada bet).
# Subirla cuando cambie cómo se decide — no en cada commit, como el SHA —
# para poder separar cohortes al analizar resultados.
MODEL_VERSION = "2026-09-22-aprendizaje"

GLOBAL_CALIBRATION      = 0.85     # corrección global de sobreconfianza (walk-forward 332 bets)
CIRCUIT_BREAKER_THRESHOLD = 10.0   # bankroll mínimo para generar apuestas
# Ronda 6 (A1/R9): umbrales re-derivados de la arquitectura anclada como
# DOS parámetros con papeles distintos:
#
# 1. MIN_EDGE (0.05, piso operativo): cubre el slip de vig (~2pt con el
#    booksum medido 1.034 en pares AH) + ruido de cuota. No codifica
#    calibración — el primer intento de esta ronda lo puso en 0.085 y la
#    corrida en seco mostró que era incoherente: exigir edge ≥ 0.085 bajo el
#    ancla obliga a desviarse ≥30pt del mercado, o sea apostar SOLO en el
#    borde de la región confiable. Un piso, no un techo.
#
# 2. MAX_MODEL_DEVIATION (techo de calibración): |p_modelo − p_mercado| no
#    puede pasar 30pt. Derivación: Q-G (brecha 20-58pt a edge alto) describe
#    la generación PRE-anclaje/pre-fix-λ — no es transferible al modelo
#    actual (R7). La única medición directa de la generación anclada es
#    Q-A/Q-H: bets a desvíos de 18-36pt con brecha 1.7-4.3pt. El cap corta
#    conservadoramente por debajo del límite de esa región medida. El ajuste
#    fino por mercado vive en el gate dinámico de CLV, no aquí.
MIN_EDGE                = 0.05
MAX_MODEL_DEVIATION     = 0.30
# C1/R11 (ronda 8): piso del barrido shadow — el rango observable empieza
# aquí. Banda [0-2pt) fuera por diseño (ruido de cuota); declarado en
# docs/historial/AUDITORIA_RONDA8.md §2.3.
SHADOW_MIN_DEV          = 0.02
# Filtro Pinnacle (25-sep-26): una bet real exige p_pinnacle − 1/cuota ≥ esto
# (el mismo umbral de la cuota mínima para PlayDoit, src/utils/min_odds.py).
SHARP_MIN_EDGE          = MIN_EDGE_TO_PLACE
MAX_ODDS                = 3.80     # elimina longshots
MAX_BETS_PER_MATCH      = 2
MAX_RELIABLE_EDGE       = 0.499
MAX_PROB_RATIO          = 2.0
MIDWEEK_DAYS            = frozenset({0, 1, 2})  # Lun/Mar/Mié

CORNERS_DEFAULT_ODDS = 1.80
CARDS_DEFAULT_ODDS   = 1.80

# Edge mínimo por mercado (backtest 120d, 585 bets — conservador, no el óptimo absoluto)
# ah_home_fav subido 0.15→0.20 (15-jun-2026): 6 bets en 90d con 0 wins (-100% ROI)
# pese al threshold previo de 0.15 — el modelo sobreestima favoritos AH consistentemente.
# Ronda 6 (A1/R9): tabla re-derivada de la arquitectura anclada. Los valores
# viejos (0.04-0.20) se calibraron contra el modelo SIN ancla y quedaron
# incoherentes: ah_*_fav exigía 64pt de desvío (bloqueo aritmético, no
# decisión) y dc quedaba en 17pt (vía de menor resistencia). Ahora todos los
# mercados comparten el mismo piso operativo (0.05) y el techo de desvío
# del modelo vive en MAX_MODEL_DEVIATION, aplicado como filtro aparte. La
# diferencia por mercado la decide el gate de CLV con datos, no esta tabla.
MIN_EDGE_BY_MARKET = {
    "home_win":     0.05,
    "over25":       0.05,
    "under25":      0.05,
    "draw":         0.05,
    "btts":         0.05,
    "btts_no":      0.05,
    "dnb_home":     0.05,
    "dnb_away":     0.05,
    "dc_1x":        0.05,
    "dc_x2":        0.05,
    "ah_home_fav":  0.05,
    "ah_home_pk":   0.05,
    "ah_home_dog":  0.05,
    "ah_away_fav":  0.05,
    "ah_away_pk":   0.05,
    "ah_away_dog":  0.05,
}

# Ligas problemáticas: exigir más edge
TOUGH_LEAGUES = {
    "soccer_italy_serie_a",
    "soccer_usa_mls",
    "soccer_france_ligue_one",
}

# Mejora 4: sweet spots de cuota por mercado (bandas inclusivas) — fuera de
# la banda no se apuesta. Constante desde el 22-sep-26 para que
# rule_evidence mida contra resultados la MISMA banda que aplica el filtro.
SWEET_SPOTS = {
    "home_win": (1.30, 3.80),
    "over25":   (1.50, 3.00),
    "draw":     (2.50, 5.00),
}

# Tilde favorito-longshot (etapa 7): cuotas > FLB_REF se encogen y < FLB_REF
# se levantan, con asimetría por lado. A nivel de módulo desde el 22-sep-26
# para que rule_evidence mida el sesgo con el mismo corte y los mismos lados.
FLB_TILT = 0.12
FLB_REF = 2.8
_FLB_HOME_SIDES = ("home_win", "dnb_home", "dc_1x", "h1_home", "h2_home")
_FLB_AWAY_SIDES = ("away_win", "dnb_away", "dc_x2", "h1_away", "h2_away")


def flb_side(market: str) -> str:
    """Lado del mercado para la asimetría por localía del FLB."""
    m = str(market)
    if m in _FLB_HOME_SIDES or m.startswith("ah_home"):
        return "home"
    if m in _FLB_AWAY_SIDES or m.startswith("ah_away"):
        return "away"
    return "neutral"

# Ligas bloqueadas: ROI negativo consistente en walk-forward + producción
# Auditoría 15-jun-2026 sobre 830 bets reales (90d):
#   soccer_efl_champ:          67 bets, -31.9% ROI, -10.34u → BLOQUEADA
#   soccer_epl:                43 bets, -44.6% ROI,  -8.69u → BLOQUEADA
#   soccer_greece_super_league:13 bets, -49.2% ROI,  -4.17u → BLOQUEADA
BLOCKED_LEAGUES = {
    # K1 (ronda 16): n=21 partidos con resultado en 3 años — no medible
    # para LEAGUE_FACTORS (Q-CA) → bloqueada en vez de correr con defaults.
    # (1-oct-26: los demás estaban guardados como K-League; con su historia
    # ya en su liga y sus factores medidos, reactivarla es decisión del dueño.)
    "soccer_norway_eliteserien",
    "soccer_fifa_world_cup_qualifiers_europe",
    "soccer_uefa_europa_league",
    "soccer_netherlands_eredivisie",
    "soccer_conmebol_copa_libertadores",
    # RE-HABILITADAS 10-sep-26 a pedido del dueño:
    #   soccer_uefa_champs_league (antes -100% ROI) y soccer_epl (antes
    #   -44.6% ROI). Vigilar: si vuelven a perder, el CLV gate y la
    #   calibración con holdout las detectarán — re-bloquear con evidencia
    #   fresca, no con el histórico viejo del modelo pre-revisión.
    # RE-HABILITADAS 17-sep-26 (experimento con modelo anclado, red de
    # seguridad: CLV gate por liga n>=20 / CLV<=-5% → auto-bloqueo):
    #   turkey, greece — fallas de muestra chica o del modelo viejo
    #   inflado; el nuevo modelo las re-juzga. (Norway y Eredivisie
    #   volvieron a esta lista el 21-sep por K1, arriba.)
    # Bloqueada ≠ ignorada: el shadow sweep corre ANTES de este filtro, así
    # que sus candidatas se siguen midiendo contra el cierre.
    "soccer_japan_j_league",
    "soccer_efl_champ",
}

# Grupos mutuamente excluyentes por partido
_EXCLUSIVE_GROUPS = {
    "home_win":  "1x2",
    "draw":      "1x2",
    "away_win":  "1x2",
    "dnb_home":  "1x2",
    "dnb_away":  "1x2",
    "dc_1x":     "dc",
    "dc_x2":     "dc",
    "dc_12":     "dc",
    "over25":    "goals_total",
    "under25":   "goals_total",
    "over_1.5":  "goals_15",
    "under_1.5": "goals_15",
    "over_3.5":  "goals_35",
    "under_3.5": "goals_35",
    "btts":      "btts",
    "btts_no":   "btts",
    "h1_home":   "h1_1x2",
    "h1_draw":   "h1_1x2",
    "h1_away":   "h1_1x2",
    "h2_home":   "h2_1x2",
    "h2_draw":   "h2_1x2",
    "h2_away":   "h2_1x2",
}

def _exclusive_group(market: str) -> str | None:
    """
    Grupo de exclusión del mercado (máximo una bet por grupo y partido).
    Los AH paramétricos apuestan al resultado del partido igual que el 1X2
    y el DNB ('ah_home_-0.50' ES la victoria local), así que comparten el
    grupo "1x2". Mientras market_intelligence_filter descartaba los AH en
    cuanto pasaba un mercado principal, la falta no se notaba.
    """
    m = str(market)
    if m.startswith(("ah_home_", "ah_away_")):
        return "1x2"
    return _EXCLUSIVE_GROUPS.get(m)


# Mercados con odds fijas (edge irreal sin odds reales del mercado)
_DISABLED_MARKETS = {
    "over_1.5", "under_1.5",
    "over_3.5", "under_3.5",
    "shots_over_5.5", "shots_under_5.5",
    "dc_12",
}

# Mercados bloqueados por ROI negativo persistente (auditoría 17-may-2026, 746 bets)
# RE-HABILITADOS 17-sep-26: under25, away_win y btts fallaban con el xG
# inflado; ahora bajo arquitectura anclada + tilte asimétrico. dnb_home
# sigue bloqueado (mercado nicho, sin evidencia nueva).
# away_win NO llegó a re-habilitarse: un bloqueo fijo en el filtro de
# mercados (desde abril) lo seguía impidiendo. Desde el 22-sep vuelve solo
# con evidencia shadow (ver el filtro y clv_gate.run_shadow_reactivation).
_BLOCKED_MARKETS = {
    "dnb_home",
}

# Estado APRENDIDO por el weekly (DB, tabla model_state). Se lee en cada
# corrida, no al importar: antes el CLV gate se cargaba de archivos al
# importar el módulo, y en CI esos archivos no existían (morían con el
# runner del weekly) — el kill-switch dinámico nunca aplicó en producción.
#   blocked_markets / blocked_leagues: CLV gate (se suman a los estáticos)
#   reactivated: grupos de bloqueo fijo que el shadow ya reactivó
#   anchor: peso del modelo vs mercado por familia (anchor_learner)
#   shades: escala de los ajustes manuales por familia (shade_learner)
#   side_bias: sesgo del modelo por lado contra Pinnacle (side_bias)
#   filters: filtros de selección prendidos/apagados (filter_learner)
#   timing_blocked: horarios sin dinero real (timing_learner)
def load_learned_state() -> dict:
    from scripts.clv_gate import (load_clv_blocked_markets, load_clv_blocked_leagues,
                                  load_shadow_reactivated)
    from src.models.anchor_learner import load_anchor_weights
    from src.models.filter_learner import load_filter_switches
    from src.models.shade_learner import load_shade_scales
    from src.models.side_bias import load_side_bias
    from src.models.timing_learner import load_blocked_windows
    state = {"blocked_markets": set(), "blocked_leagues": set(),
             "reactivated": set(), "anchor": {}, "shades": {}, "side_bias": {},
             "filters": {}, "timing_blocked": set(), "load_errors": []}
    loaders = (("blocked_markets", load_clv_blocked_markets),
               ("blocked_leagues", load_clv_blocked_leagues),
               ("reactivated", load_shadow_reactivated),
               ("anchor", load_anchor_weights),
               ("shades", load_shade_scales),
               ("side_bias", load_side_bias),
               ("filters", load_filter_switches),
               ("timing_blocked", load_blocked_windows))
    for key, fn in loaders:
        try:
            state[key] = fn()
        except Exception as e:
            # ERROR y falla CERRADA (1-oct-26): con el default se levantaban en
            # silencio los bloqueos y los pesos aprendidos. La corrida sigue
            # midiendo (shadow), pero no registra apuestas reales.
            log.error(f"❌ Estado aprendido '{key}' no disponible: {e} — sin apuestas reales en esta corrida")
            state["load_errors"].append(key)
    return state


def real_bets_with_state(learned: dict, real_bets: list) -> list:
    """Falla CERRADA: si faltó alguna parte del estado aprendido (bloqueos,
    peso del modelo, sesgos), las apuestas reales de la corrida no se
    registran; las candidatas en sombra se guardan igual."""
    if learned.get("load_errors") and real_bets:
        log.error(f"❌ {len(real_bets)} apuestas reales NO registradas: faltó el estado aprendido "
                  f"({', '.join(learned['load_errors'])})")
        return []
    return real_bets

# =========================
# LAMBDAS DIXON-COLES (función pura — testeable, ronda 4)
# =========================
# home_advantage es un REPARTO (avg goles local / avg visitante, ver
# league_calibration.py), NO un multiplicador: con equipos promedio debe
# cumplir λ_total = 2.5·tempo y λ_home/λ_away = home_advantage. Aplicarlo
# como multiplicador solo a λ_home dejaba el total en (1+HA)·baseline·tempo
# (+23% de goles esperados medido en producción — ronda 4, D4/D8).
BIG5_LEAGUES = ("soccer_epl", "soccer_spain_la_liga", "soccer_germany_bundesliga",
                "soccer_italy_serie_a", "soccer_france_ligue_one")   # xG real de Understat (o FotMob)
REAL_XG_SOURCES = ("understat", "fotmob")


def xg_source_label(home_xg, away_xg) -> str:
    """De dónde salió el xG del partido: la fuente real si los dos equipos la
    tienen ("understat", "fotmob" o las dos unidas con "+"), si no "proxy"."""
    srcs = [(x or {}).get("source") for x in (home_xg, away_xg)]
    if not all(s in REAL_XG_SOURCES for s in srcs):
        return "proxy"
    return srcs[0] if srcs[0] == srcs[1] else "+".join(sorted(set(srcs)))
LAMBDA_CAP = 3.5   # guardia de cola (simulado: recorta ~1% de ratings legítimos)

def compute_lambdas(home_attack, home_defense, away_attack, away_defense,
                    home_advantage, tempo, baseline=None):
    """
    Lambdas de Poisson por equipo desde ratings de goles absolutos.

    Los ratings viven en escala de goles (baseline = KALMAN_BASELINE), así
    que attack × defense da goles² → (a/B)·(d/B) los vuelve adimensionales
    y el reparto μ_h/μ_a fija el nivel de liga (2.5·tempo) y la ventaja
    local como reparto, no como multiplicador.
    """
    b = baseline if baseline is not None else KALMAN_BASELINE
    mu   = 2.5 * tempo
    mu_h = mu * home_advantage / (1 + home_advantage)
    mu_a = mu / (1 + home_advantage)
    lambda_home = (home_attack / b) * (away_defense / b) * mu_h
    lambda_away = (away_attack / b) * (home_defense / b) * mu_a
    return lambda_home, lambda_away

# Mercados que model_probs puede producir (el anclaje y el resolver se
# validan contra este conjunto en tests — ronda 4, D13).
MODEL_PROB_MARKETS = frozenset({
    "home_win", "draw", "away_win", "over25", "under25", "btts", "btts_no",
})

# (ronda 5: ANCHOR_MAP fue sustituido por _anchorable() + los prefijos
# paramétricos de arriba — el ancla ya no es un mapa fijo de 7 mercados.)

# Reparto 1T/2T medido sobre 4,559 partidos con descanso publicado (12
# ligas, fracción 1T entre 0.426 y 0.471): antes 50% + 55% = 105% (D9).
HT_FIRST_HALF_FRACTION = 0.44

# ─────────────────────────────────────────────────────────────────
# ANCLAJE EXTENDIDO (ronda 5, decisión (b) de N1/N2)
# ─────────────────────────────────────────────────────────────────
# El ancla 65/35 (brecha 1.7pt medida) se extiende a TODOS los mercados
# con devig confiable de dos patas o trío completo. Q-G midió que la ruta
# no anclada (blend calibrate_probability) acumula 8.7pt de brecha media
# y hasta 20-58pt en los tramos de edge alto. Los tríos parciales (DC) y
# los mercados sin par de cuotas NO anclan: van por el blend simétrico.
ANCHOR_PARAMETRIC_PREFIXES = (
    "ah_home_", "ah_away_",
    "dnb_home", "dnb_away",
    "corners_over_", "corners_under_",
    "cards_over_", "cards_under_",
    "h1_", "h2_",
)


def _anchorable(market) -> bool:
    """True si el mercado puede anclarse (devig de par o trío completo)."""
    m = str(market)
    return m in MODEL_PROB_MARKETS or m.startswith(ANCHOR_PARAMETRIC_PREFIXES)


def _devig_two_way(o_a, o_b):
    """
    Probabilidad sin margen de un par de cuotas. None si falta una pata o
    el booksum sale del rango creíble [0.95, 1.15]: las cuotas son el MÁXIMO
    entre casas, así que un par inconsistente (booksum < 1) no representa
    un mercado real y anclarlo inyectaría un precio falso.
    """
    if not o_a or not o_b:
        return None
    ia, ib = 1.0 / o_a, 1.0 / o_b
    tot = ia + ib
    if not (0.95 <= tot <= 1.15):
        return None
    return ia / tot


def _devig_three_way(o1, o_x, o2):
    """
    Devig proporcional de un trío. None si falta una pata o el booksum sale
    de [0.90, 1.15] (ronda 6, A3): con cuotas-máximo entre casas el booksum
    de tríos cae bajo 1.00 el 25% de las veces (mediana ~0.99 — Q-O) y eso
    es un consenso válido; lo que se rechaza es el extremo incoherente
    (medido: mín 0.139, fila rota).
    """
    if not (o1 and o_x and o2):
        return None
    tot = 1.0 / o1 + 1.0 / o_x + 1.0 / o2
    if not (0.90 <= tot <= 1.15):
        return None
    return tot  # normalización: p_i = (1/o_i) / tot

# =========================
# SAFE HELPERS (CRÍTICO)
# =========================

def get_safe_form(team, venue: str = None):
    """
    Wrapper seguro de get_team_form que garantiza un dict válido.
    venue="home" → forma solo como local
    venue="away" → forma solo como visitante
    venue=None   → combinada (fallback)
    """
    form = get_team_form(team, venue=venue)

    if not form:
        return {
            "matches":        0,
            "gpg":            1.2,
            "gcpg":           1.2,
            "ppg":            1.2,
            "spg":            10,
            "stpg":           3,
            "attack_rating":  1.0,
            "defense_rating": 1.0,
            "is_fallback":    True,
            "venue":          venue or "combined",
        }

    return form


def safe_odds(value):
    if value is None or pd.isna(value) or value <= 1:
        return None
    if value > 15:
        return None
    return float(value)


def clamp_prob(p):
    return max(0.01, min(p, 0.95))


# =========================
# MAIN PIPELINE
# =========================

def _previous_fit_rho():
    """rho del fit ANTERIOR al actual (model_state_history) — estado de la
    puerta de tau para la histéresis. None si no hay histórico."""
    try:
        from sqlalchemy import text as _text
        with engine.connect() as _c:
            _rows = _c.execute(_text("""
                SELECT value->>'rho' AS rho
                FROM model_state_history
                WHERE key = 'dc_params'
                ORDER BY fitted_at DESC LIMIT 2
            """)).fetchall()
        if len(_rows) >= 2 and _rows[1][0] is not None:
            return float(_rows[1][0])
    except Exception:
        pass
    return None


# =========================
# ETAPAS POR PARTIDO (refactor 22-sep-26)
# =========================
# run_prediction_pipeline era una sola función de ~1,950 líneas. Cada
# etapa es ahora una función con entradas y salidas explícitas; el código
# de cada una es el mismo que antes (verificado con los goldens de
# tests/test_pipeline_end_to_end.py y tests/test_pipeline_extended.py).

MIN_FORM_MATCHES = 5

# xG por partido fuera de este rango es un dato roto (21-oct-26: el xG de
# Understat llegaba como total de la temporada, 23 "por partido").
XG_PER_MATCH_RANGE = (0.0, 4.0)


def _credible_xg(xg: dict | None) -> dict | None:
    """El xG solo entra al ataque/defensa si es creíble como goles por partido."""
    if not xg:
        return None
    lo, hi = XG_PER_MATCH_RANGE
    try:
        ok = lo <= float(xg["xg_for"]) <= hi and lo <= float(xg["xg_against"]) <= hi
    except (KeyError, TypeError, ValueError):
        ok = False
    if not ok:
        log.warning(f"⚠️  xG descartado por fuera de escala: {xg}")
        return None
    return xg


# Peso de Dixon-Coles frente a la forma según la historia del equipo en los
# últimos 3 años (21-oct-26). Prueba fuera de muestra con los ajustes
# semanales guardados (526 partidos, 23-sep → 20-oct): log-loss 1X2 1.066
# con 25% (lo que corría), 1.014 con 55% y 0.996 con 75%; mejor en 21 de
# 27 ligas. La forma son goles crudos de los últimos 8 partidos, sin
# ajustar por la fuerza del rival ni de la liga; Dixon-Coles sí.
# 22-dic-26: con 30 o más, 75% → 90%. Con la memoria de un año,
# en 102 mil partidos de 2015-26 el 90% es mejor en ganador y en goles.
DC_WEIGHT_BY_HISTORY = ((30, 0.90), (15, 0.55), (0, 0.25))
MIN_DC_WEIGHT = 0.5      # por debajo, el partido no se evalúa (ver _stage_lambdas)


def dc_weight_for(history: int) -> float:
    for min_matches, w in DC_WEIGHT_BY_HISTORY:
        if history >= min_matches:
            return w
    return DC_WEIGHT_BY_HISTORY[-1][1]


# Los goles del partido, cerca de lo que se mete en su liga (22-dic-26).
# El total esperado se movía de más: donde el modelo decía muchos goles caían
# menos, y al revés. Se acerca al promedio de la liga en los últimos
# GOAL_LEVEL_DAYS días: total nuevo = promedio·(total/promedio)^GOAL_LEVEL_B·e^C,
# con el mismo reparto entre los dos. B y C se aprendieron en 2015-20 y se
# midieron en 2021-26: el error de más/menos 2.5 frente a las casas baja 62%.
GOAL_LEVEL_DAYS = 240
GOAL_LEVEL_MIN_N = 40
GOAL_LEVEL_B = 0.48
GOAL_LEVEL_C = 0.017


def goal_level_factor(lambda_home: float, lambda_away: float, league_avg) -> float | None:
    """Por cuánto se multiplican los goles de los dos equipos. None = no se toca."""
    total = float(lambda_home) + float(lambda_away)
    if not league_avg or league_avg <= 0 or total <= 0:
        return None
    return float((total / float(league_avg)) ** (GOAL_LEVEL_B - 1) * math.exp(GOAL_LEVEL_C))


def load_league_goals(leagues) -> dict:
    """{liga: goles por partido en los últimos GOAL_LEVEL_DAYS días}, solo con
    GOAL_LEVEL_MIN_N partidos o más."""
    df = pd.read_sql(_sql_text("""
        SELECT league, AVG(home_goals + away_goals)::float AS goals, COUNT(*) AS n FROM matches
        WHERE date >= CURRENT_DATE - CAST(:d AS int) AND home_goals IS NOT NULL AND away_goals IS NOT NULL
          AND league = ANY(:l)
        GROUP BY league HAVING COUNT(*) >= :n
    """), engine, params={"d": GOAL_LEVEL_DAYS, "l": list(leagues), "n": GOAL_LEVEL_MIN_N})
    return {r.league: float(r.goals) for r in df.itertuples()}


def _safe_league_goals(df) -> dict:
    """Los goles de las ligas de hoy, sin copas entre ligas ni torneos en sede
    neutral (ahí el promedio no es de esos equipos). Vacío si no se puede leer:
    los goles esperados quedan como salen."""
    from src.features.clubelo import cross_league
    try:
        leagues = {_row_league_of(r) for _, r in df.iterrows()}
        leagues = {lg for lg in leagues if lg and not cross_league(lg) and lg not in NEUTRAL_VENUE_LEAGUES}
        return load_league_goals(leagues) if leagues else {}
    except Exception as e:
        log.warning(f"⚠️  Goles por liga ilegibles ({type(e).__name__}) — goles esperados sin acercar a la liga")
        return {}


def load_team_history_counts(years: int = 3) -> dict:
    """{equipo en minúsculas: partidos con resultado en los últimos `years`
    años}. Hasta el 21-oct-26 el peso de Dixon-Coles miraba los partidos de
    la ventana de la forma (8 como máximo): los umbrales de 15 y 30 nunca se
    cumplían y Dixon-Coles pesaba siempre 25%."""
    df = pd.read_sql(_sql_text("""
        SELECT team, COUNT(*) AS n FROM (
            SELECT LOWER(home_team) AS team FROM matches
            WHERE date >= CURRENT_DATE - make_interval(years => :y) AND home_goals IS NOT NULL
            UNION ALL
            SELECT LOWER(away_team) FROM matches
            WHERE date >= CURRENT_DATE - make_interval(years => :y) AND home_goals IS NOT NULL
        ) t GROUP BY team
    """), engine, params={"y": years})
    return {r.team: int(r.n) for r in df.itertuples()}


def _safe_clubelo(df) -> dict:
    """{equipo: fuerza de su liga según ClubElo} de los equipos de partidos
    entre ligas distintas (Champions, Europa League; 22-oct-26). Vacío sin
    esos partidos o sin la foto semanal de ClubElo: el partido sigue sin
    ajuste (y sin pick)."""
    from src.features import clubelo as CE
    try:
        cross = [r for _, r in df.iterrows() if CE.cross_league(_row_league_of(r))]
        if not cross:
            return {}
        teams = {normalize_team(r[c]) for r in cross for c in ("home_team", "away_team")}
        return CE.team_strengths(teams, CE.load_latest())
    except Exception as e:
        log.warning(f"⚠️  ClubElo ilegible ({type(e).__name__}) — partidos entre ligas sin ajuste")
        return {}


def _safe_history_counts() -> dict | None:
    try:
        return load_team_history_counts()
    except Exception as e:
        log.warning(f"⚠️  Historia por equipo ilegible ({type(e).__name__}) — peso de Dixon-Coles por la forma")
        return None


def _stage_team_strengths(row, stats):
    """Etapa 1 — fuerzas de ataque/defensa de ambos equipos (forma, xG, fatiga, motivación). None = no evaluar el partido."""

    home = normalize_team(row.home_team)
    away = normalize_team(row.away_team)
    date = row.match_date

    # =========================
    # ODDS CHECK
    # =========================

    odds_available = any([
        safe_odds(row.get("home_odds")),
        safe_odds(row.get("over25_odds")),
        safe_odds(row.get("btts_yes_odds"))
    ])

    if not odds_available:
        stats['skipped_no_odds'] += 1
        return None
    # =========================
    # TEAM FORM (SAFE + VENUE SPLIT)
    # =========================
    # Usamos forma LOCAL del equipo de casa y forma VISITANTE del equipo
    # visitante. Si hay pocos partidos de venue, get_team_form() hace
    # fallback automático a forma combinada.

    home_form = get_safe_form(home, venue="home")
    away_form = get_safe_form(away, venue="away")

    # 🔥 FALLBACK DETECTION
    home_fallback = home_form.get("is_fallback", False)
    away_fallback = away_form.get("is_fallback", False)

    # CAMBIO B: Skip partido si cualquier equipo es fallback (sin historial real)
    if home_fallback or away_fallback:
        stats['fallback_used'] += 1
        log.warning(f"⚠️  Skip fallback: {home} vs {away} — datos insuficientes")
        stats['skipped_no_odds'] += 1
        return None
    # Con menos de MIN_FORM_MATCHES partidos en la base el modelo no tiene
    # opinión confiable (21-oct-26: Shakhtar y LASK en la Champions, con 2
    # partidos porque sus ligas no se cargan: el modelo daba 46/22/32 al Inter
    # contra 77/14/9 de Pinnacle). Desde el 24-oct (el dueño: "aunque tenga
    # poca historia quiero ver el pick") se calcula igual, marcado: solo pick
    # informativo, sin apuestas ni aprendizaje (_evaluate_match).
    low_history = None
    if min(home_form["matches"], away_form["matches"]) < MIN_FORM_MATCHES:
        stats['thin_history'] += 1
        low_history = (f"{home} con {home_form['matches']} y {away} con {away_form['matches']} partidos "
                       f"en la base (mínimo {MIN_FORM_MATCHES})")
        # print y no WARNING (2-nov-26): es lo esperado en las copas con
        # equipos de ligas que no se cargan, y ya queda en el pick (low_history)
        # y en "Historia corta" del resumen. Como WARNING llenaba "Avisos de la
        # corrida" con 5 líneas iguales en cada morning y evening.
        print(f"   ℹ️  Historia corta: {home} ({home_form['matches']}) vs "
              f"{away} ({away_form['matches']}) — menos de {MIN_FORM_MATCHES} partidos: solo pick informativo")
    # 🔥 CONFIDENCE
    min_matches = min(home_form["matches"], away_form["matches"])
    confidence  = min(1.0, min_matches / 10)

    # =========================
    # TEAM STRENGTH
    # =========================

    # Factores calibrados por liga (calculados de 58k+ partidos reales)
    HOME_ADVANTAGE, TEMPO = get_lambda_multipliers(
        _row_league_of(row)
    )
    XG_WEIGHT  = 0.40   # 40% xG proxy, 60% goals-based form

    home_attack  = home_form.get("attack_rating", 1.0)
    home_defense = home_form.get("defense_rating", 1.0)
    away_attack  = away_form.get("attack_rating", 1.0)
    away_defense = away_form.get("defense_rating", 1.0)

    # =========================
    # xG PROXY BLEND
    # =========================
    # Reemplaza hasta 40% del ataque/defensa basado en goals
    # con estimaciones xG más estables (menos varianza)

    # xG REAL (Understat, semanal) tiene prioridad sobre el proxy de
    # tiros — mismo contrato (xg_for/xg_against por partido).
    home_xg = _credible_xg(get_real_xg(home)) or _credible_xg(get_team_xg(home))
    away_xg = _credible_xg(get_real_xg(away)) or _credible_xg(get_team_xg(away))
    # Understat o, desde el 6-nov-26, su respaldo FotMob (soccerdata_feed)
    _xg_source = xg_source_label(home_xg, away_xg)
    # cobertura del xG real en las 5 grandes y del xG/córners/tiros en las
    # ligas que traen tiros (output_checks.feature_coverage)
    _league = _row_league_of(row)
    if _league in BIG5_LEAGUES:
        stats['big5'] += 1
        stats['xg_real_big5'] += _xg_source != "proxy"
    _shot_leagues = leagues_with_shots()
    if _shot_leagues is not None and _league in _shot_leagues:
        stats['with_shots'] += 1

    if home_xg:
        home_attack  = home_attack  * (1 - XG_WEIGHT) + home_xg["xg_for"]     * XG_WEIGHT
        home_defense = home_defense * (1 - XG_WEIGHT) + home_xg["xg_against"] * XG_WEIGHT
        stats['xg_used'] += 1

    if away_xg:
        away_attack  = away_attack  * (1 - XG_WEIGHT) + away_xg["xg_for"]     * XG_WEIGHT
        away_defense = away_defense * (1 - XG_WEIGHT) + away_xg["xg_against"] * XG_WEIGHT

    # =========================
    # PENALIZACIÓN POR POCO DATA
    # =========================

    # =========================
    # FILTRO: AMBOS EQUIPOS FALLBACK
    # =========================
    # Si ambos equipos usan valores de fallback (sin historial en DB),
    # el modelo no tiene información real → los edges son falsos.
    # Caso típico: selecciones nacionales (solo tenemos datos de clubes).
    # Con ambos fallback → skip del partido para evitar apuestas incorrectas.

    # Nota: el skip por fallback ya ocurrió arriba — este bloque ya no aplica

    if min_matches < 3:
        home_attack *= 0.9
        away_attack *= 0.9

    # =========================
    # FIXTURE CONGESTION
    # =========================
    # Detecta fatiga por acumulación de partidos recientes.
    # Un equipo con 3 días de descanso rinde ~8% menos en ataque.
    # Usa fechas históricas de la DB → 0 créditos API.

    home_cong = get_fixture_congestion(home, date)
    away_cong = get_fixture_congestion(away, date)

    home_attack  *= home_cong["attack_multiplier"]
    home_defense *= home_cong["defense_multiplier"]
    away_attack  *= away_cong["attack_multiplier"]
    away_defense *= away_cong["defense_multiplier"]

    if home_cong["is_fatigued"] or away_cong["is_fatigued"]:
        stats['fatigued_teams'] += 1
        fatigued_info = []
        if home_cong["is_fatigued"]:
            fatigued_info.append(f"{home}({home_cong['days_rest']}d)")
        if away_cong["is_fatigued"]:
            fatigued_info.append(f"{away}({away_cong['days_rest']}d)")
        print(f"  Fatiga: {' vs '.join(fatigued_info)}")

    # =========================
    # FACTOR DE MOTIVACIÓN
    # =========================
    # Ajusta ataque/defensa según situación en la tabla:
    # campeon asegurado / descendido → menos motivado
    # peleando descenso / título / Europa → más motivado

    league_key = _row_league_of(row)
    home_motiv = get_motivation_factor(home, league_key)
    away_motiv = get_motivation_factor(away, league_key)

    # I2 (ronda 14): defense_rating va en GOLES CONCEDIDOS — un equipo
    # motivado marca más Y CONCEDE MENOS. El multiplicador aplicado en la
    # misma dirección a attack y defense enrutaba ~80% del efecto a
    # goles totales y solo ~20% a la probabilidad de victoria.
    if home_motiv != 0.0:
        home_attack  *= (1 + home_motiv)
        home_defense /= (1 + home_motiv)
        label = "MOTIVADO" if home_motiv > 0 else "sin motivacion"
        print(f"  Motivacion {home}: {home_motiv:+.0%} ({label})")

    if away_motiv != 0.0:
        away_attack  *= (1 + away_motiv)
        away_defense /= (1 + away_motiv)
        label = "MOTIVADO" if away_motiv > 0 else "sin motivacion"
        print(f"  Motivacion {away}: {away_motiv:+.0%} ({label})")

    return SimpleNamespace(
        home=home, away=away, date=date, league_key=league_key,
        home_form=home_form, away_form=away_form,
        home_attack=home_attack, home_defense=home_defense,
        away_attack=away_attack, away_defense=away_defense,
        HOME_ADVANTAGE=HOME_ADVANTAGE, TEMPO=TEMPO,
        confidence=confidence, home_xg=home_xg, away_xg=away_xg, xg_source=_xg_source,
        home_cong=home_cong, away_cong=away_cong,
        home_motiv=home_motiv, away_motiv=away_motiv,
        low_history=low_history,
    )


def _stage_lambdas(row, T, ctx, stats):
    """Etapa 2 — goles esperados (λ): reparto por liga, córners/tiros/tarjetas, clima, DC-MLE, tope."""
    home = T.home
    away = T.away
    home_form = T.home_form
    away_form = T.away_form
    home_attack = T.home_attack
    home_defense = T.home_defense
    away_attack = T.away_attack
    away_defense = T.away_defense
    HOME_ADVANTAGE = T.HOME_ADVANTAGE
    TEMPO = T.TEMPO
    mle_fresh = ctx.mle_fresh

    # =========================
    # LAMBDAS BASE
    # =========================
    # (ELO blend eliminado 09-sep-26: promediaba una escala de goles
    # (~0.75-2.5) con un ratio adimensional elo/1500 (~0.9-1.2) — no
    # aportaba señal real, solo comprimía los ataques hacia la media.
    # El ELO sí sigue usándose como señal independiente del ensemble.)

    # ── FIX REPARTO (ronda 4, D4) ──
    # La corrección dimensional (baada73) normalizó attack×defense pero
    # dejó HOME_ADVANTAGE como multiplicador de solo λ_home. Producción
    # post-fix: λ_total 4.05 vs 2.7-3.0 real (Q-B ronda 4) — el cap 2.5
    # absorbía el exceso. La parametrización correcta reparte 2.5·tempo
    # entre local y visitante según home_advantage (ver compute_lambdas).
    lambda_home, lambda_away = compute_lambdas(
        home_attack, home_defense, away_attack, away_defense,
        HOME_ADVANTAGE, TEMPO,
    )

    # Sin mezcla de entre ellos (7-dic-26, el dueño aprobó quitarla). Antes: 15% de los goles de los últimos 8
    # duelos sobre los lambdas. En 133 mil partidos (2012-26) empeoraba el 1X2 en las dos épocas (+0.33% de
    # pérdida logarítmica; goles +0.10%) y ninguna de 992 combinaciones de entre ellos le ganó al mercado. En
    # los 30 partidos de las 72 h siguientes cambiaba 2 picks para seguir y ningún 🎯. Lo de entre ellos queda
    # como información (dashboard y Telegram, src/features/pair_history.py) y se vigila cada semana
    # (src/models/h2h_watch.py).

    # =========================
    # CORNERS MODEL
    # =========================
    # Predice tiros de esquina usando Poisson simple.
    # Ajusta la confianza en 1x2 si hay dominancia clara de córners.
    # No consume créditos API — usa datos históricos de la DB.

    corners_prediction = None
    corners_confidence_delta = 0.0

    home_corners_stats = get_team_corners(home)
    away_corners_stats = get_team_corners(away)

    if home_corners_stats and away_corners_stats:
        corners_prediction = predict_corners(
            home_attack    = home_corners_stats["attack_rating"],
            home_defense   = home_corners_stats["defense_rating"],
            away_attack    = away_corners_stats["attack_rating"],
            away_defense   = away_corners_stats["defense_rating"],
        )
        corners_confidence_delta = corners_to_confidence_signal(corners_prediction)
        stats['corners_used'] += 1

    # =========================
    # SHOTS MODEL
    # =========================
    # Predice tiros al arco. Alta presión de tiros → partido más abierto.
    # Se usa para calibrar la confianza en over/under goles.

    shots_prediction = None
    shots_confidence_delta = 0.0

    home_shots_stats = get_team_shots(home)
    away_shots_stats = get_team_shots(away)

    if home_shots_stats and away_shots_stats:
        shots_prediction = predict_shots(
            home_attack    = home_shots_stats["attack_rating"],
            home_defense   = home_shots_stats["defense_rating"],
            away_attack    = away_shots_stats["attack_rating"],
            away_defense   = away_shots_stats["defense_rating"],
            expected_goals_total = lambda_home + lambda_away,
        )
        shots_confidence_delta = shots_to_confidence_signal(shots_prediction)
        stats['shots_used'] += 1

    # =========================
    # CARDS MODEL
    # =========================
    # Predice tarjetas totales usando Poisson.
    # Requiere home_yellow/away_yellow en la tabla matches.
    # Sin datos suficientes → silenciosamente se omite.

    cards_prediction = None

    home_cards_stats = get_team_cards(home)
    away_cards_stats = get_team_cards(away)

    if home_cards_stats and away_cards_stats:
        cards_prediction = predict_cards(
            home_attack    = home_cards_stats["attack_rating"],
            home_defense   = home_cards_stats["defense_rating"],
            away_attack    = away_cards_stats["attack_rating"],
            away_defense   = away_cards_stats["defense_rating"],
        )

    # ─── Info por partido (corners + shots) ──────────────────────────
    if corners_prediction or shots_prediction:
        parts = []
        if corners_prediction:
            c = corners_prediction
            parts.append(
                f"Corners exp: {c['lambda_home']:.1f}H / {c['lambda_away']:.1f}A"
                f"  (over9.5={c['over95']:.0%})"
            )
        if shots_prediction:
            s = shots_prediction
            parts.append(
                f"SOT exp: {s['lambda_home']:.1f}H / {s['lambda_away']:.1f}A"
                f"  (over5.5={s['over55']:.0%})"
            )
        print(f"  >> {home} vs {away}: {' | '.join(parts)}")

    # =========================
    # WEATHER IMPACT
    # =========================
    # Ajusta ambos lambdas según clima en el estadio local.
    # Lluvia/viento/nieve reducen la tasa de goles.
    # 0 créditos extra (OpenWeatherMap gratis 1,000 calls/día).
    # Requiere WEATHER_API_KEY en .env — sin clave, no hay ajuste.
    # APAGADO en producción (13-oct-26): la clave nunca se cargó en GitHub,
    # así que jamás ajustó un partido; y consulta el clima ACTUAL, no el de
    # la hora del partido. Con el modelo pesando ~5% frente al mercado, no
    # vale la pena rehacerlo; queda documentado en vez de aparentar que corre.

    weather_mult = get_weather_multiplier(home)
    if weather_mult < 1.0:
        lambda_home *= weather_mult
        lambda_away *= weather_mult
        stats['weather_adjusted'] += 1

    # =========================
    # BLEND DC-MLE (si disponible)
    # =========================
    # Los parámetros MLE ajustan lambdas por calidad del rival.
    # Blend: 40% MLE + 60% forma actual → transición suave.
    # Si algún equipo no está en los parámetros MLE → 100% forma actual.

    _mle_w = 0.0   # peso DC-MLE efectivo usado (para el decision log)
    _w_from_form = False   # peso sacado de la ventana de la forma (sin conteo)
    # Tope a la forma ANTES de mezclar (21-oct-26): goles crudos contra
    # rivales débiles (un ascendido que goleaba en segunda) daban λ de 5-6 y,
    # aun con 75% de Dixon-Coles, el final chocaba con el tope de 3.5.
    lambda_home = min(lambda_home, LAMBDA_CAP)
    lambda_away = min(lambda_away, LAMBDA_CAP)
    if mle_fresh:
        # Detectar venue neutral por liga — fundamental para Mundial,
        # Euro, Copa América y otros torneos en sede única.
        _league_for_neutral = _row_league_of(row)
        _is_neutral_match   = _league_for_neutral in NEUTRAL_VENUE_LEAGUES
        mle_result = get_dc_lambdas(home, away, is_neutral=_is_neutral_match)
        if mle_result is not None:
            mle_lh, mle_la = mle_result
            # Peso adaptativo por volumen de datos del equipo: el MLE es
            # más fiable que la forma simple cuando ambos equipos tienen
            # historia suficiente; con poca data, mandar la forma actual.
            counts = getattr(ctx, "hist_counts", None)
            if counts:
                _min_hist = min(counts.get(home.lower(), 0), counts.get(away.lower(), 0))
            else:   # sin conteo (base caída o arnés de pruebas): lo que diga la forma
                _min_hist = min(int(home_form.get("matches", 0)), int(away_form.get("matches", 0)))
                _w_from_form = True
            _mle_w = dc_weight_for(_min_hist)
            lambda_home = lambda_home * (1 - _mle_w) + mle_lh * _mle_w
            lambda_away = lambda_away * (1 - _mle_w) + mle_la * _mle_w

    # =========================
    # CAP GOALS
    # =========================
    # Guardia de cola, no calibración: con la parametrización de reparto
    # los λ legítimos casi nunca superan 3.5 (simulado ~1%); el cap viejo
    # de 2.5 existió para tapar el error dimensional y recortaba ~10% de
    # favoritos reales (ronda 4, D8).

    lambda_home = min(lambda_home, LAMBDA_CAP)
    lambda_away = min(lambda_away, LAMBDA_CAP)

    # El total, cerca de lo que se mete en su liga (goal_level_factor)
    goal_level = goal_level_factor(lambda_home, lambda_away,
                                   (getattr(ctx, "league_goals", None) or {}).get(_row_league_of(row)))
    if goal_level is not None:
        lambda_home = min(lambda_home * goal_level, LAMBDA_CAP)
        lambda_away = min(lambda_away * goal_level, LAMBDA_CAP)
        stats['goal_level'] += 1

    # Partido entre ligas distintas (22-oct-26): la fuerza de cada equipo es
    # la de SU liga (un gol en Noruega vale lo mismo que en la Premier). Los
    # goles esperados se reparten por la diferencia de fuerza de las dos
    # ligas según ClubElo, amortiguada (GAMMA); el total casi no cambia.
    # Medido en 1,234 partidos de copas (src/features/clubelo.py).
    league_gap = None
    _cel = getattr(ctx, "clubelo", None) or {}
    if _cel and home in _cel and away in _cel:
        from src.features.clubelo import cross_league, league_factor
        if cross_league(_row_league_of(row)):
            _f = league_factor(_cel[home], _cel[away])
            lambda_home = min(lambda_home * _f, LAMBDA_CAP)
            lambda_away = min(lambda_away / _f, LAMBDA_CAP)
            league_gap = (_cel[home], _cel[away], _f)
            stats['clubelo'] += 1

    # Sin Dixon-Coles confiable no hay opinión del modelo (21-oct-26): con
    # 25% o nada de Dixon-Coles manda la forma cruda (sin rival ni liga) y el
    # modelo quedaba a más de 20 pts de Pinnacle (K-League, Beveren, Suecia).
    # Prueba fuera de muestra: la forma sola es la peor mezcla (log-loss 1.137
    # contra 0.996 con 75% de Dixon-Coles). Si los parámetros están viejos
    # (el weekly falló) se sigue como antes: lo avisa el arranque del pipeline.
    # Tampoco se salta si el peso salió de la ventana de la forma (8 partidos
    # como máximo → 25% siempre): sin el conteo real se saltaría el día entero.
    dc_ok = (not mle_fresh) or _w_from_form or _mle_w >= MIN_DC_WEIGHT

    return SimpleNamespace(
        lambda_home=lambda_home, lambda_away=lambda_away,
        weather_mult=weather_mult, mle_w=_mle_w, dc_ok=dc_ok, league_gap=league_gap,
        goal_level=goal_level,
        corners_prediction=corners_prediction,
        corners_confidence_delta=corners_confidence_delta,
        shots_prediction=shots_prediction,
        shots_confidence_delta=shots_confidence_delta,
        cards_prediction=cards_prediction,
    )


def _stage_model_probabilities(row, T, L, ctx, stats):
    """Etapa 3 — probabilidades del modelo por mercado (DC, ensemble, Monte Carlo, Poisson, 1T/2T, córners, tarjetas, DC, AH, DNB) y cuotas del partido."""
    home = T.home
    away = T.away
    home_attack = T.home_attack
    home_defense = T.home_defense
    away_attack = T.away_attack
    away_defense = T.away_defense
    HOME_ADVANTAGE = T.HOME_ADVANTAGE
    TEMPO = T.TEMPO
    confidence = T.confidence
    lambda_home = L.lambda_home
    lambda_away = L.lambda_away
    corners_prediction = L.corners_prediction
    corners_confidence_delta = L.corners_confidence_delta
    shots_prediction = L.shots_prediction
    shots_confidence_delta = L.shots_confidence_delta
    cards_prediction = L.cards_prediction
    elo = ctx.elo
    DC_RHO_SCORE = ctx.DC_RHO_SCORE

    # =========================
    # ASIAN HANDICAP + DNB
    # =========================
    # Calcula probabilidades AH usando la distribución Poisson bivariada.
    # AH elimina el empate → mercado de 2 resultados → más fácil hallar edge.
    # DNB: derivado de h2h odds existentes (sin API extra).

    _ah_line = None
    _ah_home_odds = None
    _ah_away_odds = None
    _raw_ah_line = row.get("ah_line")
    if _raw_ah_line is not None and not pd.isna(_raw_ah_line):
        _ah_line = float(_raw_ah_line)
        _ah_home_odds = safe_odds(row.get("ah_home_odds"))
        _ah_away_odds = safe_odds(row.get("ah_away_odds"))

    # AH model probs (solo si tenemos línea y odds del mercado)
    _p_ah_home = _p_ah_away = None
    if _ah_line is not None and (_ah_home_odds or _ah_away_odds):
        _p_ah_home, _p_ah_away = prob_ah(lambda_home, lambda_away, _ah_line, rho=DC_RHO_SCORE)

    # DNB probs (siempre disponible desde Poisson)
    _dnb = get_dnb_probs(lambda_home, lambda_away, rho=DC_RHO_SCORE)

    # DNB odds: preferir las de API (draw_no_bet), fallback a derivadas de h2h
    _dnb_home_api = safe_odds(row.get("dnb_home_odds"))
    _dnb_away_api = safe_odds(row.get("dnb_away_odds"))

    _dnb_home_odds = _dnb_away_odds = None
    if _dnb_home_api and _dnb_away_api:
        _dnb_home_odds = _dnb_home_api
        _dnb_away_odds = _dnb_away_api
    else:
        # Fallback: derivar de h2h odds
        _h_odds = safe_odds(row.home_odds)
        _a_odds = safe_odds(row.away_odds)
        if _h_odds and _a_odds:
            _imp_h = 1.0 / _h_odds
            _imp_a = 1.0 / _a_odds
            _imp_sum = _imp_h + _imp_a
            if _imp_sum > 0:
                _dnb_home_odds = round(_imp_sum / _imp_h, 3)
                _dnb_away_odds = round(_imp_sum / _imp_a, 3)

    # ── Double Chance odds de API ────────────────────────────────────
    _dc_1x_odds = safe_odds(row.get("dc_1x_odds"))
    _dc_x2_odds = safe_odds(row.get("dc_x2_odds"))
    _dc_12_odds = safe_odds(row.get("dc_12_odds"))

    # ── Half-time odds de API ─────────────────────────────────────────
    _h1_home_odds = safe_odds(row.get("h1_home_odds"))
    _h1_draw_odds = safe_odds(row.get("h1_draw_odds"))
    _h1_away_odds = safe_odds(row.get("h1_away_odds"))
    _h2_home_odds = safe_odds(row.get("h2_home_odds"))
    _h2_draw_odds = safe_odds(row.get("h2_draw_odds"))
    _h2_away_odds = safe_odds(row.get("h2_away_odds"))

    # ── Corners / Cards odds de API ───────────────────────────────────
    _corners_over_api  = safe_odds(row.get("corners_over_odds") )
    _corners_under_api = safe_odds(row.get("corners_under_odds"))
    # NOTA: en pandas un NULL llega como NaN, no None. Normalizar a None
    # aquí evita que int(NaN) reviente el pipeline en el cálculo de la
    # cola de Poisson (fix del crash del morning 10-sep-26).
    _raw_cl = row.get("corners_line")
    _corners_line_api = None if (_raw_cl is None or (isinstance(_raw_cl, float) and pd.isna(_raw_cl))) else _raw_cl
    _cards_over_api    = safe_odds(row.get("cards_over_odds")  )
    _cards_under_api   = safe_odds(row.get("cards_under_odds") )
    _raw_cl_c = row.get("cards_line")
    _cards_line_api = None if (_raw_cl_c is None or (isinstance(_raw_cl_c, float) and pd.isna(_raw_cl_c))) else _raw_cl_c

    # =========================
    # 1X2 — DIXON-COLES
    # =========================

    dc_home, dc_draw, dc_away = match_outcomes(lambda_home, lambda_away, rho=DC_RHO_SCORE)

    # Normalizar Dixon-Coles
    dc_total = dc_home + dc_draw + dc_away
    dc_home /= dc_total
    dc_draw /= dc_total
    dc_away /= dc_total

    # =========================
    # ENSEMBLE (3 señales)
    # =========================
    # Combina Dixon-Coles + ELO puro + Form puro con pesos adaptativos.
    # agreement alto → más confianza en el modelo.

    # Entre ligas distintas (22-oct-26): el Elo propio y la forma solo
    # comparan dentro de cada liga. Llevan la misma diferencia de ligas que
    # los goles esperados: la forma con el mismo reparto (λ local × f,
    # λ visita / f) y el Elo con GAMMA de la diferencia de fuerza.
    _lg = getattr(L, "league_gap", None)
    _s = (_lg[2] ** 0.5) if _lg else 1.0
    _elo_shift = 0.0
    if _lg:
        from src.features.clubelo import GAMMA
        _elo_shift = GAMMA * (_lg[0] - _lg[1])
    ensemble = ensemble_predict(
        dc_probs        = (dc_home, dc_draw, dc_away),
        elo_home        = elo.get(home, 1500) + _elo_shift,
        elo_away        = elo.get(away, 1500),
        home_attack     = home_attack * _s,
        home_defense    = home_defense / _s,
        away_attack     = away_attack / _s,
        away_defense    = away_defense * _s,
        home_advantage  = HOME_ADVANTAGE,
        tempo           = TEMPO,
        rho             = DC_RHO_SCORE,
    )

    home_win = clamp_prob(ensemble["home_win"])
    draw     = clamp_prob(ensemble["draw"])
    away_win = clamp_prob(ensemble["away_win"])

    # =========================
    # MONTE CARLO (4ª señal)
    # =========================
    # Simula 50,000 partidos con ruido en lambda (15% CV).
    # Si MC coincide con ensemble → confianza alta.
    # Si MC diverge → partido incierto → penalizar confianza.
    # Blend MC: 15% MC + 85% ensemble (señal de corrección suave).

    mc = simulate_match(lambda_home, lambda_away)

    mc_agreement = mc_confidence_vs_analytical(
        mc,
        {"home_win": home_win, "draw": draw, "away_win": away_win}
    )

    # Blend suave MC → reduce extremos del ensemble
    MC_WEIGHT = 0.15
    home_win = clamp_prob(home_win * (1 - MC_WEIGHT) + mc["home_win"] * MC_WEIGHT)
    draw     = clamp_prob(draw     * (1 - MC_WEIGHT) + mc["draw"]     * MC_WEIGHT)
    away_win = clamp_prob(away_win * (1 - MC_WEIGHT) + mc["away_win"] * MC_WEIGHT)

    # Ajuste de confianza según acuerdo MC ↔ ensemble
    # mc_agreement < 0.85 → el partido es genuinamente incierto
    if mc_agreement < 0.80:
        confidence *= 0.88
        stats['mc_diverged'] += 1
    elif mc_agreement > 0.95:
        confidence = min(1.0, confidence * 1.03)   # ligero boost

    # Ajustar confianza según acuerdo entre señales (ensemble)
    confidence = min(1.0, max(0.0,
        confidence + ensemble["confidence_boost"]
    ))

    # Ajuste adicional por dominancia de córners y tiros
    # Ambas señales apuntan en la misma dirección → más confianza
    corner_shot_delta = corners_confidence_delta + shots_confidence_delta
    confidence = min(1.0, max(0.0, confidence + corner_shot_delta))

    # =========================
    # POISSON
    # =========================

    # MEJORA #3: pasar rho para usar Dixon-Coles tau-correction.
    # Mejora calibración de BTTS (-30pp de bias en sample 90d).
    # J3 (ronda 15): mismo rho que la matriz de marcadores (DC_RHO_SCORE).
    # Antes: matriz → -0.13 si no había fit, BTTS → Poisson cruda —
    # fallbacks distintos para el mismo tau (1.11pp de divergencia si el
    # refit entregaba rho bajo). La nota r10 sobre "Poisson cruda" queda
    # superada: r11 midió rho estable en el prior (-0.09±0.01) — el
    # escenario de corner solution está muerto empíricamente.
    poisson_probs = totals_and_btts(lambda_home, lambda_away,
                                    rho=DC_RHO_SCORE)

    # =========================
    # HALF-TIME PREDICTIONS (h2h_h1 / h2h_h2)
    # =========================
    # Modelamos primer tiempo con λ/2 (misma forma, mitad de goles esperados)
    # y segundo tiempo con λ * 0.55 (ligeramente más goles en el 2T que en el 1T)
    # Solo generamos probs si la API nos dio odds para esos mercados.

    # Modelamos cada tiempo con SU fracción medida de goles (44% / 56%,
    # HT_FIRST_HALF_FRACTION) para que 1T + 2T sumen el partido completo.
    # Antes: λ/2 + λ·0.55 = 105% de los goles del partido (D9, ronda 4).

    lh_h1 = min(lambda_home * HT_FIRST_HALF_FRACTION, 2.0)
    la_h1 = min(lambda_away * HT_FIRST_HALF_FRACTION, 2.0)
    lh_h2 = min(lambda_home * (1 - HT_FIRST_HALF_FRACTION), 2.0)
    la_h2 = min(lambda_away * (1 - HT_FIRST_HALF_FRACTION), 2.0)

    # IMPORTANTE: inicializar model_probs ANTES de que h1/h2 le asigne keys.
    # Si NO se inicializa aquí y un partido tiene _h1_*_odds o _h2_*_odds
    # (viene del enrichment per-event), el `if` de abajo dispara
    # UnboundLocalError porque `model_probs = {...}` está más adelante.
    # Más adelante usamos .update(...) en vez de `=` para no perder estas keys.
    model_probs: dict = {}

    if _h1_home_odds or _h1_draw_odds or _h1_away_odds:
        h1h, h1d, h1a = match_outcomes(lh_h1, la_h1, rho=DC_RHO_SCORE)
        h1_total = h1h + h1d + h1a
        model_probs["h1_home"] = clamp_prob(h1h / h1_total)
        model_probs["h1_draw"] = clamp_prob(h1d / h1_total)
        model_probs["h1_away"] = clamp_prob(h1a / h1_total)

    if _h2_home_odds or _h2_draw_odds or _h2_away_odds:
        # (antes h2h/h2d/h2a: pisaba la variable h2h de los datos H2H y el
        # decision_log registraba h2h_used=True en todo partido con cuotas 2T)
        h2p_home, h2p_draw, h2p_away = match_outcomes(lh_h2, la_h2, rho=DC_RHO_SCORE)
        h2_total = h2p_home + h2p_draw + h2p_away
        model_probs["h2_home"] = clamp_prob(h2p_home / h2_total)
        model_probs["h2_draw"] = clamp_prob(h2p_draw / h2_total)
        model_probs["h2_away"] = clamp_prob(h2p_away / h2_total)

    # =========================
    # OVER/UNDER POR LIGA
    # =========================
    # Calibra over25 con la tasa histórica real de la liga.
    # Eredivisie (62%) ≠ Ligue 1 (48%) ≠ Argentina (38%).
    # Blend: 80% Poisson + 20% tasa histórica de liga. 22-dic-26: solo si los
    # goles no se acercaron ya a lo reciente de la liga (goal_level_factor):
    # serían dos correcciones de lo mismo, y la tasa fija es vieja (baja el
    # más de 2.5 un punto de más contra las casas).

    league_key    = row.get("sport_key", "")
    league_over25 = get_over25_rate(league_key)

    if getattr(L, "goal_level", None) is None:
        poisson_probs["over25"] = (
            poisson_probs["over25"]  * (1 - OVER25_SHRINK)
            + league_over25          * OVER25_SHRINK
        )
    # J1 (ronda 15): shrink de BTTS a la tasa real de la liga —
    # simétrico al de over25. La independencia de Poisson sesga el BTTS
    # por liga (mide Q-BA: de −0.6pp en EPL a +6.7pp en Argentina, según
    # tempo) y el ancla al 65% protege el dinero pero no la medición del
    # shadow. Bandera btts_shrink en decision_log (R13).
    league_btts = get_btts_rate(league_key)
    poisson_probs["btts_yes"] = (
        poisson_probs["btts_yes"] * (1 - BTTS_SHRINK)
        + league_btts * BTTS_SHRINK
    )
    # 🔥 sanity caps — ANTES de derivar under25/btts_no para que sumen 1.
    # over25 en 0.80: Poisson legítimo con λ_total≈4.0 da 0.76 (Bundesliga
    # top vs colero); 0.75 recortaba ~13% de la masa válida (ronda 4, D8).
    # btts se queda en 0.75: BTTS>0.75 exige ambos λ≥2.5, cola genuina.
    poisson_probs["over25"]   = min(poisson_probs["over25"],   0.80)
    poisson_probs["btts_yes"] = min(poisson_probs["btts_yes"], 0.75)
    poisson_probs["btts_no"]  = 1.0 - poisson_probs["btts_yes"]
    poisson_probs["under25"]  = 1.0 - poisson_probs["over25"]

    totals_probs = totals_extended(lambda_home, lambda_away)

    # .update() (no `=`) — preserva las keys h1_*/h2_* asignadas arriba.
    # Antes del fix esto era `model_probs = {...}` que sobreescribía el dict
    # y borraba silenciosamente cualquier predicción de half-time.
    model_probs.update({
        "home_win": home_win,
        "draw": draw,
        "away_win": away_win,
        "over25": clamp_prob(poisson_probs["over25"]),
        "under25": clamp_prob(poisson_probs["under25"]),
        "btts": clamp_prob(poisson_probs["btts_yes"]),
        "btts_no": clamp_prob(poisson_probs["btts_no"])
    })

    model_probs.update(totals_probs)

    # =========================
    # CORNERS COMO MERCADO
    # =========================

    # Gate de cobertura: si la liga no tiene >= 50% de partidos con
    # córners/tarjetas en los últimos 30 días, NO generamos bets para
    # ese mercado — quedarían 'unresolved' indefinidamente y ensuciarían
    # la calibración + el bankroll en paper.
    _league_for_gate = row.get("sport_key", "")

    if corners_prediction and _has_coverage(_league_for_gate, "corners"):
        # Usar la línea de la API si está disponible, fallback 9.5.
        # La probabilidad debe calcularse en la línea REAL de la API:
        # over95/under95 solo valen para 9.5; para otra línea usamos la
        # cola de Poisson con lambda_total del modelo.
        cl = float(_corners_line_api) if _corners_line_api is not None else 9.5
        over_key  = f"corners_over_{cl}"
        under_key = f"corners_under_{cl}"
        if abs(cl - 9.5) < 1e-9:
            p_over = corners_prediction["over95"]
        else:
            _k = int(cl)
            p_over = float(1 - _poisson.cdf(_k, corners_prediction["lambda_total"]))
        model_probs[over_key]  = clamp_prob(p_over)
        model_probs[under_key] = clamp_prob(1.0 - p_over)

    if cards_prediction and _has_coverage(_league_for_gate, "cards"):
        cl_c = float(_cards_line_api) if _cards_line_api is not None else 4.5
        if abs(cl_c - 4.5) < 1e-9:
            p_over_c = cards_prediction["over45"]
        else:
            _kc = int(cl_c)
            p_over_c = float(1 - _poisson.cdf(_kc, cards_prediction["lambda_total"]))
        model_probs[f"cards_over_{cl_c}"]  = clamp_prob(p_over_c)
        model_probs[f"cards_under_{cl_c}"] = clamp_prob(1.0 - p_over_c)

    # =========================
    # OVER 1.5 / OVER 3.5 GOLES
    # =========================

    # =========================
    # TOTAL TIROS AL ARCO
    # =========================
    if shots_prediction:
        model_probs["shots_over_5.5"]  = clamp_prob(shots_prediction["over55"])
        model_probs["shots_under_5.5"] = clamp_prob(shots_prediction["under55"])

    # =========================
    # DOBLE OPORTUNIDAD (1X / X2 / 12)
    # =========================
    # Probabilidades derivadas de 1x2. Odds derivadas de cuotas 1x2 existentes.
    model_probs["dc_1x"] = clamp_prob(home_win + draw)
    model_probs["dc_x2"] = clamp_prob(draw + away_win)
    model_probs["dc_12"] = clamp_prob(home_win + away_win)

    # Hándicap y empate anula del MISMO reparto que el 1X2 final (21-oct-26):
    # salían de la Poisson de los goles esperados y el 1X2 del ensemble; en
    # 14 de 88 partidos "empate anula" no cuadraba con el 1X2 por más de 5 pts.
    _cm = consistent_score_matrix(lambda_home, lambda_away, (home_win, draw, away_win), rho=DC_RHO_SCORE)
    if _p_ah_home is not None:
        _p_ah_home, _p_ah_away = prob_ah_from_matrix(_cm, _ah_line)
    _dnb = {"dnb_home": home_win / (home_win + away_win), "dnb_away": away_win / (home_win + away_win)}

    # Agregar AH y DNB (clave con línea embebida para resolución automática)
    if _p_ah_home is not None:
        _ah_key_home = f"ah_home_{_ah_line:+.2f}"   # ej: "ah_home_-1.5"
        _ah_key_away = f"ah_away_{_ah_line:+.2f}"   # ej: "ah_away_-1.5"
        model_probs[_ah_key_home] = clamp_prob(_p_ah_home)
        model_probs[_ah_key_away] = clamp_prob(_p_ah_away)

    model_probs["dnb_home"] = clamp_prob(_dnb["dnb_home"])
    model_probs["dnb_away"] = clamp_prob(_dnb["dnb_away"])

    M = SimpleNamespace(
        model_probs=model_probs, home_win=home_win, draw=draw, away_win=away_win,
        mc_agreement=mc_agreement, confidence=confidence, p_ah_home=_p_ah_home,
    )
    Q = SimpleNamespace(_ah_line=_ah_line, _ah_home_odds=_ah_home_odds, _ah_away_odds=_ah_away_odds, _dnb_home_odds=_dnb_home_odds, _dnb_away_odds=_dnb_away_odds, _dc_1x_odds=_dc_1x_odds, _dc_x2_odds=_dc_x2_odds, _dc_12_odds=_dc_12_odds, _h1_home_odds=_h1_home_odds, _h1_draw_odds=_h1_draw_odds, _h1_away_odds=_h1_away_odds, _h2_home_odds=_h2_home_odds, _h2_draw_odds=_h2_draw_odds, _h2_away_odds=_h2_away_odds, _corners_over_api=_corners_over_api, _corners_under_api=_corners_under_api, _corners_line_api=_corners_line_api, _cards_over_api=_cards_over_api, _cards_under_api=_cards_under_api, _cards_line_api=_cards_line_api)
    return M, Q


def _stage_side_bias(row, T, M, ctx, records, L=None, low_history=None):
    """Etapa 3b — registra el 1X2 CRUDO del modelo contra Pinnacle (de ahí
    aprende side_bias) y descuenta el sesgo ya aprendido de su región del 1X2
    y sus derivados, de más de 2.5 y de ambos anotan, antes del ancla
    (src/models/side_bias.py)."""
    from src.models.side_bias import bias_for, debias, market_goal_refs, record
    league = _row_league_of(row)
    rec = record(f"{T.home} vs {T.away}", T.date, league,
                 M.model_probs, pinnacle_probs(row),
                 lambdas=(L.lambda_home, L.lambda_away) if L is not None else None,
                 league_factor=L.league_gap[2] if L is not None and getattr(L, "league_gap", None) else None,
                 market_goals=market_goal_refs(row), low_history=low_history)
    if rec:
        records.append(rec)
    M.model_probs, M.side_bias_shift = debias(M.model_probs, bias_for(getattr(ctx, "side_bias", None), league))
    M.home_win = M.model_probs.get("home_win", M.home_win)
    M.draw = M.model_probs.get("draw", M.draw)
    M.away_win = M.model_probs.get("away_win", M.away_win)


def _stage_market_probabilities(row, Q, p_ah_home):
    """Etapa 4 — probabilidad del mercado sin margen: market_probs (devig confiable, ancla) y market_probs_raw (patas sueltas)."""
    _ah_line = Q._ah_line
    _ah_home_odds = Q._ah_home_odds
    _ah_away_odds = Q._ah_away_odds
    _dnb_home_odds = Q._dnb_home_odds
    _dnb_away_odds = Q._dnb_away_odds
    _dc_1x_odds = Q._dc_1x_odds
    _dc_x2_odds = Q._dc_x2_odds
    _dc_12_odds = Q._dc_12_odds
    _h1_home_odds = Q._h1_home_odds
    _h1_draw_odds = Q._h1_draw_odds
    _h1_away_odds = Q._h1_away_odds
    _h2_home_odds = Q._h2_home_odds
    _h2_draw_odds = Q._h2_draw_odds
    _h2_away_odds = Q._h2_away_odds
    _corners_over_api = Q._corners_over_api
    _corners_under_api = Q._corners_under_api
    _corners_line_api = Q._corners_line_api
    _cards_over_api = Q._cards_over_api
    _cards_under_api = Q._cards_under_api
    _cards_line_api = Q._cards_line_api
    _p_ah_home = p_ah_home

    # =========================
    # MARKET
    # =========================
    # market_probs: SOLO devig confiable (Shin 1x2, pares O/U-BTTS-DNB-AH-
    # córners-tarjetas con booksum sano, tríos HT completos) → alimenta el
    # ancla. market_probs_raw: prob implícita cruda (1/odds) de patas sueltas
    # → solo sirve al blend simétrico, JAMÁS ancla (ronda 5, N1/N2).

    market_probs = {}
    market_probs_raw = {}

    if safe_odds(row.home_odds) and safe_odds(row.away_odds):
        mh, md, ma = market_probabilities(
            row.home_odds,
            row.draw_odds,
            row.away_odds
        )
        # A3 (r6): si el booksum es incoherente, Shin devuelve None —
        # sin ancla para 1x2 (la regla A2 hace el resto: no apostar).
        if mh is not None:
            market_probs.update({
                "home_win": mh,
                "draw": md,
                "away_win": ma
            })

    # Over/Under
    _pair = _devig_two_way(safe_odds(row.over25_odds), safe_odds(row.under25_odds))
    if _pair is not None:
        market_probs["over25"]  = _pair
        market_probs["under25"] = 1.0 - _pair
    elif safe_odds(row.over25_odds):
        market_probs_raw["over25"] = 1 / row.over25_odds
    elif safe_odds(row.under25_odds):
        market_probs_raw["under25"] = 1 / row.under25_odds

    # BTTS
    _pair = _devig_two_way(safe_odds(row.btts_yes_odds), safe_odds(row.btts_no_odds))
    if _pair is not None:
        market_probs["btts"]    = _pair
        market_probs["btts_no"] = 1.0 - _pair
    elif safe_odds(row.btts_yes_odds):
        market_probs_raw["btts"] = 1 / row.btts_yes_odds
    elif safe_odds(row.btts_no_odds):
        market_probs_raw["btts_no"] = 1 / row.btts_no_odds

    # AH: el par comparte línea; con guardia de booksum ancla, si no, crudo
    if _p_ah_home is not None:
        _pair = _devig_two_way(_ah_home_odds, _ah_away_odds)
        if _pair is not None:
            market_probs[f"ah_home_{_ah_line:+.2f}"] = _pair
            market_probs[f"ah_away_{_ah_line:+.2f}"] = 1.0 - _pair
        else:
            if _ah_home_odds:
                market_probs_raw[f"ah_home_{_ah_line:+.2f}"] = 1.0 / _ah_home_odds
            if _ah_away_odds:
                market_probs_raw[f"ah_away_{_ah_line:+.2f}"] = 1.0 / _ah_away_odds

    # DNB: las cuotas derivadas de h2h ya salen sin margen (booksum 1.0,
    # pasan la guardia solas); el par de API se devig con la misma guardia.
    _pair = _devig_two_way(_dnb_home_odds, _dnb_away_odds)
    if _pair is not None:
        market_probs["dnb_home"] = _pair
        market_probs["dnb_away"] = 1.0 - _pair
    else:
        if _dnb_home_odds:
            market_probs_raw["dnb_home"] = 1.0 / _dnb_home_odds
        if _dnb_away_odds:
            market_probs_raw["dnb_away"] = 1.0 / _dnb_away_odds

    # Double Chance: odds parciales (una pata) → nunca devig de trío → crudo
    if _dc_1x_odds:
        market_probs_raw["dc_1x"] = 1.0 / _dc_1x_odds
    if _dc_x2_odds:
        market_probs_raw["dc_x2"] = 1.0 / _dc_x2_odds
    if _dc_12_odds:
        market_probs_raw["dc_12"] = 1.0 / _dc_12_odds

    # Half-time: ancla solo con el TRÍO completo (devig proporcional)
    for _half, (_ho, _do, _ao) in (
        ("h1", (_h1_home_odds, _h1_draw_odds, _h1_away_odds)),
        ("h2", (_h2_home_odds, _h2_draw_odds, _h2_away_odds)),
    ):
        _tot = _devig_three_way(_ho, _do, _ao)
        if _tot:
            market_probs[f"{_half}_home"] = (1.0 / _ho) / _tot
            market_probs[f"{_half}_draw"] = (1.0 / _do) / _tot
            market_probs[f"{_half}_away"] = (1.0 / _ao) / _tot
        else:
            if _ho:
                market_probs_raw[f"{_half}_home"] = 1.0 / _ho
            if _do:
                market_probs_raw[f"{_half}_draw"] = 1.0 / _do
            if _ao:
                market_probs_raw[f"{_half}_away"] = 1.0 / _ao

    # Corners / Cards: el par con booksum sano ancla; patas sueltas van crudas
    _ccl = float(_corners_line_api) if _corners_line_api is not None else 9.5
    _kcl = _cards_line_api is not None
    _ccl_c = float(_cards_line_api) if _kcl else 4.5
    _pair = _devig_two_way(_corners_over_api, _corners_under_api)
    if _pair is not None:
        market_probs[f"corners_over_{_ccl}"]  = _pair
        market_probs[f"corners_under_{_ccl}"] = 1.0 - _pair
    if _corners_over_api:
        market_probs_raw[f"corners_over_{_ccl}"] = 1.0 / _corners_over_api
    if _corners_under_api:
        market_probs_raw[f"corners_under_{_ccl}"] = 1.0 / _corners_under_api

    _pair = _devig_two_way(_cards_over_api, _cards_under_api)
    if _pair is not None:
        market_probs[f"cards_over_{_ccl_c}"]  = _pair
        market_probs[f"cards_under_{_ccl_c}"] = 1.0 - _pair
    if _cards_over_api:
        market_probs_raw[f"cards_over_{_ccl_c}"] = 1.0 / _cards_over_api
    if _cards_under_api:
        market_probs_raw[f"cards_under_{_ccl_c}"] = 1.0 / _cards_under_api

    return market_probs, market_probs_raw


def _stage_blend(model_probs, market_probs, market_probs_raw):
    """Etapa 5 — combinación modelo/mercado previa al ancla y desvío del modelo por mercado."""

    # =========================
    # CALIBRATION
    # =========================

    probabilities = {}
    _model_deviation = {}   # |p_modelo − p_mercado de referencia| (A1, r6)
    _signed_deviation = {}  # con signo: >0 modelo encima del precio (B2, r7)

    for market, model_prob in model_probs.items():

        # Ronda 5 (N1/N2): los mercados anclables combinan UNA sola vez,
        # en el bloque de anclaje — el modelo entra crudo al 35%.
        # Ronda 6 (A2): regla estructural — anclable SIN ancla disponible
        # (devig de par falló, patas sueltas) ⇒ NO APOSTAR. Antes caía al
        # camino más permisivo (prob cruda del modelo 100%) y con cuota
        # fabricada generaba bets a precios inexistentes.
        if _anchorable(market):
            if market in market_probs:
                probabilities[market] = model_prob
                _signed_deviation[market] = model_prob - market_probs[market]
                _model_deviation[market] = abs(_signed_deviation[market])
            continue

        # Ronda 6 (A4): se pasa el edge para que la escalera
        # blend_weight (decreciente en |desacuerdo|) se ejerza de verdad
        # — antes se llamaba sin `edge` y el peso era plano 0.35.
        _implied = market_probs_raw.get(market)
        probabilities[market] = calibrate_probability(
            model_prob,
            _implied,
            (model_prob - _implied) if _implied else None,
        )
        if _implied:
            _signed_deviation[market] = model_prob - _implied
            _model_deviation[market] = abs(_signed_deviation[market])

    return probabilities, _model_deviation, _signed_deviation


def _stage_quote_table(row, Q, p_ah_home, shots_prediction):
    """Etapa 6 — cuota apostable por mercado (mejor precio real; nunca inventada)."""
    _ah_line = Q._ah_line
    _ah_home_odds = Q._ah_home_odds
    _ah_away_odds = Q._ah_away_odds
    _dnb_home_odds = Q._dnb_home_odds
    _dnb_away_odds = Q._dnb_away_odds
    _dc_1x_odds = Q._dc_1x_odds
    _dc_x2_odds = Q._dc_x2_odds
    _dc_12_odds = Q._dc_12_odds
    _h1_home_odds = Q._h1_home_odds
    _h1_draw_odds = Q._h1_draw_odds
    _h1_away_odds = Q._h1_away_odds
    _h2_home_odds = Q._h2_home_odds
    _h2_draw_odds = Q._h2_draw_odds
    _h2_away_odds = Q._h2_away_odds
    _corners_over_api = Q._corners_over_api
    _corners_under_api = Q._corners_under_api
    _corners_line_api = Q._corners_line_api
    _cards_over_api = Q._cards_over_api
    _cards_under_api = Q._cards_under_api
    _cards_line_api = Q._cards_line_api
    _p_ah_home = p_ah_home

    # =========================
    # ODDS
    # =========================

    odds = {
        "home_win": safe_odds(row.home_odds),
        "draw": safe_odds(row.draw_odds),
        "away_win": safe_odds(row.away_odds),
        "over25": safe_odds(row.over25_odds),
        "under25": safe_odds(row.under25_odds),
        "btts": safe_odds(row.btts_yes_odds),
        "btts_no": safe_odds(row.btts_no_odds),
        "dnb_home": _dnb_home_odds,
        "dnb_away": _dnb_away_odds,
    }

    if _p_ah_home is not None:
        odds[f"ah_home_{_ah_line:+.2f}"] = _ah_home_odds
        odds[f"ah_away_{_ah_line:+.2f}"] = _ah_away_odds

    # Corners odds: SOLO si la API trae odds reales.
    # Ronda 6 (A2): el fallback a CORNERS_DEFAULT_ODDS fabricaba un precio
    # que no existía (21 bets a 1.80 inventado, Q-N) — sin pata under de
    # la API no hay cuota y por tanto no hay apuesta.
    if _corners_over_api and _corners_line_api is not None:
        _cl = float(_corners_line_api)
        odds[f"corners_over_{_cl}"]  = _corners_over_api
        if _corners_under_api:
            odds[f"corners_under_{_cl}"] = _corners_under_api

    # Cards odds: SOLO si la API trae odds reales. Mismo motivo.
    # Además: cards requiere datos históricos en la liga — get_team_cards
    # ya retorna None si hay < 5 partidos con data, por lo que
    # cards_prediction ya no se genera en esos casos.
    if _cards_over_api and _cards_line_api is not None:
        _cdl = float(_cards_line_api)
        odds[f"cards_over_{_cdl}"]  = _cards_over_api
        if _cards_under_api:
            odds[f"cards_under_{_cdl}"] = _cards_under_api

    # Más/menos de 1.5 y 3.5 goles y tiros: SIN cuota (21-oct-26). Tenían
    # precios fijos inventados (1.35, 3.20, 2.20, 1.65, 1.80); estaban en
    # _DISABLED_MARKETS, pero cuando otra regla los frenaba antes (liga
    # bloqueada) quedaban en propuestas y sombra con edge falso.

    # Double Chance: preferir API, fallback a derivadas de 1x2
    if _dc_1x_odds:
        odds["dc_1x"] = _dc_1x_odds
    if _dc_x2_odds:
        odds["dc_x2"] = _dc_x2_odds
    if _dc_12_odds:
        odds["dc_12"] = _dc_12_odds
    if not (_dc_1x_odds and _dc_x2_odds and _dc_12_odds):
        _h = safe_odds(row.home_odds)
        _d = safe_odds(row.draw_odds)
        _a = safe_odds(row.away_odds)
        if _h and _d and _a:
            if not _dc_1x_odds:
                odds["dc_1x"] = round(1.0 / (1.0/_h + 1.0/_d), 3)
            if not _dc_x2_odds:
                odds["dc_x2"] = round(1.0 / (1.0/_d + 1.0/_a), 3)
            if not _dc_12_odds:
                odds["dc_12"] = round(1.0 / (1.0/_h + 1.0/_a), 3)

    # Half-time odds (de API)
    if _h1_home_odds:
        odds["h1_home"] = _h1_home_odds
    if _h1_draw_odds:
        odds["h1_draw"] = _h1_draw_odds
    if _h1_away_odds:
        odds["h1_away"] = _h1_away_odds
    if _h2_home_odds:
        odds["h2_home"] = _h2_home_odds
    if _h2_draw_odds:
        odds["h2_draw"] = _h2_draw_odds
    if _h2_away_odds:
        odds["h2_away"] = _h2_away_odds

    return odds


def _stage_final_probabilities(row, T, L, probabilities, market_probs, odds, ctx):
    """Etapa 7 — probabilidad final: ancla con peso aprendido, calibración, sesgos (FLB, tabla miente, empates), tope D12, gate 1T/2T y sanidad."""
    home = T.home
    away = T.away
    date = T.date
    lambda_home = L.lambda_home
    lambda_away = L.lambda_away
    cal_active = ctx.cal_active
    anchor_state = ctx.anchor_state

    # =========================
    # CALIBRACIÓN DE PROBABILIDADES
    # =========================
    # Mejora 3: Corrección global de sobrecalibración.
    # Liga del partido — usado para calibración específica (Mundial/Euro/etc.)
    _row_league = _row_league_of(row)
    _is_paper_match = _row_league in PAPER_ONLY_LEAGUES

    # =========================
    # ANCLAJE AL MERCADO (arquitectura 14-sep-26)
    # =========================
    # Cambio de filosofía: la probabilidad FINAL se ancla a la cuota sin
    # margen (el mejor predictor que existe) y el modelo estadístico
    # aporta solo una fracción de la desviación. Antes: modelo absoluto
    # comparado contra el mercado → sobreconfianza crónica (brecha +21%
    # en las primeras 45 bets del modelo recalibrado). Ahora heredamos la
    # precisión del mercado y solo añadimos la señal que el mercado no ve.
    # Solo mercados con devig confiable (ronda 5: 1x2 Shin, O/U y BTTS
    # por pares con guardia, AH/DNB/córners/tarjetas por pares, tríos HT
    # completos). DC y patas sueltas siguen blend modelo-crudo.
    #
    # Peso del modelo APRENDIDO por familia de mercado (anchor_learner,
    # weekly): la fracción de la desviación del modelo que el mercado
    # confirma al cierre, medida sobre las candidatas shadow. Sin datos
    # suficientes queda el prior 35% (el ancla 65/35 original).
    _anchored_markets = set()
    _anchor_w_by_family = {}
    for _mkt in list(probabilities.keys()):
        if not _anchorable(_mkt) or _mkt not in market_probs:
            continue
        _mp = market_probs[_mkt]
        if _mp and 0.02 < _mp < 0.98:
            _w_model = model_weight_for(_mkt, anchor_state)
            probabilities[_mkt] = (
                _mp * (1 - _w_model)
                + probabilities[_mkt] * _w_model
            )
            _anchored_markets.add(_mkt)
            _anchor_w_by_family[market_family(_mkt)] = _w_model
    if _anchored_markets:
        _w_desc = ", ".join(f"{f} {w:.0%}" for f, w in sorted(_anchor_w_by_family.items()))
        print(f"  ⚓ Anclado al mercado: {sorted(_anchored_markets)} "
              f"(peso modelo: {_w_desc})")
    # Snapshot post-anclaje: los shades de abajo corren DESPUÉS y su
    # desviación conjunta se acota contra este valor (D12, más abajo).
    _post_anchor_probs = dict(probabilities)

    for market in list(probabilities.keys()):
        if market in _anchored_markets:
            # Los mercados anclados YA heredan la calibración implícita
            # del mercado: aplicar el shrink global/por-mercato aquí sería
            # doble corrección. Solo clamp.
            probabilities[market] = min(0.95, max(0.05, probabilities[market]))
            continue

        # Paso 1: corrección global de sobreconfianza.
        # Paso 1: corrección global de sobreconfianza.
        # Para ligas paper-only (Mundial, etc.) NO aplicamos el descuento:
        # está calibrado sobre datos de clubes europeos, no selecciones nacionales.
        # El downside de sobre-calibración en papel es cero.
        if not _is_paper_match:
            probabilities[market] = probabilities[market] * GLOBAL_CALIBRATION

        # Paso 2: calibración por mercado.
        # MEJORA #5 — apply_calibration usa isotonic regression (curva
        # no-paramétrica) cuando hay sample suficiente (n>=30); si no,
        # cae al factor escalar suavizado bayesianamente. Para mercados
        # sin sample, deja la prob sin tocar.
        if cal_active:
            probabilities[market] = apply_calibration(
                probabilities[market], market, league=_row_league
            )

        # Clamp final
        probabilities[market] = min(0.95, max(0.05, probabilities[market]))

    # =========================
    # =========================
    # TILDE FAVORITO-AZAR (sesgo documentado del mercado)
    # =========================
    # Anomalía más robusta de los mercados de apuestas: las cuotas largas
    # están sistemáticamente sobrevaloradas (el público ama el longshot) y
    # las cortas infravaloradas. Corregimos la probabilidad final según su
    # propia cuota: cuotas > 2.8 → encoger; cuotas < 2.8 → levantar a la
    # mitad de la intensidad. Nuestros datos lo confirman: away_win y
    # líneas de underdogs acumulan las peores pérdidas del sistema.
    # (FLB_TILT, FLB_REF y flb_side viven a nivel de módulo.)
    #
    # 14-sep-26: asimetría por localía (CBS Business School) — el sesgo
    # se concentra en longshots VISITANTES (sobrevalorados ×1.5) y
    # favoritos LOCALES (infravalorados ×1.5).
    for market in list(probabilities.keys()):
        o = odds.get(market)
        if not o or o <= 1.01:
            continue
        _side = flb_side(market)
        # _lev, no L: L es el namespace de lambdas que recibe esta etapa
        if o > FLB_REF:
            _lev = min((o - FLB_REF) / FLB_REF, 1.0)
            _mult = 1.5 if _side == "away" else 1.0
            probabilities[market] *= (1 - FLB_TILT * _mult * _lev)
        else:
            _lev = min((FLB_REF - o) / FLB_REF, 1.0)
            _mult = 1.5 if _side == "home" else (0.75 if _side == "away" else 1.0)
            probabilities[market] *= (1 + FLB_TILT * _mult * _lev)
        probabilities[market] = min(0.95, max(0.05, probabilities[market]))

    # =========================
    # SHADE "LA TABLA MIENTE" (Flepp 2024) + EMPATES CONTEXTUALES
    # =========================
    # luck = puntos reales − puntos esperados por desempeño (xPts).
    # El mercado infla a los que sobre-rinden la tabla y castiga de más
    # a los desafortunados → ajustamos en sentido contrario y
    # renormalizamos el trío 1X2.
    _luck_home = get_luck(home, cutoff=date) or {}
    _luck_away = get_luck(away, cutoff=date) or {}
    _shades_applied = {
        "luck_home": _luck_home.get("luck"),
        "luck_away": _luck_away.get("luck"),
    }
    _sh_h = max(-0.08, min(0.08, _shades_applied["luck_home"] * 0.02 or 0))             if _luck_home else 0.0
    _sh_a = max(-0.08, min(0.08, _shades_applied["luck_away"] * 0.02 or 0))             if _luck_away else 0.0
    _trio = ("home_win", "draw", "away_win")
    if any(m in probabilities for m in _trio) and (_sh_h or _sh_a):
        _sum0 = sum(probabilities.get(m, 0) for m in _trio)
        probabilities["home_win"] = probabilities.get("home_win", 0) * (1 - _sh_h)
        probabilities["away_win"] = probabilities.get("away_win", 0) * (1 - _sh_a)
        _s = sum(probabilities.get(m, 0) for m in _trio)
        if _s > 0:
            for m in _trio:
                probabilities[m] = probabilities.get(m, 0) * _sum0 / _s
        _shades_applied["aplicado"] = round(_sh_h, 3)

    # Empates contextuales: parejos + liga de pocos goles → el público
    # infravalora el empate (sesgo recracional documentado)
    try:
        _ovrate = get_over25_rate(_row_league)
    except Exception:
        _ovrate = None
    if (_ovrate is not None and _ovrate < 0.45
            and abs(lambda_home - lambda_away) < 0.3
            and "draw" in probabilities):
        _draw_tilt = 0.06
        _extra = probabilities["draw"] * _draw_tilt
        probabilities["draw"] += _extra
        _ded = _extra / 2
        probabilities["home_win"] = max(probabilities["home_win"] - _ded, 0.02)
        probabilities["away_win"] = max(probabilities["away_win"] - _ded, 0.02)
        _shades_applied["draw_context"] = True

    # ── D12 (ronda 4): tope conjunto de desviación sobre el ancla ──
    # Los shades (FLB, tabla miente, empates contextuales) son señal
    # deliberada que corre DESPUÉS del anclaje — legítimos, pero sin
    # tope el peso efectivo del modelo supera el 35% declarado. Se acota
    # la desviación TOTAL de cada mercado anclado a ±5pt del valor
    # anclado; la señal que necesite más de eso no pasa el filtro de edge.
    _ANCHOR_DEV_CAP = 0.05
    for _m, _p0 in _post_anchor_probs.items():
        if _m in _anchored_markets and _m in probabilities:
            probabilities[_m] = max(_p0 - _ANCHOR_DEV_CAP,
                                    min(_p0 + _ANCHOR_DEV_CAP, probabilities[_m]))

    # ── Escala APRENDIDA de los shades (22-sep-26, shade_learner) ──
    # δ = lo que movieron los shades al valor anclado (ya acotado por D12).
    # El weekly estima con RESULTADOS reales qué fracción de δ conservar:
    # 1 = las reglas tal como se diseñaron (prior, y valor sin evidencia),
    # 0 = apagadas. δ se guarda SIN escalar en el shadow para que el
    # aprendizaje mida siempre la escala absoluta, no la relativa a la actual.
    _shade_raw = {}
    _shade_scale_by_family = {}
    for _m, _p0 in _post_anchor_probs.items():
        if _m in _anchored_markets and _m in probabilities:
            _shade_raw[_m] = probabilities[_m] - _p0
            _s = shade_scale_for(_m, ctx.shade_state)
            _shade_scale_by_family[market_family(_m)] = _s
            if _s != 1.0:
                probabilities[_m] = _p0 + _s * _shade_raw[_m]

    # ── GATE HT: mercados de primer/segundo tiempo solo en ligas cuya
    # fuente de resultados publica el descanso (football-data). En el
    # resto (MLS, Brasil, Argentina, Mexico...) quedarian "esperando
    # datos" dias o para siempre (lecciones 13-17 sep).
    _HT_COVERED = {
        "soccer_epl", "soccer_efl_champ", "soccer_spain_la_liga",
        "soccer_germany_bundesliga", "soccer_italy_serie_a",
        "soccer_france_ligue_one", "soccer_netherlands_eredivisie",
        "soccer_portugal_primeira_liga", "soccer_belgium_first_div",
        "soccer_greece_super_league", "soccer_spl",
        "soccer_turkey_super_league",
    }
    if _row_league_of(row) not in _HT_COVERED:
        for _m in list(probabilities.keys()):
            if _m.startswith(("h1_", "h2_")):
                del probabilities[_m]

    # SANITY CHECK (🔥 NUEVO)
    # =========================

    clean_probabilities = {}

    for market, p in probabilities.items():

        # ❌ probabilidades irreales
        if p is None:
            continue

        if p < 0.03 or p > 0.90:
            continue

        # ❌ evitar favoritos extremos en odds altas
        odd = odds.get(market)
        if odd and odd > 4 and p > 0.6:
            continue

        clean_probabilities[market] = p

    return SimpleNamespace(
        clean_probabilities=clean_probabilities, anchored_markets=_anchored_markets,
        anchor_w_by_family=_anchor_w_by_family, shades_applied=_shades_applied,
        row_league=_row_league, post_anchor=_post_anchor_probs,
        shade_raw=_shade_raw, shade_scale_by_family=_shade_scale_by_family,
    )


_CONSENSUS_COL = {
    "home_win": "consensus_home_odds", "draw": "consensus_draw_odds",
    "away_win": "consensus_away_odds", "over25": "consensus_over25_odds",
    "under25": "consensus_under25_odds",
}


def _consensus_odds(market: str, row):
    """Precio promedio entre casas del mercado, o None si no se guarda."""
    col = _CONSENSUS_COL.get(market)
    if col is None:
        return None
    try:
        v = float(row.get(col))
    except (TypeError, ValueError):
        return None
    return v if v == v and v > 1.0 else None


def _stage_shadow_sweep(row, T, F, market_probs, market_probs_raw, signed_deviation, odds, stats):
    """Etapa 8 — candidatas shadow (todas las que tienen precio real, antes de filtrar) para medir CLV sin apostar."""
    records: list = []
    home = T.home
    away = T.away
    date = T.date
    clean_probabilities = F.clean_probabilities
    _row_league = F.row_league
    _signed_deviation = signed_deviation

    # =========================
    # SHADOW SWEEP (C1, ronda 8)
    # =========================
    # Barrido de TODAS las candidatas con precio real, ANTES de
    # find_value_bets. La ronda 7 capturaba dentro del loop de bets,
    # que ya perdió todo lo que edge_market < 0.02 (betting_engine) —
    # el shadow medía solo una franja de ~8.6pt bajo el umbral de
    # apuesta, no la región baja donde vive la decisión de bajar el
    # piso (B2). R11 declarada: rango observable = desvío >= 2pt
    # (SHADOW_MIN_DEV) con precio de referencia; banda [0-2) fuera por
    # diseño (ruido de cuota). Los favoritos AH bloqueados TAMBIÉN
    # pasan por aquí (la captura precede al filtro) — resuelve C3.
    _sweep_n = 0
    for _sm, _sp in clean_probabilities.items():
        _sodd = odds.get(_sm)
        if not _sodd or _sodd <= 1.01:
            continue
        stats['sweep_total'] += 1
        _spref = market_probs.get(_sm, market_probs_raw.get(_sm))
        _sdev = _signed_deviation.get(_sm)
        if _spref is None or _sdev is None:
            continue
        stats['sweep_ref'] += 1
        if abs(_sdev) < SHADOW_MIN_DEV:
            continue
        # p_pre_shade / shade_delta (22-sep-26): la probabilidad anclada y
        # cuánto la movieron las reglas manuales (FLB, tabla miente,
        # empates, tope D12), sin escalar. Con el resultado real miden esas
        # reglas (rule_evidence) y aprenden su escala (shade_learner) — el
        # CLV no las juzga: dicen que el precio está sesgado aun al cierre.
        _in_shade = _sm in F.shade_raw
        records.append({
            "match":      f"{home} vs {away}",
            "match_date": date,
            "league":     _row_league,
            "market":     _sm,
            "p_final":    _sp,
            "p_ref":      _spref,
            "deviation":  _sdev,
            "odds":       _sodd,
            "edge_market": _sp - 1.0 / _sodd,
            "reason":     "sweep",
            "p_pre_shade": F.post_anchor[_sm] if _in_shade else None,
            "shade_delta": F.shade_raw[_sm] if _in_shade else None,
            # Referencia sharp (24-sep-26): Pinnacle sin margen al registrar.
            # Solo mide (src/models/sharp_reference.py).
            "pin_prob":    pinnacle_prob(_sm, row),
            # Precio PROMEDIO entre casas (13-oct-26): lo que paga una casa
            # típica como PlayDoit. `odds` es la mejor de ~20 casas europeas,
            # ~8% arriba del promedio — medir solo con ella era optimista.
            "odds_avg":    _consensus_odds(_sm, row),
        })
        _sweep_n += 1
    stats['shadow_swept'] += _sweep_n

    return records


def _stage_market_context(row, T, confidence, stats):
    """Etapa 9 — contexto del mercado: movimiento de línea, consenso, liquidez. None = mercado ilíquido, no apostar.

    confidence: la del modelo ya ajustada (Monte Carlo, acuerdo del ensemble,
    córners y tiros). Hasta el 21-oct-26 se pisaba aquí con T.confidence y
    esos ajustes se calculaban para nada."""
    home = T.home
    away = T.away

    # =========================
    # LINE MOVEMENT
    # =========================
    # Detecta si hay dinero sharp entrando en algún lado.
    # No consume créditos API — usa las opening_odds ya guardadas en DB.

    match_key = row.get("match_key", "")
    line = get_line_movement(match_key)

    # =========================
    # CONSENSO DE BOOKMAKERS
    # =========================
    # spread_pct alto (>15%) = mercado dividido = más incertidumbre real
    # spread_pct bajo (<5%)  = mercado muy eficiente = bets más confiables
    # soft line: nuestra mejor odd >> consenso (+10%) = edge potencial extra
    # pocos bookmakers (<3)  = mercado poco líquido = más caution

    spread_pct      = row.get("h2h_spread_pct")  
    bk_count        = row.get("bookmaker_count")  
    cons_home       = row.get("consensus_home_odds")
    best_home_odd   = safe_odds(row.home_odds)

    consensus_conf_adj = 1.0
    soft_line_detected = False

    if spread_pct is not None and spread_pct > 0:
        if spread_pct > 20:
            consensus_conf_adj *= 0.82     # mercado muy dividido
        elif spread_pct > 15:
            consensus_conf_adj *= 0.90
        elif spread_pct > 10:
            consensus_conf_adj *= 0.95
        elif spread_pct < 5:
            consensus_conf_adj *= 1.02     # mercado eficiente → ligero boost

    if bk_count is not None and bk_count < 3:
        consensus_conf_adj *= 0.88         # pocos bookmakers = mercado poco líquido

    # ── FILTRO DURO: liquidez mínima ──────────────────────────────────
    # Menos de 4 casas = mercado no tiene consenso suficiente → skip partido
    if should_skip_low_liquidity(bk_count):
        print(f"  Skip liquidez: {home} vs {away} ({bk_count} books < 4)")
        stats['skipped_no_odds'] += 1
        return None
    # Detección de línea blanda: mejor precio >> consenso (+10%)
    if best_home_odd and cons_home and cons_home > 0:
        if best_home_odd > cons_home * 1.10:
            soft_line_detected = True
            # Soft line: potencial edge extra, pero también posible error del book
            # Mantener el edge pero marcar para revisión (no cambia confianza)

    if consensus_conf_adj != 1.0:
        confidence = max(0.1, min(1.0, confidence * consensus_conf_adj))

    if spread_pct and spread_pct > 15:
        print(
            f"  Spread {spread_pct:.1f}%  "
            f"books={bk_count}  "
            f"{'soft line!' if soft_line_detected else ''}"
        )

    return SimpleNamespace(line=line, spread_pct=spread_pct, bk_count=bk_count,
                           soft_line_detected=soft_line_detected, confidence=confidence)


def _stage_candidates(clean_probabilities, odds, line, confidence, home, away, stats):
    """Etapa 10 — apuestas candidatas con value, ajustadas por la señal de línea y filtradas por calidad."""

    # =========================
    # VALUE BETS
    # =========================

    raw_bets = find_value_bets(clean_probabilities, odds)

    # Aplicar señal de línea + filtro duro por apuesta
    filtered_bets = []
    for bet in raw_bets:
        # ── FILTRO DURO: movimiento de línea en contra ─────────────────
        # Si la línea cayó >8% en nuestra dirección, el edge ya fue
        # absorbido por el mercado sharp antes de que apostemos
        if line_moved_against(bet["market"], line):
            mkt   = bet["market"]
            delta = movement_for(mkt, line)
            print(f"  Skip linea: {home} vs {away} | {mkt} | caida {delta*100:.1f}%")
            stats['sharp_rejected'] += 1
            continue

        _, adj_conf = apply_line_movement_signal(
            bet["market"], bet["edge"], confidence, line
        )
        if adj_conf != confidence:
            # La señal de línea ajusta la PROBABILIDAD y los dos edges se
            # recalculan de ella. Antes se escalaban por separado y la bet
            # quedaba incoherente (edge guardado ≠ prob − 1/odds), lo que
            # ensuciaba la calibración y cualquier análisis por edge.
            _p_adj = min(0.95, bet["probability"] * (1 + (adj_conf - confidence) * 0.3))
            _em, _ev = calculate_edges(_p_adj, bet["odds"])
            if _em > bet["edge_market"]:
                stats['sharp_confirmed'] += 1
            elif _em < bet["edge_market"]:
                stats['sharp_rejected'] += 1
            bet["probability"], bet["edge_market"], bet["edge"] = _p_adj, _em, _ev
        filtered_bets.append(bet)

    raw_bets = filtered_bets

    # Sin fallback `or raw_bets`: un filtro que rechaza TODAS las bets de
    # un partido significa "no apostar", no "ignorar el filtro". Antes, si
    # el filtro vaciaba la lista, se apostaba la lista SIN filtrar — y
    # los mercados que el filtro no conoce (AH, DNB, 1T, córners) solo
    # entraban por esa puerta, cuando ningún mercado principal pasaba.
    bets = bet_quality_filter(raw_bets)
    bets = market_intelligence_filter(bets)
    bets = add_market_score(bets)

    if not bets:
        return []

    return bets


def _stage_select_bets(bets, row, ctx, T, L, M, F, C, model_deviation, stats=None,
                       proposals=None):
    """Etapa 11 — selección final por partido: bloqueos, filtro Pinnacle, umbrales de edge, techo de desvío, grupos excluyentes, stake Kelly y decision_log.

    proposals: lista donde queda cada apuesta evaluada con su decisión
    ('apostada' o el motivo del descarte) — src/models/proposals.py."""
    stats = stats if stats is not None else Counter()
    selected: list = []
    home = T.home
    away = T.away
    date = T.date
    home_form = T.home_form
    away_form = T.away_form
    home_xg = T.home_xg
    away_xg = T.away_xg
    home_cong = T.home_cong
    away_cong = T.away_cong
    home_motiv = T.home_motiv
    away_motiv = T.away_motiv
    _xg_source = T.xg_source
    lambda_home = L.lambda_home
    lambda_away = L.lambda_away
    weather_mult = L.weather_mult
    _mle_w = L.mle_w
    corners_prediction = L.corners_prediction
    cards_prediction = L.cards_prediction
    home_win = M.home_win
    draw = M.draw
    away_win = M.away_win
    mc_agreement = M.mc_agreement
    _anchored_markets = F.anchored_markets
    _anchor_w_by_family = F.anchor_w_by_family
    _shade_scale_by_family = F.shade_scale_by_family
    _shades_applied = F.shades_applied
    bk_count = C.bk_count
    spread_pct = C.spread_pct
    soft_line_detected = C.soft_line_detected
    _model_deviation = model_deviation
    cal_factors = ctx.cal_factors
    anchor_state = ctx.anchor_state
    DC_RHO_SCORE = ctx.DC_RHO_SCORE
    DC_RHO_GLOBAL = ctx.DC_RHO_GLOBAL
    DC_CONVERGED = ctx.DC_CONVERGED
    DC_FIT_FINGERPRINT = ctx.DC_FIT_FINGERPRINT
    DC_FINAL_GRAD = ctx.DC_FINAL_GRAD
    blocked_markets = ctx.blocked_markets
    blocked_leagues = ctx.blocked_leagues
    reactivated = ctx.reactivated
    current_bankroll = ctx.current_bankroll
    confidence = C.confidence
    # Aprendidos por el weekly (19-oct-26): filtros apagados con evidencia
    # fuerte y horarios que pierden contra el cierre de Pinnacle.
    _filters_on = getattr(ctx, "filters_on", None) or {}
    _timing_blocked = getattr(ctx, "timing_blocked", None) or set()


    # =========================
    # FILTROS DE CALIDAD (optimizados con 332 bets walk-forward)
    # =========================
    # ⚠️  IMPORTANTE — bug detectado 04-may-26 por model-auditor:
    # `bet["edge"]` es `edge_ev` ((prob*odds)-1), NO el edge real.
    # `bet["edge_market"]` (prob - implied_prob) es el verdadero edge.
    # Antes filtrábamos `bet["edge"] < 0.10` que con odds 5.0 dejaba
    # pasar bets con solo 5% de edge real → bucket 15-20% edge tenía
    # -23.7% ROI (overfit). Ahora filtramos sobre edge_market real.
    _league = _row_league_of(row)
    _is_paper = _league in PAPER_ONLY_LEAGUES

    from src.models import proposals as P
    _sink = proposals if proposals is not None else []

    def _propose(bet, decision, stake=None):
        try:
            _pin_p = pinnacle_prob(bet["market"], row)
        except Exception:
            _pin_p = None
        _sink.append(P.proposal(bet, f"{home} vs {away}", date, _league, decision,
                                pin_prob=_pin_p, stake=stake))

    if _league in blocked_leagues:
        for _b in bets:
            _propose(_b, P.LIGA_BLOQUEADA)
        return selected
    # ── MEJORA #12: filtro de partidos "raros" ─────────────────
    # Dead rubber (ambos en zona media, fin de temporada) o asimetría
    # extrema de motivación → resultado impredecible. Saltar.
    try:
        _unreliable, _why = is_unreliable_match(
            row.get("home_team",""), row.get("away_team",""), _league
        )
        if _unreliable:
            for _b in bets:
                _propose(_b, P.PARTIDO_RARO)
            return selected
    except Exception:
        pass   # si la feature falla, no bloquea

    # ── Penalización Lun-Mié (ROI -27% a -60%) ──────────────────
    # Partidos entre semana (copas, recuperaciones) tienen datos
    # menos fiables y líneas más eficientes.
    _match_dow = None
    try:
        _match_dow = pd.to_datetime(date).weekday()  # 0=Lun ... 6=Dom
    except Exception as e:
        # Si la fecha no parsea, no aplicamos penalización midweek.
        # Loguear permite detectar formatos raros en upcoming_matches.
        log.warning(f"⚠️  No se pudo parsear match_date={date!r} para weekday: {e}")
    _midweek = _match_dow in MIDWEEK_DAYS if _match_dow is not None else False
    _midweek = _midweek and _filters_on.get("entre_semana", True)
    _hours_to_ko = None
    if _timing_blocked:
        from src.models.timing_learner import hours_until
        _hours_to_ko = hours_until(date)

    match_bets_count = 0
    groups_used = set()

    for _i, bet in enumerate(bets):
        if match_bets_count >= MAX_BETS_PER_MATCH:
            for _b in bets[_i:]:
                _propose(_b, P.TOPE_PARTIDO)
            break

        mkt = bet["market"]

        # ── Mercados desactivados ─────────────────────────────────
        if mkt in _DISABLED_MARKETS:
            _propose(bet, P.MERCADO_DESACTIVADO)
            continue

        # ── Mercados bloqueados por ROI negativo en clubes ────────
        # Para paper-only (Mundial): estos bloqueos se basan en datos de
        # clubes europeos y no aplican a selecciones nacionales en sede neutral.
        if not _is_paper:
            # away_win: bloqueo fijo desde abril-26 (peor mercado del
            # histórico). La re-habilitación del 17-sep nunca aplicó
            # porque esta línea seguía aquí; desde el 22-sep vuelve solo
            # con evidencia shadow (clv_gate.run_shadow_reactivation).
            if mkt == "away_win" and "away_win" not in reactivated:
                _propose(bet, P.MERCADO_BLOQUEADO)
                continue
            if mkt in blocked_markets:
                _propose(bet, P.MERCADO_BLOQUEADO)
                continue
            if mkt.startswith("corners_over_") or mkt.startswith("cards_over_"):
                _propose(bet, P.MERCADO_BLOQUEADO)
                continue
        else:
            # En paper: solo bloquear mercados sin odds reales
            if mkt in _DISABLED_MARKETS:
                _propose(bet, P.MERCADO_DESACTIVADO)
                continue
        # AH con línea 0 (pk): bloqueado siempre, paper o no. Se compara
        # el número (no el texto) para no dejar pasar "-0.00".
        if mkt.startswith("ah_"):
            try:
                if abs(float(mkt.rsplit("_", 1)[-1])) < 1e-9:
                    _propose(bet, P.HANDICAP_BLOQUEADO)
                    continue
            except ValueError:
                _propose(bet, P.HANDICAP_BLOQUEADO)
                continue

        # ── B1(b) ronda 7: AH con el local favorito, bloqueados ──
        # Los dos grupos peor calibrados del histórico (brecha +33-38pt
        # en la era vieja) quedaron expuestos por la re-derivación de la
        # ronda 6. El gate de CLV NO puede protegerlos (R10: con su tasa
        # real jamás alcanza n para dispararse) y un piso estático más
        # alto los mataría de nuevo por aritmética (desvío ≥40pt > techo
        # 0.30). Son las dos patas de una línea con el local dando goles:
        # el local favorito (ah_home_fav) y el visitante recibiendo
        # (ah_away_dog). Hasta el 22-sep _ah_group rotulaba esta segunda
        # como "ah_away_fav" (no invertía la línea del visitante); el
        # conjunto bloqueado es el mismo de siempre, ahora bien nombrado.
        # Reactivación: CLV shadow >= 0 con n >= 30 (run_shadow_reactivation).
        _grp = _ah_group(mkt)
        if (not _is_paper and _grp in ("ah_home_fav", "ah_away_dog")
                and _grp not in reactivated):
            _propose(bet, P.HANDICAP_BLOQUEADO)
            continue

        # ── Filtro Pinnacle: modo recolección (25-sep-26) ─────────
        # Dinero real SOLO si la cuota supera por ≥ 2 pt la probabilidad
        # sin margen de Pinnacle, el mercado más preciso. Medido el 25-sep:
        # 7 de 11 pendientes tenían valor NEGATIVO frente a Pinnacle aun a
        # la mejor cuota europea, y en PlayDoit (que paga menos) peor. Si la
        # mejor cuota europea no pasa, PlayDoit tampoco. Mercados sin
        # referencia de Pinnacle: solo en sombra hasta que su evidencia
        # contra el cierre los reactive (clv_gate: grupos "sinref:*").
        # Las candidatas siguen midiéndose igual (shadow, arriba).
        if not _is_paper:
            _pin = pinnacle_prob(mkt, row)
            if _pin is None:
                if no_reference_group(mkt) not in reactivated:
                    stats['sharp_no_ref'] += 1
                    _propose(bet, P.SIN_PINNACLE)
                    continue
            elif _pin - 1.0 / bet["odds"] < SHARP_MIN_EDGE:
                stats['sharp_no_value'] += 1
                _propose(bet, P.NO_GANA_PINNACLE)
                continue
            # Horario aprendido (timing_learner, 19-oct-26): a esta distancia
            # del kickoff las ventajas contra Pinnacle no aguantaron al cierre.
            # La decisión queda para una corrida más cercana al partido.
            elif _timing_blocked:
                from src.models.timing_learner import is_blocked
                if is_blocked(_hours_to_ko, _timing_blocked):
                    stats['sharp_bad_hour'] += 1
                    _propose(bet, P.HORARIO_SIN_VENTAJA)
                    continue

        # ── Mejora 4: Sweet spots de odds por mercado ────────────
        # Rangos donde el modelo ha demostrado edge real:
        #   home_win @1.5-2.0 → 81% WR, +42% ROI
        #   over25   @2.0-2.5 → 53% WR, +16% ROI
        #   draw     @2.5-4.0 → 100% WR (muestra chica, mantener amplio)
        _odds = bet["odds"]
        _band = SWEET_SPOTS.get(mkt) if _filters_on.get("fuera_de_sweet_spot", True) else None
        if _band and not (_band[0] <= _odds <= _band[1]):
            _propose(bet, P.CUOTA_FUERA_DE_RANGO)
            continue

        # ── Edge mínimo dinámico (Mejora #3 — por mercado) ──────
        # Usar `edge_market` (prob - implied) — el verdadero edge.
        # `edge` (= edge_ev) infla con odds altas y rompe filtros.
        _edge_real = bet.get("edge_market", bet["edge"])

        # 1) Threshold base por mercado (Mejora #3)
        # FIX 11-may-26: para mercados AH parametrizados (`ah_home_-0.5`,
        # `ah_away_-1.0`, etc.), el lookup directo en MIN_EDGE_BY_MARKET
        # FALLABA (el dict tiene `ah_home_fav` no `ah_home_-0.5`) y caía
        # al default 0.05. Esto dejó pasar 41 ah_fav bets en 90d con
        # edge=5-12% que en realidad tenían win rate 27%. Ahora hacemos
        # fallback al grupo AH (ah_home_fav/pk/dog) antes del default.
        _min_edge = MIN_EDGE_BY_MARKET.get(mkt)
        if _min_edge is None:
            grp = _ah_group(mkt)
            if grp is not None:
                _min_edge = MIN_EDGE_BY_MARKET.get(grp, MIN_EDGE)
            else:
                _min_edge = MIN_EDGE

        # 2) Bump por liga problemática (Italia, MLS, Ligue 1)
        if _league in TOUGH_LEAGUES and _filters_on.get("liga_dura", True):
            _min_edge = max(_min_edge, 0.07)

        # 2b) Bump por liquidez de bookmakers.
        # Con pocas casas el consenso está mal estimado y el vig es más
        # alto — el mismo "edge" es más ruido. <6 books → +2pt, <8 → +1pt.
        if bk_count is not None and not _is_paper:
            if bk_count < 6:
                _min_edge = max(_min_edge, _min_edge + 0.02)
            elif bk_count < 8:
                _min_edge = max(_min_edge, _min_edge + 0.01)

        # 3) Bump midweek — no aplica a paper (WC juega cualquier día)
        if _midweek and not _is_paper:
            _min_edge *= 1.4

        if _edge_real < _min_edge:
            _propose(bet, P.VENTAJA_CORTA)
            continue

        # 4) Techo de desvío del modelo (A1/R9, ronda 6). El piso de edge
        # obliga al modelo a desviarse; este techo evita que se desvíe
        # MÁS de la región donde la arquitectura anclada está medida
        # (ver derivación en MAX_MODEL_DEVIATION). Sin desvío medido
        # (mercado sin precio de referencia) no hay apuesta.
        _dev = _model_deviation.get(mkt)
        if _dev is None or _dev > MAX_MODEL_DEVIATION:
            _propose(bet, P.DESVIO)
            continue

        # MAX_ODDS: en paper usamos 6.0 para capturar underdogs del Mundial
        # (ej. France @5.35 sería bloqueada con el límite de clubes de 3.80)
        _max_odds = 6.0 if _is_paper else MAX_ODDS
        if bet["odds"] > _max_odds:
            _propose(bet, P.CUOTA_ALTA)
            continue

        # ── Filtro de contradicción ───────────────────────────────
        # Si ya apostamos en un grupo, no apostar en el mismo grupo
        group = _exclusive_group(mkt)
        if group and group in groups_used:
            _propose(bet, P.EXCLUYENTE)
            continue

        # MEJORA #14: pasar market+league para que kelly_stake module la
        # fracción según el CLV histórico (ver _adjusted_kelly_fraction).
        stake = kelly_stake(
            bet["probability"], bet["odds"],
            bankroll=current_bankroll,
            market=mkt,
            league=_league,
        )

        # ── STAKES POR CONFIANZA (Constantinou 2013) ────────────────
        # El Kalman expone la incertidumbre del rating: menos partidos
        # observados → menos confianza → stake reducido (0.61-0.73x).
        _unc = ((home_form.get("uncertainty") or 0.27)
                + (away_form.get("uncertainty") or 0.27)) / 2
        _conf = max(0.0, min(1.0, 1.0 - _unc / 0.5))
        stake = round(stake * (0.55 + 0.45 * _conf), 2)

        # ── DECISION LOG ─────────────────────────────────────────────
        # Snapshot del contexto completo en el momento de la decisión.
        # Permite autopsia: cuando una bet pierde, saber QUÉ señales
        # estaban activas y con qué versión de calibración/modelo se
        # generó. Congela las odds vistas (para medir slippage después).
        try:
            import json as _json
            from datetime import datetime as _dt, timezone as _tz
            _decision_log = {
                "model": {
                    "lambda_home": round(float(lambda_home), 3),
                    "lambda_away": round(float(lambda_away), 3),
                    "p_home": round(float(home_win), 4),
                    "p_draw": round(float(draw), 4),
                    "p_away": round(float(away_win), 4),
                    "mc_agreement": float(mc_agreement),
                    "confidence": round(float(confidence), 3),
                    "mle_weight": _mle_w,
                    "mle_converged": DC_CONVERGED,
                    "dc_rho_global": DC_RHO_GLOBAL,
                    "dc_rho_score": DC_RHO_SCORE,
                    "btts_shrink": BTTS_SHRINK,
                    "league_factors_version": LEAGUE_FACTORS_VERSION,
                    "goal_level": round(L.goal_level, 3) if getattr(L, "goal_level", None) else None,
                    "fit_fingerprint": DC_FIT_FINGERPRINT,
                    "mle_final_grad": DC_FINAL_GRAD,
                    "kalman_confidence": round(_conf, 3),
                    "shades": _shades_applied,
                    "anchored": sorted(_anchored_markets),
                    "anchor_model_weight": _anchor_w_by_family,
                    "shade_scale": _shade_scale_by_family,
                    "xg_source": _xg_source,
                    # sesgo por lado descontado (side_bias), cambio en el 1X2
                    "side_bias": {k: round(float(v), 4) for k, v in
                                  (getattr(M, "side_bias_shift", None) or {}).items()},
                },
                "signals": {
                    "xg_used": bool(home_xg and away_xg),
                    "motivation": [home_motiv, away_motiv],
                    "rest_days": [home_cong.get("days_rest"), away_cong.get("days_rest")],
                    "fatigued": bool(home_cong.get("is_fatigued") or away_cong.get("is_fatigued")),
                    "weather_mult": round(float(weather_mult), 3),
                    "corners_lambda": (corners_prediction or {}).get("lambda_total"),
                    "cards_lambda": (cards_prediction or {}).get("lambda_total"),
                    "form_matches": [home_form.get("matches"), away_form.get("matches")],
                },
                "market_ctx": {
                    "bookmakers": bk_count,
                    "spread_pct": spread_pct,
                    "soft_line": bool(soft_line_detected),
                    # Pinnacle sin margen al apostar (solo mide; su cierre
                    # queda en bets_history.pin_close_prob)
                    "pin_prob": pinnacle_prob(bet["market"], row),
                },
                "meta": {
                    "generated_at": _dt.now(_tz.utc).isoformat(),
                    "calibration_updated_at": (cal_factors or {}).get("updated_at"),
                    "anchor_updated_at": anchor_state.get("updated_at"),
                    "model_version": MODEL_VERSION,
                    "sha": os.environ.get("GITHUB_SHA", "local"),
                },
            }
            _decision_log = _json.dumps(_decision_log, ensure_ascii=False, default=str)
        except Exception:
            _decision_log = None

        selected.append({
            "match":       f"{home} vs {away}",
            "match_date":  date,
            "league":      _row_league_of(row),
            "market":      bet["market"],
            "probability": bet["probability"],
            "odds":        bet["odds"],
            # Guardamos `edge_market` (verdadero edge vs línea) en lugar
            # de `edge_ev`. A partir de 04-may-26 bets_history.edge mide
            # `prob - implied`, no `(prob*odds)-1` (que era inflado).
            "edge":        bet.get("edge_market", bet["edge"]),
            "stake":       stake,
            "decision_log": _decision_log
        })
        _propose(bet, P.APOSTADA, stake=stake)

        match_bets_count += 1
        if group:
            groups_used.add(group)

    return selected


def _resolve_dc_rho():
    """
    rho de Dixon-Coles para la matriz de marcadores, con histéresis, y la
    huella del último fit. Devuelve (DC_RHO_GLOBAL, DC_CONVERGED,
    DC_FIT_FINGERPRINT, DC_FINAL_GRAD); DC_RHO_GLOBAL=None → Poisson cruda.
    """
    # MEJORA #3 (06-may-26): cargar rho de DC para corregir matriz score.
    # rho es el parámetro tau de Dixon-Coles. SOLO se aplica si el fit
    # detectó señal (|rho| > 0.02). Si el fit dejó rho=0 (corner solution
    # del optimizador), aplicar un -0.13 empírico podría EMPEORAR el modelo
    # en este dataset — mejor mantener Poisson cruda y dejar que la
    # calibración por mercado (Mejora #1+#2) corrija el bias residual.
    DC_CONVERGED = False
    DC_FIT_FINGERPRINT = None
    DC_FINAL_GRAD = None
    try:
        from src.models.dc_mle_fitter import _load_params as _load_dc_params
        _dc_params  = _load_dc_params() or {}
        # E3/R13 (ronda 10): viaja al decision_log para separar cohortes —
        # hoy cambiaron dos cosas a la vez (blend MLE 0→55% y BTTS pasa de
        # Poisson cruda a tau-correction). Sin bandera, una movida de CLV de
        # BTTS no sería atribuible.
        DC_CONVERGED = bool(_dc_params.get("converged", False))
        _rho_fit    = float(_dc_params.get("rho", 0.0) or 0.0)
        # F1 (ronda 11): mle_converged es constante False y no segmenta.
        # La huella real del fit es CUÁNDO se ajustó y qué tan lejos de
        # estacionario quedó — sin ella, cada refit semanal produce un
        # modelo materialmente distinto y las semanas son indistinguibles.
        DC_FIT_FINGERPRINT = f"{_dc_params.get('fitted_at', '?')}|g{_dc_params.get('final_grad_max', '?')}"
        DC_FINAL_GRAD = _dc_params.get("final_grad_max")
        # F2 (ronda 11): histéresis. rho es tan inestable como home_adv
        # (mismo fit, mismo presupuesto); una puerta binaria en 0.02 cambiaría
        # el pricing de BTTS de modelo completo por ruido de un refit.
        # Enciende con |rho| > 0.03, apaga solo bajo 0.015; entre ambas, manda
        # el estado anterior (leído del histórico de fits).
        _prev_rho = _previous_fit_rho()
        if abs(_rho_fit) > 0.03:
            DC_RHO_GLOBAL = _rho_fit
            print(f"🔧 DC rho={DC_RHO_GLOBAL:+.3f} (tau ACTIVADA, >0.03)")
        elif abs(_rho_fit) < 0.015 or _prev_rho is None:
            DC_RHO_GLOBAL = None
            print(f"🔧 DC rho fitteado={_rho_fit:+.3f} ≈0 → BTTS usa Poisson cruda")
            print("   (calibración por mercado corrige bias residual)")
        else:
            # zona de histéresis: estado anterior
            if abs(_prev_rho) >= 0.015:
                DC_RHO_GLOBAL = _rho_fit
                print(f"🔧 DC rho={DC_RHO_GLOBAL:+.3f} (histéresis: tau sigue activa, prev={_prev_rho:+.3f})")
            else:
                DC_RHO_GLOBAL = None
                print(f"🔧 DC rho={_rho_fit:+.3f} (histéresis: tau sigue apagada, prev={_prev_rho:+.3f})")
    except Exception as _e:
        DC_RHO_GLOBAL = None
        log.warning(f"⚠️  DC rho no disponible ({_e}) → Poisson cruda")
    return DC_RHO_GLOBAL, DC_CONVERGED, DC_FIT_FINGERPRINT, DC_FINAL_GRAD


def _apply_portfolio_limits(all_bets: list, current_bankroll: float) -> list:
    """
    Límites de la cartera del slate antes de guardar: ajuste por correlación
    (1/√n por partido), fuera las sospechosas (edge en el tope o prob > 2x la
    implícita), exposición ≤ 15% del bankroll con penalización al mercado
    dominante, y tope ACUMULADO por fecha contando lo ya pendiente.
    Devuelve la lista final (puede quitar bets).
    """
    # =========================
    # PORTFOLIO EXPOSURE
    # =========================
    # Antes de guardar, verifica que el stake total no exceda límites seguros
    # y que no haya concentración excesiva en un solo tipo de mercado.
    #
    # Límites:
    #   - Stake total <= 15% del bankroll (protección de ruina)
    #   - Un mercado no puede representar > 50% del stake total (diversificación)
    #   - Si se viola algún límite → escalar stakes proporcionalmente

    # =========================
    # CORRELACIÓN POR PARTIDO
    # =========================
    # Cuando tenemos 2+ apuestas en el mismo partido, no son independientes:
    # si Botafogo gana 3-0 ambas ganan juntas; si pierde 0-1 ambas pierden.
    # Aplicamos factor 1/sqrt(n) por apuesta para reducir la sobreexposición
    # sin eliminar las apuestas correladas (que sí tienen valor individual).
    #
    # Factor:  1 apuesta → 100%  |  2 apuestas → 71% c/u  |  3 → 58% c/u

    match_counts = Counter(b["match"] for b in all_bets)
    corr_adjusted = 0
    for b in all_bets:
        n = match_counts[b["match"]]
        if n > 1:
            factor = 1.0 / (n ** 0.5)
            b["stake"] = round(b["stake"] * factor, 2)
            corr_adjusted += 1

    if corr_adjusted:
        print(f"\n🔗 Correlacion ajustada: {corr_adjusted} bets en partidos con apuestas multiples")
        for match, n in match_counts.items():
            if n > 1:
                factor = round(1.0 / (n ** 0.5) * 100)
                print(f"   {match}  ({n} bets → {factor}% stake c/u)")

    # =========================
    # CAMBIO A: FILTRO SOSPECHOSAS
    # =========================
    # Elimina bets donde el edge llegó al tope artificial del modelo (0.499)
    # o donde la prob del modelo es > 2x la probabilidad implícita del mercado.
    # Estas bets casi siempre pierden porque no hay datos reales detrás.

    suspicious_removed = 0
    clean_bets = []
    for b in all_bets:
        odds           = float(b.get("odds", 0))
        prob           = float(b.get("probability", 0))
        edge           = float(b.get("edge", 0))
        market_implied = 1.0 / odds if odds > 0 else 0
        if edge >= MAX_RELIABLE_EDGE:
            suspicious_removed += 1
            continue
        if market_implied > 0 and prob > MAX_PROB_RATIO * market_implied:
            suspicious_removed += 1
            continue
        clean_bets.append(b)
    all_bets = clean_bets
    if suspicious_removed:
        print(f"🚫 Sospechosas eliminadas:  {suspicious_removed}")

    if all_bets and current_bankroll > 0:
        total_stake = sum(b["stake"] for b in all_bets)
        max_total   = current_bankroll * 0.15

        # ── Concentración por mercado ─────────────────────────────────────
        market_stakes: dict[str, float] = {}
        for b in all_bets:
            mkt = b["market"]
            market_stakes[mkt] = market_stakes.get(mkt, 0) + b["stake"]

        dominant_mkt   = max(market_stakes, key=market_stakes.get)
        dominant_stake = market_stakes[dominant_mkt]
        concentration  = dominant_stake / total_stake if total_stake > 0 else 0

        # ── Calcular factor de escala ─────────────────────────────────────
        scale = 1.0

        if total_stake > max_total:
            scale = min(scale, max_total / total_stake)

        if concentration > 0.60 and total_stake > 5:
            # Penalizar el mercado dominante para reducir concentración
            penalty = 0.75
            for b in all_bets:
                if b["market"] == dominant_mkt:
                    b["stake"] = round(b["stake"] * penalty, 2)
            total_stake = sum(b["stake"] for b in all_bets)
            if total_stake > max_total:
                scale = min(scale, max_total / total_stake)

        if scale < 1.0:
            for b in all_bets:
                b["stake"] = round(b["stake"] * scale, 2)
            print(
                f"\n⚖️  Portfolio ajustado: stake total {total_stake:.2f}u → "
                f"{sum(b['stake'] for b in all_bets):.2f}u  "
                f"(máx {max_total:.2f}u = 15% bankroll)"
            )

        if concentration > 0.50:
            print(
                f"  📊 Concentración {dominant_mkt}: {concentration*100:.0f}% del portfolio"
            )

        # ── Cap de exposición ACUMULADA por slate (fecha de partido) ──────
        # El cap de arriba es por-run; los runs morning/evening/pre_kickoff
        # del mismo día suman. Restamos lo ya comprometido (pending) en cada
        # fecha y escalamos solo las bets que superan el 15% del bankroll.
        try:
            _pending = pd.read_sql(
                _sql_text("""
                    SELECT match_date::date AS d, COALESCE(SUM(stake), 0) AS s
                    FROM bets_history
                    WHERE result = 'pending'
                    GROUP BY 1
                """),
                engine,
            )
            _pending_by_date = {
                str(r["d"]): float(r["s"]) for _, r in _pending.iterrows()
            }
            _by_date: dict = {}
            for b in all_bets:
                _d = str(b.get("match_date", ""))[:10]
                _by_date.setdefault(_d, []).append(b)
            for _d, _bets_d in _by_date.items():
                _allowance = current_bankroll * 0.15 - _pending_by_date.get(_d, 0.0)
                _new_stake = sum(b["stake"] for b in _bets_d)
                if _allowance <= 0 or _new_stake > _allowance:
                    _scale_d = max(0.0, _allowance / _new_stake) if _new_stake > 0 else 0.0
                    for b in _bets_d:
                        b["stake"] = round(b["stake"] * _scale_d, 2)
                    print(
                        f"  🛡️  Cap slate {_d}: {_new_stake:.2f}u nuevos → "
                        f"{sum(b['stake'] for b in _bets_d):.2f}u "
                        f"(ya comprometido: {_pending_by_date.get(_d, 0.0):.2f}u)"
                    )
        except Exception as _e:
            # Sin acceso a DB, el cap por-run de arriba sigue protegiendo
            log.warning(f"  ⚠️  Cap por slate omitido (sin DB): {_e}")

        print(
            f"\n💼 Portfolio: {len(all_bets)} bets | "
            f"Stake total: {sum(b['stake'] for b in all_bets):.2f}u | "
            f"Bankroll: {current_bankroll:.2f}u | "
            f"Exposición: {sum(b['stake'] for b in all_bets)/current_bankroll*100:.1f}%"
        )

    return all_bets


LAST_RUN_SUMMARY: dict = {}   # resumen de la última corrida (observabilidad / ensayo)


def run_prediction_pipeline(dry_run: bool = False):
    """
    dry_run=True (modo ENSAYO): hace exactamente el mismo cálculo contra los
    datos reales pero no escribe apuestas, shadow ni papel y no manda
    Telegram. Sirve para validar un cambio sobre producción antes de
    desplegarlo (db_smoke_test lo corre sobre la rama).
    """

    print("\nRUNNING PREDICTION PIPELINE\n")
    if dry_run:
        print("🧪 MODO ENSAYO: se calcula todo; no se guarda ni se notifica nada\n")

    # ── Bankroll real para Kelly Criterion ────────────────────────────────
    # Asegura que la tabla existe y usa el balance actual.
    # Si nunca se inicializó, usa INITIAL_BANKROLL de settings.py.
    ensure_bankroll_schema()
    current_bankroll = get_current_bankroll()
    print(f"💰 Bankroll actual: {current_bankroll:.2f} unidades")

    # ── Circuit Breaker: si el bankroll es < 10u, detener apuestas ────────
    if current_bankroll < CIRCUIT_BREAKER_THRESHOLD:
        print(f"🚨 CIRCUIT BREAKER ACTIVADO: bankroll ({current_bankroll:.2f}u) "
              f"< umbral ({CIRCUIT_BREAKER_THRESHOLD}u)")
        print("   ⛔ No se generarán apuestas hasta que se recargue el bankroll.")
        LAST_RUN_SUMMARY.clear()
        LAST_RUN_SUMMARY.update({"circuit_breaker": True, "dry_run": dry_run})
        if dry_run:
            return
        try:
            from scripts.notify_telegram import send_message
            from src.models.bankroll_manager import get_bankroll_stats
            stats = get_bankroll_stats()
            send_message(
                f"🚨 <b>CIRCUIT BREAKER ACTIVADO</b>\n\n"
                f"Bankroll actual: <b>{current_bankroll:.2f}u</b>\n"
                f"Umbral mínimo: {CIRCUIT_BREAKER_THRESHOLD}u\n"
                f"Drawdown desde pico: {stats['drawdown_pct']:.1f}%\n\n"
                f"⛔ Apuestas pausadas automáticamente.\n"
                f"Recarga el bankroll o espera resultados pendientes."
            )
        except Exception as e:
            # Si Telegram cae no rompemos el pipeline, pero AVISAMOS al log:
            # antes este bloque silenciaba el alert de circuit breaker —
            # podías quedarte sin enterar de que el bankroll cruzó el umbral.
            log.warning(f"⚠️  Circuit breaker activo pero NO se pudo notificar a Telegram: {e}")
        return

    # ── Factores de calibración (Brier) ───────────────────────────────────
    # Corrigen el sesgo sistemático del modelo (sobreconfianza / subconfianza)
    # Si el archivo no existe aún, usa factores neutros (1.0 = sin ajuste)
    cal_factors = load_calibration_factors()
    cal_active  = any(
        isinstance(v, dict) and v.get("n_bets", 0) >= MIN_BETS_FOR_CALIBRATION
        for k, v in cal_factors.items()
        if k not in ("updated_at", "window_days", "by_league")
    )
    if cal_active:
        n_calibrated = sum(
            1 for k, v in cal_factors.items()
            if isinstance(v, dict) and v.get("n_bets", 0) >= MIN_BETS_FOR_CALIBRATION
            and k not in ("updated_at", "window_days", "by_league")
        )
        print(f"📐 Factores de calibración activos ({n_calibrated} mercados, "
              f"min_bets={MIN_BETS_FOR_CALIBRATION})")
    else:
        print(f"📐 Calibración: datos insuficientes (< {MIN_BETS_FOR_CALIBRATION} bets), "
              f"usando factores neutros")

    # ── Parámetros MLE Dixon-Coles ─────────────────────────────────────────
    # Si existen parámetros ajustados recientes (<= 8 días), los usa.
    # El ajuste se hace en el modo weekly (lunes 7AM).
    mle_fresh = is_params_fresh(max_age_days=8)
    if mle_fresh:
        print("🔧 Parámetros DC-MLE cargados (ajuste reciente)")
    else:
        print("🔧 DC-MLE: sin parámetros frescos, usando solo forma actual")

    # MEJORA #3 (06-may-26) + F1/F2 (ronda 11): rho de DC con histéresis
    # y huella del fit — ver _resolve_dc_rho.
    DC_RHO_GLOBAL, DC_CONVERGED, DC_FIT_FINGERPRINT, DC_FINAL_GRAD = _resolve_dc_rho()

    # I1 (ronda 14): UN solo rho para la matriz de marcadores — 1x2, HT, AH
    # y DNB valoran con la misma matriz. Antes: 1x2 con rho=-0.13 de la
    # literatura y AH Poisson pura → el mismo suceso (AH -0.5 local ==
    # victoria local) tenía dos precios (1.6pp) y sesgaba la selección.
    DC_RHO_SCORE = DC_RHO_GLOBAL if DC_RHO_GLOBAL is not None else RHO_DC_LITERATURE

    # ── Estado aprendido (weekly → DB) ─────────────────────────────────────
    learned = load_learned_state()
    blocked_markets = _BLOCKED_MARKETS | set(learned["blocked_markets"])
    blocked_leagues = BLOCKED_LEAGUES | set(learned["blocked_leagues"])
    reactivated     = set(learned["reactivated"])
    anchor_state    = learned["anchor"] or {}
    shade_state     = learned.get("shades") or {}
    side_bias_state = learned.get("side_bias") or {}
    # Filtros y horario aprendidos (19-oct-26). Sin estado: filtros prendidos
    # y ningún horario bloqueado, que es lo de antes.
    from src.models.filter_learner import FILTERS
    filters_on      = {n: bool((learned.get("filters") or {}).get(n, True)) for n in FILTERS}
    timing_blocked  = set(learned.get("timing_blocked") or ())
    if not all(filters_on.values()):
        print("🎛️ Filtros apagados por evidencia: "
              + ", ".join(n for n, on in filters_on.items() if not on))
    if timing_blocked:
        print(f"⏱️ Horarios sin dinero real (pierden contra el cierre de Pinnacle): "
              f"{sorted(timing_blocked)}")
    if any(side_bias_state.get(s) for s in ("home", "draw", "away", "over25", "btts")):
        print("⚖️ Sesgo descontado (global; cada región tiene el suyo): " + ", ".join(
            f"{s}={(side_bias_state.get(s) or 0) * 100:+.1f}pt" for s in ("home", "draw", "away", "over25", "btts"))
            + f" · regiones: {sorted(side_bias_state.get('regions') or {})}")
    if learned["blocked_markets"]:
        print(f"🚦 Mercados bloqueados por CLV gate: {sorted(learned['blocked_markets'])}")
    if learned["blocked_leagues"]:
        print(f"🚦 Ligas bloqueadas por CLV gate: {sorted(learned['blocked_leagues'])}")
    if reactivated:
        print(f"🔁 Reactivados por evidencia shadow: {sorted(reactivated)}")
    _fams = (anchor_state.get("families") or {})
    if _fams:
        print("⚓ Peso del modelo aprendido: " + ", ".join(
            f"{f}={n.get('weight', 0):.0%}" for f, n in _fams.items()))
    else:
        print("⚓ Peso del modelo: prior 35% (aún sin estado aprendido)")
    _scales = {f: family_scale(f, shade_state) for f in ANCHOR_FAMILIES}
    if any(s != 1.0 for s in _scales.values()):
        print("🎚️ Escala de los ajustes manuales: " + ", ".join(
            f"{f}={s:.0%}" for f, s in _scales.items()))
    else:
        print("🎚️ Ajustes manuales: escala 100% (sin evidencia para moverla)")

    elo = compute_elo()
    # Un Elo NaN no falla: el ensemble lo descarta sin avisar (22-oct-26, 107
    # equipos así por dos partidos sin marcador). Que llegue a Telegram.
    _bad_elo = [t for t, v in elo.items() if pd.isna(v)]
    if _bad_elo:
        log.error(f"❌ Elo inválido (NaN) en {len(_bad_elo)} equipos ({', '.join(sorted(_bad_elo)[:3])}…): "
                  f"el modelo no usa el Elo en sus partidos")

    # DISTINCT ON dedup: cuando un partido tiene 2 rows en upcoming_matches
    # (típicamente un row stale con match_date vieja + uno nuevo con la fecha
    # corregida), nos quedamos con el más reciente por updated_at. Esto evita
    # generar predicciones sobre datos desactualizados — bug detectado el
    # 8-may-2026 con Talleres/Belgrano y otros 10 partidos AR/PT/EPL.
    df = pd.read_sql("""
        SELECT * FROM (
            SELECT DISTINCT ON (home_team_norm, away_team_norm, sport_key) *
            FROM upcoming_matches
            WHERE match_date::timestamp BETWEEN NOW() + INTERVAL '1 hour'
                         AND NOW() + INTERVAL '3 days'
            ORDER BY home_team_norm, away_team_norm, sport_key,
                     updated_at DESC NULLS LAST
        ) t
        ORDER BY match_date
    """, engine)
    df = only_fetched_leagues(df)

    total_matches = len(df)
    print(f"📊 Matches encontrados: {total_matches}")

    if df.empty:
        LAST_RUN_SUMMARY.clear()
        LAST_RUN_SUMMARY.update({"dry_run": dry_run, "matches": 0, "failed_matches": 0,
                                 "bets": 0, "paper_bets": 0, "shadow": 0, "markets": {}})
        if not dry_run:
            # 11-nov-26 (fecha FIFA, ningún partido en los próximos 3 días): sin
            # esto la corrida no dejaba rastro y los chequeos avisaban cada noche
            # "program_picks sin actualizar" y "la última corrida es de hace 52 h".
            # Queda dicho que corrió y no había qué analizar (output_checks.analysis_idle)
            try:
                from src.utils.model_state import save_state
                save_state("pipeline_coverage", {"evaluated": 0, "idle": True, "problems": [],
                                                 "at": pd.Timestamp.now(tz="UTC").isoformat()}, history=False)
            except Exception as e:
                log.warning(f"⚠️  Cobertura de la corrida no guardada: {type(e).__name__}")
        return

    all_bets = []
    # B2 (ronda 7): candidatas rechazadas con precio real — se registran en
    # shadow_bets para medir CLV por banda de desvío SIN apostar. Responde
    # si la ventana apostable [MIN_EDGE→desvío, MAX_MODEL_DEVIATION] está en
    # el lado correcto (ver docs/historial/AUDITORIA_RONDA7.md §3).
    shadow_records: list = []
    # 1X2 crudo del modelo vs Pinnacle en CADA partido con precio de Pinnacle
    # (no solo candidatas): de aquí aprende src/models/side_bias.py.
    model_sharp_records: list = []
    skipped_records: list = []
    # Contadores del resumen (antes 14 variables nonlocal).
    stats = Counter()
    # Cada apuesta evaluada con su decisión (src/models/proposals.py, 12-oct-26)
    proposals: list = []


    # Contexto compartido por las etapas de cada partido
    ctx = SimpleNamespace(
        elo=elo,
        mle_fresh=mle_fresh,
        cal_active=cal_active,
        cal_factors=cal_factors,
        anchor_state=anchor_state,
        shade_state=shade_state,
        side_bias=side_bias_state,
        DC_RHO_SCORE=DC_RHO_SCORE,
        DC_RHO_GLOBAL=DC_RHO_GLOBAL,
        DC_CONVERGED=DC_CONVERGED,
        DC_FIT_FINGERPRINT=DC_FIT_FINGERPRINT,
        DC_FINAL_GRAD=DC_FINAL_GRAD,
        blocked_markets=blocked_markets,
        blocked_leagues=blocked_leagues,
        reactivated=reactivated,
        filters_on=filters_on,
        timing_blocked=timing_blocked,
        current_bankroll=current_bankroll,
        hist_counts=_safe_history_counts(),
        clubelo=_safe_clubelo(df),
        league_goals=_safe_league_goals(df),
    )

    # =========================
    # LOOP MATCHES
    # =========================

    # Aislamiento por partido: una fila con datos corruptos ya no tumba el
    # slate completo (pasó el 10-sep-26 con int(NaN) en corners_line). Cada
    # partido se evalúa en su propio try; el fallo queda en el log con su
    # traceback y el resto del slate sigue.
    def _skip(row):
        # el análisis anterior de este partido deja de valer (side_bias.mark_skipped)
        skipped_records.append({"match": f"{normalize_team(row.home_team)} vs {normalize_team(row.away_team)}",
                                "match_date": row.match_date})

    def _evaluate_match(row):
        T = _stage_team_strengths(row, stats)
        if T is None:
            _skip(row)
            return
        L = _stage_lambdas(row, T, ctx, stats)
        low = getattr(T, "low_history", None)
        if not getattr(L, "dc_ok", True):
            stats['no_dc'] += 1
            print(f"  Sin Dixon-Coles confiable: {T.home} vs {T.away} (peso {L.mle_w:.0%}) — solo pick informativo")
            low = low or (f"Dixon-Coles al {L.mle_w:.0%}: algún equipo tiene menos de "
                          f"{DC_WEIGHT_BY_HISTORY[1][0]} partidos en la base")
        if low:
            # Poca historia (24-oct-26, a pedido del dueño): el modelo no es
            # confiable para apostar, pero el pick se ve con su motivo. Se
            # registra marcado (model_vs_sharp.low_history) y no entra a las
            # apuestas, la sombra, las propuestas ni el aprendizaje del sesgo.
            M, _Q = _stage_model_probabilities(row, T, L, ctx, stats)
            n_before = len(model_sharp_records)
            _stage_side_bias(row, T, M, ctx, model_sharp_records, L, low_history=low)
            if len(model_sharp_records) == n_before:
                _skip(row)          # sin Pinnacle no se registra: que no quede el análisis viejo
            return
        M, Q = _stage_model_probabilities(row, T, L, ctx, stats)
        stats['evaluated'] += 1
        _stage_side_bias(row, T, M, ctx, model_sharp_records, L)
        market_probs, market_probs_raw = _stage_market_probabilities(row, Q, M.p_ah_home)
        probabilities, model_deviation, signed_deviation = _stage_blend(
            M.model_probs, market_probs, market_probs_raw)
        odds = _stage_quote_table(row, Q, M.p_ah_home, L.shots_prediction)
        F = _stage_final_probabilities(row, T, L, probabilities, market_probs, odds, ctx)
        shadow_records.extend(_stage_shadow_sweep(
            row, T, F, market_probs, market_probs_raw, signed_deviation, odds, stats))
        C = _stage_market_context(row, T, M.confidence, stats)
        if C is None:
            return
        bets = _stage_candidates(F.clean_probabilities, odds, C.line, C.confidence,
                                 T.home, T.away, stats)
        if not bets:
            return
        all_bets.extend(_stage_select_bets(bets, row, ctx, T, L, M, F, C, model_deviation, stats,
                                           proposals))


    failed_matches: list = []
    for _, row in df.iterrows():
        try:
            _evaluate_match(row)
        except Exception as _match_err:
            failed_matches.append(f"{row.get('home_team')} vs {row.get('away_team')}")
            log.error(f"❌ Partido omitido por error: {failed_matches[-1]} — "
                  f"{type(_match_err).__name__}: {_match_err}")
            traceback.print_exc()

    if failed_matches:
        # Todos fallaron → error sistémico (una feature rota, esquema de DB
        # cambiado): se relanza para que el paso quede FALLIDO y el
        # orchestrator alerte, en vez de mandar "sin value bets".
        if len(failed_matches) == total_matches:
            raise RuntimeError(
                f"Los {total_matches} partidos fallaron al evaluarse — "
                f"error sistémico, ver tracebacks arriba")
        # Fallo parcial: el slate sigue, pero el usuario se entera.
        try:
            if dry_run:
                raise RuntimeError("modo ensayo: sin Telegram")
            from scripts.notify_telegram import send_message
            send_message(
                f"⚠️ <b>Predicciones parciales</b>\n\n"
                f"{len(failed_matches)} de {total_matches} partidos se omitieron por error:\n"
                + "\n".join(f"• {m}" for m in failed_matches[:10])
                + "\n\nEl resto del slate se evaluó normal. Revisa el log del run."
            )
        except Exception as e:
            log.warning(f"⚠️  No se pudo avisar por Telegram de los partidos omitidos: {e}")

    # =========================
    # DEBUG
    # =========================

    # Saltar algunos es lo esperado (ascendidos, segundas, ligas sin fit: ~1
    # de cada 5); casi todos es que el weekly dejó parámetros incompletos.
    if stats['no_dc'] >= 5 and stats['no_dc'] > 0.4 * total_matches:
        log.error(f"❌ {stats['no_dc']} de {total_matches} partidos sin Dixon-Coles confiable "
                  f"y no evaluados — revisar el ajuste DC-MLE del weekly")

    print("\n📊 DEBUG SUMMARY")
    print("Partidos con error: ", len(failed_matches))
    print("Sin odds:           ", stats['skipped_no_odds'])
    print("Historia corta:     ", stats['thin_history'])
    print("Sin Dixon-Coles:    ", stats['no_dc'])
    print("Entre ligas (Elo):  ", stats['clubelo'])
    print("Fallback usados:    ", stats['fallback_used'])
    print("Ligas con tiros:    ", stats['with_shots'])
    print("xG proxy usado:     ", stats['xg_used'])
    print("Corners model:      ", stats['corners_used'])
    print("Shots model:        ", stats['shots_used'])
    print("Fatiga detectada:   ", stats['fatigued_teams'])
    from config.settings import WEATHER_API_KEY as _wkey
    print("Weather ajustado:   ", stats['weather_adjusted'] if _wkey else "apagado (sin WEATHER_API_KEY)")
    print("MC divergio:        ", stats['mc_diverged'])
    print("Sharp confirmados:  ", stats['sharp_confirmed'])
    print("Sharp rechazados:   ", stats['sharp_rejected'])
    print("Bets generadas:     ", len(all_bets))

    if all_bets:
        print("\n  Signals: DC + ELO + Form(venue) + MC + Corners + Shots + Congestion + Weather")

    if all_bets:
        ranked = rank_bets(all_bets)

        print("\n🔥 BEST BETS\n")

        for _, bet in ranked.head(10).iterrows():
            print(
                bet["match"],
                "|", bet["market"],
                "| edge:", round(bet["edge"], 3),
                "| odds:", bet["odds"],
                "| stake:", round(bet["stake"], 2)
            )

    # Límites de cartera: correlación, sospechosas, exposición, concentración
    # y tope por slate — ver _apply_portfolio_limits.
    all_bets = _apply_portfolio_limits(all_bets, current_bankroll)

    # =========================
    # PAPER-TRADING SPLIT (Kill-Switch Mundial)
    # =========================
    # Las ligas en PAPER_ONLY_LEAGUES NO entran a bets_history. Su única
    # huella es data/paper_trades.jsonl. Esto garantiza que durante el
    # periodo de validación del Mundial 2026 el modelo pueda predecir sin
    # contaminar bankroll, ROI ni CLV.
    real_bets  = []
    paper_bets = []
    for b in all_bets:
        if b.get("league") in PAPER_ONLY_LEAGUES:
            b["is_paper"] = True
            paper_bets.append(b)
        else:
            b["is_paper"] = False
            real_bets.append(b)

    if paper_bets and not dry_run:
        _persist_paper_bets(paper_bets)
        print(f"\n📝 PAPER-TRADING: {len(paper_bets)} bets de "
              f"{', '.join(sorted(PAPER_ONLY_LEAGUES))} → data/paper_trades.jsonl "
              f"(NO insertadas en bets_history)")

    real_bets = real_bets_with_state(learned, real_bets)
    if dry_run:
        print(f"🧪 ENSAYO: {len(real_bets)} bets y {len(paper_bets)} de papel NO guardadas")
    else:
        save_bets(real_bets)

    # La lista exacta de lo propuesto y su decisión final (apostada o motivo).
    from src.models.proposals import final_decisions, persist_proposals
    proposals = final_decisions(proposals, real_bets, paper_bets)
    if not dry_run:
        persist_proposals(proposals)

    # ── B2/C1 (ronda 8): candidatas no apostadas → shadow_bets ──
    print(f"🌑 Shadow sweep: {stats['shadow_swept']} candidatas barridas en {total_matches} partidos | "
          f"pares con cuota: {stats['sweep_total']} · con referencia: {stats['sweep_ref']} "
          f"({stats['sweep_ref']}/{stats['sweep_total']}) · sobre piso 2pt: {stats['shadow_swept']}")
    if not dry_run:
        persist_shadow_bets(shadow_records)
        try:
            from src.models.side_bias import persist as persist_model_sharp
            n_ms = persist_model_sharp(model_sharp_records)
            print(f"⚖️ Modelo vs Pinnacle: {n_ms} partidos registrados para medir el sesgo por lado")
            from src.models.side_bias import mark_skipped
            done = {(r["match"], str(r["match_date"])) for r in model_sharp_records if r}
            n_sk = mark_skipped([s for s in skipped_records if (s["match"], str(s["match_date"])) not in done])
            if n_sk:
                print(f"⏭️ {n_sk} partidos ya no evaluados: su análisis anterior deja de contar")
        except Exception as e:
            # ERROR, no WARNING: sin estas filas el sesgo por lado no aprende
            # nunca, y un fallo silencioso ya costó semanas (§5, "OK silencioso")
            log.error(f"❌ model_vs_sharp no registrado: {type(e).__name__}: {e}")
        # Lo que sale del modelo tiene sentido (21-oct-26): el xG mal escalado
        # tuvo 3 semanas los goles esperados en el tope sin que nada fallara.
        from src.utils.output_checks import pipeline_invariants
        # (los de poca historia no: están lejos de Pinnacle a propósito)
        for problem in pipeline_invariants([r for r in model_sharp_records if r and not r.get("low_history")]):
            log.error(f"❌ {problem}")
        # Lo que ENTRA al modelo (23-oct-26): una feature que de pronto no
        # aporta en ningún partido (una consulta rota, un nombre que no cuadra)
        # devolvía "sin dato" para todos sin que nada fallara.
        from src.features.soccerdata_feed import is_expired
        from src.utils.output_checks import feature_coverage
        stats['xg_real_expired'] = is_expired()
        coverage_problems = feature_coverage(stats)
        for problem in coverage_problems:
            log.error(f"❌ {problem}")
        # para la auditoría del sistema (scripts/system_audit.py)
        try:
            from src.utils.model_state import save_state
            keys = ("evaluated", "xg_used", "corners_used", "shots_used", "with_shots", "big5",
                    "xg_real_big5", "xg_real_expired", "no_dc", "thin_history", "skipped_no_odds", "clubelo")
            save_state("pipeline_coverage", {**{k: int(stats.get(k, 0)) for k in keys},
                                             "problems": coverage_problems,
                                             "at": pd.Timestamp.now(tz="UTC").isoformat()}, history=False)
        except Exception as e:
            log.warning(f"⚠️  Cobertura de la corrida no guardada: {type(e).__name__}")
    if stats['sharp_no_value'] or stats['sharp_no_ref']:
        print(f"🔒 Filtro Pinnacle: {stats['sharp_no_value']} sin valor frente a Pinnacle · "
              f"{stats['sharp_no_ref']} sin referencia (solo en sombra hasta tener evidencia)")
    if stats['sharp_bad_hour']:
        print(f"⏱️ Horario aprendido: {stats['sharp_bad_hour']} con valor frente a Pinnacle esperan "
              f"una corrida más cercana al partido")

    LAST_RUN_SUMMARY.clear()
    LAST_RUN_SUMMARY.update({
        "dry_run": dry_run, "matches": total_matches, "failed_matches": len(failed_matches),
        "bets": len(real_bets), "paper_bets": len(paper_bets), "shadow": len(shadow_records),
        "markets": dict(Counter(b["market"] for b in all_bets)),
        "proposals": len(proposals),
    })

    # Devolvemos TODAS (real + paper) para que notify_telegram las muestre
    return all_bets


def _persist_paper_bets(paper_bets: list[dict]) -> None:
    """
    Append-only log de bets paper-trading.

    Formato JSONL en data/paper_trades.jsonl. Cada línea es un dict serializable.
    No usa la DB (queremos cero contaminación con datos reales).
    """
    import json
    from pathlib import Path
    from datetime import datetime, timezone

    paper_log = Path(__file__).resolve().parents[2] / "data" / "paper_trades.jsonl"
    paper_log.parent.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(timezone.utc).isoformat()
    try:
        with open(paper_log, "a", encoding="utf-8") as f:
            for b in paper_bets:
                row = {
                    "logged_at":   timestamp,
                    "match":       b.get("match"),
                    "match_date":  str(b.get("match_date", "")),
                    "league":      b.get("league"),
                    "market":      b.get("market"),
                    "probability": float(b.get("probability", 0)),
                    "odds":        float(b.get("odds", 0)),
                    "edge":        float(b.get("edge", 0)),
                    "stake":       float(b.get("stake", 0)),
                }
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception as e:
        # No rompemos el pipeline si el log falla — solo avisamos
        log.warning(f"⚠️  No se pudo escribir paper_trades.jsonl: {e}")