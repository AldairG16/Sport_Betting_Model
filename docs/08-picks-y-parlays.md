# 08 · Picks y parlays

## Resumen

**El pick** (`src/models/program_picks.py`, tabla `program_picks`):

- Cada partido analizado tiene **un** pick: el mercado que más le gusta al programa entre todos (ganador,
  goles 1.5/2.5/3.5, ambos anotan, córners, tarjetas…), con el **momio mínimo** que debe pagar PlayDoit, en
  americano. **Nunca se esconde un pick**: los filtros solo marcan. La única excepción, pedida por el dueño
  (v2.27.0, 10-dic-26): **los picks castigados** (abajo) se guardan y se cobran igual, pero solo se ven en la
  pestaña Castigados.
- Se guarda en el morning y se **rehace en cada cierre** (cada 30 min) con los momios nuevos y la alineación
  publicada. Se guarda también el pick de antes de la alineación, para medir el cambio.
- **Queda fijo al empezar el partido** (la hora de ESPN si llega antes): el último antes del partido es el que
  cuenta y el que se cobra.
- Se cobra **al momio mínimo de PlayDoit**, apostando 50.

**El 🎯 (recomendado)**, la regla vigente desde v2.9.0 (6-nov-26), con el precio desde v2.12.1 (12-nov-26) y más
ligas desde v2.14.0 (14-nov-26):

1. Un equipo **muy favorito**: según Pinnacle gana 65 de cada 100 partidos así o más.
2. PlayDoit lo paga a **-500 o mejor** (cada pierna de parlay con bono también debe ser -500 o mejor).
3. En una liga con **pago anticipado** de PlayDoit (si va 2 goles arriba, se paga como ganada).
4. Sin **4 o más titulares habituales fuera**.
5. Fuera de una **región en pausa** por el filtro aprendido (hoy, América).
6. **Si gana menos de 70 de cada 100, su momio estimado de PlayDoit tiene que llegar al mínimo**
   (`PRICE_BAND`, `reaches_minimum`). De 70 para arriba no se exige.
7. **También el favorito de 70 de cada 100 o más en otras 12 ligas de Europa y Asia** sin pago anticipado
   (`WIDE_LEAGUES`, `WIDE_FAV`): Championship, League One y Two, las segundas de España, Italia, Alemania y
   Francia, Escocia, Noruega, Suecia, Japón y China. Ahí no se pide el precio mínimo (esa regla es del
   favorito de 65 a 70, que en esas ligas no entra). América sigue fuera. No son piernas del parlay.

**El ⭐ ("de los más firmes")** no es una regla: marca al 🎯 cuyo equipo es de los 4 grandes de su liga y viene
ganando (20 puntos o más de sus últimos 30; `firm_note`, guardada en `form_note`). El pick es el mismo con
marca o sin ella. En el historial esos favoritos ganan 81 de cada 100; el resto, 75.

**Los picks sin 🎯 son solo para seguir el partido, no para apostar** (quedan tablas con las casas: 55 de cada
100). Lo dicen la leyenda y cada tarjeta del dashboard, y cada partido en Telegram ("solo para seguir", sin
momio mínimo desde el 14-nov-26; por bloques desde el 20-nov-26, [11](11-telegram.md)).

**La marca de las bajas que pesan** (`lineup_mark`, v2.17.0, 26-nov-26): con la alineación publicada, a cualquier
equipo, favorito o no, se le marca si le faltan los titulares que metieron **un tercio o más de sus goles** en sus
últimos 15, o si de su **línea de atrás titular** (portero y defensas, por el puesto que más jugó cada uno) **faltan
o juegan en otro puesto 3 o más**. Se ve en la tarjeta del dashboard, en la pestaña Alineaciones y en Telegram
("⚠️ A Bayern le faltan Kane y Olise, que metieron 39 de cada 100 goles del equipo"). **El 🎯 se queda** (la casa
ya lo cuenta en el momio); **el pick para seguir no es que gane ese equipo** si queda otra cosa. Detalle abajo, en
"La marca de las bajas que pesan".

**El aviso "viene mal"** (`form_note`, v2.12.2, 13-nov-26): si en el partido juega un equipo grande de nombre que
viene con 15 puntos o menos de sus últimos 30 en liga, el pick lo dice ("Juventus viene mal: 15 puntos de sus
últimos 30 en liga"), con 🎯 o sin él. **Solo informa: el pick y el 🎯 no cambian** ([09](09-aprendizaje.md)).

El partido sin 🎯 dice por qué en palabras (`star_note`): "no hay favorito claro", "paga muy poco (-667)",
"esta liga no tiene pago anticipado", "le faltan 5 titulares", "paga poco para lo que gana (-278)… vale la
pena solo si PlayDoit lo paga a -260 o mejor", "no llega a muy favorito para esta liga… el 🎯 pide 70 o más".

**Los picks castigados** (`src/models/pick_punish.py`, `program_picks.punished`, v2.27.0, 10-dic-26). El dueño:
"castigar ... picks en donde tenemos más pérdidas que victorias ... que se sigan guardando y el programa siga
aprendiendo de ellos pero que ya no aparezcan en los resultados principales si no que en el dashboard aparezcan en
los castigados, y que no afecte al dinero":

- **El tipo de pick** es su mercado (Gana el local, No anotan ambos, Menos de 2.5 goles…); córners y tarjetas sin
  la línea (Menos córners, Más tarjetas).
- **Se castiga** cuando, con **10 o más cobrados** desde el 22-oct (lo mismo que cuenta Resultados, sin los de poca
  historia), lleva **más perdidas que ganadas**. **Regresa solo** cuando vuelve a tener tantas ganadas como
  perdidas: sus picks se siguen guardando y cobrando, y esos resultados cuentan en su récord.
- **El pick no cambia**: el partido sigue con el mismo pick, solo marcado `punished = TRUE`. En Próximos y Partidos
  sale "🚫 Pick castigado · ver en Castigados"; no está en Resultados, Por día, Por liga, las gráficas, el
  encabezado ni Telegram, y **su dinero no cuenta** en ninguno. La pestaña **Castigados** lo muestra con su propio
  dinero, el récord de cada tipo, cuándo entró y cuándo regresó.
- **El 🎯 nunca se castiga**: tiene su propia regla (un favorito claro casi nunca pierde más de lo que gana).
- **Todo lo que aprende de `program_picks` lo sigue leyendo** (filtro por región, vigilancias, calibración, ligas
  del parlay): solo se aparta de lo que ve el dueño.
- El snapshot calcula la lista con el récord de ese momento (`pick_punish.compute`, una consulta agregada de ~20
  filas), marca cada pick y guarda la lista (`model_state['pick_punish']`) en la misma transacción. Si no puede leer
  el récord, usa la lista de la corrida anterior. El chequeo 28 revisa que la marca y la lista cuadren
  ([12](12-auditoria-y-chequeos.md)).
- **Por qué por tipo y no por liga** (medido el 10-dic-26, semana por semana con lo que se sabía cada día): en 126
  mil picks de 2012 a 2026, castigar los tipos con más perdidas que ganadas deja lo que queda en −6.9% en vez de
  −10.0% al momio promedio; castigar ligas, entre 0 y +1.2 puntos. La mejora viene de apartar los picks que por su
  momio ganan menos de la mitad, no de que la racha siga. Con los picks reales desde el 1-nov, +467 pesos
  apostando 50 contra +128 de las ligas.
- Al instalarse salieron castigados **No anotan ambos** (33-47), **Menos de 2.5 goles** (41-51) y **Más de 3.5
  goles** (18-20): uno de cada 5 picks sin 🎯. El Empate (5-7 contando septiembre) no entra: desde el 22-oct va 1-0.

**Los parlays** (`src/models/program_parlays.py`, tabla `program_parlays`):

- Aprovechan el **bono de PlayDoit** sobre la ganancia: 3 piernas 5%, 4 = 7.5%, 5 = 10%, 6 = 15%, 7 = 20%,
  8 = 25%, 9 = 35%.
- **Ningún 🎯 fuera** (desde v2.34.0, 23-dic-26, abajo): todos los 🎯, de cualquier liga y cualquier día, van en
  un parlay.
  - **De 3 a 5 partidos** (`corrido`): en orden de hora, el primero que queda se junta con los que empiezan en
    los 3 días siguientes. Si son de 3 a 5, entran todos; con 6 o más, los 3 primeros y sigue el siguiente.
  - **De 9, sábado y domingo** (`finde9`): uno con los 9 más fuertes y, con 10 🎯 o más, otro con los 8 más
    fuertes y el décimo.
  - **Cada partido va en un solo parlay** (desde v2.21.0, 30-nov-26): si un 🎯 pierde, tumba un parlay, no varios.
    La única pareja que comparte son los dos de 9.
  - Ningún parlay **empieza** antes de las 5:00 de México; un partido de madrugada sí entra si no es el primero.
  - Queda fuera el que no tiene otros 2 en 3 días al cerrar el boleto: unos 14 de cada 100, casi todos porque se
    volvieron 🎯 en la última hora. La pestaña dice "Espera compañía".
  - Hasta el 23-dic: el parlay del día (4 a 6 el mismo día), el de un horario (3 o más juntos) y, el fin de
    semana, uno de 9 y los demás de 3. Sus tipos quedan solo para leer lo guardado.
- Cada pierna es el 🎯 de su partido. Se fija al empezar la primera pierna y se avisa una vez por Telegram.
  Desde v2.18.0 (28-nov-26) espera la alineación de los partidos de su primera hora (abajo).
- **El gemelo de otros mercados, solo para medir** (desde v2.16.0, 25-nov-26; abajo): cada parlay con bono
  tiene uno con los mismos partidos y la apuesta más segura de otro mercado. No se recomienda ni va a
  Telegram; se ve en la pestaña Parlay, comparado con su parlay con bono.

**Por lógica, solo para medir** (`src/models/logic_picks.py`, tabla `logic_picks`, v2.23.0, 8-dic-26; abajo): un
pick por partido sacado de los datos, una simulación del partido y la lógica de un especialista, **sin mirar el
mercado**. Se ve en su pestaña del dashboard con las casas al lado para comparar. **No cambia el 🎯, no entra a los
parlays y no llega a Telegram.**

**PlayDoit** no está en ninguna API. Su precio se toma como el promedio de las casas europeas (con evidencia de
que coincide: PlayDoit/promedio ≈ 1.01 en favoritos). El revisor de capturas (`playdoit_checker.py`) lee lo
que el dueño mande por Telegram; nunca se raspa PlayDoit.

<!-- detalle movido de OPERACION.md -->

**Picks del programa guardados (`src/models/program_picks.py`, tabla `program_picks`).**
Hasta v1.8.0 el pick de cada partido se calculaba al vuelo y no quedaba en ningún lado:
`upcoming_matches` se poda a los ~7 días y `model_vs_sharp` se sobrescribe. No había forma
de responder "cómo nos fue con los picks".

- **Una sola regla:** `pick()`, que el dashboard también usa vía `visibility.program_pick`.
- **Cuándo se guarda:** `snapshot_picks` corre en morning, evening y cada closing para los
  próximos 3 días, con los momios del momento. Hace upsert mientras el partido no empiece,
  así que cuenta el último pick antes del inicio.
- **Cómo se liquida:** `resolve_picks`, en "Shadow results" del evening, con la misma
  función que las apuestas. Es a 1u al momio estimado de PlayDoit (`playdoit_odds`: el
  promedio de las casas por `playdoit_ratio`). "Ambos anotan" no tiene promedio de casas:
  cuenta en ganados y perdidos pero no en unidades.
- **Chequeo:** el chequeo diario de salidas también re-liquida esta tabla.
- **Picks reconstruidos** (`backfill_picks`, `source = 'reconstruido'`, 22-oct-2026). Con lo
  que había ANTES de cada partido (la predicción de `model_vs_sharp` y las fotos de
  `odds_history`) se aplica la regla de hoy a los partidos ya jugados, sin mirar el resultado.
  - Solo toca partidos ya jugados, y solo los que no tienen pick (con `overwrite=True`, todos:
    para pisar los de una regla vieja).
  - Hasta el 21-oct `model_vs_sharp` solo guardaba el 1X2.
  - Hay precio de PlayDoit desde el 12-oct, cuando `odds_history` empezó a guardar el
    promedio de las casas.

**La regla del pick (v2.1, 22-oct-2026): una apuesta real entre todos los mercados.**

- **Por qué cambió:** el dueño, sobre los partidos de Champions: "no siempre es gana local o
  gana visitante… ambos anotan o 2.5 goles o 3.5, también están los córners o tarjetas", y que
  el pick sea "lo más real para ver las tendencias". La regla vieja (el resultado del 1X2 donde
  más se separaba del mercado) perdió: 155 de 452, −38.85u. Mientras más se separaba, peor:
  - 3-5 pts: 49% contra 44% que esperaba el mercado;
  - más de 20 pts: 25% contra 28%.
- **Candidatos** (`program_picks.candidates`), cada uno con precio real:
  - ganador: Pinnacle sin margen; PlayDoit = promedio de las casas;
  - más/menos 2.5: promedio de las casas;
  - más/menos 1.5 o 3.5, cuando esa es la línea principal de Pinnacle. Sale de la matriz de
    marcadores del programa: sus goles esperados, escalados a su mismo más de 2.5 y
    repartidos en su mismo 1X2 (`goals_matrix`);
  - ambos anotan;
  - córners y tarjetas en la línea de la API, con `props_fair`.
  - Donde solo hay mejor momio, PlayDoit se estima × `TWO_WAY_AVG_RATIO` (0.96: el promedio
    de las casas sobre el mejor momio en más/menos 2.5, medido el 22-oct).
- **Elección** (`choose`): entre los que cumplen todo, el de mayor diferencia.
  - El programa lo cree: su favorito del 1X2, o 50% o más en un mercado de dos.
  - Diferencia con el mercado de 3 a 8 pts (`MIN_GAP`, `MAX_GAP`).
  - Momio de PlayDoit entre 1.40 y 3.80.
  - El mercado no se movió 3 pts o más en contra desde que el programa analizó el partido
    (`MOVED_AGAINST`; foto de `odds_history` de antes de `created_at`). En el Bayern–Arsenal
    del 21-oct, Pinnacle pasó de 46% a 40% por la rotación; el programa no usa alineaciones.
  - **El ganador no trae 4+ titulares habituales fuera** (v2.5.0, 26-oct-2026). El dueño:
    "ponemos los picks mucho antes de que la lista de alineaciones esté lista… no es correcto
    poner que un equipo ganará cuando no tiene a jugadores importantes o sale con equipo
    suplente".
    - El closing guarda la alineación de ESPN (paso "Alineaciones publicadas", ~1 h antes) y
      DESPUÉS recalcula el pick ("Picks del programa"); el aviso de alineación sale al final
      ("Alertas de alineación") con ese pick.
    - `lineup_check`: si al ganador le faltan 4+ titulares habituales (`TRIGGER_MISSING`, el
      umbral de las alertas), su motivo es `WEAKENED` ("Alineación: a X le faltan N titulares
      habituales (…)"). El pick pasa a lo mejor que quede de lo que el programa cree; solo si no
      queda nada sigue siendo ese ganador, con el motivo, nunca 🎯.
    - `program_picks.lineup`: NULL = el pick todavía no vio la alineación; "confirmada" (y
      quién trae 4+ fuera) = se recalculó con ella. Lo que se mide es el último pick.
    - **¿Los cambios con la alineación ayudan o estorban? (v2.8.0, 5-nov-2026).** El dueño: "mide
      si los cambios por alineación ayudan o estorban".
      - Medido a mano el 4-nov con lo que había (`prev_label`, solo el último cambio de cada
        partido, sin momio del pick de antes en 1.5/3.5, córners y tarjetas): 34 cambios en la
        última hora del 1 al 4 de nov. En aciertos, empate (15 → 17). En los 🎯, −5.4u → +2.0u:
        los 5 "mismo pick, quitó la 🎯" perdieron y 4 "🎯 → otro sin 🎯" habrían ganado
        (−3.7u). La regla de 4+ fuera no causó ningún cambio: todos venían del mercado de la
        última hora, que ya incorporó la alineación. ~1.7 desviaciones: no decide.
      - Desde v2.8.0, la primera vez que el pick ve la alineación (`lineup` pasa de NULL a
        "confirmada…") el upsert guarda el pick que había, tal cual (`pre_lineup_label`,
        `pre_lineup_market`, `pre_lineup_star`, `pre_lineup_odds` = su momio de PlayDoit de ese
        momento, `pre_lineup_at`). Una sola vez: si la alineación no se pudo leer y vuelve, no
        se pisa. La reconstrucción (`backfill_picks`) no lo toca.
      - `resolve_picks` lo liquida igual que el pick (`_resolve_pre_lineup`: misma función,
        stake 1; sin momio, el resultado cuenta y las unidades no) en `pre_lineup_result` /
        `pre_lineup_profit`.
      - El reporte semanal de Telegram trae "CAMBIOS CON LA ALINEACIÓN"
        (`src/models/lineup_changes.py`): de la semana y acumulado, aciertos de los que
        cambiaron y lo que dejaron los 🎯 de antes contra los de después (lo que se apuesta;
        sin 🎯 = 0). Veredicto con 20+ cambios con algún 🎯 y ±2 desviaciones: "AYUDAN",
        "ESTORBAN" o "sin diferencia clara"; antes, cuántos faltan. Solo mide: no cambia el pick.
    - Por qué 4: contra el cierre, el rival del equipo debilitado gana +2.6 pt con 4 fuera y
      +8.2 con 5+ (4,389 partidos, 20-oct), y el programa ni siquiera ve la rotación.
    - Medido el 26-oct: en 415 picks a que gana un equipo (desde septiembre) los de 4+ fuera
      salieron 23/41 (+0.78u), igual que el resto; la muestra es chica. En los últimos 4 días
      bloquea al ganador en 9 de 173 partidos con alineación (Stuttgart, Besiktas, Benfica,
      Leipzig, Palmeiras…), y uno era 🎯 (Palmeiras–Bragantino).
    - Dashboard: 📋 el pick ya vio la alineación; ⏳ todavía no (sale ~1 h antes: para
      apostar, esperar ese pick); "· sin alineación" en las ligas que ESPN no cubre
      (`espn_leagues`), donde el pick nunca la ve.
    - **La marca de las bajas que pesan (v2.17.0, 26-nov-2026).** El dueño, después de que el PSG y el
      Bayern perdieran sin sus delanteros: "cada jugador tiene diferente peso en el equipo… analiza eso", y
      después "imagina que ahora es la defensa la que no esta disponible o se movio". Eligió (2): marcar a
      cualquier equipo y cambiar solo el pick para seguir; la regla de 4+ fuera se queda y se mide (3).
      - `lineup_alerts.absences` (con la posición de hoy) y `mark_text`. Ataque: los titulares habituales que
        faltan metieron un tercio o más (`WEIGHT_SHARE`) de los goles del equipo en sus últimos 15 (con 5+
        goles, `MIN_TEAM_GOALS`; goles de `lineups.goals`, sin asistencias). Defensa: de su línea de atrás
        titular (`BACK_POS`: portero y defensas, por el puesto que más jugó, `usual_pos`) faltan o juegan en
        otro puesto 3 o más (`BACK_CHANGED`). La posición sale de ESPN (`lineups.positions`; la historia la
        llena `espn_lineups.fill_positions` en el weekly). Sin posiciones en su historia, la defensa no se juzga.
      - `program_picks.lineup_marks` → `lineup_view` (weak, nota, marcas) → `decide(..., soft=)`: el favorito
        fuerte marcado sigue siendo 🎯; en los demás, `choose` evita al ganador marcado como a uno de 4+
        (si no queda otra cosa, se ve con la marca de motivo). Parlays: la pierna no cambia.
      - Medido el 26-nov en 66,292 equipo-partidos de ESPN 2019-26 contra el cierre de Pinnacle (`h7_defense`):
        nada de esto le gana al momio. Faltan los que meten un tercio de los goles: −0.1 pts; 2+ defensas
        fuera: −0.9; portero fuera: −1.0; un defensa en otro puesto: +0.4; a los favoritos de 65+ sin 2
        defensas la casa los castiga de más (+4.7). Con 2 cambios atrás marcaría a 1 de cada 5 equipos
        (rotación normal); con 3, al 3.6%. Ataque o defensa: ~12% de los equipo-partidos.
      - En vivo (desde el 22-oct, solo ataque, 1/3): 97 equipos marcados de más además de los de 4+; de
        haber quitado el 🎯, se iban 7 y 6 ganaron (Rennes, Fortuna Sittard, Dortmund sin Guirassy, Paris FC,
        Galatasaray sin Osimhen, Bodø/Glimt; perdió Inter Miami sin Messi). Por eso no lo quita.
      - El reporte semanal ("CAMBIOS CON LA ALINEACIÓN") dice cuántos 🎯 quitó la regla de 4+ y cómo salía
        el de antes, y cuántos picks para seguir cambió la marca.
  - Si es un partido entre ligas distintas (`CROSS_LEAGUE`: Champions, Europa League…), el
    análisis tiene que traer el ajuste por fuerza de liga (`model_vs_sharp.league_factor` no
    NULL; [07](07-modelo.md), "Fuerza de liga"). Sin él el programa sobrevalora a quien golea en una liga débil:
    Viking mete 2.3 por partido en Noruega y Aston Villa 1.6 en la Premier. Las copas de
    América (Libertadores, Sudamericana, Concacaf) nunca pasan la regla: ClubElo es solo Europa.
- **Pick en todos los partidos (v2.2, 22-oct-2026).** El dueño: "quiero que todos tengan picks
  no importa si se perdió o ganó, quiero saber para dónde tiende tu aprendizaje". La regla de
  arriba ya no esconde el pick, lo marca:
  - lo que pasa la regla es el pick 🎯 (`reason` NULL);
  - si nada la pasa, el pick es, de lo que el programa cree, donde más se separa del mercado,
    guardado con el motivo por el que no pasa (`reason`);
  - sin momios del 1X2 (antes del 12-oct `odds_history` no tiene Pinnacle ni promedio), el 1X2
    contra el Pinnacle de `model_vs_sharp`, sin precio: cuenta acierto, no unidades;
  - solo un partido que el programa no analizó (sin fila en `model_vs_sharp`) se queda sin pick.
  - **El motivo se ve escrito** (v2.4.1, 24-oct-2026), no solo al pasar el mouse: "Sin análisis
    · poca historia" (K-League y ascendidos con menos de 15 partidos), "Sin pick · sin momio
    en rango"… El dueño veía los partidos de la K-League vacíos sin saber por qué.
  - **Pick aunque haya poca historia** (v2.4.2, 24-oct-2026; el dueño: "aunque tenga poca
    historia o no cumpla, yo quiero ver el pick, con una breve descripción").
    - **Cuándo aplica:** un equipo con menos de 5 partidos en la base, o Dixon-Coles por debajo
      del 50% (algún equipo con menos de 15 partidos).
    - **Qué hace:** el partido se analiza igual y se guarda marcado
      (`model_vs_sharp.low_history`, con el motivo). Su pick se ve, nunca 🎯, con el motivo
      `LOW_HISTORY` ("Poca historia para apostar: …").
    - **Qué no hace:** no apuesta, no entra a la sombra ni a las propuestas, no aprende el sesgo
      (`side_bias.LEARNABLE`), no cuenta en la auditoría ni en los aciertos del dashboard.
    - Sin ninguna historia (sin forma) no hay análisis ni pick.
  - **Cada pick que no pasa la regla dice por qué, corto, a la vista:** "⚠️ poca historia",
    "sin ventaja", "muy lejos del mercado", "el mercado se movió en contra", "sin momio en
    rango".
  - **Los partidos que ya empezaron salen en Anteriores** con su pick y ⏳ en el marcador, hasta
    que el marcador llega en la corrida de la noche. Antes los de hoy no estaban ni en Próximos
    (ya empezaron) ni en Anteriores (sin marcador): el 24-oct el dueño no veía ninguno de los 19
    partidos de las 5 grandes, aunque todos tenían su pick guardado. Un partido reprogramado (con
    pick en una fecha posterior) no sale como empezado en la fecha vieja (v2.4.3).
  - **Marcadores del día (v2.4.4, 24-oct-2026).** El dueño: "también quiero ver si se ganó o
    perdió".
    - Cada closing (paso "Marcadores del día (ESPN)", `src/features/live_scores.py`) lee de
      ESPN, gratis, el marcador de los partidos del sistema que empezaron en las últimas 6 h, con
      córners y tarjetas. Lo guarda en `live_scores`, aparte: `matches` y la liquidación oficial
      no cambian. El emparejamiento es el estricto de las alineaciones.
    - Desde v2.8.0 también guarda la hora de inicio de ESPN de lo que empieza en las próximas
      6 h, emparejada a ±6 h desde el 17-nov-26 (`espn_kickoffs`): el pick y el parlay quedan fijos a la más temprana ([16](16-lecciones-cuotas-y-creditos.md), "La hora de
      The Odds API puede venir tarde").
    - Desde el 30-nov-26 (`program_picks.played_by_espn`, dentro de `started_early`) también queda
      fijo el partido que ESPN ya da en juego o terminado (`live_scores`, 'live' o 'final') hasta
      `PLAYED_WINDOW_H` (36 h) antes de la hora del sistema: The Odds API tuvo Instituto vs River
      Plate a las 15:00 UTC del 29-nov, se jugó a las 01:00 (0-1) y el pick se rehizo a las 14:32
      con el partido terminado, 14 h fuera de los ±6 h de `espn_kickoffs`. Un pospuesto no cuenta.
    - En Anteriores se ve el marcador ("● 67'" en juego, "final" al terminar). Con el final, el
      pick sale ✅ o ❌ con la misma regla de liquidación (`provisional_result` →
      `save_bets.resolve_market`), al momio estimado de PlayDoit.
    - Es provisional: no cuenta en los totales hasta que la corrida de la noche lo confirma.
    - **También con el marcador oficial (v2.5.4, 3-nov-2026).** El dueño: "¿por qué todavía no
      tenemos ni tarjetas ni algunos resultados?". El evening carga el marcador oficial, pero el
      pick se liquida después:
      - los que empiezan pasada la medianoche UTC (liquidación con 3 h de margen), en el reintento
        de las 06:00 UTC;
      - córners y tarjetas de las ligas grandes, cuando football-data los publica (1-3 días).

      Mientras, salía ⏳ con el final ya en la tabla (5 picks el 2-nov). Ahora un pick sin liquidar
      con su partido en `matches` sale ✅ o ❌ provisional con el marcador oficial y los córners y
      tarjetas de `matches` o, donde faltan, de ESPN (`board._final_of` → `_provisional`, la misma
      regla: roja = 1, córners 0-0 = sin dato). Sin el dato de su mercado sigue ⏳. Tampoco cuenta
      en los totales ni en Ganadas y perdidas hasta que se liquida.
    - **Córners y tarjetas de los partidos pasados (v2.5.1, 26-oct-2026).** El dueño: "¿por qué solo
      los de hoy tienen tarjetas y córners y los de ayer no? ni los del pasado".
      - `matches` no los trae en MLS, Liga MX, Argentina, Brasil, Noruega, Suecia, Japón, China ni
        Champions (football-data no los publica), y en las ligas grandes llegan días después.
      - `live_scores.backfill_finals`: el final de ESPN (marcador, córners, tarjetas) de lo jugado,
        con los nombres de `matches` (`system_names`, ±1 día, estricto; sin su partido no se
        guarda). El evening lo repasa (paso "Córners y tarjetas (ESPN)", últimos 3 días, después
        de "Fetch results"); la primera carga fue desde el 29-ago (1,350 partidos).
      - El dashboard los usa donde `matches` no los tiene (`board.fill_from_espn`: mismo partido
        ±1 día y mismo marcador) en Anteriores, Equipos y el detalle del partido
        (`merge_history(fill=…)`, solo completa, nunca suma partidos). `matches` no cambia: el
        modelo y la liquidación siguen igual.
      - Validado el 26-oct: 0 marcadores distintos del oficial en 1,318; contra football-data,
        córners iguales en 95% de 586 partidos y tarjetas en 83% (ESPN suele contar una más:
        64 de 101 diferencias son +1). Desde septiembre: con córners de 1,073 a 1,798 de 2,113
        partidos; quedan sin ellos las selecciones y la K-League (ESPN no las cubre) y los que
        ESPN publica con 0-0 en córners (hueco de la fuente).
    - **Lo vigila el chequeo diario de salidas** (sección 7, `output_checks.live_score_mismatches`):
      un marcador final de ESPN distinto del oficial del mismo partido es ERROR, porque sería un
      emparejamiento o un dato malo. Al 26-oct coincidían los 139 que ya tenían oficial.
    - El 24-oct se emparejaron los 59 partidos que habían empezado.
  - **Una consulta que falla no deja la página a medias (v2.4.5, 25-oct-2026).** La consulta de
    los picks falló (la base tardó, por la VPN de la PC) y Anteriores salió con todos los
    partidos "Sin análisis" y los totales de picks en "—", sin avisar; además se guardó así en
    la caché 5 minutos.
    - Ahora `_q` reintenta una vez un error de conexión.
    - Si falla igual, toda la respuesta dice "No se pudieron leer todos los datos… recarga"
      (`_partial_is_an_error`) y no se guarda en la caché.
    - Las tablas que pueden no existir todavía van con `optional=True` (`live_scores`,
      `weekly_narrative`).
    - Lo vigila `tests/test_dashboard_db_down.py`: recorre todos los endpoints de datos con cada
      consulta fallando. Ninguno puede contestar ok con datos vacíos ni tronar con un 500. La
      clase entera queda vigilada, no solo la pantalla donde apareció.
  - **Lo que vio el programa (v2.4.6, 26-oct-2026).** El dueño dudó del pick de LAFC vs LA Galaxy
    (gana el local, terminó 2-2): "yo hubiera propuesto ambos anotan".
    - El detalle de cada partido muestra todos los mercados que el programa pesó
      (`program_picks.market_view`, los mismos candidatos que el pick): programa, mercado sin
      margen y diferencia, con el pick marcado.
    - En ese partido: local +6.1 (el pick); ambos anotan −4.4 y más de 2.5 −4.6. El programa
      veía menos goles que el mercado y solo propone donde ve más.
    - Medido el 26-oct en 140 picks jugados desde el 22-oct:
      - 🎯 ganador 16/26 (+6.7u), el tipo que mejor va;
      - 🎯 ambos anotan 19/31 (+1.4u);
      - 🎯 goles 11/25 (−5.8u), el más débil. En 153 partidos el mercado predice los goles
        mejor que el programa, y la forma de los últimos 5 sola predice peor que los dos.
  - **Líneas 1.5 y 3.5 y el momio mínimo en la vista de mercados (v2.5.2, 26-oct-2026).** El
    dueño, sobre Flamengo vs Atlético-MG: "también se deben valorar el 2.5, ambos anotan o el
    menos 3.5".
    - `program_picks.estimated_lines`: más y menos de 1.5 y 3.5 cuando no tienen momio real
      (la línea principal de Pinnacle sí lo tiene). El programa, con su matriz de marcadores
      (`goals_matrix`, la misma de los picks); el mercado, estimado de su más/menos 2.5 sin
      margen (Poisson con el mismo más de 2.5, `_market_goals_lambda`). Se marcan con * y no
      entran al pick: sin precio real no se puede saber si PlayDoit paga.
    - Cada fila donde el programa ve más que el mercado trae el momio mínimo de PlayDoit
      (`min_american`, el mismo margen de 2 pt), para valorar cualquier mercado, no solo el pick.
    - En ese partido: menos de 3.5, programa 76% contra 62% estimado (+14 pt, PlayDoit −147 o
      más); terminó con 3 goles al medio tiempo.
    - Por qué no se compran las líneas alternativas de goles (`alternate_totals`, +1 crédito
      por evento enriquecido): el 26-oct quedaban ~1,350 créditos para 5 días (el presupuesto
      llega al 1-nov con la reserva de 600). Se puede reconsiderar con el plan renovado.
  - **Más de 2.5 y ambos anotan por equipo (v2.5.0, 26-oct-2026).** El resumen de cada equipo
    en el detalle dice en cuántos de sus últimos 5 hubo más de 2.5 y ambos anotaron. El dueño
    dudó del "más de 2.5" de Unión vs Estudiantes ("hay demasiados partidos donde no meten
    gol"), y en los últimos 5 eran 3 de 5 en cada uno (7 de 10 y 6 de 10 en los últimos 10).
    El programa veía 51% (48% crudo + 3 pt del sesgo de goles de América, donde el modelo
    queda 4.3 pt abajo del mercado en Argentina y en 52 partidos salió 42% contra 37.5% del
    programa) y el mercado 43%.
  - **Ángulo de goles (v2.4.7, 26-oct-2026).** Si alguno recibe 2+ goles por partido en sus
    últimos 5 oficiales (4+ partidos), el detalle lo dice (`match_detail.goals_angle`):
    - lo que ve el programa en más de 2.5 y ambos anotan contra el mercado;
    - **alternativa de goles** solo si el programa la cree (50%+) y ve 3+ pt más que el mercado,
      el mismo umbral del pick; si ya es el pick, lo dice;
    - si no, que el mercado ya cuenta con esos goles;
    - abajo, lo que midió el buscador del lunes sobre esa situación (`_goals_evidence`, lee
      `model_state/edge_finder`; sin reporte nuevo no sale la línea).
    - No cambia el pick: la regla sola pierde (arriba). LAFC vs LA Galaxy (2-2): la Galaxy
      recibía 2.4, el mercado daba más de 2.5 al 67% y el programa 63%, sin alternativa.
  - Al 22-oct: 461 partidos jugados con pick (antes 24); 24 pasan la regla; 246 sin precio.
- **Nombres en pantalla** (`dashboard/display.team_name`, solo para mostrar; la clave sigue en
  minúsculas): las siglas van en `_UPPER_WORDS` y la primera palabra siempre con mayúscula. El
  26-oct salían "la Galaxy", "Lafc", "Aik", "Psv Eindhoven", "Malmo Ff". Telegram usa la misma
  función (aviso de alineación, títulos de partido y doble oportunidad), no `.title()`.
- **Tiros al arco** no tiene precio en ninguna fuente: no es pick.
- **El dashboard muestra el pick guardado** (`visibility.saved_pick`), no lo recalcula: lo que
  se ve es lo que se mide. 🎯 marca los que pasan la regla; el motivo de los demás va en el
  tooltip. En Anteriores, los totales de todos los picks y de los 🎯; en Gráficas, unidades y
  acierto por tipo de apuesta (solo del modelo corregido) y la línea de unidades de los 🎯.

---

**Pestaña "Parlay" (v2.6.0, 3-nov-26).** El dueño: "quiero agregar la función parley, donde seleccione
los partidos más seguros, de las mejores ligas, de los que más se ganan y los agrupe en una pestaña".

- **Lo que eligió:**
  - mejores ligas = donde más ganan los picks: unidades a favor desde el modelo corregido (22-oct) con
    10 picks liquidados o más (`program_parlays.winning_leagues`, sin los de poca historia). La lista se
    actualiza sola;
  - de cada partido, la apuesta más segura aunque no sea el pick;
  - un botón de 2, 3 o 4 partidos (empieza en 3).
- **La regla** (`src/models/program_parlays.py`):
  - segura = la probabilidad más baja entre el programa y el mercado sin margen, 55% o más
    (`MIN_SAFE`);
  - entre los mismos candidatos con momio real del pick (`_candidates_of`: 1X2, 2.5, 1.5/3.5 reales,
    ambos anotan, córners, tarjetas), al momio estimado de PlayDoit, que pague −400 o mejor
    (`MIN_LEG_ODDS` 1.25). Sin piso, la más segura sería un más de 1.5 a −1400 que no suma nada:
    Galatasaray–Stuttgart del 3-nov pagaba 1.07;
  - fuera: poca historia, análisis que ya no valen, partidos entre ligas sin el ajuste de ClubElo y
    el ganador al que le faltan 4+ titulares (`lineup_check`);
  - por horario (v2.7.0, abajo), las 4 más seguras (una por partido) con su `rank`. El parlay de k
    son las k primeras.
- **Cuándo se guarda:** `snapshot_parlays` corre en el paso "Picks del programa" (morning, evening,
  cada closing), justo después de `snapshot_picks`. Tabla `program_parlays`, una fila por pierna,
  `UNIQUE (slot, rank)` (`slot` = la hora UTC del primer partido del horario).
  - Mientras no empieza su primer partido, el parlay es un borrador: los borradores (sin resultado y
    `slot` después de ahora + 5 min) se borran y se vuelven a escribir enteros.
  - Desde 5 min antes de su primer partido queda fijo: es la apuesta que se pudo hacer. Sus partidos
    no entran a otro horario (`exclude`).
  - Para saber cuáles ya están fijos lee los parlays guardados de los últimos `STORED_DAYS` días (4 desde
    v2.34.0: un corrido llega a 3 días de su primer partido).
    Hasta el 8-dic-26 leía 1 día: el de 9 del sábado 12:30 UTC se olvidaba el domingo a las 12:45,
    y Ajax–Utrecht y Besiktas–Samsunspor (domingo) entraron también al de 3 #4 (chequeo 25). Un fin
    de semana dura hasta 43 h (sábado 5:00 de México a lunes 6:00 UTC).
  - Si ninguna liga va ganando, los borradores se borran.
- **Un parlay por horario (v2.7.0, 4-nov-26).** El dueño: "en los parlays necesito que se tomen en
  cuenta ya que se hagan las alineaciones… si son al mismo horario sería mejor porque las
  alineaciones ya estarían para todos los picks del parlay". Antes era uno por día y quedaba fijo 5
  min antes de su primer partido: el del 6-nov juntaba 12:00, 13:00 y 21:00, y el de las 21:00 se
  elegía 9 horas antes de su alineación. Eligió (1a, 2a, 3a):
  - mismo horario = los partidos que empiezan hasta 30 min después del primero (`BLOCK_MINUTES`,
    `blocks_of`: cada horario arranca con el primer partido que queda). Un horario con un solo
    partido no es parlay (`MIN_BLOCK_LEGS` 2);
  - un parlay por cada horario, con su récord;
  - aviso de Telegram cuando el parlay ya vio las alineaciones de todos (abajo).
  - Por qué alcanza: el closing (cada 30 min) guarda la alineación de ESPN de 80 a 5 min antes de cada
    partido ("Alineaciones publicadas") y después rehace picks y parlays con ella. En el último
    snapshot antes de fijarse, los partidos de 30 min después ya tienen la suya. Medido el 4-nov: el
    último pick con alineación se calculó entre 6 y 33 min antes del partido (casi siempre ~28).
  - Lo que cuesta: menos parlays grandes. De las piernas que cumplían del 28-oct al 7-nov (9 días),
    un horario juntaba 2+ partidos 7 días, 3+ en 3 y 4 en 1 (uno por día juntaba 4 casi siempre).
    Hora exacta en vez de 30 min: 6, 1 y 0.
  - Migración: `_ensure` agrega `slot` una vez (sin la columna). Lo guardado toma como horario el
    primer partido de su día, y `UNIQUE (day, rank)` pasa a `UNIQUE (slot, rank)`.
- **Aviso "Parlay listo" (v2.7.0, `src/models/parlay_alerts.py`):** paso "Parlay listo (Telegram)"
  del closing, después de "Partidos de hoy".
  - Listo = todas sus piernas se eligieron con la alineación (`lineup` "confirmada…") o su liga no
    la tiene en ESPN (`espn_leagues`; ahí nunca llega y esperarla dejaría el parlay sin aviso).
  - Manda los partidos (de la más segura a la menos), lo que paga el de 2, 3 y 4 en americano, la
    probabilidad de que salgan todas y "queda fijo a las HH:MM".
  - Una vez por parlay; otra ("🔄 Cambió el parlay") si cambia antes de quedar fijo. Estado en
    `model_state` 'telegram_parlays' ({horario: partidos y apuestas avisados}, se olvida a los 2
    días).
  - Si Telegram falla, error y se reintenta en el siguiente closing.
  - El parlay que nunca junta todas sus alineaciones antes de fijarse no avisa; la pestaña lo marca
    ⏳.
- **Cómo se liquida:** `resolve_parlays`, en "Shadow results", con la misma función que los picks
  (`plan_shadow_resolutions`, stake 1 al momio de PlayDoit).
  - Una pierna sin datos a los 10 días, o de un partido reprogramado (`rescheduled.VOID_SQL`), queda
    `stale` y se anula: el parlay sigue con las demás.
  - El chequeo diario la revisa como a los picks (sección 1, la liquidación contra el cálculo
    independiente; sección 3, las piernas atoradas).
- **Dashboard** (`/api/board/parlay`, `dashboard/parlay.py`):
  - los parlays de hoy y de los próximos días, uno por horario ("Parlay de las 19:00"): las piernas
    por hora, con su momio americano y 📋 (vio la alineación) o ⏳; en gris las que entran solo en uno
    más grande;
  - lo que paga, la probabilidad de que salgan todas (programa y mercado) y "📋 ya vio las
    alineaciones de todos · queda fijo a las HH:MM", "⏳ esperando alineaciones (falta 1 de 2) ·
    puede cambiar hasta las HH:MM" o "🔒 ya empezó";
  - el historial del tamaño elegido: solo los horarios que tenían las k piernas y ya liquidados, más
    cuántas piernas salieron;
  - las ligas que entran hoy, con sus unidades.
  - Como en Anteriores, una pierna con el marcador final (ESPN o `matches`) sale ✅/❌ provisional y
    el parlay no cuenta hasta la liquidación.
- **No hay días reconstruidos:** `odds_history` no guarda las líneas 1.5/3.5 ni córners y tarjetas,
  así que la regla saldría otra. El historial empieza el 3-nov.
- **Medido antes de hacerlo (3-nov):**
  - con los picks de cada partido (no la apuesta más segura) y 3 piernas, en las ligas que iban
    ganando habría salido parlay 7 de 12 días, 5 ganados (+8u); en las ligas grandes, 9 días con 2
    ganados (−1.8u). Muestra chica;
  - con la regla final, ensayada sobre el 28-oct al 2-nov con los últimos momios guardados en
    `upcoming_matches`: salieron 16 de 23 piernas (70%; el mercado esperaba ~67%). El de 2 ganó 2
    de 6 días (−2.0u), el de 3 ganó 1 de 6 (−3.3u) y el de 4 ganó 1 de 5 (−1.2u).
  - Los partidos de 60%+ apostados sueltos dejaron −3.4%, y el parlay multiplica el margen de cada
    pierna. Por eso se guarda y se mide: el historial de la pestaña dice si estas apuestas seguras de
    verdad salen.

**Parlay con bono y 🎯 de favoritos fuertes (v2.9.0, 6-nov-26).** El dueño: "necesito que encuentres
mejoras al sistema en donde sí podamos tener una ventaja ante el mercado". Lo que se encontró (todo de
solo lectura antes de tocar código):

- **Lo que PlayDoit ofrece**, revisado por la extensión de Claude en el navegador del dueño, sin apostar
  (5-nov):
  - un bono de parlay que solo se ve en el boleto: 3 selecciones 5%, 4 7.5%, 5 10%, 6 15%, 7 20%, 8 25%,
    9 35% (la barra llega a 40%), **sobre la ganancia**, cada selección a −500 o más largo;
  - "Pago Anticipado Futbol – 2 Goles de Ventaja" (etiqueta "PA"): si el equipo va 2 goles arriba en
    cualquier momento, la apuesta se paga ganada. Solo 1X2 a 90 min, antes del partido, en sencillas,
    parlays y "Crear apuesta"; no al empate. Salió en Premier, LaLiga, Serie A, Bundesliga, Ligue 1,
    Eredivisie, Portugal, Turquía, Bélgica, Grecia y Champions; **no** en Escocia. La Europa League no se
    pudo revisar y el sistema no la baja;
  - lo que no sirve: empate + menos 2.5 del mismo partido solo entra como "Crea tu apuesta" o "1x2 y
    total", con el momio ya corregido (−2% a −17% contra lo justo); el súper pago anticipado de 1 gol
    (solo México) es otro mercado con su propio momio (−4% a −11%); los momios mejorados son casi todos
    combinadas con jugadores y córners, y los de goles pierden aun mejorados (−4% a −21%).
- **El precio de PlayDoit**, medido por primera vez: en 13 favoritos paga ≈ 1% más que el promedio de las
  casas; empates igual; menos 2.5 ≈ 2% menos.
- **El sesgo del favorito:** Pinnacle sin margen (proporcional) subestima a los de 65%+ por 2.5-4 pts en
  los tres periodos (Europa 1ª división, 77.1% contra 74.3%, n=11,596); en vivo desde el 12-oct, 77.8%
  contra 73.1% (n=108). Al precio promedio quedan ≈ 0%; los momios altos pierden 10-17%.
- **El historial del parlay** (`historical_odds` 2012-2026, ligas con pago anticipado, precio = promedio,
  combinaciones al azar de cada semana; los partidos de una misma semana son independientes, verificado):
  con pago anticipado el de 4 deja +17%, el de 5 +21% y el de 6 +33%, positivo en 2012-17, 2018-22 y
  2023-26 (el más flojo); si PlayDoit pagara 3% menos que el promedio, +4% a +10%. Pega 34%, 26% y 20%.
  Hacen falta ~100 parlays para verlo en resultados reales.

Lo que eligió el dueño (1b, 2c, 3a, 4a):

- **El 🎯** (`program_picks.strong_favourite`, `decide`): solo el ganador de 65%+ en Pinnacle sin margen
  (`STRONG_FAV`) en una liga con pago anticipado (`early_payout.PA_LEAGUES`), con momio de PlayDoit de
  −500 o más largo (`MIN_FAV_ODDS` 1.20) y sin 4+ titulares fuera. En esos partidos el pick es ese
  favorito. Los demás siguen mostrando su pick, sin 🎯 (`NOT_STRONG`, o el motivo que ya tenían); el 🎯
  de goles y el del modelo se acaban. El mínimo de PlayDoit del favorito sale del mercado:
  1 / (Pinnacle + 3.5 pts) (`FAV_EDGE`: el sesgo más el pago anticipado; ≈ el promedio de las casas).
- **El precio, 12-nov-2026 (v2.12.1).** El dueño eligió (1a) que el favorito de 65 a 70 lleve 🎯 solo
  si su momio estimado llega al mínimo. `strong_favourite` devuelve None cuando no llega, así que el
  partido muestra el pick de siempre sin 🎯 (`choose`), su nota dice los dos momios (`STAR_LOW_PRICE`) y
  tampoco es pierna de parlay (`strong_leg` usa la misma función: la pierna sigue siendo el 🎯 de su
  partido, chequeo 18). La cuenta es la del `value` guardado (momio americano redondeado), así que un 🎯
  de menos de 70 siempre trae `value` en verdadero.
  - **Por qué:** en el historial (ligas con pago anticipado, 2012-26, precio promedio) el de 65 a 70 que
    no llegaba al mínimo perdió 6.8 por cada 100 apostados (841 partidos; −10.2, −3.6 y −8.3 en las tres
    épocas), ~−4 con el pago anticipado; el que sí llegaba dejó +0.5 (~+3). De 70 a 80 no hay diferencia
    (+2.2 contra +1.7), por eso ahí no se exige. Detalle y simulación en [09](09-aprendizaje.md).
- **La tolerancia de 1%, 30-nov-2026.** El dueño eligió (J1) que al favorito de 65 a 70 le pueda faltar hasta
  1% para llegar al mínimo (`PRICE_TOLERANCE`; `favourite_min_us` y `reaches_minimum` la llevan, y el mínimo
  que se ve en el dashboard y en Telegram ya es ese: para 68.7 de cada 100, −270 en vez de −260; con
  `tolerance=0`, el de antes). Los parlays la siguen (misma función).
  - **Por qué:** en el historial (2,921 favoritos de 65 a 70) el que se quedaba corto por menos de 1%
    ganó 73 de cada 100 cuando Pinnacle decía 67.4 y dejó +2.6 de cada 100, como el que llegaba (+0.5);
    el que se quedaba corto por más perdió 13.6 (n=485), en las tres épocas. Por cada 1% más que le falta,
    deja unos 3 de cada 100 menos (en las tres épocas). Con 1% de tolerancia la regla deja +0.8 (+0.8,
    +1.7, −0.7) contra +0.5, con 23 🎯 de 65 a 70 más por año; con 2% ya pierde (−0.5).
  - **Lo de hoy:** el promedio de las casas va ~1.7% abajo de Pinnacle, así que del 17-oct al 29-nov, de
    11 favoritos de 65 a 70 que no llegaban, a 9 les faltaba menos de 1% (ganaron 7). El "+225" del weekly
    del 30-nov mezclaba: medía la banda con la probabilidad del análisis y el precio con la última foto.
  - El corte de 1% se eligió mirando el mismo historial; lo respalda que el efecto crece parejo con lo que
    falta en las tres épocas. El weekly separa ahora los que llegan, los que llegan con la tolerancia
    (`state["price"]["close"]`) y los que no.
  - **Cuántos quita:** en el historial reciente llegaban 74 de cada 100; con los momios en vivo (12-oct
    a 11-nov) llegaban 9 de 25. Con precios de hoy, cerca de dos de cada tres favoritos de 65 a 70 se
    quedan sin 🎯. El 🎯 va y viene con el precio en cada cierre (cada 30 min) hasta que el partido empieza.
  - **La nota no se contradice** (13-nov-2026, `shown_pct`): un favorito de 69.7 se leía "70 de cada 100" en la
    nota que le quita el 🎯 por ganar menos de 70 (visto al repetir 564 partidos reales con el código de
    producción: Besiktas). Cuando el redondeo deja el número parado en un corte que el equipo no alcanza (65 o
    70), la nota lo muestra con un decimal. La regla no cambia.
  - **Lo que se sigue midiendo:** `favourite_watch` (`state["price"]`) cobra cada semana los dos grupos,
    con 🎯 o sin él, con la última foto de momios antes del partido (`odds_history`). El 12-nov la muestra
    en vivo iba al revés del historial (los que no llegaban: 14 ganados de 16), pero son 16 partidos
    contra 841. **El aviso es automático** (13-nov, `price_verdict`): con 100 partidos o más, si los que
    no llegan al mínimo dejan dinero más allá del azar (z ≥ 1.96) el veredicto es "en contra" y el weekly
    manda el Telegram una vez ("la regla del precio les quita el 🎯 a apuestas buenas. Conviene
    revisarla"); si pierden, "a favor". A ~16 partidos al mes, opina en unos seis meses.
- **Más picks, no menos: 14-nov-2026 (v2.14.0).** La mañana de ese día (v2.13.0, "arma las 4") el 🎯 quedó solo
  para el grande que viene bien; al ver que dejaba 6 de cada 10 🎯 el dueño dijo: "no quiero que esto vaya dando
  menos por estricto, quiero que vaya aprendiendo y cada vez sea mejor acertando… no quiero tener nada más 3 y
  que de esas 3 se pierda 1 o 2, quiero tener más y que se ganen también". Eligió la opción 1:
  - **El nombre marca, no quita.** `decide` ya no mira el grupo; `firm_note` pone el ⭐ al 🎯 de un grande que
    viene ganando. Volver a un filtro por nombre no se propone sin decir antes cuántos 🎯 quita.
  - **El 🎯 se amplía** al favorito de 70+ en 12 ligas de Europa y Asia sin pago anticipado (`WIDE_LEAGUES`).
  - **Lo que dice el historial** (`audit/m36_more.py`; por semana, con 40 semanas de liga al año):

    | Forma de armar el 🎯 | Por semana | Ganan de cada 100 | Deja por cada 100 | Por época |
    |---|---|---|---|---|
    | v2.13.0: solo el grande que viene bien | 7.7 | 81.0 | +1.9 | +2.4, +1.4, +2.0 |
    | v2.12.1: 65+ con la regla del precio | 13.1 | 78.3 | +0.9 | +1.6, +0.3, +0.8 |
    | **v2.14.0: lo anterior + 70+ en las 12 ligas nuevas** | 16.5 | 78.7 | +0.7 | +0.9, +0.8, +0.5 |

    Tener más no baja el acierto; baja lo que deja cada uno, porque en las ligas nuevas no hay pago anticipado:
    Europa 2.6 por semana, 79.3 de cada 100, +0.1; Asia 0.8, 82.7, +0.6. América (76.5 y −1.3) quedó fuera.
  - **En los partidos reales** (564 del 21-oct al 9-nov, `audit/m40_replay_o1.py`, 0 inconsistencias): 38 🎯
    (13 por semana), 33 ganados; 7 en las ligas nuevas (Suecia 4, Noruega 2, Championship 1), los 7 ganados; con
    ⭐ 17 (16 ganados), sin ⭐ 21 (17 ganados). El parlay del día vuelve a armarse (3 días con 4+ piernas).
  - **Lo que no arregla ninguna regla:** con picks que ganan 8 de cada 10, de cada 3 se pierde al menos uno la
    mitad de las veces. Con más picks pesa menos.
  - **Lo que se sigue midiendo:** `favourite_watch` cobra las ligas nuevas aparte (`state["wide"]`) con veredicto
    propio: con 100 partidos o más, si PIERDEN dinero más allá del azar el weekly avisa por Telegram. Y los
    cuatro grupos por nombre siguen en observación (`state["names"]`).
- **El parlay** (`src/models/program_parlays.py`, reemplaza al de "la apuesta más segura"):
  - piernas = esos favoritos (`strong_leg`), una por partido, marcadas `pa`;
  - **del día** (`kind` 'dia'): los más fuertes del día de México, de 4 a 6 (`DAY_MIN_LEGS`, `MAX_LEGS`);
    si sobran 4 o más, otro (`seq` 2…). Se fija 5 min antes de su primer partido, así que solo los de su
    primer horario llevan alineación: con 4+ en un mismo horario casi nunca se junta (medido del 14-oct
    al 5-nov: 0 horarios con 4; 3 en uno, una vez cada dos semanas; por día, 4+ en 1.6 días por semana);
  - **de un horario** (`kind` 'horario'): 3 o más que empiezan juntos (hasta 30 min), con las alineaciones
    de todos. Repite partidos del del día; si son los mismos, es uno solo;
  - tabla `program_parlays`, columnas nuevas `rule` ('bono'; lo de antes quedó 'seguro'), `kind`, `seq`,
    `pa`, `pa_paid`, y `UNIQUE (slot, rule, kind, seq, rank)` (`MIGRATE_BONO_SQL`, corre una vez).
- **Pago anticipado al liquidar** (`src/models/early_payout.py`): `live_scores` guarda la ventaja más
  grande de cada equipo (`home_max_lead`, `away_max_lead`) con los goles del marcador de ESPN que el
  closing ya lee; ESPN da cada gol con el equipo al que se le cuenta (en un autogol, el rival del que lo
  metió: verificado en 300 partidos, 24 con autogol) y si la suma no da el marcador queda sin dato.
  `resolve_picks` y `resolve_parlays` cobran como ganada (`pa_paid`) la apuesta al ganador de una liga con
  pago anticipado que fue 2 goles arriba. Una perdida sin la ventaja espera hasta 30 h
  (`WAIT_HOURS`); después se liquida perdida. Aplica a todo pick de ganador en esas ligas, no solo al 🎯
  (es lo que pagaría PlayDoit).
- **La escalera del fin de semana, 16-nov-2026 (v2.15.0).** El dueño: "necesito que investigues de qué manera
  podemos potencializar lo de los parlays porque de ahí podemos sacar más ventaja". Eligió la opción 1 (A1):
  - **Cuándo:** sábado y domingo (días de México, `is_weekend`, `weekend_of` = el sábado). Esos días ya no
    hay parlay del día ni de un horario. De lunes a viernes todo sigue igual.
  - **Piernas:** los 🎯 de las ligas con pago anticipado y los de las 12 ligas nuevas (`LADDER_LEAGUES`,
    `strong_leg(..., leagues=)`), sin 4+ titulares fuera. Un partido que empieza antes de las 5:00 de
    México (`LADDER_FROM_HOUR`, `ladder_hour_ok`) no entra: habría que apostarlo de madrugada (Japón y China
    casi siempre; las 12:30 de Londres en horario de verano son las 5:30).
  - **Los parlays** (`ladder_parlays`): `finde3`, todos los de 3 que quepan en orden de hora (así cada uno se
    fija tarde y más piernas ven su alineación; por fuerza dejaba casi lo mismo: +9.8 contra +9.0); `finde6`,
    las 6 más fuertes; `finde9`, las 9 más fuertes. El de 6 y el de 9 son uno por fin de semana: si ya quedó
    fijo no se arma otro (`fixed_ladder` en `snapshot_parlays`); los de 3 siguen numerándose. Las piernas se
    repiten entre el de 3, el de 6 y el de 9: cada parlay se apuesta aparte.
  - **Lo que dice el historial** (`audit/m43_ladder.py`, 577 fines de semana de 2012 a 2026, precio promedio
    de las casas, sin pago anticipado, 50 a cada parlay):

    | Sábado y domingo | Parlays por fin de semana | Arriesga | Deja por cada 100 | Deja por fin de semana | Se gana al menos uno |
    |---|---|---|---|---|---|
    | Antes: el del día (4 a 6, solo pago anticipado) | 1.7 | 85 | +27.6 ±9.0 | +23.4 | 41 de cada 100 |
    | **La escalera** | 5.0 | 250 | +19.8 ±4.6 | +49.6 | 85 de cada 100 |

    Por tamaño: el de 3 gana 46 de cada 100 y deja +9.8 (±3.1); el de 6, 27 y +27.9 (±10.9); el de 9, 12 y
    +58 (±25). Por época, la escalera: +23, +20 y +15. Solo con las ligas de pago anticipado dejaba casi lo
    mismo por cada 100 (+19.7) pero menos por fin de semana (+44.4).
  - **En los partidos reales** (`audit/m44_ladder_real.py`, 24-oct al 8-nov, con el código de producción): 26
    piernas en 3 fines de semana (5 de ligas nuevas, 1 de madrugada fuera); 11 parlays, 8 ganados, +769 pesos
    apostando 50 a cada uno (de 3: 7 y 5 ganados; de 6: 3 y 3; de 9: 1 y 0). Lo de antes armaba 3 (+364).
  - **Lo que no cambia:** el bono (3 = 5%, 6 = 15%, 9 = 35%), el momio estimado de PlayDoit y el aviso en la
    última revisión antes de su primer partido (lo mismo que el del día: listo cuando vieron la alineación
    los de su primer horario).
- **Cada partido en un solo parlay, 30-nov-2026 (v2.21.0).** El dueño: "la causa de que los parlays vayan mal
  es porque pierde el mismo equipo en varios de ellos, entonces si pierde uno pierden todos". Con la escalera,
  West Ham (21-nov) y Hammarby (28-nov) iban en el de 3, el de 6 y el de 9 y tumbaron los tres; Bayern y City
  vs Fulham, dos cada uno; City vs Napoli, el de las 14:00 y el del día (24-nov). Eligió la opción 2 (K2):
  - **Fin de semana** (`ladder_parlays`): el de 9 (`BIG = "finde9"`) con los 9 más fuertes, uno por fin de
    semana; los demás 🎯, en parlays de 3 en orden de hora (`finde3`). Ya no se arma el de 6 (`finde6`
    queda en `LADDER` para leer los guardados). Un partido de un parlay ya fijo, de cualquier tipo, no entra
    a otro: si un 3 se fija antes que el de 9, el de 9 sale de los que quedan, y al revés.
  - **Entre semana** (`group_parlays`): el de un horario lleva solo partidos que no van en un parlay del día
    (antes los repetía y solo se quitaba si era idéntico); un partido de un horario ya fijo tampoco entra al
    del día.
  - **Lo que dice el historial** (`parlays1126/q_overlap.py`, `q_overlap2.py`; los 🎯 de 2014 a ene-2026,
    555 semanas, precio promedio, 50 a cada parlay, pago anticipado sorteado):

    | Sábado y domingo | Parlays por semana | Deja por cada 100 | Por semana | Vas arriba al mes / 3 meses / año | Caída normal en un año |
    |---|---|---|---|---|---|
    | La escalera (3 + 6 + 9 con repetidos) | 5.1 | +28 | +72 | 53 / 66 / 87 | 1,062 |
    | **El de 9 + los demás de 3** | 2.0 | **+40** | +40 | 49 / 69 / 90 | 659 |
    | El de 6 + los demás de 3 | 2.6 | +26 | +34 | 61 / 77 / 92 | 422 |
    | Solo de 3 | 3.5 | +16 | +28 | 62 / 76 / 89 | 488 |

    Por época (2014-17, 2018-22, 2023-26), el de 9 + de 3: +28, +31 y +66 por cada 100; el de 6 + de 3: +31,
    +20 y +32. Remuestreando las semanas, el de 9 + de 3 deja más por cada 100 que el de 6 + de 3 en 97 de
    cada 100 historias (por semana, en 80). Si PlayDoit pagara 2% menos que el promedio en cada partido: +24,
    +16 y +9 (el orden no cambia). El de 9 gana 13 de cada 100 fines de semana y, cuando gana, paga unos +633
    apostando 50; en 14 años llegó a pasar 28 fines de semana seguidos sin ganar. Un 🎯 que pierde tumbaba 1.9
    parlays con la escalera; ahora, 1.
  - **En los partidos reales** (21-22 y 28-29 nov, los mismos 🎯 que entraron a parlays): la escalera dejó
    −111 y −88; el de 9 + de 3 habría dejado −18 y +61 (el de 9 perdió los dos, lo normal); el de 6 + de 3,
    +50 y +129.
  - **Chequeo** 25 (`output_checks`, `shared_legs`): desde `SHARED_SINCE` (1-dic-26) avisa si un partido sale
    en dos parlays con bono.
- **Aviso "Parlay listo"** (`parlay_alerts.py`): el del horario cuando todas sus piernas vieron la
  alineación; el del día cuando la vieron las de su primer horario; a 40 min de fijarse avisa igual y lo
  dice (`READY_LATE_MIN`). Trae cada partido con 📋/⏳ y "PA", lo que paga y con el bono, y la probabilidad
  de que salgan todas según Pinnacle. Estado `telegram_parlays` con clave `horario|tipo|número`.
- **Pestaña Parlay:** cada parlay del día, de un horario y del fin de semana con sus piernas,
  "paga +X · con bono Y%: +Z", ⚡ en la pierna cobrada por pago anticipado; el historial de los liquidados
  (todos, del día, de un horario, del fin de semana) a 1u con bono. Ya no hay botón de 2, 3 o 4. Lo de la
  regla anterior no se muestra.
- **Chequeo diario** (`output_checks`): la liquidación independiente acepta la ganada por pago anticipado
  (`pa_paid`); la 15 revisa que cada una tenga en `live_scores` la ventaja de 2+; la 16, que cada parlay
  con bono cumpla la regla (piernas, momio, probabilidad, liga, sin repetidos; los del fin de semana, justo
  3 o 9 piernas, o 6 los de antes del 30-nov, del mismo fin de semana y desde las 5:00 de México, y 70+ en una
  liga nueva); la 25, que ningún partido salga en dos parlays con bono (v2.21.0); la 29, que no queden fuera
  3 🎯 que sí se podían juntar (v2.34.0).
- Lo que no se puede: leer el precio real de PlayDoit (el widget de Altenar responde 403 a scripts: no se
  raspa). El parlay usa el promedio de las casas; el dueño ve el precio real al apostarlo.
- **El gemelo de otros mercados, 25-nov-2026 (v2.16.0).** El dueño, tras 4 ganados y 7 perdidos: "podemos
  hacer diferentes, como un parlay de ganar y otro con los diferentes mercados… necesitamos mirar por qué se
  ganan esos partidos". Lo medido antes (solo lectura):
  - **Qué separa a los 🎯 que ganan de los que pierden:** 8,022 de la historia (2012-26), 20 cosas que se
    saben antes del partido (local o visitante, racha, forma, descanso, ascendido, jornada, mes, goles
    esperados…). Ninguna, más allá del precio. Cuando no ganan, 2 de cada 3 es empate. Por liga, Turquía
    (+9.3 pts) y Grecia (+8.7) ganan más de lo esperado en las tres épocas y Holanda menos en todos los
    rangos (70+: −5.1% solo), pero quitar a Holanda de la escalera deja lo mismo por fin de semana (+39.7
    contra +40.9): no se cambió.
  - **Otros mercados:** solo más/menos 2.5 tiene 14 años de precios. De 65+ a −500 o más largo, gana 69.5 de
    cada 100 (esperado 68.5) y pierde 3.5 de cada 100 solo; un parlay de 3 de goles por fin de semana, −3.1
    (±4.3). Meter una pierna de goles en el de 6 baja de +22 a +17. En vivo (desde el 22-oct), los picks
    seguros (65+) que no eran de ganador ganaron 35 de 53 (−10 de cada 100). Córners, tarjetas y ambos
    anotan no tienen historia de precios.
  - **La forma de armarlos** (526 fines de semana, 50 a cada uno): hoy (de 3, 6 y 9) +48 por fin de semana,
    en verde 40 de cada 100; sin el de 9, +28 y 47; solo de 3, +15 y 56; dobles sin bono, +8 y 54. Ninguna
    gana más y más seguido: el dueño eligió dejarla (1).
  - **Lo que eligió (1 y 4):** los parlays no cambian y se mide el gemelo. Cada parlay con bono guardado tiene
    uno (`twin_parlays`, rule `RULE_OTHER` 'medir') con el mismo horario, tipo y número (se fija con él) y en
    cada partido la apuesta más segura de otro mercado (`other_leg`): goles 1.5/2.5/3.5, ambos anotan,
    córners o tarjetas, la de más probabilidad sin margen de las casas, de `OTHER_MIN_PROB` (60) o más, a
    −500 o más largo; nunca el ganador ni el empate. Córners y tarjetas, con lo que dan las casas
    (`_market_props`), sin el modelo. Un partido sin una se queda fuera; con menos de 3 no hay gemelo. Sin
    pago anticipado.
  - Telegram, los avisos y el chequeo 18 leen solo rule 'bono'. La liquidación es la misma de todas las
    piernas. El chequeo 16 revisa también los gemelos (`other_parlay_problems`).
  - **Dashboard:** la pestaña Parlay tiene "Con otros mercados · solo para medir": los comparados (los dos ya
    terminados, `dashboard.parlay.paired`), cuántos ganó cada uno y cuánto dejarían apostando 50; abajo, los
    gemelos por jugar y terminados (`/api/board/parlay?rule=medir`). La pestaña normal ya no lee los de la
    regla vieja ('seguro').
- **Esperar la alineación de la primera hora, 28-nov-2026 (v2.18.0).** El dueño: "el programa sigue tomando
  como favorito al Bayern cuando sus delanteros no son conocidos… ¿qué pasa ahí?". El pick solo sí lo vio
  (a las 8:01, Kane, Olise, Upamecano y Laimer fuera: sin 🎯 y con la marca), pero el de 3 de las 8:00
  (Frosinone, Bayern, Mainz) y el de 9 se fijaron a las 7:31, porque su primer partido era a las 8:00 y a
  esa hora ESPN solo tenía la alineación del Frosinone. Hamburgo 0-0 Bayern: perdieron solo por él
  (Frosinone 3-0, Mainz 2-1, Leeds 3-0). Desde el 6-nov, de 72 piernas solo las 22 del primer horario
  vieron su alineación; 7 empezaban 30-60 min después (casi la tenían) y 34, 2 h o más (nunca se puede).
  - **Lo que eligió (G1):** `src/models/parlay_wait.py`, paso "Esperar alineaciones del parlay" del closing,
    antes de "Parlays finales". Si a un parlay con bono que se fija en esa revisión le falta la alineación
    de un partido de su primera hora (`WAIT_LEGS_MIN` 60, el primero incluido) de una liga que ESPN cubre,
    vuelve a pedirle las alineaciones a ESPN cada `POLL_SEC` (150 s); cuando llega alguna, rehace picks,
    parlays y alertas de alineación (sale el equipo con 4+ fuera, como en el pick solo). Deja de esperar
    `WAIT_BEFORE_MIN` (10) antes del primer partido del parlay, sin pasar de `RUN_BUDGET_MIN` (15) desde que
    arrancó la corrida (`closing.yml` la corta a los 20 min), y los rehace una última vez. Después salen los
    partidos que acaban de tener alineación (bloques) y el parlay, una sola vez. Sin créditos de momios.
  - **Costo:** el parlay de un primer partido a las :00 o :30 llega ~15 min antes (antes, ~30), solo cuando
    falta alguna alineación. Ningún 🎯 cambia; el número de parlays tampoco.
  - **Chequeo 24** (`parlay_wait.unwaited`): un parlay ya fijo con un partido de su primera hora sin
    alineación que se rehízo por última vez más de 25 min antes de su primer partido no esperó (o no corrió
    la revisión de antes).
- **Ningún 🎯 fuera y el segundo parlay de 9, 23-dic-2026 (v2.34.0).** El dueño: "los parlays no están
  funcionando como los esperaba, veo múltiples picks ganados pero el parlay sigue sin mostrar nada… necesito que
  tome en cuenta a todos, busca maneras de solucionar los parlays y que sean más rentables".
  - **Qué pasaba:** del 1 al 22-dic hubo 46 🎯; 21 no iban en ningún parlay y ganaron 17, y los 25 que sí iban
    ganaron 13. Entre semana hacían falta 4 el mismo día (o 3 a la misma hora) y solo de ligas con pago
    anticipado; el fin de semana sobraban los que no completaban 3; ningún parlay pasaba de un día al otro. El
    2-dic ganaron Real Madrid, Liverpool y Barcelona (+78 en un parlay de 3) y no había parlay.
  - **Lo que eligió:** "la de ningún recomendado fuera y el segundo de 9". `big_parlays` arma los de 9 de cada fin
    de semana y `flow_parlays` junta todos los demás en orden de hora (`FLOW_LEGS` 3, `FLOW_MAX` 5, `FLOW_HOURS`
    72). Con uno de 9 ya fijo, el otro se arma con sus 8 que faltan y el 🎯 libre más fuerte.
  - **La historia** (639 semanas de 2012 a ene-2026; los 🎯 al precio que da PlayDoit en vivo, pago anticipado
    sorteado, 50 a cada parlay, y en cada momento solo los partidos que el programa ya conoce: la mañana y la
    noche ven 72 h; pasada también por las funciones de producción):

    | | Parlays por semana | Apuesta | Deja por semana | Semanas con uno ganado | Peor caída | 🎯 fuera |
    |---|---|---|---|---|---|---|
    | Hasta el 23-dic | 1.8 | 90 | +20 | 43 de 100 | −1,998 | 29 de 100 |
    | Ningún 🎯 fuera, un solo de 9 | 2.6 | 131 | +22 | 55 de 100 | −1,795 | 5 de 100 |
    | **Ningún 🎯 fuera y dos de 9** | 3.0 | 149 | +44 | 52 de 100 | −2,226 | 5 de 100 |

    Gana en las dos mitades (2012-19 +46, 2020-26 +41). Lo que más suma es el segundo de 9.
  - **En los partidos reales, con los momios de cada hora** (`odds_history`, corrida por corrida): la historia supone
    que el 🎯 ya se sabe al cerrar el boleto, y en vivo muchos cruzan un corte (65, 70, −500 o el momio mínimo) en la
    última hora.

    | | Parlays | Ganados | Deja | 🎯 fuera |
    |---|---|---|---|---|
    | 7-nov al 22-dic, lo que pasó | 25 | 8 | −179 | 31 de 92 |
    | 7-nov al 22-dic, con la regla nueva | 23 | 6 | +539 | 14 de 98 |
    | Diciembre, lo que pasó | 8 | 2 | −172 | 21 de 46 |
    | Diciembre, con la regla nueva | 12 | 3 | −183 | 6 de 46 |

    Son pocos parlays: un solo de 9 mueve toda la cuenta. Diciembre habría salido igual de rojo.
  - **Lo que se probó y no:** parlays con todos los picks (pierden unos 11 de cada 100 en las dos mitades; en vivo,
    81 de 429), grupos de 4 a 7 (menos parlays ganados y casi el mismo dinero), prestar los más débiles del de 9 a
    un 🎯 solo (baja a +27) y sumar favoritos de 60-65 (la opción C, no elegida). Completar con los que casi son
    🎯 cuando falta compañía baja los que quedan fuera de 14 a 9, pero en vivo ganaron 5 de 11 y dejó menos
    (+296 contra +539); los que solo no llegan al momio mínimo pierden 12 de cada 100 en la historia.
  - **Se ve:** Telegram y el dashboard dicen los días ("Parlay de 3 del sábado 26 al domingo 27", "Segundo parlay
    de 9 del fin de semana") y el día de cada partido. El parlay que sigue en juego se queda arriba en la pestaña
    hasta que termina; antes, el de ayer se iba al historial. El mensaje de la noche dice cómo acabó un parlay de
    varios días la noche en que termina (`telegram_reports.day_parlays`).
  - **Chequeo 29** (`left_out`): desde el 24-dic avisa si 3 o más 🎯 que ya empezaron no iban en ningún parlay y se
    podían juntar.

---

**`model_proposals` guarda lo que el modelo propuso y por qué no se apostó.** Desde el
12-oct-2026, cada apuesta que llega a la selección final (`_stage_select_bets`) queda con su
decisión: `apostada` o el motivo del descarte en palabras (`no le gana a Pinnacle por 2 pt`,
`ventaja menor al mínimo`, `límite de cartera del día`…; ver `src/models/proposals.py`). Antes
solo quedaba el conteo en el log ("55 sin valor frente a Pinnacle"). Un partido evaluado
varias veces conserva la última decisión. Se liquida con la misma función que las apuestas
(stake 1) en el paso de resultados sombra, y el reporte semanal resume qué habría pasado si
se jugaban todas.

El resumen semanal no cuenta los mercados desactivados (desde el 19-oct-2026). Su cuota es
una constante inventada, no la de una casa: más/menos 1.5 y 3.5 goles, tiros. El reporte
del 19-oct sumaba "+8.10u" con ellos, y esa ganancia no se podía tomar. En la tabla siguen
guardados.

**El laboratorio de estrategias mide sin dinero.** Desde el 13-oct-2026, el weekly mide
contra el cierre válido de Pinnacle varias formas de elegir apuestas entre las candidatas
shadow (`src/models/strategy_lab.py`): lo que quiere el modelo, el filtro actual, precio sobre
Pinnacle sin el modelo, etc. Usa la misma estadística y el mismo veredicto que
`sharp_reference`, con 100 cierres válidos en 30 partidos. El resultado va en el mensaje
semanal de la referencia Pinnacle y en `model_state` (`strategy_lab`, con historia). Solo
mide: pasar una estrategia a dinero real es decisión del dueño.

El 19-oct-2026 se sumó **"precio sobre Pinnacle sin cuotas altas"** (hasta +250).
- **Por qué:** "precio sobre Pinnacle" ganaba al cierre (+1.4%), pero a 1u perdía. Toda esa
  pérdida vino de cuotas mayores a +250: acertaron 12% cuando Pinnacle daba 20%.
- **Cómo se mide:** la idea salió de esos mismos resultados, así que solo cuentan partidos
  desde el 20-oct (`NO_LONGSHOTS_SINCE`). Con los datos viejos se vería ganar por
  construcción.

**"La mejor cuota" no es la cuota del dueño.** `home_odds`, `over25_odds`, etc. son la más
alta entre ~20 casas europeas, incluidos los intercambios (Betfair, Matchbook). Medido el
13-oct-2026 sobre 205 partidos, contra el precio justo de Pinnacle:

| Precio | Valor medio | Apuestas con +2% o más |
|---|---|---|
| Mejor cuota | −0.4% | 19% |
| Promedio entre casas | −7.7% | 0.2% |

Una casa típica como PlayDoit paga cerca del promedio. Por eso las candidatas guardan
también `odds_avg`, el promedio entre casas para 1X2 y over/under 2.5 (`consensus_*` en
`upcoming_matches`), y el laboratorio mide a los dos precios. Cuenta el del promedio.
`odds_history` guarda además Pinnacle y el promedio, y solo antes del kickoff (después la API
trae cuotas en vivo). Es la base para medir cuándo Pinnacle se mueve y las casas comerciales
tardan en seguirlo.

**Kalshi es la segunda referencia sin margen.** Desde el 14-oct-2026, `src/features/kalshi.py`
lee la API pública de Kalshi, sin clave y sin créditos. Es un mercado de predicciones de EE. UU.
cuyo precio es la probabilidad.

- **1X2:** difiere de Pinnacle 0.75 pt en promedio (104 partidos, correlación 0.998), así que
  no aporta información nueva.
- **Donde sí sirve:** ambos anotan y ganador del primer tiempo, que Pinnacle no publica en el
  feed.
- **Captura:**
  - morning y evening guardan en `kalshi_history` los cambios de los próximos 4 días;
  - el closing guarda todo lo que arranca en las próximas 3 h, porque esa última foto es el
    cierre.
- **Emparejamiento:** Kalshi abrevia nombres ("bilbao", "m gladbach") y publica la hora de FIN
  estimada (+3 h en ganador y 1T, +4 h en ambos anotan y totales). Por eso se empareja por liga,
  inicio a ±90 min y parecido de nombres, y se guarda con los nombres y la hora del sistema.
  - **Desde el 23-oct-2026:**
    - Cada nombre tiene que parecerse por separado (`KALSHI_MIN_SIDE` 0.5) y las palabras
      genéricas no bastan. Antes, con el partido verdadero fuera de la ventana, Gimnasia
      Mendoza vs Platense se guardó como Gimnasia LP vs Sarmiento.
    - Un evento cuyo 1X2 queda a más de 10 pt del de Pinnacle no se guarda (`price_mismatches`):
      Kalshi y Pinnacle difieren 0.74 pt en promedio.
    - Con los 163 eventos abiertos ese día empareja igual que antes (3 alias: "atletico",
      "new york rb", "jeju sk").
    - El partido mal guardado se quitó con `scripts/fix_kalshi_mismatches.py` (respaldo en
      `kalshi_history_backup`).
- **Medición:** el laboratorio mide esos mercados contra el cierre de Kalshi.
- **Qué no cubre:** córners y tarjetas casi no se operan en Kalshi (25-46 c de diferencia
  entre compra y venta). Apostar ahí no está al alcance del dueño (cuentas de EE. UU.).

---

**Revisor de PlayDoit por captura (21-oct-2026).** PlayDoit no está en ninguna API y su
página bloquea a los programas automáticos (no se raspa). El dueño manda una captura de
PlayDoit al bot, en el mismo chat de los avisos, y el bot responde momio por momio:
"✅ vale la pena" o "❌ no (necesita X o mejor)".

- **Cómo decide** (`src/models/playdoit_prices.py`): la regla de siempre. La probabilidad
  más baja entre el programa y el mercado sin margen (Pinnacle en 1X2, doble oportunidad y
  empate anula; promedio de las casas en más/menos 2.5 y ambos anotan), menos 2 pts.
- **Cómo lee la captura** (`scripts/playdoit_checker.py`): Claude Haiku 5.5, una fracción
  de centavo por captura. Tope diario propio `PLAYDOIT_CHECKER_DAILY_USD` (0.25) además del
  de la cuenta.
- **Dónde corre** (`.github/workflows/playdoit_checker.yml`):
  - en GitHub Actions, donde están las claves;
  - escucha ~5 h 45 min con long polling y dispara su relevo;
  - `heartbeat_dispatch.py` (en cada closing) lo relanza si no hay ninguno corriendo;
  - el offset de Telegram va en `model_state.telegram_checker_offset`, así que un mensaje
    nunca se procesa dos veces.
- **Seguridad:** solo responde al chat `TELEGRAM_CHAT_ID`.
- **Lo que guarda:** cada momio leído va a `playdoit_prices`. Con 10 o más capturas sin
  momio mejorado se aprende la mediana de (momio PlayDoit / promedio de las casas)
  (`playdoit_ratio`). El dashboard estima con ella el momio de PlayDoit ("PlayDoit est.");
  sin muestra suficiente usa el promedio tal cual (medido el 19-oct: PlayDoit ≈ promedio).
- **Boosts y combinadas (16-nov-2026, el dueño: B1).** "Muchas veces en PlayDoit sale este tipo de
  apuestas, donde son positivas pero son varios resultados en 1". Claude lee cada apuesta con sus
  patas (`patas`, `momio_antes`); una de varias cosas, o de un mercado que el sistema no tiene (otra
  línea de goles, córners, goles de un equipo, del primer tiempo), va a `evaluate_combo`:
  - **Cómo se mide** (`src/models/combo_odds.py`): cada cuánto salieron TODAS juntas en los
    partidos que el mercado veía parecidos (probabilidad del local, del visitante y de más de 2.5, a
    ±3 puntos; ±5 o ±8 si hay menos de 800), en `historical_odds` 2012 a enero de 2026, con la liga
    encogida hacia el total (300 partidos). Una consulta que solo devuelve conteos (~0.5 s).
  - **Por qué así:** con 3,000 partidos de 2024-26 medidos solo con los de antes
    (`audit/m45_combo_calib.py`) sale como dice, por tercios a 1-3 puntos; multiplicar cada pieza se
    equivoca hasta 15 puntos (ambos anotan + más de 2.5: 26.9 contra 41.7 que salió).
  - **Cómo decide:** la misma regla de 2 puntos. "❌ no vale: sale 29 de cada 100 en 2,205 partidos
    parecidos; lo justo es +247 y necesita +274 o más". Varios partidos se multiplican.
  - **Un partido que no sigue el sistema:** se mide con el 1X2 de PlayDoit de la misma captura, sin
    su margen; si no se ve, solo la referencia de un partido promedio, sin ✅ ni ❌.
  - **Lo de un jugador** (anota, remates) no se puede medir: "depende de Ramos: Gana Portugal sale 55
    de cada 100; solo vale si Ramos anota en más de 76 de cada 100 de esos partidos", o "❌ no vale:
    aunque cumpliera siempre…". El empate anula dentro de una combinada tampoco.
  - **Se guarda** en `playdoit_prices` con `market` 'combinada' (`pin_fair` = lo que salió en los
    parecidos), para aprender cuánto paga PlayDoit en boosts. No entra a `playdoit_ratio`.
  - **Lo que cuesta:** lo mismo que antes, Claude Haiku 5.5 con `MAX_TOKENS` 6,000 (solo se cobra lo
    que escribe). No usa créditos de The Odds API. En la cuenta, todo Claude del mes iba en US$0.37 el
    16-nov; el revisor no había leído ninguna captura todavía.

---

**PlayDoit (la casa del dueño) no está en ninguna API de cuotas** (ni The Odds API, ni
Odds-API.io, ni OddsPapi; revisado el 24-sep-2026). La cuota que guarda el sistema es la
mejor entre ~20 casas europeas. Por eso cada pick, cada confirmación pre-kickoff y el
avance de mañana dicen "PlayDoit: apuesta si paga -138 o mejor (-125 ✅ · -150 ❌)":
**formato americano**, como lo muestra PlayDoit, porque el dueño no lee cuotas
decimales (`src/utils/min_odds.py`: edge ≥ 2%, el mismo umbral de la revalidación,
redondeado del lado seguro). Desde el 25-sep-2026 el mínimo usa la probabilidad **más
conservadora** entre el modelo y Pinnacle (`pin_close_prob` si el closing ya la
capturó; si no, la del pick): apostar por debajo de lo que Pinnacle considera justo no
tiene valor real. En americano un número más alto siempre paga más. El dashboard
muestra lo mismo (columnas **Mejor cuota** y **PlayDoit**), marca las canceladas
("Cancelada", "no apostar"; en la lista hasta el kickoff, después en el filtro
**Canceladas**) y no pide nada a mano. "Bets 90d", el CLV medio y el % de acierto
cuentan solo apuestas jugadas (acierto = ganadas / (ganadas + perdidas), igual que el
reporte semanal, que pone las canceladas en una línea aparte). El registro de la cuota tomada
(v1.4.0) se quitó en v1.5.0 por pedido del dueño. La columna `bets_history.odds_placed`
sigue en la base, sin uso.

**Las apuestas reales se liquidan a ese mínimo de PlayDoit** (23-oct-2026), no a la
mejor cuota europea: el dueño apuesta en PlayDoit cuando paga el mínimo o más, así que
liquidar a la mejor de Europa inflaba el bankroll del sistema.
- `save_bets.playdoit_settle_odds` lo calcula al guardar la apuesta: `min_odds` con el
  modelo y el Pinnacle del momento de apostar (`pin_prob` de la bet o, si no viene,
  `decision_log.market_ctx.pin_prob`, el mismo que lee Telegram), sin pasar de la mejor
  cuota europea. Se guarda en `bets_history.odds_playdoit_min`.
- `plan_bet_settlements` liquida con `settle_odds`: `odds_playdoit_min` si existe, si no
  `odds` (las apuestas anteriores al 23-oct).
- `scripts/clv_audit.py` (weekly) cuenta la ganancia con el mismo precio.
- El valor contra Pinnacle (`sharp_reference`) se sigue midiendo a la mejor cuota europea:
  mide al modelo, no lo que cobra el dueño.

Hasta el 22-sep-2026 el `.exe` en uso no se podía reconstruir desde el repo: `app.py`
era una reescritura a medias, sin rutas.

**Por lógica (v2.23.0, 8-dic-26).** El dueño: "necesito que agreguemos una nueva pestaña muy diferente a lo
que ya tenemos, que se llame por lógica … si 2 equipos tienen muchos goles por ende meterán goles, si un equipo
hace muchos tiros de esquina … si un equipo es muy defensivo pues no recibe goles … rivalidades, historial entre
ellos, pero no nos vamos a basar tanto en el mercado". Eligió **1a** (solo para ver y medir, aparte del 🎯: no
cambia cuántos hay), **todos los mercados**, **3a** (el mercado no pesa nada en el pick), **4a** (un pick por
partido, el más firme) y **5a** (sin Telegram).

Antes se midió si era viable (scripts del 8-dic con los cachés locales, sin la base): la lógica de goles atina lo
mismo que las casas y al momio promedio pierde 4 a 8 de cada 100 apostados; cuando se separa de las casas por 10 o
más, pierde 8 a 14; el local fuerte contra un visitante débil, −2.4. Los córners siguen a los equipos pero exageran
los extremos, y de tarjetas la señal es débil. Por eso es para medir y no para apostar.

Cómo piensa (`logic_picks.evaluate_match`):
- **Goles:** lo que mete y recibe el local en casa y el visitante fuera (sus últimos `VENUE_N` = 10, de
  `matches`, sumados en la base), encogidos hacia el promedio de su liga (`SHRINK_N` = 5 partidos "de liga" de
  más) y cruzados contra el rival: goles del local = lo que mete en casa × lo que recibe el visitante fuera ÷ lo
  normal de los locales de la liga. Eso pesa **una cuarta parte** (`DATA_WEIGHT`, 22-dic-26; antes la mitad, ver
  abajo) y el resto los goles esperados del modelo del programa
  (`model_vs_sharp.lam_home/lam_away`, sin la corrección contra el mercado: `program_probs(r, None)`).
- **Entre ellos** (`pair_history`, con córners y tarjetas desde `load_pairs(..., props=True)`): con 3 partidos o
  más mueve el total de goles, los córners y las tarjetas hacia lo de sus partidos, con más peso cuantos más
  haya (`H2H_MAX_W × n / (n + 8)`) y nunca más de una cuarta parte. Así entra la rivalidad: dos equipos que se
  llenan de tarjetas suben las tarjetas.
- **La simulación:** con esos goles, todos los marcadores posibles (Dixon-Coles, el mismo rho de los picks):
  más y menos de 1.5, 2.5 y 3.5 y ambos anotan. El ganador va mitad el modelo del programa y mitad la
  simulación; la doble oportunidad sale de ahí.
- **Córners y tarjetas:** el modelo calibrado de `props_fair` (lo que saca y le sacan a cada uno contra su
  liga), en las líneas de siempre y en la de las casas si es .5. **Tarjetas con el estilo** (v2.26.0, 10-dic-26,
  el dueño eligió 1a): las tarjetas esperadas × un factor de las faltas de los dos y la posesión del visitante
  (`style_factor`, los z de `team_style`; `CARDS_STYLE`, topado a ±10%; del 5 al 95 por ciento de los partidos
  queda entre 0.93 y 1.07). Sin perfil de alguno, como antes. `facts.props.cards` guarda el factor (`style`) y
  lo que salía sin él (`mu_no_style`) para medir si le gana a las casas; el porqué lo dice si mueve 3 de cada
  100 o más. Córners no: la prueba limpia no lo sostuvo ([07](07-modelo.md)).
- **Lo normal de su liga:** el mismo cálculo con dos equipos promedio de esa liga (goles del último año de
  `matches`, con 30 partidos o más; sin eso, 1.50 y 1.20).
- **El más firme** (`firmest`): de lo que sale **60 de cada 100 o más** y no pasa de 85 (más ya no paga nada),
  a -500 o mejor si PlayDoit lo paga, **donde el partido más se sale de lo normal de su liga**. Si nada llega
  a 60, lo más probable. Siempre hay uno: sin goles del modelo ni historia de los equipos usa los de su liga.

Cada pick guarda su porqué en palabras (`reason`: "Southampton en casa: ganó 9, empató 1 y perdió 0 de sus
últimos 10 … Gana Southampton: 71 de cada 100 según la lógica (lo normal en su liga: 43)") y todo lo que vio
(`facts`, JSONB: cada mercado con la lógica, lo normal, las casas y el momio, los goles de cada parte, cada
equipo en su cancha, córners, tarjetas y entre ellos). Las casas (`casas_prob`: Pinnacle sin margen o su
promedio) y el momio estimado de PlayDoit (`playdoit_odds`; la doble oportunidad, de los dos lados del promedio)
se guardan al lado solo para comparar.

Se guarda en el **morning y el evening** (paso "Picks por lógica", después de "Picks del programa"), no en el
closing: con los datos de cada 30 min el pick sería el mismo y la base se leería 48 veces más. Lee unos 80 KB por
corrida (el 8-dic, 14 partidos en 16 s). Un partido ya empezado (hora del sistema o de ESPN) no se toca. Se cobra
con los picks en "Shadow results" (`resolve_logic`): la misma función que las apuestas, al momio estimado de
PlayDoit y con su pago anticipado; sin momio cuenta el resultado y no el dinero; sin datos a los 10 días, `stale`.
La fecha vieja de un partido reprogramado se anula aquí también (`rescheduled.WRITTEN`/`VOID_SQL`), para que no
cuente dos veces.
El chequeo diario revisa que cada partido con pick del programa tenga el suyo (26) y lo cobra con el cálculo
independiente (1), como a los demás ([12](12-auditoria-y-chequeos.md)).

**La Champions: su liga y su Champions, aparte (v2.23.1, 9-dic-26).** El dueño: "¿también en los partidos de
Champions se revisa cómo andan esos equipos en liga y en Champions?"; eligió 1. Antes no: los últimos 10 en casa
revolvían su liga (7 u 8) y la Champions (2 o 3) y se comparaban con lo normal de la Champions (3.7 goles por
partido). En su liga meten y reciben menos, así que todo parecía cerrado (4 de los 9 picks del 9-dic eran "menos
de goles"), y no sabía que Noruega u Holanda son más fáciles que la Premier (Bodø o empate 73 contra 60 de las
casas). De Slovan, Shakhtar y LASK solo conocía sus 5 partidos de Champions.

Ahora, en un partido de `CROSS_LEAGUES` (la Champions; la Europa y la Conference si se activan),
`cross_lambdas`:
- **Su liga:** la que más jugó en el año (5 partidos o más, sin copas), sus últimos 10 en casa (el local) o
  fuera (el visitante) **solo en esa liga** (`_DOMESTIC_SQL`), contra lo normal de esa liga: cuánto mejor o peor
  que el promedio de ahí.
- **Cómo les va en Europa a los de su liga** (`LEAGUE_EUROPE`, lo que meten y reciben contra lo que dice su
  liga): la Premier mete 1.29 y recibe 0.72; LaLiga 1.16 y 0.86; Noruega 0.99 y 1.12; Turquía 0.96 y 1.22; una
  liga que no seguimos (`OTHER_LEAGUE`: Ucrania, Chequia, Austria…) 0.78 y 1.23.
- **Lo que lleva en Europa esta temporada** (`_EUROPE_SQL`, desde el 1 de julio, `europe_form`): lo que metió y
  recibió contra lo normal de cada partido, con 4 partidos normales de más.
- Todo eso, con su peso (`EUROPE_W`: 0.27 y 0.11 su liga, 0.33 y 0.16 Europa), por lo normal de la Champions del
  último año, y ajustado para que un partido típico dé lo normal (`EUROPE_NORM`). Es la parte de los datos
  (una cuarta parte desde el 22-dic-26, antes la mitad); el resto sigue siendo el modelo del programa.

**Cómo se midió** (scripts del 9-dic, sin escribir en la base): 2,542 partidos de Champions, Europa y Conference
de ESPN de 2021-22 a 2026-27 (el mismo scoreboard público que ya usa `espn_history`) con la historia de liga de
`matches`. Ajustado (Poisson, encogido, el encogimiento elegido con 2024-25) con 2021-22 a 2024-25 y probado con
288 partidos de Champions de 2025-26 y 2026-27 que no vio:

| | Error en el ganador | Goles por partido (hubo 3.57) | "Menos de 3.5" (pasó en 52 de cada 100) |
|---|---|---|---|
| Promedio de la Champions | 1.026 | 3.45 | 55 |
| La de antes (revuelta) | 1.013 | 3.10 | 63 |
| La nueva | **0.938** | **3.58** | **52** |

Mejor en las dos temporadas por separado (+0.12 ± 0.10 y +0.16 ± 0.16 por partido). Con los 45 que tienen goles
del modelo guardados (desde el 21-oct), la lógica completa (mitad y mitad) no se distingue (−0.07 ± 0.08): son
muy pocos. Con los 9 del 9-dic, los "menos de goles" bajaron de 4 a 3; los que quedan son porque el modelo del
programa espera pocos goles en esos partidos (Arsenal–Real Madrid, 2.5).

El porqué lo dice ("Arsenal en casa en su liga: …; Arsenal en la Champions League esta temporada: ganó 3,
empató 2 y perdió 0 de 5 …; en Europa, a los de Premier League y LaLiga les va mejor de lo que dice su liga …
(lo normal en la Champions League: 50)"). Si la lectura de su liga falla, el pick sale igual, como antes
(nunca sin pick), y el chequeo 27 lo avisa. Lee unos KB más, y solo con partidos de Champions.

**Los 9 de Champions del 9-dic** salieron con la forma de antes: se cobran, pero **se cuentan aparte**
(`OLD_CROSS_UNTIL`) y no entran en "cómo le va contra las casas".

**Los promedios, de la mitad a una cuarta parte (22-dic-26).** El dueño: "baja los promedios de Por lógica a una
cuarta parte". Al arreglar la memoria del modelo ([07](07-modelo.md), "Memoria de un año"), los goles del programa ya
salen de un año de partidos ajustados por rival; los últimos 10 en su cancha traen mucha suerte y a la mitad volvían a
exagerar. El pick más firme de cada partido en la historia de las ligas (2021-26, cada partido solo con lo anterior, sin
córners ni tarjetas ni entre ellos):

| Peso de los promedios | Error en el ganador contra las casas | Error en 2.5 goles contra las casas | El pick dice / gana | Los de goles dicen / ganan |
|---|---|---|---|---|
| La mitad | +0.0223 | +0.0156 | 71.2 / 69.8 | 70.0 / 64.8 |
| **Una cuarta parte** | +0.0208 | +0.0110 | 71.4 / **71.1** | 70.2 / **67.6** |
| Nada | +0.0204 | +0.0092 | 71.6 / 71.5 | 70.6 / 69.2 |

Con momio de las casas, los picks ganan 1 de cada 100 más de lo que ellas esperaban con la mitad (70.5 contra 69.6) y con
una cuarta parte (71.5 contra 70.5): el pick dice mejor lo que va a pasar, pero no le gana más a las casas. Con nada sale
un poco mejor todavía, pero la lógica sería el mismo modelo del programa: el dueño eligió una cuarta parte.

En los partidos europeos (su parte de datos es `cross_lambdas`, no los promedios) se midió aparte, con el modelo nuevo:
en los 385 de 2025-27, que ese cálculo no vio, una cuarta parte sale igual o apenas mejor (ganador −0.0023 ± 0.0038,
goles −0.0017 ± 0.0049; solo Champions, 225: −0.0030 ± 0.0048 y −0.0030 ± 0.0062). En 2021-24 gana la mitad (+0.0080),
pero con esos partidos se ajustó. Por eso pesa lo mismo en todos.

Cada pick guarda cuánto pesó (`facts.goals.data_w`): los de antes no lo traen y fueron mitad y mitad. Así se pueden
separar los de antes y los de después al medir contra las casas. El ganador sigue siendo mitad el modelo y mitad la
simulación (`MODEL_1X2_WEIGHT`). No cambia el 🎯, los parlays ni Telegram.
