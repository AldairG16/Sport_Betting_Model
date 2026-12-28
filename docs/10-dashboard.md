# 10 · Dashboard

## Resumen

Un `.exe` que corre en la PC del dueño y se abre en el navegador: **http://127.0.0.1:5050**. Es
`dashboard/app.py` (Flask) con `dashboard/ui_es5.js`; lee la base (no escribe, salvo su consumo y el
respaldo). Versión en `VERSION` (2.33.1 en diciembre de 2026).

**Pestañas** (6 desde v2.27.0, 10-dic-26: se agregó Castigados; 5 desde v2.23.0, 8-dic-26: Por lógica; 4 desde v2.20.0, 30-nov-26; antes eran 8). El dueño: "tenemos demasiadas pestañas, busca unirlas,
compara cuáles se pueden unir y hazlo". Los nombres viejos (guardados en el navegador o en el enlace: `#dias`,
`#ligas`, `#graficas`, `#anteriores`, `#equipos`) llevan a la nueva (`TAB_ALIAS`).

| Pestaña | Qué muestra |
|---|---|
| Encabezado | Los 🎯 cobrados desde el 22-oct (cuántos se ganaron y lo que van dejando), **cuánto se apuesta a cada uno** (50, 100, 250, 500 o 1,000) y la hora de la última actualización |
| Próximos | Cada partido de los próximos 3 días (desde v2.31.0 con la liga en verde, amarillo o rojo según cómo van sus 🎯, y desde v2.32.0 también el pick) con su pick, el 🎯 o por qué no, de cada 100 (programa y Pinnacle), la alineación, la marca ⚠️ de las bajas que pesan (desde v2.17.0: le faltan los que meten un tercio de sus goles o le cambia la defensa) y el marcador en vivo |
| Parlay | Los parlays por jugar y los que siguen en juego (hasta que terminan, desde v2.34.0), los 🎯 que esperan compañía y los ya cobrados; abajo, "Con otros mercados · solo para medir": cada parlay comparado con su gemelo de otros mercados (desde v2.16.0) |
| Por lógica | Desde v2.23.0 (abajo): un pick por partido con los datos, la simulación y la lógica de un especialista, sin el mercado. **Desde v2.29.0, con el diseño de Próximos y Partidos**: filtros de liga, tipo de apuesta y equipo que cambian toda la pestaña; cómo le va contra las casas (con los filtros); lo por jugar con la barra local / empate / visitante (la lógica gruesa, las casas delgada), por día y en 4 órdenes; lo ya jugado como Partidos (marcador, córners, tarjetas, ✅/❌); y por tipo de apuesta y por liga, que se ordenan tocando el título. Abrir un partido muestra su porqué, cada apuesta, los datos de cada equipo y, como en Próximos, sus últimos 5, la alineación y cómo juegan. **Solo para medir**: no cambia el 🎯 ni llega a Telegram |
| Resultados | Junta las que eran Por día, Ganadas y perdidas, Por liga y Gráficas, con un solo selector (🎯, todos los picks, parlays o, desde v2.24.0, 🧠 por lógica): **desde v2.30.0 arriba el total** ("Todo desde el 22 oct", con todos los resultados) y los botones y flechas ‹ › para ver un solo día, con las ligas y los picks en verde o amarillo según cómo van; la tendencia de 7 días; **"¿Y si hubiéramos apostado más?"**; la gráfica de cada día y de cada semana; por liga (hoy o desde el 22-oct); por tipo de apuesta, mejores aciertos y fallos; y "Más gráficas" (se abre) |
| Castigados | Desde v2.27.0 ([08](08-picks-y-parlays.md)): cada tipo de pick con su récord desde el 22-oct, si está castigado (más perdidas que ganadas con 10 o más) y desde cuándo, o cuándo regresó; los castigados por jugar con su momio; los ya jugados con su resultado y **su propio dinero**, que no cuenta en ninguna otra parte; y las entradas y salidas. En Próximos y Partidos, el partido de un pick castigado dice "🚫 Pick castigado · ver en Castigados" (`/api/board/punished`, `board.punished_board`, `board.apart_punished`) |
| Partidos | Junta las que eran Anteriores y Equipos: los partidos jugados con el resultado de cada pick; al escribir 3 letras de un equipo salen sus botones y su historia se abre arriba de la lista. Desde v2.18.0, un pick de goles que ya se decidió con el partido en juego sale ✅/❌ desde ese momento, provisional (`live_scores.decided_result`); los nombres de equipo, como los lee el dueño ("Willem II", "Racing de Santander") |

**Qué se unió y por qué (v2.20.0):**
- Por día, Ganadas y perdidas y Gráficas repetían lo mismo: la gráfica de ganadas y perdidas por día (`cdaily`) y
  la de lo acumulado eran la de Por día; la de ganancia por tipo (`cfam`), la tabla de tipos. Se quitaron las
  repetidas.
- Por liga y Ganadas y perdidas tenían cada una su tabla de ligas: queda la de Por liga (con Hoy, Desde el
  22-oct y sus partidos) y la gráfica de ganancia por liga.
- Equipos era una lista de cientos de botones: ahora salen solo los que coinciden con lo que se busca en Partidos.
- "💰 Apuestas reales" ya no es un grupo de Resultados (el dueño no registra apuestas: `bets_history` está
  congelada); se ven en Partidos, en su columna y en el indicador de arriba.

**Cuánto se apuesta (v2.20.0, 30-nov-26).** El dueño: "veo que los cálculos son con 50 pesos, pero dentro del
dashboard hazme diferentes resultados de cómo iríamos si le hubiéramos metido 100, 250, 500 y mil pesos".
- En el encabezado: 💵 Apostando 50 · 100 · 250 · 500 · 1,000. Se recuerda en el navegador (`stake`) y cambia
  toda la página: el encabezado, Resultados, Partidos y Parlay (`setStake` vuelve a pintar lo que ya se leyó,
  sin volver a la base). Telegram sigue diciendo "apostando 50".
- En Resultados, "¿Y si hubiéramos apostado más?": lo mismo con cada cantidad (desde el 22-oct, los últimos 7
  días, el día elegido, el mejor y el peor día y la **peor bajada**: lo más que se llegó a ir perdiendo desde el
  punto más alto del acumulado, `maxDrop`) y cuánto se jugó en total. Tocar una fila pone ese monto en todo.
- La misma cantidad en cada uno: todo escala igual (la ganancia de 1 unidad × el monto). Por eso `_record`, el
  acumulado y la tendencia guardan 4 decimales: con 2, a 1,000 por apuesta el encabezado decía +2,417 y la tabla
  +2,420.
- Por día y Ganadas y perdidas cuentan los mismos 🎯 desde el 22-oct en UTC (el modelo corregido): Por día
  dejaba fuera 3 de la Liga MX de la noche del 21 (México) y decía +28 donde el encabezado decía +121.
- Lo cubre `tests/test_dashboard_v220.py`.

**Cómo se actualiza:** cada 5 minutos, solo con la página a la vista y en uso (cada 15 en modo ahorro de la base), y
con el botón "🔄 Actualizar". Tras 30 min sin tocarla dice "En pausa" y, al mover el mouse o tocarla, se actualiza
enseguida (v2.34.1, 28-dic-26). Pasados 60 MB leídos en el día, sola muestra lo último que leyó, con su hora, y el
botón trae lo nuevo ([06](06-base-de-datos.md)). La página se recarga sola cuando cambia la versión.

**Cómo corre en la PC:**

- Es un **supervisor** (3 procesos): si el servidor se cae o deja de contestar ~45 s, lo vuelve a abrir.
- Arranca con Windows desde el acceso **"Betting Dashboard"** de la carpeta Inicio. Siempre se abre así
  (explorer + acceso directo), nunca lanzando el `.exe` desde una terminal: el proceso muere con ella.
- Lee el `.env` que está junto al `.exe` (`installer\dist\`).
- Hace el **respaldo semanal** de la base en `installer\dist\respaldos\` ([06](06-base-de-datos.md)).

**Cómo se instala una versión nueva** (lo hace Claude, nunca el dueño):

1. Tag `vX.Y.Z` → `release.yml` prueba, compila y publica el `.exe`.
2. Bajar el `.exe` en su propio paso y comparar su tamaño con el del Release. Si no coincide, no se toca nada.
3. Copiar el `.exe` actual a `installer\dist\respaldo_vANTERIOR\` (nunca se borra).
4. `taskkill /IM BettingDashboard.exe /T /F` y copiar el nuevo **dentro de un ciclo de reintentos** (el
   archivo sigue bloqueado unos segundos).
5. Abrir con explorer y el acceso de Inicio. Verificar: 3 procesos, padre `explorer`, `/api/health` con la
   versión nueva y el encabezado con datos.

Para probar sin tocar el del dueño: otra copia con `DASHBOARD_PORT=5071` (5060 y 5061 los bloquea el
navegador).

<!-- detalle movido de OPERACION.md -->

### Dashboard local

`python scripts/run_dashboard.py` → http://127.0.0.1:5050. Solo lectura. Es
`dashboard/app.py` (Flask: página + API JSON) con `dashboard/ui_es5.js` y
`dashboard/chart2.min.js`, servidos localmente. La ganancia sale de la columna
`profit` de `bets_history` (la de la liquidación, la misma del bankroll). El `.exe`
lo compila `release.yml`:

- con un tag `v*` compila, prueba y publica el Release;
- disparado a mano compila y prueba **sin publicar**.

El `.exe` lleva dentro el JS, Chart.js y `VERSION`. Una copia de `ui_es5.js` junto al
`.exe` tiene prioridad, para arreglos en vivo sin recompilar.

**Botón "🔄 Actualizar" (v2.5.3, 29-oct-26).** El dueño: "necesito un botón de refresh para estar
monitoreando los resultados cuando cambia algo". Vuelve a leer el encabezado, Próximos y la
pestaña abierta (las otras, al abrirlas) y dice "Actualizado HH:MM · hay cambios / sin cambios"
(compara cada respuesta con la anterior; en verde si cambió algo). Pide `/api/board/past` y
`/api/board/charts` con `?fresh=1`, que no espera los 5 min de la caché del servidor; sin eso el botón
devolvía lo mismo. Desde v2.34.1 solo el botón manda `fresh=1`, a todas las rutas. Solo, cada 5 min, hace lo mismo menos Equipos y Gráficas. Los marcadores
en vivo salen de `live_scores`, que llena el closing cada 30 min: el botón no puede verlos más
frescos que eso.

**Pestaña "Por día" (v2.19.0, 30-nov-26).** El dueño: "necesito tener mayor visibilidad, por ejemplo
resultados de ciertos días, de ayer, del sábado, ver las gráficas también por día, ver la tendencia que hemos
tenido a través de los días, si baja o suben las ganancias o las pérdidas, necesito monitorear por día también
los resultados". `/api/board/days` → `board.days_board(rows, parlays, now, upcoming)`, sobre las mismas filas
de Anteriores (`_past_rows`), los parlays con bono de `_parlay_data` (lo mismo que la pestaña Parlay) y los
picks de hoy que no empiezan (`_today_upcoming`, lo mismo que Por liga). Tres grupos: 🎯, todos los picks
del modelo corregido (sin los de poca historia, como Ganadas y perdidas) y los parlays (en el día de su primer
partido). Por cada día de México desde el 22-oct:
- ganados, perdidos, devueltos, acierto, lo que dejó ese día y el acumulado (apostando 50 a cada uno);
- cuentan los cobrados y los ya terminados por cobrar ("por confirmar", y el que ya se decidió en juego); los
  que se juegan, esperan el resultado o no empiezan van en "Faltan";
- sus partidos (liga, marcador, apuesta, resultado, ganancia) o sus parlays (hora, partidos, momio con bono).

Arriba, la tendencia (`_trend`): los últimos 7 días contra los 7 anteriores (lo que dejaron, días en verde y
en rojo, "va subiendo / bajando / igual" con media unidad de margen), el mejor y el peor día y la racha. Los
botones: Hoy, Ayer y los últimos 8 días con algo; cualquier otro en el calendario. Abajo, la gráfica de cada
día (barras verdes y rojas, la línea del acumulado en la misma escala; tocar una barra abre ese día) en 14
días, 30 días o desde el 22-oct; la de cada semana de lunes a domingo (`_weeks`); y la lista de todos los días.
Lo cubre `tests/test_days_board.py`.

**Pestaña "Ganadas y perdidas" (v2.5.3, 29-oct-26).** El dueño: "necesito gráficas y datos de
ganadas y perdidas, ver los picks más ganadores y perdedores, y las ligas, cómo van en las
apuestas, si se ganan bien ahí o no". `/api/board/results` → `board.results_board`, sobre las
mismas filas de Anteriores (`_past_rows`, con `?fresh=1` del botón). Tres grupos:
- todos los picks del modelo corregido (desde el 22-oct);
- los 🎯 (pasan la regla);
- las apuestas reales.

Mismo criterio que `summary`: solo lo liquidado (no el provisional de ESPN) y sin los de poca
historia. Por grupo muestra:
- indicadores: ganadas, perdidas, empates, acierto, unidades y rendimiento en %;
- ganadas y perdidas por día con las unidades acumuladas;
- ranking por tipo de pick y por liga (con menos de 5 picks, en gris, "pocos datos");
- gráfica de unidades por liga;
- mejores aciertos, con su momio americano;
- fallos donde el programa estaba más seguro.

**Pestaña "Por liga" (v2.10.0, 7-nov-26).** El dueño: "necesito que me des un resumen de los partidos que
tenemos hasta hoy, pero me lo ordenes por ligas, dime cuántas se ganaron y cuántas se perdieron, y necesito
que eso también me lo muestres en el dashboard", y luego: "solamente quiero ver los partidos de hoy".
`/api/board/leagues` → `board.league_board(rows, now, upcoming)`. Dos periodos, cada uno con 🤖 todos los
partidos y 🎯 solo recomendados:
- **📅 Hoy** (abre aquí; el día de México, UTC-6): todos los picks del día, también los de poca historia.
  Cuentan como ganados o perdidos los ya cobrados y los terminados que todavía no se cobran (el provisional
  de `_provisional`, "por confirmar"; desde v2.18.0 también el que ya se decidió con el partido en juego,
  "ya se decidió (en vivo 87')"). En "⏳ Faltan" van:
  - los que se están jugando (● en vivo, con el reloj de ESPN);
  - los que esperan el resultado;
  - los que todavía no empiezan (`program_picks` de hoy con `match_date > NOW()`, 🕒 hora).
- **📊 Desde el 22 oct:** los mismos picks que "Ganadas y perdidas" (`board._played`, que ahora usan las
  dos): ya cobrados, sin los de poca historia ni los provisionales.

Lo que se ve:
- indicadores: partidos, ganados, perdidos, anulados (si hay), los que faltan (en Hoy), ganados de cada 100
  y la ganancia apostando 50 a cada uno;
- una fila por liga en orden alfabético (sin que los acentos manden al final); un toque al título ordena
  por esa columna, y en el celular los títulos son solo ✅ ❌ ⏳ para que la tabla quepa;
- tocar la liga abre sus partidos: en Hoy, primero los que se juegan, luego los terminados y al final los
  que no empiezan; desde el 22 oct, el más reciente primero, con la fecha;
- "*" junto a la ganancia: picks sin momio de PlayDoit, que cuentan en ganados y perdidos pero no en la
  ganancia;
- desde el 22 oct, las ligas con menos de 5 partidos van en gris ("pocos partidos").

Un partido que empezó y se suspendió hasta el día siguiente (Nacional vs Académico de Viseu, 7-nov) no sale
en Hoy: su pick tiene otro renglón más tarde y `past_matches` lo trata como reprogramado.

Con 192 picks (29-oct) cada liga tiene 3-29: el ranking describe lo que pasó, no predice.

---

**Se mantiene abierto solo (v1.6.0).** El `.exe` es un supervisor
(`dashboard/supervisor.py`): lanza el servidor (el mismo `.exe` con `--serve`), le
pregunta cada 15 s a `/api/health` y lo vuelve a abrir si se cierra (esperas de 5, 15,
30 y 60 s si se cae seguido) o si pasa ~45 s sin responder (lo cierra con todo su
árbol: el `.exe` de un solo archivo son dos procesos). Si el puerto lo ocupa un
dashboard anterior colgado, lo cierra solo si es `BettingDashboard.exe`; otro programa
no se toca. Cada evento queda en `dashboard_supervisor.log` junto al `.exe`. Un segundo
doble clic solo abre el navegador. La consola desactiva la "edición rápida" (un clic en
la ventana congelaba el servidor) y ya no escribe una línea por petición. La página,
si pierde la conexión, conserva lo último que mostró, avisa arriba y se recarga sola
cuando el programa vuelve (antes: "HTTP 0" en cada sección). Si el 5050 lo usa otro
programa: `DASHBOARD_PORT=` en el `.env` junto al `.exe`. `release.yml` prueba el
relanzamiento: cierra el servidor a la fuerza y exige que vuelva.

**Lo que el programa analiza aunque no apueste (v1.7.0, 21-oct-2026).** En modo recolección
casi no hay apuestas reales y el dashboard se veía vacío. Tres secciones nuevas arriba
(`dashboard/visibility.py`, funciones puras; rutas en `dashboard/app.py`):

- **Lo que dice el programa (próximos 3 días)** — `/api/predictions`:
  - por partido: goles esperados, marcador más probable, 1X2 del programa contra Pinnacle
    (la última recarga del closing), lectura y "PlayDoit mínimo" de cada resultado;
  - sale de `model_vs_sharp`, que desde v1.7.0 también guarda `lam_home`, `lam_away`,
    `p_over25` y `p_btts`. Una fila sin goles esperados es de antes de la corrección del
    modelo y dice "modelo anterior";
  - el mismo partido con un alias viejo se une con `normalize_team`.
- **¿Acertó el programa? (14 días)** — `/api/predictions/history`: resultado real contra
  el favorito del programa y el de Pinnacle, y la probabilidad que cada uno le dio a lo
  que pasó, "desde la corrección" y en total.
- **Lo que el modelo propuso** — `/api/proposals`: cada propuesta de `model_proposals`
  con su decisión, su resultado y lo que habría dado a 1u, más un resumen por decisión.
  Los mercados desactivados (momio de prueba) no cuentan.

**Veredicto de alineaciones (v1.7.1).** Sección arriba de todo (`/api/lineups`,
`dashboard/lineup_verdict.py`) para los partidos de las próximas ~14 h. Usa los onces que
el closing guarda en `lineups` (`capture_upcoming`, ~1 h antes) y el perfil de cada
equipo (`load_profiles`: titulares habituales, 70%+ de sus últimos 15 partidos).

- **Por equipo:** quién falta y si está en la banca o fuera de la convocatoria.
- **Por partido, el veredicto:**
  - la alerta de alineación con su momio mínimo y la revisión de Claude;
  - 4+ fuera sin alerta (el rival tiene menos de 20%);
  - rotación parcial (2-3 fuera);
  - normal;
  - o "sin publicar".
- **Movimiento de Pinnacle:** el más grande desde la corrida de la mañana, solo antes del
  inicio (después el momio es de en vivo).

El banner de actualización sale solo si la versión publicada es MÁS NUEVA (`_newer`).
Antes bastaba con que fuera distinta.

**Dashboard v2.0 (22-oct-2026): partidos, equipos y gráficas.** El dueño: "necesito un mejor
dashboard, que sea entendible, sin tanto texto innecesario… quiero ver solo los partidos,
equipos, gráficas y los partidos anteriores desde septiembre y los próximos". Reemplaza las
pestañas de v1.9-1.10 (Hoy, Dinero real, Sistema). Poco texto: barras, iconos y tooltips.

- **Próximos** (`/api/predictions`): filtros por día, por liga y "✅ Con valor". Cada partido es
  una fila con:
  - la barra local / empate / visitante del programa y, abajo, la de Pinnacle;
  - el pick con su mínimo en PlayDoit y lo que paga aprox.;
  - ✅ / 🟡 / ❌, y ⚠️ si hay alerta de alineaciones.
  - Tocándolo se abre `/api/match`: racha G/E/P, últimos 5 (marcador, córners, tarjetas; el
    once en el tooltip), la alineación y los partidos entre ellos.
- **Anteriores** (`/api/board/past`, `dashboard/board.py`): cada partido jugado desde
  `board.SINCE` (1-sep) en las ligas que analiza el programa (las de `model_vs_sharp` y
  `upcoming_matches`).
  - Por fila: marcador, córners, tarjetas, ¿acertó el favorito del programa (🤖) y el de
    Pinnacle (🏦)?, el pick y su resultado, y las apuestas reales.
  - El día es el de México con la hora del partido: un 19:00 de México en `matches` ya cae
    en la fecha UTC del día siguiente.
  - Arriba van los totales. Las consultas tardan ~5 s, con caché de 5 min (`_PAST_CACHE`).
- **Equipos** (`/api/board/teams`, `/api/board/team`): récord desde septiembre, promedios,
  gráficas de goles y córners por partido, próximos y la tabla de partidos.
- **Gráficas** (`/api/board/charts`):
  - bankroll (`bankroll_history`);
  - acierto semanal del favorito, programa contra Pinnacle;
  - picks del programa acumulados;
  - propuestas por semana (las del modelo con error, más tenues).

**La página se recarga sola al cambiar la versión.** El 21-oct el dueño "no veía nada": su
pestaña se abrió antes de actualizar y solo refrescaba datos.
- `/` se sirve con `Cache-Control: no-store` y la versión en `window.APP_V`.
- Cada minuto, `ui_es5.js` compara la versión con `/api/health`; si cambió, recarga.
- El JS se pide como `/ui_es5.js?v=<versión>`, así que no queda uno viejo en caché.
- Una pestaña de antes de v2.0 solo se recarga si nota la caída del programa: tiene que
  pedir datos mientras está apagado (auto-refresco de 5 min).

---

**Quién tuvo razón y el partido abierto (v1.10.0, 21-oct-2026).** El dueño pidió ver, en cada
apuesta, "quién ganó de los 2", y poder abrir el partido para ver sus últimos 5 partidos.

- **¿Quién tuvo razón?** (`visibility.who_was_right`): el programa o el mercado, el que le
  dio más probabilidad a lo que pasó. Si el pick ganó y el programa le daba más que el
  mercado, tuvo razón el programa; si perdió, el mercado.
  - En los picks se compara contra el mercado del pick: Pinnacle en el 1X2 y el promedio de
    las casas en goles y ambos anotan.
  - En las propuestas se compara contra Pinnacle (`pin_prob`).
  - Sin resultado, con devolución o sin la probabilidad del mercado: "—".
  - Cada pick se abre con la explicación y las estadísticas de antes de ese partido.
- **El partido abierto** (`/api/match`, `dashboard/match_detail.py`, ~1.6 s):
  - por equipo, sus últimos 5 partidos con marcador (G/E/P), córners a favor y en contra,
    tarjetas del partido (roja = 1) y el once que usó (`lineups`), más los promedios;
  - la alineación del partido: la confirmada si ya salió (±3 h del inicio); si no, la
    probable (los 11 con más titularidades en sus últimos 10 partidos con alineación);
  - los últimos 5 entre ellos.
  - **Entre ellos completo (v2.22.0, 7-dic-26):** toda la historia de los dos (`_pair_history`: `matches` y
    `espn_matches` de esa pareja, sin límite de fecha, ~60 filas la que más), vista desde el partido de hoy:
    "Dortmund ganó 13, empataron 5 y Augsburg ganó 4", en casa del local, goles por partido de cada uno, más de
    2.5, ambos anotan, dónde se han enfrentado y los últimos 5. Dice que es solo información: el pick no
    cambia (en 133 mil partidos, lo de entre ellos ya estaba en los momios). Solo cuenta lo jugado 36 h o más
    antes (`pair_history.GAP`): `matches.date` es la medianoche y un partido ya jugado se veía en su propio
    "entre ellos".
  - **Cómo juegan (v2.25.0, 9-dic-26):** el estilo de cada uno con sus últimos 10 partidos con datos de ESPN,
    comparado con los equipos de su liga (`_team_styles` lee 2 filas de `team_style`,
    `src/features/espn_style.py`): etiquetas ("Juega a la posesión", "Presiona arriba", "Contragolpe", "Se
    defiende atrás", "Balón largo", "Juega por las bandas"), los números (posesión, pases y cuántos buenos,
    cuántos de sus pases son largos, centros, cuántos pases le deja dar al rival por cada balón que recupera,
    despejes, tiros a favor y en contra, faltas, tarjetas) y en qué se diferencian, en palabras ("Arsenal tiene
    más la pelota: 59% contra 44%"). Dice que es solo información: el pick no cambia (medido en 20 mil
    partidos, [07](07-modelo.md)). Sin perfil (equipo nuevo o liga sin pases en ESPN), "sin datos de estilo
    todavía"; sin perfil de los dos, la tarjeta no sale.
  - Un 0-0 en córners es un hueco de la fuente (Liga MX 2025) y se muestra "—". Liga MX,
    MLS, Brasil y Argentina no tienen córners ni tarjetas en `matches`.
- Los partidos abiertos siguen abiertos después del auto-refresco.

---

**Encabezado del dashboard sin el bankroll congelado (v2.11.0, 8-nov-26).** El dueño: "arregla también lo del
bankroll del encabezado". Decía "💰 Bankroll 63.4u", de la tabla `bankroll`, quieta desde el modo colección
(25-sep-26). La gráfica "Bankroll" de Gráficas (`bankroll_history`) era una línea plana desde esa fecha.
- Ahora el encabezado dice "🎯 Desde el 22 oct: 118 de 210 ganados · +112" (`/api/board/header`). Es la misma
  consulta que la noche de Telegram (`telegram_reports.SINCE_SQL`) y da lo mismo que "Por liga" (🎯, desde el
  22 oct).
- La gráfica del bankroll se quitó, junto con `board.bankroll_series`.
- `/api/kpis` sigue (lo usan las pruebas de la API vieja), pero la página ya no lo pide.

**Todo apostando 50 (v2.11.0, 8-nov-26).** El dueño: "1, todo a 50". Toda ganancia, en Telegram y en el dashboard
(encabezado, Por liga, Anteriores, Ganadas y perdidas, Gráficas, Parlay), se dice "apostando 50 a cada uno": el pick a
1 unidad al momio de PlayDoit × 50.
- **Dónde está el 50:** `telegram_reports.STAKE` y `STAKE` en `ui_es5.js`.
- **Redondeo:** el mismo en los dos, al entero, hacia arriba en el medio y sin el ruido del decimal
  (-0.55 × 50 = -27.500000000000004 es -27).
- **Lo que se quitó:** "u", "Unidades" y "Rendimiento" (el ROI en %) en Ganadas y perdidas y en Parlay. Las gráficas
  multiplican sus datos por 50.
- **Apuestas reales de `bets_history`:** se dicen por unidad apostada (profit / stake, `board._per_unit`), porque cada
  una tenía stake distinto.
- **Sin cambio:** los reportes técnicos del domingo (laboratorio de estrategias, Pinnacle, alertas de alineación)
  siguen en unidades.
- **La gráfica "Ganancia acumulada de los picks"** (`board.picks_series`) usa las mismas filas que Anteriores y
  Ganadas y perdidas (`past_matches`). Antes leía `program_picks` aparte y no cuadraba:
  - "todos" terminaba en -660 contra -784, porque contaba los de poca historia;
  - "antes del 22 oct" terminaba en -833 contra -894, por 7 picks de segundas divisiones que Anteriores no lista.

  Ahora las tres dicen -784, +112 (🎯) y -894.
Lo cubre `tests/test_telegram_reports.py`, que también revisa que no salgan ROI, "u", Profit ni momios decimales.

---

**Arranque y reinicio en la PC del dueño:** `installer\dist\BettingDashboard.exe`,
lanzado por el acceso directo de la carpeta Inicio de Windows (`Betting Dashboard.lnk`,
carpeta de trabajo `installer\dist`, donde vive el `.env`). Desde una sesión de agente
se lanza con `Start-Process explorer.exe -ArgumentList "<Inicio>\Betting Dashboard.lnk"`,
nunca con `Start-Process` directo sobre el `.exe`: el 24-sep-2026 Windows lo cerró junto
con la sesión que lo había lanzado.

**Por lógica (v2.23.0, 8-dic-26).** El dueño pidió "una nueva pestaña muy diferente a lo que ya tenemos … por
lógica" y eligió 1a, todos los mercados, 3a, 4a y 5a (la regla, en [08](08-picks-y-parlays.md)).
- **Por jugar**, por día: hora, liga, los dos equipos, el pick (🏆 ganador, 🛡️ doble oportunidad, ⚽ goles, 🔁
  ambos anotan, ⛳ córners, 🟨 tarjetas) con su momio estimado de PlayDoit, "🧠 66 de cada 100 · lo normal en su
  liga 45 · las casas 63" y el porqué en una línea. Al abrirlo (`/api/board/logic/<id>`, solo entonces se lee
  `facts`): los goles esperados (cuánto del programa y cuánto de los datos; desde v2.33.1 con lo
  que pesó cada parte en ese pick, `facts.goals.data_w`: los de antes del 22-dic-26 dicen mitad y mitad), cada equipo en su cancha (partidos,
  G-E-P, mete, recibe, anotó en, recibió gol en, más de 2.5), córners, tarjetas, entre ellos y **cada apuesta**
  con la lógica, lo normal, la diferencia (de los números redondeados: 66 y 45 dicen +21), las casas y PlayDoit.
- **Cómo le va contra las casas** desde el 8-dic: cobrados, ganados, acierto, cuántos ganó de los que tenían
  momio de las casas contra cuántos esperaban ellas, los puntos de más y lo que dejó apostando la cantidad del
  encabezado. En palabras (`logic_board.verdict`): con menos de 30 cobrados con momio de las casas, "todavía son
  pocos partidos"; después, si le gana o no. Por tipo de apuesta y lo cobrado de los últimos 14 días.
- **Lectura:** `/api/board/logic` guarda su respuesta (`_LOGIC_CACHE`) y solo vuelve a leer la tabla cuando
  cambia su versión (cuántas filas y la última hora de pick y de cobro: una fila por consulta). Los picks cambian
  dos veces al día y se cobran en la noche.
- **La Champions (v2.23.1, 9-dic-26):** el detalle muestra a cada uno "en casa en su liga" / "de visitante en su
  liga" y, aparte, "en la Champions League esta temporada" (partidos, G-E-P, mete y recibe), con una línea de cómo
  les va en Europa a los de su liga ("los de Premier League meten 29 de cada 100 más y reciben 28 de cada 100
  menos"). Los 9 de Champions del 9-dic, con la forma de antes, salen "(forma de antes)" en lo cobrado y no
  cuentan arriba: debajo del veredicto, "Aparte: 9 de Champions hasta el 9 de diciembre …". Van en la misma
  consulta (`_LOGIC_FAMILY_SQL` agrupa también por `old`), sin otra lectura.
- **Tarjetas con el estilo (v2.26.0, 10-dic-26):** en el detalle, la línea 🟨 dice "por cómo juegan sube 6% (sin
  eso, 4.3)" cuando las faltas y la posesión de `team_style` mueven las tarjetas esperadas ([08](08-picks-y-parlays.md)).
- **En Resultados (v2.24.0, 9-dic-26).** El dueño: "necesito ver en el dashboard los resultados de los partidos
  por lógica, necesito visibilidad con gráficas así como el otro". Resultados tiene un cuarto botón, **🧠 Por
  lógica**, con todo lo que tienen los del programa (la tendencia de 7 días, "¿Y si hubiéramos apostado más?", un
  día a la vez, la gráfica de cada día y de cada semana, por liga, por tipo de apuesta, mejores aciertos y fallos)
  **desde el 9-dic** (`logic_board.LOGIC_SINCE`, su primer pick), y una gráfica más: **ganados contra lo que
  esperaban las casas**, sumando desde el primero (y lo que esperaba la lógica, punteado; `logic_board.casas_series`,
  los cobrados con momio de las casas, como el veredicto). En la pestaña Por lógica, "📊 Ver por día, por liga y
  con gráficas" lleva ahí (`openLogicResults`).
  - **Cómo:** `logic_board.logic_rows` le da a cada pick por lógica la forma de una fila de Partidos (la misma
    fila de ese partido, ±1 día), así que `board.days_board`, `league_board` y `results_board` lo cuentan con las
    mismas funciones que a los del programa: mismo marcador, mismo "por confirmar" cuando ya se conoce el final y
    mismo "ya se decidió" en juego. Un pick sin fila (no está en `matches` ni empezó hace menos de 48 h) sale con
    el nombre que guardó. Por tipo de apuesta, sin nombres de equipos ("El visitante o empate", `kind_label`).
  - **Los 9 de Champions del 9-dic (forma de antes)** se ven su día con "· forma de antes, no cuenta" y su
    ganancia entre paréntesis, y no entran en ninguna cuenta (`apart`).
  - **Lectura:** Por día, Por liga y por tipo piden lo mismo a la vez: `_logic_all` lee `logic_picks` una vez
    (sin el porqué ni `facts`), la guarda y solo la vuelve a leer cuando cambia su versión; en el mismo minuto ni
    siquiera la pregunta (`LOGIC_ALL_TTL_S`). Si la lectura falla, Resultados sale sin el botón lleno (los demás
    grupos completos) y no se guarda vacío.

**El pick que pierde, también en rojo (v2.33.0, 21-dic-26).** El dueño: "ponle también rojo a los picks que pierden".
Desde aquí la regla es una sola para ligas y picks, en Resultados y en Próximos (`gradeRec`): verde si dejan 10 o más
de cada 100, amarillo de 0 a 10, **rojo si pierden**, tenue con pocos. Lo de abajo que dice "el que pierde, sin color"
quedó así solo hasta v2.32.0. Ojo al leerlo: el 21-dic "Gana el local" de los 🎯 iba 69-38 y −5 de cada 100, así que
la mayoría de los 🎯 de local salen en rojo; es cómo les ha ido apostando al momio de PlayDoit, no un aviso de que
ese partido se va a perder.

**Los picks de colores en Próximos (v2.32.0, 21-dic-26).** El dueño: "sí, pon también el color en los picks de
Próximos". El pick de cada partido va en verde o amarillo con la misma regla (`upPick` → `gradeRec`); el que pierde va
sin color (solo las ligas van en rojo, como pidió). El pick 🎯 se mide con los 🎯 de su tipo y el pick sin 🎯 con todos
los de su tipo (como «Todos los picks» de Resultados). Los números vienen con el encabezado (`types`), de una consulta
que Neon ya devuelve sumada por tipo (`_HEADER_TYPES_SQL`, unas 40 filas, `optional`: si falla, sin colores). Sin los
castigados ni los de **poca historia** (`reason` "Poca historia…"), que Resultados tampoco cuenta: con ellos "Gana el
local" de todos salía 130-102 y no 127-92. El 21-dic los 35 tipos dieron igual que Resultados.

**Las ligas de colores también en Próximos (v2.31.0, 20-dic-26).** El dueño: "ponle también los colores a las ligas en
Próximos". La liga de cada partido va en verde, amarillo o rojo con la misma regla de Resultados (`gradeRec`), con los
**🎯** cobrados desde el 22-oct (lo que se apuesta y lo que muestra la gráfica por liga al abrir Resultados), y una
línea arriba que lo explica (`#ulgnote`). Los números vienen con el encabezado (`/api/board/header` → `leagues`, de
`header_leagues` en `app.py`): la consulta del encabezado (`telegram_reports.SINCE_SQL`, la misma de la noche de
Telegram) ahora trae también la liga, así que **no hay otra lectura a Neon** (pedir lo de Resultados desde Próximos
habría leído todos los partidos jugados cada 30 min). Son los ya cobrados: un "por confirmar" del día entra en la
noche, por eso un color puede tardar unas horas en coincidir con Resultados. Una liga sin 🎯 cobrados va como antes,
sin color. Lo cubre `tests/test_results_total.py`.

**Resultados con el total arriba y ligas y picks de colores (v2.30.0, 20-dic-26).** El dueño: "necesito que el total
de resultados esté al inicio pero tenga el filtro de moverlos por día" (se abre en Todo) y "márcame en verde las letras
de las ligas en los partidos, si es la liga Grecia que va muy bien, y también con los picks: si es un pick que gana
bastante ponlo en verde, si es más o menos amarillo" y "en rojo las ligas que están en rojo en la gráfica".
- **Arriba de la pestaña**, antes de la tendencia y de "¿Y si hubiéramos apostado más?": los botones (Todo desde el
  22 oct, Hoy, Ayer, los últimos días con algo y el calendario), el título con flechas ‹ › (el día con algo anterior o
  siguiente; después del más nuevo, el total), las cuentas y la lista. En **Todo** las cuentas son las del grupo desde
  el 22 oct (`total`) y la lista trae todos, del más nuevo, 50 a la vez con "Ver más"; en un día, lo de antes (ese día
  y lo acumulado hasta él). Sale de `/api/board/days`, sin lecturas nuevas.
- **Colores** (`dyGrade` en `ui_es5.js`): con lo de «Ganadas y perdidas» del mismo grupo desde el 22 oct
  (`by_league`, `by_type`, lo mismo que la gráfica por liga), la liga o el tipo de pick va en **verde** si deja 10 o
  más de cada 100 apostados y en **amarillo** si deja de 0 a 10; la **liga** que pierde va en **rojo**, como su barra
  (el tipo de pick que pierde, sin color). Con menos de `min_n` (5) partidos el color va tenue, como la barra tenue.
  Al pasar el mouse dice sus ganados, perdidos y cuánto deja. Es cómo les ha ido, no lo que va a pasar (el 10-dic el dueño decidió no castigar ligas). Los
  parlays no llevan colores. Lo cubre `tests/test_results_total.py`.

**Por lógica con el diseño de Próximos y Partidos (v2.29.0, 18-dic-26).** El dueño: "necesito mejorar el diseño de la
página de los partidos por lógica, necesito que sea parecido al de los partidos normales, con filtros y ordenados,
también con sus estadísticas". Antes era una lista larga sin filtros, con el porqué debajo de cada partido, y lo
cobrado solo de 14 días.
- **Arriba:** una línea de qué es (el "cómo piensa" se abre aparte) y los filtros: liga, tipo de apuesta (con doble
  oportunidad) y equipo, con "✕ Quitar filtros". **Cambian toda la pestaña**: las cuentas, lo por jugar, lo ya jugado y
  las dos tablas.
- **Cómo le va contra las casas:** el veredicto del servidor y las cuentas (cobrados, ganados, perdidos, acierto,
  cuántos ganó con momio de las casas contra cuántos esperaban ellas, los puntos de más, lo que dejó apostando la
  cantidad del encabezado y los que se juegan o están por confirmar). Con filtros dice "Con estos filtros: …" y debajo
  el total. La página cuenta con las reglas del veredicto (`gkStats` en `ui_es5.js` y `logic_board.record`: sin los de
  la forma de antes, contra las casas solo los ganados o perdidos con su probabilidad); sin filtros dan lo mismo (126
  cobrados, 73 de 105 contra 66.4 esperados el 18-dic) y lo cubre `tests/test_logic_tab.py`.
- **Por jugar**, como Próximos: botones de día con cuántos hay (Todos, Hoy, Mañana…), y el orden: por hora, los más
  seguros para la lógica, la lógica más arriba de las casas o los que más pagan (fuera de "por hora" cada partido dice
  su día). Cada partido con la barra local / empate / visitante de la lógica (gruesa) y de las casas (delgada), los
  goles esperados, el pick con su momio, "🧠 64 de cada 100 · las casas 74 (-10)" y lo normal de su liga. La barra y
  los goles salen de `facts` dentro de Neon (`_LOGIC_UP_SQL`): viajan 8 números por partido, no los ~3.4 KB de
  `facts`. El que ya empezó pasa a "Ya jugados" con su marcador.
- **Ya jugados**, como Partidos: desde el primero (antes, 14 días), por día, con marcador (y el reloj si se juega),
  córners, tarjetas, el pick con ✅/❌ y lo que dejó, "por confirmar" o "ya se decidió en juego", lo que veían la lógica
  y las casas, y el momio; botones Todos / ✅ Ganados / ❌ Perdidos / ⏳ Jugándose, y "Ver más" de 100 en 100.
  `/api/board/logic/played` usa las mismas lecturas guardadas que Resultados (`_past_rows` y `_logic_all`): no lee nada
  nuevo de la base. `/api/board/logic` ya no lee lo cobrado (una consulta menos cuando cambia la tabla).
- **Abajo:** por tipo de apuesta y por liga, lado a lado; tocar el título ordena (otra vez, al revés); en gris, con
  menos de 5 cobrados.
- **Al abrir un partido** (por jugar o jugado): su porqué, la tabla de cada apuesta y, cuando llega (`/api/match`, unos
  segundos), sus últimos 5 con la alineación y cómo juegan, como en Próximos.
