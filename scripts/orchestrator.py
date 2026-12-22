"""
scripts/orchestrator.py
=========================
Runner principal automatizado del Sports Betting Model.

Modos de ejecucion:
  python scripts/orchestrator.py --mode morning   → fetch odds + analisis + notificacion
  python scripts/orchestrator.py --mode evening   → closing odds + resultados
  python scripts/orchestrator.py --mode full      → todo el ciclo completo
  python scripts/orchestrator.py --mode results   → solo actualizar resultados
  python scripts/orchestrator.py --mode closing   → closing odds pre-kickoff (30-60 min antes)
  python scripts/orchestrator.py --mode weekly    → recarga historica + calibracion + reporte

Schedule recomendado (Windows Task Scheduler):
  06:00 AM  → --mode morning
  12:00 PM  → --mode closing      (captura odds de cierre antes de los partidos)
  23:00 PM  → --mode evening
  Lunes 7AM → --mode weekly

Diseñado para ser llamado por Windows Task Scheduler sin intervencion manual.
"""

import sys
import os
import argparse
import traceback
import atexit
from pathlib import Path
from datetime import datetime, timezone

# Cuándo arrancó esta corrida: la espera de la alineación del parlay (v2.18.0) no pasa de
# parlay_wait.RUN_BUDGET_MIN desde aquí (closing.yml corta el job a los 20 min)
_RUN_STARTED = datetime.now(timezone.utc)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

sys.path.append(str(Path(__file__).parent.parent))

# después del sys.path.append: al correr `python scripts/orchestrator.py`
# la raíz del repo (paquete src) no está en el path hasta aquí
from src.utils.log import get_logger

log = get_logger(__name__)

LOG_DIR = Path(__file__).parent.parent / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

LOG_RETENTION_DAYS = 30


def _rotate_logs():
    """Elimina archivos de log con más de LOG_RETENTION_DAYS días de antigüedad."""
    cutoff = datetime.now().timestamp() - (LOG_RETENTION_DAYS * 86400)
    deleted = 0
    for f in LOG_DIR.glob("run_*.log"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink()
                deleted += 1
        except OSError:
            pass
    # También limpiar api_credits.log si supera 1MB
    credits_log = LOG_DIR / "api_credits.log"
    try:
        if credits_log.exists() and credits_log.stat().st_size > 1_000_000:
            # Mantener solo las últimas 500 líneas
            lines = credits_log.read_text(encoding="utf-8").splitlines()
            credits_log.write_text("\n".join(lines[-500:]) + "\n", encoding="utf-8")
    except OSError:
        pass
    if deleted > 0:
        print(f"🗑️  Log rotation: {deleted} archivos eliminados (>{LOG_RETENTION_DAYS} días)")


LOCK_FILE = LOG_DIR / "orchestrator.lock"
LOCK_STALE_MINUTES = 120  # si el lock tiene más de 2h, considerarlo abandonado


def _acquire_lock(mode: str) -> bool:
    """
    Crea un lock file para prevenir ejecuciones concurrentes.
    Retorna True si se adquirió el lock, False si ya hay otro proceso corriendo.
    """
    if LOCK_FILE.exists():
        try:
            age_sec = datetime.now().timestamp() - LOCK_FILE.stat().st_mtime
            if age_sec < LOCK_STALE_MINUTES * 60:
                content = LOCK_FILE.read_text(encoding="utf-8").strip()
                print(f"⛔ Otro proceso ya está corriendo: {content}")
                print(f"   Lock file: {LOCK_FILE} (age: {age_sec/60:.0f} min)")
                return False
            else:
                log.warning(f"⚠️  Lock file stale ({age_sec/60:.0f} min > {LOCK_STALE_MINUTES} min), forzando...")
                LOCK_FILE.unlink()
        except OSError:
            pass

    # Crear lock
    LOCK_FILE.write_text(
        f"mode={mode} pid={os.getpid()} started={datetime.now().isoformat()}",
        encoding="utf-8"
    )
    return True


def _release_lock():
    """Elimina el lock file."""
    try:
        if LOCK_FILE.exists():
            LOCK_FILE.unlink()
    except OSError:
        pass


def _check_world_cup_activation():
    """
    Activa soccer_fifa_world_cup en SPORT_KEYS solo MIENTRAS dura el torneo.
    Modifica la lista en memoria — no cambia settings.py en disco.
    Envía notificación Telegram la primera vez que se activa.
    """
    from datetime import date, timedelta
    WORLD_CUP_START = date(2026, 6, 11)
    WORLD_CUP_END   = date(2026, 7, 19)   # final del Mundial 2026
    WORLD_CUP_KEY   = "soccer_fifa_world_cup"

    hoy = date.today()

    # Activar UN DÍA ANTES para que el pipeline evening del 10-jun
    # pueda fetchear odds y generar paper-picks del día 1 del Mundial,
    # que llegan al usuario en el preview nocturno de "picks de mañana".
    if hoy < WORLD_CUP_START - timedelta(days=1):
        return   # aún no es momento

    # Y DESACTIVAR al terminar. Esta guarda faltaba: la version original solo
    # tenia fecha de inicio, asi que desde el 10-jun-26 cada corrida seguia
    # metiendo la key en SPORT_KEYS. `update_upcoming_matches` itera
    # SPORT_KEYS y pide odds por liga (`log_credits` contabiliza una por
    # sport), de modo que tras la final del 19-jul se siguieron gastando
    # creditos de The Odds API pidiendo cuotas de un torneo terminado.
    # Margen de un dia para que el evening del dia de la final resuelva.
    if hoy > WORLD_CUP_END + timedelta(days=1):
        return   # el torneo termino

    import config.settings as _settings
    if WORLD_CUP_KEY not in _settings.SPORT_KEYS:
        _settings.SPORT_KEYS.append(WORLD_CUP_KEY)
        print(f"🌍 MUNDIAL 2026: '{WORLD_CUP_KEY}' activado automáticamente")
        try:
            from scripts.notify_telegram import send_message
            send_message(
                "🌍 <b>MUNDIAL FIFA 2026 ACTIVADO</b>\n\n"
                "El modelo ahora incluye partidos del Mundial.\n"
                "Liga: <code>soccer_fifa_world_cup</code>\n\n"
                "¡Buena suerte! ⚽🏆"
            )
        except Exception:
            pass


def _ensure_db_indexes():
    """Crea índices y tablas auxiliares en la DB si no existen."""
    try:
        from config.database import engine as _engine
        from sqlalchemy import text as _text
        # Tabla del Pre-Kickoff Analyst — log de dictámenes 45 min antes del kickoff.
        # NO se toca bets_history. Es solo un canal informativo paralelo.
        ddl = [
            # ── Tabla pre_kickoff_analyses ─────────────────────────────────
            """
            CREATE TABLE IF NOT EXISTS pre_kickoff_analyses (
                id            SERIAL PRIMARY KEY,
                match         TEXT        NOT NULL,
                match_date    TIMESTAMP   NOT NULL,
                market        VARCHAR(50) NOT NULL,
                verdict       VARCHAR(20) NOT NULL,
                confidence    INT         NOT NULL,
                reasoning     TEXT,
                lineups       TEXT,
                sources       JSONB,
                analyzed_at   TIMESTAMP   DEFAULT NOW(),
                UNIQUE(match, market, match_date)
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_prekickoff_match_date ON pre_kickoff_analyses (match_date)",
            # ── Migración aditiva: probability (0-100) y decision (APUESTA/NO APUESTA) ──
            # Se agregaron 09-may-26 para que el analista sea más específico y
            # para construir loop de aprendizaje (calibración real vs estimada).
            # Nullables → backward compatible con rows viejas.
            "ALTER TABLE pre_kickoff_analyses ADD COLUMN IF NOT EXISTS probability INT",
            "ALTER TABLE pre_kickoff_analyses ADD COLUMN IF NOT EXISTS decision VARCHAR(15)",
            # ── Tabla analyst_heartbeat (10-may-26) ─────────────────────────
            # Cada corrida del pre_kickoff_analyst.py escribe una row.
            # Sirve para detectar gaps en el cron (si pasaron >2h sin row,
            # GH Actions probablemente está throttling). Evening summary
            # consulta esta tabla y alerta al usuario si está stale.
            """
            CREATE TABLE IF NOT EXISTS analyst_heartbeat (
                id          SERIAL PRIMARY KEY,
                ran_at      TIMESTAMP DEFAULT NOW(),
                bets_found  INT,
                bets_analyzed INT,
                bets_skipped_rule INT,
                error_msg   TEXT
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_heartbeat_ran_at ON analyst_heartbeat (ran_at DESC)",
        ]
        indexes = [
            # matches: búsquedas por equipo + fecha
            "CREATE INDEX IF NOT EXISTS idx_matches_home_date ON matches (home_team, date)",
            "CREATE INDEX IF NOT EXISTS idx_matches_away_date ON matches (away_team, date)",
            "CREATE INDEX IF NOT EXISTS idx_matches_league    ON matches (league)",
            # bets_history: queries frecuentes
            "CREATE INDEX IF NOT EXISTS idx_bets_result       ON bets_history (result)",
            "CREATE INDEX IF NOT EXISTS idx_bets_match_date   ON bets_history (match_date)",
            "CREATE INDEX IF NOT EXISTS idx_bets_league       ON bets_history (league)",
            # upcoming_matches: pipeline usa sport_key + match_date
            "CREATE INDEX IF NOT EXISTS idx_upcoming_sport    ON upcoming_matches (sport_key)",
            "CREATE INDEX IF NOT EXISTS idx_upcoming_date     ON upcoming_matches (match_date)",
        ]
        with _engine.begin() as conn:
            for stmt in ddl + indexes:
                try:
                    # savepoint: sin él, un fallo abortaba la transacción y
                    # todas las sentencias siguientes fallaban en silencio
                    with conn.begin_nested():
                        conn.execute(_text(stmt))
                except Exception:
                    pass  # índice/tabla ya existe o tabla relacionada no existe aún
    except Exception:
        pass  # no bloquear el pipeline por un error de índices


# ============================================================
# LOGGER
# ============================================================
class Logger:
    def __init__(self, mode: str):
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.log_file = LOG_DIR / f"run_{mode}_{ts}.log"
        self._fh = open(self.log_file, "w", encoding="utf-8")
        self.steps_ok    = 0
        self.steps_total = 0
        self.failed_steps: list[str] = []

    def log(self, msg: str):
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        print(line)
        self._fh.write(line + "\n")
        self._fh.flush()

    def close(self):
        self._fh.close()


# Nivel del presupuesto de la base de esta corrida (src/utils/db_budget.py, 11-nov-26)
_BUDGET: dict = {"level": "normal"}
_SKIP_LEVELS = {"ahorro": ("ahorro", "esencial"), "esencial": ("esencial",)}


# 12-nov-26, el dueño (3c): "archivar las partes del programa que ya no deciden nada". Cuatro pasos solo
# analizan las apuestas propias ya cobradas (bets_history): Backtest cada noche, y Holdout, Drift y
# Walk-forward cada lunes. Desde el modo recolección (25-sep-26) casi no se registran apuestas y la
# última cobrada es del 22-sep, así que repetían el mismo reporte de las mismas 1,160 y dejaban en el log
# líneas con ❌ ("ROI negativo") que parecen errores. Quedan archivados mientras la última apuesta
# cobrada tenga más de OWN_BETS_IDLE_DAYS; si vuelve a cobrarse una, corren solos otra vez. El código y
# sus pruebas siguen ahí. CLV update NO se archiva: una apuesta nueva (hubo 2 en octubre) lo necesita.
OWN_BETS_IDLE_DAYS = 45
OWN_BETS_SETTLED = ("win", "loss", "push", "half_win", "half_loss")
_OWN_BETS: dict = {}


def own_bets_idle(now=None) -> str | None:
    """La fecha de la última apuesta propia cobrada ("22-sep-2026") si
    bets_history lleva más de OWN_BETS_IDLE_DAYS sin cobrar una nueva, o
    "nunca" si no hay ninguna. None si hay cobradas recientes o no se pudo
    leer: ante la duda, los pasos corren como siempre. Una lectura por corrida."""
    if "last" not in _OWN_BETS:
        try:
            from sqlalchemy import bindparam, text
            from config.database import engine
            with engine.connect() as conn:
                _OWN_BETS["last"] = conn.execute(
                    text("SELECT MAX(match_date) FROM bets_history WHERE result IN :r").bindparams(
                        bindparam("r", expanding=True)), {"r": list(OWN_BETS_SETTLED)}).scalar()
        except Exception as e:
            log.warning(f"⚠️  No se pudo leer la última apuesta propia cobrada ({type(e).__name__}): sus reportes corren")
            _OWN_BETS["last"] = False
    last = _OWN_BETS["last"]
    if last is False:
        return None
    if last is None:
        return "nunca"
    import pandas as pd
    when = pd.Timestamp(last)
    when = when.tz_convert("UTC") if when.tzinfo else when.tz_localize("UTC")
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    now = now.tz_convert("UTC") if now.tzinfo else now.tz_localize("UTC")
    if now - when <= pd.Timedelta(days=OWN_BETS_IDLE_DAYS):
        return None
    meses = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
    return f"{when.day}-{meses[when.month - 1]}-{when.year}"


def run_step(logger: Logger, name: str, func, *args, skip_at: str | None = None, own_bets: bool = False,
             **kwargs) -> bool:
    """Ejecuta un paso y captura errores sin detener el pipeline.
    skip_at (11-nov-26): "ahorro" = paso opcional, se salta en modo ahorro y en
    esencial; "esencial" = se salta solo en modo esencial (db_budget).
    own_bets (12-nov-26): el paso solo analiza las apuestas propias ya
    cobradas; queda archivado mientras no se cobre una nueva (own_bets_idle)."""
    if skip_at and _BUDGET.get("level") in _SKIP_LEVELS[skip_at]:
        logger.log(f"💡 {name} — se salta (modo {_BUDGET['level']} de la base: plan gratis de Neon)")
        return True
    if own_bets:
        last = own_bets_idle()
        if last:
            logger.log(f"🗄️ {name} — archivado: solo analiza las apuestas propias ya cobradas y la última es de "
                       f"{last} (modo recolección). Vuelve solo si se cobra una nueva")
            return True
    logger.log(f"\n{'='*50}")
    logger.log(f"PASO: {name}")
    logger.log(f"{'='*50}")
    logger.steps_total += 1
    try:
        func(*args, **kwargs)
        logger.log(f"✅ {name} — OK")
        logger.steps_ok += 1
        return True
    except Exception as e:
        logger.log(f"❌ {name} — ERROR: {e}")
        logger.log(traceback.format_exc())
        logger.failed_steps.append(name)
        return False


# ============================================================
# PASOS DEL PIPELINE
# ============================================================

def step_fetch_odds(force: bool = False):
    from scripts.update_upcoming_matches import update_all
    update_all(force=force)


def step_load_historical():
    from scripts.load_historical_data import load_historical_data
    load_historical_data()


def step_predict():
    from src.pipeline.prediction_pipeline import run_prediction_pipeline
    run_prediction_pipeline()


def step_big_names():
    """Grandes de nombre y cómo vienen (src/models/big_names.py, 13-nov-26): el
    ranking de cada liga una vez por semana y sus puntos de los últimos 10 cada
    vez. De ahí sale el aviso "viene mal" de cada pick. Solo informa."""
    from src.models.big_names import run_big_names
    run_big_names(verbose=True)


def step_goalscorer_picks():
    """Anytime goalscorer (papel, 0 créditos): picks con fair odds para
    los partidos de las próximas 48h usando match_events."""
    try:
        from scripts.goalscorer_picks import generate_goalscorer_picks
        generate_goalscorer_picks(verbose=True)
    except Exception as e:
        # Papel/informativo — no debe romper el morning
        log.error(f"⚠️  Goalscorer picks falló: {e}")


def step_goalscorer_resolve():
    """Resuelve picks de goleadores de partidos ya jugados (0 créditos)."""
    try:
        from scripts.goalscorer_picks import resolve_goalscorer_picks
        resolve_goalscorer_picks(verbose=True)
    except Exception as e:
        log.error(f"⚠️  Goalscorer resolve falló: {e}")


def step_closing_odds():
    from scripts.update_closing_odds import update_closing_odds
    update_closing_odds()


def step_kalshi():
    """Precios de Kalshi de los próximos 4 días (src/features/kalshi.py):
    segunda referencia sin margen para ambos anotan y primer tiempo, que
    Pinnacle no publica en el feed. Solo mide, sin créditos."""
    from src.features.kalshi import capture_kalshi
    capture_kalshi(horizon_hours=96, verbose=True)


def step_pre_kickoff_closing():
    """
    Captura de cierres antes del kickoff (corre cada ~30 min).
    1. Recarga dirigida: solo ligas/eventos con kickoff en la próxima hora
       y bets o candidatas shadow (refresh_for_closing, con tope de créditos).
    2. Refresco normal por TTL de lo que empieza en las próximas
       CLOSING_HORIZON_HOURS, con lo que deja libre el presupuesto diario.
    3. update_closing_odds: cierre + hora de descarga para bets y shadow; el
       cierre se reemplaza si llega uno más cercano al kickoff.
    Luego revalidación y confirmaciones oficiales pre-kickoff.

    29-oct-26: los cierres van primero. Con el refresco normal antes, el
    presupuesto del día se usaba antes de los partidos y del 24 al 28 de
    octubre solo 0-53% de los partidos tuvo un cierre válido (antes 98-100%).
    """
    from scripts.update_upcoming_matches import update_all, refresh_for_closing
    from scripts.update_closing_odds import update_closing_odds, select_closing_targets

    # Recarga DIRIGIDA (22-sep-26): solo las ligas con kickoff en la próxima
    # hora que tengan bets pendientes o candidatas shadow (+ re-enrichment de
    # los eventos con bets en mercados por evento), con tope de créditos por
    # corrida. Antes: refetch de las 19 ligas si alguna BET arrancaba en
    # <75 min, y nada en el resto — el shadow casi nunca tenía una cuota
    # posterior a la de apertura, y su "cierre" era esa misma cuota.
    refresh_error = None
    try:
        targets = select_closing_targets()
        refresh_for_closing(targets)
    except Exception as e:
        # No se corta el closing (revalidación y confirmaciones siguen), pero
        # el paso termina FALLIDO al final para que se vea (run en rojo).
        refresh_error = e
        log.error(f"   ❌ Recarga dirigida de cierre falló: {type(e).__name__}: {e}")

    # Refresco normal por TTL: sin créditos si el caché está vigente. Solo lo
    # que empieza pronto y con lo que dejan libre los cierres (29-oct-26: sin
    # tope era ~85% del gasto de créditos). Después de la recarga dirigida:
    # si falla, los cierres ya bajados se guardan igual (update_closing_odds).
    update_error = None
    try:
        update_all(force=False, budgeted=True)
    except Exception as e:
        update_error = e
        log.error(f"   ❌ Actualización normal del closing falló: {type(e).__name__}: {e}")

    update_closing_odds()

    # Fotografía de cuotas post-refetch (dataset de movimientos de línea)
    try:
        from scripts.odds_history import capture_snapshot
        capture_snapshot(verbose=False)
    except Exception as e:
        log.warning(f"   ⚠️  odds_history: {e}")

    # Cierre de Kalshi (14-oct-26): referencia sin margen para los mercados
    # que Pinnacle no publica en el feed. Solo mide; gratis.
    try:
        from src.features.kalshi import capture_kalshi
        capture_kalshi(horizon_hours=3, every=True, verbose=True)
    except Exception as e:
        log.warning(f"   ⚠️  Kalshi: {type(e).__name__}: {e}")

    # Las alineaciones y sus alertas van en pasos propios después de este
    # (26-oct-26, run_closing): primero se guardan, luego el pick las ve y
    # al final sale el aviso con ese pick.

    # Revalidar bets del día contra las odds frescas recién descargadas:
    # si la línea se movió en contra y el edge murió, cancelar la bet ANTES
    # del kickoff en vez de apostar un número que ya no existe.
    try:
        from scripts.revalidate_pending_bets import revalidate_pending_bets
        result = revalidate_pending_bets(verbose=True)
        if result.get("cancelled") or result.get("cancelled_sharp"):
            from scripts.notify_telegram import send_message
            lines = ["🔁 <b>REVALIDACIÓN PRE-KICKOFF</b>", ""]
            if result.get("cancelled"):
                lines.append(f"• {result['cancelled']} bets canceladas (la línea absorbió el edge)")
            if result.get("cancelled_sharp"):
                lines.append(f"• {result['cancelled_sharp']} bets canceladas: sin valor real "
                             f"frente a Pinnacle (no las apuestes)")
            lines += [f"• {result.get('kept_better_odds', 0)} actualizadas a odd mejor",
                      f"• {result.get('kept_edge_survives', 0)} mantenidas (el edge sobrevive)"]
            send_message("\n".join(lines))
    except Exception as e:
        # La revalidación es un filtro de protección — un fallo no debe
        # romper el closing, pero sí debe verse en el log.
        log.error(f"⚠️  Revalidación pre-kickoff falló: {e}")

    # ── CONFIRMACIONES PRE-KICKOFF (flujo de dos fases, 14-sep-26) ──────
    # Las apuestas OFICIALES llegan aquí: ya con cuota revalidada, lineup
    # guard pasado — el valor final que ya no cambia antes del kickoff.
    # El morning de las 6 AM es solo preview informativo.
    try:
        from scripts.revalidate_pending_bets import send_kickoff_confirmations
        send_kickoff_confirmations(verbose=True)
    except Exception as e:
        log.error(f"⚠️  Confirmaciones pre-kickoff falló: {e}")

    if refresh_error is not None:
        raise RuntimeError(f"recarga dirigida de cierre: {refresh_error}")
    if update_error is not None:
        raise RuntimeError(f"actualización normal del closing: {update_error}")


def step_fetch_results():
    """Descarga resultados recientes desde The Odds API e inserta en matches.

    days_from=3 — MÁXIMO permitido por la API. Valores >3 devuelven 422
    Unprocessable Entity para todas las ligas → 0 resultados → todas las
    bets se quedan 'pending'. (Bug introducido en b657178 con days_from=5.)
    """
    from scripts.fetch_results import fetch_all_results
    fetch_all_results(days_from=3)


def step_fetch_results_backup():
    """Fallback: football-data.co.uk rellena córners/tarjetas/tiros que The
    Odds API /scores no entrega. Sólo cubre ligas europeas mapeadas.
    Nunca falla el pipeline: si la descarga rompe, se registra y continúa."""
    try:
        from scripts.fetch_results_backup_fbdata import fetch_fbdata_backup
        fetch_fbdata_backup(days=10, verbose=True)
    except Exception as e:
        log.warning(f"⚠️  fbdata backup skipped: {e}")


def step_fetch_results_tsdb():
    """Respaldo de TheSportsDB para las ligas sin ESPN ni football-data
    (K-League, 2-nov-26): The Odds API dejó sin marcador su jornada 34.
    Solo los partidos analizados que siguen sin marcador. Si TheSportsDB no
    responde es WARNING: el chequeo de salidas ya avisa la liga sin marcadores."""
    try:
        from scripts.fetch_results_tsdb import fetch_tsdb_backup
        fetch_tsdb_backup(days=10)
    except Exception as e:
        log.warning(f"⚠️  TheSportsDB sin respuesta ({type(e).__name__}: {e})")


def step_tsdb_history():
    """Las jornadas de la última semana de las ligas de TheSportsDB completas
    en `matches`: el respaldo diario solo trae los partidos analizados."""
    try:
        from scripts.fetch_results_tsdb import load_recent
        load_recent()
    except Exception as e:
        log.warning(f"⚠️  Historial de TheSportsDB sin actualizar ({type(e).__name__}: {e})")


def step_results():
    from src.models.save_bets import update_bet_results
    update_bet_results()


def _void_rescheduled():
    """Antes de liquidar (27-oct-26): la fecha vieja de un partido
    reprogramado se llevaba el resultado del partido real y contaba doble."""
    try:
        from src.models.rescheduled import void_rescheduled
        void_rescheduled()
    except Exception as e:
        log.error(f"❌ Partidos reprogramados: no se revisaron ({type(e).__name__}: {e}) — "
                  f"un partido movido de fecha puede contar doble en picks y sombra")


def step_shadow_results():
    """Liquida las candidatas shadow ya jugadas con la MISMA función que las
    apuestas (stake 1, sin bankroll). Solo DB. Es el dato que juzga las
    reglas manuales contra resultados reales (ver step_rule_evidence)."""
    _void_rescheduled()
    from src.models.save_bets import resolve_shadow_outcomes
    resolve_shadow_outcomes()
    # Las propuestas del modelo se liquidan igual (12-oct-26)
    from src.models.proposals import resolve_proposals
    resolve_proposals()
    # ...y los picks del programa que muestra el dashboard (21-oct-26)
    from src.models.program_picks import resolve_picks
    resolve_picks()
    # ...y las piernas del parlay del día (3-nov-26)
    from src.models.program_parlays import resolve_parlays
    resolve_parlays()
    # ...y los picks por lógica, solo para medir (v2.23.0, 8-dic-26)
    from src.models.logic_picks import resolve_logic
    resolve_logic()


def step_mlb_predict():
    from src.pipeline.mlb_pipeline import run_mlb_pipeline
    run_mlb_pipeline()


def step_load_mlb():
    from scripts.load_mlb_data import load_mlb_data
    load_mlb_data()


def step_load_extra_leagues():
    from scripts.load_extra_leagues import load_extra_leagues
    load_extra_leagues()


def step_live_scores():
    """Marcador de ESPN de los partidos que ya empezaron (24-oct-26): el
    dashboard muestra si el pick se ganó o se perdió sin esperar a la noche
    (src/features/live_scores.py). Gratis; no toca matches ni la liquidación.
    Desde v2.8.0 también guarda la hora de inicio de ESPN de lo que empieza en
    las próximas 6 h (espn_kickoffs; 3 h hasta el 17-nov-26): el pick y el
    parlay, que van después, quedan fijos a la más temprana. El cierre de las
    sombra va antes y usa la que guardó el closing anterior (con 6 h ya está)."""
    from src.features.live_scores import capture_live_scores
    capture_live_scores()


def step_second_divisions():
    """Segundas divisiones que solo publica ESPN (24-oct-26, hoy la de
    Holanda): la historia de los que suben, para que el pipeline los evalúe
    desde su primer partido en primera (src/features/espn_history.py)."""
    from src.features.espn_history import load_second_divisions
    load_second_divisions(months=2)


def step_resolve_stale():
    """Las apuestas reales que quedaron sin resultado ('stale') se liquidan
    solas cuando llega su dato con las cargas del weekly (2-oct-26). Gratis:
    solo lee la base. Antes no lo corría nadie: 34 quedaron así desde mayo."""
    from scripts.resolve_stale_bets import resolve_stale_bets
    resolve_stale_bets(apply=True, verbose=True)


def step_merge_duplicates():
    """El mismo partido guardado dos veces con un equipo escrito distinto
    (6-nov-26: Preston vs "sheffield utd" junto a Preston vs Sheffield United,
    del 3-nov). La fusión (con respaldo, weekly_sanity_audit) solo corría los
    lunes en el weekly: el repetido vivía hasta 7 días y el partido contaba
    doble en la forma de los equipos. Ahora corre cada vez que llegan
    resultados (evening y resultados), antes de liquidar."""
    from scripts.weekly_sanity_audit import audit_duplicate_matches
    status, msg = audit_duplicate_matches()
    if status != "ok":
        log.error(f"❌ Partidos repetidos: {msg}")
    else:
        print(f"   Partidos repetidos: {msg}")


def step_team_names_check():
    """Un ascendido o una fuente nueva puede traer otro nombre del mismo club
    (el mismo partido guardado dos veces). Busca los pares nuevos, fusiona
    los partidos repetidos (con respaldo) y avisa como ERROR solo si el
    nombre raro sigue en la base o vuelve (scripts/learn_team_aliases.py).

    La fusión corre aquí desde el 5-oct-26, antes del ajuste Dixon-Coles:
    solo la hacía la auditoría al final, así que el modelo se ajustaba con
    los repetidos y el aviso salía por uno que se fusionaba un minuto después."""
    from scripts.learn_team_aliases import check_names_without_history, check_new_aliases, check_source_names
    from scripts.weekly_sanity_audit import audit_duplicate_matches
    check_new_aliases(merge=audit_duplicate_matches)
    # Un ascendido con otro nombre en la API no deja partidos repetidos que
    # aprender: se busca por el otro lado, equipos próximos sin historial (8-oct-26).
    check_names_without_history()
    # Y los nombres de las otras fuentes (Understat, ESPN; 23-oct-26)
    check_source_names()


# ============================================================
# MODOS
# ============================================================

def _alert_step_failed(step_name: str):
    """Manda un mensaje a Telegram cuando un paso crítico falla.

    Sin esto, si step_predict truena, step_notify corre igual y manda
    "Sin value bets para hoy" — mensaje engañoso que oculta el bug
    durante días. Esto le avisa al usuario en cuanto pasa.
    """
    try:
        from scripts.notify_telegram import send_message
        send_message(
            f"🚨 <b>Pipeline ERROR</b>\n\n"
            f"Step fallido: <b>{step_name}</b>\n\n"
            f"⚠️ Las predicciones / notificaciones de hoy NO son confiables.\n"
            f"Revisa el log del run en GitHub Actions."
        )
    except Exception:
        pass


def run_morning(logger: Logger, force_fetch: bool = False):
    """
    Ciclo matutino (recomendado: 06:00 AM)
    1. Fetch odds (respeta TTL cache)
    2. Enriquecer partidos con stats historicos
    3. Calcular predicciones + value bets (soccer + MLB)
    4. Notificar por Telegram
    """
    logger.log("MODO: MORNING (fetch + predict + notify)")

    run_step(logger, "Fetch odds",        step_fetch_odds, force_fetch)
    # Fotografía de cuotas para el dataset de movimientos de línea
    try:
        from scripts.odds_history import capture_snapshot
        capture_snapshot(verbose=True)
    except Exception as e:
        log.error(f"⚠️  odds_history falló: {e}")
    run_step(logger, "Precios Kalshi (referencia)", step_kalshi, skip_at="ahorro")

    run_step(logger, "xG real (si el weekly no pudo)", step_understat_retry, skip_at="esencial")
    run_step(logger, "Dixon-Coles (si cambió su memoria)", step_dc_outdated)
    run_step(logger, "ClubElo (fuerza de liga)", step_clubelo, skip_at="esencial")
    predict_ok = run_step(logger, "Predictions", step_predict)
    run_step(logger, "Picks del programa", step_program_picks)
    run_step(logger, "Picks por lógica", step_logic_picks)          # v2.23.0: solo para medir
    # después de los picks (otras pruebas fijan qué va pegado al análisis): el closing de la media hora
    # siguiente ya rehace cada pick con este estado
    run_step(logger, "Grandes que vienen mal", step_big_names, skip_at="esencial")
    # run_step(logger, "MLB Predictions",   step_mlb_predict)  # desactivado — sin creditos MLB

    # Si predict falló, NO mandamos "Sin value bets" — mandamos alerta.
    # Antes: el usuario veía "Sin value bets para hoy" sin saber que era un bug.
    if predict_ok:
        run_step(logger, "Goalscorer picks", step_goalscorer_picks)
        # 20-nov-26: ya no hay mensaje de la mañana; los partidos del día salen por bloques desde el
        # closing (src/models/match_blocks.py)
    else:
        logger.log("⚠️  Predictions falló. Enviando alerta.")
        _alert_step_failed("Predictions")


def step_resolve_pending():
    """Resolver bets pending con Claude API (corners/cards/HT/ligas sin
    cobertura) ANTES de mandar el resumen evening.

    Sin esto, el resumen a las 21:00 MX mostraba corners/cards pendientes
    porque football-data.co.uk lagueaba 24-36h y el cron de resolve_pending
    no corría hasta las 22:00 MX (1h después del resumen).

    Budget-safe: si ANTHROPIC_DAILY_BUDGET_USD ya está agotado, `can_call`
    en resolve_pending_bets levanta RuntimeError, el loop captura y
    continúa silenciosamente. hours_lag=3 y limit=10 acotan el costo a
    ~$0.12 max por corrida.
    """
    try:
        from scripts.resolve_pending_bets import main as resolve_main
        # silent_telegram=True: el resumen evening que va inmediatamente
        # después ya cubre estado de las bets — evitamos doble notificación.
        resolve_main(hours_lag=3, limit_matches=10, silent_telegram=True)
    except Exception as e:
        # Nunca tiramos el evening pipeline por esto — es housekeeping.
        log.error(f"⚠️  resolve_pending (chained) error non-fatal: {e}")


def evening_target_day(now_local):
    """Día local que resume el evening: el de hoy (lo dispara el closing a las
    21:00 MX); el de ayer solo si el run se atrasó pasada la medianoche.

    Hasta el 20-oct-26 se anclaba al último día con apuestas REALES resueltas
    y, si no había (modo recolección: semanas sin apuestas reales), caía a
    "ayer": el resumen de las 21:00 hablaba del día anterior."""
    from datetime import timedelta
    today = now_local.date()
    return today if now_local.hour >= 12 else today - timedelta(days=1)


def step_notify_evening():
    from scripts.notify_telegram import send_evening_summary
    from datetime import datetime
    from zoneinfo import ZoneInfo as _ZI
    from config.settings import USER_TIMEZONE as _TZ
    target_day = evening_target_day(datetime.now(_ZI(_TZ)))
    print(f"   Resumen nocturno anclado al día local: {target_day}")
    send_evening_summary(target_date=target_day)


def run_evening(logger: Logger):
    """
    Ciclo nocturno (recomendado: 23:00 PM)
    1. Actualizar closing odds (sin llamada API)
    2. Actualizar resultados de partidos terminados
    3. Calcular CLV de bets resueltas
    4. Correr backtest
    5. Enviar resumen del dia a Telegram
    6. Fetch odds frescos para mañana + predicciones + preview
    """
    logger.log("MODO: EVENING (closing odds + results + CLV + notify + preview mañana)")

    run_step(logger, "Closing odds",      step_closing_odds)
    run_step(logger, "Fetch results",     step_fetch_results)
    run_step(logger, "Fetch results (fbdata backup)", step_fetch_results_backup)
    run_step(logger, "Fetch results (TheSportsDB)", step_fetch_results_tsdb)
    run_step(logger, "Córners y tarjetas (ESPN)", step_espn_finals)
    run_step(logger, "Tiros y córners (ESPN)", step_espn_stats)
    run_step(logger, "Cómo juegan (ESPN)", step_espn_style, skip_at="ahorro")
    run_step(logger, "Partidos repetidos", step_merge_duplicates)
    run_step(logger, "Results",           step_results)
    run_step(logger, "Shadow results",    step_shadow_results)
    # Resolver bets pending (corners/cards/HT) ANTES del resumen, así el
    # usuario no ve "esperando data" en la noche para partidos ya jugados.
    run_step(logger, "Resolve pending (Claude)", step_resolve_pending)
    run_step(logger, "Goalscorer resolve", step_goalscorer_resolve)
    run_step(logger, "CLV update",        step_clv, skip_at="esencial")
    run_step(logger, "Backtest",          step_backtest, skip_at="ahorro", own_bets=True)
    run_step(logger, "Chequeo de salidas", step_output_checks)
    run_step(logger, "Telegram evening",  step_notify_evening)

    # ── Preview de mañana ────────────────────────────────────────────────
    # Fetchea odds frescos, genera predicciones para los partidos de mañana
    # y envía el resumen por Telegram. Así el usuario puede preparar sus
    # apuestas antes de dormir aunque la laptop esté apagada por la mañana.
    run_step(logger, "Fetch odds (mañana)",       step_fetch_odds)
    run_step(logger, "Precios Kalshi (referencia)", step_kalshi, skip_at="ahorro")
    run_step(logger, "Dixon-Coles (si cambió su memoria)", step_dc_outdated)
    run_step(logger, "Historial ESPN (copas, Europa, amistosos)", step_espn_history, skip_at="ahorro")
    predict_ok = run_step(logger, "Predictions (mañana)", step_predict)
    run_step(logger, "Picks del programa", step_program_picks)
    run_step(logger, "Picks por lógica", step_logic_picks)          # v2.23.0: solo para medir
    run_step(logger, "Grandes que vienen mal", step_big_names, skip_at="esencial")   # ya con los resultados del día
    # run_step(logger, "MLB Predictions (mañana)",  step_mlb_predict)  # desactivado — sin creditos MLB

    # El preview separado de mañana se ELIMINÓ (12-sep): duplicaba las
    # mismas apuestas que el morning enviaría a las 6 AM y era de los
    # mensajes más voluminosos del día. Ahora el resumen nocturno incluye
    # un avance compacto de mañana, y los detalles llegan con las odds
    # frescas del morning.
    if not predict_ok:
        _alert_step_failed("Predictions (mañana)")


def run_full(logger: Logger, force_fetch: bool = False):
    """Ciclo completo: morning + evening en una sola ejecucion."""
    logger.log("MODO: FULL")

    run_step(logger, "Fetch odds",   step_fetch_odds, force_fetch)
    run_step(logger, "Predictions",  step_predict)
    run_step(logger, "Closing odds",  step_closing_odds)
    run_step(logger, "Fetch results", step_fetch_results)
    run_step(logger, "Results",       step_results)


def step_backtest():
    from src.models.backtest_engine import run_backtest
    run_backtest()


def step_system_audit():
    """Cada clase de error que ya pasó, revisada igual cada semana
    (scripts/system_audit.py). Las salidas ya las revisó el evening."""
    from scripts.system_audit import run_system_audit
    run_system_audit(include_daily=False)


def step_espn_history():
    """Copas, Champions, Europa y Conference League y amistosos de ESPN
    (espn_matches): los últimos 5 de verdad en el dashboard y los días de
    descanso del modelo (src/features/espn_history.py). En el evening, antes
    de Predictions: el jueves de Europa League cuenta para el domingo."""
    from src.features.espn_history import refresh_espn_history
    refresh_espn_history()


def step_clubelo():
    """El Elo de ClubElo de los clubes de Europa, una vez por semana: con él
    el programa compara equipos de ligas distintas (src/features/clubelo.py)."""
    from src.features.clubelo import refresh_if_stale
    refresh_if_stale()


def step_program_picks():
    """Guarda el pick del programa de los próximos 3 días (lo que muestra el
    dashboard) para medir después cómo terminó. Solo DB, segundos. Después,
    el parlay de cada horario (3-nov-26; por horario desde el 4-nov), con los
    mismos momios y alineaciones.

    Antes, el horario viejo de un partido reprogramado (6-nov-26): solo se
    anulaba en el evening y en los resultados, y mientras tanto el closing lo
    seguía guardando y Próximos y "Partidos de hoy" lo mostraban dos veces."""
    _void_rescheduled()
    from src.models.program_picks import snapshot_picks
    snapshot_picks()
    from src.models.program_parlays import snapshot_parlays
    snapshot_parlays()


def step_logic_picks():
    """Picks por lógica (v2.23.0, 8-dic-26, el dueño eligió 1a, todos los mercados, 3a, 4a y 5a): un pick por
    partido de los próximos 3 días con los datos, la simulación y la lógica de un especialista, sin el
    mercado. Solo para ver y medir en el dashboard: no cambia el 🎯 ni llega a Telegram. Morning y evening,
    después de los picks del programa (src/models/logic_picks.py)."""
    from src.models.logic_picks import snapshot_logic
    snapshot_logic()


def step_output_checks():
    """Revisa que lo que sale tenga sentido (21-oct-26): liquidación con un
    cálculo independiente, resultados que faltan, pendientes atorados, xG y
    lo aprendido por el weekly. Cada problema es un ERROR y llega a Telegram
    en "errores tolerados". Ver src/utils/output_checks.py."""
    from src.utils.output_checks import run_output_checks
    run_output_checks()


def step_clv():
    from src.models.clv_tracker import update_clv
    update_clv()


def step_walkforward():
    from src.models.walkforward_backtest import run_walkforward
    run_walkforward(verbose=True)


def step_weekly_report():
    from scripts.notify_telegram import send_weekly_report
    send_weekly_report()


def step_calibration():
    from src.models.calibration_monitor import compute_calibration, check_calibration_alert
    from scripts.notify_telegram import send_message
    factors = compute_calibration(verbose=True)
    alert = check_calibration_alert(factors)
    if alert:
        send_message(alert)


def step_load_international():
    from scripts.load_international_data import load_international_data
    load_international_data(verbose=True)


def step_collect_events():
    from scripts.collect_match_events import collect_match_events
    collect_match_events(verbose=True)


def step_soccerdata_refresh():
    """xG real + goleadores de clubes (Understat, directo). Guarda en Neon;
    el pipeline solo lee. Si no llega nada se avisa, y es ERROR cuando el
    xG anterior está por vencer: hasta el 25-sep-26 este paso decía OK sin
    haber cargado nunca un dato. Ver soccerdata_feed.report_stale."""
    from src.features.soccerdata_feed import refresh_if_stale
    refresh_if_stale(force=True)


def step_understat_retry():
    """Si el weekly no pudo leer Understat, el morning reintenta cada día
    (2-nov-26); con el xG al día no pide nada."""
    from src.features.soccerdata_feed import refresh_if_stale
    refresh_if_stale()


def step_fit_dc_mle():
    from src.models.dc_mle_fitter import fit_dc_parameters
    fit_dc_parameters(verbose=True)


def step_dc_outdated():
    """Si cambió la memoria de Dixon-Coles (22-dic-26), lo reajusta antes del
    análisis en vez de esperar al weekly; si no, no hace nada."""
    from src.models.dc_mle_fitter import refit_if_outdated
    refit_if_outdated()


def step_drift_detection():
    """MEJORA #15 — drift detection automático cada semana.

    Compara últimos 30d vs ventana referencia (60-120d). Si detecta drift
    (KS p<0.05 o ΔBrier>0.05 o ΔROI>10pp), manda alerta a Telegram.
    """
    try:
        from src.models.drift_detector import detect_drift, format_drift_report
        from scripts.notify_telegram import send_message
        report = detect_drift(by_league=True)
        msg = format_drift_report(report, max_lines=15)
        # Solo enviar si hay alerta — no inundar el canal con "sin drift"
        if report.get("alerts"):
            send_message(msg)
            print(f"🚨 Drift detectado — {len(report['alerts'])} alertas → Telegram")
        else:
            print("✅ Sin drift detectado")
    except Exception as e:
        # Drift es informativo — un error no debe bloquear el weekly
        log.error(f"⚠️  Drift detection falló: {e}")


def step_clv_gate():
    """CLV como métrica de decisión: bloquea mercados con CLV significativamente
    negativo (IC95, n>=30, 2 semanas seguidas) y ligas con CLV <= -5%. Guarda
    el estado en la DB (model_state), que el prediction_pipeline lee en cada
    corrida como kill-switch dinámico.
    """
    try:
        from scripts.clv_gate import run_clv_gate
        result = run_clv_gate(verbose=True)
        # B2 (ronda 7): CLV por banda de desvío de las candidatas shadow
        from scripts.clv_gate import shadow_clv_bands
        shadow_clv_bands(verbose=True)
        if result.get("blocked"):
            from scripts.notify_telegram import send_message
            send_message(
                "🚦 <b>CLV GATE</b>\n\nMercados bloqueados por CLV negativo:\n"
                + "\n".join(f"• {m}" for m in result["blocked"])
                + "\n\nSe desbloquean solos si el CLV recupera."
            )
    except Exception as e:
        # Informativo — no debe bloquear el weekly
        log.error(f"⚠️  CLV gate falló: {e}")


def step_anchor_learning():
    """Aprende el peso del modelo frente al mercado por familia de mercado,
    con el CLV de las candidatas shadow (src/models/anchor_learner.py).
    El pipeline lo lee de la DB en la siguiente corrida."""
    from src.models.anchor_learner import run_anchor_learning, format_report, PRIOR_MODEL_WEIGHT
    state = run_anchor_learning(verbose=True)
    # Telegram solo si algún peso se movió del prior: silencio = sin novedad
    moved = [f for f, n in state.get("families", {}).items()
             if abs(n.get("weight", PRIOR_MODEL_WEIGHT) - PRIOR_MODEL_WEIGHT) > 1e-9]
    if moved:
        from scripts.notify_telegram import send_message
        send_message(format_report(state, html=True))


def step_side_bias():
    """Sesgo del modelo por lado (local/empate/visitante) contra Pinnacle,
    que el pipeline descuenta del 1X2 y sus derivados (src/models/side_bias.py).
    Telegram cuando la corrección cambia: silencio = sin novedad."""
    from src.models.side_bias import format_report, load_side_bias, moved, run_side_bias
    previous = load_side_bias()
    state = run_side_bias(verbose=True)
    if moved(state, previous):
        from scripts.notify_telegram import send_message
        send_message(format_report(state, previous, html=True))


def step_rule_evidence():
    """Reglas manuales contra RESULTADOS reales: liquida las shadow
    pendientes, arma la evidencia por regla (rule_evidence) y aprende la
    escala de los ajustes manuales (shade_learner), que el pipeline lee de
    la DB en la siguiente corrida. Telegram solo si algún veredicto ya
    tiene datos suficientes o si la escala se movió: silencio = sin novedad."""
    from src.models.save_bets import resolve_shadow_outcomes
    from src.models.rule_evidence import (read_resolved_shadow, run_rule_evidence,
                                          conclusive, format_report as evidence_report)
    from src.models.shade_learner import (run_shade_learning, PRIOR_SCALE,
                                          format_report as scale_report)
    _void_rescheduled()
    resolve_shadow_outcomes()
    df = read_resolved_shadow()
    evidence = run_rule_evidence(df, verbose=True)
    scales = run_shade_learning(df, verbose=True)
    moved = any(abs(n.get("scale", PRIOR_SCALE) - PRIOR_SCALE) > 1e-9
                for n in scales.get("families", {}).values())
    if conclusive(evidence) or moved:
        from scripts.notify_telegram import send_message
        send_message(evidence_report(evidence, html=True) + "\n\n"
                     + scale_report(scales, html=True))


def step_filter_learning():
    """Filtros de selección (entre semana, rango de cuota, ligas difíciles)
    prendidos o apagados según la evidencia de rule_evidence de esta semana, y
    el filtro por región del 🎯 (América, 2-nov-26) según los picks del
    programa (src/models/filter_learner.py). Telegram solo si alguno cambia."""
    from src.models.filter_learner import changed, format_report, load_filter_state, run_filter_learning
    previous = load_filter_state()
    state = run_filter_learning(verbose=True)
    if changed(previous, state):
        from scripts.notify_telegram import send_message
        send_message(format_report(state, previous, html=True))


def step_favourite_watch():
    """Los supuestos del 🎯 con todos los muy favoritos analizados, con pick o
    sin él: si siguen ganando más de lo que dice Pinnacle y cada cuánto paga
    el pago anticipado (src/models/favourite_watch.py, 11-nov-26). No cambia
    ningún pick. Telegram solo si el veredicto cambia."""
    from src.models.favourite_watch import changed, format_report, load_favourite_watch, run_favourite_watch
    previous = load_favourite_watch()
    state = run_favourite_watch(verbose=True)
    if changed(previous, state):
        from scripts.notify_telegram import send_message
        send_message(format_report(state, previous, html=True))


def step_h2h_watch():
    """Entre ellos, vigilado (src/models/h2h_watch.py, v2.22.0, 7-dic-26): si alguna señal de los duelos
    ("el que domina", "bestia negra", "maldición", duelos goleadores o cerrados) empieza a ganarle a las casas
    con los partidos que el programa analizó. Solo mide: no cambia ningún pick. Telegram solo cuando una pasa
    a "a favor"; cada semana sale en el reporte."""
    from src.models.h2h_watch import alert_text, changed, load_h2h_watch, run_h2h_watch
    previous = load_h2h_watch()
    state = run_h2h_watch(verbose=True)
    news = changed(previous, state)
    if news:
        from scripts.notify_telegram import send_message
        send_message(alert_text(state, news))


def step_style_watch():
    """El choque de estilos, vigilado (src/models/style_watch.py, v2.26.0, 10-dic-26): si el local que presiona
    contra un contragolpe, o el de contragolpe contra uno de posesión, empieza a ganar menos de lo que dicen las
    casas y deja dinero, avisa por Telegram una vez. Solo mide: no cambia ningún pick."""
    from src.models.style_watch import alert_text, changed, load_style_watch, run_style_watch
    previous = load_style_watch()
    state = run_style_watch(verbose=True)
    news = changed(previous, state)
    if news:
        from scripts.notify_telegram import send_message
        send_message(alert_text(state, news))


def step_timing_learning():
    """¿A qué hora se sostiene la ventaja contra Pinnacle? Bloquea para dinero
    real el horario que pierde contra el cierre (src/models/timing_learner.py).
    Telegram si un horario cambia o si ya hay veredicto con datos suficientes."""
    from src.models.timing_learner import (changed, format_report, has_verdict,
                                           load_timing_state, run_timing_learning)
    previous = load_timing_state()
    state = run_timing_learning(verbose=True)
    if changed(previous, state) or has_verdict(state):
        from scripts.notify_telegram import send_message
        send_message(format_report(state, previous, html=True))


def step_lineup_history():
    """Alineaciones de los partidos terminados de los últimos 10 días (ESPN,
    gratis) para saber quién es titular habitual y goleador, y la posición de
    los titulares que falte (26-nov-26: la defensa titular de cada equipo)."""
    from src.features.espn_lineups import backfill_lineups, fill_positions
    backfill_lineups(days=10)
    fill_positions()


def step_historical_odds():
    """Momios de cierre de football-data (Pinnacle, promedio y mejor cuota)
    → historical_odds: temporada en curso más las que falten."""
    from scripts.load_historical_odds import load_historical_odds
    load_historical_odds()


def step_edge_finder():
    """Buscador de ventajas: prueba cada idea contra años de momios reales,
    en tres periodos (src/models/edge_finder.py). Solo mide. Telegram si
    cambia lo que pasa o lo prometedor."""
    from src.models.edge_finder import changed, format_report, run_edge_finder
    from src.utils.model_state import load_state
    previous = load_state("edge_finder")
    report = run_edge_finder(verbose=True)
    if changed(previous, report):
        from scripts.notify_telegram import send_message
        send_message(format_report(report, html=True))


def step_sharp_reference():
    """¿Hay ventaja real? Apuestas y candidatas contra el cierre sin margen
    de Pinnacle, si su precio se mueve hacia el modelo y modelo vs Pinnacle
    en resultados (src/models/sharp_reference.py). Solo mide. Telegram cada
    semana en cuanto haya cierres válidos: es el termómetro del dueño."""
    from src.models.sharp_reference import format_report, has_data, run_sharp_reference
    from src.models.strategy_lab import format_lines, run_strategy_lab
    report = run_sharp_reference(verbose=True)
    # Laboratorio de estrategias (13-oct-26): varias formas de elegir
    # apuestas medidas a la vez contra el mismo cierre, sin dinero.
    lab = run_strategy_lab(verbose=True)
    from src.models.lineup_alerts import resolve_alerts, weekly_lines as lineup_lines
    try:
        print(f"📋 Alertas de alineación liquidadas: {resolve_alerts()}")
        alerts = lineup_lines()
    except Exception as e:
        log.error(f"❌ Resumen de alertas de alineación: {type(e).__name__}: {e}")
        alerts = []
    if has_data(report):
        from scripts.notify_telegram import send_message
        send_message(format_report(report, html=True) + "\n" + "\n".join(format_lines(lab) + alerts))


def step_shadow_reactivation():
    """Mercados de bloqueo fijo (away_win, AH con el local favorito) que
    vuelven solo con evidencia shadow contra el cierre."""
    from scripts.clv_gate import run_shadow_reactivation
    result = run_shadow_reactivation(verbose=True)
    if result.get("changed"):
        from scripts.notify_telegram import send_message
        send_message(
            "🔁 <b>REACTIVACIÓN POR SHADOW</b>\n\n"
            + "\n".join(f"• {g}: {'REACTIVADO' if on else 'bloqueado de nuevo'}"
                        for g, on in result["changed"].items())
            + "\n\nCriterio: CLV de sus candidatas shadow ≥ 0 con n ≥ 30."
        )


def step_evaluate_holdout():
    """Evalúa el modelo sobre el holdout congelado (últimos 45d, que la
    calibración ya NO usa para ajustar). Mide si generaliza o hay overfit.
    Incluye el reporte de slippage (odds vistas vs colocadas).
    """
    try:
        from scripts.evaluate_holdout import evaluate_holdout
        evaluate_holdout()
    except Exception as e:
        log.error(f"⚠️  Holdout evaluation falló: {e}")
    try:
        from src.models.save_bets import slippage_report
        rep = slippage_report()
        if rep.get("status") == "ok":
            print(f"   Slippage: n={rep['n']}  medio={rep['avg_slippage_prob']:+.4f} "
                  f"(prob) / {rep['avg_slippage_odds_pct']:+.2f}% (odds)")
        else:
            print("   Slippage: sin bets con odds_placed registrado aún")
    except Exception as e:
        log.error(f"⚠️  Slippage report falló: {e}")


def step_sanity_audit():
    """Auditor de sanidad: duplicados, xG, calibración rodante, bets dobles,
    resolución estancada, integridad. Alerta Telegram solo si falla algo."""
    try:
        from scripts.weekly_sanity_audit import run_sanity_audit
        run_sanity_audit(verbose=True)   # el Telegram de alertas lo manda el auditor
    except Exception as e:
        log.error(f"⚠️  Sanity audit falló: {e}")


def step_market_regime():
    """Monitor de régimen del mercado: vig promedio, bookmakers por partido
    y volatilidad de líneas. Si el mercado cambia (API, panel de books),
    los edges se distorsionan silenciosamente — esto lo detecta.
    """
    try:
        from scripts.market_regime_monitor import run_market_regime_monitor
        result = run_market_regime_monitor(verbose=True)
        if result.get("alerts"):
            from scripts.notify_telegram import send_message
            send_message(
                "🧭 <b>CAMBIO DE RÉGIMEN DEL MERCADO</b>\n\n"
                + "\n".join(f"• {a}" for a in result["alerts"])
            )
    except Exception as e:
        # Informativo — no debe bloquear el weekly
        log.error(f"⚠️  Market regime monitor falló: {e}")


def step_refresh_clv_cache():
    """MEJORA #14 — refresca el caché de CLV (DB model_state/clv_cache, con
    espejo en data/clv_cache.json) para que kelly_stake use el CLV trailing
    de la cohorte al modular kelly_fraction. Llamado en weekly.
    """
    try:
        from src.models.betting_engine import refresh_clv_cache
        result = refresh_clv_cache()
        n_markets = len(result.get("by_market", {}))
        if "error" in result:
            log.error(f"⚠️  CLV refresh falló: {result['error']}")
        else:
            print(f"✅ CLV cache refrescado: {n_markets} mercados")
    except Exception as e:
        log.error(f"⚠️  CLV refresh falló: {e}")


def run_closing(logger: Logger):
    """Cada 30 min (cron-job.org): momios de cierre pre-kickoff para el CLV
    (Mejora 6) y, con los momios recién recargados, el pick del programa de
    cada partido: el último antes del partido es el que cuenta. 26-oct-26:
    el pick se recalcula DESPUÉS de guardar las alineaciones publicadas
    (el dueño: "ponemos los picks mucho antes de que la lista de alineaciones
    esté lista"). v2.11.0 (8-nov-26): Telegram recibe solo los picks finales,
    en la última revisión antes de cada partido, con el parlay y quién falta."""
    skip = _closing_skip_reason()
    if skip:
        logger.log(f"💡 Cierre saltado: {skip}")
        return
    run_step(logger, "Pre-kickoff closing odds", step_pre_kickoff_closing)
    run_step(logger, "Marcadores del día (ESPN)", step_live_scores)
    run_step(logger, "Alineaciones publicadas", step_capture_lineups)
    run_step(logger, "Picks del programa", step_program_picks)
    run_step(logger, "Alertas de alineación", step_lineup_alerts)
    run_step(logger, "Partidos por bloques (Telegram)", step_match_blocks)
    run_step(logger, "Esperar alineaciones del parlay", step_wait_parlay_lineups)
    run_step(logger, "Parlays finales (Telegram)", step_final_alerts)


def _kickoffs_soon(hours: float) -> int:
    """Partidos que empiezan en las próximas `hours` horas (o empezaron hace 15 min)."""
    from sqlalchemy import text
    from config.database import engine
    with engine.connect() as conn:
        return int(conn.execute(text(
            "SELECT COUNT(*) FROM upcoming_matches WHERE match_date BETWEEN NOW() - INTERVAL '15 minutes' "
            "AND NOW() + make_interval(mins => :m)"), {"m": int(hours * 60)}).scalar() or 0)


def closing_skip_reason(level: str, minute: int, soon: int) -> str | None:
    """Función pura (11-nov-26). Modo ahorro: un cierre por hora (el de la
    primera media hora) salvo partidos en las próximas 2 h; esencial: solo con
    partidos en las próximas 2 h."""
    from src.utils.db_budget import KICKOFF_SOON_H
    if level == "normal" or soon > 0:
        return None
    if level == "ahorro" and minute < 30:
        return None
    return (f"modo {level} de la base (plan gratis de Neon) y ningún partido en las próximas "
            f"{KICKOFF_SOON_H} horas")


def _closing_skip_reason() -> str | None:
    level = _BUDGET.get("level", "normal")
    if level == "normal":
        return None
    try:
        from src.utils.db_budget import KICKOFF_SOON_H
        soon = _kickoffs_soon(KICKOFF_SOON_H)
    except Exception as e:                       # sin saberlo, se corre: el freno no apaga nada a ciegas
        log.warning(f"⚠️  Modo {level}: no se pudo ver si hay partidos pronto ({type(e).__name__}); el cierre corre")
        return None
    return closing_skip_reason(level, datetime.now().astimezone().minute, soon)


def step_espn_finals():
    """Marcador final, córners y tarjetas de ESPN de los últimos 3 días
    (live_scores): el dashboard los usa donde `matches` no los tiene (v2.5.1)."""
    from src.features.live_scores import backfill_finals
    backfill_finals(days=3)


def step_espn_stats():
    """Tiros, tiros a puerta y córners de ESPN para la MLS, Argentina, Brasil,
    México y otras ligas que football-data no los publica (2-nov-26): con
    ellos esas ligas tienen xG estimado, tiros y córners en el modelo. Antes
    de liquidar, para que un pick de córners encuentre su dato."""
    from src.features.espn_stats import load_espn_stats
    load_espn_stats()


def step_espn_style():
    """Cómo juega cada equipo (9-dic-26, v2.25.0): posesión, pases, balones
    largos, centros, presión y despejes de los partidos terminados de los
    últimos 4 días y el perfil de cada equipo (src/features/espn_style.py).
    Solo la tarjeta «Cómo juegan» del dashboard lo lee: el modelo y los picks
    no, hasta que la medición diga si sirve. Opcional (se salta en modo
    ahorro de la base)."""
    from src.features.espn_style import refresh_styles
    refresh_styles()


def step_capture_lineups():
    """El XI que ESPN publica ~1 h antes de cada partido (tabla lineups)."""
    from src.features.espn_lineups import capture_upcoming
    rows = capture_upcoming()
    print(f"📋 Alineaciones publicadas: {len(rows) // 2} partidos")


def step_lineup_alerts():
    """Si a un equipo le faltan 4+ titulares habituales, la alerta con el
    momio mínimo del rival y la revisión de Claude (el dashboard la muestra).
    v2.11.0: ya no sale aparte en Telegram; quién falta va en los picks finales."""
    from src.models.lineup_alerts import run_lineup_alerts
    run_lineup_alerts(capture=False, notify=False)


def step_match_blocks():
    """Los partidos en Telegram por bloques (20-nov-26, src/models/match_blocks.py): el bloque de antes de las
    12:00 (desde las 06:00) y el de las 12:00 en adelante, solo al dueño; los partidos que acaban de tener
    alineación y el último aviso, al dueño y al canal. Mensajes nuevos: nada se edita ni se fija. Reemplaza
    "Partidos de hoy" (un mensaje fijado que se editaba), el mensaje de la mañana y los picks finales de cada 🎯."""
    from src.models.match_blocks import run_match_blocks
    run_match_blocks()


def step_wait_parlay_lineups():
    """v2.18.0 (28-nov-26, el dueño eligió G1 tras el Hamburgo 0-0 Bayern): si a un
    parlay que se fija en esta revisión le falta la alineación de un partido de su
    primera hora, se espera (src/models/parlay_wait.py) y se rehacen picks y parlays
    con lo que llegue. Los partidos que acaban de tener alineación salen por bloques
    otra vez aquí (lo que ya se mandó no se repite)."""
    from src.models.parlay_wait import run_wait
    got = run_wait(started=_RUN_STARTED)
    if got.get("rebuilt"):
        step_match_blocks()


def step_final_alerts():
    """Los parlays finales en Telegram (v2.11.0, 8-nov-26): en la última revisión
    antes de su primer partido, una sola vez, solo al dueño. Desde el 20-nov los
    partidos (🎯 o no) van por bloques (step_match_blocks)."""
    from src.models.final_alerts import run_final_alerts
    run_final_alerts()


def run_weekly(logger: Logger):
    """Domingo: lo que aprende de lo recolectado, las cargas de datos, el
    ajuste Dixon-Coles, la auditoría del sistema y los reportes."""
    # 1) PRIMERO lo que aprende de datos ya recolectados (bets y
    #    shadow resueltos por evening/closing): solo DB, segundos en
    #    total, y no depende de las cargas de abajo. Ir antes las
    #    protege del timeout del job — las cargas tardan ~50 min
    #    (eventos 21', ligas extra 25') y un corte ahí dejaba al
    #    sistema una semana sin aprender.
    run_step(logger, "Calibration monitor",      step_calibration)
    run_step(logger, "CLV gate (kill-switch)",   step_clv_gate)
    run_step(logger, "Reactivación por shadow",  step_shadow_reactivation)
    run_step(logger, "Peso del modelo (ancla)",  step_anchor_learning)
    run_step(logger, "Sesgo por lado (Pinnacle)", step_side_bias)
    run_step(logger, "Evidencia de reglas",      step_rule_evidence)
    run_step(logger, "Filtros aprendidos",       step_filter_learning)
    run_step(logger, "Supuestos del 🎯 (favoritos)", step_favourite_watch, skip_at="esencial")
    run_step(logger, "Entre ellos (vigilancia)", step_h2h_watch, skip_at="esencial")
    run_step(logger, "Choque de estilos (vigilancia)", step_style_watch, skip_at="esencial")
    run_step(logger, "Referencia Pinnacle",      step_sharp_reference)
    run_step(logger, "Horario de apuesta",       step_timing_learning)
    run_step(logger, "Refresh CLV cache",        step_refresh_clv_cache)   # Mejora #14
    run_step(logger, "Holdout evaluation",       step_evaluate_holdout, skip_at="ahorro", own_bets=True)
    # 2) Cargas de datos (lentas) y el ajuste que depende de ellas
    run_step(logger, "Load historical data",     step_load_historical)
    run_step(logger, "Load international data",  step_load_international, skip_at="esencial")
    run_step(logger, "Collect match events",     step_collect_events, skip_at="esencial")
    run_step(logger, "Load extra leagues",       step_load_extra_leagues)
    run_step(logger, "Segundas divisiones (ESPN)", step_second_divisions)
    run_step(logger, "Historial K-League (TheSportsDB)", step_tsdb_history, skip_at="esencial")
    run_step(logger, "Momios históricos",        step_historical_odds, skip_at="ahorro")
    run_step(logger, "Alineaciones (ESPN)",      step_lineup_history)
    run_step(logger, "Buscador de ventajas",     step_edge_finder, skip_at="ahorro")
    run_step(logger, "Nombres de equipo y repetidos", step_team_names_check)
    run_step(logger, "Apuestas sin fuente con dato nuevo", step_resolve_stale)
    # run_step(logger, "Load MLB data",            step_load_mlb)  # desactivado — sin creditos MLB
    run_step(logger, "Soccerdata refresh (xG real)", step_soccerdata_refresh)
    run_step(logger, "Fit DC-MLE parameters",    step_fit_dc_mle)
    run_step(logger, "Auditoría del sistema",    step_system_audit)
    # 3) Monitores y reportes
    run_step(logger, "Drift detection",          step_drift_detection, skip_at="ahorro", own_bets=True)   # Mejora #15
    run_step(logger, "Market regime monitor",    step_market_regime, skip_at="ahorro")
    # La auditoría de sanidad NO corre aquí: la ejecuta su propio paso
    # en weekly.yml (if: always(), corre aunque el weekly falle).
    # Correrla en los dos sitios mandaba el mismo mensaje dos veces.
    run_step(logger, "Walk-forward backtest",    step_walkforward, skip_at="ahorro", own_bets=True)
    run_step(logger, "Weekly Telegram report",   step_weekly_report)


def run_results_only(logger: Logger):
    # Incluye fbdata backup: el late_results.yml a las 06:30 MX existe
    # justamente para atrapar corners/cards de Europa que ya sincronizó
    # fbdata. Sin esta línea ese cron descargaba goles via The Odds API
    # pero nunca tocaba fbdata → corners/cards se quedaban unresolved.
    run_step(logger, "Fetch results",                  step_fetch_results)
    run_step(logger, "Fetch results (fbdata backup)",  step_fetch_results_backup)
    run_step(logger, "Fetch results (TheSportsDB)",    step_fetch_results_tsdb)
    run_step(logger, "Partidos repetidos",             step_merge_duplicates)
    run_step(logger, "Results",                        step_results)
    run_step(logger, "Shadow results",                 step_shadow_results)
    run_step(logger, "CLV update",                     step_clv)
    run_step(logger, "Backtest",                       step_backtest, own_bets=True)


# ============================================================
# MAIN
# ============================================================
def main():
    parser = argparse.ArgumentParser(description="Orchestrator del Sports Betting Model")
    parser.add_argument(
        "--mode",
        choices=["morning", "evening", "full", "results", "weekly", "closing"],
        default="morning",
        help="Modo de ejecucion"
    )
    parser.add_argument(
        "--force-fetch",
        action="store_true",
        help="Forzar fetch de odds aunque el cache sea valido"
    )
    args = parser.parse_args()

    _rotate_logs()              # limpiar logs antiguos antes de cada ejecución
    down = _db_preflight()
    if down:
        # 11-nov-26: sin base, cada paso fallaba y llegaban errores a Telegram y
        # correos de GitHub cada 30 min. Ahora la corrida termina aquí, sin
        # error; el aviso claro lo manda el watchdog (4 veces al día como máximo).
        print(f"::warning::Base de datos sin conexión: {down}. La corrida no hace nada; avisa el watchdog.")
        log.warning(f"⚠️  Base de datos sin conexión: {down}. Modo {args.mode}: no se corre nada.")
        sys.exit(0)
    _budget_check()
    _check_world_cup_activation()  # activar Mundial 2026 si llegó la fecha
    _ensure_db_indexes()        # crear índices si no existen

    # ── Task locking: prevenir ejecuciones concurrentes ──────────────────
    if not _acquire_lock(args.mode):
        log.error("❌ Abortando: otra instancia del orchestrator está corriendo.")
        sys.exit(1)
    atexit.register(_release_lock)  # liberar lock al terminar (incluso en crash)

    logger = Logger(args.mode)
    start = datetime.now()
    logger.log(f"INICIO: {start.strftime('%Y-%m-%d %H:%M:%S')}")
    logger.log(f"Modo: {args.mode}  |  Force fetch: {args.force_fetch}")

    try:
        if args.mode == "morning":
            run_morning(logger, args.force_fetch)
        elif args.mode == "evening":
            run_evening(logger)
        elif args.mode == "full":
            run_full(logger, args.force_fetch)
        elif args.mode == "results":
            run_results_only(logger)
        elif args.mode == "closing":
            run_closing(logger)
        elif args.mode == "weekly":
            run_weekly(logger)
    except Exception as fatal:
        # ── Crash report a Telegram ──────────────────────────────────────
        logger.log(f"💀 ERROR FATAL: {fatal}")
        logger.log(traceback.format_exc())
        try:
            from scripts.notify_telegram import send_message
            tb_short = traceback.format_exc()[-500:]  # últimos 500 chars del traceback
            send_message(
                f"💀 <b>CRASH — orchestrator.py</b>\n\n"
                f"Modo: <code>{args.mode}</code>\n"
                f"Error: <code>{str(fatal)[:200]}</code>\n\n"
                f"<pre>{tb_short}</pre>\n\n"
                f"Revisa el log: {logger.log_file.name}"
            )
        except Exception:
            pass
        raise  # re-lanzar para que el exit code sea != 0
    finally:
        end = datetime.now()
        elapsed = (end - start).total_seconds()
        logger.log(f"\nFIN: {end.strftime('%Y-%m-%d %H:%M:%S')}  ({elapsed:.1f}s)")
        logger.log(f"Log guardado: {logger.log_file}")

        _record_run(args.mode, len(logger.failed_steps), elapsed)

        # ── Health check: resumen de salud del ciclo ──────────────────────
        # Solo para modos que generan apuestas (morning, evening, full).
        # (Desde el 20-nov-26 no hay mensaje de la mañana: get_last_picks_shown
        # queda en 0 y el aviso ya no dice cuántos 🎯 llevó.)
        if args.mode in ("morning", "evening", "full"):
            try:
                # (6-nov-26) ya no cuenta las "pending" de bets_history, que
                # dejó de llenarse el 25-sep-26: el aviso dice los 🎯 del mensaje.
                from scripts.notify_telegram import send_health_check, get_last_picks_shown
                picks_today = get_last_picks_shown()

                # Health check SOLO si algo falló (12-sep): el "Pipeline OK"
                # diario era ruido — el usuario ya recibe los picks (morning)
                # y el resumen (evening) como confirmación de que corrió.
                if logger.steps_ok < logger.steps_total:
                    send_health_check(
                        mode=args.mode,
                        picks_today=picks_today,
                        elapsed_seconds=elapsed,
                        steps_ok=logger.steps_ok,
                        steps_total=logger.steps_total,
                    )
            except Exception:
                pass  # nunca bloquear el finally por el health check
        elif logger.failed_steps:
            # Los modos sin health check (weekly, closing, results) fallaban
            # en silencio: el 21-sep "Load historical data" del weekly murió
            # y nadie se enteró. Aviso corto con los pasos caídos.
            try:
                from scripts.notify_telegram import send_message
                send_message(
                    f"🚨 <b>Pipeline {args.mode}: {len(logger.failed_steps)} "
                    f"paso(s) fallaron</b>\n\n"
                    + "\n".join(f"• {s}" for s in logger.failed_steps)
                    + "\n\nRevisa el log del run en GitHub Actions."
                )
            except Exception:
                pass

        logger.close()
        _release_lock()

    _report_tolerated_errors(args.mode)
    _report_warnings(args.mode)

    # Un paso fallido deja el run en ROJO en Actions. Antes salía verde
    # aunque fallara ("un fallo verde se ve igual que un día normal",
    # docs/OPERACION.md §2). Se evalúa al final: todos los pasos corren y
    # las notificaciones salen igual; solo cambia el código de salida.
    if logger.failed_steps:
        print(f"::error::{len(logger.failed_steps)} de {logger.steps_total} pasos "
              f"fallaron en modo {args.mode}: {', '.join(logger.failed_steps)}")
        sys.exit(1)

    # Telegram es el único canal de avisos: si un mensaje no se entregó, la
    # corrida termina en ROJO para que el aviso llegue por el correo de GitHub
    # (1-oct-26). Antes un token vencido o un bot bloqueado pasaban en verde.
    send_failures = _telegram_send_failures()
    if send_failures:
        print(f"::error::{len(send_failures)} mensaje(s) de Telegram no se entregaron "
              f"en modo {args.mode}: " + " | ".join(send_failures[:3]))
        sys.exit(1)


def _telegram_send_failures() -> list:
    mod = sys.modules.get("scripts.notify_telegram")
    return list(getattr(mod, "SEND_FAILURES", []) or [])


def db_down_reason(err: str) -> str:
    """En palabras: por qué no contesta la base."""
    if "quota" in err.lower():
        return "Neon la bloqueó por pasarse del límite del plan gratis"
    if "password authentication failed" in err:
        return "la contraseña de la base no sirve (secreto DB_URL)"
    return "no contesta (conexión)"


def _db_preflight(tries: int = 2, wait_s: float = 20.0) -> str | None:
    """None si la base contesta; si no, el motivo en palabras."""
    import time
    from sqlalchemy import text
    err = ""
    for i in range(tries):
        try:
            from config.database import engine
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return None
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            if "quota" in err.lower() or i == tries - 1:
                break
            time.sleep(wait_s)
    return db_down_reason(err)


def _budget_check() -> None:
    """El nivel del presupuesto de la base para esta corrida, y los avisos del
    dueño cuando cambia o cuando el pronóstico del mes pasa del 50% o del 75%
    (src/utils/db_budget.py). Nunca detiene la corrida."""
    try:
        from src.utils import db_budget as B
        from src.utils.model_state import load_state, save_state
        st = B.status()
        _BUDGET.update(st)
        log.info("📊 " + B.describe(st) + f" · modo {st['level']}")
        if not st.get("measured"):
            return
        prev = load_state("db_budget") or {}
        msgs, changed = budget_messages(st, prev)
        if changed:
            save_state("db_budget", changed, history=False)
        if msgs:
            from scripts.notify_telegram import send_message
            for m in msgs:
                send_message(m)
    except Exception as e:
        log.warning(f"⚠️  Presupuesto de la base: no se pudo revisar ({type(e).__name__}: {str(e)[:120]})")


def budget_messages(st: dict, prev: dict) -> tuple:
    """Función pura: (mensajes para el dueño, estado nuevo o None). Un mensaje
    al cambiar de modo; el aviso del 50%/75% una vez por mes (si el cambio de
    modo ya lo dice, no se repite). Con el plan de pago no hay freno: solo el
    aviso de la cuenta cuando se acerca al tope del dueño y cuando lo pasa
    (una vez cada uno por mes). Vencido el plan de pago, el recordatorio de
    bajar al gratis, una vez."""
    from src.utils import db_budget as B
    if st.get("paid_until"):
        stage = B.bill_stage(st)
        told = dict(prev.get("bill_alerted") or {})
        if stage <= told.get(st["month"], 0):
            return [], None
        told[st["month"]] = stage
        return [B.bill_message(st)], {**prev, "bill_alerted": told}
    old = prev.get("level", "normal")
    alerted = dict(prev.get("alerted") or {})
    msgs, state = [], dict(prev)
    due = st.get("downgrade_due")
    if due and prev.get("downgrade_reminded") != due:
        msgs.append(B.downgrade_message(st))
        state["downgrade_reminded"] = due
    said = len(msgs)
    if old != st["level"]:
        msgs.append(B.level_message(old, st["level"], st))
    pct = B.threshold_crossed(st, alerted)
    if pct:
        if len(msgs) == said:
            msgs.append(B.threshold_message(pct, st))
        alerted[st["month"]] = pct
    if old == st["level"] and not pct and not said:
        return msgs, None
    return msgs, {**state, "level": st["level"], "alerted": alerted}


def _record_run(mode: str, failed: int, seconds: float) -> None:
    """Registro de la corrida (24-sep-26): el watchdog avisa si el closing o
    el weekly dejan de correr (src/utils/pipeline_runs.py). Warning y no
    error: que falle el registro no es un fallo del pipeline.
    10-nov-26: también lo que leyó de la base (src/utils/db_meter.py), antes
    de contar el propio registro."""
    try:
        from src.utils import db_meter
        for line in db_meter.summary_lines():
            print(line)
        t = db_meter.totals()
        db_meter.mark_recorded()
    except Exception:
        t = {"rows": None, "cells": None, "bytes": None, "awake_s": None}
    try:
        from config.database import engine as _engine
        from src.utils.pipeline_runs import record_run
        record_run(_engine, mode, failed, seconds, t["rows"], t["cells"], t["bytes"], t["awake_s"])
    except Exception as e:
        log.warning(f"⚠️  No se pudo registrar la corrida: {type(e).__name__}: {e}")


def _report_tolerated_errors(mode: str) -> None:
    """
    Errores TOLERADOS: los que el código atrapa, registra como ERROR y deja
    seguir (sin tumbar el paso). Antes solo quedaban en el log — el apagón
    de 82 días de The Odds API fue una línea "❌ API error 401" por liga
    dentro de pasos que terminaban OK. Ahora se reportan en cada corrida:
    anotación ::warning:: en Actions + un Telegram con los primeros.
    """
    from src.utils.log import RUN_ISSUES
    tolerated = [m.strip() for m in RUN_ISSUES.errors()]
    if not tolerated:
        return
    print(f"::warning::{len(tolerated)} errores tolerados en modo {mode}: "
          + " | ".join(m[:140] for m in tolerated[:5]))
    try:
        import html
        from scripts.notify_telegram import send_message
        send_message(
            f"⚠️ <b>{mode}: {len(tolerated)} errores tolerados</b>\n"
            f"(la corrida siguió, pero algo falló)\n\n"
            + "\n".join(f"• {html.escape(m[:180])}" for m in tolerated[:8])
            + ("\n…" if len(tolerated) > 8 else "")
        )
    except Exception:
        pass



def _report_warnings(mode: str) -> None:
    """Los avisos (WARNING) no van a Telegram y se pierden entre miles de
    líneas: el de "presupuesto en pausa" que dejó sin cierres del 24 al 28 de
    octubre era uno más. Al final de cada corrida salen juntos y sin repetir,
    con un prefijo fijo para que una auditoría de logs los encuentre todos
    (29-oct-26)."""
    from src.utils.log import RUN_ISSUES
    seen = list(dict.fromkeys(m.strip() for m in RUN_ISSUES.warnings()))
    if seen:
        print(f"Avisos de la corrida ({mode}, {len(seen)} distintos): " + " | ".join(m[:160] for m in seen[:10])
              + (" | …" if len(seen) > 10 else ""))
    else:
        print(f"Avisos de la corrida ({mode}): ninguno")


if __name__ == "__main__":
    main()
