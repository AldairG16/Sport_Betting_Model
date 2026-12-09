"""
dashboard/logic_board.py
========================
La pestaña «Por lógica» (v2.23.0, 8-dic-26): los picks de src/models/logic_picks.py, por jugar y ya cobrados,
con cómo le va contra las casas. Solo para ver y medir: no cambia el 🎯 ni llega a Telegram (el dueño, 1a y 5a).

Funciones puras; las consultas están en dashboard/app.py (api_board_logic), que guarda la respuesta y solo
vuelve a leer la tabla cuando cambió (plan gratis de Neon).
"""

import math

import pandas as pd

from dashboard.display import league_name
from src.utils.min_odds import fmt_american, to_american

WON, LOST = ("win", "half_win"), ("loss", "half_loss")
SETTLED = WON + LOST + ("push",)
MIN_VERDICT = 30              # con menos partidos cobrados no se dice si le gana o no a las casas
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


def pick_row(r: dict) -> dict:
    """Un pick por lógica como lo muestra la pestaña."""
    from src.models.logic_picks import CROSS_LEAGUES
    cup = r.get("league") in CROSS_LEAGUES
    return {"old": is_old(r.get("league"), r.get("match_date")),
            "normal": f"en la {league_name(r['league'])}" if cup else "en su liga","id": int(r["id"]), "match": r.get("display") or r["match"], "match_date": _iso(r["match_date"]),
            "league": league_name(r["league"]) if r.get("league") else "", "market": r["market"],
            "label": r["label"], "family": r["family"], "icon": ICON.get(r.get("family"), "🧠"),
            "logic": _num(r.get("logic_prob")), "base": _num(r.get("base_prob")), "casas": _num(r.get("casas_prob")),
            "us": _us(r.get("playdoit_odds")), "reason": r.get("reason"), "result": r.get("result"),
            "profit": _num(r.get("profit")), "pa_paid": _num(r.get("pa_paid")) == 1}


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


def logic_board(upcoming: list, history: list, fams: list) -> dict:
    """upcoming: los picks por jugar (con su porqué); history: los ya cobrados de los últimos días; fams: el
    resumen por familia desde el primero."""
    from src.models.logic_picks import OLD_CROSS_UNTIL
    rec = record(fams)
    old = old_record(fams)
    return {"old": {**old, "note": old_note(old, OLD_CROSS_UNTIL)},"upcoming": [pick_row(r) for r in sorted(upcoming, key=lambda r: (str(_iso(r["match_date"])), r["match"]))],
            "history": [pick_row(r) for r in sorted(history, key=lambda r: str(_iso(r["match_date"])), reverse=True)],
            "record": rec, "verdict": verdict(rec["all"])}
