"""
Tres detalles de pantalla (v2.18.0, el dueño eligió F1 el 28-nov-26 tras ver el
tablero del viernes: "es un desastre"): salía "Willem Ii", "Real Racing Club de
Santander" completo, y el "Más de 1.5 goles" de Marítimo 0-2 al 87' seguía con ⏳
aunque ya se había cumplido.
"""

import pandas as pd

from dashboard import board as B
from dashboard.display import team_name
from src.features import live_scores as LS


def test_team_names_like_the_owner_reads_them():
    assert team_name("willem ii") == "Willem II"
    assert team_name("real racing club de santander") == "Racing de Santander"
    assert team_name("la galaxy") == "LA Galaxy" and team_name("jong psv") == "Jong PSV"


def test_a_goals_pick_is_decided_before_the_final_whistle():
    s = {"home_goals": 0, "away_goals": 2}
    assert LS.decided_result("over_1.5", s, 1.335) == ("win", round(1.335 - 1, 2))   # Marítimo 0-2 al 87'
    assert LS.decided_result("under_1.5", s, 2.9) == ("loss", -1.0)
    assert LS.decided_result("over25", s, 1.9) == (None, None)             # 2 goles: todavía no
    assert LS.decided_result("under25", s, 1.9) == (None, None)            # puede ganar o perder
    assert LS.decided_result("btts", {"home_goals": 1, "away_goals": 1}, 1.8) == ("win", 0.8)
    assert LS.decided_result("btts_no", {"home_goals": 1, "away_goals": 1}, 2.0) == ("loss", -1.0)
    assert LS.decided_result("btts_no", s, 2.0) == (None, None)            # todavía puede anotar el otro
    assert LS.decided_result("home_win", {"home_goals": 4, "away_goals": 0}, 1.3) == (None, None)
    assert LS.decided_result("corners_over_9.5", {"home_goals": 1, "away_goals": 0}, 1.9) == (None, None)


def _live(status, hg, ag, clock="87'"):
    return pd.DataFrame([{"home": "maritimo", "away": "nacional", "kickoff": pd.Timestamp("2026-11-27 20:15", tz="UTC"),
                          "home_goals": hg, "away_goals": ag, "home_corners": 7, "away_corners": 1,
                          "home_cards": 4, "away_cards": 5, "status": status, "clock": clock}])


def _pick(market="over_1.5", label="Más de 1.5 goles"):
    return {"match": "maritimo vs nacional", "match_date": pd.Timestamp("2026-11-27 20:15", tz="UTC"),
            "league": "soccer_portugal_primeira_liga", "label": label, "market": market, "family": "Goles",
            "reason": "Poca historia", "model_prob": 0.734, "market_prob": 0.708, "result": None, "profit": None,
            "source": None, "playdoit_odds": 1.335}


def _rows(pick, live):
    return B.past_matches(pd.DataFrame(), pd.DataFrame(), pd.DataFrame([pick]), pd.DataFrame(),
                          normalize=lambda t: str(t).lower(), now=pd.Timestamp("2026-11-27 22:05", tz="UTC"),
                          live=live)


def test_the_board_shows_the_decided_pick_while_the_match_is_live():
    r = _rows(_pick(), _live("live", 0, 2))[0]
    p = r["pick"]
    assert p["result"] == "win" and p["provisional"] and p["decided_live"] and p["profit"] == round(1.335 - 1, 2)
    assert B.summary(_rows(_pick(), _live("live", 0, 2)))["picks_fixed"]["n"] == 0   # cuenta cuando se cobre
    # lo que todavía puede cambiar sigue ⏳
    r = _rows(_pick("over25", "Más de 2.5 goles"), _live("live", 0, 2))[0]
    assert r["pick"]["result"] == "pending" and not r["pick"].get("decided_live")
    # con el final, como antes (provisional del final, sin la marca de "en vivo")
    r = _rows(_pick(), _live("final", 0, 2, "FT"))[0]
    assert r["pick"]["result"] == "win" and r["pick"]["provisional"] and not r["pick"].get("decided_live")


def test_the_league_tab_says_it_was_decided_live():
    rows = _rows(_pick(), _live("live", 0, 2))
    board = B.league_board(rows, now=pd.Timestamp("2026-11-27 22:05", tz="UTC"))
    ms = [m for lg in board["periods"]["today"]["picks"]["leagues"] for m in lg["matches"]]
    m = [m for m in ms if "Más de 1.5" in m["type"]][0]
    assert m["status"] == "done" and m["result"] == "win" and m["decided_live"] and m["clock"] == "87'"
