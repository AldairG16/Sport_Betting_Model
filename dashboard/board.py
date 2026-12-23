"""
dashboard/board.py
==================
Dashboard v2.0 (22-oct-26): partidos, equipos y gráficas, sin texto de más.

El dueño: "necesito un mejor dashboard, que sea entendible, sin tanto texto
innecesario… quiero ver solo los partidos, equipos, gráficas y los partidos
anteriores desde septiembre y los próximos". Funciones puras para:
  - past_matches(): los partidos jugados desde SINCE en las ligas que analiza
    el programa, con lo que dijo el programa, el pick y las apuestas reales;
  - weekly_accuracy(): % de acierto del favorito por semana, programa y Pinnacle;
  - team_list() / team_view(): cada equipo con sus partidos y promedios;
  - picks_series(): la línea de las gráficas (la del bankroll se quitó en
    v2.11.0: bankroll_history dejó de moverse el 25-sep-26).
dashboard/app.py hace las consultas.
"""

import math

import pandas as pd

from src.features.live_scores import POSTPONED

from dashboard.display import league_name, market_name, team_name
from dashboard.visibility import who_was_right
from src.models.program_picks import LOW_HISTORY
from src.models.pick_punish import is_true

SINCE = "2026-09-01"
FAMILIES = ("Ganador", "Goles", "Ambos anotan", "Córners", "Tarjetas")
# Desde aquí el modelo corregido (PR #44): los picks de antes (reconstruidos,
# 22-oct-26) son del modelo con el error del xG y se muestran aparte
MODEL_FIXED = pd.Timestamp("2026-10-22", tz="UTC")
SIDES = ("home", "draw", "away")
PLAYED = ("win", "loss", "push", "half_win", "half_loss")


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _day(v) -> pd.Timestamp:
    t = pd.Timestamp(v)
    if t.tzinfo:
        t = t.tz_convert("UTC").tz_localize(None)
    return t.normalize()


def _str(v) -> str | None:
    return v if isinstance(v, str) and v else None


def _corners(r) -> list | None:
    h, a = _num(r.get("home_corners")), _num(r.get("away_corners"))
    if h is None or a is None or h + a == 0:          # 0-0 = hueco de la fuente
        return None
    return [int(h), int(a)]


def _cards(r) -> int | None:
    hy, ay = _num(r.get("home_yellow")), _num(r.get("away_yellow"))
    if hy is None or ay is None:
        return None
    return int(hy + ay + (_num(r.get("home_red")) or 0) + (_num(r.get("away_red")) or 0))   # roja = 1


def fill_from_espn(rows: list, finals: list, canon=None) -> list:
    """Filas de `matches` con córners y tarjetas de ESPN donde no los tienen
    (v2.5.1, 26-oct-26, el dueño: "¿por qué solo los de hoy tienen tarjetas y
    córners? ni los del pasado"). MLS, Liga MX, Argentina, Brasil, Noruega,
    Suecia, Japón… nunca los traen y las ligas grandes llegan días después.
    finals: live_scores; mismo partido (±1 día) y mismo marcador. Las tarjetas
    de ESPN cuentan amarilla o roja = 1, como PlayDoit."""
    canon = canon or (lambda m: m)
    idx = _by_match([f for f in finals if f.get("status") == "final"],
                    key=lambda f: canon(f"{f['home']} vs {f['away']}"))
    out = []
    for r in rows:
        if _corners(r) is not None and _cards(r) is not None:
            out.append(r)
            continue
        e = next((f for f in _near(idx, f"{r['h']} vs {r['a']}", r["date"], "kickoff")
                  if _num(f.get("home_goals")) == _num(r["home_goals"])
                  and _num(f.get("away_goals")) == _num(r["away_goals"])), None)
        if e is not None:
            r = dict(r)
            if _corners(r) is None:
                r["home_corners"], r["away_corners"] = e.get("home_corners"), e.get("away_corners")
            if _cards(r) is None and _num(e.get("home_cards")) is not None and _num(e.get("away_cards")) is not None:
                r.update(home_yellow=e["home_cards"], away_yellow=e["away_cards"], home_red=0, away_red=0)
        out.append(r)
    return out


def _outcome(hg, ag) -> str:
    return "home" if hg > ag else ("draw" if hg == ag else "away")


def _by_match(rows: list, key=lambda r: r["match"]) -> dict:
    """{nombre del partido: [filas]} para buscar con ±1 día."""
    out = {}
    for r in rows:
        out.setdefault(str(key(r)).lower(), []).append(r)
    return out


def _near(index: dict, match: str, day, date_key="match_date") -> list:
    d = _day(day)
    return [r for r in index.get(match, []) if abs((_day(r[date_key]) - d).days) <= 1]


def _low(v) -> bool:
    return bool(v) and not (isinstance(v, float) and pd.isna(v))


def _final_of(r: dict) -> dict:
    """El final de una fila de `matches` (con córners y tarjetas de ESPN donde
    faltan, fill_from_espn) como lo guarda live_scores: roja = 1 y córners 0-0
    = sin dato, igual que la liquidación."""
    c = _corners(r)
    hy, ay = _num(r.get("home_yellow")), _num(r.get("away_yellow"))
    cards = hy is not None and ay is not None
    return {"home_goals": r["home_goals"], "away_goals": r["away_goals"],
            "home_corners": c[0] if c else None, "away_corners": c[1] if c else None,
            "home_cards": hy + (_num(r.get("home_red")) or 0) if cards else None,
            "away_cards": ay + (_num(r.get("away_red")) or 0) if cards else None}


def _provisional(pick: dict, p: dict, final: dict) -> dict:
    """El pick todavía sin liquidar, ganado o perdido con el final que ya se
    conoce y la misma regla de liquidación. Provisional: no cuenta en los
    totales hasta que la liquidación lo confirma."""
    from src.features.live_scores import provisional_result
    outcome, profit = provisional_result(p.get("market"), final, p.get("playdoit_odds"))
    if not outcome:
        return pick
    return {**pick, "result": outcome, "profit": profit, "provisional": True,
            "winner": who_was_right(p.get("model_prob"), p.get("market_prob"), outcome)}


def _decided_live(pick: dict, p: dict, score: dict) -> dict:
    """v2.18.0 (F1): el pick que ya se decidió con el partido en juego (ya pasó la
    línea de goles o ya anotaron los dos) sale ✅/❌ desde ese momento, provisional
    como el del final: cuenta en los totales cuando se cobre."""
    from src.features.live_scores import decided_result
    outcome, profit = decided_result(p.get("market"), score, p.get("playdoit_odds"))
    if not outcome:
        return pick
    return {**pick, "result": outcome, "profit": profit, "provisional": True, "decided_live": True,
            "winner": who_was_right(p.get("model_prob"), p.get("market_prob"), outcome)}


def _shown_rank(info: dict) -> int:
    """Cuál de los picks guardados de un partido se muestra: el pick (2), el
    anulado por un cambio de horario (1) o "sin pick" (0)."""
    if info.get("none"):
        return 0
    return 1 if info.get("result") == "stale" else 2


def _per_unit(b: dict):
    """La ganancia de una apuesta real por unidad apostada (profit / stake);
    sin stake, la de la tabla."""
    profit, stake = _num(b.get("profit")), _num(b.get("stake"))
    return round(profit / stake, 4) if profit is not None and stake else profit


def _pick_info(p: dict) -> dict:
    """El pick guardado tal como lo ve la tabla de anteriores."""
    res_p = _str(p.get("result")) or "pending"
    when = pd.Timestamp(p["match_date"])
    when = when.tz_convert("UTC") if when.tzinfo else when.tz_localize("UTC")
    base = {"rebuilt": _str(p.get("source")) == "reconstruido", "old_model": bool(when < MODEL_FIXED),
            "reason": _str(p.get("reason")) or "", "star_note": _str(p.get("star_note")) or "",
            "form_note": _str(p.get("form_note")) or "", "lineup_mark": _str(p.get("lineup_mark")) or "",
            "punished": is_true(p.get("punished"))}
    if not _str(p.get("market")):              # sin pick: el motivo (v2.1)
        return {**base, "none": True, "result": "none"}
    return {**base, "label": p.get("label"), "family": _str(p.get("family")) or "Ganador", "result": res_p,
            "profit": _num(p.get("profit")), "rule": not _str(p.get("reason")),
            "model": _num(p.get("model_prob")), "market": _num(p.get("market_prob")),
            "winner": who_was_right(p.get("model_prob"), p.get("market_prob"), res_p),
            # 24-oct-26: con poca historia se ve, pero no cuenta en los aciertos
            "low": base["reason"].startswith(LOW_HISTORY)}


def apart_punished(pick: dict | None) -> tuple:
    """Función pura: (lo que se ve, el castigado). El pick castigado (v2.27.0, pick_punish) no se ve en
    la fila ni cuenta en ningún total: en su lugar queda "castigado" (como un sin pick) y el pick va
    aparte, para la pestaña Castigados."""
    if not pick or not pick.get("punished") or not pick.get("label"):
        return pick, None
    stub = {"rebuilt": pick.get("rebuilt", False), "old_model": pick.get("old_model", False), "reason": "",
            "star_note": "", "form_note": "", "lineup_mark": "", "none": True, "result": "none", "punished": True}
    return stub, pick


def past_matches(matches: pd.DataFrame, mvs: pd.DataFrame, picks: pd.DataFrame, bets: pd.DataFrame,
                 normalize=None, now=None, live: pd.DataFrame | None = None) -> list:
    """Cada partido jugado, del más reciente: marcador, córners, tarjetas,
    el favorito del programa y el de Pinnacle (¿acertaron?), el pick del
    programa y las apuestas reales. Nombres canónicos en minúsculas.
    Los que ya empezaron y todavía no tienen marcador en matches (se carga en
    la noche) también salen, con su pick y sin resultado (24-oct-26: los
    partidos de hoy de las ligas grandes no estaban ni en Próximos ni aquí).
    live: marcadores de ESPN del día (live_scores, v2.4.4): con el final, el
    pick sale ganado o perdido como resultado provisional hasta la noche."""
    canon = (lambda m: m) if normalize is None else (
        lambda m: " vs ".join(normalize(x) for x in str(m).split(" vs ", 1)) if " vs " in str(m) else m)
    mv = _by_match(mvs.to_dict("records") if not mvs.empty else [])
    pk = _by_match(picks.to_dict("records") if not picks.empty else [])
    bt = _by_match(bets.to_dict("records") if not bets.empty else [], key=lambda r: canon(r["match"]))
    live_rows = live.to_dict("records") if live is not None and not live.empty else []
    out, used = [], set()
    for r in fill_from_espn(matches.to_dict("records") if not matches.empty else [], live_rows, canon):
        hg, ag = int(r["home_goals"]), int(r["away_goals"])
        key = f"{r['h']} vs {r['a']}"
        res = _outcome(hg, ag)
        fav = None
        day = _day(r["date"])
        found = _near(mv, key, r["date"])
        if found:
            m = found[-1]
            # la fecha de `matches` es la de UTC: un 19:00 de México cae al día
            # siguiente. Con la hora del partido, el día de México (UTC-6)
            day = (_day(m["match_date"]) if pd.Timestamp(m["match_date"]).tzinfo is None else
                   (pd.Timestamp(m["match_date"]).tz_convert("UTC") - pd.Timedelta(hours=6)).tz_localize(None).normalize())
            model = [_num(m.get(f"p_{s}")) for s in SIDES]
            pin = [_num(m.get(f"pin_{s}")) for s in SIDES]
            if None not in model:
                mf = SIDES[max(range(3), key=lambda i: model[i])]
                pf = SIDES[max(range(3), key=lambda i: pin[i])] if None not in pin else None
                fav = {"model": mf, "model_p": round(max(model), 3), "model_hit": mf == res,
                       "pin": pf, "pin_p": round(max(pin), 3) if pf else None, "pin_hit": pf == res if pf else None,
                       "probs": [round(x, 3) for x in model],
                       "pin_probs": [round(x, 3) for x in pin] if pf else None,
                       "low": _low(m.get("low_history"))}
        pick, raw = None, None
        for p in _near(pk, key, r["date"]):
            used.add(id(p))
            info = _pick_info(p)
            # el pick de verdad gana a un "sin pick" viejo y al del horario viejo
            # de un reprogramado ('stale', 6-nov-26: Lyon vs Angers salía anulado)
            if pick and _shown_rank(info) < _shown_rank(pick):
                continue
            pick, raw = info, p
        # 3-nov-26, el dueño: "¿por qué todavía no tenemos ni tarjetas ni algunos
        # resultados?". El marcador oficial llega en la noche, pero el pick se
        # liquida después: los que empiezan pasada la medianoche UTC, en la
        # corrida de las 06:00, y córners y tarjetas cuando football-data los
        # publica (1-3 días). Mientras, salía ⏳ con el final ya en la tabla.
        if pick and pick.get("label") and pick["result"] == "pending":
            pick = _provisional(pick, raw, _final_of(r))
        # la ganancia de cada apuesta real por unidad apostada (v2.11.0): la página la dice
        # apostando 50 a cada una, como los picks; antes eran unidades del bankroll con stakes distintos
        bets_out = [{"market": market_name(b["market"]), "result": _str(b.get("result")) or "pending",
                     "profit": _per_unit(b)}
                    for b in _near(bt, key, r["date"]) if _str(b.get("result")) != "stale"]
        pick, punished = apart_punished(pick)
        out.append({"date": day.strftime("%Y-%m-%d"), "league": league_name(r["league"]),
                    "league_key": r["league"], "home": team_name(r["h"]), "away": team_name(r["a"]),
                    "key": key, "score": [hg, ag], "corners": _corners(r), "cards": _cards(r),
                    "fav": fav, "pick": pick, "punished": punished, "bets": bets_out})
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    now = now.tz_convert("UTC") if now.tzinfo else now.tz_localize("UTC")
    lv = _by_match(live_rows, key=lambda r: canon(f"{r['home']} vs {r['away']}"))
    for k, ps in pk.items():
        for p in ps:
            when = pd.Timestamp(p["match_date"])
            when = when.tz_convert("UTC") if when.tzinfo else when.tz_localize("UTC")
            if id(p) in used or not (now - pd.Timedelta(hours=48) <= when <= now):
                continue
            later = [pd.Timestamp(o["match_date"]) for o in ps if o is not p]
            if any((t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")) > when for t in later):
                continue        # se reprogramó: en esta fecha no se jugó (Toulouse vs Troyes, 24-oct)
            h, _, a = k.partition(" vs ")
            mrow = (_near(mv, k, when) or [None])[-1]
            model = [_num(mrow.get(f"p_{s}")) for s in SIDES] if mrow else [None] * 3
            pin = [_num(mrow.get(f"pin_{s}")) for s in SIDES] if mrow else [None] * 3
            fav = None
            if None not in model:
                mf = SIDES[max(range(3), key=lambda i: model[i])]
                pf = SIDES[max(range(3), key=lambda i: pin[i])] if None not in pin else None
                fav = {"model": mf, "model_p": round(max(model), 3), "model_hit": None,
                       "pin": pf, "pin_p": round(max(pin), 3) if pf else None, "pin_hit": None,
                       "probs": [round(x, 3) for x in model],
                       "pin_probs": [round(x, 3) for x in pin] if pf else None, "low": _low(mrow.get("low_history"))}
            pick = _pick_info(p)
            sc = _live_for(lv, k, when)
            score, live_status = None, None
            if sc:
                hg, ag = _num(sc.get("home_goals")), _num(sc.get("away_goals"))
                # pospuesto (9-nov-26): ESPN lo da por terminado sin jugarse y sin marcador
                score = [int(hg), int(ag)] if hg is not None and ag is not None else None
                live_status = {"status": sc.get("status"), "clock": _str(sc.get("clock")) or ""}
                if sc.get("status") == "final" and score:
                    res = _outcome(*score)
                    if fav:
                        fav = {**fav, "model_hit": fav["model"] == res,
                               "pin_hit": (fav["pin"] == res) if fav.get("pin") else None}
                    if pick.get("label"):
                        pick = _provisional(pick, p, sc)
                elif sc.get("status") == "live" and score and pick.get("label"):
                    pick = _decided_live(pick, p, sc)
            pick, punished = apart_punished(pick)
            hc, ac = (_num(sc.get("home_corners")), _num(sc.get("away_corners"))) if sc else (None, None)
            hk, ak = (_num(sc.get("home_cards")), _num(sc.get("away_cards"))) if sc else (None, None)
            out.append({"date": (when - pd.Timedelta(hours=6)).tz_localize(None).normalize().strftime("%Y-%m-%d"),
                        "league": league_name(p.get("league")) if p.get("league") else "",
                        "league_key": p.get("league"), "home": team_name(h), "away": team_name(a),
                        "key": k, "score": score,
                        "corners": [int(hc), int(ac)] if hc is not None and ac is not None and (hc or ac) else None,
                        "cards": int(hk + ak) if hk is not None and ak is not None else None,
                        "started": True, "live": live_status, "fav": fav, "pick": pick, "punished": punished,
                        "bets": []})
    out.sort(key=lambda x: x["date"], reverse=True)
    return out


def _live_for(index: dict, key: str, when) -> dict | None:
    """El marcador de ESPN del partido (mismo inicio ±3 h), o que se pospuso."""
    for r in index.get(key, []):
        k = pd.Timestamp(r["kickoff"])
        k = k.tz_convert("UTC") if k.tzinfo else k.tz_localize("UTC")
        if abs((k - when).total_seconds()) <= 3 * 3600 and (_num(r.get("home_goals")) is not None
                                                            or r.get("status") == POSTPONED):
            return r
    return None


def weekly_accuracy(rows: list) -> list:
    """% de acierto del favorito por semana (lunes), programa y Pinnacle."""
    weeks = {}
    for r in rows:
        f = r.get("fav")
        if not f or f.get("pin_hit") is None or f.get("low") or r.get("started"):
            continue
        d = pd.Timestamp(r["date"])
        wk = (d - pd.Timedelta(days=d.weekday())).strftime("%Y-%m-%d")
        w = weeks.setdefault(wk, {"week": wk, "n": 0, "model": 0, "pin": 0})
        w["n"] += 1
        w["model"] += int(f["model_hit"])
        w["pin"] += int(f["pin_hit"])
    out = []
    for wk in sorted(weeks):
        w = weeks[wk]
        out.append({"week": wk, "n": w["n"], "model": round(w["model"] / w["n"], 3), "pin": round(w["pin"] / w["n"], 3)})
    return out


def summary(rows: list) -> dict:
    """Totales de la lista de partidos anteriores. Los de poca historia se ven
    en la tabla pero no cuentan en los aciertos (24-oct-26)."""
    done = [r for r in rows if not r.get("started")]     # los provisionales cuentan en la noche
    fav = [r["fav"] for r in done if r.get("fav") and r["fav"].get("pin_hit") is not None
           and not r["fav"].get("low")]
    picks = [r["pick"] for r in done if r.get("pick") and r["pick"]["result"] in PLAYED
             and not r["pick"].get("low") and not r["pick"].get("provisional")]
    bets = [b for r in done for b in r["bets"] if b["result"] in PLAYED]

    def rec(ps):
        return {"n": len(ps), "won": sum(1 for p in ps if p["result"] in ("win", "half_win")),
                "profit": round(sum(p["profit"] for p in ps if p["profit"] is not None), 2),
                "priced": sum(1 for p in ps if p["profit"] is not None)}
    return {"matches": len(done), "analyzed": len(fav),
            "model_hit": round(sum(f["model_hit"] for f in fav) / len(fav), 3) if fav else None,
            "pin_hit": round(sum(f["pin_hit"] for f in fav) / len(fav), 3) if fav else None,
            "picks_fixed": rec([p for p in picks if not p.get("old_model")]),
            # los que pasan la regla (v2.2: todos los partidos tienen pick)
            "picks_rule": rec([p for p in picks if not p.get("old_model") and p.get("rule")]),
            "picks_old": rec([p for p in picks if p.get("old_model")]),
            # tendencias por tipo de apuesta, solo el modelo corregido (v2.1)
            "families": {f: rec([p for p in picks if not p.get("old_model") and p.get("family") == f])
                         for f in FAMILIES},
            "bets": len(bets), "bets_profit": round(sum(b["profit"] or 0 for b in bets), 2)}


RESULTS_MIN_N = 5          # con menos picks, un tipo o una liga sale como "pocos datos"
WIN_LIKE = ("win", "half_win")
LOSS_LIKE = ("loss", "half_loss")


def _american(profit) -> str | None:
    """Momio americano de un acierto a 1u desde lo que ganó (decimal = 1 + ganancia)."""
    from src.utils.min_odds import fmt_american, to_american
    p = _num(profit)
    return fmt_american(to_american(1 + p)) if p and p > 0 else None


def _record(items: list) -> dict:
    won = sum(1 for i in items if i["result"] in WIN_LIKE)
    lost = sum(1 for i in items if i["result"] in LOSS_LIKE)
    priced = [i["profit"] for i in items if i["profit"] is not None]
    units = round(sum(priced), 4)       # v2.20.0: a 1,000 por apuesta, 2 decimales ya se notan
    return {"n": len(items), "won": won, "lost": lost, "push": len(items) - won - lost,
            "hit": round(won / (won + lost), 3) if won + lost else None,
            "units": units, "roi": round(units / len(priced), 3) if priced else None,
            "few": len(items) < RESULTS_MIN_N}


def _ranked(items: list, key) -> list:
    groups = {}
    for i in items:
        groups.setdefault(key(i), []).append(i)
    return sorted(({"name": k, **_record(v)} for k, v in groups.items()), key=lambda g: (-g["units"], -g["n"]))


def _played(rows: list) -> tuple[list, list]:
    """Los picks (desde el 22-oct, ya cobrados, sin los de poca historia ni los
    provisionales) y las apuestas reales jugadas, uno por renglón."""
    picks, bets = [], []
    for r in rows:
        if r.get("started"):
            continue
        base = {"date": r["date"], "league": r.get("league") or "", "match": f"{r['home']} vs {r['away']}"}
        p = r.get("pick") or {}
        if (p.get("result") in PLAYED and not p.get("old_model") and not p.get("low") and p.get("label")
                and not p.get("provisional") and not p.get("apart")):
            # kind: el tipo sin nombres de equipos, para "Por tipo de apuesta" (los por lógica dicen "Como o
            # empate"; los del programa ya dicen "Gana el local")
            picks.append({**base, "type": p["label"], "kind": p.get("kind") or p["label"], "family": p.get("family"),
                          "result": p["result"], "profit": p.get("profit"), "model": p.get("model"),
                          "rule": bool(p.get("rule"))})
        for b in r.get("bets") or []:
            if b["result"] in PLAYED:
                bets.append({**base, "type": b["market"], "family": None, "result": b["result"],
                             "profit": b.get("profit"), "model": None, "rule": False})
    return picks, bets


def _fold(s: str) -> str:
    """Para ordenar sin que los acentos manden al final ("Súper Lig" junto a "Super League")."""
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if not unicodedata.combining(c)).casefold()


_DAY_ORDER = {"live": 0, "waiting": 1, "postponed": 1, "done": 2, "upcoming": 3}


def _mx_day(now=None) -> str:
    """El día de México (UTC-6, como la página) de `now`."""
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    now = now.tz_convert("UTC") if now.tzinfo else now.tz_localize("UTC")
    return (now - pd.Timedelta(hours=6)).strftime("%Y-%m-%d")


def _day_items(rows: list, day: str, upcoming: list) -> list:
    """Todos los picks del día, también los de poca historia (nunca se esconde un
    pick): los terminados (cobrados o con el final ya conocido, "por confirmar"),
    los que se están jugando, los que esperan el resultado y los que todavía no
    empiezan (`upcoming`: {match, league, type, rule, time})."""
    items = []
    for r in rows:
        p = r.get("pick") or {}
        if r["date"] != day or not p.get("label") or p.get("result") == "stale":
            continue
        live = r.get("live") or {}
        status = ("done" if p.get("result") in PLAYED else "live" if live.get("status") == "live"
                  else "postponed" if live.get("status") == POSTPONED else "waiting")
        items.append({"date": day, "league": r.get("league") or "", "match": f"{r['home']} vs {r['away']}",
                      "type": p["label"], "rule": bool(p.get("rule")), "status": status,
                      "result": p["result"] if status == "done" else None,
                      "profit": p.get("profit") if status == "done" else None,
                      "provisional": bool(p.get("provisional")), "decided_live": bool(p.get("decided_live")),
                      "apart": bool(p.get("apart")), "clock": live.get("clock") or "", "time": ""})
    for u in upcoming:
        items.append({"date": day, "league": u["league"], "match": u["match"], "type": u["type"], "rule": u["rule"],
                      "status": "upcoming", "result": None, "profit": None, "provisional": False,
                      "decided_live": False, "apart": False, "clock": "", "time": u["time"]})
    return items


def league_board(rows: list, now=None, upcoming: list | None = None, logic: dict | None = None) -> dict:
    """Por liga (v2.10.0, 7-nov-26). El dueño: "necesito que me des un resumen
    de los partidos que tenemos hasta hoy, pero me lo ordenes por ligas, dime
    cuántas se ganaron y cuántas se perdieron, y necesito que eso también me lo
    muestres en el dashboard", y luego: "solamente quiero ver los partidos de hoy".

    Dos periodos, cada uno con y sin 🎯 y cada liga en orden alfabético:
    - `today`: los partidos de hoy (día de México), todos: ganados y perdidos
      (también los ya terminados que se cobran en la noche) y los que faltan
      (en juego, esperando el resultado o por empezar);
    - `since`: los mismos picks que "Ganadas y perdidas" (`_played`, desde el
      22-oct, ya cobrados, sin los de poca historia).
    Por liga: ganados, perdidos, anulados, los que faltan, la ganancia a 1
    unidad (la página la dice apostando 50) y sus partidos. `priced`: los
    terminados con momio de PlayDoit (los otros no cuentan en la ganancia).
    logic (v2.24.0): los picks por lógica (logic_board.logic_rows), su grupo "logic" en los dos periodos; sin
    los de la forma de antes (apart: la Champions del 9-dic salía con 0 partidos), que se ven en Por día."""
    day = _mx_day(now)

    def period_items(rws: list, up: list) -> tuple[list, list]:
        since, _ = _played(rws)
        for i in since:
            i.update(status="done", provisional=False, decided_live=False, clock="", time="")
        return since, _day_items(rws, day, up or [])

    since, today = period_items(rows, upcoming)

    def record(items: list) -> dict:
        done = [i for i in items if i["status"] == "done"]
        return {**_record(done), "n": len(items), "pending": len(items) - len(done),
                "priced": sum(1 for i in done if i["profit"] is not None), "few": len(items) < RESULTS_MIN_N}

    def leagues(items: list, by_day: bool) -> list:
        out = []
        for name in sorted({i["league"] for i in items}, key=_fold):
            its = [i for i in items if i["league"] == name]
            its = (sorted(its, key=lambda i: (_DAY_ORDER[i["status"]], i["time"], i["match"])) if by_day else
                   sorted(its, key=lambda i: (i["date"], i["match"]), reverse=True))
            out.append({"name": name or "—", **record(its),
                        "matches": [{k: i[k] for k in ("date", "match", "type", "result", "profit", "rule", "status",
                                                        "provisional", "decided_live", "clock", "time")}
                                     for i in its]})
        return out

    def group(its, by_day):
        return {"total": record(its), "leagues": leagues(its, by_day)}

    periods = {"today": {"picks": group(today, True), "rule": group([i for i in today if i["rule"]], True)},
               "since": {"picks": group(since, False), "rule": group([i for i in since if i["rule"]], False)}}
    if logic is not None:
        l_since, l_today = period_items(logic["rows"], logic.get("upcoming"))
        periods["today"]["logic"] = group([i for i in l_today if not i["apart"]], True)
        periods["since"]["logic"] = group(l_since, False)
    return {"periods": periods, "today": day, "since": MODEL_FIXED.strftime("%Y-%m-%d"),
            "logic_since": logic.get("since") if logic else None, "min_n": RESULTS_MIN_N}


def results_board(rows: list, logic_rows: list | None = None) -> dict:
    """Ganadas y perdidas (v2.5.3, 29-oct-26). El dueño: "necesito gráficas y
    datos de ganadas y perdidas, ver los picks más ganadores y perdedores, y las
    ligas, cómo van en las apuestas, si se ganan bien ahí o no".

    Tres grupos: los picks del modelo corregido (desde el 22-oct), los que pasan
    la regla (🎯) y las apuestas reales. Mismo criterio que `summary`: solo lo ya
    liquidado (no el provisional) y sin los de poca historia. Por grupo:
    totales, ganadas/perdidas por día con las unidades acumuladas, el ranking por
    tipo de pick y por liga, los mejores aciertos y los fallos en los que el
    programa estaba más seguro.
    logic_rows (v2.24.0): los picks por lógica (logic_board.logic_rows), el grupo "logic"; por tipo, sin los
    nombres de los equipos ("El visitante o empate")."""
    picks, bets = _played(rows)

    def group(items: list) -> dict:
        days = sorted({i["date"] for i in items})
        won = [sum(1 for i in items if i["date"] == d and i["result"] in WIN_LIKE) for d in days]
        lost = [sum(1 for i in items if i["date"] == d and i["result"] in LOSS_LIKE) for d in days]
        cum, total = [], 0.0
        for d in days:
            total += sum(i["profit"] for i in items if i["date"] == d and i["profit"] is not None)
            cum.append(round(total, 2))
        wins = sorted((i for i in items if (i["profit"] or 0) > 0), key=lambda i: -i["profit"])[:8]
        # el fallo que más pesa: donde el programa estaba más seguro (o el que más costó)
        misses = sorted((i for i in items if i["result"] in LOSS_LIKE),
                        key=lambda i: (-(i["model"] or 0), i["profit"] or 0, i["date"]))[:8]
        row = lambda i: {k: i[k] for k in ("date", "league", "match", "type", "profit", "model")}
        return {"total": _record(items),
                "daily": {"dates": days, "won": won, "lost": lost, "units": cum},
                "by_type": _ranked(items, lambda i: i.get("kind") or i["type"]),
                "by_league": _ranked(items, lambda i: i["league"]),
                "best": [{**row(i), "odds": _american(i["profit"])} for i in wins],
                "worst": [row(i) for i in misses]}

    groups = {"picks": group(picks), "rule": group([p for p in picks if p["rule"]]), "bets": group(bets)}
    if logic_rows is not None:
        groups["logic"] = group(_played(logic_rows)[0])
    return {"groups": groups, "min_n": RESULTS_MIN_N}


# ─────────────────────────────────────────────────────────────
# Por día (v2.19.0, 30-nov-26)
# ─────────────────────────────────────────────────────────────
TREND_DAYS = 7             # la tendencia: los últimos 7 días contra los 7 anteriores
TREND_FLAT = 0.5           # menos de media unidad (25 apostando 50) de diferencia = "igual"
_WEEKDAYS = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")


def _pick_items(rows: list, today: str) -> list:
    """Un renglón por pick del modelo corregido (desde el 22-oct), sin los de poca
    historia (como Ganadas y perdidas): los cobrados, los ya terminados por cobrar
    (provisional, también el que ya se decidió en juego) y los que se juegan o
    esperan el resultado (pending)."""
    out = []
    for r in rows:
        p = r.get("pick") or {}
        if not p.get("label") or p.get("old_model") or p.get("low") or p.get("result") == "stale" \
                or r["date"] > today:
            continue
        live = r.get("live") or {}
        played = p.get("result") in PLAYED
        out.append({"date": r["date"], "league": r.get("league") or "", "match": f"{r['home']} vs {r['away']}",
                    "score": r.get("score"), "type": p["label"], "family": p.get("family"),
                    "rule": bool(p.get("rule")), "result": p["result"] if played else "pending",
                    "profit": p.get("profit") if played else None, "odds": _american(p.get("profit")),
                    "provisional": bool(p.get("provisional")), "decided_live": bool(p.get("decided_live")),
                    "apart": bool(p.get("apart")),
                    "status": ("done" if played else "live" if live.get("status") == "live"
                               else "postponed" if live.get("status") == POSTPONED else "waiting"),
                    "clock": live.get("clock") or "", "time": ""})
    return out


def _parlay_items(parlays: list, today: str) -> list:
    """Un renglón por parlay con bono (dashboard.parlay.parlay_board), en el día
    del parlay (el de su primer partido, como en la pestaña Parlay)."""
    from src.models.program_parlays import parlay_name
    out = []
    for d in parlays or []:
        x = d.get("parlay") or {}
        if not x or d.get("day", "") > today:
            continue
        slot = pd.Timestamp(d["slot"])
        slot = (slot.tz_convert("UTC") if slot.tzinfo else slot.tz_localize("UTC")) - pd.Timedelta(hours=6)
        last = max((pd.Timestamp(y["kickoff"]).tz_convert("UTC") for y in d.get("legs") or []), default=None)
        last = last - pd.Timedelta(hours=6) if last is not None else None
        played = x.get("status") in PLAYED
        out.append({"date": d["day"], "league": "",
                    "match": parlay_name(d.get("kind"), d.get("seq"), slot, x.get("k"), last),
                    "score": None, "type": f"{x.get('k')} partidos · {x.get('won_legs', 0)} ganados",
                    "family": "Parlay", "rule": True, "result": x["status"] if played else "pending",
                    "profit": x.get("profit") if played else None,
                    "odds": x.get("odds_bonus_us") or x.get("odds_us"),
                    "provisional": played and not x.get("settled"), "decided_live": False,
                    "status": "done" if played else ("live" if x.get("locked") else "upcoming"),
                    "clock": "", "time": slot.strftime("%H:%M")})
    return out


def _upcoming_items(upcoming: list, today: str) -> list:
    """Los picks de hoy que todavía no empiezan ({match, league, type, rule, time})."""
    return [{"date": today, "league": u.get("league") or "", "match": u["match"], "score": None, "type": u["type"],
             "family": None, "rule": bool(u.get("rule")), "result": "pending", "profit": None, "odds": None,
             "provisional": False, "decided_live": False, "status": "upcoming", "clock": "", "time": u.get("time") or ""}
            for u in upcoming or []]


def _weekday(ymd: str) -> str:
    return _WEEKDAYS[pd.Timestamp(ymd).weekday()]


def _day_list(items: list, today: str) -> list:
    """Cada día con algo (y hoy), del más viejo al más nuevo: lo jugado, lo que
    deja ese día (1u; la página lo dice apostando 50), el acumulado y sus partidos."""
    by = {}
    for i in items:
        by.setdefault(i["date"], []).append(i)
    by.setdefault(today, [])
    out, cum = [], 0.0
    for d in sorted(by):
        its = by[d]
        # los de la forma de antes (por lógica, Champions del 9-dic) se ven ese día y no cuentan
        done = [i for i in its if i["result"] in PLAYED and not i.get("apart")]
        rec = _record(done)
        cum += rec["units"]
        order = {"live": 0, "waiting": 1, "postponed": 1, "done": 2, "upcoming": 3}
        out.append({"date": d, "weekday": _weekday(d), **rec, "cum": round(cum, 4),
                    "pending": sum(1 for i in its if i["status"] in ("live", "waiting", "upcoming")
                                   and not i.get("apart")),
                    "provisional": sum(1 for i in done if i["provisional"]),
                    "items": sorted(its, key=lambda i: (order.get(i["status"], 9), i["time"], i["match"]))})
    return out


def _trend(days: list, today: str) -> dict:
    """Los últimos TREND_DAYS días (hasta hoy) contra los TREND_DAYS anteriores:
    lo que dejaron, cuántos días en verde y en rojo y si va subiendo o bajando;
    el mejor y el peor día y la racha de días en verde o en rojo hasta el último
    día con algo cobrado."""
    t = pd.Timestamp(today)

    def window(lo, hi):
        ds = [x for x in days if t - pd.Timedelta(days=lo) < pd.Timestamp(x["date"]) <= t - pd.Timedelta(days=hi)
              and x["n"]]
        return {"units": round(sum(x["units"] for x in ds), 4), "days": len(ds),
                "green": sum(1 for x in ds if x["units"] > 0), "red": sum(1 for x in ds if x["units"] < 0),
                "won": sum(x["won"] for x in ds), "lost": sum(x["lost"] for x in ds)}

    last, prev = window(TREND_DAYS, 0), window(2 * TREND_DAYS, TREND_DAYS)
    gap = last["units"] - prev["units"]
    played = [x for x in days if x["n"]]
    streak, sign = 0, 0
    for x in reversed(played):
        s = (x["units"] > 0) - (x["units"] < 0)
        if s == 0 or (sign and s != sign):
            break
        sign, streak = s, streak + 1
    pick = (lambda f: {k: f[k] for k in ("date", "weekday", "units", "won", "lost")}) if played else None
    return {"last": last, "prev": prev, "direction": ("sube" if gap > TREND_FLAT else "baja" if gap < -TREND_FLAT
                                                      else "igual") if prev["days"] and last["days"] else None,
            "best": pick(max(played, key=lambda x: x["units"])) if played else None,
            "worst": pick(min(played, key=lambda x: x["units"])) if played else None,
            "streak": streak, "streak_sign": "verde" if sign > 0 else "rojo" if sign < 0 else None}


def _weeks(days: list) -> list:
    """Por semana (de lunes a domingo): lo que dejó cada una."""
    out = {}
    for x in days:
        if not x["n"]:
            continue
        wk = (pd.Timestamp(x["date"]) - pd.Timedelta(days=pd.Timestamp(x["date"]).weekday())).strftime("%Y-%m-%d")
        w = out.setdefault(wk, {"week": wk, "n": 0, "won": 0, "lost": 0, "units": 0.0})
        w["n"] += x["n"]; w["won"] += x["won"]; w["lost"] += x["lost"]; w["units"] += x["units"]
    return [{**w, "units": round(w["units"], 4),
             "hit": round(w["won"] / (w["won"] + w["lost"]), 3) if w["won"] + w["lost"] else None}
            for _, w in sorted(out.items())]


def days_board(rows: list, parlays: list | None = None, now=None, upcoming: list | None = None,
               logic: dict | None = None) -> dict:
    """Por día (v2.19.0, 30-nov-26). El dueño: "necesito tener mayor visibilidad,
    por ejemplo resultados de ciertos días, de ayer, del sábado, ver las gráficas
    también por día, ver la tendencia que hemos tenido a través de los días, si
    baja o suben las ganancias o las pérdidas, necesito monitorear por día
    también los resultados".

    Tres grupos: los 🎯 (rule), todos los picks del modelo corregido y los
    parlays con bono (`parlays`: los de dashboard.parlay.parlay_board). Por cada
    día de México desde el 22-oct: ganados, perdidos, anulados, acierto, lo que
    dejó (1u), el acumulado y sus partidos; cuentan los cobrados y los ya
    terminados por cobrar ("por confirmar"), y los que se juegan, esperan el
    resultado o no empiezan (`upcoming`, los de hoy) van como "faltan". La
    tendencia (`_trend`) y por semana (`_weeks`).
    logic (v2.24.0, 9-dic-26, el dueño: "necesito ver en el dashboard los resultados de los partidos por
    lógica, necesito visibilidad con gráficas así como el otro"): {rows, upcoming, since} de
    logic_board.logic_rows; el grupo "logic", desde su primer pick."""
    today = _mx_day(now)
    since = MODEL_FIXED.strftime("%Y-%m-%d")
    # el modelo corregido cuenta desde el 22-oct en UTC (old_model), como el encabezado y Ganadas y
    # perdidas: los de la Liga MX de la noche del 21 (México) ya cuentan (v2.20.0: Por día decía +28 y el
    # encabezado +121 con los mismos 🎯)
    picks = _pick_items(rows, today)
    up = _upcoming_items(upcoming, today)
    out = {}
    groups = [("rule", [i for i in picks + up if i["rule"]], since), ("picks", picks + up, since),
              ("parlays", [i for i in _parlay_items(parlays, today) if i["date"] >= since], since)]
    if logic is not None:
        l_since = logic.get("since") or since
        groups.append(("logic", [i for i in _pick_items(logic["rows"], today) + _upcoming_items(logic.get("upcoming"), today)
                                 if i["date"] >= l_since], l_since))
    for key, items, start in groups:
        days = _day_list(items, today)
        out[key] = {"days": days, "trend": _trend(days, today), "weeks": _weeks(days), "since": start,
                    "total": _record([i for i in items if i["result"] in PLAYED and not i.get("apart")])}
    return {"groups": out, "today": today, "since": since}


def team_list(matches: pd.DataFrame) -> list:
    """Equipos con partidos desde SINCE: nombre canónico, visible, su liga y cuántos."""
    if matches.empty:
        return []
    teams = {}
    for r in matches.to_dict("records"):
        for t in (r["h"], r["a"]):
            e = teams.setdefault(t, {"key": t, "name": team_name(t), "n": 0, "leagues": {}})
            e["n"] += 1
            e["leagues"][r["league"]] = e["leagues"].get(r["league"], 0) + 1
    out = []
    for e in teams.values():
        lg = max(e["leagues"], key=e["leagues"].get)
        out.append({"key": e["key"], "name": e["name"], "n": e["n"], "league": league_name(lg), "league_key": lg})
    return sorted(out, key=lambda e: (e["league"], e["name"]))


def team_view(team: str, matches: pd.DataFrame, upcoming: pd.DataFrame, extra: pd.DataFrame | None = None) -> dict:
    """Los partidos del equipo desde SINCE (para la tabla y las gráficas),
    sus promedios y sus próximos partidos con lo que dice el programa.
    extra: espn_matches (copas, Europa, amistosos; 22-oct-26). Los amistosos
    se listan pero no cuentan en el récord ni en los promedios."""
    from dashboard.match_detail import merge_history
    rows = []
    merged = merge_history(matches.to_dict("records") if not matches.empty else [],
                           extra.to_dict("records") if extra is not None and not extra.empty else [])
    for r in merged:
        if team not in (r["h"], r["a"]):
            continue
        home = r["h"] == team
        hg, ag = int(r["home_goals"]), int(r["away_goals"])
        gf, ga = (hg, ag) if home else (ag, hg)
        c = _corners(r)
        cf, ca = (None, None) if c is None else ((c[0], c[1]) if home else (c[1], c[0]))
        rows.append({"date": _day(r["date"]).strftime("%Y-%m-%d"), "league": r.get("label") or league_name(r["league"]),
                     "friendly": r.get("kind") == "amistoso",
                     "opponent": team_name(r["a"] if home else r["h"]), "venue": "L" if home else "V",
                     "gf": gf, "ga": ga, "result": "G" if gf > ga else ("E" if gf == ga else "P"),
                     "cf": cf, "ca": ca, "cards": _cards(r),
                     "key": f"{r['h']} vs {r['a']}"})
    rows.sort(key=lambda x: x["date"])
    off = [r for r in rows if not r["friendly"]]
    n = len(off)
    avg = lambda xs: round(sum(xs) / len(xs), 2) if xs else None
    nxt = []
    for u in (upcoming.to_dict("records") if not upcoming.empty else []):
        h, _, a = str(u["match"]).partition(" vs ")
        if team not in (h, a):
            continue
        probs = [_num(u.get(f"p_{s}")) for s in SIDES]
        nxt.append({"date": pd.Timestamp(u["match_date"]).isoformat(), "league": league_name(u.get("league")),
                    "home": team_name(h), "away": team_name(a), "key": f"{h} vs {a}",
                    "probs": None if None in probs else [round(x, 3) for x in probs]})
    nxt.sort(key=lambda x: x["date"])
    return {"team": team_name(team), "key": team, "matches": rows, "upcoming": nxt,
            "record": {"w": sum(r["result"] == "G" for r in off), "d": sum(r["result"] == "E" for r in off),
                       "l": sum(r["result"] == "P" for r in off)},
            "avg": {"gf": avg([r["gf"] for r in off]), "ga": avg([r["ga"] for r in off]),
                    "cf": avg([r["cf"] for r in off if r["cf"] is not None]),
                    "ca": avg([r["ca"] for r in off if r["ca"] is not None]),
                    "cards": avg([r["cards"] for r in off if r["cards"] is not None])} if n else None}


def picks_series(rows: list) -> dict:
    """Unidades acumuladas de los picks del programa por día: una línea para
    el modelo con error (antes del 22-oct), otra para el corregido y otra
    para los del corregido que pasan la regla (🎯).

    v2.11.0 (8-nov-26): con las filas de past_matches, los mismos picks que
    Anteriores y Ganadas y perdidas: ya cobrados, sin los de poca historia ni
    los provisionales. Leía program_picks aparte y no cuadraba: la línea de
    todos terminaba en -660 y los totales decían -784 (contaba los de poca
    historia), y la de antes del 22 oct contaba 7 picks de segundas
    divisiones que Anteriores no lista (-833 contra -894)."""
    recs = []
    for r in rows:
        p = r.get("pick") or {}
        if (r.get("started") or not p.get("label") or p.get("provisional") or p.get("low")
                or p.get("result") not in PLAYED or p.get("profit") is None):
            continue
        recs.append({"d": r["date"], "old": bool(p.get("old_model")), "rule": bool(p.get("rule")),
                     "profit": float(p["profit"])})
    if not recs:
        return {"dates": [], "old": [], "fixed": [], "rule": []}
    p = pd.DataFrame(recs)
    dates = sorted(p["d"].unique())
    out = {"dates": dates}
    for name, mask in (("old", p["old"]), ("fixed", ~p["old"]), ("rule", ~p["old"] & p["rule"])):
        daily = p[mask].groupby("d")["profit"].sum()
        if daily.empty:
            out[name] = [None] * len(dates)
            continue
        cum, total, first = [], 0.0, daily.index.min()
        for d in dates:
            total += float(daily.get(d, 0.0))
            cum.append(round(total, 2) if d >= first and (name != "old" or d <= daily.index.max()) else None)
        out[name] = cum
    return out


def punished_board(rows: list, upcoming: list | None = None, state: dict | None = None) -> dict:
    """Castigados (v2.27.0, 10-dic-26): los tipos de pick con su récord y si están castigados, los picks
    castigados por jugar y los ya jugados con su propio dinero (no cuenta en ningún otro total).
    rows: past_matches (cada fila trae aparte su castigado); upcoming: los castigados por jugar
    ({match, league, time, date, label, family, odds_us}); state: model_state['pick_punish']."""
    played, done = [], []
    for r in rows:
        p = r.get("punished")
        if not p:
            continue
        res = p.get("result")
        settled = res in PLAYED and not p.get("provisional")
        item = {"date": r["date"], "league": r.get("league") or "", "match": f"{r['home']} vs {r['away']}",
                "score": r.get("score"), "type": p.get("label"), "family": p.get("family"),
                "result": res if res in PLAYED else "pending", "provisional": bool(p.get("provisional")),
                "profit": p.get("profit") if res in PLAYED else None, "odds": _american(p.get("profit")),
                "model": p.get("model"), "market": p.get("market")}
        played.append(item)
        if settled:
            done.append(item)
    played.sort(key=lambda x: x["date"], reverse=True)
    st = state or {}
    types = sorted(((st.get("types") or {}).items()),
                   key=lambda kv: (not kv[1].get("punished"), -(int(kv[1].get("lost") or 0) - int(kv[1].get("won") or 0))))
    return {"record": _record(done), "played": played, "upcoming": upcoming or [],
            "types": [{"key": k, **v} for k, v in types], "punished": list(st.get("punished") or []),
            "changes": list(st.get("changes") or [])[:12], "updated": st.get("updated"),
            "min_picks": st.get("min_picks"), "counted_since": st.get("counted_since")}
