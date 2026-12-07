"""
tests/test_entre_ellos.py
=========================
Entre ellos (v2.22.0, 7-dic-26). El dueño: "necesito que aprendas a analizar encuentros entre rivales, cómo les
va con ciertos equipos, cantidad de goles que hay cada vez que se enfrentan … cómo les va de visitante o de
local". En 133 mil partidos nada de entre ellos le ganó a los momios; aprobó "el 1, 2 y 3": (1) el modelo deja
de mezclar sus goles (tests/test_model_fixes.py), (2) el resumen completo en el dashboard y una línea en
Telegram, solo información, y (3) un vigilante semanal que avisa si alguna señal empieza a ganarle al mercado.
Sin DB.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from src.features import pair_history as PH
from src.models import h2h_watch as W

KICK = pd.Timestamp("2026-12-12 14:30", tz="UTC")
NAMES = lambda t: t.title()


def _m(date, h, a, hg, ag, league="soccer_germany_bundesliga", kind=None, label=None):
    r = {"date": pd.Timestamp(date), "h": h, "a": a, "home_goals": hg, "away_goals": ag, "league": league}
    if kind:
        r["kind"] = kind
    if label:
        r["label"] = label
    return r


DUELS = [
    _m("2026-04-12", "dortmund", "augsburg", 4, 1, label="Bundesliga"),
    _m("2025-11-08", "augsburg", "dortmund", 1, 1, label="Bundesliga"),
    _m("2025-03-01", "dortmund", "augsburg", 2, 0, label="Bundesliga"),
    _m("2024-10-19", "augsburg", "dortmund", 2, 1, label="Bundesliga"),
    _m("2024-02-03", "dortmund", "augsburg", 3, 3, label="Bundesliga"),
    _m("2023-12-20 19:45", "dortmund", "augsburg", 1, 0, kind="copa", label="DFB Pokal"),
]


# ─── el resumen ──────────────────────────────────────────────────────────────

def test_the_summary_is_read_from_todays_home_team():
    s = PH.summary(DUELS, "dortmund", "augsburg", KICK, NAMES)
    assert (s["n"], s["w"], s["d"], s["l"], s["since"]) == (6, 3, 2, 1, 2023)
    assert s["here"] == {"n": 4, "w": 3, "d": 1, "l": 0}                # en casa de Dortmund
    assert (s["goals"], s["goals_home"], s["goals_away"]) == (3.2, 2.0, 1.2)
    assert (s["over25"], s["btts"]) == (3, 4)
    assert s["last"]["match"] == "Dortmund vs Augsburg" and s["last"]["score"] == "4-1"
    assert s["competitions"][0] == {"name": "Bundesliga", "n": 5}
    away = PH.summary(DUELS, "augsburg", "dortmund", KICK, NAMES)      # visto desde el otro lado
    assert (away["w"], away["d"], away["l"], away["here"]["n"]) == (1, 2, 3, 2)


def test_a_match_already_played_is_not_in_its_own_history():
    # 7-dic-26: matches.date es la medianoche; "antes de la hora del partido" lo metía en su propio historial
    today = _m("2026-12-12", "dortmund", "augsburg", 0, 5)
    s = PH.summary(DUELS + [today], "dortmund", "augsburg", KICK, NAMES)
    assert s["n"] == 6 and s["last"]["score"] == "4-1"
    late = PH.summary(DUELS + [today], "dortmund", "augsburg", KICK + pd.Timedelta(days=3), NAMES)
    assert late["n"] == 7                                               # tres días después, ya es historia


def test_the_same_match_from_two_sources_counts_once_and_friendlies_do_not_count():
    espn_twin = _m("2026-04-12 13:30", "dortmund", "augsburg", 4, 1, kind="liga", label="German Bundesliga")
    friendly = _m("2025-07-20", "augsburg", "dortmund", 0, 6, kind="amistoso")
    s = PH.summary(DUELS + [espn_twin, friendly], "dortmund", "augsburg", KICK, NAMES)
    assert s["n"] == 6 and s["w"] == 3
    assert PH.summary([friendly], "dortmund", "augsburg", KICK, NAMES) is None


def test_the_telegram_line_needs_three_meetings_and_reads_plainly():
    s = PH.summary(DUELS, "dortmund", "augsburg", KICK, NAMES)
    assert PH.telegram_line(s) == ("🤝 Entre ellos: Dortmund ganó 3, empataron 2 y Augsburg ganó 1 (6 partidos "
                                   "desde 2023) · 3.2 goles por partido · ambos anotaron en 4 · <i>solo información</i>")
    assert PH.telegram_line(PH.summary(DUELS[:2], "dortmund", "augsburg", KICK, NAMES)) is None
    assert PH.telegram_line(None) is None
    zero = PH.summary([DUELS[0], DUELS[2], DUELS[5]], "augsburg", "dortmund", KICK, NAMES)
    assert PH.result_words(zero) == "Augsburg no ganó ninguno, ningún empate y Dortmund ganó 3"


def test_the_pairs_are_read_in_one_query_per_table(monkeypatch):
    seen = []

    def read_sql(sql, engine, params=None):
        seen.append((" ".join(str(sql).split()), params))
        if "FROM matches" in str(sql):
            return pd.DataFrame([{"date": "2026-04-12", "league": "soccer_germany_bundesliga", "h": "dortmund",
                                  "a": "augsburg", "home_goals": 4, "away_goals": 1}])
        raise RuntimeError('relation "espn_matches" does not exist')
    monkeypatch.setattr(PH.pd, "read_sql", read_sql)
    rows = PH.load_pairs(object(), [("Dortmund", "Augsburg"), ("dortmund", "augsburg"), ("a", None)])
    assert len(seen) == 2 and seen[0][1] == {"h0": "dortmund", "a0": "augsburg"}          # sin repetir la pareja
    assert "(LOWER(m.home_team) = p.a AND LOWER(m.away_team) = p.h)" in seen[0][0]         # los dos sentidos
    assert rows[0]["label"] == "Bundesliga"
    assert PH.load_pairs(object(), []) == []


# ─── el dashboard ────────────────────────────────────────────────────────────

def test_the_match_detail_carries_the_whole_history_between_them():
    from dashboard import match_detail as MD
    pair = pd.DataFrame([{k: v for k, v in d.items() if k not in ("kind", "label")} for d in DUELS[:5]])
    cups = pd.DataFrame([{"date": pd.Timestamp("2023-12-20 19:45", tz="UTC"), "league": "DFB Pokal", "kind": "copa",
                          "h": "dortmund", "a": "augsburg", "home_goals": 1, "away_goals": 0}])
    d = MD.match_detail(pd.DataFrame(), pd.DataFrame(columns=["team"]), "dortmund", "augsburg", KICK,
                        pair=pair, pair_extra=cups)
    b = d["between"]
    assert (b["n"], b["w"], b["d"], b["l"]) == (6, 3, 2, 1)
    assert {"name": "DFB Pokal", "n": 1} in b["competitions"]
    assert [x["score"] for x in d["h2h"]] == ["4-1", "1-1", "2-0", "2-1", "3-3"]
    # el partido ya jugado no se ve en su propio "entre ellos" (antes: date < hora del partido)
    played = pd.concat([pair, pd.DataFrame([{"date": pd.Timestamp("2026-12-12"), "league": "x", "h": "dortmund",
                                             "a": "augsburg", "home_goals": 0, "away_goals": 5}])])
    d2 = MD.match_detail(played, pd.DataFrame(columns=["team"]), "dortmund", "augsburg", KICK)
    assert d2["h2h"][0]["score"] == "4-1" and d2["between"]["n"] == 5


def test_the_match_endpoint_asks_for_the_pair_without_a_date_limit(monkeypatch):
    import dashboard.app as dash
    seen = []

    def fake_q(sql, params=None, optional=False):
        s = " ".join(str(sql).split())
        seen.append((s, params))
        if "FROM matches" in s:                       # los últimos de cada uno y la pareja
            return pd.DataFrame([{k: v for k, v in d.items() if k not in ("kind", "label")} for d in DUELS[:5]])
        return pd.DataFrame(columns=["team"])
    monkeypatch.setattr(dash, "_q", fake_q)
    d = dash.app.test_client().get("/api/match?home=dortmund&away=augsburg&date=2026-12-12T14:30:00%2B00:00").get_json()
    assert d["ok"] and d["between"]["n"] == 5
    pair_sql, p = next((s, p) for s, p in seen if "LOWER(home_team) = :h AND LOWER(away_team) = :a" in s)
    assert "1100" not in pair_sql and "LIMIT" not in pair_sql                   # toda la historia de los dos
    assert str(p["c"]).startswith("2026-12-11 02:30")                           # 36 h antes del partido


def _node(code: str):
    if not shutil.which("node"):
        pytest.skip("sin node")
    js = (Path(__file__).parent.parent / "dashboard" / "ui_es5.js").read_text(encoding="utf-8")
    fns = []
    for n in ("esc", "shortDate", "wonWords", "betweenHtml"):
        m = re.search(r"^function " + n + r"\(.*\}[ \t]*\n", js, re.M) or re.search(r"^function " + n + r"\(.*?^}\n", js, re.S | re.M)
        assert m, n
        fns.append(m.group(0))
    out = subprocess.run(["node", "-e", "var MESES = ['ene','feb','mar','abr','may','jun','jul','ago','sep','oct',"
                          "'nov','dic'];\n" + "\n".join(fns) + code],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_page_says_it_in_plain_words_and_that_the_pick_does_not_change():
    s = PH.summary(DUELS, "dortmund", "augsburg", KICK, NAMES)
    s = json.loads(json.dumps(s))
    got = _node("var d = " + json.dumps({"between": s, "h2h": [{"date": "2026-04-12T00:00:00+00:00",
                                                                 "match": "Dortmund vs Augsburg", "score": "4-1",
                                                                 "league": "Bundesliga"}]}) +
                ";\nconsole.log(JSON.stringify([betweenHtml(d).replace(/<[^>]+>/g, ''), betweenHtml({h2h: []})]));")
    text = got[0]
    assert "🤝 Entre ellos · 6 partidos desde 2023, sin amistosos" in text
    assert "Dortmund ganó 3, empataron 2 y Augsburg ganó 1." in text
    assert "En casa de Dortmund: 4 partidos, ganó 3, empataron 1 y Augsburg ganó 0." in text
    assert "Goles: 3.2 por partido (Dortmund 2 · Augsburg 1.2) · más de 2.5: 3 de 6 · ambos anotan: 4 de 6" in text
    assert "Últimos: 12 abr 4-1" in text
    assert "el pick no cambia por esto" in text
    assert got[1] == ""                                                        # sin duelos: nada


# ─── Telegram ────────────────────────────────────────────────────────────────

def test_the_lineup_message_carries_the_line_and_a_failed_query_sends_it_without(monkeypatch):
    from src.models import match_blocks as MB
    rows = [{"match": "dortmund vs augsburg", "match_date": KICK}, {"match": "x vs y", "match_date": KICK}]
    lines = MB.pair_lines(rows, DUELS)
    assert list(lines) == ["dortmund vs augsburg"] and lines["dortmund vs augsburg"][0].startswith("🤝 Entre ellos:")
    missing = {"dortmund vs augsburg": ["⚠️ falta Guirassy"]}
    monkeypatch.setattr(PH, "load_pairs", lambda engine, pairs: DUELS)
    both = MB.with_pair_lines(missing, rows, object())
    assert both["dortmund vs augsburg"][0] == "⚠️ falta Guirassy" and len(both["dortmund vs augsburg"]) == 2
    assert missing == {"dortmund vs augsburg": ["⚠️ falta Guirassy"]}         # no toca el de entrada

    def boom(engine, pairs):
        raise RuntimeError("neon caído")
    monkeypatch.setattr(PH, "load_pairs", boom)
    assert MB.with_pair_lines(missing, rows, object()) == missing


# ─── el vigilante semanal ────────────────────────────────────────────────────

def _r(n=6, w=4, d=1, l=1, goals=2.5, ph=0.55, pa=0.20, po=0.55, hg=2, ag=1):
    return {"match": "dortmund vs augsburg", "match_date": KICK, "league": "soccer_germany_bundesliga",
            "pin_home": ph, "pin_draw": 1 - ph - pa, "pin_away": pa, "mkt_over25": po, "hg": hg, "ag": ag,
            "n": n, "w": w, "d": d, "l": l, "goals": goals}


PRICE = {"home": 1.7, "draw": 3.9, "away": 4.8, "over": 1.75, "under": 2.05}


def test_each_signal_bets_the_side_it_names():
    names = lambda r, p=PRICE: [(b[0], round(b[1], 2), b[2], b[3] and round(b[3], 2)) for b in W.bets_of(r, p)]
    assert names(_r()) == [("domina", 0.55, True, 1.7)]                         # 4 de 6 = 67%: domina el local
    assert names(_r(n=4, w=1, d=2, l=1, ph=0.60, pa=0.15, hg=0, ag=0)) == [
        ("maldicion", 0.4, True, round(1 / (1 / 3.9 + 1 / 4.8), 2))]             # el favorito que no le gana
    assert names(_r(n=4, w=0, d=2, l=2, ph=0.62, pa=0.15)) == [                 # las dos a la vez
        ("maldicion", 0.38, False, round(1 / (1 / 3.9 + 1 / 4.8), 2)), ("bestia", 0.15, False, 4.8)]
    assert names(_r(w=2, d=2, l=2, goals=3.5, hg=2, ag=2)) == [("goleadores", 0.55, True, 1.75)]
    assert names(_r(w=2, d=2, l=2, goals=1.8, hg=1, ag=0)) == [("cerrados", 0.45, True, 2.05)]
    assert W.bets_of(_r(n=3, w=3, d=0, l=0)) == []                             # con 3 duelos no hay señal
    assert names(_r(), None) == [("domina", 0.55, True, None)]                 # sin momio: cuenta, sin dinero


def test_a_signal_needs_enough_matches_beating_the_market_and_the_price():
    few = W.evaluate([_r(hg=2, ag=0)] * 40, {"dortmund vs augsburg": [(KICK, PRICE)]}, now=KICK)
    assert few["signals"]["domina"]["verdict"] == "insuficiente" and few["matches"] == 40
    wins = [_r(hg=2, ag=0)] * 90 + [_r(hg=0, ag=1)] * 30                       # 75 de cada 100 contra 55
    st = W.evaluate(wins, {"dortmund vs augsburg": [(KICK, PRICE)]}, now=KICK)
    assert st["signals"]["domina"]["verdict"] == "a favor"
    assert W.changed(None, st) == ["domina"] and W.changed(st, st) == []       # se avisa una vez
    even = [_r(hg=2, ag=0)] * 66 + [_r(hg=0, ag=1)] * 54                        # 55 de cada 100: como dicen
    assert W.evaluate(even, {}, now=KICK)["signals"]["domina"]["verdict"] == "sin evidencia"


def test_the_weekly_block_reads_plainly():
    st = W.evaluate([_r(hg=2, ag=0)] * 30 + [_r(hg=0, ag=1)] * 30, {"dortmund vs augsburg": [(KICK, PRICE)]}, now=KICK)
    lines = W.weekly_lines(st)
    assert lines[1] == "🤝 <b>ENTRE ELLOS (solo se mide)</b>" and "desde el 26-sep" in lines[2]
    assert lines[3] == ("• El que domina el duelo: 60 partidos, salió 50 de cada 100 y las casas decían 55; apostando 50 a "
                        "cada uno, −450 pesos (en el historial perdía 3.6 de cada 100 apostados)")
    assert lines[4].startswith("• La bestia negra: todavía ninguno")
    assert lines[-1] == "Ninguna le gana a las casas (para opinar faltan 40 partidos en la que más lleva): el pick no las usa."
    assert W.weekly_lines({}) == []
    assert "🚨 El que domina el duelo" in "\n".join(W.weekly_lines(W.evaluate(
        [_r(hg=2, ag=0)] * 90 + [_r(hg=0, ag=1)] * 30, {"dortmund vs augsburg": [(KICK, PRICE)]}, now=KICK)))


def test_prices_are_matched_by_name_and_hour():
    idx = W.price_index([{"match": "Borussia Dortmund vs FC Augsburg", "kickoff": KICK, "consensus_home_odds": 1.7,
                          "consensus_draw_odds": 3.9, "consensus_away_odds": 4.8, "consensus_over25_odds": 1.75,
                          "consensus_under25_odds": 2.05}],
                        normalize=lambda t: {"borussia dortmund": "dortmund", "fc augsburg": "augsburg"}[t.lower()])
    assert W.price_for(idx, _r())["home"] == 1.7
    assert W.price_for(idx, {**_r(), "match_date": KICK + pd.Timedelta(hours=7)}) is None


def test_the_weekly_runs_it_and_the_owner_hears_only_when_a_signal_starts_winning(monkeypatch):
    import scripts.notify_telegram as T
    import scripts.orchestrator as O
    from src.utils import output_checks as oc
    steps = []
    monkeypatch.setattr(O, "run_step", lambda logger, name, fn, *a, **k: steps.append((name, fn)) or True)
    O.run_weekly(None)
    names = [n for n, _ in steps]
    assert ("Entre ellos (vigilancia)", O.step_h2h_watch) in steps
    assert names.index("Entre ellos (vigilancia)") < names.index("Weekly Telegram report")
    assert W.STATE_KEY in oc.WEEKLY_KEYS                                         # el chequeo diario avisa si deja de correr
    sent = []
    monkeypatch.setattr(T, "send_message", lambda m: sent.append(m))
    good = W.evaluate([_r(hg=2, ag=0)] * 90 + [_r(hg=0, ag=1)] * 30, {"dortmund vs augsburg": [(KICK, PRICE)]}, now=KICK)
    monkeypatch.setattr(W, "load_h2h_watch", lambda: good)
    monkeypatch.setattr(W, "run_h2h_watch", lambda verbose=True: good)
    O.step_h2h_watch()
    assert sent == []                                                            # ya estaba a favor: silencio
    monkeypatch.setattr(W, "load_h2h_watch", lambda: {})
    O.step_h2h_watch()
    assert len(sent) == 1 and sent[0].startswith("🤝 <b>Entre ellos: una señal le está ganando a las casas</b>")
