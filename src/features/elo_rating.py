import pandas as pd
from config.database import engine
from src.utils.team_normalizer import normalize_team

# 🔥 CONFIGURACIÓN PRO
BASE_ELO = 1500
K_BASE = 20
HOME_ADVANTAGE_ELO = 80   # ventaja local en puntos ELO
GOAL_DIFF_MULT = 0.25     # impacto diferencia de goles
DECAY = 0.999             # recency (más peso a partidos recientes)

# Solo partidos con marcador (22-oct-26): uno sin goles daba K = NaN y el
# NaN contagiaba a los dos equipos y luego a cada rival. Dos partidos (Grecia
# 2019, Ligue 2 dic-2025) dejaron 107 equipos en NaN (toda la Ligue 1 y
# Grecia, 34 de 40 en LaLiga, 32 de 36 en la Champions) y el ensemble
# descartaba el Elo sin avisar. Con el Elo arreglado, en los 35 partidos
# que cambiaban el 1X2 quedó más cerca de Pinnacle: mediana 7.1 → 5.5 pts.
_WHERE = """(league IS NULL OR league LIKE 'soccer%%' OR league LIKE 'fifa%%' OR league LIKE 'uefa%%')
          AND home_goals IS NOT NULL AND away_goals IS NOT NULL"""
_ROWS_SQL = f"""
        SELECT home_team, away_team, home_goals, away_goals, date
        FROM matches
        WHERE {_WHERE}{{extra}}
        ORDER BY date
    """      # sin parámetros, como siempre: la fecha de corte la arma _cut_sql
# La huella de lo ya contado (1-dic-26): cuántos partidos y un hash de cada uno
# (fecha, equipos y marcador). Si un partido viejo cambia, se borra o llega
# tarde, la huella cambia y el Elo se recalcula entero.
_PRINT_SQL = f"""
        SELECT COUNT(*) AS n,
               COALESCE(SUM(hashtextextended(concat_ws('|', date, home_team, away_team, home_goals, away_goals), 0)), 0)::text AS h
        FROM matches
        WHERE {_WHERE}{{extra}}
    """
STATE_KEY = "elo_state"
SAFE_DAYS = 3             # lo de los últimos días todavía cambia (resultados tardíos): siempre se relee


def _update(elo: dict, row) -> None:
    """Un partido: el Elo de los dos equipos (las mismas cuentas de siempre)."""

    # Claves normalizadas: los consumidores (prediction_pipeline) hacen
    # lookup con normalize_team(); sin esto, equipos cargados con nombres
    # crudos siempre caían en el default 1500.
    home = normalize_team(row.home_team)
    away = normalize_team(row.away_team)

    # inicializar
    elo.setdefault(home, BASE_ELO)
    elo.setdefault(away, BASE_ELO)

    # =========================
    # EXPECTED SCORE (con home advantage)
    # =========================

    home_elo_adj = elo[home] + HOME_ADVANTAGE_ELO
    away_elo_adj = elo[away]

    home_exp = 1 / (1 + 10 ** ((away_elo_adj - home_elo_adj) / 400))
    away_exp = 1 - home_exp

    # =========================
    # RESULTADO REAL
    # =========================

    if row.home_goals > row.away_goals:
        home_score = 1
        away_score = 0
    elif row.home_goals < row.away_goals:
        home_score = 0
        away_score = 1
    else:
        home_score = 0.5
        away_score = 0.5

    # =========================
    # 🔥 MARGIN OF VICTORY
    # =========================

    goal_diff = abs(row.home_goals - row.away_goals)

    if goal_diff <= 1:
        mult = 1
    else:
        mult = 1 + (goal_diff - 1) * GOAL_DIFF_MULT

    # =========================
    # 🔥 DYNAMIC K FACTOR
    # =========================

    K = K_BASE * mult

    # =========================
    # UPDATE
    # =========================

    elo[home] += K * (home_score - home_exp)
    elo[away] += K * (away_score - away_exp)

    # =========================
    # 🔥 DECAY (recency weighting)
    # =========================
    # Decaer hacia la media (BASE_ELO), no hacia 0: antes era
    # `elo[x] *= DECAY`, que arrastraba el rating hacia 0 por número
    # de partidos jugados en la ventana.
    elo[home] = BASE_ELO + (elo[home] - BASE_ELO) * DECAY
    elo[away] = BASE_ELO + (elo[away] - BASE_ELO) * DECAY


def _cut_sql(op: str, cut: str) -> str:
    """" AND date <= 'AAAA-MM-DD'" (la fecha la calcula compute_elo: se valida igual)."""
    from datetime import date
    return f" AND date {op} '{date.fromisoformat(cut).isoformat()}'"


def _rows(extra: str = "") -> pd.DataFrame:
    df = pd.read_sql(_ROWS_SQL.format(extra=extra), engine)
    return df.dropna(subset=["home_goals", "away_goals"])


def _play(elo: dict, df: pd.DataFrame) -> dict:
    for _, row in df.iterrows():
        _update(elo, row)
    return elo


def _version() -> str | None:
    """Las cuentas y los nombres con que se guardó el Elo: si cambian (otro
    alias, otra constante), lo guardado no vale. None si no se puede saber."""
    try:
        import hashlib
        import json
        from pathlib import Path
        from src.utils import team_normalizer as tn
        maps = [tn.TEAM_NAME_MAP, tn.TEAM_ALIASES, tn.NATIONAL_TEAM_ALIASES, tn.LEARNED_TEAM_ALIASES]
        src = Path(__file__).read_text(encoding="utf-8") + Path(tn.__file__).read_text(encoding="utf-8")
        blob = src + json.dumps([sorted((str(k), str(v)) for k, v in m.items()) for m in maps])
        return hashlib.sha1(blob.encode("utf-8")).hexdigest()
    except Exception:
        return None


def _fingerprint(cut: str) -> tuple:
    r = pd.read_sql(_PRINT_SQL.format(extra=_cut_sql("<=", cut)), engine).iloc[0]
    return int(r["n"]), str(r["h"])


def compute_elo(today=None):
    """El Elo de cada equipo con todos los partidos con marcador, en orden.

    1-dic-26 (plan gratis de Neon): morning y evening releían los ~70,000
    partidos (7 MB cada vez, 14 MB al día) para sumarles los de un día. Ahora se
    guarda el Elo de hasta hace SAFE_DAYS días (model_state 'elo_state') con la
    huella de esos partidos; si la huella y las cuentas siguen igual, solo se
    leen los partidos de después y se juegan encima, en el mismo orden: da lo
    mismo que contarlo todo. Si algo cambió (un partido viejo corregido, uno que
    llegó tarde, una fusión de repetidos, otro alias), se cuenta todo como antes."""
    from datetime import datetime, timedelta, timezone
    from src.utils.model_state import load_state, save_state
    today = pd.Timestamp(today or datetime.now(timezone.utc).date())
    cut = str((today - timedelta(days=SAFE_DAYS)).date())
    version = _version()
    saved = load_state(STATE_KEY) if version else None
    try:
        # la huella antes de leer: un partido que entra mientras tanto queda fuera de
        # la huella y la próxima corrida cuenta todo (nunca al revés)
        printed = _fingerprint(cut) if version else None
        if (saved and saved.get("version") == version and saved.get("cut") and saved["cut"] <= cut
                and isinstance(saved.get("elo"), dict)
                and (printed if saved["cut"] == cut else _fingerprint(saved["cut"])) == (int(saved["n"]), str(saved["h"]))):
            elo = dict(saved["elo"])
            tail = _rows(_cut_sql(">", saved["cut"]))
            done = tail[pd.to_datetime(tail["date"]) <= pd.Timestamp(cut)]
            rest = tail[pd.to_datetime(tail["date"]) > pd.Timestamp(cut)]
            print(f"   Elo: {len(tail)} partidos desde el {saved['cut']} sobre lo guardado")
        else:
            df = _rows()
            elo = {}
            done = df[pd.to_datetime(df["date"]) <= pd.Timestamp(cut)]
            rest = df[pd.to_datetime(df["date"]) > pd.Timestamp(cut)]
    except Exception as e:                                # sin huella: todo, como antes
        print(f"   Elo: se cuenta todo ({type(e).__name__})")
        return _play({}, _rows())
    _play(elo, done)
    if printed and (not saved or saved.get("cut") != cut or len(done)):
        try:
            n, h = printed
            save_state(STATE_KEY, {"version": version, "cut": cut, "n": n, "h": h,
                                   "elo": {k: float(v) for k, v in elo.items()}}, history=False)
        except Exception as e:
            print(f"   Elo: no se guardó para la próxima ({type(e).__name__})")
    return _play(elo, rest)
