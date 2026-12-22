"""
Dixon-Coles MLE Fitter
======================
Ajusta los parámetros del modelo Dixon-Coles mediante Máxima Verosimilitud (MLE)
sobre los datos históricos de la DB.

¿Por qué es mejor que el enfoque actual?
  Enfoque actual (heurístico):
    lambda_home = attack_home × defense_away × home_adv × tempo
    donde attack/defense = promedios ponderados de goles (no ajustan por rival)

  Dixon-Coles MLE:
    lambda_home = exp(α_home + β_away + γ)
    donde α (ataque) y β (defensa) son ajustados SIMULTÁNEAMENTE para todos
    los equipos minimizando la log-verosimilitud → ajuste automático por calidad
    del rival.

  Diferencia práctica:
    - Liverpool marca 3 vs Norwich (rival débil) → α_liverpool se ajusta poco
    - Liverpool marca 3 vs City (rival fuerte) → α_liverpool sube más
    El enfoque actual no distingue. MLE sí.

Arquitectura:
  1. fit_dc_parameters():  ajusta y guarda en data/dc_params.json
  2. get_dc_lambdas():     carga los parámetros y retorna (λ_home, λ_away)
  3. Integración pipeline: usa lambdas MLE como señal adicional (blend 40%)

El ajuste corre SEMANALMENTE (modo weekly) ya que tarda ~20-60 segundos.
Los resultados se cachean en disco para no recalcular en cada predicción.

Parámetros del modelo:
  α_i : ataque del equipo i  (en log-espacio)
  β_i : defensa del equipo i (en log-espacio; mayor = mejor defensa)
  γ   : ventaja de local (compartida para todos los equipos)
  ρ   : parámetro tau de Dixon-Coles (corrección baja puntuación)

Restricción de identificabilidad: mean(α_i) = 0
"""

import json
import sys
import warnings
from pathlib import Path
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from scipy.optimize import minimize

sys.path.append(str(Path(__file__).parent.parent.parent))

from config.database import engine
from src.utils.log import get_logger

log = get_logger(__name__)

DC_PARAMS_FILE = Path(__file__).parent.parent.parent / "data" / "dc_params.json"
DC_PARAMS_FILE.parent.mkdir(parents=True, exist_ok=True)

# ─── Hiperparámetros del ajuste ───────────────────────────────────────────
# 22-dic-26: 0.006 → 0.002. El modelo olvidaba demasiado rápido: con
# 0.006 (vida media ~115 días) un partido de hace un año pesaba 11% y la fuerza
# de cada equipo salía de unos pocos partidos. Medido semana a semana, sin ver el
# futuro, en 102 mil partidos de 2015-26: con ~1 año de memoria la distancia a
# las casas baja en el ganador y en los goles (docs/07-modelo.md).
DECAY_PER_DAY   = 0.002    # decay temporal — vida media ~1 año (un partido de hace un año pesa 48%)
MIN_MATCHES     = 8        # mínimo de partidos para incluir un equipo en el ajuste
MAX_SEASONS     = 3        # usar solo últimas 3 temporadas (≈ 3 × 365 días)
MAX_ITER        = 2000     # iteraciones máximas del optimizador
# Nota ronda 9: con 22k partidos, L-BFGS-B agotaba las EVALUACIONES de F/G
# (límite interno ~1.5×maxfun antes de maxiter) → converged=False. Se sube
# maxfun explícitamente para no depender del default oculto.
MAX_FUN         = 10000    # evaluaciones máximas de función/gradiente
                           # L-BFGS-B con limited-memory Hessian → ~30s aún con 2000 iters
                           # Necesario para convergencia plena con prior + reg fuerte

# ─── L2 Regularization (Sprint 1 — item #1, 06-may-26) ──────────────────
# El fit anterior tenía REG=0.001 sobre attacks/defenses y NADA sobre rho.
# Síntomas: rho=0.0 (corner solution) — el optimizador se quedaba pegado
# al borde superior por dos razones: (a) `np.clip` mataba el gradiente,
# (b) sin prior, pequeñas variaciones de data movían rho cualquier dirección.
#
# Fixes aplicados:
#   1. Transformación sigmoide de rho → siempre en (-0.5, 0), gradiente fluye.
#   2. Prior bayesiano fuerte sobre rho (PRIOR_RHO=-0.10, REG_RHO=50)
#      → centrado en el valor empírico DC97 (Dixon-Coles 1997).
#   3. L2 sobre teams subido 10x (0.001 → 0.01) para shrinkage efectivo
#      en los 534 equipos (muchos con n<20 partidos).
REG_TEAMS       = 0.001    # L2 sobre attacks/defenses (mismo valor original)
                           # 0.005 y 0.01 sobre-encogían: x0 arranca en zeros
                           # y la reg fuerte impide que los params "alcancen"
                           # su escala natural (std ~0.58) antes que se acabe
                           # MAX_ITER. El L2 estaba aplastando el dynamic range
                           # 3x (std 0.58 → 0.19) → top teams indiferenciables
                           # de mid-tier → Brier individual peor.
                           # Conclusión: el rho era el verdadero problema, NO
                           # la reg de teams. Mantenemos 0.001 (reg suave).
REG_RHO         = 50.0     # L2 sobre desviación de rho del prior (fuerte)
# D1 (ronda 17): prior sobre home_adv — el ÚNICO parámetro sin restricción
# (gradiente 703 vs 5.98 del siguiente; desde zeros deriva a 0.592 = ventaja
# local 1.81×, fuera del rango de las 22 ligas medidas [1.18, 1.47]).
# OFF por defecto en producción hasta decidir en el corte del 20-oct
# (experimento r17: histograma del gradiente con prior, ver docs/historial/DEBATE_R17.md).
HA_PRIOR        = 0.2344   # ln(1.2641) — media de home_adv en 22 ligas medidas
REG_HA          = 0.0      # 0 = OFF; 150 = propuesta D1
PRIOR_RHO       = -0.10    # valor empírico DC97 (~ promedio fútbol europeo)
RHO_BOUND       = 0.5      # |rho| <= 0.5 (límite sano vía sigmoide)

# Backwards-compat: REGULARIZATION antiguo se mapea a REG_TEAMS por si
# algún script externo lo importaba.
REGULARIZATION  = REG_TEAMS

# ─── Blend con el pipeline actual ────────────────────────────────────────
DC_MLE_WEIGHT   = 0.40     # 40% MLE + 60% forma actual → transición suave


def _rho_from_x(x):
    """
    Transforma el parámetro libre x ∈ ℝ a rho ∈ (-0.5, 0) vía sigmoide.
    rho = -RHO_BOUND * sigmoid(x)
    Inversa: x = log(-rho / (RHO_BOUND + rho))   con rho < 0.

    Por qué: el código viejo usaba `np.clip(params[-1], -0.5, 0.0)` directamente
    sobre el parámetro a optimizar. Eso crea un plateau con gradiente nulo
    cuando params[-1] > 0, y SLSQP queda atrapado en rho=0 (corner solution).
    Con sigmoide, rho siempre vive estrictamente dentro del rango y el
    gradiente fluye en todo ℝ.
    """
    # clip estabiliza la exp para evitar overflow en x muy positivos
    x_safe = np.clip(x, -50.0, 50.0)
    return -RHO_BOUND / (1.0 + np.exp(-x_safe))


def _x_from_rho(rho):
    """Inversa de _rho_from_x — usada para inicializar."""
    rho = float(rho)
    if rho >= 0:
        rho = -1e-6
    if rho <= -RHO_BOUND:
        rho = -RHO_BOUND + 1e-6
    return float(np.log(-rho / (RHO_BOUND + rho)))


# ─────────────────────────────────────────────────────────────
# AJUSTE MLE
# ─────────────────────────────────────────────────────────────

def dc_objective(params, h_idx, a_idx, hg, ag, weights, h_adv_mult, n_teams, log_fact):
    """
    −log-verosimilitud penalizada de Dixon-Coles y su gradiente EXACTO.

    Por qué el gradiente (25-sep-26): con ~2,500 parámetros (ataque y
    defensa de ~1,250 equipos), L-BFGS-B aproximaba cada gradiente por
    diferencias finitas — miles de evaluaciones por paso — y agotaba
    MAX_FUN tras unos pocos pasos ("TOTAL NO. OF F,G EVALUATIONS EXCEEDS
    LIMIT", converged=False en TODOS los fits). El "ajuste" semanal solo
    arrastraba el warm-start. Con el gradiente analítico cada paso cuesta
    una evaluación y el óptimo se alcanza de verdad.

    log λ_h = a[h] + d[a] + home_adv·(1 − neutral),  log λ_a = a[a] + d[h]
    ρ = −RHO_BOUND·σ(x)   (misma transformación que _rho_from_x)
    """
    attacks = params[:n_teams]
    defenses = params[n_teams:2 * n_teams]
    home_adv = params[-2]
    sig = 1.0 / (1.0 + np.exp(-params[-1]))
    rho = -RHO_BOUND * sig
    drho_dx = -RHO_BOUND * sig * (1.0 - sig)

    log_lh = attacks[h_idx] + defenses[a_idx] + home_adv * h_adv_mult
    log_la = attacks[a_idx] + defenses[h_idx]
    lam_h = np.exp(log_lh)
    lam_a = np.exp(log_la)

    m00 = (hg == 0) & (ag == 0)
    m10 = (hg == 1) & (ag == 0)
    m01 = (hg == 0) & (ag == 1)
    m11 = (hg == 1) & (ag == 1)
    lam_ha = lam_h * lam_a
    tau = np.ones(len(hg))
    tau[m00] = 1.0 - lam_ha[m00] * rho
    tau[m10] = 1.0 + lam_a[m10] * rho
    tau[m01] = 1.0 + lam_h[m01] * rho
    tau[m11] = 1.0 - rho
    ok = tau > 1e-10                       # donde se recorta, la derivada es 0
    inv_tau = np.where(ok, 1.0 / np.where(ok, tau, 1.0), 0.0)
    log_tau = np.log(np.maximum(tau, 1e-10))

    ll = weights * (hg * log_lh - lam_h + ag * log_la - lam_a - log_fact + log_tau)
    reg_teams = REG_TEAMS * (np.sum(attacks ** 2) + np.sum(defenses ** 2))
    obj = -(np.sum(ll) - reg_teams - REG_RHO * (rho - PRIOR_RHO) ** 2)
    if REG_HA > 0:
        obj += REG_HA * (home_adv - HA_PRIOR) ** 2

    # ∂ log τ / ∂ log λ_h, ∂ log λ_a, ∂ ρ
    dt_h = np.zeros(len(hg))
    dt_a = np.zeros(len(hg))
    dt_r = np.zeros(len(hg))
    dt_h[m00] = -lam_ha[m00] * rho * inv_tau[m00]
    dt_a[m00] = dt_h[m00]
    dt_r[m00] = -lam_ha[m00] * inv_tau[m00]
    dt_a[m10] = lam_a[m10] * rho * inv_tau[m10]
    dt_r[m10] = lam_a[m10] * inv_tau[m10]
    dt_h[m01] = lam_h[m01] * rho * inv_tau[m01]
    dt_r[m01] = lam_h[m01] * inv_tau[m01]
    dt_r[m11] = -inv_tau[m11]

    g_h = weights * (hg - lam_h + dt_h)     # ∂ ll / ∂ log λ_h
    g_a = weights * (ag - lam_a + dt_a)     # ∂ ll / ∂ log λ_a
    grad = np.empty_like(params, dtype=float)
    grad[:n_teams] = -(np.bincount(h_idx, g_h, n_teams) + np.bincount(a_idx, g_a, n_teams)) \
        + 2 * REG_TEAMS * attacks
    grad[n_teams:2 * n_teams] = -(np.bincount(a_idx, g_h, n_teams) + np.bincount(h_idx, g_a, n_teams)) \
        + 2 * REG_TEAMS * defenses
    grad[-2] = -np.sum(g_h * h_adv_mult) + (2 * REG_HA * (home_adv - HA_PRIOR) if REG_HA > 0 else 0.0)
    grad[-1] = (-np.sum(weights * dt_r) + 2 * REG_RHO * (rho - PRIOR_RHO)) * drho_dx
    return float(obj), grad


def _np_max_abs(arr):
    """Norma inf del gradiente final (None si scipy no lo trae)."""
    try:
        import numpy as _np
        if arr is None:
            return None
        return float(_np.max(_np.abs(_np.asarray(arr, dtype=float))))
    except Exception:
        return None


def _previous_fit(verbose: bool = False) -> dict:
    """
    Fit anterior para el warm-start. G1 (ronda 12): Neon PRIMERO. El
    archivo local está gitignoreado: el weekly de CI arranca sin él y
    producía un fit desde zeros (home_adv 0.59, fun 5500) que SOBREESCRIBÍA
    en Neon el fit bueno de la semana anterior (+45% en λ_home entre
    semanas — medido en ronda 11). La fuente de verdad es model_state; el
    archivo es solo respaldo de desarrollo. {} si no hay ninguno.
    """
    prev = _load_params_from_db() or {}
    if not prev and DC_PARAMS_FILE.exists():
        try:
            with open(DC_PARAMS_FILE, "r") as f:
                prev = json.load(f)
        except Exception as e:
            if verbose:
                print(f"   Warm-start: archivo ilegible ({e}) — arrancando desde zeros")
    return prev


def fit_dc_parameters(verbose: bool = True, save: bool = True) -> dict:
    """
    Ajusta los parámetros Dixon-Coles MLE sobre datos históricos.
    Guarda el resultado en data/dc_params.json y en Neon (save=False: solo
    lo devuelve, para ensayos).

    Returns:
        dict con parámetros ajustados o {} si falla
    """
    if verbose:
        print("\n🔧 AJUSTANDO DIXON-COLES MLE...")

    # ── Cargar datos históricos ───────────────────────────────────────────
    cutoff = datetime.now() - timedelta(days=MAX_SEASONS * 365)

    try:
        df = pd.read_sql(f"""
            SELECT home_team, away_team, home_goals, away_goals, date,
                   COALESCE(neutral, FALSE) AS neutral
            FROM matches
            WHERE home_goals IS NOT NULL
              AND away_goals IS NOT NULL
              AND date >= '{cutoff.strftime('%Y-%m-%d')}'
              AND (league IS NULL OR league LIKE 'soccer%%' OR league LIKE 'fifa%%' OR league LIKE 'uefa%%')
            ORDER BY date ASC
        """, engine)
    except Exception as e:
        log.error(f"❌ dc_mle_fitter: error leyendo matches: {e}")
        return {}

    if len(df) < 500:
        log.warning(f"⚠️  Solo {len(df)} partidos — mínimo 500 para MLE confiable")
        return {}

    if verbose:
        print(f"   Partidos: {len(df):,}  |  Rango: {df['date'].min()} → {df['date'].max()}")

    # ── Filtrar equipos con muy pocos datos ──────────────────────────────
    team_counts = pd.concat([df["home_team"], df["away_team"]]).value_counts()
    valid_teams = set(team_counts[team_counts >= MIN_MATCHES].index)
    df = df[df["home_team"].isin(valid_teams) & df["away_team"].isin(valid_teams)]

    teams    = sorted(valid_teams)
    n_teams  = len(teams)
    team_idx = {t: i for i, t in enumerate(teams)}

    if verbose:
        print(f"   Equipos con >= {MIN_MATCHES} partidos: {n_teams}")

    # ── Pesos temporales (decay exponencial) ─────────────────────────────
    df["date"]    = pd.to_datetime(df["date"])
    max_date      = df["date"].max()
    df["days_ago"] = (max_date - df["date"]).dt.days
    df["weight"]  = np.exp(-DECAY_PER_DAY * df["days_ago"])

    # ── Preparar arrays numpy para velocidad ─────────────────────────────
    h_idx   = df["home_team"].map(team_idx).values
    a_idx   = df["away_team"].map(team_idx).values
    hg      = df["home_goals"].values.astype(int)
    ag      = df["away_goals"].values.astype(int)
    weights = df["weight"].values
    # Multiplicador de home_adv: 0.0 si neutral, 1.0 si venue normal.
    # Crítico para selecciones nacionales (Mundial 2026, Euro, Copa América)
    # donde la mayoría de partidos se juegan en sede neutral. Sin esto, el
    # fitter aprende un home_adv inflado que sobreestima al "local" en los
    # partidos del Mundial.
    h_adv_mult = (~df["neutral"].astype(bool).values).astype(float)
    # log-factoriales de los marcadores: constantes del ajuste, una sola vez
    log_fact = _log_factorial(hg) + _log_factorial(ag)

    # ── Parámetros iniciales ──────────────────────────────────────────────
    # Warm start desde el fit anterior si existe, así el optimizador no
    # tiene que recorrer todo el camino desde x0=0 → ahorra ~50% iters
    # y mantiene el dynamic range natural de teams (std ~0.58 en attacks).
    # Sin warm-start, con 669 teams × 2 params = 1340 dims, L-BFGS-B se
    # queda corto y devuelve params demasiado encogidos hacia 0.
    x0 = np.zeros(2 * n_teams + 2)
    x0[-2] = 0.25                       # home_advantage inicial
    x0[-1] = _x_from_rho(PRIOR_RHO)     # rho inicial = prior

    prev = _previous_fit(verbose)
    if prev:
        try:
            prev_teams = prev.get("teams", {})
            warm = 0
            for team, idx in team_idx.items():
                p = prev_teams.get(team)
                if p:
                    x0[idx]            = p["attack"]
                    x0[n_teams + idx]  = p["defense"]
                    warm += 1
            if warm > 0:
                # home_adv del fit previo (si existe) — más cerca del óptimo
                if "home_adv" in prev:
                    x0[-2] = float(prev["home_adv"])
                if verbose:
                    print(f"   Warm-start: {warm}/{n_teams} equipos heredados de fit previo")
        except Exception as e:
            if verbose:
                print(f"   Warm-start falló ({e}) — arrancando desde zeros")

    # ── Optimización ─────────────────────────────────────────────────────
    # Antes: SLSQP con constraint mean(attacks)=0. Funcionaba pero se trababa
    # con 1070 params (10+ min con MAX_ITER=500) por finite differences O(n²).
    #
    # Ahora: L-BFGS-B sin constraint + identificabilidad post-fit.
    # El modelo Dixon-Coles es invariante al shift α→α+c, β→β-c (los
    # lambdas no cambian). Entonces optimizamos libremente y al terminar
    # restamos mean(α) de los attacks y se lo sumamos a los defenses.
    # L-BFGS-B con limited-memory Hessian escala O(n), no O(n²) → ~30s.
    if verbose:
        print("   Optimizando con L-BFGS-B y gradiente exacto...")

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        result = minimize(
            dc_objective,
            x0,
            args=(h_idx, a_idx, hg, ag, weights, h_adv_mult, n_teams, log_fact),
            jac=True,
            method="L-BFGS-B",
            options={"maxiter": MAX_ITER, "maxfun": MAX_FUN, "ftol": 1e-9, "gtol": 1e-4, "disp": False},
        )
    if verbose:
        print(f"   {result.nit} iteraciones · convergió: {bool(result.success)} ({result.message})")

    if not result.success and verbose:
        log.warning(f"   ⚠️  Optimizador no convergió perfectamente: {result.message}")

    params   = result.x
    attacks  = params[:n_teams].copy()
    defenses = params[n_teams : 2 * n_teams].copy()
    home_adv = float(params[-2])
    # Mismo destransformado que neg_log_likelihood — NO usar np.clip aquí
    # porque mata el gradiente y produce el corner solution rho=0.0.
    rho      = float(_rho_from_x(params[-1]))

    # ── Identificabilidad por simetría del modelo ─────────────────────────
    # Dixon-Coles es invariante a α→α+c, β→β-c (los λ no cambian).
    # Restamos la media de attacks y la sumamos a defenses → mean(α)=0.
    # Esto ancla la escala de los parámetros sin afectar las predicciones.
    alpha_mean = float(np.mean(attacks))
    attacks  -= alpha_mean
    defenses += alpha_mean

    # ── Guardar resultados ─────────────────────────────────────────────────
    team_params = {
        team: {
            "attack":  round(float(attacks[i]), 5),
            "defense": round(float(defenses[i]), 5),
        }
        for team, i in team_idx.items()
    }

    output = {
        "teams":      team_params,
        "home_adv":   round(home_adv, 5),
        "rho":        round(rho, 5),
        "n_teams":    n_teams,
        "n_matches":  len(df),
        "converged":  bool(result.success),
        # E2 (ronda 10): diagnóstico del optimizador — sin el valor final de
        # la función y la norma del gradiente no se distingue ruido de
        # presupuesto. Si n_matches cambia entre corridas, la "inestabilidad"
        # es drift de datos, no del optimizador.
        "final_fun":  round(float(result.fun), 4),
        "final_grad_max": round(float(_np_max_abs(getattr(result, "jac", None))), 6),
        "fitted_at":  datetime.now().isoformat(),
        "decay":      DECAY_PER_DAY,        # con qué memoria se ajustó (needs_refit)
    }
    # R11: histograma del gradiente por parámetro — ¿concentrado en pocos
    # equipos mal identificados o repartido? Top-10 + masa relativa.
    try:
        import numpy as _np
        _jac = getattr(result, "jac", None)
        if _jac is not None:
            _g = _np.abs(_np.asarray(_jac, dtype=float)).ravel()
            _names = ([f"att:{t}" for t in team_idx] +
                      [f"def:{t}" for t in team_idx] + ["home_adv", "rho"])
            _order = _np.argsort(_g)[::-1]
            output["grad_l2"] = round(float(_np.sqrt(_np.sum(_g ** 2))), 4)
            output["grad_top"] = [
                {"param": _names[i], "grad": round(float(_g[i]), 4)}
                for i in _order[:10]
            ]
            _top1pct = max(1, int(len(_g) * 0.01))
            output["grad_top1pct_share"] = round(
                float(_np.sort(_g)[::-1][:_top1pct].sum() / _g.sum()), 4)
    except Exception as _ge:
        output["grad_hist_error"] = str(_ge)[:100]

    if not save:
        return output

    with open(DC_PARAMS_FILE, "w") as f:
        json.dump(output, f, indent=2)

    # Neon: sin esto el fit muere con el runner — el morning corre en otro
    # runner sin el archivo (causa de mle_weight=0.0 en producción, H2).
    if _save_params_to_db(output):
        if verbose:
            print("   Persistido en Neon: model_state/dc_params")

    if verbose:
        print(f"   ✅ Ajuste completado — {n_teams} equipos | home_adv={home_adv:.3f} | rho={rho:.3f}")
        print(f"   Guardado en: {DC_PARAMS_FILE}")

    return output


# ─────────────────────────────────────────────────────────────
# PREDICCIÓN CON PARÁMETROS MLE
# ─────────────────────────────────────────────────────────────

_cached_params: dict | None = None


def _load_params_from_db() -> dict:
    """
    Parámetros desde Neon (tabla model_state). Fuente de verdad en CI:
    el fit corre en el runner del weekly y data/dc_params.json es efímero
    (además está en .gitignore) — el morning corre en OTRO runner que jamás
    vería el archivo. Era la causa de mle_weight=0.0 en 100% de producción
    (H2, rondas 1-4).
    """
    try:
        from sqlalchemy import text
        with engine.connect() as conn:
            row = conn.execute(text(
                "SELECT value FROM model_state WHERE key = 'dc_params'"
            )).first()
        if row and row[0]:
            return json.loads(row[0]) if isinstance(row[0], str) else dict(row[0])
    except Exception as e:
        log.warning(f"⚠️  model_state/dc_params ilegible en Neon: {type(e).__name__}: {str(e)[:100]}")
    return {}


def _save_params_to_db(params: dict) -> bool:
    """Persiste los parámetros en Neon para que otros runners los lean."""
    try:
        from sqlalchemy import text
        with engine.begin() as conn:
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS model_state (
                    key TEXT PRIMARY KEY,
                    value JSONB NOT NULL,
                    updated_at TIMESTAMPTZ DEFAULT NOW()
                )
            """))
            conn.execute(text("""
                INSERT INTO model_state (key, value, updated_at)
                VALUES ('dc_params', CAST(:p AS jsonb), NOW())
                ON CONFLICT (key) DO UPDATE SET
                    value = EXCLUDED.value, updated_at = NOW()
            """), {"p": json.dumps(params)})
            # R11/F2: historizar la serie (model_state sobrescribe; sin esto
            # la evolución de home_adv/rho entre refits se pierde)
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS model_state_history (
                    id SERIAL PRIMARY KEY,
                    key TEXT NOT NULL,
                    value JSONB NOT NULL,
                    fitted_at TIMESTAMPTZ,
                    created_at TIMESTAMPTZ DEFAULT NOW()
                )
            """))
            conn.execute(text("""
                INSERT INTO model_state_history (key, value, fitted_at)
                SELECT 'dc_params', CAST(:p AS jsonb),
                       CAST(:fa AS timestamptz)
                WHERE NOT EXISTS (
                    SELECT 1 FROM model_state_history
                    WHERE key = 'dc_params' AND fitted_at = CAST(:fa AS timestamptz)
                )
            """), {"p": json.dumps(params),
                   "fa": params.get("fitted_at", datetime.now().isoformat())})
        return True
    except Exception as e:
        log.warning(f"⚠️  No se pudo persistir dc_params en Neon: {type(e).__name__}: {str(e)[:120]}")
        return False


def _load_params() -> dict:
    """Parámetros MLE: Neon primero, archivo local como fallback (con caché)."""
    global _cached_params
    if _cached_params is not None:
        return _cached_params

    params = _load_params_from_db()
    if params:
        _cached_params = params
        return _cached_params

    if DC_PARAMS_FILE.exists():
        try:
            with open(DC_PARAMS_FILE, "r") as f:
                _cached_params = json.load(f)
            return _cached_params
        except Exception as e:
            # JSON corrupto o IO error → caemos a {} que produce λ defaults.
            # El silencio era peligroso: el pipeline corría con λ=1.5 sin
            # avisar que los params MLE no se cargaron. Loguear es esencial
            # para detectar corrupción de DC_PARAMS_FILE.
            log.warning(f"⚠️  No se pudo cargar DC_PARAMS_FILE ({DC_PARAMS_FILE}): {e}. "
                  f"Pipeline correrá con λ defaults — re-ejecutar weekly fit.")

    return {}


def get_dc_lambdas(
    home_team: str,
    away_team: str,
    is_neutral: bool = False,
) -> tuple[float, float] | None:
    """
    Retorna (lambda_home, lambda_away) usando los parámetros MLE ajustados.

    Args:
        home_team:  nombre del equipo local (normalizado)
        away_team:  nombre del equipo visitante (normalizado)
        is_neutral: True si el partido se juega en sede neutral (Mundial,
                    Euro, Copa América, finales/semifinales en sede única).
                    Cuando True, home_adv se anula → lambdas simétricas en
                    términos de venue. Crítico para selecciones nacionales.

    Returns:
        (lambda_home, lambda_away) o None si algún equipo no está en los parámetros
    """
    params = _load_params()
    if not params:
        return None

    teams = params.get("teams", {})
    home_p = teams.get(home_team)
    away_p = teams.get(away_team)

    if home_p is None or away_p is None:
        # Intentar búsqueda case-insensitive
        home_lower = home_team.lower()
        away_lower = away_team.lower()
        teams_lower = {k.lower(): v for k, v in teams.items()}
        home_p = teams_lower.get(home_lower)
        away_p = teams_lower.get(away_lower)

    if home_p is None or away_p is None:
        return None

    home_adv = 0.0 if is_neutral else params.get("home_adv", 0.25)

    lambda_home = np.exp(home_p["attack"] + away_p["defense"] + home_adv)
    lambda_away = np.exp(away_p["attack"] + home_p["defense"])

    return float(lambda_home), float(lambda_away)


def needs_refit() -> bool:
    """True si los parámetros guardados se ajustaron con otra memoria
    (DECAY_PER_DAY): un cambio del modelo entra en la siguiente corrida y no
    hasta el weekly. Sin parámetros guardados no: eso lo avisa el pipeline."""
    params = _load_params_from_db()
    return bool(params) and params.get("decay") != DECAY_PER_DAY


def refit_if_outdated(verbose: bool = True) -> bool:
    """Reajusta Dixon-Coles solo si cambió su memoria. True si lo hizo."""
    global _cached_params
    if not needs_refit():
        return False
    if verbose:
        print("   La memoria de Dixon-Coles cambió: se reajusta con la nueva")
    params = fit_dc_parameters(verbose=verbose)
    _cached_params = None                   # que el pipeline lea lo recién guardado
    return bool(params)


def is_params_fresh(max_age_days: int = 8) -> bool:
    """Retorna True si los parámetros fueron ajustados en los últimos max_age_days."""
    params = _load_params()
    if not params:
        return False
    fitted_at_str = params.get("fitted_at", "")
    if not fitted_at_str:
        return False
    try:
        fitted_at = datetime.fromisoformat(fitted_at_str)
        return (datetime.now() - fitted_at).days <= max_age_days
    except Exception:
        return False


# ─────────────────────────────────────────────────────────────
# HELPERS VECTORIZADOS
# ─────────────────────────────────────────────────────────────

def _log_factorial(n: np.ndarray) -> np.ndarray:
    """Log-factorial vectorizado usando la aproximación de Stirling para n > 12."""
    result = np.zeros_like(n, dtype=float)
    for v in np.unique(n):
        import math
        result[n == v] = math.lgamma(v + 1)
    return result


def _tau_vec(hg, ag, lam_h, lam_a, rho):
    """Corrección tau de Dixon-Coles, vectorizada."""
    tau = np.ones(len(hg))
    m00 = (hg == 0) & (ag == 0)
    m10 = (hg == 1) & (ag == 0)
    m01 = (hg == 0) & (ag == 1)
    m11 = (hg == 1) & (ag == 1)
    tau[m00] = 1.0 - lam_h[m00] * lam_a[m00] * rho
    tau[m10] = 1.0 + lam_a[m10] * rho
    tau[m01] = 1.0 + lam_h[m01] * rho
    tau[m11] = 1.0 - rho
    return np.maximum(tau, 1e-10)


if __name__ == "__main__":
    params = fit_dc_parameters(verbose=True)
    if params:
        # Test rápido
        test_teams = list(params["teams"].keys())[:2]
        if len(test_teams) >= 2:
            lams = get_dc_lambdas(test_teams[0], test_teams[1])
            print(f"\n  Test: {test_teams[0]} vs {test_teams[1]}")
            print(f"  λ_home={lams[0]:.3f}  λ_away={lams[1]:.3f}")
