"""
dashboard/logic_board.py
========================
La pestaña «Por lógica» (v2.23.0, 8-dic-26): los picks de src/models/logic_picks.py, por jugar y ya cobrados,
con cómo le va contra las casas. Solo para ver y medir: no cambia el 🎯 ni llega a Telegram (el dueño, 1a y 5a).

Funciones puras; las consultas están en dashboard/app.py (api_board_logic), que guarda la respuesta y solo
vuelve a leer la tabla cuando cambió (plan gratis de Neon).
"""

import json
import math

import pandas as pd

from dashboard.display import league_name
from src.utils.min_odds import fmt_american, to_american

WON, LOST = ("win", "half_win"), ("loss", "half_loss")
SETTLED = WON + LOST + ("push",)
MIN_VERDICT = 30              # con menos partidos cobrados no se dice si le gana o no a las casas
LOGIC_SINCE = "2026-12-09"    # el día (de México) del primer pick por lógica: desde ahí cuentan en Resultados
ICON = {"Ganador": "🏆", "Doble oportunidad": "🛡️", "Goles": "⚽", "Ambos anotan": "🔁", "Córners": "⛳",
        "Tarjetas": "🟨"}


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _us(odds) -> str | None:
    o = _num(odds)
    return fmt_american(to_american(o)) if o and o > 1 else None


def _iso(t) -> str | None:
    t = pd.Timestamp(t) if t is not None else None
    if t is None or pd.isna(t):
        return None
    return (t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")).isoformat()


def is_old(league, match_date) -> bool:
    """Los de Champions de antes del 10-dic salieron con su liga y la Champions revueltas: se cuentan aparte."""
    from src.models.logic_picks import CROSS_LEAGUES, OLD_CROSS_UNTIL
    t = pd.Timestamp(match_date) if match_date is not None else None
    if t is None or pd.isna(t) or league not in CROSS_LEAGUES:
        return False
    t = t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")
    return bool(t < pd.Timestamp(OLD_CROSS_UNTIL, tz="UTC"))


def _json(v):
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return None
    return v


def bar_1x2(x) -> dict | None:
    """La barra local / empate / visitante de un pick por lógica (v2.29.0): lo que ve la lógica y lo que ven las
    casas. x: [[mercado, lógica, casas], …] de facts.markets (home_win, draw, away_win), como lo arma
    _LOGIC_UP_SQL. Sin los tres de la lógica, no hay barra; sin los tres de las casas, solo la de la lógica."""
    by = {str(m[0]): m for m in (_json(x) or []) if isinstance(m, (list, tuple)) and len(m) >= 3}
    keys = ("home_win", "draw", "away_win")
    if not all(k in by for k in keys):
        return None
    logic, casas = [_num(by[k][1]) for k in keys], [_num(by[k][2]) for k in keys]
    if any(v is None for v in logic):
        return None
    return {"logic": [round(v, 3) for v in logic],
            "casas": [round(v, 3) for v in casas] if all(v is not None for v in casas) else None}


def _xg(x) -> list | None:
    x = _json(x)
    if not isinstance(x, (list, tuple)) or len(x) != 2 or any(_num(v) is None for v in x):
        return None
    return [round(_num(v), 2) for v in x]


def pick_row(r: dict) -> dict:
    """Un pick por lógica como lo muestra la pestaña."""
    from src.models.logic_picks import CROSS_LEAGUES
    cup = r.get("league") in CROSS_LEAGUES
    return {"old": is_old(r.get("league"), r.get("match_date")),
            "normal": f"en la {league_name(r['league'])}" if cup else "en su liga",
            "id": int(r["id"]), "match": r.get("display") or r["match"], "key": str(r["match"]).lower(),
            "match_date": _iso(r["match_date"]),
            "league": league_name(r["league"]) if r.get("league") else "", "market": r["market"],
            "label": r["label"], "family": r["family"], "icon": ICON.get(r.get("family"), "🧠"),
            "logic": _num(r.get("logic_prob")), "base": _num(r.get("base_prob")), "casas": _num(r.get("casas_prob")),
            "us": _us(r.get("playdoit_odds")), "odds": _num(r.get("playdoit_odds")), "reason": r.get("reason"),
            "result": r.get("result"), "profit": _num(r.get("profit")), "pa_paid": _num(r.get("pa_paid")) == 1,
            "bar": bar_1x2(r.get("x1x2")), "xg": _xg(r.get("xg"))}


def record(fams: list) -> dict:
    """Cómo le va, en total y por tipo de apuesta. fams: filas de _LOGIC_FAMILY_SQL (por familia y si es de la
    forma de antes); las de la forma de antes no cuentan aquí (old_record)."""
    keys = ("n", "won", "lost", "push", "priced", "n_c", "won_c")
    out, total = [], {k: 0 for k in keys} | {"units": 0.0, "exp_c": 0.0, "exp_logic": 0.0}
    merged = {}
    for f in fams:
        if f.get("old") is True or _num(f.get("old")) == 1:
            continue
        m = merged.setdefault(f.get("family"), {"family": f.get("family")})
        for k in keys + ("units", "exp_c", "exp_logic"):
            m[k] = (m.get(k) or 0) + (_num(f.get(k)) or 0)
    for f in merged.values():
        x = {k: int(_num(f.get(k)) or 0) for k in keys}
        x.update(units=_num(f.get("units")) or 0.0, exp_c=_num(f.get("exp_c")) or 0.0,
                 exp_logic=_num(f.get("exp_logic")) or 0.0)
        for k in total:
            total[k] += x[k]
        out.append({"family": f.get("family"), "icon": ICON.get(f.get("family"), "🧠"), **_derived(x)})
    out = [x for x in out if x["n"]]
    return {"all": _derived(total), "by_family": sorted(out, key=lambda x: -x["n"])}


def _derived(x: dict) -> dict:
    """Acierto, lo que esperaban las casas, los puntos de más y lo que dejó por cada 100 apostados."""
    dec = x["won"] + x["lost"]
    return {**x, "units": round(x["units"], 4), "exp_c": round(x["exp_c"], 2), "exp_logic": round(x["exp_logic"], 2),
            "hit": round(x["won"] / dec, 3) if dec else None,
            "extra_pts": round(100 * (x["won_c"] - x["exp_c"]) / x["n_c"], 1) if x["n_c"] else None,
            "per_100": round(100 * x["units"] / x["priced"], 1) if x["priced"] else None}


def old_record(fams: list) -> dict:
    """Los de Champions de la forma de antes, aparte: cuántos son y cómo les fue."""
    rows = [f for f in fams if f.get("old") is True or _num(f.get("old")) == 1]
    return {k: int(sum(_num(f.get(k)) or 0 for f in rows)) for k in ("total", "n", "won", "lost")}


def old_note(old: dict, until: str) -> str | None:
    """En palabras sencillas, para debajo del veredicto."""
    if not old.get("total"):
        return None
    day = (pd.Timestamp(until) - pd.Timedelta(days=1))
    months = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
              "noviembre", "diciembre")
    words = (f"Aparte: {old['total']} de Champions hasta el {day.day} de {months[day.month - 1]} salieron con la forma "
             f"de antes (su liga y la Champions revueltas) y no cuentan arriba")
    if old.get("n"):
        words += (f": {old['won']} {'ganado' if old['won'] == 1 else 'ganados'} y "
                  f"{old['lost']} {'perdido' if old['lost'] == 1 else 'perdidos'}")
    return words + "."


def verdict(all_: dict) -> str:
    """En palabras sencillas: si la lógica le gana o no a las casas, cuando ya hay con qué decirlo."""
    n = all_.get("n_c", 0)
    if n < MIN_VERDICT:
        return (f"Todavía son pocos partidos para saber si la lógica le gana a las casas: van {n} cobrados con "
                f"momio de las casas y hacen falta {MIN_VERDICT}.")
    extra, per = all_.get("extra_pts") or 0.0, all_.get("per_100")
    if extra > 0 and (per or 0) > 0:
        return (f"Por ahora la lógica le gana a las casas: acierta {extra:+.1f} de cada 100 más de lo que ellas "
                f"esperaban y deja {per:+.1f} por cada 100 apostados. Hay que ver si se sostiene.")
    return (f"Por ahora la lógica no le gana a las casas: acierta {extra:+.1f} de cada 100 contra lo que ellas "
            f"esperaban" + (f" y deja {per:+.1f} por cada 100 apostados." if per is not None else "."))


def logic_board(upcoming: list, fams: list) -> dict:
    """upcoming: los picks por jugar (con su porqué y su barra); fams: el resumen por familia desde el primero.
    Lo ya jugado, con su marcador, va aparte (played_rows, v2.29.0)."""
    from src.models.logic_picks import OLD_CROSS_UNTIL
    rec = record(fams)
    old = old_record(fams)
    return {"old": {**old, "note": old_note(old, OLD_CROSS_UNTIL)},
            "upcoming": [pick_row(r) for r in sorted(upcoming, key=lambda r: (str(_iso(r["match_date"])), r["match"]))],
            "record": rec, "verdict": verdict(rec["all"])}


def played_rows(rows: list) -> list:
    """«Ya jugados» de la pestaña (v2.29.0, 18-dic-26): las filas de logic_rows (la forma de una fila de Partidos:
    marcador, córners, tarjetas, en vivo y ✅/❌), del más reciente al más viejo. El dueño: "que sea parecido al de
    los partidos normales, con filtros y ordenados, también con sus estadísticas"."""
    return sorted(rows, key=lambda r: (str(r["pick"].get("kick") or r.get("date")), r.get("home") or ""),
                  reverse=True)


# ─────────────────────────────────────────────────────────────
# En Resultados (v2.24.0, 9-dic-26). El dueño: "necesito ver en el dashboard los resultados de los partidos
# por lógica, necesito visibilidad con gráficas así como el otro". Los picks por lógica toman la forma de las
# filas de Partidos (board.past_matches) para que Por día, Por liga y Por tipo los cuenten con las mismas
# funciones que a los del programa: mismo marcador, mismo "por confirmar" y mismo "ya se decidió en juego".
# ─────────────────────────────────────────────────────────────
def kind_label(market: str) -> str:
    """El tipo de apuesta sin nombres de equipos: "El visitante o empate", "Menos de 2.5 goles"."""
    from src.models.logic_picks import market_label
    try:
        text = market_label(str(market), "el local", "el visitante")[0]
    except (TypeError, ValueError, IndexError):
        return str(market)
    return text[:1].upper() + text[1:]


def _mx_day(t) -> str:
    t = pd.Timestamp(t)
    t = t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")
    return (t - pd.Timedelta(hours=6)).strftime("%Y-%m-%d")


def _final(row: dict) -> dict | None:
    """El final de una fila de Partidos como lo pide la liquidación (live_scores.provisional_result): las
    tarjetas vienen ya sumadas (roja = 1), así que van todas del lado local."""
    sc = row.get("score")
    if not sc:
        return None
    c, k = row.get("corners"), row.get("cards")
    return {"home_goals": sc[0], "away_goals": sc[1],
            "home_corners": c[0] if c else None, "away_corners": c[1] if c else None,
            "home_cards": k, "away_cards": 0 if k is not None else None}


def logic_rows(rows: list, picks: list, now=None) -> dict:
    """rows: las filas de Partidos (board.past_matches); picks: los picks por lógica (logic_picks, sin el
    porqué). Devuelve {rows, upcoming, since}: cada pick ya empezado como una fila de Partidos (su marcador,
    y ✅/❌ por confirmar en cuanto se conoce el final o ya se decidió en juego) y los de hoy que todavía no
    empiezan, como los pide board.days_board / league_board / results_board."""
    from dashboard import board as B
    from dashboard.display import team_name
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    now = now.tz_convert("UTC") if now.tzinfo else now.tz_localize("UTC")
    today = _mx_day(now)
    index = B._by_match(rows, key=lambda r: r.get("key") or "")
    out, upcoming = [], []
    for p in picks:
        if not p.get("market") or not p.get("label"):
            continue
        when = pd.Timestamp(p["match_date"])
        when = when.tz_convert("UTC") if when.tzinfo else when.tz_localize("UTC")
        day = _mx_day(when)
        if day < LOGIC_SINCE:
            continue
        if when > now:
            if day == today:
                upcoming.append({"match": p.get("display") or p["match"], "league": league_name(p.get("league")),
                                 "type": p["label"], "rule": False,
                                 "time": (when - pd.Timedelta(hours=6)).strftime("%H:%M")})
            continue
        result = p.get("result") if isinstance(p.get("result"), str) else None
        info = {"label": p["label"], "family": p.get("family"), "kind": kind_label(p["market"]),
                "result": result or "pending", "profit": _num(p.get("profit")), "rule": False,
                "model": _num(p.get("logic_prob")), "market": _num(p.get("casas_prob")),
                "old_model": False, "low": False, "apart": is_old(p.get("league"), when),
                # para «Ya jugados» de la pestaña (v2.29.0): abrir el partido, el momio y la hora
                "id": int(p["id"]) if _num(p.get("id")) is not None else None, "mkt": p["market"],
                "us": _us(p.get("playdoit_odds")),
                "pa_paid": _num(p.get("pa_paid")) == 1, "kick": _iso(when)}
        raw = {"market": p["market"], "playdoit_odds": p.get("playdoit_odds"),
               "model_prob": p.get("logic_prob"), "market_prob": p.get("casas_prob")}
        near = [r for r in index.get(str(p["match"]).lower(), []) if abs((pd.Timestamp(r["date"]) -
                                                                         pd.Timestamp(day)).days) <= 1]
        row = min(near, key=lambda r: abs((pd.Timestamp(r["date"]) - pd.Timestamp(day)).days)) if near else None
        if row is not None and info["result"] == "pending":
            live = row.get("live") or {}
            final = _final(row)
            if final and (not row.get("started") or live.get("status") == "final"):
                info = B._provisional(info, raw, final)
            elif final and live.get("status") == "live":
                info = B._decided_live(info, raw, final)
        if row is None:
            h, _, a = str(p.get("display") or p["match"]).partition(" vs ")
            row = {"date": day, "league": league_name(p.get("league")) if p.get("league") else "",
                   "league_key": p.get("league"), "home": team_name(h) if h == h.lower() else h,
                   "away": team_name(a) if a == a.lower() else a, "key": str(p["match"]).lower(), "score": None,
                   "corners": None, "cards": None, "started": info["result"] == "pending", "live": None,
                   "fav": None}
        out.append({**row, "pick": info, "bets": []})
    return {"rows": out, "upcoming": upcoming, "since": LOGIC_SINCE}


def casas_series(picks: list) -> list:
    """Por día (de México), acumulado desde el primero: cuántos ganó la lógica, cuántos esperaban las casas y
    cuántos ella misma. Solo los cobrados con probabilidad de las casas y sin los de la forma de antes (como
    el veredicto: _LOGIC_FAMILY_SQL)."""
    by = {}
    for p in picks:
        res, c = p.get("result"), _num(p.get("casas_prob"))
        if res not in WON + LOST or c is None or is_old(p.get("league"), p.get("match_date")):
            continue
        day = _mx_day(p["match_date"])
        if day < LOGIC_SINCE:
            continue
        d = by.setdefault(day, {"n": 0, "won": 0, "exp_c": 0.0, "exp_logic": 0.0})
        d["n"] += 1
        d["won"] += res in WON
        d["exp_c"] += c
        d["exp_logic"] += _num(p.get("logic_prob")) or 0.0
    out, acc = [], {"n": 0, "won": 0, "exp_c": 0.0, "exp_logic": 0.0}
    for day in sorted(by):
        for k in acc:
            acc[k] += by[day][k]
        out.append({"date": day, "n": acc["n"], "won": acc["won"], "exp_c": round(acc["exp_c"], 2),
                    "exp_logic": round(acc["exp_logic"], 2)})
    return out
