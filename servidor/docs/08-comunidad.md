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

- `nubes`: `cumulos`, `altocumulos`, `cirros`, `estratos`, `nimboestratos`, `cumulonimbos`. Si `octas` > 0, al menos una.
- `sol`: `brilla`, `entre_nubes`, `no_se_ve`, `noche`.
- `extras`: `lluvia`, `truenos`, `niebla`, `viento`.

Respuestas: `200 {"ok": true, "id": N}` · `400` dato inválido (el `detail` dice
cuál) · `403` no vino de la página · `413` muy grande · `429` demasiados envíos.

### Leer

- `GET /api/comunidad/escuelas` → `[{"id", "nombre", "lat", "lon"}]` (sale de `config/estaciones.yaml`, `comunidad.escuelas`).
- `GET /api/comunidad/reportes?dias=7` → lo aprobado: `id, ts (UTC), tipo, escuela, escuela_nombre, lat, lon, cielo, lluvia_mm, instrumento, periodo, resumen, foto_url`.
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
