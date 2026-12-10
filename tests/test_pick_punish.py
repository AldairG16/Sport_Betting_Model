"""
Los picks castigados (v2.27.0, 10-dic-26).

El dueño: "castigar ... picks en donde tenemos más pérdidas que victorias ... que
se sigan guardando y el programa siga aprendiendo de ellos pero que ya no
aparezcan en los resultados principales si no que en el dashboard aparezcan en
los castigados, y que no afecte al dinero que se va ganando o perdiendo". Sin DB.
"""

from datetime import datetime, timezone

import pandas as pd

from dashboard import board as B
from dashboard import visibility as V
from src.models import pick_punish as PUN
from src.models import program_picks as PP
from tests.test_program_parlays import _mvs, _up

T0 = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
T1 = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)


def _rec(market, won, lost, units=0.0):
    return {"market": market, "won": won, "lost": lost, "units": units}


# ─── el récord y la regla ────────────────────────────────────────────────────

def test_a_type_is_its_market_and_corners_and_cards_lose_the_line():
    assert PUN.pick_type("btts_no") == "btts_no" and PUN.pick_type("under_3.5") == "under_3.5"
    assert PUN.pick_type("corners_under_9.5") == PUN.pick_type("corners_under_10.0") == "corners_under"
    assert PUN.pick_type("cards_over_4.5") == "cards_over" and PUN.pick_type(None) is None
    recs = PUN.records([_rec("corners_under_9.5", 3, 5, -1.0), _rec("corners_under_10.5", 2, 1, 0.5)])
    assert recs == {"corners_under": {"won": 5, "lost": 6, "units": -0.5}}
    assert PUN.type_name("btts_no") == "No anotan ambos" and PUN.type_name("corners_under") == "Menos córners"


def test_more_losses_than_wins_with_ten_or_more_punishes_and_a_tie_brings_it_back():
    st = PUN.evaluate([_rec("btts_no", 33, 47, -18.5), _rec("btts", 61, 41, -4.1), _rec("draw", 3, 6, 2.0)], None, T0)
    assert st["punished"] == ["btts_no"]                  # el empate tiene 9: todavía no se juzga
    assert st["types"]["btts_no"]["since"] == T0.isoformat() and st["types"]["btts"]["punished"] is False
    assert st["changes"][0]["what"] == "castigado" and st["changes"][0]["name"] == "No anotan ambos"
    # sigue castigado: la fecha de entrada no cambia
    again = PUN.evaluate([_rec("btts_no", 40, 50)], st, T1)
    assert again["types"]["btts_no"]["since"] == T0.isoformat() and len(again["changes"]) == 1
    # sus picks se siguen cobrando: cuando empareja, regresa
    back = PUN.evaluate([_rec("btts_no", 50, 50)], again, T1)
    assert back["punished"] == [] and back["types"]["btts_no"]["back"] == T1.isoformat()
    assert [c["what"] for c in back["changes"]] == ["regresó", "castigado"]


def test_the_record_counts_what_results_counts():
    """Desde el modelo corregido (22-oct) y sin los de poca historia, como Resultados: con todo, el Empate
    salía castigado por los picks de la versión con error de septiembre."""
    assert PUN.SINCE == B.MODEL_FIXED.strftime("%Y-%m-%d")
    assert PP.LOW_HISTORY.startswith(PUN.LOW_HISTORY)


# ─── el pick: se guarda igual, marcado ───────────────────────────────────────

def test_the_pick_of_a_punished_type_is_saved_marked_and_does_not_change():
    mvs, up = pd.DataFrame([_mvs(league="soccer_usa_mls")]), pd.DataFrame([_up()])
    plain, = PP.build_picks(mvs, up)
    marked, = PP.build_picks(mvs, up, punished=("over25",))
    assert plain["market"] == "over25" and plain["reason"] and plain["punished"] is False   # sin 🎯 en la MLS
    assert marked["punished"] is True
    assert {k: v for k, v in marked.items() if k != "punished"} == {k: v for k, v in plain.items() if k != "punished"}
    other, = PP.build_picks(mvs, up, punished=("btts_no", "under25", "home_win"))
    assert other["punished"] is False


def test_the_target_is_never_punished():
    mvs, up = pd.DataFrame([_mvs()]), pd.DataFrame([_up()])
    star, = PP.build_picks(mvs, up, punished=("home_win",))
    assert star["reason"] is None and star["market"] == "home_win" and star["punished"] is False


def test_a_match_without_a_pick_is_not_marked():
    assert PUN.flag(None, "Sin momio", ("home_win",)) is None
    assert PUN.flag("home_win", None, ("home_win",)) is False          # el 🎯
    assert PUN.flag("corners_under_9.5", "sin 🎯", ("corners_under",)) is True


# ─── lo que ve el dueño ──────────────────────────────────────────────────────

KICK = pd.Timestamp("2026-12-11 02:00", tz="UTC")
MATCHES = pd.DataFrame([
    {"date": pd.Timestamp("2026-12-11"), "league": "soccer_usa_mls", "h": "atlas", "a": "toluca", "home_goals": 2,
     "away_goals": 1, "home_corners": 5, "away_corners": 4, "home_yellow": 1, "away_yellow": 2, "home_red": 0,
     "away_red": 0},
    {"date": pd.Timestamp("2026-12-11"), "league": "soccer_usa_mls", "h": "leon", "a": "puebla", "home_goals": 1,
     "away_goals": 0, "home_corners": 5, "away_corners": 4, "home_yellow": 1, "away_yellow": 2, "home_red": 0,
     "away_red": 0},
])
MVS = pd.DataFrame([{"match": m, "match_date": KICK, "p_home": 0.5, "p_draw": 0.25, "p_away": 0.25,
                     "pin_home": 0.5, "pin_draw": 0.25, "pin_away": 0.25} for m in ("atlas vs toluca", "leon vs puebla")])
PICKS = pd.DataFrame([
    {"match": "atlas vs toluca", "match_date": KICK, "league": "soccer_usa_mls", "label": "No anotan ambos",
     "market": "btts_no", "family": "Ambos anotan", "reason": "No es el muy favorito", "model_prob": 0.55,
     "market_prob": 0.5, "result": "loss", "profit": -1.0, "source": None, "punished": True},
    {"match": "leon vs puebla", "match_date": KICK, "league": "soccer_usa_mls", "label": "Gana el local",
     "market": "home_win", "family": "Ganador", "reason": "No es el muy favorito", "model_prob": 0.55,
     "market_prob": 0.5, "result": "win", "profit": 0.9, "source": None, "punished": False},
])


def _rows():
    return B.past_matches(MATCHES, MVS, PICKS, pd.DataFrame(), normalize=lambda t: str(t).lower(),
                          now=pd.Timestamp("2026-12-12", tz="UTC"))


def test_a_punished_pick_is_out_of_every_total_and_only_in_castigados():
    rows = _rows()
    atlas = next(r for r in rows if r["key"] == "atlas vs toluca")
    assert atlas["pick"]["punished"] is True and atlas["pick"].get("label") is None   # en Partidos: solo el aviso
    assert atlas["punished"]["label"] == "No anotan ambos"
    s = B.summary(rows)
    assert s["picks_fixed"] == {"n": 1, "won": 1, "profit": 0.9, "priced": 1}     # solo el que no está castigado
    res = B.results_board(rows)
    assert res["groups"]["picks"]["total"]["n"] == 1 and res["groups"]["picks"]["total"]["units"] == 0.9
    assert B.picks_series(rows)["fixed"][-1] == 0.9
    board = B.punished_board(rows, [], PUN.evaluate([_rec("btts_no", 33, 47, -18.5)], None, T0))
    assert board["record"]["n"] == 1 and board["record"]["lost"] == 1 and board["record"]["units"] == -1.0
    assert board["played"][0]["type"] == "No anotan ambos" and board["punished"] == ["btts_no"]
    assert board["types"][0]["key"] == "btts_no" and board["types"][0]["punished"] is True


def test_the_upcoming_match_shows_only_the_notice():
    shown = V.saved_pick({"market": "btts_no", "label": "No anotan ambos", "reason": "No es el muy favorito",
                          "punished": True})
    assert shown == {"label": "", "reason": "", "punished": True}
    import numpy as np
    normal = V.saved_pick({"market": "btts", "label": "Ambos anotan", "reason": "x", "punished": np.bool_(False)})
    assert normal["label"] == "Ambos anotan" and "punished" not in normal
    assert PUN.is_true(np.bool_(True)) and not PUN.is_true(float("nan")) and not PUN.is_true(None)


def test_the_check_catches_a_mark_that_does_not_match_the_list():
    rows = [{"match": "a vs b", "market": "btts_no", "reason": "sin 🎯", "punished": True},
            {"match": "c vs d", "market": "under25", "reason": "sin 🎯", "punished": None},
            {"match": "e vs f", "market": "home_win", "reason": None, "punished": True},
            {"match": "g vs h", "market": "btts", "reason": "sin 🎯", "punished": False}]
    bad = PUN.mismatches(rows, ["btts_no", "under25", "home_win"])
    assert len(bad) == 2
    assert "c vs d" in bad[0] and "debía salir castigado" in bad[0]
    assert "e vs f" in bad[1] and "sin deber" in bad[1]                 # un 🎯 castigado también es error
