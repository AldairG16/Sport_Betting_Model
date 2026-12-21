"""
Resultados con el total arriba y los colores de ligas y picks (v2.30.0, 20-dic-26).

El dueño: "necesito que el total de resultados esté al inicio pero tenga el filtro de moverlos por día" (se abre en
Todo) y "márcame en verde las letras de las ligas en los partidos, si es la liga Grecia que va muy bien, y también
con los picks: si es un pick que gana bastante ponlo en verde, si es más o menos amarillo" y "en rojo las ligas que
están en rojo en la gráfica".
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
JS = (ROOT / "dashboard" / "ui_es5.js").read_text(encoding="utf-8")


def _fn(name):
    m = re.search(r"^function " + name + r"\(.*\}[ \t]*\n", JS, re.M) or \
        re.search(r"^function " + name + r"\(.*?^}\n", JS, re.S | re.M)
    assert m, name
    return m.group(0)


def _node(code, fns):
    if not shutil.which("node"):
        pytest.skip("sin node")
    head = "var DY_GOOD = 0.10;\n"
    out = subprocess.run(["node", "-e", head + "".join(_fn(f) for f in fns) + "\n" + code],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _day(date, n=1, pending=0):
    return {"date": date, "n": n, "pending": pending, "items": []}


def test_las_flechas_van_por_los_dias_con_algo_y_despues_del_mas_nuevo_al_total():
    days = [_day("2026-12-06"), _day("2026-12-07", n=0), _day("2026-12-08"), _day("2026-12-20", n=0, pending=2)]
    r = _node("var d = " + json.dumps(days) + ";\n"
              "console.log(JSON.stringify([dyWith(d), dyNext(d, 'all', -1), dyNext(d, '2026-12-20', -1),"
              " dyNext(d, '2026-12-08', -1), dyNext(d, '2026-12-06', -1), dyNext(d, '2026-12-06', 1),"
              " dyNext(d, '2026-12-20', 1), dyNext(d, 'all', 1), dyNext(d, '2026-12-07', 1), dyNext(d, '2026-12-07', -1)]));",
              ["dyWith", "dyNext"])
    assert r[0] == ["2026-12-20", "2026-12-08", "2026-12-06"]        # sin el día vacío, del más nuevo
    assert r[1] == "2026-12-20"          # del total, ‹ va al día más nuevo
    assert r[2] == "2026-12-08" and r[3] == "2026-12-06"
    assert r[4] is None                  # no hay más viejo
    assert r[5] == "2026-12-08"
    assert r[6] == "all"                 # después del más nuevo, el total
    assert r[7] is None                  # del total no hay más nuevo
    assert r[8] == "2026-12-08" and r[9] == "2026-12-06"             # un día sin nada (del calendario) también se mueve


def test_verde_si_deja_10_o_mas_de_cada_100_amarillo_de_0_a_10_y_la_liga_que_pierde_en_rojo_como_su_barra():
    res = {"groups": {"rule": {
        "by_league": [
            {"name": "Super League (Grecia)", "won": 12, "lost": 1, "units": 5.84, "few": False},
            {"name": "Serie A", "won": 25, "lost": 13, "units": 2.26, "few": False},          # +6 → amarillo
            {"name": "Ligue 1", "won": 10, "lost": 7, "units": -0.8, "few": False},           # barra roja → rojo
            {"name": "Brasileirão", "won": 7, "lost": 5, "units": 0.0, "few": False},         # ni gana ni pierde → amarillo
            {"name": "EFL Championship", "won": 9, "lost": 17, "units": -10.3, "few": False},
            {"name": "MLS", "won": 3, "lost": 0, "units": 1.0, "few": True},                  # pocos → verde tenue
        ],
        "by_type": [{"name": "Gana el visitante", "won": 30, "lost": 11, "units": 11.08, "few": False},
                    {"name": "Gana el local", "won": 69, "lost": 38, "units": -4.94, "few": False}]}}}
    r = _node("var res = " + json.dumps(res) + ", out = {};\n"
              "['Super League (Grecia)', 'Serie A', 'Ligue 1', 'Brasileirão', 'EFL Championship', 'MLS', 'No existe'].forEach(function(n){"
              " var g = dyGrade(res, 'rule', 'league', n); out[n] = g ? g.cls : null; });\n"
              "out.tipo = dyGrade(res, 'rule', 'type', 'Gana el visitante');\n"
              "out.tipoPierde = dyGrade(res, 'rule', 'type', 'Gana el local').cls;\n"
              "out.pocos = dyGrade(res, 'rule', 'league', 'MLS').few;\n"
              "out.otroGrupo = dyGrade(res, 'logic', 'league', 'Serie A');\n"
              "console.log(JSON.stringify(out));", ["dyGrade", "gradeRec"])
    assert r["Super League (Grecia)"] == "g-good"
    assert r["Serie A"] == "g-mid" and r["Brasileirão"] == "g-mid"
    assert r["Ligue 1"] == "g-bad" and r["EFL Championship"] == "g-bad"     # rojas en la gráfica por liga
    assert r["MLS"] == "g-good" and r["pocos"] is True                       # tenue, como su barra
    assert r["No existe"] is None and r["otroGrupo"] is None
    assert r["tipoPierde"] == ""                                              # el pick que pierde va sin color
    assert r["tipo"]["cls"] == "g-good" and r["tipo"]["per"] == 27 and r["tipo"]["won"] == 30


def test_la_pagina_abre_en_el_total_con_la_lista_arriba_y_la_tendencia_debajo():
    import dashboard.app as A
    pane = A.PAGE.split('id="tab-resultados"', 1)[1].split('id="tab-partidos"', 1)[0]
    order = [pane.index(x) for x in ('id="dchips"', 'id="dtitle"', 'id="dkpis"', 'id="dlegend"', 'id="ditems"',
                                     'id="dmore"', 'id="dtrend"', 'id="xsbody"', 'id="dranges"')]
    assert order == sorted(order)
    assert "if (!_dyDay) _dyDay = 'all';" in JS                     # se abre en Todo
    assert "dyMark('league', it.league)" in JS and "dyMark('type', it.type)" in JS
    # los colores llegan aunque «Ganadas y perdidas» se lea después que «Por día»
    assert "_res = d; renderResults(); if (_dy) renderDays();" in JS
    for c in (".g-good", ".g-mid", ".g-bad", ".g-few"):
        assert c in A.PAGE, c


# ─── v2.31.0: los colores de las ligas en Próximos ──────────────────────────────

def test_el_encabezado_trae_los_tiros_de_cada_liga_con_su_nombre_y_sin_otra_lectura(monkeypatch):
    """El dueño (20-dic): "ponle también los colores a las ligas en Próximos". Los 🎯 cobrados de cada liga salen de
    la misma consulta del encabezado (una sola lectura) con el nombre que se ve en la página."""
    import pandas as pd
    import dashboard.app as A
    from src.models import telegram_reports as TR
    assert "league" in TR.SINCE_SQL.split("FROM")[0]
    seen = []
    rows = ([("soccer_greece_super_league", "win", 0.45)] * 12 + [("soccer_greece_super_league", "loss", -1.0)] +
            [("soccer_efl_champ", "win", 0.3)] * 2 + [("soccer_efl_champ", "loss", -1.0)] * 3 +
            [("soccer_usa_mls", "win", 0.2)] * 2 + [(None, "win", 0.1)])

    def fake_q(sql, params=None, optional=False):
        seen.append(sql)
        return pd.DataFrame([{"market": "home_win", "reason": None, "result": r, "profit": p, "league": lg}
                             for lg, r, p in rows])
    monkeypatch.setattr(A, "_q", fake_q)
    d = A.app.test_client().get("/api/board/header").get_json()
    assert seen == [TR.SINCE_SQL, A._HEADER_TYPES_SQL]
    lg = d["leagues"]
    assert set(lg) == {"Super League (Grecia)", "EFL Championship", "MLS"}
    assert lg["Super League (Grecia)"] == {"won": 12, "lost": 1, "push": 0, "units": 4.4, "few": False}
    assert lg["EFL Championship"]["units"] == -2.4 and lg["EFL Championship"]["few"] is False
    assert lg["MLS"]["few"] is True                                  # 2 partidos: tenue
    assert d["n"] == 21                                             # el total no cambia


def test_proximos_pinta_la_liga_con_los_numeros_del_encabezado():
    hdr = {"leagues": {"Super League (Grecia)": {"won": 12, "lost": 1, "push": 0, "units": 4.4, "few": False},
                       "Serie A": {"won": 25, "lost": 13, "push": 0, "units": 2.26, "few": False},
                       "EFL Championship": {"won": 2, "lost": 3, "push": 0, "units": -2.4, "few": False},
                       "MLS": {"won": 2, "lost": 0, "push": 0, "units": 0.4, "few": True}}}
    r = _node("var _hdr = " + json.dumps(hdr) + ";\n"
              "function esc(s){ return String(s); }\n"
              "function signed(n){ return (n > 0 ? '+' : '') + n; }\n"
              "console.log(JSON.stringify(['Super League (Grecia)', 'Serie A', 'EFL Championship', 'MLS', 'K League 1']"
              ".map(upLeague)));", ["gradeRec", "upLeague"])
    assert 'class="small g-good"' in r[0] and "12 ganados y 1 perdidos" in r[0] and "deja +34 de cada 100" in r[0]
    assert 'class="small g-mid"' in r[1]
    assert 'class="small g-bad"' in r[2]
    assert 'class="small g-good g-few"' in r[3] and "pocos partidos" in r[3]
    assert r[4] == '<span class="small muted">K League 1</span>'     # sin 🎯 cobrados: como antes
    assert "upLeague(m.league)" in JS and "if (_up.length) renderUp();" in JS
    import dashboard.app as A
    pane = A.PAGE.split('id="tab-proximos"', 1)[1].split('id="tab-parlay"', 1)[0]
    assert 'id="ulgnote"' in pane and "como en la gráfica por liga de Resultados" in pane


# ─── v2.32.0: los colores de los picks en Próximos ──────────────────────────────

def test_los_tipos_de_pick_vienen_sumados_por_neon_los_del_objetivo_y_todos():
    """El dueño (21-dic): "sí, pon también el color en los picks de Próximos". Una consulta ya sumada (unas 40 filas):
    el 🎯 con los 🎯 de su tipo; "all" junta 🎯 y sin 🎯, como «Todos los picks»."""
    import pandas as pd
    import dashboard.app as A
    sql = A._HEADER_TYPES_SQL
    assert "GROUP BY label" in sql and "punished IS NOT TRUE" in sql and "SUM(profit)" in sql
    assert "NOT LIKE 'Poca historia%'" in sql          # como Resultados: los de poca historia no cuentan
    df = pd.DataFrame([
        {"label": "Gana el visitante", "rule": True, "won": 30, "lost": 11, "n": 41, "units": 11.08},
        {"label": "Gana el visitante", "rule": False, "won": 28, "lost": 43, "n": 71, "units": -5.73},
        {"label": "Más de 4.5 tarjetas", "rule": False, "won": 3, "lost": 0, "n": 3, "units": float("nan")},
        {"label": None, "rule": False, "won": 1, "lost": 0, "n": 1, "units": 0.2},
    ])
    t = A.header_types(df)
    assert t["rule"] == {"Gana el visitante": {"won": 30, "lost": 11, "push": 0, "units": 11.08, "few": False}}
    assert t["all"]["Gana el visitante"] == {"won": 58, "lost": 54, "push": 0, "units": 5.35, "few": False}
    assert t["all"]["Más de 4.5 tarjetas"] == {"won": 3, "lost": 0, "push": 0, "units": 0.0, "few": True}
    assert set(t["all"]) == {"Gana el visitante", "Más de 4.5 tarjetas"}       # sin label no cuenta
    assert A.header_types(pd.DataFrame()) == {"rule": {}, "all": {}}       # si la consulta falla: sin colores


def test_proximos_pinta_el_pick_con_los_de_su_tipo():
    hdr = {"types": {"rule": {"Gana el visitante": {"won": 30, "lost": 11, "push": 0, "units": 11.08, "few": False},
                              "Gana el local": {"won": 69, "lost": 38, "push": 0, "units": -4.94, "few": False}},
                     "all": {"Gana el visitante": {"won": 58, "lost": 54, "push": 0, "units": 5.35, "few": False},
                             "Menos de 3.5 goles": {"won": 107, "lost": 50, "push": 0, "units": 13.6, "few": False}}}}
    r = _node("var _hdr = " + json.dumps(hdr) + ";\n"
              "function esc(s){ return String(s); }\n"
              "function signed(n){ return (n > 0 ? '+' : '') + n; }\n"
              "console.log(JSON.stringify([upPick('Gana el visitante', true), upPick('Gana el visitante', false),"
              " upPick('Menos de 3.5 goles', false), upPick('Gana el local', true), upPick('Empate', false)]));",
              ["gradeRec", "upPick"])
    assert r[0].startswith('<span class="g-good"') and "con los 🎯" in r[0] and "deja +27" in r[0]
    assert r[1].startswith('<span class="g-mid"') and "con todos los picks" in r[1]
    assert r[2].startswith('<span class="g-mid"')                   # +8.7 de cada 100
    assert r[3] == "Gana el local"                                  # pierde: sin color (solo las ligas van en rojo)
    assert r[4] == "Empate"                                         # sin datos: como antes
    assert "upPick(pk.label, pk.rule)" in JS
