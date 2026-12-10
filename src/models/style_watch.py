"""
src/models/style_watch.py
=========================
El choque de estilos, vigilado cada semana (v2.26.0, 10-dic-26).

El dueño pidió que el programa aprenda cómo juega cada equipo y cómo se favorecen entre ellos. En 22 mil
partidos de 2023-26 (src/features/espn_style.py, docs/07) el choque de estilos ya estaba en los momios de goles
y de ganador, salvo una pista: con un equipo de contragolpe en la cancha, el local gana menos de lo que esperan
las casas, en las dos épocas. Con 13 choques × 3 resultados probados no alcanza para tocar el 🎯. Eligió (2a)
vigilarla cada semana solo para medir y que avise si se confirma. Esto no cambia ningún pick.

Las dos señales, con las etiquetas que tenían los equipos ANTES del partido (style_snapshots, las guarda el
snapshot de «Por lógica» con team_style) y los partidos que el programa analizó (model_vs_sharp):
  - presiona_contra: el local presiona arriba y la visita juega al contragolpe → a que NO gana el local;
  - contra_posesion: el local juega al contragolpe y la visita a la posesión → a que NO gana el local.
Cada una contra lo que decía Pinnacle sin margen y lo que deja apostando 50 a cada uno al momio PROMEDIO de
las casas (el más parecido a PlayDoit; "no gana el local" = empate o visita). Veredicto como en h2h_watch: con
MIN_N partidos, "a favor" si gana más de lo que decían las casas Y deja dinero, los dos más allá del azar (Z,
corregido por mirar cuatro a la vez). Entonces llega un aviso por Telegram, una vez.

10-dic-26: de las 22 ideas de "lo que el mercado no ve" (docs/07) quedó la pista de "los dos se meten atrás" →
empate. El dueño: "puede ser empate o pocos goles": se vigilan las dos apuestas (empate contra Pinnacle;
menos de 2.5 contra el mercado sin margen, `mkt_over25`).
"""

import pandas as pd
from sqlalchemy import text

from src.models.favourite_watch import _money, _stats
from src.models.h2h_watch import _dc, _num, price_for, price_index, PRICES_SQL
from src.utils.log import get_logger

log = get_logger(__name__)

STATE_KEY = "style_watch"
SINCE = "2026-12-10"          # el primer día con las etiquetas guardadas antes del partido
MIN_N = 100
Z = 2.50                      # cuatro señales a la vez: 0.05 / 4 a dos colas

SIGNALS = (
    ("presiona_contra", "Local que presiona arriba contra visita de contragolpe, a que no gana el local"),
    ("contra_posesion", "Local de contragolpe contra visita de posesión, a que no gana el local"),
    ("atras_empate", "Los dos se meten atrás, a empate"),
    ("atras_menos", "Los dos se meten atrás, a menos de 2.5 goles"),
)
SHORT = {"presiona_contra": "Presión de local contra contragolpe",
         "contra_posesion": "Contragolpe de local contra posesión",
         "atras_empate": "Los dos atrás, a empate", "atras_menos": "Los dos atrás, a menos de 2.5"}
# 2023-26 (estilo1209/s9_hist.py y s12_back_hist.py, 10-dic-26): de cada 100 salió / decían las casas, y lo que
# dejó apostarlo siempre al momio promedio por cada 100 apostados. Menos de 2.5 con los dos atrás salió al revés
# (49.7 contra 52.5: 56.4 y 46.9 en las dos épocas); se vigila porque el dueño lo pidió
HISTORY = {"presiona_contra": {"n": 676, "won": 47.2, "said": 43.3, "per_100": -0.3},
           "contra_posesion": {"n": 734, "won": 78.9, "said": 74.4, "per_100": 0.5},
           "atras_empate": {"n": 651, "won": 30.3, "said": 27.7, "per_100": 2.3},
           "atras_menos": {"n": 364, "won": 49.7, "said": 52.5, "per_100": -11.0}}
OUTCOME = {"presiona_contra": "no ganó el local", "contra_posesion": "no ganó el local",
           "atras_empate": "empataron", "atras_menos": "hubo menos de 2.5 goles"}
VERDICTS = {"a favor": "le está ganando a las casas y deja dinero al precio promedio",
            "sin evidencia": "todavía no se distingue del azar",
            "insuficiente": "todavía son pocos partidos para opinar"}

SNAP_DDL = """
    CREATE TABLE IF NOT EXISTS style_snapshots (
        match TEXT NOT NULL, match_date TIMESTAMPTZ NOT NULL,
        home_labels TEXT, away_labels TEXT, captured_at TIMESTAMPTZ DEFAULT NOW(),
        PRIMARY KEY (match, match_date))
"""

ROWS_SQL = """
    WITH s AS (
        SELECT match, match_date, home_labels, away_labels,
               split_part(match, ' vs ', 1) AS h, split_part(match, ' vs ', 2) AS a
        FROM style_snapshots
        WHERE match_date >= :since AND match_date < NOW() - INTERVAL '30 hours'
    ), m AS (
        SELECT DISTINCT ON (v.match, v.match_date) v.match, v.match_date, v.pin_home, v.pin_draw, v.pin_away,
               v.mkt_over25
        FROM model_vs_sharp v JOIN s ON s.match = v.match AND s.match_date = v.match_date
        WHERE v.skipped_at IS NULL AND v.pin_home IS NOT NULL
        ORDER BY v.match, v.match_date, v.created_at DESC
    ), res AS (
        SELECT DISTINCT ON (s.match, s.match_date) s.match, s.match_date, x.home_goals AS hg, x.away_goals AS ag
        FROM s JOIN matches x ON LOWER(x.home_team) = s.h AND LOWER(x.away_team) = s.a
        WHERE x.home_goals IS NOT NULL AND x.away_goals IS NOT NULL
          AND x.date BETWEEN CAST(s.match_date AS date) - 1 AND CAST(s.match_date AS date) + 1
        ORDER BY s.match, s.match_date, x.date
    )
    SELECT s.match, s.match_date, s.home_labels, s.away_labels, m.pin_home, m.pin_draw, m.pin_away, m.mkt_over25,
           res.hg, res.ag
    FROM s JOIN m ON m.match = s.match AND m.match_date = s.match_date
    JOIN res ON res.match = s.match AND res.match_date = s.match_date
"""


def _labels(v) -> set:
    return {x for x in str(v or "").split(",") if x}


def tag_rows(rows: list, styles: dict | None, key=None) -> list:
    """Función pura: las filas de style_snapshots de los picks por lógica que se guardan ahora. rows: los de
    build_logic; styles: {equipo: fila de team_style}; key(fila) → "local vs visitante" normalizado."""
    out = []
    for r in rows:
        k = key(r) if key else str(r["match"])
        h, _, a = k.partition(" vs ")
        hs, as_ = (styles or {}).get(h), (styles or {}).get(a)
        if not hs and not as_:
            continue
        out.append({"match": r["match"], "match_date": r["match_date"],
                    "home_labels": (hs or {}).get("labels") or "", "away_labels": (as_ or {}).get("labels") or ""})
    return out


def save_tags(conn, tags: list) -> None:
    """Upsert de las etiquetas de antes del partido; uno ya empezado no se toca."""
    conn.execute(text(SNAP_DDL))
    if not tags:
        return
    conn.execute(text("""
        INSERT INTO style_snapshots (match, match_date, home_labels, away_labels)
        VALUES (:match, :match_date, :home_labels, :away_labels)
        ON CONFLICT (match, match_date) DO UPDATE SET home_labels = EXCLUDED.home_labels,
            away_labels = EXCLUDED.away_labels, captured_at = NOW()
        WHERE style_snapshots.match_date > NOW()
    """), tags)


def bets_of(r: dict, price: dict | None = None) -> list:
    """Función pura. Las señales de un partido: [(señal, probabilidad de las casas, ¿salió?, momio promedio o
    None)]. r: un renglón de ROWS_SQL. Las del contragolpe, a que no gana el local; las de los dos atrás, a
    empate y a menos de 2.5."""
    hg, ag, ph = _num(r.get("hg")), _num(r.get("ag")), _num(r.get("pin_home"))
    if hg is None or ag is None or ph is None:
        return []
    hl, al = _labels(r.get("home_labels")), _labels(r.get("away_labels"))
    pr = price or {}
    bet = (1.0 - ph, hg <= ag, _dc(pr.get("draw"), pr.get("away")))
    out = []
    if "presion" in hl and "contragolpe" in al:
        out.append(("presiona_contra", *bet))
    if "contragolpe" in hl and "posesion" in al:
        out.append(("contra_posesion", *bet))
    if "atras" in hl and "atras" in al:
        pd_ = _num(r.get("pin_draw"))
        if pd_ is not None:
            out.append(("atras_empate", pd_, hg == ag, pr.get("draw")))
        po = _num(r.get("mkt_over25"))
        if po is not None:
            out.append(("atras_menos", 1.0 - po, hg + ag < 2.5, pr.get("under")))
    return out


def verdict(s: dict, money: dict) -> str:
    if s.get("n", 0) < MIN_N:
        return "insuficiente"
    if s.get("z", 0) >= Z and money.get("n", 0) >= MIN_N and money.get("z", 0) >= Z and money.get("per_100", 0) > 0:
        return "a favor"
    return "sin evidencia"


def evaluate(rows: list, prices: dict | None = None, now=None) -> dict:
    """Función pura. rows: renglones de ROWS_SQL; prices: price_index de h2h_watch."""
    by = {name: [] for name, _ in SIGNALS}
    for r in rows:
        for name, p, won, odds in bets_of(r, price_for(prices or {}, r)):
            by[name].append({"p": float(p), "won": bool(won), "odds": odds})
    signals = {}
    for name, _ in SIGNALS:
        st = _stats(by[name])
        money = _money([x for x in by[name] if x["odds"]])
        signals[name] = {**st, "money": money, "verdict": verdict(st, money)}
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    return {"since": SINCE, "matches": len(rows), "signals": signals,
            "policy": {"min_n": MIN_N, "z": Z, "history": HISTORY}, "updated_at": now.isoformat()}


def changed(previous: dict | None, state: dict) -> list:
    before = {k: (v or {}).get("verdict") for k, v in ((previous or {}).get("signals") or {}).items()}
    return [k for k, v in (state.get("signals") or {}).items()
            if v.get("verdict") == "a favor" and before.get(k) != "a favor"]


def _pesos(v) -> str:
    return f"{'+' if v >= 0 else '−'}{abs(int(round(v)))} pesos"


def signal_line(name: str, s: dict) -> str:
    h = HISTORY[name]
    hist = (f"(en 2023-26 salió {h['won']:g} y decían {h['said']:g}; al momio promedio "
            f"{'dejaba' if h['per_100'] >= 0 else 'perdía'} {abs(h['per_100']):g} de cada 100 apostados)")
    if not s.get("n"):
        return f"• {SHORT[name]}: todavía ninguno {hist}"
    per, said = round(100 * s["won"] / s["n"]), round(100 * s["expected"] / s["n"])
    money = s.get("money") or {}
    cash = f"; apostando 50 a cada uno, {_pesos(money['profit_50'])}" if money.get("n") else ""
    return (f"• {SHORT[name]}: {s['n']} partidos, {OUTCOME[name]} {per} de cada 100 y las casas decían "
            f"{said}{cash} {hist}")


_MES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def weekly_lines(state: dict | None) -> list:
    """El bloque del reporte semanal (vacío si todavía no corrió)."""
    if not state or not state.get("signals"):
        return []
    sig = state["signals"]
    good = [k for k, _ in SIGNALS if (sig.get(k) or {}).get("verdict") == "a favor"]
    since = pd.Timestamp(state.get("since") or SINCE)
    lines = ["", "♟️ <b>CHOQUE DE ESTILOS (solo se mide)</b>",
             f"<i>Partidos analizados desde el {since.day}-{_MES[since.month - 1]}, con el estilo de antes del "
             f"partido; de cada 100, lo que salió y lo que decían las casas</i>"]
    lines += [signal_line(k, sig.get(k) or {}) for k, _ in SIGNALS]
    if good:
        lines.append("🚨 " + ", ".join(SHORT[k] for k in good) + ": " + VERDICTS["a favor"]
                     + ". El pick todavía no lo usa; se puede proponer.")
    else:
        short = min(max(0, MIN_N - (sig.get(k) or {}).get("n", 0)) for k, _ in SIGNALS)
        lines.append("Ninguna le gana a las casas" + (f" (para opinar faltan {short} partidos en la que más lleva)"
                                                     if short else "") + ": el pick no las usa.")
    return lines


def alert_text(state: dict, names: list) -> str:
    sig = state["signals"]
    lines = ["♟️ <b>Choque de estilos: una señal le está ganando a las casas</b>"]
    lines += [signal_line(k, sig[k]) for k in names]
    lines.append(f"Con {MIN_N}+ partidos, gana más de lo que decían las casas y deja dinero al precio promedio, "
                 f"más allá del azar. El pick todavía no la usa: es para decidir si se prueba.")
    return "\n".join(lines)


def read_rows(engine=None) -> tuple:
    if engine is None:
        from config.database import engine
    from src.utils.team_normalizer import normalize_team
    with engine.begin() as conn:
        conn.execute(text(SNAP_DDL))
    rows = pd.read_sql(text(ROWS_SQL), engine, params={"since": SINCE}).to_dict("records")
    snaps = pd.read_sql(text(PRICES_SQL), engine, params={"since": SINCE}).to_dict("records") if rows else []
    return rows, price_index(snaps, normalize_team)


def load_style_watch() -> dict:
    from src.utils.model_state import load_state
    return load_state(STATE_KEY) or {}


def run_style_watch(verbose: bool = True, engine=None) -> dict:
    from src.utils.model_state import save_state
    rows, prices = read_rows(engine)
    state = evaluate(rows, prices)
    save_state(STATE_KEY, state)
    if verbose:
        for x in weekly_lines(state)[1:]:
            print(x.replace("<b>", "").replace("</b>", "").replace("<i>", "").replace("</i>", ""))
    return state
