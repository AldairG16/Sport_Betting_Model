# 17 · Lecciones: código y base

Trampas del código que ya rompieron algo: pasos que salen OK sin hacer nada, avisos repetidos, transacciones, pandas y los NULL, el runner de GitHub, los secretos vacíos y el handicap asiático. Léelo antes de escribir código que toque la base o el pipeline.

<!-- detalle movido de OPERACION.md -->

## Gotchas que ya rompieron producción

**Un paso "OK" no prueba que hizo algo.** El paso del xG real imprimió ✅ OK desde el
17 hasta el 25-sep-2026 sin cargar nunca un dato: `soccerdata` se instalaba sin sus
dependencias y el `import` fallaba, el código lo trataba como "no instalado — omitido"
y seguía. Hoy lee Understat directo (`/getLeagueData/<liga>/<temporada>`) y, si no llega
ninguna liga, lo avisa: es **error** (llega a Telegram) cuando al xG anterior le queda
una semana o menos, y el morning reintenta cada día. Ante un "OK" sospechoso, busca
en el log qué cargó.

**Una sola causa, un solo aviso, con la causa correcta (3-nov-2026).** Con el xG de
Understat vencido, `get_real_xg` devuelve None para todos y el modelo usa el xG estimado con
tiros. La cobertura de cada corrida (`output_checks.feature_coverage`) habría dicho en cada
morning y evening "xG real de Understat en 0 de N partidos de las 5 grandes — nombres de
team_xg_real o la carga semanal", que manda a buscar donde no está el problema. Ahora el
pipeline guarda `xg_real_expired` (`soccerdata_feed.is_expired`, más de 21 días o sin carga)
y la cobertura no juzga el xG real vencido. El vencimiento lo siguen avisando
`report_stale` en el morning y `FEED_MAX_AGE_DAYS["team_xg_real"]` en el chequeo de salidas.

**`bets_history` está congelada desde el modo recolección (25-sep-2026).** Lo que mide al
modelo debe leer `program_picks`, que se liquida cada noche. La calibración rodante del
weekly (`scripts/weekly_sanity_audit.py`) medía las últimas 100 de `bets_history`: del 5-oct
al 2-nov mandó el mismo 🚨 cada lunes con apuestas del 19 al 22-sep, y se habría quedado sin
opinión para siempre. Desde el 2-nov-2026 mide los picks del programa y dice qué esperaba el
mercado. Siguen sobre `bets_history` el backtest walk-forward, el CLV audit y los chequeos de
apuestas (dobles, rezago, integridad), que solo cuentan si se vuelve a apostar.
- Desde el 27-oct-2026 el ✅ del chequeo de salidas dice lo que revisó: cuántos picks vieron
  su alineación publicada y cuántos partidos jugados tienen su final de ESPN.

**Un partido reprogramado contaba dos o tres veces (27-oct-2026).** Cada tabla guarda por
(partido, fecha). Cuando el feed cambia el horario, la fecha vieja se quedaba con su pick, sus
candidatas sombra y su análisis contra Pinnacle. La liquidación busca el resultado a ±1 día y le
daba el del partido real.
- Casos: PSG vs Lyon pasó del 25 al 26-oct. América vs Pachuca tenía tres horarios (23:00,
  01:00 y 01:05); el feed llegó a traer dos en la misma foto y se jugó a la 01:05. Toulouse vs
  Troyes pasó del 24 al 25.
- v2.4.3 solo lo escondía de Anteriores.
- Ahora `src/models/rescheduled.void_rescheduled` corre antes de liquidar, en el evening y en el
  weekly:
  - La fecha que vale es la de ESPN (`live_scores`) si la tiene. Si no, la de la fila escrita más
    recientemente en cualquier tabla, y en empate la más tardía.
  - Las otras fechas del partido a 3 días o menos quedan así: picks, sombra y propuestas pasan a
    'stale'; `model_vs_sharp` recibe `skipped_at`.
- `bets_history` no se toca: dos apuestas al mismo partido a distinta hora son dos apuestas y el
  bankroll las contó así. Hay 13 pares de abril y mayo.
- `backfill_picks` ya no reconstruye picks de análisis con `skipped_at`.
- El chequeo de salidas (sección 10, `counted_twice`) da ERROR si un partido vuelve a contar en
  dos fechas.
- La línea del log dice "N nuevos" (los que tuvieron filas anuladas en esta corrida) y "M ya
  anulados antes". Un partido anulado se vuelve a ver durante 30 días, y antes del 28-oct se
  anunciaba cada noche como si fuera nuevo.

**Una cobertura se mide donde la feature puede existir (27-oct-2026).** El chequeo de lo que
entra al modelo dividía el xG entre todos los partidos evaluados. Una noche con 32 de 42
partidos de Brasil, MLS, Suecia y Liga MX (ligas sin tiros en `matches`) dio "xG en 10 de
42", con los 10 de Serie A cubiertos: falsa alarma. Ahora xG, córners y tiros se juzgan
sobre `with_shots` (ver "Lo que entra al modelo se vigila", más abajo).

---

**No edites archivos con `Get-Content`/`Set-Content` de Windows PowerShell 5.1.** Lee
UTF-8 sin BOM como ANSI y escribe con BOM: rompe todos los acentos del archivo.

**Runner fijo: `ubuntu-24.04`.** GitHub anunció que `ubuntu-latest` pasa a Ubuntu 26.04
desde el 19-oct-2026. Un cambio de imagen puede romper la instalación de dependencias o
el Python de **todas** las corridas a la vez sin tocar el código, así que los workflows
fijan `ubuntu-24.04` (25-sep-2026). Subirlo es una decisión: en una rama, con `tests` y
el smoke test en verde. `release.yml` compila en `windows-latest`: si falla, solo se ve
al publicar una versión del dashboard.

**Secrets vacíos en GH Actions.** `int(os.environ.get("X", "default"))` devuelve
`int("")` y lanza `ValueError`, matando el pipeline antes de escribir nada. Usa
`env_int` / `env_float` / `env_str` de `config/settings.py`. El último módulo que lo
violó fue `src/utils/anthropic_budget.py` y tiró todas las corridas del analista un día.

**`bet["edge"]` no es el edge.** Es `edge_ev = prob*odds − 1`. El real es
`bet["edge_market"] = prob − 1/odds`. Filtrar por `edge` deja pasar longshots y costó
una semana a −23 % de ROI. Filtra siempre por `edge_market`.

**Las claves de handicap asiático están parametrizadas.** El mercado de una bet es
`ah_home_-0.5`, pero `MIN_EDGE_BY_MARKET` y `calibration_factors.json` se indexan por
grupo: `ah_home_fav` / `ah_home_pk` / `ah_home_dog`. Usa `_ah_group()` de
`src/models/calibration_monitor.py`. Hay precedente de un `dict.get(mkt, default)`
silencioso cayendo al default en todas las bets AH.

**La línea embebida en la clave AH es SIEMPRE la del local**, también en el lado
visitante: `ah_away_-0.50` es el visitante *recibiendo* +0.5. `_ah_group()` la
invierte para el visitante (`ah_away_-0.50` → `ah_away_dog`); hasta el 22-sep-2026
no lo hacía y los grupos del visitante estaban cruzados. El bloqueo de "AH con el
local favorito" es `("ah_home_fav", "ah_away_dog")`: las dos patas de la misma línea.

**AH, DNB y 1X2 apuestan al mismo resultado.** `ah_home_-0.50` es literalmente
`home_win`. Comparten grupo de exclusión (`_exclusive_group()`): máximo una bet por
partido entre ellos.

**Nada que escriba un runner sobrevive a su runner.** Cada corrida de Actions arranca
limpia: un archivo que genera el weekly no existe para el morning. Todo estado que
otra corrida deba leer va a `model_state` con `src/utils/model_state.py`
(`save_state` / `load_state`). Hasta el 22-sep-2026 la calibración y el caché de CLV
de producción eran la copia commiteada del 7-may, y el CLV gate nunca aplicó.

---

**pandas convierte los NULL de columnas enteras en `NaN` (float).** Si ese valor vuelve
a la DB en un `UPDATE`/`INSERT`, Postgres lo trata como `double` y al guardarlo en una
columna `INTEGER` revienta con *integer out of range* — y la transacción entera se
revierte. Convierte a `None` antes de escribir (`_sql_value` en
`scripts/weekly_sanity_audit.py`). Así estuvo roto el auto-fusionador de partidos
duplicados al menos desde el 21-sep-2026: detectaba, fallaba y no fusionaba nada.

**Un NULL leído con pandas puede ser `NaN`, no `None`.** Si otra fila de la misma
columna tiene valor, la columna es `float64` y el NULL llega como `NaN`: `x is not None`
es `True` y toda comparación con `NaN` da `False`. Así `resolve_market` liquidaba como
**perdidas** (over y under a la vez) las apuestas de córners, tarjetas y tiros cuyo
partido aún no tenía esos datos, hasta el 22-sep-2026. Para "¿hay dato?" usa `_has()` de
`src/models/save_bets.py` (o `pd.isna`). `audit_stat_settlements()` (en el smoke test)
cuenta, en solo lectura, cuántas se liquidaron así. El 23-sep-2026 se corrigieron las 4 que
encontró. Eran tarjetas del 12-sep, verificadas contra el CSV de football-data (+0.57u).
Se usó `scripts/fix_stat_settlements.py`: en seco por defecto, con `--apply` escribe. Ajusta
el bankroll por la diferencia y deja nota en `bankroll_history`.

**Un `try/except` dentro de una transacción no aísla nada.** En Postgres el primer
`execute` fallido aborta la transacción: los siguientes fallan también y el COMMIT final
se convierte en ROLLBACK de todo el lote, sin excepción visible. Aislar una fila exige
un savepoint: `with conn.begin_nested():` alrededor del `execute`. Así estaban
`fetch_results`, el respaldo de fbdata, las cargas del weekly y la creación de índices.

**`conn.execute(text(...), lista_de_dicts)` NO agrupa.** Con SQL textual, psycopg2 hace
un viaje a Neon por fila (~80 ms desde Actions): el weekly tardaba 25 min en 18k filas
de ligas extra y 21 min en 15k eventos. Para cargas masivas usa
`src/utils/db_batch.insert_ignore_conflicts`: una sentencia multi-VALUES por lote,
cuenta exacta de filas nuevas (RETURNING) y aislamiento de filas malas.

**Las `unresolved` se liquidan en cuanto llegan sus datos.** `update_bet_results`
toma `pending` (kickoff hace >3 h) **y** `unresolved`, y las liquida en la misma
pasada (`plan_bet_settlements`). Hasta el 22-sep-2026 las `unresolved` se re-marcaban
`pending` y el timeout de 3 días las devolvía a `unresolved` en la misma corrida: nunca
se liquidaban y terminaban `stale`, fuera del bankroll.

**Los nombres de equipo pasan por `normalize_team()` antes de consultar y de guardar.**
`matches` y `upcoming_matches` guardan el nombre canónico en minúsculas (las selecciones
del cargador internacional conservan sus mayúsculas: "China PR"). Un desajuste deja bets
en `pending` para siempre aunque `fetch_results` haya corrido, o duplica el partido con
otro nombre. Todo `INSERT` en `matches` usa `normalize_team`.

**`fetch_results.py` no tiene umbral de créditos**, pero desde el 29-oct-2026 solo pide las
ligas a las que les falta un marcador (`leagues_needing_results`); ver "El presupuesto no
cubría lo que más gastaba".

---

**Sin partidos que analizar no es un error (11-nov-26).** En la fecha FIFA no hubo ningún partido de las 19 ligas
en los próximos 3 días. El pipeline salía sin escribir nada, y el chequeo de salidas avisaba "program_picks sin
actualizar hace 2 días" y la auditoría "la última corrida guardada es de hace 52 h": una falsa alarma cada
noche, la misma clase que el "PIPELINE SIN CORRER" del 29-oct. Ahora la corrida sin partidos guarda
`pipeline_coverage` con `idle: True` y la hora, y `output_checks.analysis_idle` deja de exigir `model_vs_sharp` y
`program_picks` mientras esa marca tenga menos de 36 h. Si el pipeline deja de correr, la marca envejece y se
vuelve a avisar. **Regla:** un chequeo de "algo dejó de escribirse" tiene que saber si había algo que escribir.

**Una alarma que no se puede probar no cuenta como alarma (11-nov-26).** El tope de gasto del plan de
pago de Neon era solo el correo de Neon a los $15: nadie podía saber si llegaba sin gastar $15. Y al
vencer el mes pagado nada recordaba bajar al gratis. Regla: lo que cuida dinero del dueño lo calcula
y lo avisa el programa, con pruebas (`db_budget.paid_bill`, `bill_message`, `downgrade_message`); la
alerta del proveedor queda de respaldo.

**Al salir no se importa nada nuevo (17-nov-26).** `db_meter._record_at_exit` guarda en `pipeline_runs` lo que
gastó de la base cada proceso que no es el orquestador, al terminar (`atexit`). Importaba
`src.utils.pipeline_runs`, y con él pandas, en ese momento. Python ya cerró los hilos cuando corren los
`atexit`, y pandas registra uno propio al importarse por primera vez: `RuntimeError: can't register atexit after
shutdown`. El revisor de PlayDoit que escuchaba 6 h sin mensajes solo leía su offset y nunca había cargado
pandas, así que 3 de cada 4 corridas no guardaban su consumo. Solo quedaba un `⚠️` en su log. Ahora
`db_meter.install` importa al arrancar todo lo que la salida necesita. La prueba corre un proceso aparte, porque
dentro de pytest pandas ya está cargado y el error no se ve. **Regla:** lo que corre en `atexit` usa solo módulos
ya importados.

**Un chequeo que lee lo mismo que el código no ve su error (17-nov-26).** El pick se fija a la hora de ESPN
cuando es más temprana (`espn_kickoffs`), y el chequeo §14 revisaba que ningún pick se guardara después de la
hora real. Lo hacía leyendo esa misma tabla. El 8-nov ESPN no emparejó Iraklis–Panathinaikos (150 min antes
de la hora de The Odds API, fuera del ±90 min): no hubo fila, el pick no se fijó y §14 tampoco vio nada. Lo
encontró la auditoría, comparando con el final de ESPN que guarda el evening (`live_scores`), que viene de otro
camino. **Regla:** un chequeo de "esto no debió pasar" toma su verdad de una fuente distinta de la que usó el
código para decidir.

**Una cuenta que deja fuera lo que falta tiene que decirlo (18-nov-26).** La noche contaba "los demás picks" con
`record`, que solo mira lo ya cobrado. Los partidos de las 18:30 de México todavía no se cobran a las 21:05, así
que el 18-nov dijo "4 ganados y 0 perdidos · +177" con 2 perdidos fuera (+77 de verdad). El número no era
falso, pero se leía como el día completo. Ahora toma el final de ESPN para lo que todavía no se cobra y cuenta
aparte lo que no tiene ni eso. **Regla:** un resumen dice cuántos le faltan, nunca solo los que ya tiene.

**Una ventana de lectura más corta que lo que cuida (8-dic-26).** `snapshot_parlays` lee los parlays guardados para
que un partido que ya va en uno fijo no entre a otro. Leía 1 día (`slot >= NOW() - 1 day`), y `slot` es la hora del
primer partido. El de 9 del sábado 12:30 UTC tenía partidos hasta el domingo 19:45; el domingo a las 12:45 ya no
estaba en la lectura, y Ajax–Utrecht y Besiktas–Samsunspor entraron también al de 3 #4. Lo vio el chequeo 25 la
misma noche. Ahora lee `STORED_DAYS` (3). La prueba usa una base falsa que sí respeta la ventana que se le pide; las
de antes devolvían todo y no podían verlo. **Regla:** una ventana de tiempo cubre lo más largo que puede durar lo
que protege (aquí, un fin de semana: 43 h), no lo normal.

**Una clave nueva del weekly no existe hasta el primer weekly (8-dic-26).** `h2h_watch` entró a `WEEKLY_KEYS` el
lunes 7 después del weekly, y cada evening decía "'h2h_watch' no existe" (error tolerado). **Regla:** una clave
nueva va en `output_checks.WEEKLY_KEYS_SINCE` con el día que entra; no es alarma hasta 9 días después.

**El aviso del respaldo dice qué le pasó al respaldo (8-dic-26).** Desde el 7-dic Understat y FotMob fallan las dos
(FotMob con 401). El aviso mostraba los 5 primeros errores, que eran los de Understat, y decía "(Understat: …)": no
se veía que el respaldo también había caído. Ahora `soccerdata_feed.error_summary` los cuenta por fuente ("Understat:
JSONDecodeError en 5 ligas; FotMob: HTTPError 401 en 5 ligas"). **Regla:** cuando hay fuente y respaldo, el aviso
nombra a las dos.

**Lo que dispara un solo servicio externo necesita respaldo (11-dic-26).** La noche del 10-dic cron-job.org no
mandó el evening de las 21:05: GitHub no recibió nada, y el closing de las 21:00 y el de las 21:30 sí llegaron. Nada
falló; el evening simplemente no corrió. El watchdog lo vio a las 26 h y avisó "EVENING SIN CORRER" todo el día
siguiente. Ese día no había picks, así que no quedó nada sin cobrar; solo faltó el resumen y el chequeo de salidas.
Ahora el closing es el respaldo: si el morning o el evening no arrancaron en los últimos 90 min a las 6:30 o a las
21:30, `heartbeat_dispatch.py` los dispara. **Regla:** un trabajo que corre una vez al día no depende de un solo
disparo; el aviso del watchdog queda para cuando fallan los dos.

**ESPN dejó de aceptar rangos de días (16-dic-26).** «Cómo juegan» pedía el scoreboard con `dates=AAAAMMDD-AAAAMMDD`.
Entre el 10 y el 16-dic ESPN empezó a contestar 400 ("Failed to get events endpoint") a cualquier rango; un día
suelto o un mes (`dates=AAAAMM`) siguen bien. Cada evening decía "no se pudo leer ninguna liga" (error tolerado) y
la tarjeta se quedó con lo del 9-dic. Ahora pide el mes, como `espn_stats`, `espn_history` y `live_scores`, y se queda
con lo de la ventana; la ventana pasó de 4 a 8 días porque por mes no cuesta más peticiones y así se pone al día si el
evening deja de correr unos días. **Regla:** con una API pública sin contrato se usa una sola forma de pedir las cosas
en todo el programa, la que ya se sabe que funciona; una prueba revisa que nadie pida un rango.

**Un número del modelo se elige midiendo, no por intuición (22-dic-26).** `DECAY_PER_DAY` había subido de 0.004 a 0.006
"para ser más sensible a la forma reciente", sin medirlo. Era al revés: en 102 mil partidos, 0.002 es mejor en ganador
y en goles, y ese solo número explicaba buena parte de la distancia a las casas. **Regla:** cada constante del modelo
lleva al lado con qué partidos se midió. Y un cambio en el ajuste no espera al weekly: `dc_params` dice con qué
memoria se hizo, el morning lo rehace si no coincide y la auditoría avisa si sigue sin coincidir (`memory_problems`).

**Una regla que junta cosas también tiene que contar lo que deja fuera (23-dic-26).** El chequeo 16 revisaba cada
parlay guardado y el 25 que ningún partido saliera dos veces; los dos en verde todo diciembre mientras 21 de 46 🎯 no
iban en ningún parlay y ganaban 17. Lo vio el dueño ("veo múltiples picks ganados pero el parlay sigue sin mostrar
nada"). **Regla:** al agrupar, filtrar o repartir, el chequeo cuenta también lo que no entró y por qué (el 29), y la
pantalla lo dice ("Espera compañía").

**Una simulación usa solo lo que se sabía a esa hora (23-dic-26).** Para los parlays nuevos, la primera cuenta decía que
quedarían fuera 2.6 de cada 100 🎯 y que desde el 7-nov habrían dejado +737. Suponía conocidos los partidos de 3 días
completos y el 🎯 **final** de cada uno. Con las corridas reales son 5 de cada 100, y con los momios de cada hora
(`odds_history`), 14 de cada 100 y +539: uno de cada cuatro 🎯 se vuelve 🎯 en la última hora. **Regla:** antes de dar
un número al dueño, repetir los partidos reales corrida por corrida con `odds_history`, no con el pick final.

**Una copia guardada no sirve si quien pide se la salta (28-dic-26).** Desde el 1-dic "Partidos" se releía solo si algo
cambiaba, con su prueba en verde. Pero la página mandaba `fresh=1` también al actualizarse sola: la prueba llamaba al
servidor sin `fresh` y nadie probaba lo que la página pide de verdad. Tres semanas después gastó 1.2 GB en dos días y
medio. **Regla:** un ahorro se prueba con las URL que manda la página (`refreshAll` corriendo en node), se mide de punta a
punta con la base real, y lo que se repite solo lleva además un tope que no dependa de que la página se porte bien.
**Y la causa se comprueba antes de decirla:** ese día se culpó a unas pestañas olvidadas, abiertas en "Parlay"; medir
cada pestaña mostró que ahí se leían 0.17 MB, y que los 19 MB por hora solo salían de "Resultados".
