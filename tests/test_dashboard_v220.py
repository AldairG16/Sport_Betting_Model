"""
v2.20.0 (30-nov-26). El dueño: "veo que los cálculos son con 50 pesos, pero dentro del
dashboard hazme diferentes resultados de cómo iríamos si le hubiéramos metido 100, 250,
500 y mil pesos, tenemos demasiadas pestañas, busca unirlas, compara cuáles se pueden
unir y hazlo".

- Cuánto se apuesta a cada uno: 50, 100, 250, 500 o 1,000, en el encabezado; toda la
  página cambia con él, y Resultados tiene la tabla "¿Y si hubiéramos apostado más?".
- 8 pestañas → 4: Resultados (Por día + Ganadas y perdidas + Por liga + Gráficas) y
  Partidos (Anteriores + Equipos), además de Próximos y Parlay.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from dashboard import board as B

JS = (Path(B.__file__).parent / "ui_es5.js").read_text(encoding="utf-8")


def _one(name):
    m = re.search(r"^function " + name + r"\(.*?^}\n", JS, re.S | re.M) or re.search(r"^function " + name + r"\(.*$", JS, re.M)
    assert m, name
    return m.group(0)


def _node(stake: str, body: str):
    if not shutil.which("node"):
        pytest.skip("sin node")
    line = lambda pat: re.search(pat, JS, re.M).group(0)                       # noqa: E731
    code = ("function _storeGet(k, d){ return k === 'stake' ? '" + stake + "' : d; }\n" +
            line(r"^var STAKES = .*$") + "\n" + line(r"^var STAKE = .*$") + "\n" + line(r"^if \(STAKES.indexOf\(STAKE\).*$") +
            "\n" + _one("signed") + "\n" + _one("stakeTxt") + "\n" + _one("money") + "\n" + _one("maxDrop") + "\n" + body)
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_same_numbers_at_another_stake():
    got = _node("250", "console.log(JSON.stringify([STAKE, money(0.64), money(-1), money(9.68), stakeTxt(1000), money(-0.001)]))")
    assert got == [250, "+160", "-250", "+2,420", "1,000", "0"]
    assert _node("77", "console.log(JSON.stringify([STAKE]))") == [50]                  # otro número: 50


def test_the_worst_drop_from_the_highest_point():
    days = "[{cum: 0.5}, {cum: -1}, {cum: 0.2}, {cum: -2}, {cum: 1}, {cum: 0.4}]"
    assert _node("50", f"console.log(JSON.stringify([maxDrop({days}), maxDrop([]), maxDrop([{{cum: 1}}, {{cum: 2}}])]))") == [2.5, 0, 0]


@pytest.fixture
def page(monkeypatch):
    import dashboard.app as A
    return A.app.test_client().get("/").get_data(as_text=True)


def test_four_tabs_and_the_old_ones_lead_to_the_new(page):
    tabs = re.findall(r'data-tab="([a-z]+)"', page)
    # v2.23.0 (8-dic-26): el dueño pidió una pestaña nueva, «Por lógica», junto al Parlay; v2.27.0 (10-dic-26),
    # «Castigados», al final: los tipos de pick que pierden más de lo que ganan, aparte
    assert tabs == ["proximos", "parlay", "logica", "resultados", "partidos", "castigados"]
    for old in ("dias", "ligas", "graficas", "anteriores", "equipos"):
        assert f'id="tab-{old}"' not in page
    assert "TAB_ALIAS = { dias: 'resultados', ligas: 'resultados', graficas: 'resultados', anteriores: 'partidos', equipos: 'partidos' }" in JS
    assert "name = tabName(name);" in JS and "tabName(_storeGet('tab2', 'proximos'))" in JS


def test_results_has_days_leagues_types_and_more_charts_with_one_selector(page):
    res = page[page.index('id="tab-resultados"'):page.index('id="tab-partidos"')]
    for el_id in ("rsel", "dtrend", "xshead", "xsbody", "xsnote", "dchips", "dkpis", "ditems", "cdays", "cweeks", "dlist",
                  "lperiods", "lkpis", "lbody", "cleagues", "rkpis", "rtypes", "rbest", "rworst", "rmore", "cpicks", "cacc", "cprops"):
        assert f'id="{el_id}"' in res, el_id
    for gone in ('id="dgroups"', 'id="rgroups"', 'id="lgroups"', 'id="cdaily"', 'id="rleagues"', 'id="cfam"'):
        assert gone not in page                                     # lo repetido se quitó
    # v2.24.0 (9-dic-26): y los picks por lógica, con las mismas gráficas
    assert re.findall(r'id="rsel".*?</div>', res, re.S)[0].count("data-g=") == 4


def test_matches_and_teams_together(page):
    pm = page[page.index('id="tab-partidos"'):]
    for el_id in ("pkpis", "pleague", "pteam", "ponly", "teamlist", "teamview", "pastbody", "pmore"):
        assert f'id="{el_id}"' in pm, el_id
    assert 'id="tleague"' not in page and 'id="tsearch"' not in page
    assert "q.length < 3" in JS and "closeTeam()" in JS


def test_the_stake_selector_in_the_header(page):
    header = page[page.index("<header>"):page.index("</header>")]
    assert re.findall(r'data-s="(\d+)"', header) == ["50", "100", "250", "500", "1000"]
    assert page.count('class="stk"') >= 5                          # los títulos dicen el monto elegido
    for fn in ("renderHeader()", "renderPastKpis()", "renderDays()", "renderResults()", "renderLeagues()",
               "renderParlay()", "renderOther()", "renderCharts()"):
        assert fn in JS[JS.index("function setStake"):JS.index("function setStake") + 900], fn
    assert "apostando 50" not in re.sub(r"//.*", "", JS).replace("lo dice apostando 50", "")


def test_days_and_results_count_the_same_targets():
    """El 30-nov "Por día" decía +28 desde el 22 oct y el encabezado +121: 3 picks de la Liga MX de la noche
    del 21 (México) ya son del modelo corregido (22-oct en UTC). Ahora cuentan igual."""
    row = {"date": "2026-10-21", "league": "Liga MX", "home": "Toluca", "away": "Tijuana", "score": [2, 0], "live": None,
           "started": False, "bets": [],
           "pick": {"label": "Gana el local", "family": "Ganador", "result": "win", "profit": 0.7568, "rule": True,
                    "old_model": False, "low": False, "provisional": False, "decided_live": False}}
    later = {**row, "date": "2026-11-01", "home": "A", "away": "B", "pick": {**row["pick"], "result": "loss", "profit": -1.0}}
    now = pd.Timestamp("2026-11-30 18:00", tz="UTC")
    d = B.days_board([row, later], [], now=now)["groups"]["rule"]["total"]
    r = B.results_board([row, later])["groups"]["rule"]["total"]
    assert (d["n"], d["won"], d["units"]) == (r["n"], r["won"], r["units"]) == (2, 1, -0.2432)
