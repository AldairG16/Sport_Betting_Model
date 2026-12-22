# 07 · El modelo

## Resumen

Para cada partido, el modelo calcula los goles esperados de cada equipo y, de ahí, la probabilidad de cada
mercado: ganador (1X2), más/menos de goles (1.5, 2.5, 3.5), ambos anotan, handicap asiático, empate no
apuesta, doble oportunidad, córners y tarjetas. Lo corre `src/pipeline/prediction_pipeline.py`
(`run_prediction_pipeline`) en el morning y en el avance de mañana del evening.

**Las piezas** (`src/models`, `src/features`):

| Pieza | Qué aporta |
|---|---|
| **Dixon-Coles** (`dixon_coles_model.py`, ajuste semanal en `dc_mle_fitter.py`) | Ataque y defensa de cada equipo, ventaja de local y la corrección de marcadores bajos (rho), ajustados por máxima verosimilitud con 3 años de `matches` y una memoria de ~1 año (22-dic-26, abajo). El 22-dic-26: 859 equipos, ventaja de local 0.22, rho -0.040 |
| **Ensemble** (`ensemble_model.py`) | El ganador es 60% Dixon-Coles y 40% Elo (`elo_rating.py`). Los goles esperados son 90% Dixon-Coles y 10% forma (`team_form.py`) con xG (`xg_proxy.py`, `soccerdata_feed.py`), y se acercan a los goles de la liga (22-dic-26, abajo). Sin Dixon-Coles confiable el pick queda "informativo" (`MIN_DC_WEIGHT`). Entre ellos ya no entra (v2.22.0, abajo) |
| **Ajustes de contexto** | Fuerza de liga (ClubElo) para partidos entre ligas, motivación de fin de temporada, congestión de partidos, clima |
| **Córners y tarjetas** (`props_fair.py`) | Modelo calibrado aparte: promedio de la liga en el año y los últimos 20 partidos de cada equipo |
| **Alineaciones** (`espn_lineups.py`, `lineup_alerts.py`) | Titulares habituales (70%+ de los últimos 15 partidos) y goleador; con 4+ fuera no hay 🎯 y se rehace el pick |
| **Comparación con el mercado** (`market_odds.py`, `pinnacle.py`, `sharp_reference.py`) | Quita el margen de las casas y compara con Pinnacle, la referencia |
| **Calibración** | Por liga y por mercado (`config/calibration_factors.json`, `market_calibration.py`) y el sesgo aprendido por lado y región ([09](09-aprendizaje.md)) |

**Lo que se sabe del modelo (auditoría del 5-nov-26):** es más plano que Pinnacle y no le gana prediciendo
(log loss 1X2 0.956 contra 0.946; en goles no aporta). Por eso el peso que el sistema le da frente a Pinnacle
es bajo (~0.07-0.15) y el 🎯 depende de Pinnacle y del precio, no de la opinión del modelo. Ideas ya
probadas que **no** funcionan: "estirar" el modelo, apostar antes de que la línea se mueva, el sesgo en
más/menos, córners y tarjetas contra el mercado.

**Memoria de un año, goles de la liga y Champions (22-dic-2026).** El dueño pidió el punto flaco del programa y
aprobó corregir los errores del modelo ("Vamos por la 2"). Se midió en 102,574 partidos de 2015-26, ajustando cada
semana solo con lo anterior, contra las casas ("distancia" = cuánto más se equivoca el modelo que las casas):

| | Ganador | Más/menos de 2.5 |
|---|---|---|
| Como estaba | +0.0275 | +0.0237 |
| Memoria de ~1 año (`DECAY_PER_DAY` 0.006 → 0.002) | +0.0241 | +0.0151 |
| + Dixon-Coles al 90% con 30 partidos o más (antes 75%) | +0.0216 | +0.0131 |
| + ganador con 60% Dixon-Coles y 40% Elo, sin la forma cruda | **+0.0197** | +0.0131 |

- **La causa era el olvido.** Con 0.006 un partido de hace un año pesaba 11%: la fuerza de cada equipo salía de
  unos pocos partidos. Mejora en las 26 ligas, en 2015-20 y en 2021-26, y también con recién ascendidos.
- **Goles cerca de los de la liga** (`goal_level_factor`). El total esperado se movía de más. Ahora se acerca al
  promedio de la liga en los últimos 240 días (`load_league_goals`, 40 partidos o más), con el mismo reparto entre
  los dos. Los dos números se aprendieron en 2015-20; en 2021-26 la distancia en goles bajó de 0.0242 a 0.0092
  (−62%) y la del ganador de 0.0270 a 0.0200 (−26%). No se usa en copas entre ligas ni en sede neutral. Donde se
  usa, la tasa fija de más de 2.5 (`OVER25_SHRINK`) ya no entra: era la misma corrección con números viejos.
- **Champions** (`clubelo.GAMMA` 0.2 → 0.5). En 1,234 partidos de copas de 2012-26, el error del ganador entre
  ligas muy distintas baja 0.029.
- **En los partidos reales desde octubre (1,273)** la diferencia todavía no se distingue de la suerte: ganador 0.984
  → 0.983 (Pinnacle 0.964) y goles 0.673 → 0.674. Lo que sí se ve es que se separa menos de Pinnacle: 7.3 → 6.4
  puntos en promedio, y los partidos a 20 puntos o más bajan de 39 a 23.
- **Lo que no cambia:** el 🎯 y los parlays (solo miran a Pinnacle y el momio). El modelo sigue sin ganarle a
  Pinnacle, y a los muy favoritos (70-80 de cada 100) todavía les da unos puntos de menos: es información que no
  tiene, no una cuenta mal hecha. "Estirarlo" lo empeora.
- **Lo que se probó y no aporta:** otra regularización, una ventaja de local fija y meter el xG dentro del ajuste.
  El ajuste por suerte en la tabla (`table_lies`) está 2.5 veces grande, pero no toca ningún pick visible (solo las
  apuestas sombra), y su escala ya la baja `shade_learner`: se dejó.
- **La transición.** `dc_params` guarda con qué memoria se ajustó (`decay`). Si no es la del código, el morning o el
  evening lo rehace antes del análisis (`refit_if_outdated`, 3 s). El sesgo por lado aprende solo de partidos desde
  `SIDE_BIAS_SINCE` ([09](09-aprendizaje.md)).

**Entre ellos salió del modelo (7-dic-2026, v2.22.0).** Hasta entonces, el 15% de los goles esperados venía de
los últimos 8 partidos entre los dos (`h2h_stats.py`). El dueño pidió analizar los duelos a fondo y se midió en
133 mil partidos de 2012-26 (cuántos ganó cada uno, en qué cancha, goles, ambos anotan, quién anota, en qué
competición, la temporada en curso; 992 combinaciones): ninguna le ganó a los momios y esa mezcla empeoraba el
1X2 en las dos épocas (+0.33% de pérdida logarítmica; goles +0.10%). El dueño aprobó quitarla ("el 1, 2 y 3").
En los 30 partidos de las 72 h siguientes cambiaba 2 picks para seguir y ningún 🎯; las probabilidades se movían
0.1 a 0.2 puntos en promedio (1.9 el que más). Lo de entre ellos queda como información (dashboard y Telegram,
`src/features/pair_history.py`) y se vigila cada semana (`h2h_watch.py`, [09](09-aprendizaje.md)).
`h2h_stats.py` sigue para el analista de antes del partido y `retro_validate.py`.

**Estilo de juego y árbitro: medidos, todavía fuera del modelo (9-dic-2026, v2.25.0).** El dueño, tras el Arsenal
2-4 Real Madrid (el programa y la lógica dijeron «menos de 3.5 goles»): "el arsenal es un equipo que presiona muy
arriba y el madrid con mourinho juega al contragolpe ... hay equipos que juegan a posesión, contragolpe,
defensivos, pases largos". Eligió medir primero (1a), ver el estilo en el dashboard (2a), usarlo en el programa
y en «Por lógica» si sirve (3c) y medir al árbitro (4a). Datos: el resumen de ESPN de 22,319 partidos de
jul-2023 a dic-2026 (posesión, pases, balones largos, centros, entradas, intercepciones, despejes, faltas;
`src/features/espn_style.py`), el estilo de cada equipo con sus 10 partidos anteriores comparado con su liga, y
el momio de cierre (Pinnacle sin margen; desde ene-2026 el promedio de casas). Se aprendió con jul-2023 a
jun-2025 y se confirmó con jul-2025 a hoy.
- **Goles: el choque de estilos ya está en los momios.** Presión contra contragolpe (la idea del dueño, 1,367
  partidos): más de 2.5 salió 53.8 y 55.3 de cada 100 contra 52.6 y 52.5 que esperaban las casas, dentro del
  ruido; apostarlo dejaba −3.1% y 0.0%. Goles de más contra los que esperaban: +0.01 y +0.07 (todos los
  partidos tienen +0.11 y +0.15 contra la λ implícita). Posesión contra posesión, contragolpe contra
  contragolpe, presión contra presión, balón largo contra presión y por bandas contra el que se defiende atrás:
  ninguno repite en las dos épocas. Un modelo con todo el estilo y sus cruces pierde contra el mercado en más de
  2.5 (pérdida logarítmica 0.6743 contra 0.6711), ganador local y visita.
- **Ganador: una pista, no una prueba.** Con un equipo de contragolpe en la cancha, el local gana menos de lo
  que esperan las casas en las dos épocas: local que presiona contra visita de contragolpe −3.9 de cada 100
  (676 partidos, z −2.2); local de contragolpe contra visita de posesión −4.5 (734, z −2.9). Se probaron 13
  choques × 3 resultados: con tantas ideas, una z de −2.9 no alcanza para tocar el 🎯.
- **Córners y tarjetas: en tarjetas sí, en córners no** (corregido el 10-dic-26). La primera prueba (9-dic) daba
  mejora en los dos (pérdida logarítmica −2.7876 → −2.7716 en córners y −2.1582 → −2.1504 en tarjetas), pero
  comparaba a cada equipo con su liga en **toda** la historia, que mete lo que pasó después. Rehecha limpia
  (`estilo1209/s7_clean.py`: el estilo contra la liga en los 365 días anteriores, la base con el promedio de
  la liga del año anterior y los últimos 20 de cada equipo, como `props_fair`; aprende en una época y se prueba
  en la otra, y al revés), en 18 mil partidos: **tarjetas** mejora en las dos direcciones (−2.1661 → −2.1580 y
  −2.1643 → −2.1604; más de 4.5: Brier 0.2290 → 0.2283): las faltas de los dos y la posesión del visitante
  (el que tiene la pelota de visita provoca faltas del local). **Córners** empeora en una época (−2.7592 →
  −2.7753) y mejora en la otra: no se usa. **No se pudo comparar con las casas**: no hay momios de córners ni
  de tarjetas en la historia.
- **Árbitro: cambia las tarjetas, no los goles.** football-data trae el árbitro solo de Inglaterra (Premier a
  quinta) y Escocia, y solo después del partido: 42,392 partidos de 2012-13 a hoy. Con sus partidos anteriores
  (lo que sacó contra lo que se esperaba por la liga y los dos equipos), en la época nunca vista (2022-23 a hoy,
  14,736 partidos): los más estrictos sacan 4.33 tarjetas contra 3.74 esperadas y los más suaves 3.55 contra
  3.71; más de 4.5 tarjetas sale 44 de cada 100 con los estrictos y 29 con los suaves. Mejora el cálculo
  (Brier de más de 4.5: 0.2322 → 0.2295; Escocia 0.2313 → 0.2261). En goles no: más de 2.5 sale igual a lo
  que dice el mercado con cualquier árbitro. Para usarlo falta saber el árbitro **antes** del partido: ni ESPN
  ni TheSportsDB lo publican (vacío) y no hay fuente gratis conectada.
- Lo que sí quedó: la tarjeta «Cómo juegan» del dashboard ([10](10-dashboard.md)), solo información. El modelo,
  el 🎯 y los parlays no lo leen.
- **v2.26.0 (10-dic-26), el dueño eligió "1 a, 2 a, 3 b":** (1a) las tarjetas de «Por lógica» con el estilo,
  para medir si le ganan a las casas sin tocar el 🎯 (`logic_picks.CARDS_STYLE`, [08](08-picks-y-parlays.md));
  (2a) la pista del contragolpe vigilada cada semana (`style_watch.py`, [09](09-aprendizaje.md)); (3b) el
  árbitro se deja por ahora.

**Lo que el mercado no ve (10-dic-2026).** El dueño: "revisa cuáles son las cosas que el mercado no revisa, las
cosas donde pasan desapercibidas y causan gran diferencia". Con los números de ESPN (22 mil partidos) se probaron
22 ideas nuevas, declaradas antes de mirar, contra el momio de cierre en las dos épocas
(`estilo1209/s10_blind.py`, `s11_blind2.py`): dominio en tiros sin premio en el marcador (mala suerte) y al
revés, puntería y portero de suerte, partidos de muchos o pocos tiros, posesión estéril (mucha pelota, pocos
tiros), dos equipos que se meten atrás, el favorito que no domina en tiros, el no favorito que sí, y el favorito
de élite táctica (presiona y toca bien). **Ninguna repite en las dos épocas con dinero.** Lo más parecido: dos
equipos que se meten atrás → empate (+2.4 y +2.7 de cada 100; z 0.7 y 1.3, 176 y 475 partidos) y partidos de
pocos tiros → menos de 2.5 (+1.7 y +2.4; apostarlo deja +0.1% y +0.7%): pistas, no pruebas. El dueño ("puede
ser empate o pocos goles") pidió vigilar "los dos atrás" a empate y a menos de 2.5 (`style_watch.py`). El favorito local
de 60+ que no domina en tiros gana **más** de lo que dicen las casas (−3.9 y −3.2 en "no gana"), que es el sesgo
del favorito que ya usa el 🎯. Junto con las búsquedas anteriores (~180 ideas: noviembre y diciembre, ver
[09](09-aprendizaje.md)), lo que el mercado sí deja pasar es poco y ya está en uso o vigilado: el favorito claro
(70+) que las casas pagan como si ganara 3-4 de cada 100 menos (el 🎯), el pago anticipado y el bono de parlay de
PlayDoit, la sobre-reacción a una mala racha (real pero chica), el árbitro en tarjetas (sin fuente antes del
partido) y la pista del contragolpe (vigilada). Lo que más pesa en la ganancia no es una idea del partido sino
el precio de PlayDoit (~16 pesos por semana por cada 1%).

<!-- detalle movido de OPERACION.md -->

**El modelo estuvo roto del 28-sep al 21-oct-2026 en las 5 grandes ligas y la Champions.**
La demostración con los partidos del 21-oct destapó dos errores silenciosos.

- **xG de Understat.** `team_xg_real` guarda el total de la temporada, y `get_real_xg` lo
  devolvía como si fuera por partido: el Real Madrid tenía 23 xG "por partido". Se mezclaba
  al 40% en el ataque y la defensa, y los goles esperados chocaban con el tope (3.5 y 3.5).
  El 1X2 del modelo salía ~40/17/43 en todos esos partidos: Real Madrid–Leipzig 42/18/40
  contra 79/13/8 de Pinnacle. Ahora `get_real_xg` divide entre los partidos, y el pipeline
  descarta cualquier xG por partido fuera de 0-4 (`_credible_xg`).
- **Peso de Dixon-Coles.** Se elegía por la historia del equipo (25%, 40% o 55%), pero esa
  historia se contaba con la ventana de la forma, que tiene 8 partidos como máximo: pesaba
  25% siempre. La forma son goles crudos sin ajustar por la fuerza del rival ni de la liga.
  - Ahora cuenta los partidos de los últimos 3 años (`load_team_history_counts`): 30 o más
    → 75% (90% desde el 22-dic-26), 15 o más → 55%, si no 25%.
  - Prueba fuera de muestra con los ajustes semanales guardados (526 partidos, del 23-sep al
    20-oct), log-loss del 1X2: 1.066 con 25%, 1.014 con 55%, 0.996 con 75%. Mejoró en 21 de
    27 ligas.
  - En los 165 partidos con precio de Pinnacle, la distancia al mercado bajó de +0.167 a
    +0.080. Sigue peor que Pinnacle: el mercado manda.
- **Confianza ajustada.** `_stage_market_context` pisaba la confianza ya ajustada (Monte
  Carlo, acuerdo del ensemble, córners y tiros) con la cruda.
- **Historia corta.** Un equipo con menos de 5 partidos en la base (`MIN_FORM_MATCHES`) ya no
  se evalúa. En la Champions, Shakhtar y LASK tenían 2 porque sus ligas no se cargan, y el
  modelo daba 46/22/32 al Inter contra 77/14/9 de Pinnacle. Antes solo se saltaban los que
  tenían 0.

**Lo aprendido de la opinión del modelo empieza de nuevo.** El peso del ancla (`anchor_learner`)
y el sesgo por lado (`side_bias`) solo leen partidos desde `MODEL_SINCE` (2026-10-22). Con las
semanas del modelo roto, el sistema había aprendido que el modelo valía 1-7%. El resto del
aprendizaje sigue desde `LEARNING_SINCE`: no depende de la opinión del modelo.

---

### Momios históricos y buscador de ventajas (19-oct-2026)

Hasta esta fecha la base tenía 94k partidos con resultado y **ningún momio**. El modelo
nunca se había comparado con el mercado en años de datos, solo en las semanas de sombra.
Los mismos CSV de football-data que descarga el weekly traen el cierre de Pinnacle (desde
2012-13), el promedio y la mejor cuota entre casas, más/menos 2.5 y hándicap. Se tiraban.

**Tabla `historical_odds`** (`scripts/load_historical_odds.py`, paso "Momios históricos"):
- **Qué guarda:** una fila por partido con goles, tiros a puerta, córners y los momios.
  Aparte de `matches`: es la base de investigación y no toca nada de lo que ya funciona.
- **Qué precio guarda:** el de cierre cuando existe (`pin_closing`, `avg_closing`). Si no, el
  de apertura, o el promedio Betbrain en las temporadas viejas.
- **Ligas:**
  - las 12 de `SEASON_LEAGUES`;
  - las segundas divisiones que ofrece PlayDoit (League One y Two, 2. Bundesliga, Serie B,
    Segunda, Ligue 2);
  - los archivos `/new/` de México, EE. UU., Brasil, Argentina, Japón, Noruega, Suecia y
    China.
- **Qué descarga el weekly:** la temporada en curso y las que falten. Una descarga fallida se
  reintenta sola la semana siguiente.
- **Carga completa:** `python scripts/load_historical_odds.py --backfill`.
- **Si una fila ya existe:** se completan los momios que faltaban (`fill_null`) y nunca se
  pisa un dato existente.

**Buscador de ventajas** (`src/models/edge_finder.py`, paso "Buscador de ventajas", clave
`edge_finder`):
- **Qué prueba:** 46 ideas en palabras del dueño (racha, goles, descanso, recién
  ascendidos, suerte, resultado anterior, pelea por el descenso, sesgos del momio y, desde
  noviembre, el muy favorito con y sin suerte de gol y el grande de nombre según cómo viene)
  contra esos momios.
- **El precio de Pinnacle del historial llega hasta el 14-ene-2026** (visto el 13-nov-2026):
  football-data dejó de publicarlo y desde febrero vienen solo el promedio y el máximo de las
  casas. El historial sigue creciendo, pero las ideas que dependen de la probabilidad de Pinnacle
  ya no suman partidos, y el "2023 en adelante" es en realidad 2023 a enero de 2026. El reporte
  lo dice cuando el hueco pasa de 60 días (`reference_until`). Lo de 2026 en adelante se mide con
  los partidos que analiza el programa (`favourite_watch`, con el Pinnacle de The Odds API).
- **Desde el 14-nov-2026 la referencia, cuando falta Pinnacle, es el cierre de Betfair Exchange**
  (`bfe_home`, `bfe_draw`, `bfe_away`; football-data lo publica desde 2024-25, también en los
  archivos de México, Brasil, MLS…). Es gratis y recupera lo jugado en 2026. El dueño lo pidió
  como "juntar evidencia más rápido".
  - **Llevado a la escala de Pinnacle** (`bfe_map`): Betfair casi no tiene margen (0.65% contra
    3.4%) y pone al favorito un poco más arriba (+1.2 puntos en 70-80), así que "70%+" no sería
    el mismo corte. `logit(p Pinnacle) = −0.0229 + 0.9476 · logit(p Betfair)`; se reajusta cada
    semana con los partidos que traen los dos (mínimo 1,000) y, con menos, vale ese.
  - **Validado** (`audit/m33_bfe.py`, 10 ligas con pago anticipado, 4,730 partidos con los dos
    precios, 2024-26): correlación 0.9985; error medio tras el mapa 0.72 puntos; mismo lado del
    corte de 70 en 99.4% de los partidos; y el favorito de 70+ gana de más lo mismo con una
    referencia que con la otra (+4.7 contra +4.5 puntos).
  - **Lo que recupera:** en esas 10 ligas, 2,514 partidos sin Pinnacle (1,541 de 2025-26 y 973 de
    2026-27). En ellos el favorito de 70+ ganó 81.0 de cada 100 contra 77.1 que decía la
    referencia (+3.8, 321 partidos), pero al precio promedio dejó −0.6 ± 2.7: el sesgo sigue ahí
    y las casas pagan cada vez menos por él.
  - Con Pinnacle, siempre Pinnacle: Betfair solo entra donde falta. `ref` dice de dónde salió
    cada fila y el reporte del buscador lo cuenta. La primera vez se rellenaron 2024-25 y
    2025-26 (`load_historical_odds(refill=2)`, que nunca pisa un dato que ya existe).
- **Precio:** el promedio entre casas, porque PlayDoit paga casi igual. Medido el 19-oct en la
  Bundesliga: PlayDoit −2.2 pt contra el precio justo de Pinnacle, promedio −2.4.
- **Sin mirar el futuro:** cada rasgo usa solo partidos anteriores de la misma liga y
  temporada.
- **Veredicto:**
  - **pasa** si gana en 2012-18, en 2019-22 y en 2023 en adelante (≥ 50 apuestas en cada
    periodo), y la ganancia junta no puede ser suerte aun probando todas las ideas
    (Bonferroni);
  - **prometedora** si gana en los tres, pero todavía puede ser suerte.
- **Por qué tanto rigor:** "el recién ascendido de local pierde" ganaba +10% y +15% en
  2019-25 y perdió −11% en 2012-19.
- **Solo mide.** Una idea que pase va primero al laboratorio y después al dinero real.
- **Una idea que nació de mirar este mismo historial no puede "pasar" con él** (12-nov-2026,
  `FROM_THIS_HISTORY`): la prueba ya vio la respuesta. Llega a prometedora, el reporte dice "pasaría
  la prueba, pero la idea salió de mirar este mismo historial: falta verla en partidos nuevos", y la
  confirman o no los partidos nuevos (`favourite_watch`, `state["luck"]`).
  - El caso: al meter la suerte de gol del muy favorito (media de sus últimos 10 partidos de liga
    de goles de más contra tiros a puerta, `luck10`, la misma definición que `favourite_watch`),
    "visitante muy favorito (70%+, liga con pago anticipado) que no viene con suerte" dio +11.0%
    con z 4.1 (303 partidos; +13.3%, +12.7% y +4.8% en los tres periodos; positivo en 12 de 14
    temporadas y 8 de 9 ligas). Pasaba la regla.
  - Por qué no se le cree todavía: la idea y su corte (+0.33) salieron de explorar estos mismos
    datos el 11-nov, y los vecinos no la repiten: el local de 70%+ sin suerte deja +1.4%
    (descartada: −0.8% en 2019-22), el visitante de 60 a 70 +3.3% contra +1.6%, y en las ligas sin
    pago anticipado va al revés (−4.7% contra +3.8%). Un efecto real de ese tamaño no viviría en
    un solo rincón.
- **Telegram:** solo cuando cambia lo que pasa o lo prometedor.
- **Primera corrida (20-oct-2026):** 132,218 partidos de 26 ligas, 2012-2026. Ninguna de las
  32 ideas pasó y casi todas pierden lo que cobra la casa (−4% a −8%).
  - Lo menos malo: el local muy favorito (+0.4%), sin repetirse en los tres periodos.
  - Lo peor: el visitante con 15% o menos (−24%), por el sesgo favorito-longshot.
  - "Local en racha" gana 59% cuando la casa esperaba 58%: −4.8% a precio común.
  - Apostar temprano no cambia nada: la casa común arriba de Pinnacle en el mismo momento
    salió en 181 de 10,706 partidos y valía −4.8% contra el cierre.
- **Equipos goleables (26-oct-2026).** El dueño: "si un equipo es propenso a recibir muchos
  goles, que también pienses en un pick de goles". Cinco ideas nuevas con los goles a favor y en
  contra de los últimos 5 (`{h,a}_gf5` / `{h,a}_ga5`, la suma; 10 = 2 por partido). Sobre
  136,257 partidos, al precio promedio:
  - alguno recibe 2+ → más de 2.5: n=22,512, sale 50.8% y el mercado esperaba 52.3%: −7.5%
    (Pinnacle −5.7%), peor que apostar el más de 2.5 siempre (−5.3%);
  - local que recibe 2+: −8.1%; visitante que recibe 2+: −7.1%; visitante goleable contra local
    goleador: −8.3%; los dos reciben 2+: −8.5%.
  - Al revés (alguno recibe 2+ → menos de 2.5): sale 1.4 pt más de lo que espera el mercado, pero
    igual pierde −4.4% (Pinnacle −2.0%). **El mercado exagera los goles de una defensa que
    recibe mucho**, y no alcanza para ganarle al margen.
  - Quedan en el buscador semanal ("alguno_goleable" sale en el reporte de Telegram) y en el
    detalle de cada partido (el ángulo de goles, v2.4.7).
- **Ojo con las temporadas:** los códigos de mmz4281 se leen con `code_start` ('1920' →
  2019). El primer backfill guardó '1920' y '2021' como años y se corrigió en la tabla.

### Córners y tarjetas calibrados (`src/models/props_fair.py`, 20-oct-2026)

**El modelo de córners del pipeline exagera.** Medido sobre 25,046 partidos de 2022 en
adelante (18 ligas): cuando dice 15% de "más de 9.5", salen 42%; cuando dice 85%, salen 60%.
Acierta menos que usar solo el promedio de la liga (pérdida logarítmica 0.7119 contra
0.6898). Tiene tres fallas:
- usa un promedio europeo fijo (5 córners por equipo);
- le cree del todo a los últimos 20 partidos de cada equipo;
- supone Poisson.

En el pipeline casi no pesa, porque los córners van anclados al mercado con 2% de peso del
modelo. Se reemplaza fuera del pipeline, en `props_fair`:
- **base:** el promedio de local y de visitante de la liga en el último año;
- **equipos:** su desvío, encogido y creído solo en parte; ALPHA ajustado en 2012-21: 0.3
  en córners y 0.4 en tarjetas;
- **distribución:** binomial negativa en córners (k = 48) y Poisson en tarjetas.

Resultado en 2022+:
- **córners:** 0.6487 contra 0.6515 del promedio de liga;
- **tarjetas:** 0.6196 contra 0.6273;
- **partidos que se apartan 4 pt o más de su liga** (30% en córners, 50% en tarjetas):
  - córners: el modelo dice 56%, la liga diría 50%, salen 55.4%;
  - tarjetas: el modelo dice 59%, la liga 52%, salen 59.8%;
  - se repite igual en cada temporada.

**Que esté calibrado no prueba que le gane a una casa:** solo que sabe más que un precio
"de promedio de liga". Contra la mejor cuota europea (candidatas sombra, 20-oct):
- 95 apuestas, 55G/39P, +4.31u;
- acierto 59%, cuando la cuota daba 55% y el modelo 63%;
- todavía sin veredicto.

El laboratorio lo mide cada semana con resultados, porque no hay un cierre sin margen de
referencia (sección "Córners y tarjetas"). Mandarle al dueño el momio mínimo de córners y
tarjetas para PlayDoit espera a que salga ✅.

**Datos:**
- **Lectura:** una sola consulta (`load_history`) y todo en memoria. Antes, una consulta
  por equipo tardaba 7 min por 122 partidos.
- **Nombre del equipo:** se lee `home_team` (canónico, en minúsculas). `team_home_norm`
  quedó vacío en los partidos recientes de `matches`, y solo lo usan dos scripts viejos de
  limpieza.
- **Tarjetas:** `matches` solo las tiene completas desde 2025-26 (Premier: 616 de 4,250
  partidos desde 2015). Alcanza para los últimos 20 partidos de cada equipo. Para
  investigar el pasado se usan los CSV.

---

### Alineaciones: el momio final ya las cuenta (20-oct-2026)

Se probaron las alineaciones de ESPN (API pública, titulares, formación y goles por
jugador) en 4,389 partidos de 2024-26 de 7 ligas, contra el momio de cierre:
- **Al local le faltan 2+ titulares habituales** (70%+ de titularidades en la
  temporada): gana 42.5% y el cierre esperaba 45.5%. Apostar al visitante en esos casos da
  −2.4% a precio promedio: el margen se come los 3 pt.
- **Sin su goleador:** el cierre ya lo cuenta.

Lo único que podría quedar es el tiempo: los minutos entre que sale la alineación y una
casa como PlayDoit ajusta. No se puede medir con historia, solo en vivo.

**Alertas de alineación** (`src/features/espn_lineups.py` + `src/models/lineup_alerts.py`,
20-oct-2026):
- **Historial** (weekly, paso "Alineaciones (ESPN)"):
  - Guarda en la tabla `lineups` los titulares y los goles de los partidos terminados de los
    últimos 10 días, en las 24 ligas de `ESPN_LEAGUES`. La carga inicial cubrió 120 días.
  - Los nombres son los de `matches` (`system_names`: misma fecha ±1 día y parecido de
    nombres), para que el historial se encuentre con el nombre de `upcoming_matches`.
- **En vivo** (closing, cada 30 min; desde v2.5.0 en dos pasos: "Alineaciones publicadas"
  guarda el XI con `capture_upcoming`, luego se recalcula el pick y "Alertas de alineación"
  corre `run_lineup_alerts(capture=False)` con lo guardado):
  - Para los partidos que arrancan en 5-80 min, lee la alineación publicada.
  - **Titular habitual:** 70%+ de las titularidades en los últimos 15 partidos terminados,
    con al menos 6.
  - **Goleador:** el que más goles lleva en esos partidos, con 3 o más.
  - **Cuándo avisa:** si faltan 4+ titulares habituales, una rotación grande. Manda a
    Telegram el momio mínimo que debe pagar PlayDoit por el rival y por "empate o rival".
  - **Por qué 4:** contra el cierre, el rival gana más de lo esperado cuanto más faltan
    (2 fuera +0.8 pt, 3 +1.9, 4 +2.6, 5+ +8.2 con n=101). Con 2 saldría en la mitad de los
    partidos: es rotación normal. Con 4 sale en el 4%, unas 10 alertas en un fin de
    semana completo.
  - **Longshots:** "el rival gana" solo sale si Pinnacle le da 20% o más (con 15% o menos,
    el buscador de ventajas mide −24%); "empate o rival" sale siempre.
  - **Momio mínimo de 1.40** (`MIN_ALERT_ODDS`, 24-oct-2026), el mismo piso de los picks: un
    renglón por debajo no sale ("empate o AEK a −1579" no es una apuesta). Si no queda
    ninguno, no hay aviso.
  - **El goleador no avisa:** cuando falta, la casa exagera (el rival ganó 34.4% contra
    36.0% esperado). Solo se menciona en el mensaje.
  - **Cómo calcula el mínimo:** con el precio de Pinnacle de `upcoming_matches` y 2 pt de
    margen (`min_american`).
  - **Si no hay precio fresco:** con más de 12 h no sale alerta, y el mensaje dice la
    antigüedad del precio.
  - Una alerta por equipo, partido y mercado (`lineup_alerts`, `UNIQUE`). Una falla es
    ERROR.
  - **Un mensaje por partido (23-oct-2026, a pedido del dueño):** llegaban dos, uno por
    equipo, largos. Ahora es uno corto (`format_match`):
    - quién falta en cada equipo (⚽ = su goleador; "completo" si no falta nadie);
    - el momio mínimo del rival;
    - la revisión de Claude, una por partido;
    - el **pick del programa** (el del dashboard, `program_picks`) con cuándo sí apostarlo
      (`pick_line`):
      - si pasa la regla 🎯: "apuesta solo si PlayDoit paga X o más";
      - si no la pasa: "no lo apuestes" y el motivo;
      - si el pick es el equipo debilitado y Claude no descartó las bajas: no lo apuestes.
  - **Emparejamiento estricto con ESPN (23-oct-2026).** El de Kalshi sumaba el parecido de
    los dos nombres, y una palabra larga compartida contaba como nombre igual. Así, la
    alineación de Gimnasia Mendoza vs Platense se guardó también como la de Gimnasia LP vs
    Sarmiento, y llegaron avisos de 8 y 9 titulares fuera que no existían. En el historial
    había 9 partidos de Argentina de ago-sep con el equipo equivocado.
    - Ahora cada nombre tiene que parecerse por separado (`MIN_SIDE_SCORE` 0.75).
    - Las palabras que comparten clubes distintos no bastan (`GENERIC_WORDS`: central,
      independiente, gimnasia…).
    - Cada partido de ESPN va a un solo partido del sistema y viceversa (`assign_events`).
    - Medido con 2,129 partidos terminados de jun-oct: empareja igual que el viejo. Hicieron
      falta 15 alias de ESPN (Deportivo, Internazionale, Sporting CP, Heart of Midlothian…).
  - **Alineación ajena:** si el XI comparte menos de 5 jugadores con la plantilla de la
    historia del equipo (`KNOWN_MIN`), no es la suya: no hay aviso, solo un warning.
  - **Partido recién jugado sin resultado en `matches`:** se reintenta en la próxima corrida
    (`UNNAMED_RETRY_DAYS`), en vez de guardarlo con el nombre de ESPN.
  - **Limpieza del 23-oct** (`scripts/fix_lineup_identity.py --apply`; respaldo en
    `lineups_identity_backup` y `lineup_alerts_backup`):
    - 11 alineaciones ajenas a su equipo, re-descargadas con el emparejamiento nuevo;
    - los 7 avisos falsos de Gimnasia Mendoza–Platense y Gimnasia LP–Sarmiento;
    - 142 alineaciones de Chile guardadas como China (de cuando el código apuntaba a
      `chi.1`);
    - 144 filas con un nombre de ESPN que ahora tiene alias.
  - **Lo vigila la auditoría del sistema** (chequeo "Alineaciones de ESPN",
    `identity_problems`): un partido de ESPN guardado con más de dos equipos, o alineaciones
    que no comparten jugadores con su equipo.
- **Medición** (weekly, paso "Referencia Pinnacle", `resolve_alerts`):
  - **Precio de cierre:** la última foto de `odds_history` en los 150 min previos.
  - **Resultado:** de `matches`.
  - **Reporte:** el mensaje semanal suma "Alertas de alineación": cuánto valía el momio
    mínimo contra el cierre de Pinnacle y cómo terminaron.
  - Si en semanas el valor contra el cierre no es positivo, PlayDoit no tarda lo
    suficiente y las alertas no sirven.
- **Costo:** gratis. En el closing son 1-3 consultas a ESPN por liga con partidos en la
  ventana, más una por partido.

**Revisión con Claude** (`src/models/lineup_review.py`, 20-oct-2026). El dueño la aprobó con
tope de **$0.50 por semana**.
- **Qué hace:** antes de mandar cada alerta, Claude Haiku 5.5 (`claude-haiku-5-5`) busca
  noticias con hasta 2 búsquedas web (`web_search_20250305`; Haiku no tiene la versión con
  filtrado dinámico).
- **Qué responde:** en JSON, si las bajas son lesión o sanción (`CONFIRMA`), descanso
  planeado con suplentes de nivel (`DESCARTA`) o falta de información (`DUDA`).
- **Dónde queda:** el veredicto va en el mensaje ("Claude: confirma las bajas / no apuestes al
  rival", una revisión por partido desde el 23-oct) y en `lineup_alerts` (`analyst_*`).
- **Costo:** ~2-3 centavos por revisión, casi todo en búsquedas ($0.01 cada una).
- **Topes:**
  - el semanal (`LINEUP_REVIEW_WEEKLY_USD`) se cuenta en `lineup_alerts.analyst_cost` de los
    últimos 7 días;
  - el diario de la cuenta es `anthropic_budget.can_call`;
  - sin tope, sin clave o con error, la alerta sale igual, sin revisión. Una falla de Claude
    es ERROR.
- **Clave:** `closing.yml` recibe `ANTHROPIC_API_KEY` desde el 20-oct.
- **Medición:** el reporte semanal separa las alertas por veredicto (confirmó / sin info /
  descartó) y suma el gasto. Si las que Claude confirma no rinden más que las que descarta,
  la revisión no vale lo que cuesta y se apaga.

---

### Fuerza de liga (`src/features/clubelo.py`, 22-oct-2026)

El programa mide a cada equipo dentro de su liga. En Champions, Europa League y Conference
eso no alcanza: el 21-oct le dio a Viking 20% contra el Aston Villa (Pinnacle 10%) porque
mete 2.3 por partido en Noruega.

- **Datos.** `refresh_if_stale()` corre en el morning (paso "ClubElo (fuerza de liga)",
  antes de Predictions) y, si la última foto tiene más de 6 días, lee las páginas públicas
  de ClubElo de 53 países (tabla `club_elo`, una foto por fecha). Un país que falla se salta;
  ninguno → aviso (ver abajo). Una foto de más de 120 días no se usa (`MAX_AGE_DAYS`; el
  chequeo de datos `FEED_MAX_AGE_DAYS["club_elo"]` usa el mismo número).
  - La API de datos de ClubElo responde 502 desde el 22-oct-26 y la de partidos dice
    "Fixtures API deactivated": por eso las páginas.
  - **Desde el 29-oct-26 las páginas piden un reto anti-bots de Cloudflare** ("Just a
    moment…", 403, `Cf-Mitigated: challenge`). No se salta. Tres 403 seguidos
    (`BLOCK_PROBE`) dan a ClubElo por bloqueado y no se piden los otros 50 países.
  - Sin foto nueva sigue la última: la del 22-oct sirve hasta el 19-feb. Es WARNING mientras
    le queden más de 7 días (`WARN_DAYS_LEFT`) y ERROR a Telegram la última semana, con
    tiempo para buscar otra fuente. Antes `MAX_AGE_DAYS` era 10: desde el 1-nov los
    partidos de Champions se habrían quedado sin ajuste, y el morning mandaba un ERROR
    cada día.
  - Por qué 120 días sirven (2-nov-26; antes 45): la fuerza de una liga (Elo promedio de sus
    5 mejores clubes) se mueve unos pocos puntos al mes, y pesa con `GAMMA`. Un club
    grande cambia 50-100 puntos en un año (FootballDatabase, 1-nov-26); el promedio de 5,
    menos. En 4 meses son ~15 puntos, que con `GAMMA` = 0.5 pesan 7: los goles esperados cambian
    cerca del 1%. El 2-nov la API seguía en 502 y las páginas en 403; con 45 días la foto
    vencía el 6-dic y desde el 29-nov salía un ERROR diario sin nada que hacer.
- **Fuerza de la liga** = Elo promedio de sus 5 mejores clubes (`league_strengths`; con menos
  de 3 clubes en ClubElo la liga no tiene fuerza). Foto del 22-oct: Inglaterra 1965, España
  1912, Alemania 1891, Italia 1860, Francia 1830 … Noruega 1642, Ucrania 1583.
- **Ajuste** (`league_factor`, solo partidos entre ligas, `prediction_pipeline._stage_lambdas`):
  el reparto f que cuadra un partido promedio con la diferencia de fuerza de las dos ligas
  (sin ventaja local: la de cada equipo ya está en sus goles), elevado a `GAMMA` = 0.5 (0.2 hasta el 22-dic-26).
  Goles esperados λ local × f, λ visita / f; la forma del ensemble con el mismo reparto y su
  Elo con 0.5 de la diferencia de fuerza. Misma liga: f = 1.
- **Por qué la liga y amortiguado.** En los 5 partidos de copas con goles esperados del
  programa y Pinnacle, distancia del Dixon-Coles a Pinnacle: 5.2 pts sin ajuste; 5.6 con el
  Elo de cada club; 12.3 con la diferencia de ligas completa (se pasa); 1.6 con el 20%
  (media 5.7 → 2.9). En 24 partidos el Elo de ClubElo solo quedó a 6.3 pts de Pinnacle y el
  programa a 13.3.
- **Recalibrado el 22-dic-26** con 1,234 partidos de copas de 2012-26: 0.2 se quedaba corto (arriba,
  "Memoria de un año"). `model_vs_sharp.league_factor` guarda el factor de
  cada partido ajustado (NULL = sin ajuste), para volver a medirlo contra Pinnacle.
- **Nombres.** `match_team` empareja por palabras (sin "fc", "fk"…) y solo con un candidato
  único; lo que no alcanza va en `SLUG_ALIAS` ("inter milan" también tiene "milan"; "bod/glimt"
  perdió la ø). Equipo sin club o liga sin fuerza: el partido va sin ajuste y sin pick.

### Calibración por mercado

`apply_calibration(prob, market, league)` de `src/models/calibration_monitor.py` es el
**único** punto de entrada: corrección isotónica o escalar con suavizado bayesiano
(prior=30) y clamp adaptativo (0.75-1.30 con n≥30, 0.85-1.20 con n<30). El sub-dict
`by_league` se rellena para ligas con ≥25 bets en la ventana; se mira primero el nivel de
liga y se cae al global, con la cadena de fallback de grupos AH encima. **Alcance real:**
los mercados anclados no pasan por aquí (heredan la calibración del precio sin margen);
hoy solo la usan los mercados sin ancla. Con el holdout de 45 días y la cohorte del
14-sep, la ventana de ajuste está vacía hasta finales de octubre: se guardan factores
neutros.

Cuando un mercado cruza los umbrales de alerta (factor <0.82 o >1.20 con n≥10), el
cron semanal manda `check_calibration_alert()` a Telegram. Trata esas alertas como
señal para **subir `MIN_EDGE_BY_MARKET`** en ese mercado hasta que el sesgo se
estabilice, no necesariamente para reentrenar. Precedente: `ah_home_fav` y
`ah_away_fav` saltaron con factores ≈0.78 en mayo; se arregló subiendo MIN_EDGE y
corrigiendo un bug de lookup, sin reentrenar.

Otro fichero de parámetros calibrados que el código lee en runtime:
`config/ensemble_weights.json` (`src/models/ensemble_model.py`, que cae a pesos por
defecto **en silencio** si falta). `config/thresholds.json` y su optimizador semanal se
quitaron el 20-oct-26: nadie leía ese archivo, y en GitHub Actions se escribía en una
máquina que se borra al terminar.
