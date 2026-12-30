"""
API web + visualizador.

Qué es una API: un conjunto de direcciones (URLs) que devuelven DATOS en vez de
páginas. Por ejemplo:

    /api/series?estacion=bavio&estacion=ema_blanca&variable=temp&dias=3

devuelve en JSON la temperatura de esas dos estaciones en los últimos 3 días.
La página (static/index.html) le pide los datos a estas URLs y los dibuja.
Cualquier otro programa (un script de Python, una planilla) puede usar las
mismas URLs: ?formato=csv devuelve un CSV listo para abrir en Excel.

Seguridad:
- Todas las consultas abren la base en modo SOLO LECTURA
  (default_transaction_read_only): aunque hubiera un error en el código, la
  API no puede modificar ni borrar nada.
- Los parámetros nunca se pegan dentro del texto SQL: van aparte (%s), así
  que no hay "inyección SQL" posible.

Arranque (lo hace docker compose):
    uvicorn meteo.web.app:app --host 0.0.0.0 --port 8080
"""
import asyncio
import base64
import csv
import io
import json
import logging
import mimetypes
import math
import os
import re
import secrets
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import yaml
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from ..verificacion import puntajes
from ..verificacion.etiquetas import ETIQUETAS, UMBRALES

DSN = os.environ.get("DATABASE_URL", "postgresql://meteo:meteo@db:5432/meteo")
ESTATICOS = Path(__file__).parent / "static"
mimetypes.add_type("application/manifest+json", ".webmanifest")     # el manifest de la app instalable

# Un "pool" mantiene unas pocas conexiones abiertas y las reutiliza: abrir una
# conexión nueva por cada pedido sería lento.
pool = ConnectionPool(
    DSN, min_size=1, max_size=4, open=False,
    kwargs={"options": "-c default_transaction_read_only=on -c statement_timeout=20000",
            "row_factory": dict_row},
)

# Lo ÚNICO que la web escribe: los dibujos de análisis sobre las cartas, la
# bitácora de las estaciones (fallas y mantenimiento) y las cuentas y la
# libreta de los pronosticadores (cuentas.py). Va por una conexión aparte,
# para que todo lo demás siga en solo lectura. En la copia pública (modo
# cartas) solo se usa para las cuentas: el resto de la escritura no está
# permitido ahí (ver solo_lo_permitido).
pool_escritura = ConnectionPool(
    DSN, min_size=0, max_size=2, open=False,
    kwargs={"options": "-c statement_timeout=10000", "row_factory": dict_row},
)
# Tablas que crea la propia web al arrancar (si no existen).
TABLAS_PROPIAS = [Path(__file__).parent / "dibujos.sql", Path(__file__).parent / "incidentes.sql",
                  Path(__file__).parent / "cuentas.sql", Path(__file__).parent / "placas.sql",
                  Path(__file__).parent / "personal.sql", Path(__file__).parent / "comunidad.sql",
                  Path(__file__).parent / "pagina.sql"]


@asynccontextmanager
async def ciclo_de_vida(_app):
    pool.open()   # al arrancar
    if pool_escritura:
        pool_escritura.open()
        for sql in TABLAS_PROPIAS:
            try:
                with pool_escritura.connection() as conn:
                    conn.execute(sql.read_text(encoding="utf-8"))
            except Exception as ex:      # sin la tabla, la web anda igual (sin esa parte)
                logging.getLogger(__name__).warning("tabla de %s: %s", sql.stem, ex)
    yield
    pool.close()  # al apagar
    if pool_escritura:
        pool_escritura.close()


app = FastAPI(title="Servidor meteorológico", docs_url="/api/docs", redoc_url=None, lifespan=ciclo_de_vida)

# Cuentas de los pronosticadores: ingreso con Google, perfil y libreta.
from . import cuentas  # noqa: E402

cuentas.configurar(pool, pool_escritura)
app.include_router(cuentas.router)
from . import avisos  # noqa: E402  (la 🔔 y los avisos al celular)

app.include_router(avisos.router)
from . import placas  # noqa: E402  (archivo de placas: redibujadas y originales)

app.include_router(placas.router)
from . import personal  # noqa: E402  (pronósticos personales, privados, y su verificación)

app.include_router(personal.router)
from . import alertas  # noqa: E402  (🚨 alertas del SMN guardadas y qué pasó)

app.include_router(alertas.router)
from . import comunidad  # noqa: E402  (reportes de la comunidad que llegan al servidor y su moderación)

app.include_router(comunidad.router)
from . import pagina  # noqa: E402  (🏫 administración de la página de las escuelas: noticias, galería, datos)

app.include_router(pagina.router)
from . import secciones  # noqa: E402  (🧩 secciones editables de la página de inicio de las escuelas)

app.include_router(secciones.router)


# ---------------------------------------------------------------------------
# Contraseña (opcional)
# ---------------------------------------------------------------------------
# Si en .env están WEB_USUARIO y WEB_CLAVE, toda la página y la API piden
# usuario y contraseña ("autenticación básica" de HTTP: el navegador muestra
# una ventanita y la recuerda). Si no están, la página queda abierta como
# antes. Ojo: viaja cifrada solo con HTTPS (Tailscale Funnel lo tiene); por
# http:// en la red de la casa viaja legible, pero ahí no sale de la casa.
WEB_USUARIO = os.environ.get("WEB_USUARIO", "")
WEB_CLAVE = os.environ.get("WEB_CLAVE", "")


def _usuario(cabecera):
    """El usuario con que se entró (para anotar quién dibujó), o None."""
    if not cabecera.startswith("Basic "):
        return None
    try:
        return base64.b64decode(cabecera[6:]).decode("utf-8").partition(":")[0] or None
    except Exception:
        return None


def credenciales_validas(cabecera):
    if not cabecera.startswith("Basic "):
        return False
    try:
        usuario, _, clave = base64.b64decode(cabecera[6:]).decode("utf-8").partition(":")
    except Exception:
        return False
    # compare_digest tarda lo mismo acierte o no: no deja adivinar la clave
    # midiendo cuánto tarda la respuesta.
    return (secrets.compare_digest(usuario.encode(), WEB_USUARIO.encode())
            & secrets.compare_digest(clave.encode(), WEB_CLAVE.encode()))


# Modo "cartas": una copia del visualizador que solo muestra la pestaña
# Cartas, para compartirla hacia afuera (Tailscale Funnel) sin exponer el
# resto. El límite lo pone el SERVIDOR (lista de lo permitido), no la
# página: aunque alguien escriba a mano otra dirección, no la obtiene.
WEB_MODO = os.environ.get("WEB_MODO", "completo")
PERMITIDO_EN_CARTAS = ("/api/modo", "/api/cartas", "/api/verificacion/dia", "/api/pronostico/provincia", "/api/pronostico/consenso", "/cartas-img/", "/vendor/",
                       # para instalarla en el celular y compartirle links (menú Compartir)
                       "/manifest.webmanifest", "/sw.js", "/iconos/",
                       # la placa del pronóstico: la página y sus imágenes son fijas; los
                       # datos los da /api/yo/pronostico/placa, que pide haber entrado
                       "/placa/",
                       # reportes de la comunidad: lo aprobado, las escuelas y el buzón (ver comunidad.py)
                       "/api/comunidad/", "/api/pagina/")
# Lo único que alguien SIN cuenta puede mandar en la copia pública: un
# reporte de la comunidad (con sus propios límites, ver comunidad.py).
BUZONES = ("/api/comunidad/reporte",)
# Lo único que se puede MODIFICAR en la copia pública: el ingreso y lo
# personal de cada pronosticador (con sesión; ver cuentas.py).
CUENTAS = ("/auth/", "/api/yo")
# La pestaña Verificación entera, en la copia pública: solo con sesión de
# coordinador o administrador (para mirar; se decide en cada pedido).
SOLO_COORDINADORES_EN_CARTAS = ("/api/verificacion",)


def permitido(ruta):
    if WEB_MODO != "cartas":
        return True
    return ruta in ("/", "/index.html", "/placa.html", "/escuelas") or ruta.startswith(PERMITIDO_EN_CARTAS + CUENTAS)


@app.middleware("http")
async def guardar_cartas_en_el_navegador(request, siguiente):
    """Una carta archivada no cambia nunca: el navegador la puede guardar y no
    volver a pedirla (sin esto, pregunta cada vez si cambió). El fondo de
    Ogimet, un día, por si alguna vez se reemplaza."""
    r = await siguiente(request)
    ruta = request.url.path
    if ruta.startswith("/cartas-img/") and r.status_code == 200:
        r.headers["Cache-Control"] = ("public, max-age=86400" if ruta.startswith("/cartas-img/_fondos/")
                                      else "public, max-age=31536000, immutable")
    return r


def _es_coordinador(request):
    try:
        u = cuentas.usuario_actual(request)
    except Exception:
        return False
    return bool(u) and cuentas.es_coordinador(u)


@app.middleware("http")
async def solo_lo_permitido(request, siguiente):
    ruta = request.url.path
    if not permitido(ruta) and not (ruta.startswith(SOLO_COORDINADORES_EN_CARTAS) and _es_coordinador(request)):
        return Response("No disponible.", status_code=404)
    if (WEB_MODO == "cartas" and request.method not in ("GET", "HEAD") and not ruta.startswith(CUENTAS)
            and not (request.method == "POST" and ruta in BUZONES)):
        return Response("La copia pública es solo para mirar.", status_code=405)
    return await siguiente(request)


# Lo que puede usar una cuenta que es solo del proyecto de las escuelas (grupo = false):
# su panel, la moderación de reportes, quién es, y cambiar su contraseña o su foto.
# Todo lo demás de /api/yo/ es del grupo de pronóstico (notas, chat, pronósticos...).
SOLO_ESCUELAS = ("/api/yo/escuelas/", "/api/yo/comunidad/", "/api/yo/clave", "/api/yo/foto")


@app.middleware("http")
async def solo_su_proyecto(request, siguiente):
    ruta = request.url.path
    es_del_grupo = (ruta.startswith("/api/yo/") and not ruta.startswith(SOLO_ESCUELAS)) or ruta in ("/", "/index.html")
    if es_del_grupo and request.cookies.get(cuentas.COOKIE):
        try:
            u = cuentas.usuario_actual(request)
        except Exception:
            u = None
        if u and not u.get("grupo", True):
            if ruta in ("/", "/index.html"):
                return RedirectResponse("/escuelas", status_code=302)
            return JSONResponse({"detail": "Esta cuenta es del proyecto de las escuelas, no del grupo de pronóstico"},
                                status_code=403)
    return await siguiente(request)


@app.get("/escuelas", include_in_schema=False)
def pagina_escuelas():
    """El panel de la página de las escuelas (aparte de la plataforma del grupo)."""
    return FileResponse(Path(ESTATICOS) / "escuelas.html", headers={"Cache-Control": "no-cache"})


@app.middleware("http")
async def pedir_clave(request, siguiente):
    if WEB_CLAVE and not credenciales_validas(request.headers.get("authorization", "")):
        await asyncio.sleep(1)   # frena a quien prueba claves de a miles
        return Response("Hace falta usuario y contraseña.", status_code=401,
                        headers={"WWW-Authenticate": 'Basic realm="Servidor meteorologico", charset="UTF-8"'})
    return await siguiente(request)


# El último que se registra es el de más afuera: así la «consulta previa» del
# navegador (OPTIONS, de la página de las escuelas) se contesta antes que nada.
app.middleware("http")(comunidad.cors)


def consultar(sql, params=()):
    with pool.connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def _iso(v):
    if isinstance(v, datetime):
        return v.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(v, date):
        return v.isoformat()
    return v


def _json(filas):
    return [{k: _iso(v) for k, v in f.items()} for f in filas]


def _csv(filas, nombre, campos=None):
    buf = io.StringIO()
    campos = list(filas[0].keys()) if filas else campos
    if campos:
        w = csv.DictWriter(buf, fieldnames=campos)
        w.writeheader()
        for f in filas:
            w.writerow({k: _iso(v) for k, v in f.items()})
    return Response(buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{nombre}.csv"'})


# ---------------------------------------------------------------------------
# Estaciones con su último dato
# ---------------------------------------------------------------------------
# La dirección del viento es un ÁNGULO: el promedio común de 350° y 10° da
# 180° (¡sur!) cuando los dos son vientos casi del norte. Promedio circular:
# se promedian seno y coseno y se vuelve a calcular el ángulo.
PROMEDIO_DIRECCION = "mod((degrees(atan2(avg(sin(radians(valor))), avg(cos(radians(valor))))) + 360)::numeric, 360)"

VARIABLES_RESUMEN = ("temp", "hum", "td", "pres_est", "pnm", "viento_vel", "viento_dir")


@app.get("/api/estaciones")
def estaciones():
    """Metadatos de cada estación + últimos valores + lluvia de hoy: desde las 9
    (día pluviométrico, `lluvia_hoy`) y desde las 0 (día civil, `lluvia_civil`)."""
    est = consultar("""
        SELECT id, nombre, tipo, red, fuente, institucion, localidad, lat, lon,
               elevacion_m, omm, activa, notas
        FROM estacion ORDER BY tipo, nombre""")
    # Último valor de cada variable (mirando solo los últimos 3 días: rápido).
    ultimos = consultar("""
        SELECT DISTINCT ON (estacion_id, variable) estacion_id, variable, ts, valor
        FROM observacion
        WHERE ts > now() - interval '3 days' AND qc <> 4 AND variable = ANY(%s)
        ORDER BY estacion_id, variable, ts DESC""", (list(VARIABLES_RESUMEN),))
    ultimo_ts = consultar("""
        SELECT estacion_id, max(ts) AS ts FROM observacion
        WHERE ts > now() - interval '30 days' GROUP BY 1""")
    # Lluvia del día pluviométrico en curso (desde las 9 hora argentina).
    # Y la del día civil en curso (desde las 0 hora argentina): la página deja elegir.
    lluvia = consultar(f"""
        SELECT estacion_id,
               round((sum(valor) FILTER (WHERE dia_pluviometrico(ts) = dia_pluviometrico(now())))::numeric, 1)::float AS mm,
               round((sum(valor) FILTER (WHERE ts >= date_trunc('day', now() AT TIME ZONE '{TZ_AR}') AT TIME ZONE '{TZ_AR}'))::numeric, 1)::float AS mm_civil
        FROM observacion
        WHERE variable = 'precip' AND qc <> 4 AND ts > now() - interval '34 hours'
        GROUP BY 1""")

    # Las que midieron lluvia en los últimos 3 días (para promediar por cuenca: las
    # que marcan 0 mm también cuentan, pero no las que no tienen pluviómetro).
    con_lluvia = {f["estacion_id"] for f in consultar("""
        SELECT DISTINCT estacion_id FROM observacion
        WHERE variable = 'precip' AND ts > now() - interval '3 days'""")}
    por_est = {e["id"]: {**e, "ultimo": None, "valores": {}, "lluvia_hoy": None, "lluvia_civil": None, "mide_lluvia": e["id"] in con_lluvia} for e in est}
    for f in ultimo_ts:
        if f["estacion_id"] in por_est:
            por_est[f["estacion_id"]]["ultimo"] = _iso(f["ts"])
    for f in ultimos:
        if f["estacion_id"] in por_est:
            por_est[f["estacion_id"]]["valores"][f["variable"]] = {"valor": f["valor"], "ts": _iso(f["ts"])}
    for f in lluvia:
        if f["estacion_id"] in por_est:
            por_est[f["estacion_id"]]["lluvia_hoy"] = f["mm"]
            por_est[f["estacion_id"]]["lluvia_civil"] = f["mm_civil"]
    return list(por_est.values())


@app.get("/api/variables")
def variables():
    return consultar("SELECT id, nombre, unidad, descripcion FROM variable ORDER BY id")


# ---------------------------------------------------------------------------
# Series de tiempo
# ---------------------------------------------------------------------------
@app.get("/api/series")
def series(
    variable: str,
    estacion: list[str] = Query(...),
    dias: float = 3,
    desde: datetime | None = None,
    hasta: datetime | None = None,
    paso: str = "auto",
    formato: str = "json",
):
    """Serie de una variable para una o más estaciones.

    paso: crudo | hora | dia | auto (crudo hasta 3 días, horario hasta 60, diario después).
    La lluvia (precip) se SUMA al agregar; el resto se PROMEDIA. Los datos con
    qc = 4 (malos) nunca se incluyen.
    """
    hasta = hasta or datetime.now(timezone.utc)
    desde = desde or hasta - timedelta(days=dias)
    if desde.tzinfo is None:
        desde = desde.replace(tzinfo=timezone.utc)
    if hasta.tzinfo is None:
        hasta = hasta.replace(tzinfo=timezone.utc)
    if len(estacion) > 8:
        raise HTTPException(400, "Máximo 8 estaciones por consulta")
    rango = (hasta - desde).total_seconds() / 86400
    if paso == "auto":
        paso = "crudo" if rango <= 3 else ("hora" if rango <= 60 else "dia")
    if paso not in ("crudo", "hora", "dia"):
        raise HTTPException(400, "paso debe ser crudo, hora, dia o auto")

    info = consultar("SELECT id, nombre, unidad FROM variable WHERE id = %s", (variable,))
    if not info:
        raise HTTPException(404, f"Variable desconocida: {variable}")

    if variable.startswith("precip"):
        agregado = "sum(valor)"
    elif variable == "viento_dir":
        agregado = PROMEDIO_DIRECCION
    else:
        agregado = "avg(valor)"
    if paso == "crudo":
        sql = """SELECT estacion_id, ts, valor FROM observacion
                 WHERE variable = %s AND estacion_id = ANY(%s) AND ts BETWEEN %s AND %s AND qc <> 4
                 ORDER BY estacion_id, ts"""
    else:
        # Para días se usa el día local argentino (o el pluviométrico, si es lluvia).
        if paso == "hora":
            bucket = "date_trunc('hour', ts)"
        elif variable.startswith("precip"):
            bucket = "(dia_pluviometrico(ts)::timestamp AT TIME ZONE 'America/Argentina/Buenos_Aires')"
        else:
            bucket = ("(date_trunc('day', ts AT TIME ZONE 'America/Argentina/Buenos_Aires') "
                      "AT TIME ZONE 'America/Argentina/Buenos_Aires')")
        sql = f"""SELECT estacion_id, {bucket} AS ts, {agregado} AS valor, count(*) AS n
                  FROM observacion
                  WHERE variable = %s AND estacion_id = ANY(%s) AND ts BETWEEN %s AND %s AND qc <> 4
                  GROUP BY 1, 2 ORDER BY 1, 2"""
    filas = consultar(sql, (variable, estacion, desde, hasta))

    if formato == "csv":
        campos = ["estacion_id", "ts", "valor"] + ([] if paso == "crudo" else ["n"])
        return _csv(filas, f"{variable}_{desde:%Y%m%d}_{hasta:%Y%m%d}", campos)
    out = {e: [] for e in estacion}
    for f in filas:
        out[f["estacion_id"]].append([_iso(f["ts"]), round(f["valor"], 3)])
    return {"variable": info[0], "paso": paso, "desde": _iso(desde), "hasta": _iso(hasta),
            "series": [{"estacion": e, "puntos": p} for e, p in out.items()]}


# ---------------------------------------------------------------------------
# Lluvia diaria (9 a 9), todas las fuentes
# ---------------------------------------------------------------------------
@app.get("/api/lluvia")
def lluvia(dias: int = 14, desde: date | None = None, hasta: date | None = None, formato: str = "json"):
    """Lluvia de cada día pluviométrico (9 a 9) de cada origen: los últimos
    `dias`, o de `desde` a `hasta` (días pluviométricos, ambos incluidos)."""
    if desde or hasta:
        hasta = hasta or date.today()
        desde = desde or hasta - timedelta(days=13)
        if desde > hasta:
            desde, hasta = hasta, desde
        if (hasta - desde).days > 366:
            raise HTTPException(400, "366 días como máximo")
        filtro, params, nombre = "dia BETWEEN %s AND %s", (desde, hasta), f"lluvia_diaria_{desde}_{hasta}"
    else:
        dias = max(1, min(dias, 366))
        filtro, params, nombre = "dia > dia_pluviometrico(now()) - %s", (dias,), f"lluvia_diaria_{dias}d"
    filas = consultar(f"""
        SELECT dia, origen, nombre, tipo_origen, instrumento, lluvia_mm::float AS lluvia_mm,
               mm_sospechosos::float AS mm_sospechosos
        FROM lluvia_diaria_todas
        WHERE {filtro}
        ORDER BY dia, origen""", params)
    if formato == "csv":
        return _csv(filas, nombre)
    return _json(filas)


# Intensidad de la lluvia: umbrales en mm/h (referencia de AEMET; se pueden ajustar).
INTENSIDAD_PP = ((2, "débil"), (15, "moderada"), (30, "fuerte"), (60, "muy fuerte"), (float("inf"), "torrencial"))


def categoria_intensidad(mm_h):
    if mm_h is None or mm_h <= 0:
        return None
    return next(n for tope, n in INTENSIDAD_PP if mm_h <= tope)


@app.get("/api/lluvia/periodos")
def lluvia_periodos(dia: date | None = None):
    """La lluvia de un día CIVIL (00 a 24 hs, hora argentina; hoy si no se dice)
    por estación: por período (madrugada, mañana, tarde, noche, como en el
    pronóstico), el total, la intensidad máxima en 1 h (la mayor cantidad en
    cualquier ventana de 60 min seguidos, en mm/h: comparable entre estaciones)
    y el pico en 10 min (×6, en mm/h; solo con datos cada 15 min o menos: si
    no, daría un número falso). Hoy, además, lo de la última hora."""
    from zoneinfo import ZoneInfo
    hoy = datetime.now(ZoneInfo(TZ_AR)).date()
    dia = dia or hoy
    if (hoy - dia).days > 366 or dia > hoy:
        raise HTTPException(400, "un día del último año")
    filas = consultar(f"""
        WITH lim AS (SELECT (%s::date::timestamp AT TIME ZONE '{TZ_AR}') AS t0,
                            ((%s::date + 1)::timestamp AT TIME ZONE '{TZ_AR}') AS t1),
        pp AS (
          SELECT o.estacion_id, o.ts, o.valor,
                 extract(hour FROM o.ts AT TIME ZONE '{TZ_AR}')::int AS h,
                 sum(o.valor) OVER (PARTITION BY o.estacion_id ORDER BY o.ts
                                    RANGE BETWEEN interval '59 minutes' PRECEDING AND CURRENT ROW) AS en_1h,
                 sum(o.valor) OVER (PARTITION BY o.estacion_id ORDER BY o.ts
                                    RANGE BETWEEN interval '9 minutes' PRECEDING AND CURRENT ROW) AS en_10min
          FROM observacion o, lim
          WHERE o.variable = 'precip' AND o.qc <> 4 AND o.ts > lim.t0 - interval '1 hour' AND o.ts <= lim.t1),
        cada AS (
          SELECT o.estacion_id, extract(epoch FROM max(o.ts) - min(o.ts)) / 60 / nullif(count(*) - 1, 0) AS cada_min
          FROM observacion o, lim WHERE o.variable = 'temp' AND o.ts > lim.t0 AND o.ts <= lim.t1 GROUP BY 1)
        SELECT pp.estacion_id, e.nombre, e.tipo, e.red, c.cada_min,
               sum(valor) FILTER (WHERE ts > lim.t0 AND h < 6) AS p1, sum(valor) FILTER (WHERE ts > lim.t0 AND h >= 6 AND h < 12) AS p2,
               sum(valor) FILTER (WHERE ts > lim.t0 AND h >= 12 AND h < 18) AS p3, sum(valor) FILTER (WHERE ts > lim.t0 AND h >= 18) AS p4,
               sum(valor) FILTER (WHERE ts > lim.t0) AS total,
               max(en_1h) FILTER (WHERE ts > lim.t0) AS max_1h,
               (array_agg(ts ORDER BY en_1h DESC, ts) FILTER (WHERE ts > lim.t0))[1] AS max_1h_hasta,
               max(en_10min) FILTER (WHERE ts > lim.t0) AS max_10min,
               (array_agg(ts ORDER BY en_10min DESC, ts) FILTER (WHERE ts > lim.t0))[1] AS max_10min_hasta,
               sum(valor) FILTER (WHERE ts > now() - interval '1 hour') AS ultima_hora,
               max(ts) AS ultimo
        FROM pp JOIN estacion e ON e.id = pp.estacion_id CROSS JOIN lim LEFT JOIN cada c ON c.estacion_id = pp.estacion_id
        GROUP BY pp.estacion_id, e.nombre, e.tipo, e.red, c.cada_min
        ORDER BY total DESC NULLS LAST, e.nombre""", (dia, dia))
    r = lambda x: None if x is None else round(float(x), 1)
    salida = []
    for f in filas:
        if not f["total"]:
            continue
        cada = round(float(f["cada_min"])) if f["cada_min"] else None
        pico = r(f["max_10min"] * 6) if f["max_10min"] is not None and cada and cada <= 15 else None
        salida.append({"estacion": f["estacion_id"], "nombre": f["nombre"], "tipo": f["tipo"], "red": f["red"],
                       "periodos": [r(f["p1"]) or 0, r(f["p2"]) or 0, r(f["p3"]) or 0, r(f["p4"]) or 0],
                       "total": r(f["total"]), "max_1h": r(f["max_1h"]), "max_1h_hasta": _iso(f["max_1h_hasta"]),
                       "categoria": categoria_intensidad(r(f["max_1h"])), "pico_10min": pico,
                       "categoria_pico": categoria_intensidad(pico), "cada_min": cada,
                       "pico_10min_hasta": _iso(f["max_10min_hasta"]) if pico is not None else None,
                       "ultima_hora": r(f["ultima_hora"]) if dia == hoy else None, "ultimo": _iso(f["ultimo"])})
    return {"dia": dia, "hoy": dia == hoy, "umbrales": [[t if t != float("inf") else None, n] for t, n in INTENSIDAD_PP],
            "estaciones": salida}


# ---------------------------------------------------------------------------
# Estado de la ingesta
# ---------------------------------------------------------------------------
@app.get("/api/estado")
def estado():
    tareas = consultar("""
        SELECT DISTINCT ON (tarea) tarea, inicio, fin, ok, filas, mensaje
        FROM ingesta_log WHERE inicio > now() - interval '7 days'
        ORDER BY tarea, inicio DESC""")
    fallas = consultar("""
        SELECT tarea, count(*) AS fallas FROM ingesta_log
        WHERE NOT ok AND inicio > now() - interval '24 hours' GROUP BY 1""")
    n = {f["tarea"]: f["fallas"] for f in fallas}
    total = consultar("SELECT count(*) AS n, min(ts) AS desde FROM observacion")[0]
    return {"tareas": [{**t, "fallas_24h": n.get(t["tarea"], 0)} for t in _json(tareas)],
            "observaciones": total["n"], "desde": _iso(total["desde"])}


@app.get("/api/reportes")
def reportes(dias: int = 30):
    return _json(consultar("""
        SELECT ts, tipo, escuela, reportero, lluvia_mm, instrumento, periodo, estacion_id,
               resumen, imagen_url, lat, lon
        FROM reporte_comunidad WHERE ts > now() - make_interval(days => %s) AND estado = 'aprobado'
        ORDER BY ts DESC""", (max(1, min(dias, 3660)),)))


# ---------------------------------------------------------------------------
# EMAs: meteograma y resumen de la red
# ---------------------------------------------------------------------------
TZ_AR = "America/Argentina/Buenos_Aires"
VARIABLES_METEOGRAMA = ["temp", "td", "hum", "pnm", "pres_est", "precip", "viento_vel",
                        "racha", "viento_dir", "rad_solar"]


def _rango(dias, desde, hasta, max_dias):
    """El período pedido: "los últimos `dias`" o, si vienen, de `desde` a
    `hasta` (para ver un día o un evento del pasado). Sin zona horaria se
    toma como UTC; la página manda las horas argentinas con su -03:00."""
    utc = lambda t: (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    if desde is None and hasta is None:
        dias = max(0.25, min(dias, max_dias))
        hasta = datetime.now(timezone.utc)
        return hasta - timedelta(days=dias), hasta
    hasta = utc(hasta) if hasta else datetime.now(timezone.utc)
    desde = utc(desde) if desde else hasta - timedelta(days=dias)
    if desde >= hasta:
        raise HTTPException(400, "desde tiene que ser anterior a hasta")
    if hasta - desde > timedelta(days=max_dias):
        raise HTTPException(400, f"período de {max_dias} días como máximo")
    return desde, hasta


@app.get("/api/estacion/{estacion_id}/meteograma")
def meteograma(estacion_id: str, dias: float = 2, desde: datetime | None = None, hasta: datetime | None = None):
    """Todas las variables de UNA estación, listas para paneles apilados.

    Hasta 3 días: cada dato tal cual llegó; más: promedios horarios. La lluvia
    va siempre en sumas horarias (barras), que es como se lee una EMA."""
    desde, hasta = _rango(dias, desde, hasta, 60)
    crudo = hasta - desde <= timedelta(days=3)
    otras = [v for v in VARIABLES_METEOGRAMA if v != "precip"]
    if crudo:
        filas = consultar("""
            SELECT variable, ts, valor FROM observacion
            WHERE estacion_id = %s AND variable = ANY(%s) AND ts BETWEEN %s AND %s AND qc <> 4
            ORDER BY ts""", (estacion_id, otras, desde, hasta))
    else:
        filas = consultar(f"""
            SELECT variable, date_trunc('hour', ts) AS ts,
                   CASE WHEN variable = 'viento_dir' THEN {PROMEDIO_DIRECCION} ELSE avg(valor) END AS valor
            FROM observacion
            WHERE estacion_id = %s AND variable = ANY(%s) AND ts BETWEEN %s AND %s AND qc <> 4
            GROUP BY 1, 2 ORDER BY 2""", (estacion_id, otras, desde, hasta))
    filas += consultar("""
        SELECT 'precip' AS variable, date_trunc('hour', ts) + interval '1 hour' AS ts, sum(valor) AS valor
        FROM observacion
        WHERE estacion_id = %s AND variable = 'precip' AND ts > %s AND ts <= %s AND qc <> 4
        GROUP BY 2 ORDER BY 2""", (estacion_id, desde, hasta))
    series = {}
    for f in filas:
        series.setdefault(f["variable"], []).append([_iso(f["ts"]), round(f["valor"], 2)])
    return {"estacion": estacion_id, "paso": "crudo" if crudo else "hora",
            "desde": _iso(desde), "hasta": _iso(hasta), "series": series}


@app.get("/api/emas/resumen")
def resumen_emas():
    """Hoy en cada EMA: último dato, máxima y mínima del día civil, lluvia
    desde las 9 (día pluviométrico en curso) y desde las 0 (día civil) y, si hay, lo anotado en la
    bitácora que está pasando ahora (ej. "corte de internet")."""
    filas = _json(consultar(f"""
        WITH hoy AS (
            SELECT (date_trunc('day', now() AT TIME ZONE '{TZ_AR}') AT TIME ZONE '{TZ_AR}') AS inicio
        )
        SELECT e.id, e.nombre, e.localidad,
               max(o.ts) AS ultimo,
               (array_agg(o.valor ORDER BY o.ts DESC) FILTER (WHERE o.variable = 'temp'))[1] AS temp,
               (array_agg(o.valor ORDER BY o.ts DESC) FILTER (WHERE o.variable = 'hum'))[1] AS hum,
               max(o.valor) FILTER (WHERE o.variable = 'temp' AND o.ts >= hoy.inicio) AS tmax_hoy,
               min(o.valor) FILTER (WHERE o.variable = 'temp' AND o.ts >= hoy.inicio) AS tmin_hoy,
               round(sum(o.valor) FILTER (WHERE o.variable = 'precip'
                       AND dia_pluviometrico(o.ts) = dia_pluviometrico(now()))::numeric, 1)::float AS lluvia_desde_9,
               round(sum(o.valor) FILTER (WHERE o.variable = 'precip' AND o.ts >= hoy.inicio)::numeric, 1)::float AS lluvia_desde_0
        FROM estacion e
        CROSS JOIN hoy
        LEFT JOIN observacion o ON o.estacion_id = e.id AND o.qc <> 4 AND o.ts > now() - interval '30 hours'
        WHERE e.tipo = 'ema' AND e.activa
        GROUP BY e.id, e.nombre, e.localidad
        ORDER BY e.nombre"""))
    abiertos = _incidentes_abiertos()
    for f in filas:
        f["incidente"] = abiertos.get(f["id"]) or abiertos.get(None)
    return filas


def _incidentes_abiertos():
    """Lo anotado en la bitácora que está pasando ahora: {estacion_id: {...}}."""
    try:
        filas = consultar("""
            SELECT DISTINCT ON (estacion_id) id, estacion_id, causa, desde, hasta, descripcion
            FROM estacion_incidente WHERE desde <= now() AND coalesce(hasta, 'infinity') > now()
            ORDER BY estacion_id, desde DESC""")
    except Exception:          # si la tabla todavía no existe
        return {}
    return {f["estacion_id"]: {k: _iso(v) for k, v in f.items()} for f in filas}


# ---------------------------------------------------------------------------
# Estaciones de superficie (SMN): tabla de observaciones y resumen diario
# ---------------------------------------------------------------------------
def humedad_relativa(t, td):
    """HR (%) a partir de temperatura y rocío (fórmula de Magnus)."""
    if t is None or td is None:
        return None
    return round(100 * math.exp(17.625 * td / (243.04 + td)) / math.exp(17.625 * t / (243.04 + t)))


COLUMNAS_SYNOP = ["temp", "td", "hum", "pnm", "pres_est", "viento_dir", "viento_vel", "nubosidad",
                  "visibilidad", "ww", "precip_1h", "precip_3h", "precip_6h", "precip_12h",
                  "precip_24h", "tmax", "tmin"]


@app.get("/api/sinoptica/{estacion_id}/observaciones")
def observaciones_sinoptica(estacion_id: str, dias: float = 2, desde: datetime | None = None,
                            hasta: datetime | None = None, formato: str = "json"):
    """Una fila por mensaje SYNOP (hora), con todas sus variables, como el
    parte de observaciones del SMN. La humedad se calcula de T y Td si el
    mensaje no la trae. Período: los últimos `dias`, o de `desde` a `hasta`."""
    desde, hasta = _rango(dias, desde, hasta, 31)
    columnas = ",\n".join(f"max(valor) FILTER (WHERE variable = '{c}') AS {c}" for c in COLUMNAS_SYNOP)
    filas = consultar(f"""
        SELECT ts, {columnas}
        FROM observacion
        WHERE estacion_id = %s AND ts > %s AND ts <= %s AND qc <> 4
        GROUP BY ts ORDER BY ts DESC""", (estacion_id, desde, hasta))
    for f in filas:
        if f["hum"] is None:
            f["hum"] = humedad_relativa(f["temp"], f["td"])
    crudos = {r["ts"]: r["mensaje"] for r in consultar(
        "SELECT ts, mensaje FROM synop_crudo WHERE estacion_id = %s AND ts > %s AND ts <= %s",
        (estacion_id, desde, hasta))}
    for f in filas:
        f["mensaje"] = crudos.get(f["ts"])
    if formato == "csv":
        return _csv(filas, f"{estacion_id}_observaciones_{desde:%Y%m%d%H}_{hasta:%Y%m%d%H}",
                    ["ts"] + COLUMNAS_SYNOP + ["mensaje"])
    return _json(filas)


@app.get("/api/sinopticas/resumen")
def resumen_sinopticas(dias: int = 3):
    """Por estación y día (hora argentina): máxima y mínima de las
    observaciones horarias, y lluvia de 24 h informada a las 9."""
    dias = max(1, min(dias, 31))
    return _json(consultar(f"""
        WITH temps AS (
            SELECT o.estacion_id, (o.ts AT TIME ZONE '{TZ_AR}')::date AS dia,
                   max(o.valor) AS tmax, min(o.valor) AS tmin, count(*) AS n
            FROM observacion o JOIN estacion e ON e.id = o.estacion_id
            WHERE e.tipo = 'sinoptica' AND o.variable = 'temp' AND o.qc <> 4
              AND o.ts > now() - make_interval(days => %s + 1)
            GROUP BY 1, 2
        )
        SELECT e.id, e.nombre, t.dia, t.tmax, t.tmin, t.n AS observaciones, l.lluvia_mm::float AS lluvia_24h_9hs
        FROM temps t
        JOIN estacion e ON e.id = t.estacion_id
        LEFT JOIN lluvia_diaria l ON l.estacion_id = t.estacion_id AND l.dia = t.dia
        WHERE t.dia > (now() AT TIME ZONE '{TZ_AR}')::date - %s
        ORDER BY e.nombre, t.dia""", (dias, dias)))


# ---------------------------------------------------------------------------
# Verificación de pronósticos (Pronóstico UNLP)
# ---------------------------------------------------------------------------
@app.get("/api/verificacion/ciudades")
def verificacion_ciudades():
    # Solo las ciudades que el grupo pronostica (o pronosticó): una ciudad
    # con observaciones pero sin pronósticos no tiene nada que verificar.
    return [r["ciudad"] for r in consultar("SELECT DISTINCT ciudad FROM pronostico_emision ORDER BY 1")]


@app.get("/api/verificacion/situaciones")
def verificacion_situaciones():
    """Las etiquetas automáticas de «lo que pasó» (sudestada, frente frío…):
    cada una con su criterio (armado con los umbrales del código) y, por
    ciudad, la estación sinóptica de la que salen (la usada en el último día)."""
    from ..verificacion.etiquetas import ETIQUETAS, criterios
    c = criterios()
    try:
        est = consultar("""SELECT DISTINCT ON (v.ciudad) v.ciudad, e.nombre, e.omm FROM verif_observado v
                           JOIN estacion e ON e.id = v.estacion_id WHERE v.elemento = 'etiquetas'
                           ORDER BY v.ciudad, v.fecha DESC""")
    except Exception:
        est = []
    return {"etiquetas": [{"clave": k, "nombre": n, "criterio": c.get(k, "")} for k, n in ETIQUETAS.items()],
            "ciudades": [{"ciudad": r["ciudad"], "estacion": r["nombre"], "omm": r["omm"]} for r in est]}


# Pronósticos que no capturó el servidor y se recuperaron leyendo las
# imágenes que se mandaron al grupo de WhatsApp (ver ingesta importar-recuperados).
ORIGEN_RECUPERADOS = "imagen WhatsApp"


@app.get("/api/verificacion")
def verificacion(ciudad: str = "La Plata", desde: date | None = None, hasta: date | None = None,
                 version: str = "final", publicacion: str = "todas", etiqueta: str = "",
                 recuperados: str = "si", formato: str = "json", tabla: str = "pares", ambito: str = "ambas"):
    """Pronóstico vs. observado, día por día, y las medidas de error por
    plazo. version=final usa la última corrección de cada emisión;
    version=original, lo primero que se publicó. recuperados=no deja afuera
    los pronósticos recuperados de las imágenes de WhatsApp.
    Con formato=csv: tabla=pares (pronóstico y observado juntos), pronostico u
    observado (cada uno por separado, para hacer las cuentas a mano), y
    ambito=urbana, suburbana o ambas (qué temperaturas salen)."""
    if version not in ("final", "original"):
        raise HTTPException(400, "version: final u original")
    if publicacion not in puntajes.PUBLICACIONES:
        raise HTTPException(400, "publicacion: todas, en_el_dia o noche_anterior")
    if recuperados not in ("si", "no"):
        raise HTTPException(400, "recuperados: si o no")
    if tabla not in ("pares", "pronostico", "observado") or ambito not in ("urbana", "suburbana", "ambas"):
        raise HTTPException(400, "tabla: pares, pronostico u observado; ambito: urbana, suburbana o ambas")
    if etiqueta and etiqueta not in ETIQUETAS:
        raise HTTPException(400, f"etiqueta: una de {', '.join(ETIQUETAS)}")
    hasta = hasta or datetime.now(timezone(timedelta(hours=-3))).date() - timedelta(days=1)
    desde = desde or hasta - timedelta(days=60)
    if desde > hasta or (hasta - desde).days > 3 * 366:
        raise HTTPException(400, "Rango de fechas inválido (máximo 3 años)")
    dias = consultar("""
        SELECT e.id AS emision_id, e.ciudad, e.fecha_pronostico, e.capturado, e.publicado_por, e.es_correccion, e.hora_emision,
               -- Día en que se publicó: el que trae la hoja importada, o el
               -- día (hora argentina) en que el servidor lo vio por primera vez.
               COALESCE((e.contenido -> 'publicado_el' ->> 0)::date,
                        (e.capturado AT TIME ZONE 'America/Argentina/Buenos_Aires')::date) AS publicado_el,
               d.fecha, d.plazo_dias, d.temp_min, d.temp_max, d.temp_min_suburbana,
               d.temp_max_suburbana, d.periodos
        FROM pronostico_dia d JOIN pronostico_emision e ON e.id = d.emision_id
        WHERE e.ciudad = %s AND d.fecha BETWEEN %s AND %s
          AND (%s OR e.contenido ->> 'origen' IS DISTINCT FROM %s)""",
        (ciudad, desde, hasta, recuperados == "si", ORIGEN_RECUPERADOS))
    observado = {(r["ciudad"], r["fecha"], r["elemento"]): r for r in consultar("""
        SELECT ciudad, fecha, elemento, valor, categoria, estacion_id, detalle FROM verif_observado
        WHERE ciudad = %s AND fecha BETWEEN %s AND %s""", (ciudad, desde - timedelta(days=5), hasta))}
    filas = puntajes.armar_pares(puntajes.elegir_emisiones(dias, version), observado)
    filas = puntajes.filtrar_publicacion(filas, publicacion)
    filas.sort(key=lambda f: (f["fecha"], f["plazo"]))
    # La tabla de situaciones se arma con TODOS los días (si no, no hay "resto"
    # contra qué comparar); el resto de la página, con el filtro de etiqueta.
    situaciones = puntajes.resumen_situaciones(filas)
    filas = puntajes.filtrar_etiqueta(filas, etiqueta)
    # La placa de cada pronóstico (redibujada; y la original, si se subió).
    try:
        originales = {}
        for r in consultar("""SELECT id, fecha_pronostico, pagina FROM placa_imagen
                              WHERE ciudad = %s AND fecha_pronostico BETWEEN %s AND %s ORDER BY pagina, id""",
                           (ciudad, desde - timedelta(days=7), hasta)):
            originales.setdefault(r["fecha_pronostico"], []).append({"id": r["id"], "pagina": r["pagina"]})
    except Exception:
        originales = {}
    for f in filas:
        f["placa"] = {"objeto": f"emision|{f['emision_id']}" if f.get("emision_id") else None,
                      "originales": originales.get(f["fecha_emision"], [])}
    if formato == "csv":
        return _csv_verificacion(filas, observado, ciudad, desde, hasta, tabla, ambito)
    return {"ciudad": ciudad, "desde": desde, "hasta": hasta, "version": version, "publicacion": publicacion,
            "recuperados": recuperados, "resumen": puntajes.resumen(filas), "dias": filas,
            "minimas": puntajes.minimas_nocturnas(filas, observado, desde, hasta),
            "etiqueta": etiqueta, "situaciones": situaciones,
            "etiquetas_def": ETIQUETAS, "umbrales": UMBRALES}


def _csv_verificacion(filas, observado, ciudad, desde, hasta, tabla, ambito):
    """Las tablas para bajar: pronóstico y observado juntos (un renglón por día
    y plazo), o cada uno por separado. Las temperaturas, del ámbito elegido."""
    ambitos = ("urbana", "suburbana") if ambito == "ambas" else (ambito,)
    temps = [f"{t}_{a}" for a in ambitos for t in ("tmax", "tmin")]
    nombre = f"verificacion_{tabla}_{ambito}_{ciudad}_{desde}_{hasta}"
    if tabla == "observado":
        # Un renglón por día civil, haya o no pronóstico (con la estación de cada valor).
        planas, dia = [], desde
        while dia <= hasta:
            o = lambda el: observado.get((ciudad, dia, el)) or {}
            p = {"ciudad": ciudad, "fecha": dia}
            for el in temps:
                p[el], p[f"{el}_estacion"] = o(el).get("valor"), o(el).get("estacion_id")
                if el.startswith("tmin"):
                    p[f"{el}_cuando"] = o(el).get("categoria")          # madrugada, noche...
            p["pp_mm"], p["pp"], p["pp_estacion"] = o("pp").get("valor"), o("pp").get("categoria"), o("pp").get("estacion_id")
            p["viento_dir"], p["viento_max_kmh"] = o("viento_dir").get("categoria"), o("viento_int").get("valor")
            p["viento_int"], p["viento_estacion"] = o("viento_int").get("categoria"), o("viento_dir").get("estacion_id")
            p["etiquetas"] = (o("etiquetas").get("categoria") or "").replace(",", " ")
            planas.append(p)
            dia += timedelta(days=1)
        return _csv(planas, nombre)
    planas = []
    for f in filas:
        p = {k: f[k] for k in ("ciudad", "fecha", "plazo", "fecha_emision", "publicado_el", "anticipado", "pronosticador")}
        for el in temps:
            if tabla == "pronostico":
                p[el] = f[el]["pron"]
            else:
                p[f"{el}_pron"], p[f"{el}_obs"] = f[el]["pron"], f[el]["obs"]
        if tabla == "pronostico":
            p["pp"], p["pp_tipo"] = f["pp"]["pron"], f["pp"]["tipo"]
            p["viento_dir"], p["viento_int"] = " ".join(f["viento_dir"]["pron"]), f["viento_int"]["pron"]
        else:
            for el in ("pp", "viento_int"):
                p[f"{el}_pron"], p[f"{el}_obs"] = f[el]["pron"], f[el]["obs"]
            p["viento_dir_pron"] = " ".join(f["viento_dir"]["pron"])
            p["viento_dir_obs"] = f["viento_dir"]["obs"]
            p["viento_kmh_obs"] = f["viento_int"]["obs_kmh"]
            p["etiquetas"] = " ".join(f["etiquetas"] or [])
        planas.append(p)
    return _csv(planas, nombre)


# Ubicación y estación SYNOP de cada ciudad: en meteo/ciudades.py (los usa
# también la descarga de cartas).
from ..ciudades import CIUDADES_COORD, CIUDADES_SYNOP  # noqa: E402


@app.get("/api/cartas/synop")
def synop_del_dia(estacion: str, fecha: date):
    """Lo que midió una estación SINÓPTICA del SMN durante un día argentino
    (00 a 24 hs), para el gráfico del panel del pronóstico en Cartas. Está
    también en la copia pública: por eso solo entrega estaciones sinópticas
    (datos públicos del SMN), nunca las EMAs."""
    if not consultar("SELECT 1 FROM estacion WHERE id = %s AND tipo = 'sinoptica'", (estacion,)):
        raise HTTPException(404, "estación sinóptica desconocida")
    desde = datetime(fecha.year, fecha.month, fecha.day, 3, tzinfo=timezone.utc)   # 00 hs argentina
    # De 00 a 24 hs inclusive (la consulta toma el período "desde exclusive").
    filas = observaciones_sinoptica(estacion, desde=desde - timedelta(seconds=1), hasta=desde + timedelta(days=1))
    for f in filas:
        f.pop("mensaje", None)
    return {"estacion": estacion, "desde": _iso(desde), "hasta": _iso(desde + timedelta(days=1)),
            "filas": list(reversed(filas))}


def _estaciones_de_ciudad(ciudad):
    """Las estaciones que representan a una ciudad: la SYNOP del aeropuerto y
    las de la verificación (config/estaciones.yaml), sin repetir y en orden."""
    try:
        cfg = yaml.safe_load(Path(os.environ.get("ESTACIONES_CONFIG", "/config/estaciones.yaml")).read_text(encoding="utf-8"))
        listas = (((cfg or {}).get("verificacion") or {}).get("ciudades") or {}).get(ciudad) or {}
    except OSError:
        listas = {}
    ids = [CIUDADES_SYNOP.get(ciudad)] + [e for clave in ("urbana", "suburbana", "lluvia", "viento") for e in listas.get(clave) or []]
    return list(dict.fromkeys(e for e in ids if e))


@app.get("/api/cartas/observaciones-dia")
def observaciones_del_dia(request: Request, ciudad: str, fecha: date):
    """TODAS las observaciones de un día argentino (00 a 24 hs) de cada
    estación de la ciudad, para el panel de Diagnóstico. Las sinópticas, una
    fila por mensaje SYNOP (como el parte del SMN); las EMAs, una fila por
    hora de medición con todas sus variables.
    Las EMAs (datos propios, no públicos) solo van si se pide desde el
    visualizador privado o con la sesión de alguien del grupo: un visitante
    de la copia pública ve solo los SYNOP del SMN."""
    if ciudad not in CIUDADES_COORD:
        raise HTTPException(404, "ciudad desconocida")
    con_emas = WEB_MODO != "cartas" or cuentas.usuario_actual(request) is not None
    ids = _estaciones_de_ciudad(ciudad)
    info = {r["id"]: r for r in consultar("SELECT id, nombre, tipo FROM estacion WHERE id = ANY(%s)", (ids,))}
    desde = datetime(fecha.year, fecha.month, fecha.day, 3, tzinfo=timezone.utc)   # 00 hs argentina
    hasta = desde + timedelta(days=1)
    nombres = {r["id"]: r for r in consultar("SELECT id, nombre, unidad FROM variable")}
    salida, ocultas = [], 0
    for e in ids:
        est = info.get(e)
        if not est:
            continue
        if est["tipo"] == "sinoptica":
            filas = list(reversed(observaciones_sinoptica(e, desde=desde - timedelta(seconds=1), hasta=hasta)))
            salida.append({"id": e, "nombre": est["nombre"], "tipo": "sinoptica", "filas": filas})
            continue
        if not con_emas:
            ocultas += 1
            continue
        crudas = consultar("""SELECT ts, variable, valor FROM observacion
                              WHERE estacion_id = %s AND ts >= %s AND ts <= %s AND qc <> 4
                              ORDER BY ts, variable""", (e, desde, hasta))
        por_ts, vars_ = {}, []
        for r in crudas:
            por_ts.setdefault(r["ts"], {"ts": r["ts"]})[r["variable"]] = r["valor"]
            if r["variable"] not in vars_:
                vars_.append(r["variable"])
        columnas = [{"id": v, "nombre": (nombres.get(v) or {}).get("nombre", v), "unidad": (nombres.get(v) or {}).get("unidad", "")}
                    for v in vars_]
        salida.append({"id": e, "nombre": est["nombre"], "tipo": est["tipo"], "columnas": columnas,
                       "filas": _json(list(por_ts.values()))})
    return {"ciudad": ciudad, "fecha": fecha, "desde": _iso(desde), "hasta": _iso(hasta),
            "estaciones": salida, "emas_ocultas": ocultas}


@app.get("/api/modo")
def modo(request: Request):
    """"completo" (el visualizador privado) o "cartas" (la copia pública).
    La página lo pide una vez al cargar: ahí se cuenta la visita (Administración → Actividad).
    sinoptica: si está el laboratorio sinóptico (para mostrar su botón)."""
    cuentas.registrar_visita(request)
    return {"modo": WEB_MODO, "sinoptica": sinoptica_disponible(), "riesgo": riesgo_disponible()}


# ---------------------------------------------------------------------------
# Laboratorio sinóptico (uso personal del administrador)
# ---------------------------------------------------------------------------
# Lo genera un proyecto aparte (~/sinoptica_lab, con su propio entorno y su
# cron). docker-compose monta esa carpeta en SOLO LECTURA en el servicio "web"
# (NO en la copia pública). De ahí se sirven solo dos subcarpetas: www/ (la
# página) y salidas/ (las cartas); el código, la configuración y el entorno
# no. En la copia pública (modo cartas) no existe, y además la protege
# permitido(). Queda detrás de la contraseña del visor (WEB_USUARIO/WEB_CLAVE).
SINOPTICA_DIR = Path(os.environ.get("SINOPTICA_DIR", "/sinoptica"))


def sinoptica_disponible():
    return WEB_MODO != "cartas" and (SINOPTICA_DIR / "www" / "index.html").is_file()


def riesgo_disponible():
    """«Ahora → Cuencas» (estudio personal): barrios, cuencas y protocolos de la
    Municipalidad, preparados por el laboratorio (estudio/riesgo.py preparar) en
    salidas/riesgo/. Solo en el visor completo: se sirven por /sinoptica/salidas/."""
    return WEB_MODO != "cartas" and (SINOPTICA_DIR / "salidas" / "riesgo" / "cuencas.geojson").is_file()


@app.get("/sinoptica", include_in_schema=False)
def sinoptica_raiz():
    if not sinoptica_disponible():
        raise HTTPException(404)
    return RedirectResponse("/sinoptica/")


@app.get("/sinoptica/{ruta:path}", include_in_schema=False)
def sinoptica(ruta: str):
    if not sinoptica_disponible():
        raise HTTPException(404)
    if ruta.startswith("salidas/"):
        base, rel = SINOPTICA_DIR / "salidas", ruta[len("salidas/"):]
    else:
        base, rel = SINOPTICA_DIR / "www", ruta or "index.html"
    base = base.resolve()
    archivo = (base / rel).resolve()
    # Nada fuera de esas dos carpetas (ni con "../", ni con enlaces simbólicos).
    if not archivo.is_relative_to(base) or not archivo.is_file() or archivo.name.startswith("."):
        raise HTTPException(404)
    # El estado y el índice cambian con cada corrida: que el navegador no los guarde.
    cabeceras = {"Cache-Control": "no-store"} if archivo.suffix in (".json", ".txt", ".html") else {}
    return FileResponse(archivo, headers=cabeceras)


@app.get("/api/verificacion/dia")
def verificacion_dia(fecha: date, plazo: int = 0, version: str = "final"):
    """Para analizar un evento: lo que el grupo pronosticó para ESE día en
    todas las ciudades (con plazo 0 = el pronóstico del mismo día, 1 = el
    del día anterior...) y lo que se observó."""
    if version not in ("final", "original"):
        raise HTTPException(400, "version: final u original")
    if not 0 <= plazo <= 6:
        raise HTTPException(400, "plazo: de 0 a 6")
    dias = consultar("""
        SELECT e.ciudad, e.fecha_pronostico, e.capturado, e.publicado_por, e.es_correccion, e.hora_emision,
               COALESCE((e.contenido -> 'publicado_el' ->> 0)::date,
                        (e.capturado AT TIME ZONE 'America/Argentina/Buenos_Aires')::date) AS publicado_el,
               d.fecha, d.plazo_dias, d.temp_min, d.temp_max, d.temp_min_suburbana,
               d.temp_max_suburbana, d.periodos
        FROM pronostico_dia d JOIN pronostico_emision e ON e.id = d.emision_id
        WHERE d.fecha = %s AND d.plazo_dias = %s""", (fecha, plazo))
    observado = {(r["ciudad"], r["fecha"], r["elemento"]): r for r in consultar("""
        SELECT ciudad, fecha, elemento, valor, categoria, estacion_id, detalle FROM verif_observado
        WHERE fecha BETWEEN %s AND %s""", (fecha - timedelta(days=plazo + 1), fecha))}
    elegidos = puntajes.elegir_emisiones(dias, version)
    filas = {f["ciudad"]: f for f in puntajes.armar_pares(elegidos, observado)}
    extra = {d["ciudad"]: d for d in elegidos}
    con_pronosticos = {r["ciudad"] for r in consultar("SELECT DISTINCT ciudad FROM pronostico_emision")}
    ciudades = sorted(con_pronosticos | set(filas), key=lambda c: (c != "La Plata", c))
    salida = []
    for c in ciudades:
        f = filas.get(c)
        if f:
            f = {**f, "periodos": extra[c]["periodos"] or [], "hora_emision": extra[c].get("hora_emision")}
        # Para controlar a mano: la estación del aeropuerto y las que se usaron ese día.
        usadas = [v.get("estacion") for v in (f or {}).values() if isinstance(v, dict) and v.get("estacion")]
        synop = [e for e in dict.fromkeys([CIUDADES_SYNOP.get(c), *usadas]) if e and e.startswith("omm_")]
        salida.append({"ciudad": c, "coord": CIUDADES_COORD.get(c), "synop": synop, "pronostico": f})
    return {"fecha": fecha, "plazo": plazo, "ciudades": salida}


@app.get("/api/pronostico/provincia")
def pronostico_provincia_publico():
    """La portada de Pronóstico: el último pronóstico publicado de cada ciudad,
    sus cuatro días, sobre el mapa de la provincia. Pública como "Lo que
    pronosticamos" (los pronósticos publicados ya lo son). Ver cuentas.datos_provincia."""
    from .cuentas import datos_provincia
    return datos_provincia()


@app.get("/api/cartas/gefs")
def cartas_gefs():
    """Las plumas del ensamble GEFS: las corridas guardadas (la más nueva primero)
    con la dirección de su JSON (31 miembros x ciudades x ventanas de 6 h)."""
    from ..cartas import ecmwf_plumas, gefs
    lista = lambda mod: [{"clave": k, "inicio": datetime.strptime(k, "%Y%m%d%H").replace(tzinfo=timezone.utc).isoformat(),
                          "url": f"/cartas-img/{mod.CARPETA}/{k}.json"} for k, _ in mod.corridas(ARCHIVO_DIR)[:8]]
    # "ecmwf": las plumas del ensamble del ECMWF (50 miembros), para compararlas en la misma tarjeta.
    return {"corridas": lista(gefs), "ecmwf": lista(ecmwf_plumas)}


@app.get("/api/pronostico/consenso")
def pronostico_consenso():
    """El consenso de los modelos (cartas/consenso.py): por ciudad y día, los
    percentiles de los dos ensambles, dónde caen el GFS determinista y el WRF,
    el acuerdo GEFS-ECMWF, la dispersión y las etiquetas sugeridas. Público,
    como las cartas. Los umbrales se pueden ajustar en cartas.yaml (consenso)."""
    import yaml
    from ..cartas import consenso
    try:
        with open(CARTAS_CONFIG, encoding="utf-8") as f:
            umbrales = ((yaml.safe_load(f) or {}).get("consenso") or {}).get("umbrales")
    except (OSError, yaml.YAMLError, AttributeError):
        umbrales = None
    return consenso.consenso(ARCHIVO_DIR, umbrales=umbrales)


@app.get("/api/pronostico/multimodelo")
def pronostico_multimodelo():
    """Comparador de 7 modelos y dprog/dt (meteo/multimodelo.py, de Open-Meteo).
    Solo para el grupo: no está en la copia pública (uso no comercial y académico)."""
    from .. import multimodelo
    return multimodelo.leer(ARCHIVO_DIR) or {}


@app.get("/api/cartas/ecmwf")
def cartas_ecmwf():
    """Las probabilidades del ensamble del ECMWF: las corridas guardadas (la más
    nueva primero), con la dirección de sus mapas y de los valores por ciudad."""
    from ..cartas import ecmwf
    salida = []
    for c in ecmwf.corridas(ARCHIVO_DIR):
        base = f"/cartas-img/{ecmwf.CARPETA}/{c['clave']}/"
        salida.append({**c, "plantilla": base + "{zona}/{producto}_d{dia}.png", "puntos": base + "puntos.json"})
    return {"corridas": salida}


@app.get("/api/cartas/wrf")
def cartas_wrf():
    """El pronóstico del WRF del SMN (4 km) dibujado en el servidor: las
    corridas guardadas (la más nueva primero), con la dirección de sus mapas
    (/cartas-img/_wrf/<corrida>/<producto>_fPPP.png) y de los valores en cada
    ciudad (puntos.json). Público, como las cartas del GFS."""
    from ..cartas import wrf
    salida = []
    for c in wrf.corridas(ARCHIVO_DIR):
        base = f"/cartas-img/{wrf.CARPETA}/{c['clave']}/"
        # Las corridas con zonas guardan cada zona en su carpeta (las primeras, del 05/12/2026, no).
        plantilla = base + ("{zona}/" if c.get("zonas") else "") + "{producto}_f{plazo}.png"
        salida.append({**c, "plantilla": plantilla, "puntos": base + "puntos.json"})
    return {"corridas": salida}


# ---------------------------------------------------------------------------
# Cartas de diagnóstico (imágenes archivadas por el servicio de ingesta)
# ---------------------------------------------------------------------------
CARTAS_CONFIG = os.environ.get("CARTAS_CONFIG", "/config/cartas.yaml")
ARCHIVO_DIR = os.environ.get("ARCHIVO_DIR", "/archivo")


def _cartas_productos(con_pronosticos=False):
    """Las cartas activas. Sin con_pronosticos, solo las que se archivan por
    hora (las del pronóstico del GFS tienen su propia tarjeta)."""
    import yaml
    try:
        with open(CARTAS_CONFIG, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    except FileNotFoundError:
        return []
    horas = cfg.get("horas_utc", [0, 6, 12, 18])
    return [{**{k: p.get(k) for k in ("id", "nombre", "nivel", "fuente", "zona", "dominio", "solo_con_tormenta", "grupo",
                                      "region", "ancho_px")},
             "horas_utc": p.get("horas_utc", horas), "solo_archivo": p.get("descargar", True) is False,
             "pronostico": p.get("pronostico", True)}
            for p in cfg.get("productos", [])
            if p.get("activo", True) and (con_pronosticos or p.get("fuente") not in FUENTES_PRONOSTICO)]


# Cartas de pronóstico dibujadas en el servidor (una carpeta por carta y por corrida, no por hora).
FUENTES_PRONOSTICO = ("gfs_pronostico", "ecmwf_pronostico")
MODELOS_PRONOSTICO = {"gfs": "gfs_pronostico", "ecmwf": "ecmwf_pronostico"}


# ---------------------------------------------------------------------------
# Coordenadas de cada carta (para medir distancias y áreas en el visor)
# ---------------------------------------------------------------------------
# Dos formas, que la página sabe usar:
#   {"tipo": "mercator", "marco": ...}  las cartas estilo Bentley (las propias
#        del GFS y las de su página: mismo marco, ver estilo_bentley.marco)
#   {"tipo": "lineal", "ax", "bx", "ay", "by", "y": "lat" | "merc"}
#        fracción x de la imagen = ax·lon + bx; fracción y = ay·Y + by, con
#        Y = latitud (mapas latitud-longitud) o la y de Mercator (en radianes).
# Una carta puede traer la suya en config/cartas.yaml (clave `georef`), por
# ejemplo la que se arma calibrando en el visor (lugares conocidos).
_GEOREF_CACHE = {}


def _georef_mercator():
    if "mercator" not in _GEOREF_CACHE:
        try:
            from ..cartas import estilo_bentley
            _GEOREF_CACHE["mercator"] = estilo_bentley.marco()
        except Exception:                         # sin cartopy: el marco guardado con alguna corrida
            from ..cartas import pronostico
            marco = None
            for p in _cartas_productos(con_pronosticos=True):
                if p["fuente"] == "gfs_pronostico":
                    marco = next((c.get("marco") for c in pronostico.corridas(ARCHIVO_DIR, p["id"]) if c.get("marco")), None)
                    if marco:
                        break
            if not marco:
                return None
            _GEOREF_CACHE["mercator"] = marco
    return {"tipo": "mercator", "marco": _GEOREF_CACHE["mercator"]}


def _georef_region(region):
    """Mapas propios latitud-longitud (rayos del GLM): la caja exacta del mapa."""
    clave = ("region", tuple(region))
    if clave not in _GEOREF_CACHE:
        from ..satelite import render
        m = render.marco(region)
        (c0, c1, c2, c3), (lon0, lon1, lat0, lat1) = m["caja"], m["region"]
        ax = (c2 - c0) / (lon1 - lon0)
        ay = (c3 - c1) / (lat0 - lat1)
        _GEOREF_CACHE[clave] = {"tipo": "lineal", "ax": ax, "bx": c0 - ax * lon0, "ay": ay, "by": c1 - ay * lat1, "y": "lat"}
    return _GEOREF_CACHE[clave]


_LATLON_OGIMET = re.compile(r"Lat:\s*(\d+)-(\d+)-(\d+)([NS])\s+Lon:\s*(\d+)-(\d+)-(\d+)([EW])")


def ajustar_lineal(puntos):
    """puntos: [(fx, fy, lon, lat)] (fx, fy: fracción de la imagen, 0 a 1) ->
    las rectas fx = ax*lon + bx y fy = ay*Y(lat) + by por mínimos cuadrados,
    con Y la latitud o la de Mercator (la que mejor ajuste), y el error medio
    en km. Es el mismo formato que la calibración a mano del visor."""
    import math

    import numpy as np
    lon = np.array([p[2] for p in puntos]); lat = np.array([p[3] for p in puntos])
    fx = np.array([p[0] for p in puntos]); fy = np.array([p[1] for p in puntos])
    ax, bx = np.polyfit(lon, fx, 1)
    mejor = None
    for tipo in ("lat", "merc"):
        Y = lat if tipo == "lat" else np.log(np.tan(np.pi / 4 + np.radians(lat) / 2))
        ay, by = np.polyfit(Y, fy, 1)
        lon2 = (fx - bx) / ax
        y2 = (fy - by) / ay
        lat2 = y2 if tipo == "lat" else np.degrees(2 * np.arctan(np.exp(y2)) - np.pi / 2)
        # distancia en km entre la posición real y la que da el ajuste (aprox. plana, alcanza para el error)
        dkm = 111.2 * np.hypot((lon2 - lon) * np.cos(np.radians(lat)), lat2 - lat)
        g = {"tipo": "lineal", "ax": float(ax), "bx": float(bx), "ay": float(ay), "by": float(by), "y": tipo,
             "error_km": round(float(dkm.mean()), 1), "n": len(puntos)}
        if mejor is None or g["error_km"] < mejor["error_km"]:
            mejor = g
    return mejor if math.isfinite(mejor["error_km"]) else None


def _georef_ogimet(producto):
    """Los mapas de Ogimet no dicen su proyección, pero cada estación del mapa
    trae su cartel con la latitud y la longitud exactas y el lugar (en
    píxeles) donde está dibujada: con decenas de estaciones se calibra solo.
    Se usa el último mapa con carteles guardado de ese producto."""
    from PIL import Image

    from ..cartas import archivo
    carpeta = Path(ARCHIVO_DIR) / "cartas" / "_areas" / producto
    ultimos = sorted(carpeta.glob("*/*/*.json"))
    if not ultimos:
        return None
    ruta = ultimos[-1]
    clave = ("ogimet", str(ruta), ruta.stat().st_mtime)
    if clave in _GEOREF_CACHE:
        return _GEOREF_CACHE[clave]
    ts = datetime.strptime(ruta.stem.rsplit("_", 1)[1], "%Y%m%d%H").replace(tzinfo=timezone.utc)
    imagen = next((f for f in (archivo.ruta(ARCHIVO_DIR, producto, ts, e) for e in ("png", "gif", "jpg")) if f.exists()), None)
    if not imagen:
        return None
    with Image.open(imagen) as im:
        ancho, alto = im.size
    zonas = json.loads(ruta.read_text(encoding="utf-8"))
    puntos = []
    for z in zonas if isinstance(zonas, list) else []:
        m = _LATLON_OGIMET.search(z.get("texto") or "")
        if not m:
            continue
        g1, m1, s1, ns, g2, m2, s2, ew = m.groups()
        lat = (int(g1) + int(m1) / 60 + int(s1) / 3600) * (-1 if ns == "S" else 1)
        lon = (int(g2) + int(m2) / 60 + int(s2) / 3600) * (-1 if ew == "W" else 1)
        x1, y1, x2, y2 = z["caja"]
        puntos.append(((x1 + x2) / 2 / ancho, (y1 + y2) / 2 / alto, lon, lat))
    g = ajustar_lineal(puntos) if len(puntos) >= 4 else None
    if g:
        g["origen"] = f"automática, con {len(puntos)} estaciones del mapa (error medio {g['error_km']} km)"
    _GEOREF_CACHE[clave] = g
    return g


def _calibraciones_compartidas():
    """Las calibraciones hechas a mano en el visor y guardadas para todos."""
    try:
        return {r["producto"]: {**r["georef"], "compartida": True, "por": r["por"]}
                for r in consultar("SELECT producto, georef, por FROM carta_calibracion")}
    except Exception:                  # la tabla todavía no existe
        return {}


@app.get("/api/cartas/georef")
def cartas_georef():
    """Para cada carta, cómo pasar de un punto de la imagen a latitud y
    longitud (o null si no se sabe: el visor ofrece calibrarla)."""
    import yaml
    try:
        with open(CARTAS_CONFIG, encoding="utf-8") as f:
            cfg = {p["id"]: p for p in (yaml.safe_load(f) or {}).get("productos", [])}
    except FileNotFoundError:
        cfg = {}
    salida = {}
    compartidas = _calibraciones_compartidas()
    for p in _cartas_productos(con_pronosticos=True):
        c = cfg.get(p["id"], {})
        try:
            if c.get("georef"):
                salida[p["id"]] = c["georef"]
            elif p["fuente"] in ("gfs_pronostico", "ecmwf_pronostico", "gfs_analisis", "bentley"):
                salida[p["id"]] = _georef_mercator()
            elif p["fuente"] == "glm" and c.get("region"):
                salida[p["id"]] = _georef_region(c["region"])
            elif p["fuente"] == "ploteo" and c.get("region"):
                from ..cartas import ploteo
                salida[p["id"]] = ploteo.georef(c["region"])
            elif p["fuente"] == "ogimet":
                salida[p["id"]] = _georef_ogimet(p["id"]) or compartidas.get(p["id"])
            elif p["fuente"] == "star" and c.get("sector"):
                # Todas las imágenes de NOAA STAR de un mismo sector tienen el mismo
                # encuadre (1800x1080): calibrar una alcanza para todas.
                propia = compartidas.get(p["id"])
                if not propia:
                    otra = next((q for q in cfg.values() if q.get("fuente") == "star" and q.get("sector") == c["sector"]
                                 and q.get("id") in compartidas), None)
                    if otra:
                        propia = {**compartidas[otra["id"]], "origen": f"de la calibración de «{otra.get('nombre', otra['id'])}» (mismo sector de NOAA)"}
                salida[p["id"]] = propia
            else:
                salida[p["id"]] = compartidas.get(p["id"])
        except Exception as ex:                  # una carta sin coordenadas no rompe las demás
            logging.getLogger(__name__).warning("georef %s: %s", p["id"], ex)
            salida[p["id"]] = None
    return salida


@app.get("/api/cartas/disponibles")
def cartas_disponibles(mes: str | None = None):
    """Horas (UTC) con cartas archivadas: {ts: [productos]}. mes=AAAA-MM para uno solo."""
    from ..cartas import archivo
    if mes and not (len(mes) == 7 and mes[4] == "-" and mes.replace("-", "").isdigit()):
        raise HTTPException(400, "mes: AAAA-MM")
    return archivo.disponibles(ARCHIVO_DIR, [p["id"] for p in _cartas_productos()], mes)


@app.get("/api/cartas")
def cartas(ts: datetime):
    """Las cartas de una hora UTC (ej. ts=2026-10-12T12:00Z), con la dirección
    de cada imagen. Los mapas de Ogimet son transparentes: "fondo" es la
    geografía que va debajo."""
    from ..cartas import archivo
    ts = (ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    raiz = Path(ARCHIVO_DIR) / "cartas"
    dibujos = _dibujos_de(ts)
    salida = []
    for p in _cartas_productos():
        p["dibujo"] = dibujos.get(p["id"])
        f = archivo.fondo(ARCHIVO_DIR, f"ogimet_{p['zona']}") if p["fuente"] == "ogimet" else None
        p["capas"] = {}
        if p["fuente"] == "ploteo" and p.get("region"):
            # Carta de ploteo: la geografía va de fondo y las isobaras son una
            # capa aparte que el visor muestra u oculta (botón "Isobaras").
            from ..cartas import ploteo
            f = archivo.fondo(ARCHIVO_DIR, ploteo.nombre_fondo(p))
            c = archivo.ruta_capa(ARCHIVO_DIR, p["id"], ts, "isobaras")
            if c.exists():
                p["capas"]["isobaras"] = "/cartas-img/" + c.relative_to(raiz).as_posix()
        p["fondo"] = "/cartas-img/" + f.relative_to(raiz).as_posix() if f else None
        m = archivo.ruta_miniatura(ARCHIVO_DIR, p["id"], ts)
        p["miniatura"] = "/cartas-img/" + m.relative_to(raiz).as_posix() if m.exists() else None
        a = archivo.ruta_areas(ARCHIVO_DIR, p["id"], ts)
        p["areas"] = "/cartas-img/" + a.relative_to(raiz).as_posix() if a.exists() else None
        url = None
        for ext in ("png", "gif", "jpg"):
            f = archivo.ruta(ARCHIVO_DIR, p["id"], ts, ext)
            if f.exists():
                url = "/cartas-img/" + f.relative_to(raiz).as_posix()
                break
        salida.append({**p, "url": url})
    return {"ts": ts, "productos": salida}


@app.get("/api/cartas/pronostico")
def cartas_pronostico(corrida: str | None = None, modelo: str = "gfs"):
    """Pronóstico del GFS (las cartas dibujadas en el servidor y, si están
    activadas, las de la página de Bentley): por carta, la corrida y la imagen
    de cada plazo. corrida=AAAAMMDDHH pide una del historial (si no, la última).
    Además: las corridas guardadas ("corridas", con sus plazos), la plantilla
    de la dirección de cada imagen (para armar las de otras corridas), el marco
    del mapa (para ubicar puntos) y las ciudades del pronóstico del grupo."""
    from ..cartas import pronostico
    if corrida and not (len(corrida) == 10 and corrida.isdigit()):
        raise HTTPException(400, "corrida: AAAAMMDDHH")
    if modelo not in MODELOS_PRONOSTICO:
        raise HTTPException(400, "modelo: gfs o ecmwf")
    fuente = MODELOS_PRONOSTICO[modelo]
    # Qué modelos tienen alguna corrida dibujada (para el selector de la página).
    hay = {m: any(pronostico.leer(ARCHIVO_DIR, p["id"]) for p in _cartas_productos(con_pronosticos=True) if p["fuente"] == f)
           for m, f in MODELOS_PRONOSTICO.items()}
    salida = []
    for p in _cartas_productos(con_pronosticos=True):
        if not (p["fuente"] == fuente
                or (modelo == "gfs" and p["fuente"] == "bentley" and p["pronostico"] and not p["solo_archivo"])):
            continue
        todas = pronostico.corridas(ARCHIVO_DIR, p["id"])
        if not todas:
            continue
        d = next((x for x in todas if datetime.fromisoformat(x["inicio"]).strftime("%Y%m%d%H") == corrida), None) if corrida else todas[0]
        if not d:
            continue
        base = f"/cartas-img/{pronostico.CARPETA}/{p['id']}/"
        salida.append({"id": p["id"], "nombre": p["nombre"], "nivel": p["nivel"], "inicio": d["inicio"],
                       "esperados": d.get("esperados", len(d["cuadros"])), "marco": d.get("marco"),
                       "plantilla": base + pronostico.nombre(p["id"], datetime(2000, 1, 1), 0)
                                    .replace("2000010100", "{corrida}").replace("f000", "f{plazo}"),
                       "corridas": [{"inicio": x["inicio"], "plazos": [c["plazo_h"] for c in x["cuadros"]]} for x in todas],
                       "cuadros": [{**c, "url": base + c["archivo"]} for c in d["cuadros"]]})
    ciudades = {c: {"lat": la, "lon": lo} for c, (la, lo) in CIUDADES_COORD.items()}
    return {"productos": salida, "ciudades": ciudades, "modelo": modelo, "modelos": hay}


@app.get("/api/cartas/pronostico/punto")
def pronostico_punto(ciudad: str, corrida: str | None = None):
    """Meteograma del PRONÓSTICO: los valores del GFS en la ciudad para cada
    plazo de una corrida (la última, o corrida=AAAAMMDDHH)."""
    from ..cartas import puntos
    from ..ciudades import PUNTOS_GFS
    if ciudad not in PUNTOS_GFS:
        raise HTTPException(404, "ciudad desconocida")
    if corrida and not (len(corrida) == 10 and corrida.isdigit()):
        raise HTTPException(400, "corrida: AAAAMMDDHH")
    if corrida:
        inicio = datetime.strptime(corrida, "%Y%m%d%H").replace(tzinfo=timezone.utc)
    else:
        # La última corrida que tiene los valores guardados.
        archivos = sorted((Path(ARCHIVO_DIR) / "cartas" / puntos.CARPETA_PRONOSTICO).glob("gfs_*.json"))
        if not archivos:
            return {"ciudad": ciudad, "inicio": None, "plazos": [], "ciudades": list(PUNTOS_GFS)}
        inicio = datetime.strptime(archivos[-1].stem[4:], "%Y%m%d%H").replace(tzinfo=timezone.utc)
    d = puntos.leer_pronostico(ARCHIVO_DIR, inicio) or {"plazos": {}}
    filas = [{"plazo": int(p), "valida": _iso(inicio + timedelta(hours=int(p))), **(v.get(ciudad) or {})}
             for p, v in sorted(d["plazos"].items(), key=lambda x: int(x[0]))]
    return {"ciudad": ciudad, "inicio": _iso(inicio) if d["plazos"] else None, "plazos": filas, "ciudades": list(PUNTOS_GFS)}


@app.get("/api/cartas/indices")
def indices_climaticos(fecha: date | None = None, desde: date | None = None, hasta: date | None = None,
                       meses: int = 12, solo: str | None = None):
    """Índices climáticos (ENSO, SAM, MJO, Índico, Atlántico, PDO): el estado
    en `fecha`, el resumen del período desde-hasta y la serie de los últimos
    `meses` meses (ver meteo/indices.py)."""
    from .. import indices
    fecha = fecha or date.today()
    if desde and hasta and desde > hasta:
        raise HTTPException(400, "desde tiene que ser anterior a hasta")
    meses = max(1, min(meses, 600))       # 600: toda la serie (para el gráfico ampliado)
    return {"fecha": fecha.isoformat(), "desde": desde and desde.isoformat(), "hasta": hasta and hasta.isoformat(),
            "indices": indices.estado(ARCHIVO_DIR, fecha, desde, hasta, fecha - timedelta(days=31 * meses), solo)}


@app.get("/api/cartas/punto")
def diagnostico_punto(ciudad: str, desde: datetime, hasta: datetime, perfiles: bool = False):
    """Meteograma de diagnóstico de una ciudad: lo que pasó arriba (los
    valores del análisis del GFS cada 6 h, cartas/puntos.py) y en superficie
    (lo que midió su estación del SMN, cada hora). Hasta 16 días. Con
    perfiles=true, también el perfil vertical de cada análisis (para el corte
    tiempo-altura)."""
    from ..cartas import puntos
    from ..ciudades import PUNTOS_GFS, SYNOP_PUNTOS
    if ciudad not in PUNTOS_GFS:
        raise HTTPException(404, "ciudad desconocida")
    desde = (desde if desde.tzinfo else desde.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    hasta = (hasta if hasta.tzinfo else hasta.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    if not timedelta(0) < hasta - desde <= timedelta(days=16):
        raise HTTPException(400, "período inválido (hasta 16 días)")
    gfs = []
    t = desde.replace(minute=0, second=0, microsecond=0)
    t -= timedelta(hours=t.hour % 6)
    if t < desde:
        t += timedelta(hours=6)            # el primer análisis DENTRO del período
    while t <= hasta:
        d = puntos.leer(ARCHIVO_DIR, t)
        v = (d or {}).get("ciudades", {}).get(ciudad)
        if v:
            gfs.append({"ts": _iso(t), **{k: x for k, x in v.items() if k != "perfil"},
                        "perfil": v.get("perfil") if perfiles else "perfil" in v})
        t += timedelta(hours=6)
    est = SYNOP_PUNTOS.get(ciudad)
    obs = []
    if est:
        cols = ("temp", "td", "pnm", "viento_dir", "viento_vel", "precip_1h", "precip_3h", "precip_6h", "ww")
        columnas = ", ".join(f"max(valor) FILTER (WHERE variable = '{c}') AS {c}" for c in cols)
        obs = _json(consultar(f"""
            SELECT ts, {columnas} FROM observacion
            WHERE estacion_id = %s AND ts >= %s AND ts <= %s AND qc <> 4
            GROUP BY ts ORDER BY ts""", (est, desde, hasta)))
    return {"ciudad": ciudad, "estacion": est, "desde": _iso(desde), "hasta": _iso(hasta), "gfs": gfs, "obs": obs,
            "ciudades": list(PUNTOS_GFS)}


@app.get("/api/cartas/sondeo")
def sondeo(ciudad: str, ts: datetime):
    """Sondeo de una ciudad a una hora sinóptica: el del análisis del GFS
    (perfil guardado en cartas/_puntos, con la superficie del modelo abajo) y,
    si hay, el radiosondeo real de Ezeiza de esa hora (IGRA). Con los índices
    de cada uno (sondeos.indices) y los que calcula el propio GFS."""
    import yaml

    from ..cartas import puntos, sondeos
    from ..ciudades import PUNTOS_GFS
    if ciudad not in PUNTOS_GFS:
        raise HTTPException(404, "ciudad desconocida")
    ts = (ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    salida = {"ciudad": ciudad, "ts": _iso(ts), "gfs": None, "real": None}
    v = ((puntos.leer(ARCHIVO_DIR, ts) or {}).get("ciudades") or {}).get(ciudad)
    if v and v.get("perfil"):
        pf, sup = v["perfil"], v.get("sup") or {}
        niveles = [{"p": p, "z": z, "t": t, "td": td, "dir": d, "kt": k}
                   for p, z, t, td, d, k in zip(pf["p"], pf["z"], pf["t"], pf["td"], pf["dir"], pf["kt"])]
        if {"p", "t", "td"} <= sup.keys() and (not niveles or sup["p"] > niveles[0]["p"]):
            v10 = sup.get("v") or [None, None]
            niveles.insert(0, {"p": sup["p"], "z": sup.get("z"), "t": sup["t"], "td": sup["td"], "dir": v10[1], "kt": v10[0]})
        salida["gfs"] = {"niveles": niveles, "indices": sondeos.indices(niveles),
                         "modelo": {k: v.get(k) for k in ("cape", "cin", "pw")}}
    try:
        with open(CARTAS_CONFIG, encoding="utf-8") as f:
            estaciones = (yaml.safe_load(f) or {}).get("sondeos") or []
    except FileNotFoundError:
        estaciones = []
    for e in estaciones:
        real = sondeos.leer(ARCHIVO_DIR, str(e["id"]), ts)
        if real:
            salida["real"] = {"estacion": str(e["id"]), "nombre": e.get("nombre"), "niveles": real["niveles"],
                              "indices": sondeos.indices(real["niveles"])}
            break
    return salida


@app.get("/api/cartas/estaciones-omm")
def estaciones_omm():
    """Nombre de cada estación sinóptica de Sudamérica, por número OMM (para
    los mapas de Ogimet, que solo dan el número)."""
    from ..cartas import ogimet
    return ogimet.nombres_omm()


@app.get("/api/cartas/ploteo/leyenda")
def ploteo_leyenda():
    """Qué significa cada símbolo de la carta de ploteo (tablas de la OMM, en castellano)."""
    from ..cartas import simbolos
    return simbolos.leyenda()


@app.get("/api/cartas/ploteo/simbolos.ttf")
def ploteo_fuente():
    """La fuente de símbolos meteorológicos de MetPy: el navegador dibuja
    los mismos símbolos que la carta, nítidos y del color del tema."""
    from ..cartas import simbolos
    return FileResponse(simbolos.ruta_fuente(), media_type="font/ttf",
                        headers={"Cache-Control": "public, max-age=604800"})


@app.get("/api/cartas/ploteo/ejemplo.png")
def ploteo_ejemplo():
    """Un modelo de estación con cada dato señalado."""
    from ..cartas import simbolos
    return Response(simbolos.ejemplo_png(), media_type="image/png",
                    headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/cartas/observaciones")
def observaciones_de_la_hora(ts: datetime):
    """Lo observado a la hora de la carta: el SYNOP de esa hora de cada
    estación del SMN."""
    ts = (ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    columnas = ",\n".join(f"max(o.valor) FILTER (WHERE o.variable = '{c}') AS {c}" for c in COLUMNAS_SYNOP)
    smn = consultar(f"""
        SELECT e.id, e.nombre, {columnas}
        FROM estacion e JOIN observacion o ON o.estacion_id = e.id
        WHERE e.tipo = 'sinoptica' AND e.activa AND o.ts = %s AND o.qc <> 4
        GROUP BY e.id, e.nombre ORDER BY e.nombre""", (ts,))
    for f in smn:
        if f["hum"] is None:
            f["hum"] = humedad_relativa(f["temp"], f["td"])
    return {"ts": _iso(ts), "smn": _json(smn)}


# ---------------------------------------------------------------------------
# Dibujos de análisis sobre las cartas
# ---------------------------------------------------------------------------
# Un dibujo es {"ancho", "alto", "elementos": [...]}: coordenadas en un
# lienzo de `ancho` x `alto` (el de la imagen, escalado a 1000 de ancho), así
# se dibuja igual en la placa chica que en el visor grande.
TIPOS_DIBUJO = {"trazo", "frente", "centro", "texto", "flecha", "simbolo"}
MAX_ELEMENTOS = 2000


def _dibujos_de(ts):
    try:
        return {r["producto"]: r["dibujo"] for r in consultar(
            "SELECT producto, dibujo FROM carta_dibujo WHERE ts = %s", (ts,))}
    except Exception:          # la tabla todavía no existe: sin dibujos
        return {}


def _validar_dibujo(d):
    if not isinstance(d, dict) or not isinstance(d.get("elementos"), list):
        raise HTTPException(400, "dibujo: {ancho, alto, elementos: [...]}")
    if len(d["elementos"]) > MAX_ELEMENTOS:
        raise HTTPException(400, f"dibujo: hasta {MAX_ELEMENTOS} elementos")
    for e in d["elementos"]:
        if not isinstance(e, dict) or e.get("tipo") not in TIPOS_DIBUJO:
            raise HTTPException(400, f"dibujo: tipo de elemento desconocido ({str(e)[:40]})")
    for k in ("ancho", "alto"):
        if not isinstance(d.get(k), (int, float)) or not 10 <= d[k] <= 10000:
            raise HTTPException(400, f"dibujo: {k} inválido")
    return {"ancho": d["ancho"], "alto": d["alto"], "elementos": d["elementos"]}


def _producto_valido(producto):
    if producto not in {p["id"] for p in _cartas_productos()}:
        raise HTTPException(404, "carta desconocida")


@app.get("/api/cartas/dibujo")
def leer_dibujo(producto: str, ts: datetime):
    ts = (ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    return {"producto": producto, "ts": _iso(ts), "dibujo": _dibujos_de(ts).get(producto)}


@app.put("/api/cartas/dibujo")
def guardar_dibujo(request: Request, producto: str, ts: datetime, dibujo: dict = Body(...)):
    """Guarda (o, si quedó vacío, borra) el dibujo de una carta. Solo en el
    visualizador completo: en la copia pública no existe la conexión de escritura."""
    if pool_escritura is None:
        raise HTTPException(405, "acá no se puede dibujar")
    _producto_valido(producto)
    ts = (ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    d = _validar_dibujo(dibujo)
    autor = _usuario(request.headers.get("authorization", ""))
    with pool_escritura.connection() as conn:
        if not d["elementos"]:
            conn.execute("DELETE FROM carta_dibujo WHERE producto = %s AND ts = %s", (producto, ts))
        else:
            conn.execute("""
                INSERT INTO carta_dibujo (producto, ts, dibujo, autor) VALUES (%s, %s, %s, %s)
                ON CONFLICT (producto, ts) DO UPDATE
                SET dibujo = EXCLUDED.dibujo, autor = EXCLUDED.autor, actualizado = now()""",
                         (producto, ts, Jsonb(d), autor))
    return {"ok": True, "elementos": len(d["elementos"])}


# ---------------------------------------------------------------------------
# Bitácora de las estaciones: cortes, fallas y mantenimiento
# ---------------------------------------------------------------------------
# Los CORTES (huecos en los datos) se calculan solos a partir de las
# observaciones. La CAUSA no se puede adivinar: se anota a mano en la tabla
# estacion_incidente, y después se cruza con los cortes para saber cuántas
# horas se perdieron por cada motivo.
CAUSAS = {
    # Fallas
    "internet": "Corte de internet / WiFi",
    "energia": "Corte de luz / batería",
    "equipo": "Falla del equipo (placa, consola, datalogger)",
    "sensor": "Falla de un sensor",
    "plataforma": "Falla de la plataforma (ThingSpeak, Wunderground, Facultad)",
    "servidor": "Falla de nuestro servidor",
    "clima": "Daño por tormenta, viento, rayo",
    "vandalismo": "Robo o vandalismo",
    "desconocida": "No se sabe",
    # Mantenimiento (planificado)
    "mantenimiento": "Mantenimiento / limpieza",
    "calibracion": "Calibración o cambio de sensor",
    "traslado": "Traslado o reinstalación",
    "otra": "Otra",
}
TOLERANCIA = timedelta(minutes=30)   # restos menores de un corte con causa: se le suman
MANTENIMIENTO = {"mantenimiento", "calibracion", "traslado"}
DATOS_DURANTE = {"sin_datos": "Sin datos", "dudosos": "Datos dudosos", "normales": "Datos normales"}


def _utc(t):
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _escritura():
    if pool_escritura is None:
        raise HTTPException(405, "acá no se puede modificar nada")
    return pool_escritura


def _validar_incidente(d):
    if not isinstance(d, dict):
        raise HTTPException(400, "se esperaba un objeto")
    if d.get("causa") not in CAUSAS:
        raise HTTPException(400, f"causa desconocida: {d.get('causa')}")
    datos = d.get("datos") or "sin_datos"
    if datos not in DATOS_DURANTE:
        raise HTTPException(400, f"datos: {', '.join(DATOS_DURANTE)}")
    try:
        desde = _utc(datetime.fromisoformat(str(d["desde"]).replace("Z", "+00:00")))
        hasta = _utc(datetime.fromisoformat(str(d["hasta"]).replace("Z", "+00:00"))) if d.get("hasta") else None
    except (KeyError, ValueError):
        raise HTTPException(400, "desde/hasta: fecha y hora inválidas")
    if hasta and hasta <= desde:
        raise HTTPException(400, "«hasta» tiene que ser posterior a «desde»")
    estacion = d.get("estacion_id") or None
    if estacion and not consultar("SELECT 1 FROM estacion WHERE id = %s", (estacion,)):
        raise HTTPException(400, f"estación desconocida: {estacion}")
    texto = (d.get("descripcion") or "").strip()[:2000] or None
    return {"estacion_id": estacion, "causa": d["causa"], "desde": desde, "hasta": hasta,
            "datos": datos, "descripcion": texto}


@app.get("/api/incidentes/causas")
def causas_de_incidentes():
    return {"causas": CAUSAS, "mantenimiento": sorted(MANTENIMIENTO), "datos": DATOS_DURANTE}


def _incidentes(desde, hasta, estacion=None):
    return consultar("""
        SELECT i.id, i.estacion_id, coalesce(e.nombre, 'Toda la red') AS estacion, i.causa, i.desde, i.hasta,
               i.datos, i.descripcion, i.autor, i.actualizado
        FROM estacion_incidente i LEFT JOIN estacion e ON e.id = i.estacion_id
        WHERE i.desde < %s AND coalesce(i.hasta, 'infinity') > %s
          AND (%s::text IS NULL OR i.estacion_id = %s OR i.estacion_id IS NULL)
        ORDER BY i.desde DESC""", (hasta, desde, estacion, estacion))


@app.get("/api/incidentes")
def listar_incidentes(dias: float = 30, desde: datetime | None = None, hasta: datetime | None = None,
                      estacion: str | None = None, formato: str = "json"):
    """Lo anotado en la bitácora que cae (aunque sea en parte) en el período."""
    desde, hasta = _rango(dias, desde, hasta, 3660)
    filas = _incidentes(desde, hasta, estacion)
    if formato == "csv":
        return _csv(filas, "bitacora_estaciones")
    return _json(filas)


@app.post("/api/incidentes")
def crear_incidente(request: Request, incidente: dict = Body(...)):
    d = _validar_incidente(incidente)
    autor = _usuario(request.headers.get("authorization", ""))
    with _escritura().connection() as conn:
        fila = conn.execute("""
            INSERT INTO estacion_incidente (estacion_id, causa, desde, hasta, datos, descripcion, autor)
            VALUES (%(estacion_id)s, %(causa)s, %(desde)s, %(hasta)s, %(datos)s, %(descripcion)s, %(autor)s)
            RETURNING id""", {**d, "autor": autor}).fetchone()
    return {"ok": True, "id": fila["id"]}


@app.put("/api/incidentes/{incidente_id}")
def editar_incidente(request: Request, incidente_id: int, incidente: dict = Body(...)):
    d = _validar_incidente(incidente)
    autor = _usuario(request.headers.get("authorization", ""))
    with _escritura().connection() as conn:
        n = conn.execute("""
            UPDATE estacion_incidente SET estacion_id = %(estacion_id)s, causa = %(causa)s, desde = %(desde)s,
                   hasta = %(hasta)s, datos = %(datos)s, descripcion = %(descripcion)s,
                   autor = coalesce(%(autor)s, autor), actualizado = now()
            WHERE id = %(id)s""", {**d, "autor": autor, "id": incidente_id}).rowcount
    if not n:
        raise HTTPException(404, "no existe")
    return {"ok": True, "id": incidente_id}


@app.delete("/api/incidentes/{incidente_id}")
def borrar_incidente(incidente_id: int):
    with _escritura().connection() as conn:
        n = conn.execute("DELETE FROM estacion_incidente WHERE id = %s", (incidente_id,)).rowcount
    if not n:
        raise HTTPException(404, "no existe")
    return {"ok": True}


def _restar(tramos, a, b):
    """Saca el intervalo [a, b) de una lista de tramos [(inicio, fin)]: devuelve
    (lo que queda, cuánto se sacó)."""
    quedan, sacado = [], timedelta(0)
    for x, y in tramos:
        if b <= x or a >= y:
            quedan.append((x, y))
            continue
        sacado += min(y, b) - max(x, a)
        if x < a:
            quedan.append((x, a))
        if b < y:
            quedan.append((b, y))
    return quedan, sacado


def cortes_de_estacion(huecos, primero, ultimo, hay_previos, desde, hasta, umbral):
    """Arma los cortes de UNA estación en [desde, hasta).

    huecos: [(último dato antes del hueco, primer dato después)] más largos que
    el umbral. primero/ultimo: primer y último dato de la ventana consultada.
    hay_previos: si la estación tenía datos antes de la ventana (si no, el
    período "empieza" cuando empezó la estación: antes no estaba caída, no existía).
    Devuelve (inicio efectivo del período, [(inicio, fin, sigue)])."""
    if primero is None:
        return (desde, [(desde, hasta, True)]) if hay_previos else (None, [])
    inicio = desde
    cortes = []
    if primero > desde:
        if hay_previos:
            if primero - desde > umbral:
                cortes.append((desde, primero, False))
        else:
            inicio = primero
    for a, b in huecos:
        a, b = max(a, inicio), min(b, hasta)
        if b > a:
            cortes.append((a, b, False))
    if hasta - ultimo > umbral:
        cortes.append((max(ultimo, inicio), hasta, True))
    return inicio, cortes


@app.get("/api/estaciones/disponibilidad")
def disponibilidad(dias: float = 30, desde: datetime | None = None, hasta: datetime | None = None,
                   umbral_min: int = 60, tipo: str = "ema"):
    """Cuánto tiempo estuvo cada estación sin mandar datos, cada corte, y
    cuántas horas se explican por cada causa anotada en la bitácora.

    Un "corte" es un hueco de más de `umbral_min` minutos entre dos datos
    seguidos (de cualquier variable). Lo que no tiene una causa anotada que lo
    cubra queda como "sin_explicar"."""
    desde, hasta = _rango(dias, desde, hasta, 400)
    hasta = min(hasta, datetime.now(timezone.utc))
    umbral = timedelta(minutes=max(15, min(umbral_min, 24 * 60)))
    mirar_desde = desde - timedelta(days=30)   # para saber si ya venía caída
    est = consultar("SELECT id, nombre FROM estacion WHERE tipo = %s AND activa ORDER BY nombre", (tipo,))
    ids = [e["id"] for e in est]
    huecos = consultar("""
        WITH t AS (
            SELECT DISTINCT estacion_id, ts FROM observacion
            WHERE estacion_id = ANY(%s) AND ts >= %s AND ts < %s AND qc <> 4
        )
        SELECT estacion_id, antes, despues FROM (
            SELECT estacion_id, lag(ts) OVER (PARTITION BY estacion_id ORDER BY ts) AS antes, ts AS despues FROM t
        ) l WHERE despues - antes > %s AND despues > %s
        ORDER BY 1, 2""", (ids, mirar_desde, hasta, umbral, desde))
    bordes = {f["estacion_id"]: f for f in consultar("""
        SELECT estacion_id, min(ts) AS primero, max(ts) AS ultimo FROM observacion
        WHERE estacion_id = ANY(%s) AND ts >= %s AND ts < %s AND qc <> 4 GROUP BY 1""", (ids, mirar_desde, hasta))}
    incidentes = _incidentes(desde, hasta)
    ahora = datetime.now(timezone.utc)

    salida, totales = [], {}
    for e in est:
        b = bordes.get(e["id"], {})
        primero = b.get("primero")
        previos = True
        if primero is None or primero > desde:     # ¿estaba caída desde antes, o recién empezó?
            previos = bool(consultar("SELECT 1 FROM observacion WHERE estacion_id = %s AND ts < %s LIMIT 1",
                                     (e["id"], mirar_desde)))
        inicio, cortes = cortes_de_estacion(
            [(h["antes"], h["despues"]) for h in huecos if h["estacion_id"] == e["id"]],
            primero, b.get("ultimo"), previos, desde, hasta, umbral)
        if inicio is None:
            continue    # todavía no mandó nunca nada
        propios = sorted((i for i in incidentes if i["estacion_id"] in (e["id"], None)), key=lambda i: i["desde"])
        por_causa, sin_explicar, lista = {}, timedelta(0), []
        for a, z, sigue in cortes:
            tramos = [(a, z)]
            causas = []
            for i in propios:
                tramos, h = _restar(tramos, i["desde"], i["hasta"] or ahora)
                if h:
                    por_causa[i["causa"]] = por_causa.get(i["causa"], timedelta(0)) + h
                    causas.append({"id": i["id"], "causa": i["causa"]})
            resto = sum((y - x for x, y in tramos), timedelta(0))
            if causas and resto and all(y - x < TOLERANCIA for x, y in tramos):
                # La causa cubre el corte salvo unos minutos en los bordes (se
                # anotó "a las 8" y el último dato fue 7:50): es de esa causa.
                principal = causas[0]["causa"]
                por_causa[principal] += resto
                resto = timedelta(0)
            sin_explicar += resto
            lista.append({"desde": _iso(a), "hasta": _iso(z), "sigue": sigue,
                          "horas": round((z - a) / timedelta(hours=1), 1), "causas": causas,
                          "horas_sin_explicar": round(resto / timedelta(hours=1), 1)})
        perdido = sum((z - a for a, z, _ in cortes), timedelta(0))
        periodo = hasta - inicio
        h = lambda t: round(t / timedelta(hours=1), 1)
        for c, t in por_causa.items():
            totales[c] = totales.get(c, timedelta(0)) + t
        if sin_explicar:
            totales["sin_explicar"] = totales.get("sin_explicar", timedelta(0)) + sin_explicar
        salida.append({
            "id": e["id"], "nombre": e["nombre"], "desde": _iso(inicio),
            "horas_periodo": h(periodo), "horas_sin_datos": h(perdido),
            "disponibilidad": round(100 * (1 - perdido / periodo), 1) if periodo else None,
            "cortes": len(cortes), "por_causa": {c: h(t) for c, t in por_causa.items()},
            "horas_sin_explicar": h(sin_explicar),
            "mantenimientos": sum(1 for i in propios if i["causa"] in MANTENIMIENTO and i["estacion_id"] == e["id"]),
            "lista_cortes": lista[::-1][:200],
        })
    return {"desde": _iso(desde), "hasta": _iso(hasta), "umbral_min": int(umbral / timedelta(minutes=1)),
            "estaciones": salida,
            "por_causa": {c: round(t / timedelta(hours=1), 1) for c, t in sorted(totales.items(), key=lambda x: -x[1])}}


@app.exception_handler(Exception)
def _error(_request, exc):
    return JSONResponse({"error": f"{type(exc).__name__}: {exc}"}, status_code=500)


# La página y sus archivos. Va al final para que /api/... tenga prioridad.
app.mount("/cartas-img", StaticFiles(directory=Path(ARCHIVO_DIR) / "cartas", check_dir=False), name="cartas")
app.mount("/", StaticFiles(directory=ESTATICOS, html=True), name="web")
