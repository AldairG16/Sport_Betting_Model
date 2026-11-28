"""
src/models/parlay_wait.py
=========================
Esperar la alineación de la primera hora del parlay (v2.18.0, 28-nov-26).

El dueño, el sábado 28-nov: "el programa sigue tomando como favorito al Bayern
cuando sus delanteros no son conocidos, no meten goles, ¿qué pasa ahí?". El pick
solo sí lo vio: a las 8:01 la alineación traía a Kane, Olise, Upamecano y Laimer
fuera, y el Bayern perdió el 🎯 (4+ fuera). Pero el parlay de 3 de las 8:00
(Frosinone, Bayern, Mainz) y el de 9 se habían fijado a las 7:31: su primer
partido (Frosinone vs Parma) era a las 8:00, y a las 7:31 ESPN solo tenía esa
alineación. Hamburgo 0-0 Bayern: los dos parlays perdieron solo por el Bayern
(Frosinone 3-0, Mainz 2-1, Leeds 3-0). Desde el 6-nov, 7 piernas que empezaban
30-60 min después del primer partido de su parlay entraron sin alineación.
Eligió (G1): esperarla.

El closing corre a las :00 y a las :30, y un parlay queda fijo LOCK_MINUTES antes
de su primer partido: lo fija la revisión de la media hora anterior. Ahí, si a un
parlay con bono que se fija le falta la alineación de un partido de su primera
hora (WAIT_LEGS_MIN, el primero incluido) de una liga que ESPN cubre, el closing
espera: vuelve a pedirle a ESPN las alineaciones cada POLL_SEC y, cuando llega
alguna de las que faltaban, rehace picks y parlays (sale el equipo con 4+ fuera,
como en el pick solo). Para a WAIT_BEFORE_MIN del primer partido, sin pasar de
RUN_BUDGET_MIN desde que arrancó la corrida (GitHub corta el closing a los 20
min), y entonces los rehace una última vez. El parlay sale a Telegram después
(Parlays finales), una sola vez, ya con lo que se vio. No gasta créditos de
momios: usa los que ya bajó la corrida.
"""

from datetime import datetime, timedelta, timezone

import pandas as pd
from sqlalchemy import text

from src.models import parlay_alerts as PA
from src.models import program_parlays as PL
from src.models import program_picks as PP
from src.utils.log import get_logger

log = get_logger(__name__)

WAIT_LEGS_MIN = 60        # los partidos de la primera hora del parlay (el primero incluido)
WAIT_BEFORE_MIN = 10      # se deja de esperar 10 min antes del primer partido (se fija a los 5)
RUN_BUDGET_MIN = 15       # desde que arrancó la corrida: closing.yml la corta a los 20 min
POLL_SEC = 150            # cada cuánto se le vuelve a pedir a ESPN
LATE_GAP_MIN = 25         # chequeo 24: un parlay con espera rehecho antes de esto no esperó
SINCE = "2026-11-29"      # el chequeo, desde que existe la espera (v2.18.0)


def _ts(v) -> datetime | None:
    t = pd.to_datetime(v, utc=True, errors="coerce")
    return None if t is None or pd.isna(t) else t.to_pydatetime()


def waiting_legs(legs: list, covered=None) -> dict:
    """Función pura: {parlay: piernas} de los partidos de la primera hora de cada
    parlay (WAIT_LEGS_MIN desde el primero, él incluido) que todavía no vieron la
    alineación y son de una liga que ESPN cubre (covered: sus ligas; las demás
    nunca la tienen). legs: piernas de program_parlays (slot, kind, seq,
    match_date, league, lineup)."""
    by = {}
    for x in legs:
        by.setdefault(PA.key_of(x), []).append(x)
    out = {}
    for key, ls in by.items():
        first = min(_ts(x["match_date"]) for x in ls)
        wait = [x for x in ls
                if _ts(x["match_date"]) - first <= timedelta(minutes=WAIT_LEGS_MIN)
                and covered is not None and x.get("league") in covered
                and not PL.lineup_ready(x.get("lineup"), x.get("league"), covered)]
        if wait:
            out[key] = wait
    return out


def first_kick(legs: list) -> datetime:
    return min(_ts(x["match_date"]) for x in legs)


def parlay_firsts(legs: list) -> dict:
    """{parlay: hora de su primer partido} (con todas sus piernas, no solo las que esperan)."""
    out = {}
    for x in legs:
        k, t = PA.key_of(x), _ts(x["match_date"])
        out[k] = min(out.get(k, t), t)
    return out


def deadline(firsts: list, started: datetime) -> datetime | None:
    """Función pura: hasta cuándo se espera: WAIT_BEFORE_MIN antes del primer
    partido que se fija, sin pasar de RUN_BUDGET_MIN desde que arrancó la corrida."""
    if not firsts:
        return None
    return min(min(firsts) - timedelta(minutes=WAIT_BEFORE_MIN), started + timedelta(minutes=RUN_BUDGET_MIN))


def arrived(rows: list, normalize=None) -> set:
    """Función pura: los partidos (match_key) con la alineación de los dos
    equipos en lo que acaba de bajar capture_upcoming."""
    sides = {}
    for r in rows or []:
        home, away = (r["team"], r["opponent"]) if r.get("is_home") else (r["opponent"], r["team"])
        sides.setdefault(PP.match_key(home, away, normalize), set()).add(bool(r.get("is_home")))
    return {k for k, s in sides.items() if s == {True, False}}


def _leg_key(x: dict, normalize=None) -> str:
    h, _, a = str(x["match"]).partition(" vs ")
    return PP.match_key(h, a, normalize)


def _hm(t: datetime, tz) -> str:
    return t.astimezone(tz).strftime("%H:%M")


def _rebuild() -> None:
    """Lo mismo que el closing después de guardar las alineaciones: picks, parlays
    y alertas de alineación (el dashboard las muestra). Sin bajar momios."""
    from src.models.lineup_alerts import run_lineup_alerts
    from src.models.program_parlays import snapshot_parlays
    from src.models.program_picks import snapshot_picks
    snapshot_picks()
    snapshot_parlays()
    run_lineup_alerts(capture=False, notify=False)


def run_wait(engine=None, started: datetime | None = None, now_fn=None, sleep=None, capture=None, rebuild=None,
             covered=None, normalize=None, tz=None) -> dict:
    """Closing, después de rehacer picks y parlays y antes de mandarlos: espera la
    alineación de la primera hora de los parlays que se fijan en esta revisión.
    Todo inyectable para las pruebas. Devuelve {waited, rebuilt, missing}."""
    if engine is None:
        from config.database import engine
    if now_fn is None:
        now_fn = lambda: datetime.now(timezone.utc)          # noqa: E731
    if sleep is None:
        import time
        sleep = time.sleep
    if capture is None:
        from src.features.espn_lineups import capture_upcoming as capture
    if covered is None:
        from src.features.espn_lineups import espn_leagues
        covered = set(espn_leagues())
    if normalize is None:
        from src.utils.team_normalizer import normalize_team as normalize
    if rebuild is None:
        rebuild = _rebuild
    if tz is None:
        from zoneinfo import ZoneInfo
        from config.settings import USER_TIMEZONE
        tz = ZoneInfo(USER_TIMEZONE)
    from src.models.final_alerts import cutoff
    now = now_fn()
    started = started or now

    def read(at):
        try:
            return pd.read_sql(text(PA._SQL), engine,
                               params={"now": at, "end": cutoff(at), "rule": PL.RULE}).to_dict("records")
        except Exception as e:
            if "does not exist" in str(e):                # la tabla nace con el primer parlay
                return []
            raise

    legs = read(now)
    wait = waiting_legs(legs, covered)
    if not wait:
        print("⏳ Parlays: ninguno que se fije ahora espera alineación")
        return {"waited": 0, "rebuilt": 0, "missing": []}
    # el parlay se fija con su PRIMER partido, aunque el que espera empiece después
    firsts = [t for k, t in parlay_firsts(legs).items() if k in wait]
    until = deadline(firsts, started)
    names = sorted({str(x.get("display") or x["match"]) for ls in wait.values() for x in ls})
    if until is None or until <= now:
        print(f"⏳ Parlays: falta la alineación de {', '.join(names)} y ya no da tiempo de esperarla")
        return {"waited": 0, "rebuilt": 0, "missing": names}
    print(f"⏳ Parlays: espero la alineación de {', '.join(names)} (primer partido a las {_hm(min(firsts), tz)}) "
          f"hasta las {_hm(until, tz)}")
    pending = {_leg_key(x, normalize) for ls in wait.values() for x in ls}
    waited, rebuilt = 0, 0
    while pending and now < until:
        sleep(max(1.0, min(POLL_SEC, (until - now).total_seconds())))
        waited += 1
        now = now_fn()
        try:
            got = arrived(capture(), normalize) & pending
        except Exception as e:                            # ESPN caído: se sigue esperando hasta la hora
            log.warning(f"⚠️  Alineaciones de ESPN mientras espera el parlay: {type(e).__name__}: {str(e)[:120]}")
            got = set()
        if got or now >= until:
            rebuild()
            rebuilt += 1
            # el parlay rehecho puede traer otro partido de su primera hora sin alineación
            again = waiting_legs(read(now), covered)
            pending = {_leg_key(x, normalize) for ls in again.values() for x in ls}
            if got:
                print(f"📋 Parlays: llegó la alineación de {len(got)} partido(s) a las {_hm(now, tz)}; rehechos")
    left = sorted(pending)
    print(f"⏳ Parlays: esperé {waited} vuelta(s), rehechos {rebuilt} vez(es)"
          + (f"; siguen sin alineación: {', '.join(left)} (el parlay sale con ⏳ en esos)" if left else
             "; ya vieron todas las alineaciones de su primera hora"))
    return {"waited": waited, "rebuilt": rebuilt, "missing": left}


def unwaited(legs: list, covered=None, since=SINCE) -> list:
    """Chequeo 24 (función pura): los parlays con bono ya fijos con un partido de su
    primera hora sin alineación que se rehicieron por última vez más de
    LATE_GAP_MIN antes de su primer partido: la espera no corrió (o no corrió la
    revisión de antes). legs: slot, kind, seq, match, match_date, league,
    lineup, picked_at."""
    by = {}
    for x in legs:
        by.setdefault(PA.key_of(x), []).append(x)
    since = _ts(since)
    out = []
    for key, ls in by.items():
        first = first_kick(ls)
        if since is not None and first < since:
            continue
        wait = waiting_legs(ls, covered).get(key)
        if not wait:
            continue
        built = max((_ts(x.get("picked_at")) for x in ls if _ts(x.get("picked_at"))), default=None)
        if built is None or built < first - timedelta(minutes=LATE_GAP_MIN):
            kind, seq = ls[0].get("kind") or "horario", int(ls[0].get("seq") or 1)
            out.append(f"{kind} {seq} de {first:%d-%m %H:%M} UTC: sin esperar la alineación de "
                       + ", ".join(sorted(str(x["match"]) for x in wait))
                       + (f" (rehecho a las {built:%H:%M})" if built else ""))
    return out
