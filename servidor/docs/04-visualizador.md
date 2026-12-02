# 4. Visualizador web

Se abre en el navegador:

- desde tu casa: **http://192.168.0.100:8080**
- desde cualquier lugar con Tailscale: **http://100.84.41.62:8080**

(El puerto se puede cambiar con `WEB_PUERTO=` en `.env`.) No está publicado a
internet: el router no lo expone, así que solo lo ven los equipos de tu red
y los de tu cuenta de Tailscale.

## Pestañas

Las EMAs y las estaciones de superficie del SMN son datos de naturaleza
distinta, por eso cada red tiene su vista:

| | EMAs (automáticas) | Estaciones SMN (sinópticas) |
|---|---|---|
| Frecuencia | cada 5–15 min | cada 1–3 h |
| Qué miden | pocas variables, continuas | muchas: también nubes, visibilidad, tiempo presente |
| Vista | **meteograma** (paneles apilados) | **tabla de observaciones** (como el parte del SMN) |
| Lluvia | por hora (barras) | por períodos fijos (6 h, 24 h) |

| Pestaña | Qué muestra |
|---|---|
| **Mapa** | ● EMAs y ■ estaciones SMN, con filtros para ver cada red. Color = estado: ✓ al día, ! demorada, ✕ sin datos. Tocá una estación para ir a su vista. |
| **EMAs** | Resumen de hoy de toda la red (temperatura, máx/mín desde las 00, humedad, lluvia desde las 9) y el **meteograma** de la estación elegida: temperatura y rocío, humedad, presión, lluvia por hora, viento, dirección y radiación (solo los paneles de lo que la estación mide). Todos los paneles comparten el eje de tiempo y quedan alineados. Si la estación mide viento, abajo aparece la **rosa de los vientos** del período. |
| **Estaciones SMN** | Resumen de los últimos días (máx/mín de las observaciones horarias y lluvia de 24 h de las 9) y la **tabla de observaciones** de la estación elegida: tiempo presente en palabras (código ww de la OMM), nubosidad en octavos, temperatura, rocío, humedad (calculada de T y Td), viento con **barbas** (convención del hemisferio sur: el palo apunta de dónde viene el viento; media pluma = 5 nudos, pluma = 10, triángulo = 50; círculo = calma), presión, visibilidad, lluvia por período y extremos. Pasando el mouse por la hora se ve el mensaje SYNOP original. Rosa de los vientos de las observaciones del período. Descarga en CSV. |
| *Período (EMAs y SMN)* | Tres modos: **los últimos N días** (como siempre); **un día** (00 a 24 hs de Argentina, con ◀ ▶ para pasar de día); o un **período** desde/hasta, para mirar un evento (hasta 60 días en las EMAs y 31 en el SMN). El CSV y el link a Ogimet siguen al período elegido. |
| **Comparar** | Una variable, hasta 8 estaciones de cualquier red, de 24 h a 1 año. Cortes de datos visibles, lluvia acumulada, tabla y CSV. |
| **Lluvia diaria** | Tabla de 9 a 9 de todas las fuentes, incluidos los reportes de la comunidad con su instrumento. Se eligen las estaciones a mostrar, agrupadas por tipo (EMAs, SMN, convencionales, comunidad; botón "Todas/Ninguna" por grupo; la elección queda guardada en el navegador). "Separadas por tipo" muestra un bloque por grupo; "Todas juntas" las ordena por nombre con una franja de color que indica el tipo. Período: últimos N días, un día o un período (evento). "–" = sin datos (no es lo mismo que 0); ⚠ = incluye lluvia sospechosa. |
| **Estado de la red** | Última corrida de cada tarea de ingesta y sus errores. **Cortes y mantenimiento de las EMAs**: % de datos recibidos, cortes detectados solos y la bitácora donde se anota la causa (internet, luz, mantenimiento…), con las horas perdidas por cada una. |

## Cómo está hecho

```
navegador ──► web (FastAPI, puerto 8080)
                ├── /              la página: app/meteo/web/static/index.html
                ├── /api/...       los datos, en JSON o CSV
                └── /api/docs      documentación automática de la API (probala)
                         │
                         ▼  SOLO LECTURA (la API no puede modificar la base)
                    base de datos
```

- **API** (`app/meteo/web/app.py`): cada dirección `/api/...` hace una consulta SQL
  y devuelve el resultado. Se puede usar desde cualquier programa:

  ```python
  import pandas as pd
  url = "http://100.84.41.62:8080/api/series?variable=temp&estacion=bavio&estacion=omm_87593&dias=30&formato=csv"
  df = pd.read_csv(url, parse_dates=["ts"])
  ```

  Otras direcciones útiles: `/api/estacion/{id}/meteograma?dias=2`,
  `/api/emas/resumen`, `/api/sinoptica/{id}/observaciones?dias=1&formato=csv`,
  `/api/sinopticas/resumen?dias=3`. Todas están documentadas en `/api/docs`.

  Parámetros de `/api/series`: `variable`, `estacion` (repetible, máx. 8),
  `dias` o `desde`/`hasta` (ISO, UTC), `paso` (`crudo`, `hora`, `dia` o `auto`),
  `formato` (`json` o `csv`). Con `auto`: crudo hasta 3 días, horario hasta 60 y
  diario después. La lluvia se suma; lo demás se promedia; los datos con qc = 4 no
  se incluyen.

- **Página**: HTML + JavaScript sin "frameworks". Usa Leaflet (mapa) y Chart.js
  (gráficos), guardados dentro del servidor (`static/vendor/`), así que no
  depende de servicios externos (salvo los mosaicos del mapa de OpenStreetMap).
- **Colores**: paleta probada para daltonismo; cada estación conserva su color
  mientras esté seleccionada; los estados llevan ícono y texto, no solo color.
  Tiene modo oscuro automático (según la configuración del dispositivo).

## Rosa de los vientos

16 direcciones; el largo de cada pétalo es el % del tiempo (o de las
observaciones) en que el viento vino de esa dirección, apilado por velocidad
(2–10, 10–20, 20–30 y 30+ km/h, de claro a oscuro). Las calmas (< 2 km/h) se
informan aparte.

## Promedios de la dirección del viento

Cuando se agrega por hora o por día, la dirección del viento se promedia en
forma **circular** (promedio de seno y coseno): el promedio común de 350° y 10°
daría 180° (sur) cuando los dos son vientos casi del norte.

## Contraseña (opcional)

Si en `.env` se completan `WEB_USUARIO` y `WEB_CLAVE`, toda la página y la
API piden usuario y contraseña (autenticación básica de HTTP: el navegador
muestra una ventanita y la recuerda). Si se dejan vacíos, no pide nada.

```bash
nano .env                          # completar WEB_USUARIO= y WEB_CLAVE=
docker compose up -d web           # recrea el contenedor con la clave nueva
```

Para generar una clave: `openssl rand -base64 12`. Conviene ponerla antes de
abrir la página al público con Tailscale Funnel: ahí viaja cifrada (HTTPS).
Por `http://` en la red de la casa viaja legible, pero no sale de la casa.
Cada intento fallido espera 1 segundo, para frenar a quien prueba claves.

## Recorridos guiados

Además de la ayuda de referencia (❓, con buscador), hay **recorridos guiados**:
la página lleva paso a paso, oscurece todo menos el elemento del que habla y
muestra una tarjeta con la explicación («Siguiente», «Anterior», flechas del
teclado, Esc para salir). Se empiezan desde ❓ → «Recorridos guiados», con la
dirección `#recorrido` (el de primeros pasos), y a quien entra por primera vez
se le ofrece una sola vez.

Recorridos: Primeros pasos · Qué está pasando ahora · Analizar un evento ·
Pronóstico y verificación · Participar en el grupo (con sesión).

Están en `RECORRIDOS` (al final de `web/static/index.html`): cada paso tiene un
selector del elemento real, un título, un texto y, si hace falta, a dónde ir
antes (`antes: () => irGrupo(...)`). Si el elemento no existe o no se ve (copia
pública, sin sesión, celular), el paso se saltea solo: agregar un paso es
sumar una línea. Los recorridos hechos quedan marcados con ✓ en ese navegador.


## Portada de Pronóstico (el pronóstico del grupo en toda la provincia)

Al entrar a **Pronóstico**, la primera parte es la **Portada**: el último
pronóstico publicado de cada ciudad, todas a la vez sobre el mapa de la
provincia de Buenos Aires (cada tarjeta unida a su ciudad). Es pública, como
«Lo que pronosticamos» (`GET /api/pronostico/provincia`, también en la copia de
Funnel).

- **Resumen**: «Hoy y mañana» o «Días 3 y 4». Cada día con la máxima (naranja)
  y la mínima (celeste), y cada tramo con su ícono, temperatura y probabilidad;
  en los días 3 y 4, la descripción. Abajo, el viento o las ráfagas del día.
- **Todo de un día**: un día con todo lo que se pronostica: máxima y mínima
  urbana y suburbana («sub.»), y por tramo el cielo, la temperatura, la
  probabilidad, el viento (intensidad y dirección) y las ráfagas, más la
  descripción.
- Las fechas salen del pronóstico más nuevo; cada ciudad muestra lo suyo para
  esa fecha. Si una ciudad está atrasada, lo dice en naranja («del 01/12») y
  donde no llega, «Sin pronóstico para ese día».
- **Suburbana**: en el resumen, las temperaturas de la zona suburbana.
- **⛶ Pantalla completa**: el mismo mapa que la reunión sinóptica (Grupo →
  Reunión → 🗺️ Provincia), con ← → para cambiar de modo.
- En el celular (pantallas angostas) las tarjetas van una debajo de la otra,
  sin el mapa, empezando por La Plata.
- El modo y la casilla se recuerdan en el navegador.
