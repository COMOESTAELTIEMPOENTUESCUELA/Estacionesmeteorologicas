# Reportes de la comunidad en el servidor

Hasta ahora, el formulario de `ciencia-ciudadana.html` mandaba los reportes a
un Google Apps Script (planilla + Drive), y el servidor copiaba lo publicado
cada 30 minutos. Ahora el servidor también puede **recibirlos directamente** y
pasa a ser la fuente de verdad:

```
formulario ──POST──► /api/comunidad/reporte ──► reporte_comunidad (estado = pendiente)
                                                     │  un coordinador lo revisa
                                                     ▼
página pública ◄──GET── /api/comunidad/reportes ◄── solo lo aprobado, sin datos personales
```

Mientras la página siga mandando al Apps Script, todo funciona como antes: la
ingesta sigue copiando la planilla (ver `ingesta/fuentes/comunidad.py`).

## Acuerdo entre la página y el servidor

Servidor público: `https://meteo-fcag.tail6408fd.ts.net`. Solo acepta envíos
desde la página de las escuelas (`COMUNIDAD_ORIGENES`, por defecto
`https://comoestaeltiempoentuescuela.github.io`).

### Enviar un reporte: `POST /api/comunidad/reporte`

Cuerpo **JSON** (`Content-Type: application/json`). La foto va adentro, en base64.

| Campo | Qué es |
|---|---|
| `tipo` | `cielo`, `lluvia`, `rocio`, `escarcha`, `granizo`, `niebla` u `otro` |
| `escuela` | un `id` de `/api/comunidad/escuelas`, u `otro` (entonces van `lat`, `lon` y `lugar`; se redondean a ~1 km) |
| `grado` | opcional, por ejemplo `"4.º grado"` (se publica solo la escuela) |
| `reportero` | opcional: **solo lo ven los coordinadores**, nunca se publica |
| `resumen` | opcional, hasta 1000 caracteres |
| `cielo` | si `tipo` es `cielo`: `{"nubes": [...], "octas": 0-8, "sol": ..., "extras": [...]}` |
| `lluvia_mm`, `instrumento`, `periodo` | si `tipo` es `lluvia` (mismos valores que el formulario actual) |
| `foto` | opcional: JPEG, PNG o WebP en base64 (puede empezar con `data:image/...;base64,`). La página la achica antes (lado mayor 1600 px) |
| `sitio_web` | campo **oculto**, siempre vacío: es la trampa para bots |

- `nubes`: `cumulus`, `stratus`, `stratocumulus`, `nimbostratus`, `altocumulus`, `altostratus`, `cirrus`, `cumulonimbus` (las 8 tarjetas del formulario). Si `octas` > 0, al menos una.
- `sol`: `si`, `parcial`, `no` (¿se ve el sol?). Opcional.
- `extras`: `lluvia`, `truenos`, `niebla`, `viento`.

Respuestas: `200 {"ok": true, "id": N}` · `400` dato inválido (el `detail` dice
cuál) · `403` no vino de la página · `413` muy grande · `429` demasiados envíos.

### Leer

- `GET /api/comunidad/escuelas` → `[{"id", "nombre", "planilla", "lat", "lon"}]` (`planilla` = el valor del `<select>` actual, por ejemplo `"EP 23 Bavio"`) (sale de `config/estaciones.yaml`, `comunidad.escuelas`).
- `GET /api/comunidad/reportes?dias=7` (o `?desde=2026-12-10&hasta=2026-12-12`, días argentinos; filtros opcionales `tipo=niebla,rocio` y `escuela=ep23_bavio,ep34_malagamba`) → lo aprobado: `id, ts (UTC), tipo, escuela, escuela_nombre, lat, lon, cielo, lluvia_mm, instrumento, periodo, resumen, foto_url`.
- `GET /api/comunidad/fotos/{id}.jpg` → la foto, solo si el reporte está aprobado.

### Moderar (coordinadores, con sesión; los POST llevan `X-Pedido: libreta`)

- `GET /api/yo/comunidad/reportes?estado=pendiente|aprobado|dudoso|rechazado|todos&dias=30`
- `GET /api/yo/comunidad/fotos/{id}.jpg`
- `POST /api/yo/comunidad/reportes/{id}/estado` con `{"estado": "aprobado", "nota": "..."}`

Lo que no está aprobado queda con `qc = 4`, así no entra en las sumas de lluvia.

## Cómo se cuida el buzón

Es lo único de la copia pública que acepta envíos de cualquiera:

- **Origen:** solo desde la página de las escuelas (encabezado `Origin`).
- **Tamaño:** 4,5 MB por pedido y 3,2 MB de foto.
- **La foto se guarda de nuevo desde cero:** achicada y **sin EXIF** (los celulares guardan ahí el GPS de dónde se sacó).
- **Límite por IP:** 5 cada 10 minutos y 20 por día. Se guarda un hash de la IP con una sal secreta (`privado/comunidad/sal.txt`), no la IP.
- **Trampa:** si viene lleno `sitio_web`, se contesta «ok» y no se guarda nada.
- **Tope:** 300 reportes nuevos por día, entre todos.
- **Fotos:** en `ARCHIVO_DIR/privado/comunidad/fotos`. La copia pública solo puede escribir en esa carpeta.

## Puesta en marcha (una vez)

```bash
cd /srv/meteo/codigo/servidor
mkdir -p "$(grep '^ARCHIVO_DIR=' .env | cut -d= -f2)/privado/comunidad"   # antes del build
git pull && docker compose up -d --build
# Lo que nunca se publicó de la planilla (pendiente, dudoso, rechazado):
docker compose exec ingesta python -m meteo.herramientas.importar_reportes --probar
docker compose exec ingesta python -m meteo.herramientas.importar_reportes
```

La carpeta se crea a mano para que quede a nombre de tu usuario (uid 1000, el
mismo del contenedor). Si la crea Docker, queda a nombre de root y la web no
puede guardar las fotos.

## Panel para administrar la página: `/escuelas`

Es una página **aparte de la plataforma del grupo de pronóstico**, porque son
dos proyectos distintos (el grupo y el proyecto de extensión) con gente en
común y gente que está en uno solo. Dirección:
`https://meteo-fcag.tail6408fd.ts.net/escuelas`.

| Parte | Qué hace |
|---|---|
| 📨 Reportes | Aprobar, marcar dudoso o rechazar los reportes (con la foto y quién lo mandó) |
| 📰 Noticias | Escribir, editar, publicar o borrar noticias, con una imagen opcional |
| 🖼️ Galería | Imágenes (se suben) y videos (enlace de YouTube, pueden ser «no listados») con descripción y escuela |
| ⬇️ Datos de las EMAs | Descargar un CSV de una EMA (hasta un año). **Los datos se venden: no se comparten fuera** |
| 👥 Cuentas | Solo administradores: sumar gente del proyecto y dar o quitar el permiso |

### Una lista de cuentas, dos proyectos

Cada cuenta tiene dos marcas (tabla `usuario`):

- `grupo`: está en el grupo de pronóstico. Todas las cuentas de antes, sí.
- `escuelas`: puede usar el panel de las escuelas. Los administradores, siempre.

| Persona | grupo | escuelas | Qué ve |
|---|---|---|---|
| Solo del grupo de pronóstico | sí | no | la plataforma |
| De los dos proyectos | sí | sí | la plataforma y `/escuelas` (botón 🏫 Escuelas en el perfil) |
| Solo del proyecto de las escuelas | no | sí | **solo `/escuelas`** |

A alguien solo de las escuelas **el servidor** le niega todo lo del grupo
(notas, chat, pronósticos, personas…): no alcanza con esconder botones, porque
cualquiera puede pedir una dirección a mano (`app.py`, `solo_su_proyecto`).
Tampoco aparece en las listas del grupo. Si entra a la plataforma, lo manda a `/escuelas`.

Para sumar a un docente: en **👥 Cuentas**, nombre y su mail de Google. Entra con
«Ingresar con Google» en `/escuelas`. Si el mail ya tenía cuenta del grupo, solo
se le suma el permiso.

Las imágenes se achican en el navegador, el servidor las vuelve a achicar y les borra
los datos EXIF (como las fotos de los reportes), y se guardan en
`<ARCHIVO_DIR>/privado/comunidad/pagina/`. Lo que está en borrador no se ve afuera, ni su imagen.

### Lo que lee la página pública (para el otro chat)

Desde `https://meteo-fcag.tail6408fd.ts.net` (permitido para el origen de GitHub Pages):

- `GET /api/pagina/noticias?n=20` → `[{id, titulo, cuerpo, fecha, imagen_url}]`.
  `cuerpo` es texto plano; los párrafos van separados por una línea en blanco.
  **Mostrarlo con `textContent`, nunca con `innerHTML`.**
- `GET /api/pagina/galeria?n=60` → `[{id, tipo: "imagen"|"video", titulo, descripcion, fecha,
  escuela_id, escuela_nombre, imagen_url, video_url, miniatura_url}]`.
  Para videos, `video_url` es para un `<iframe>` de youtube-nocookie.
- Las `imagen_url` son relativas (`/api/pagina/imagenes/…`): anteponer la dirección del servidor.

## 🧩 Secciones editables de la página de inicio

Como un WordPress chico: en `/escuelas` → **Secciones de la página**, cada
sección tiene un formulario, una vista previa con el estilo de la página y
versiones anteriores para deshacer. Secciones: aviso destacado, portada,
contadores, «por qué lo hacemos» y el equipo (los campos están en
`app/meteo/web/secciones.py`, `SECCIONES`).

La página lee `GET /api/pagina/secciones`: devuelve **solo las secciones que
alguien editó**, `{clave: {campo: valor}}`. Lo que no viene, la página lo
muestra como lo trae escrito en el HTML; si el servidor no contesta, también.
Todo es texto plano: mostrarlo con `textContent`.

## 🛰️ Cada reporte comparado con el satélite (como GLOBE)

La ingesta (tarea `satelite_reportes`, cada 20 min) toma los reportes de
cielo y niebla (no rechazados, de los últimos 60 días, con más de 90 min) y
busca el escaneo del GOES-19 más cercano (±10 min). En un círculo de 12 km
alrededor de la escuela lee tres productos de nivel 2 de NOAA (solo esa
ventanita, ~1 MB por reporte):

| Producto | Qué da |
|---|---|
| ABI-L2-ACMF (máscara de nubes) | fracción nublada → «octas del satélite» |
| ABI-L2-ACHAF (altura del tope) | km → nubes bajas (< 2 km), medias (2-6) o altas (> 6) |
| ABI-L2-ACTPF (fase del tope) | agua, sobreenfriada, mixta o hielo |

Resultado en la tabla `reporte_satelite` (`meteo/satelite/reportes.py`):
cobertura `coincide` (±2 octas), `mas_suelo` o `mas_satelite`, si coincide
el nivel, y un `mensaje` para los chicos.

- `GET /api/comunidad/reportes`: cada reporte trae `satelite` (o `null`).
- `GET /api/comunidad/satelite/resumen?dias=365`: cuántas coincidencias, en
  total y por tipo de nube.
- En el panel se ve al moderar: si el satélite vio algo muy distinto, mirar
  la foto.
