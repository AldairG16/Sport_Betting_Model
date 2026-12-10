"""
Los picks castigados (v2.27.0, 10-dic-26).

El dueño: "vamos a empezar a castigar ... picks, tenemos algunos picks en donde
tenemos más pérdidas que victorias ... se seguirán guardando y el programa
seguirá aprendiendo de ellos, pero que ya no aparezcan en los resultados
principales, si no que en el dashboard aparezcan en los castigados, y que no
afecte al dinero que se va ganando o perdiendo".

Un TIPO de pick (Gana el local, No anotan ambos, Menos de 2.5 goles, Más
córners…; córners y tarjetas sin la línea) se castiga cuando, con MIN_PICKS o
más cobrados desde el modelo corregido (22-oct, lo mismo que cuenta
Resultados, sin los de poca historia), lleva más perdidas que ganadas. Regresa
solo cuando vuelve a tener tantas ganadas como perdidas: sus picks se siguen
guardando y cobrando, y esos resultados cuentan en su récord.

El pick castigado se guarda igual en program_picks (punished = TRUE) y todo lo
que aprende de program_picks lo sigue leyendo. Lo que ve el dueño no: Próximos,
Partidos, Resultados, el dinero, el encabezado y Telegram lo dejan fuera; la
pestaña Castigados lo muestra con su propio dinero. El 🎯 nunca se castiga: tiene
su propia regla (un favorito claro casi nunca pierde más de lo que gana).

Medido antes (scratch castigo1210, 10-dic-26): en 126 mil picks de 2012 a 2026,
castigar los tipos con más perdidas que ganadas deja lo que queda en −6.9% en
vez de −10.0% al momio promedio; castigar ligas, entre 0 y +1.2 puntos. La
mejora viene de apartar los picks que por su momio ganan menos de la mitad,
no de que la racha siga. Con los picks reales desde el 1-nov: +467 pesos
apostando 50 contra +128 de las ligas.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from sqlalchemy import text

from src.utils.log import get_logger

log = get_logger(__name__)

STATE_KEY = "pick_punish"
MIN_PICKS = 10                      # cobrados (ganados + perdidos) para juzgar un tipo
SINCE = "2026-10-22"                # el modelo corregido: lo mismo que cuenta Resultados (board.MODEL_FIXED)
LOW_HISTORY = "Poca historia"       # = program_picks.LOW_HISTORY: se ven, pero no cuentan en Resultados
CHANGES_KEPT = 60                   # cuántas entradas y salidas se guardan para la pestaña
WIN_LIKE = ("win", "half_win")
LOSS_LIKE = ("loss", "half_loss")

TYPE_NAMES = {
    "home_win": "Gana el local", "draw": "Empate", "away_win": "Gana el visitante",
    "dc_1x": "Local o empate", "dc_x2": "Visitante o empate", "dc_12": "Cualquiera gana",
    "over25": "Más de 2.5 goles", "under25": "Menos de 2.5 goles",
    "over_1.5": "Más de 1.5 goles", "under_1.5": "Menos de 1.5 goles",
    "over_3.5": "Más de 3.5 goles", "under_3.5": "Menos de 3.5 goles",
    "btts": "Ambos anotan", "btts_no": "No anotan ambos",
    "corners_over": "Más córners", "corners_under": "Menos córners",
    "cards_over": "Más tarjetas", "cards_under": "Menos tarjetas",
}

# El récord de cada mercado, ya agregado (una fila por mercado: unas 20; plan gratis de Neon)
RECORD_SQL = f"""
    SELECT market,
           COUNT(*) FILTER (WHERE result IN ('win', 'half_win')) AS won,
           COUNT(*) FILTER (WHERE result IN ('loss', 'half_loss')) AS lost,
           COALESCE(SUM(profit) FILTER (WHERE result IN ('win', 'half_win', 'loss', 'half_loss', 'push')), 0) AS units
    FROM program_picks
    WHERE market IS NOT NULL AND result IN ('win', 'half_win', 'loss', 'half_loss', 'push')
      AND match_date >= CAST('{SINCE}' AS timestamptz)
      AND (reason IS NULL OR reason NOT LIKE '{LOW_HISTORY}%')
    GROUP BY market
"""


def is_true(v) -> bool:
    """¿La columna punished dice que sí? (bool de Python o de numpy; NULL, NaN o "" = no)."""
    if isinstance(v, str):
        return v.strip().lower() == "true"
    try:
        import numpy as np
        if isinstance(v, np.bool_):
            return bool(v)
    except ImportError:
        pass
    return v is True


def pick_type(market) -> str | None:
    """El tipo de un pick: su mercado; córners y tarjetas sin la línea
    ('corners_under_9.5' → 'corners_under')."""
    m = str(market or "")
    if not m:
        return None
    return re.sub(r"^((?:corners|cards)_(?:over|under))_.*$", r"\1", m)


def type_name(key: str) -> str:
    return TYPE_NAMES.get(key, key)


def records(rows: list) -> dict:
    """Función pura: {tipo: {won, lost, units}} de las filas de RECORD_SQL."""
    out = {}
    for r in rows or []:
        k = pick_type(r.get("market"))
        if not k:
            continue
        rec = out.setdefault(k, {"won": 0, "lost": 0, "units": 0.0})
        rec["won"] += int(r.get("won") or 0)
        rec["lost"] += int(r.get("lost") or 0)
        rec["units"] = round(rec["units"] + float(r.get("units") or 0), 4)
    return out


def is_punished(rec: dict) -> bool:
    """MIN_PICKS o más cobrados y más perdidas que ganadas."""
    won, lost = int(rec.get("won") or 0), int(rec.get("lost") or 0)
    return won + lost >= MIN_PICKS and lost > won


def evaluate(rows: list, previous: dict | None = None, now=None) -> dict:
    """Función pura: el estado nuevo con el récord de ahora (rows de RECORD_SQL)
    y el anterior. Cada tipo: su récord, si está castigado, desde cuándo y,
    si regresó, cuándo. changes: las entradas y salidas, de la más reciente."""
    now = (now or datetime.now(timezone.utc)).isoformat()
    prev_types = (previous or {}).get("types") or {}
    changes = list((previous or {}).get("changes") or [])
    types = {}
    for k, rec in sorted(records(rows).items()):
        before = prev_types.get(k) or {}
        on = is_punished(rec)
        was = bool(before.get("punished"))
        since, back = before.get("since"), before.get("back")
        if on and not was:
            since, back = now, None
            changes.insert(0, {"type": k, "name": type_name(k), "what": "castigado", "at": now,
                               "won": rec["won"], "lost": rec["lost"]})
        elif was and not on:
            back = now
            changes.insert(0, {"type": k, "name": type_name(k), "what": "regresó", "at": now,
                               "won": rec["won"], "lost": rec["lost"]})
        types[k] = {"name": type_name(k), **rec, "punished": on,
                    "since": since if on else None, "back": back if not on else None,
                    "last_since": since}            # desde cuándo estuvo castigado la última vez
    return {"updated": now, "min_picks": MIN_PICKS, "counted_since": SINCE, "types": types,
            "punished": sorted(k for k, t in types.items() if t["punished"]),
            "changes": changes[:CHANGES_KEPT]}


def flag(market, why, punished) -> bool | None:
    """¿Este pick sale castigado? None sin pick; el 🎯 (sin motivo) nunca."""
    if not market:
        return None
    return bool(why) and pick_type(market) in set(punished or ())


def _read_state(conn) -> dict | None:
    row = conn.execute(text("SELECT value FROM model_state WHERE key = :k"), {"k": STATE_KEY}).first()
    v = row[0] if row else None
    return (json.loads(v) if isinstance(v, str) else dict(v)) if v is not None else None


def compute(engine) -> dict | None:
    """El estado de ahora (récord de program_picks + el estado anterior). None
    si no se pudo leer: entonces quien pregunta usa el anterior (previous)."""
    try:
        with engine.connect() as conn:
            rows = [dict(r) for r in conn.execute(text(RECORD_SQL)).mappings()]
            try:
                prev = _read_state(conn)
            except Exception:
                prev = None             # model_state nace con lo primero que se aprende
        return evaluate(rows, prev)
    except Exception as e:
        if "does not exist" in str(e):  # program_picks nace con el primer pick
            return evaluate([], None)
        log.error(f"❌ Picks castigados: no se pudo leer el récord ({type(e).__name__}: {str(e)[:120]}) "
                  f"— se usan los castigados de la corrida anterior")
        return None


def previous(engine) -> dict | None:
    """El estado guardado (para cuando compute no pudo leer el récord)."""
    try:
        with engine.connect() as conn:
            return _read_state(conn)
    except Exception:
        return None


def save(conn, state: dict) -> None:
    """Guarda el estado con la conexión de quien guarda los picks (misma
    transacción: la marca de cada pick y la lista de castigados cuadran).
    La historia solo cuando entra o sale un tipo."""
    from src.utils.model_state import _DDL_HISTORY, _DDL_STATE
    payload = json.dumps(state, default=str)
    conn.execute(text(_DDL_STATE))
    conn.execute(text("""
        INSERT INTO model_state (key, value, updated_at) VALUES (:k, CAST(:v AS jsonb), NOW())
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
    """), {"k": STATE_KEY, "v": payload})
    if state.get("changes") and state["changes"][0].get("at") == state.get("updated"):
        conn.execute(text(_DDL_HISTORY))
        conn.execute(text("""
            INSERT INTO model_state_history (key, value, fitted_at) VALUES (:k, CAST(:v AS jsonb), NOW())
        """), {"k": STATE_KEY, "v": payload})


def mismatches(rows: list, punished) -> list:
    """Función pura para el chequeo de salidas: los picks por jugar cuya marca
    no cuadra con la lista de castigados guardada en la misma corrida (rows:
    match, market, reason, punished). Un 🎯 castigado también es error."""
    bad = []
    for r in rows or []:
        why = r.get("reason")
        why = why if isinstance(why, str) and why else None
        want = bool(flag(r.get("market"), why, punished))
        got = is_true(r.get("punished"))
        if want != got:
            bad.append(f"{r.get('match')} ({type_name(pick_type(r.get('market')))}: "
                       f"{'debía salir castigado' if want else 'salió castigado sin deber'})")
    return bad
