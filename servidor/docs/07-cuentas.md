# 7. Cuentas de los pronosticadores (perfil, métricas y libreta)

La página de Cartas (también la copia pública) sigue igual para todos. Quien
**ingresa con Google** (y está en la lista del grupo) ve además:

- **Mi perfil → Mis pronósticos**: sus pronósticos contra lo observado y sus
  errores por plazo (MAE y sesgo de mínima y máxima, aciertos de lluvia y de
  dirección del viento), con las mismas cuentas que la pestaña Verificación.
  Se cuenta la **versión vigente** de cada pronóstico: si otro lo corrigió,
  ese día es de quien lo corrigió. Los coordinadores pueden ver los de cada uno.
- **Las secciones de la página** (arriba), según lo que se hace en un turno:
  **Ahora** (Mapa, EMAs, Estaciones SMN, Lluvia diaria, Comparar, Estado y
  fallas: en la sub-barra), **Análisis** (cartas de análisis, satélite,
  observaciones de la hora, meteogramas, corte y sondeos), **Pronóstico**
  (Modelo GFS y Lo que pronosticamos), **Verificación** y **Grupo** (la red,
  con sesión). La dirección lo refleja (`#analisis`, `#pronostico`,
  `#verificacion`, `#grupo`, `#smn`...) y los enlaces viejos (`#perfil`,
  `#cartas`) siguen llevando al lugar nuevo.
- **Grupo (antes "Mi perfil") es una red del grupo**, con un menú a la izquierda:
  - **Inicio**: lo que publicó el grupo, lo más nuevo arriba y por día. Mezcla
    las **notas** (lo que vi, me llamó la atención, dudas, preguntas) con los
    **pronósticos publicados**: cada uno muestra sus 4 días, lo pronosticado
    contra lo observado (con los colores del error) y, cuando corresponde,
    insignias ("🎯 temperaturas clavadas", "☔ acertó la lluvia"). Se
    reacciona (👍 útil, 🤝 de acuerdo, 🤔 dudas; 👏 en los pronósticos) y se
    comenta. Arriba se escribe (privada con 🔒); filtros por tipo y buscador
    (texto, persona, #etiqueta, ciudad); "Ver días anteriores" va hacia atrás.
    Tocando un día del pronóstico (🗺️) o "Cartas del día" se abren las cartas
    de diagnóstico de esa fecha, para ver la situación; el botón flotante
    "← Volver al pronóstico" deja de nuevo en esa tarjeta, listo para comentar.
    **📈 Ver el modelo** abre en la tarjeta un gráfico con la temperatura a 2 m
    del GFS de la corrida que había cuando se publicó (la de ~5 h antes), la
    mínima y la máxima pronosticadas (◇) y las observadas (●), y la lluvia del
    modelo. **🌐 Cartas del GFS** abre las cartas y el meteograma de esa
    corrida para esa ciudad. Las corridas se guardan 8 días: para pronósticos
    más viejos lo avisa.
  - **Panorama de un día**: el gráfico de cada pronóstico tiene los valores
    escritos ("26 → **27,2**" = pronosticado → observado). Tocando un día del
    gráfico se abre el panorama de ESA fecha en esa ciudad: lo observado, un
    gráfico de cómo se fue acercando el pronóstico (lo que pronosticó cada
    uno con 3, 2, 1 días de anticipación y el mismo día, y el GFS de ese
    momento) contra lo observado, la tabla con todos los pronósticos y sus
    errores, botones a las cartas del día y a las del día en que se
    pronosticó (lo que se veía), y las notas con esa fecha. ‹ › pasan de
    día. Sirve para ver si un error fue de todos (situación difícil) o de uno.
    (`GET /api/yo/dia?ciudad=&fecha=`.)
  - **Notas para un día que viene**: al publicar, "📅 Hoy / Mañana / Pasado
    mañana / En 3 o 4 días". La nota queda con esa fecha (aparece en el
    panorama de ese día) y con la corrida del GFS de ese momento a las 15 hs
    de ese día: "🗺️ Cartas del pronóstico" las abre, y la nota queda
    flotando encima de las cartas (✕ la oculta; "← Volver a la nota" vuelve).
    Al abrir cualquier nota desde su 📍 pasa lo mismo.
  - **Foto de perfil**: en Mi perfil, "📷 Subir foto". Se achica en el
    navegador, el servidor la recorta cuadrada (320 px, WebP, sin los datos
    del archivo como la ubicación GPS) y aparece en lugar del círculo con la
    inicial en todos lados. Solo la ven los que ingresaron. "Quitar foto"
    vuelve a la inicial.
  - **👁 Ver como pronosticador** (administradores y coordinadores, arriba a
    la derecha): la página se ve con los permisos de un pronosticador común
    (el servidor se los baja de verdad, no es una imitación). Una franja
    amarilla lo recuerda; "Volver a mi vista" lo apaga (si no, se apaga solo
    al día siguiente).
  - **💬 Mensajes** (en el menú y en la barra de abajo del celular, con el
    número de no leídos): chats **privados** (de a dos) y **grupales** (con
    nombre). Se puede adjuntar un **pronóstico publicado** (🌡️ en el chat, o
    "💬 Enviar" en la tarjeta del pronóstico): se ve con su gráfico. Cada uno
    puede pasar un mensaje **propio** al Inicio con "📢 Compartir con el
    grupo" (queda como nota, con el pronóstico adjunto); los de otros no, para
    no publicar lo que alguien escribió en privado. **💡 Dudas y
    sugerencias** abre una conversación con los administradores. Los
    mensajes nuevos llegan solos cada 5 s con la conversación abierta. Los
    administradores pueden ver la base de datos (y con eso, los mensajes): la
    página lo avisa.
  - **🛠️ Administración** (solo rol admin), en el menú de la izquierda:
    - **Verificación**: los parámetros con que se calcula lo observado
      (umbral de lluvia, completitud del día y del viento, superposición de
      la lluvia de 24 h, topes de las categorías de viento) se cambian ahí:
      solo números entre su mínimo y su máximo (el servidor los revisa), con
      quién y cuándo los cambió. Se guardan en la tabla `ajuste` y se usan
      desde el próximo cálculo; "Recalcular" los aplica a los últimos días.
      También se ven las estaciones de cada ciudad y el código de la
      verificación, **solo para leer**: el código no se cambia desde la
      página (sería dejar que alguien ejecute cualquier cosa en el
      servidor); se cambia en el repositorio, con sus tests.
    - **Base de datos**: todas las tablas, de a 100 filas, ordenando por
      cualquier columna y buscando texto. **Solo lectura** (la consulta va
      por la conexión que la base tiene en modo solo lectura) y sin las
      huellas de contraseñas y sesiones.
  - **Letra  A−  100 %  A+** (arriba, junto al tema): achica o agranda la
    letra y toda la página (100, 115, 130 o 150 %); tocando el porcentaje
    vuelve a 100 %. Con zoom de CSS; queda guardado en ese navegador.
  - **Modo Análisis 🤓** (interruptor arriba): sin él, la página muestra lo
    esencial (sin la tabla de cada pronóstico, el gráfico del modelo, los
    textos de ayuda fijos ni los atajos de teclado). Se recuerda en cada
    navegador.
  - **Videos y links**: los links que se pegan en una nota o un comentario
    se pueden tocar. Los de **Instagram, YouTube, TikTok, X, Facebook y
    Vimeo** muestran una tarjeta "▶ Ver el video": el reproductor de ese
    sitio se carga recién al tocarla (la página no se pone lenta y esos
    sitios no reciben nada de quien solo mira el muro). Solo se ven las
    publicaciones públicas.
  - **Compartir desde el celular**: la página se puede instalar como app
    (Chrome en Android: menú ⋮ → "Instalar app" o "Agregar a la pantalla de
    inicio", desde la dirección https). Instalada, aparece en el menú
    **Compartir** de Instagram, YouTube, etc. ("Meteo UNLP"): el link llega
    solo al cuadro de escribir del Inicio. Sin instalarla (o en iPhone, que
    no lo permite): "Copiar enlace" en la app y **📋 Pegar link** en la página.
  - **Perfil** de cada persona (tocando su nombre o avatar): presentación,
    sus números (si se pueden ver), sus publicaciones y la pestaña
    **Pronósticos y errores** (la tabla por plazo y las placas día por día).
    En el propio, "Editar perfil": la presentación y si se muestran los
    números al grupo.
  - **El grupo**: todos, incluidas las firmas sin cuenta.
  - **Reunión sinóptica**: un tablero de tres columnas. **Propuestas**
    (cualquiera agrega), **En discusión** (lo que se está mirando en la
    reunión) y **Conclusión** (el consenso, que queda en el historial). Se
    mueven con botones o arrastrando (en la compu); las mueve quien la
    escribió o un coordinador.
  - **🖥️ Presentar** (coordinadores): lo que está en discusión (o cualquier
    nota, con 🖥️) a pantalla completa, sin menús, con ← → para pasar y los
    botones para concluir ahí mismo.
  - **🗺️ Provincia** (todos): el mismo mapa que la **portada de Pronóstico**
    (ver docs/04-visualizador.md), a pantalla completa para proyectar; ← →
    cambian el modo. Es el **último pronóstico publicado de cada
    ciudad**, todas a la vez sobre el mapa de la provincia, para mirarlas y
    compararlas en la reunión. Cada ciudad tiene una tarjeta con **hoy y
    mañana** (los dos primeros días de su publicación): máxima y mínima, el
    ícono, la temperatura y la probabilidad de cada tramo, y el viento o las
    ráfagas. Es la última versión (con correcciones) del día más nuevo; si una
    ciudad no tiene un pronóstico tan nuevo como las otras, lo dice en naranja
    («del 01/12»). La casilla **Suburbana** cambia a las temperaturas de la
    zona suburbana. Se dibuja en 16:10 (como un proyector) y se escala a la
    pantalla; ⛶ la pone a pantalla completa y se vuelve a leer sola cada 5
    minutos. API: `GET /api/yo/pronostico/provincia`. El contorno de la
    provincia (Natural Earth, dominio público) está en
    `static/placa/mapa_provincia.json` y lo arma `scripts/mapa_provincia.py`.
  - **Métricas del grupo** (coordinadores): la tabla de todas las firmas.
  - **🌆 Isla de calor (La Plata)**: el ΔT = temperatura del Observatorio
    (Campbell y Davis) − La Plata Aero, hora por hora, con pistas (cielo
    despejado, calma, brisa del río, noche de enfriamiento radiativo) y la
    curva de las últimas 36 h (Chart.js). Se actualiza sola cada 5 minutos.
    En la columna derecha (en pantallas chicas, arriba del Inicio).
  - **Verificación de doble filo**: los pronósticos muestran mínima y máxima
    **urbana** y **suburbana**, con 🏆 donde quien pronosticó estuvo más
    cerca que el GFS de ese momento (el modelo no distingue la ciudad del
    campo), y "le ganó al GFS en X de Y".
  - **📈 Ver el modelo en vivo**: además del GFS, lo pronosticado y las
    extremas, la temperatura **medida hora por hora** (SMN y, en La Plata, el
    Observatorio) se dibuja paso a paso y se completa sola mientras llegan
    los datos. **📝 Anotar como duda** lleva el gráfico a la pizarra.
  - **Bot Zari** (una zarigüeya; el bot observador, `ingesta/bot.py`, cada 15 min; su foto es `web/static/iconos/zari.webp`: para cambiarla, reemplazar ese archivo, cuadrado de 320 px): si la presión baja
    3 hPa o más en 3 h, la temperatura baja 4 °C o más en 1 h (sinópticas
    del SMN y el Observatorio), hay una ráfaga de 60 km/h o más o el SYNOP
    informa tormenta, publica una nota ⚡ con #alertanowcasting para que el
    grupo comente. Una sola nota por vuelta y como mucho una alerta por
    estación cada 3 h. El bot no puede ingresar a la página ni aparece en
    "El grupo".
    Cada aviso lleva una **imagen según lo detectado** (`IMAGENES_POR_TIPO`):
    tormenta → rayos del GLM (`satelite_rayos_bsas`, después `satelite_glm`,
    después el infrarrojo); ráfaga → rayos o infrarrojo; caída de temperatura
    → la carta de análisis (`gfs_ana_mslp_jet`) o el infrarrojo; caída de
    presión → la carta de análisis o Air Mass. Si saltaron varias cosas manda
    la primera de `PRIORIDAD` (tormenta, ráfaga, temperatura, presión). Se
    toma la carta archivada más cercana a la hora del aviso (hasta 4 h antes
    o después); como llegan con demora, si todavía no hay, el bot la completa
    en las vueltas siguientes (hasta 8 h). Tocar la imagen abre esa carta.
  - A la derecha: lo de **ayer, pronosticado contra observado**, y las
    preguntas pendientes.

  **Qué ve cada uno**: los pronósticos día por día con lo observado son
  públicos (ya lo eran en Verificación). Los **números** de cada persona
  (errores medios, aciertos) los ven ella, los coordinadores y, si ella lo
  elige en su perfil (🔓), todo el grupo. Las notas privadas, su autor y los
  administradores.
- **Capas no destructivas**: la pizarra guarda la imagen de base (la
  carta, el meteograma) y, aparte, el dibujo como lista de elementos (lápiz,
  A/B, símbolos de tiempo presente, y lo dibujado y medido en el visor). En
  el muro, **👁 Ocultar/Mostrar dibujo** deja ver la carta original; al
  editar la nota, el dibujo sigue siendo editable.
- **Etiquetas por zona**: al anotar desde el visor de una carta con
  coordenadas, la nota propone etiquetas según dónde cayó lo que se dibujó
  o midió (región pampeana, litoral, costa atlántica, río de la plata,
  patagonia, sur de brasil, atlántico sur…). Se pueden cambiar.
- **La pizarra**: al anotar desde el visor de una carta, el pronóstico GFS o
  un meteograma, la nota **pega la imagen** de lo que se estaba mirando (la
  carta con lo que se dibujó encima, el meteograma completo) y se puede
  **marcar encima** con el lápiz (rojo, azul, verde, negro). También se puede
  subir una imagen propia (📎). Esa imagen queda en la nota: en el muro la
  ven todos los que pueden ver la nota. Se guarda en la base (tabla
  `nota_imagen`, en WebP, hasta 1600 px), no en una carpeta pública: solo
  la entrega `/api/yo/notas/{id}/imagen` a quien tiene sesión y permiso.
- **Coordinadores y administradores**: la tabla **"Todo el grupo"** (una
  fila por firma, aunque esa persona no tenga usuario: MAE de mínima y
  máxima del mismo día y del día siguiente, aciertos de lluvia) con "Ver
  detalle", el selector "De:" (por usuario o por firma) y el filtro de
  autor en el muro. Los **administradores** además pueden ver las notas
  privadas de todos ("Incluir las privadas de todos").

Código: `app/meteo/web/cuentas.py` (y `cuentas.sql`, que la web crea sola).

## La placa del pronóstico (🖼️ Placa)

Cada pronóstico del muro (y los que se mandan por mensaje) tiene el botón
**🖼️ Placa**: muestra las dos placas para redes (días 1-2 y días 3-4)
**tal cual las arma el formulario de Pronóstico-UNLP** (el que reemplazó a
Canva), y se pueden bajar como PNG del mismo tamaño (2160 × 2700).

Cómo funciona:

- El servidor ya guardaba cada publicación completa (el mismo JSON que arma
  el formulario: tramos, cielo, probabilidad, viento, ráfagas, el nombre del
  ícono y la descripción extendida). `GET /api/yo/pronostico/placa?objeto=`
  devuelve ese JSON (la última versión, si hubo correcciones; sin la clave
  del equipo). Hace falta haber entrado.
- `static/placa.html` tiene el **diseño copiado** del formulario (su CSS y
  su HTML) y una lógica propia que lo llena con el JSON, con las mismas
  reglas: "Leves del norte", "10 a 40 % prob. de lluvias", "Ráfagas: 50 km/h",
  "MIÉRCOLES" más chico, flechas de viento, letra que se achica si no entra.
- Las imágenes (íconos, logos, termómetros) están copiadas en `static/placa/`.
  html2canvas (el que usa el formulario para exportar) también, así no depende
  de internet.

**Si en Pronóstico-UNLP cambian el diseño de la placa**, se vuelve a copiar con:

```
python servidor/scripts/copiar_placa.py ../Pronostico-unlp/admin.html
```

(la lógica que la llena está en `servidor/scripts/placa_logica.js`; si se
agrega un ícono nuevo, copiarlo a `static/placa/`).

Lo que no se puede reproducir: si alguien editó a mano un casillero de la
placa (el borde naranja "manual" del formulario), ese texto no se publica,
así que acá sale el texto automático. Las publicaciones viejas que se
guardaron resumidas (sin tramos) salen solo con temperaturas.

## Agenda (Grupo → Agenda)

Un calendario mensual de lo analizado. Cada día muestra:
📝 mis notas · 👥 notas compartidas del grupo · ✏️ dibujos sobre cartas
(propios y compartidos) · 🌡️ pronósticos publicados · 🌧 si llovió en alguna
ciudad, y las etiquetas de lo que pasó (frente frío, tormenta…).

Al tocar un día, la **ficha** junta todo: lo que pasó en cada ciudad, las
notas (con sus acciones de siempre: editar, comentar, reaccionar), los dibujos
de ese día (botón para abrir esa carta a esa hora), los pronósticos publicados
y accesos a las cartas de ese día, al panorama pronosticado vs observado y a
**📝 Anotar algo de este día** (privada; se puede compartir).

Arriba de la ficha, **Analizar ese día**: las cartas de Diagnóstico a las 00,
06, 12 o 18 UTC, las series observadas de la ciudad centradas en ese día, el
panorama y Anotar; con ‹ › se pasa al día anterior o siguiente. Al ir a Cartas
desde la agenda aparece «← Volver a la agenda» para volver a la ficha. Si el
día tiene más de 8 días, un aviso recuerda qué queda guardado (análisis,
satélite, rayos, observaciones) y qué no (las cartas del pronóstico GFS).

**📅 Ir al día** desde el feed o un perfil: cada nota (📅) y cada pronóstico
(📅 Día, el día en que se hizo) abre la ficha de su día en la Agenda, con la
nota resaltada y un botón «← Volver» que regresa a la tarjeta.

**Lo que pasó (situaciones)**: las etiquetas del día (sudestada, frente frío,
tormenta…) son AUTOMÁTICAS y de CADA CIUDAD: las calcula la verificación con
los SYNOP horarios de la estación sinóptica de esa ciudad
(`verificacion/etiquetas.py`; criterios en `criterios()`, armados con
`UMBRALES`). En el calendario se elige la ciudad («Lo que pasó en…»; con
«todas», cada etiqueta lleva la sigla de sus ciudades). En la ficha, cada una
muestra su evidencia (por qué se puso), la estación y el enlace a sus SYNOP en
Ogimet. La ayuda («❓ Cómo funciona → Lo que pasó») muestra la tabla de
criterios desde `GET /api/verificacion/situaciones`.

**🔎 Buscar en lo anotado** (arriba del calendario): notas (texto y
etiquetas) y marcas de las series, propias y compartidas, que tengan TODAS las
palabras, sin importar tildes ni mayúsculas ("frente frio" encuentra "Frente
FRÍO"). Filtros: solo notas o solo marcas, ciudad, fechas y solo lo mío. Cada
resultado lleva a la ficha de su día. `GET /api/yo/buscar?q=&tipo=&ciudad=&desde=&hasta=&mias=`.

Una nota cuenta para el día que analiza (`fecha_evento`) o, si no dice, para el
día en que se escribió; los dibujos, para el día (hora argentina) de su carta.
Las privadas de los demás no se ven. En el celular, Agenda (y Reunión,
Métricas, Administración) aparecen en una fila arriba, en Grupo.
`GET /api/yo/agenda?mes=AAAA-MM` y `GET /api/yo/agenda/dia?fecha=`.

## Administración → Actividad (quién usa la página)

Solo administradores. Por persona: último uso, último ingreso, sesiones
abiertas, aparatos (sistema y navegador, sacados del user-agent de cada
sesión), y lo publicado, anotado y enviado en 30 días; abajo, los intentos de
ingreso fallidos de la semana. El «último uso» lo anota la web en la sesión
(`sesion.ultimo_uso`) como mucho una vez cada 10 minutos. No se guarda cada
pedido: para eso están los logs del contenedor web (`docker compose logs
--since 24h web`; Docker conserva ~30 MB). `GET /api/yo/admin/actividad`.

Además, por persona, **por dónde entra** (`sesion.ultima_copia`: 🌐 la copia
pública por Funnel o 🖥️ la completa) y las **visitas por día** de cada copia
(tabla `visita`, también sin cuenta): cada carga de la página (`/api/modo`)
cuenta una persona por día y copia. No se guarda la IP: una huella sha256 de
IP + navegador con una sal que cambia cada día (no se puede seguir a nadie
entre días ni volver a la IP). Se borran a los 400 días.

En los logs de la copia pública aparece la IP real de cada visitante (no
`172.19.0.1`): `web-cartas` corre con `--forwarded-allow-ips "*"` y toma la
que agrega Funnel; es seguro porque solo escucha en 127.0.0.1.

## Análisis → Diagnóstico → ⚡ Celdas GLM (experimental)

Coordinadores y administradores (desde el 23/12/2026; antes, solo administradores).
Está en Análisis → Diagnóstico → ⚡ Celdas (antes, en Administración) y usa el día
(hora argentina) de la fecha y hora elegidas arriba. Velocidad y dirección de las celdas de tormenta a partir
de los rayos del GLM (GOES-19), sin radar. Código:
`app/meteo/cartas/celdas_glm.py`.

**Cómo se calcula**

1. Se bajan del bucket público de NOAA los archivos `GLM-L2-LCFA` del período
   (uno cada 20 s, ~180 por hora; 1 a 3 minutos) y se quedan los destellos de
   la región (Buenos Aires, Uruguay y el sur del Litoral).
2. Se juntan en ventanas de 10 minutos.
3. En cada ventana, los destellos se agrupan en «celdas»: una grilla de 8 km
   con vecinos en las 8 direcciones, con un mínimo de 3 destellos.
4. Cada celda se une con la de la ventana siguiente que esté a menos de 30 km
   de donde se esperaba encontrarla.
5. La velocidad es la recta de mínimos cuadrados de la posición en el tiempo.
   Hacen falta 3 ventanas o más y 18 minutos o más.
6. La confianza sale del error de esa recta:
   - **alta**: 4 puntos o más y menos de 5 km;
   - **media**: menos de 10 km;
   - **baja**: el resto.
7. Si el radio mediano de una celda pasa los 25 km, se marca 🌀 **sistema**.
   Su centro se corre también porque crece o se propaga, así que su
   confianza no pasa de media.
8. Se extrapola dónde estaría la celda en 30 minutos si sigue igual.

**Uso:** en Análisis → Diagnóstico, elegir la fecha y la hora arriba y abrir
⚡ Celdas: muestra los análisis guardados de ese día (hora argentina). Para uno
nuevo, elegir hasta qué hora y el período (60 a 180 min) y apretar ⚡ Analizar.
Corre en segundo plano, de a uno por vez.

**Instalación (una vez).** El contenedor `web` monta el archivo en solo
lectura; `privado/` es la única subcarpeta que se monta con escritura
(`docker-compose.yml`). Hay que crearla antes, con el usuario de siempre
(uid 1000, el mismo que usa el contenedor), no con sudo:

```bash
cd /srv/meteo/codigo/servidor
grep ARCHIVO_DIR .env          # dónde está el archivo (ej. /srv/meteo/archivo)
mkdir -p /srv/meteo/archivo/privado && id -u   # tiene que dar 1000
docker compose up -d web
```

Si falta, el botón ⚡ Analizar avisa en vez de bajar los datos.

**Desde Verificación.** En «Día por día», cada día tiene un botón ⚡ (solo
para coordinadores y administradores) que lleva a Análisis → ⚡ Celdas de ese
día: los análisis guardados que lo tocan y la opción de analizarlo hasta la
hora que se elija (3 h de período por omisión).

API (todo con `requiere_coordinador`: coordinador o admin):

- `GET /api/yo/admin/celdas-glm` devuelve el estado y la lista (los últimos 30;
  con `?dia=AAAA-MM-DD`, todos los de ese día en hora argentina).
- `POST /api/yo/admin/celdas-glm` recibe `{hasta?, minutos}` y lanza un
  análisis (409 si ya hay uno corriendo).
- `GET /api/yo/admin/celdas-glm/{clave}` devuelve un análisis.

**Limitaciones**

- El GLM ve rayos, no lluvia: una celda sin rayos no aparece.
- La posición es la del centro de los destellos, no la del núcleo de reflectividad.
- Dos celdas que se juntan o se separan pueden cortar o mezclar trayectorias.
- La precisión del GLM es de ~8–10 km.

Datos: NOAA GOES-19 GLM.

## Verificación para coordinadores y administradores

- **En la copia pública** (la del link de Funnel), la pestaña Verificación
  aparece entera si se entró con una cuenta de coordinador o administrador.
  El servidor la abre pedido por pedido (`/api/verificacion…`) solo con esa
  sesión: sin cuenta o con una de pronosticador sigue dando 404.
- **📋 Todos los pronósticos del grupo** (al final de Verificación): una fila
  por emisión, día pronosticado y período, con TODOS los campos que cargó el
  formulario (no hay lista fija: si el formulario suma un campo, aparece solo).
  Versión final, original o todas las versiones; buscar; bajar en CSV; y tocar
  el número de una emisión para verla completa, tal cual llegó. Nada que
  parezca una clave (`pass`, `clave`, `token`, `secret`) sale nunca.
  API: `GET /api/yo/pronosticos/todos?desde&hasta&ciudad&version&formato=csv`
  y `GET /api/yo/pronosticos/emision/{id}`.

## Seguridad

- **Quién entra**: Google dice quién es (mail verificado); la tabla `usuario`
  dice si puede pasar. Solo los mails cargados con el comando de abajo. No
  se guarda ninguna contraseña.
- **El ingreso**: OAuth de Google con `state` y PKCE; el canje del código y
  la consulta del mail van servidor a servidor por HTTPS.
- **La sesión**: un token aleatorio en una cookie HttpOnly, Secure y
  SameSite=Lax, que vence a los 30 días. En la base se guarda solo su huella
  (sha256): quien leyera la base no podría usar las sesiones.
- **Pedidos falsificados (CSRF)**: lo que modifica algo exige el encabezado
  `X-Pedido`, que un sitio ajeno no puede agregar.
- **En la copia pública** solo se abren `/auth/...` y `/api/yo/...` (con
  sesión); todo lo demás sigue siendo de solo lectura.
- **Dar de baja** a alguien (`desactivar`) cierra sus sesiones al instante.
- **Imágenes subidas**: el servidor las abre y las vuelve a codificar (WebP):
  lo que se guarda es siempre una imagen limpia, nunca el archivo tal cual llegó.
- **Backup**: las notas (y sus imágenes, que están en la base) son datos del grupo que no se pueden recuperar si se
  rompe el disco. Conviene la copia diaria fuera de la PC (pendiente).

## Puesta en marcha (una sola vez)

### 1. Credenciales de Google (gratis)

1. Entrar a https://console.cloud.google.com con una cuenta de Google del
   grupo y crear un proyecto (ej. "Pronostico UNLP").
2. **APIs y servicios → Pantalla de consentimiento de OAuth**: tipo
   *Externo*; nombre de la app ("Cartas Pronóstico UNLP"), mail de soporte.
   Permisos: solo `openid`, `email` y `profile` (son básicos: no hace falta
   que Google revise la app). Publicarla ("En producción"); si se deja en
   "Prueba", hay que agregar cada mail como usuario de prueba.
3. **Credenciales → Crear credenciales → ID de cliente de OAuth** → tipo
   *Aplicación web*. En **URI de redireccionamiento autorizados** poner,
   exacto:

       https://meteo-fcag.tail6408fd.ts.net/auth/google/volver

4. Copiar el **ID de cliente** y el **secreto** al `.env` del servidor:

       GOOGLE_CLIENT_ID=xxxxxxxx.apps.googleusercontent.com
       GOOGLE_CLIENT_SECRET=xxxxxxxx
       URL_PUBLICA=https://meteo-fcag.tail6408fd.ts.net

   (El secreto no se comparte ni se sube a GitHub: `.env` no está en el repo.)

5. `docker compose up -d` (para que la web lea el `.env`).

**Si cambia la dirección** (por ejemplo, al renombrar la máquina en Tailscale
el 21/12/2026: `tifon-to-be-filled-by-o-e-m` → `meteo-fcag`), hay que
actualizar las dos cosas a la vez: la URI de redirección en Google Cloud
(se puede dejar también la vieja un tiempo) y `URL_PUBLICA` en `.env`,
y después `docker compose up -d web web-cartas`. Las sesiones, la app
instalada y los avisos push quedan atados a la dirección vieja: cada
usuario vuelve a entrar y, si los usaba, reinstala la app y reactiva los avisos.

### 2. Dar de alta a los pronosticadores

```bash
docker compose exec web python -m meteo.web.cuentas agregar --email ana@gmail.com --nombre "Ana" --firma "Ana"
docker compose exec web python -m meteo.web.cuentas agregar --email coord@gmail.com --nombre "Coordi" --rol coordinador --firma "Coordi"
docker compose exec web python -m meteo.web.cuentas listar
docker compose exec web python -m meteo.web.cuentas desactivar --email ana@gmail.com
```

**Con contraseña (sin Google).** Se puede entrar con el mail **o** un nombre
de usuario, y una contraseña. Guardamos solo su huella (scrypt), nunca la
contraseña; después de 5 intentos fallidos se frena 15 minutos.

```bash
# alta con nombre de usuario y contraseña temporal al azar (la muestra una sola vez)
docker compose exec web python -m meteo.web.cuentas agregar --email dylan@hotmail.com --nombre "Dylan" --firma "Dylan" --usuario meteodylan --con-clave
# o poner una contraseña elegida (la pide sin mostrarla; no queda en el historial)
docker compose exec web python -m meteo.web.cuentas clave --email dylan@hotmail.com --elegir
# si alguien se olvidó la suya: generarle otra temporal
docker compose exec web python -m meteo.web.cuentas clave --email dylan@hotmail.com
```

**Para el lanzamiento, a todos de una vez:** una clave temporal DISTINTA a
cada usuario activo que todavía no tiene (no la misma para todos: con una
común, cualquiera podría entrar como otro hasta que la cambie). Se muestran
una sola vez, en una tabla, para pasarle a cada uno la suya por privado.

```bash
docker compose exec web python -m meteo.web.cuentas claves-iniciales
# (con --todos, también a los que ya tenían: se las reemplaza)
```

La que pone el administrador es **temporal**: al entrar, la página pide
elegir una propia (10 caracteres o más). Cada uno la cambia cuando quiera con 🔑.

`--firma` es cómo firma los pronósticos en el portal (el campo "publicado
por": "Mate", "Micaela", "Leo"...). Se puede repetir si firmó de varias
formas. Sin firma, el perfil anda pero "Mis pronósticos" queda vacío.
Roles: `pronosticador` (por defecto), `coordinador` (ve las métricas de
todos y marca preguntas tratadas) y `admin` (además puede borrar cualquier nota).

## Pendiente

- Adjuntos en las notas: PDF de bibliografía y videos como links (las imágenes ya se pueden pegar).


## Cuentas para todas las firmas de una vez

```
docker compose exec web python -m meteo.web.cuentas firmas
docker compose exec web python -m meteo.web.cuentas alta-firmas --juntar "Matias,Mate" --excluir "Equipo FCAG" --probar
docker compose exec web python -m meteo.web.cuentas alta-firmas --juntar "Matias,Mate" --excluir "Equipo FCAG"
docker compose exec web python -m meteo.web.cuentas mail --email matias@sin-mail.invalid --nuevo su.mail@gmail.com
```

`firmas` lista cada firma de los pronósticos, cuántos publicó y de quién es (y
avisa las que solo difieren en mayúsculas, tildes o espacios). `alta-firmas`
crea UNA cuenta por persona para las firmas sin cuenta: junta solas las que
solo difieren en eso y, con `--juntar`, las que uno sabe que son de la misma
persona (si una ya tiene cuenta, las otras se le suman). Cada cuenta sale con
un nombre de usuario para entrar sin mail y una contraseña temporal distinta,
que se imprime una sola vez. El mail queda provisorio (`usuario@sin-mail.invalid`,
dominio reservado que no existe); con `mail` se pone el real y desde ahí puede
entrar también con Google. La tabla del grupo (Perfil → Grupo) muestra una
fila por persona, con todas sus firmas.


## Avisos (la 🔔) y avisos al celular

La 🔔 de arriba avisa, a la persona afectada (nunca a quien lo hizo), cuando:
comentan o reaccionan a una nota o a un pronóstico suyo, responden un
comentario suyo, le escriben en una conversación o un coordinador trata su
pregunta en la reunión. Los parecidos se juntan mientras no se leyeron («Leo y
Beto comentaron tu nota»). Tocar un aviso lleva a esa publicación sola (o al
chat) y lo marca leído. Código: `web/avisos.py`; tablas `notificacion`,
`push_suscripcion` y `push_clave`.

**Al celular (Web Push):** desde la 🔔, «📱 Avisarme en este dispositivo». Solo
desde la dirección https (la copia de Tailscale Funnel), no desde
http://IP:8080. En Android anda desde el navegador; en iPhone hay que instalar la
página en la pantalla de inicio (iOS 16.4 o más) y abrirla desde ese ícono. La
clave VAPID del servidor se crea sola la primera vez (tabla `push_clave`; la
privada no se muestra en la pestaña Tablas). Por seguridad solo se aceptan
direcciones de los servicios de avisos de Google, Apple, Mozilla y Microsoft.
El servidor tiene que poder salir a internet hacia esos servicios.


## Reportes con ubicación sobre las cartas

Una publicación puede llevar **dónde y cuándo** se vio lo que cuenta (botón 📍
en el cuadro de publicar o en la nota completa): con el **GPS del celular** (solo
desde la dirección https) o **tocando el mapa**, y la hora en que se vio (por
defecto, ahora; se puede contar algo de días atrás). El mapa tiene un **buscador**:
mientras se escribe, las estaciones de la plataforma y lugares de referencia; con
Enter, OpenStreetMap (Nominatim: solo con Enter y como mucho una búsqueda por
segundo, como pide su regla de uso; lo escrito se le manda a OpenStreetMap).
Las publicaciones viejas se ubican editándolas (✏️): la hora que se propone es
la de la carta desde donde se escribieron o la de la publicación. Se guarda en el contexto de
la nota (`lat`, `lon` con 4 decimales, `visto` en UTC; se validan rangos y fecha).

En el visor de cartas (análisis, satélite, rayos...), el botón **📝** de arriba
muestra en su lugar las publicaciones vistas cerca de la hora de la carta (±1,
±3 —por defecto—, ±6 o ±12 h). Arranca **apagado**; si hay reportes cerca de
esa hora, titila y muestra cuántos. Pin azul las propias, rojo las del grupo
(📷 si tienen imagen, 🎬 si tienen video); tocando uno se ve la publicación ahí
mismo, con la imagen y el video (YouTube, Instagram, TikTok, X...) listos. Usa las mismas coordenadas de cada carta que las medidas (las del
satélite de NOAA, después de calibrarlo). Solo se ven las compartidas y las
propias. `GET /api/yo/notas/mapa?desde=&hasta=` (por la hora en que se vio).
