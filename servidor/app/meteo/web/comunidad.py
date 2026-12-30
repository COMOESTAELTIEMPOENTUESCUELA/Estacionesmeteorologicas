"""
Reportes de la comunidad que llegan DIRECTO al servidor (etapa 1).

Hasta ahora el formulario de ciencia-ciudadana.html mandaba todo a un Google
Apps Script (planilla + Drive) y el servidor copiaba lo publicado cada 30 min
(ingesta/fuentes/comunidad.py). Con esto el servidor pasa a ser la fuente de
verdad: el reporte entra como «pendiente», un coordinador lo aprueba, y la
página pública ve SOLO lo aprobado y sin datos personales.

Es lo único de la copia pública (modo cartas) que acepta envíos de cualquiera,
así que se cuida en capas:
  - solo desde la página de la escuela (encabezado Origin, ver ORIGENES);
  - tamaño máximo del pedido y de la foto; la foto se vuelve a guardar desde
    cero (sin los datos EXIF: el GPS del celular, la fecha, el modelo...);
  - límite de envíos por IP (se guarda un hash con sal, no la IP);
  - un campo trampa («sitio_web») que una persona no ve y un bot llena;
  - un tope de pendientes por día, para que nadie llene el disco.

Direcciones (ver docs/08-comunidad.md):
  POST /api/comunidad/reporte              enviar (público)
  GET  /api/comunidad/escuelas             lista de escuelas (público)
  GET  /api/comunidad/reportes?dias=7      lo aprobado (público)
  GET  /api/comunidad/fotos/{id}.jpg       la foto, si está aprobado (público)
  GET  /api/yo/comunidad/reportes          todo, para moderar (coordinadores)
  GET  /api/yo/comunidad/fotos/{id}.jpg    la foto de cualquiera (coordinadores)
  POST /api/yo/comunidad/reportes/{id}/estado   aprobar, dudoso, rechazar
"""
import base64
import binascii
import hashlib
import io
import ipaddress
import json
import logging
import os
import secrets
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import yaml
from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from psycopg.types.json import Jsonb
from ..ingesta.base import HORA_ARG

from . import cuentas as c

log = logging.getLogger(__name__)
router = APIRouter()
ESQUEMA = Path(__file__).with_name("comunidad.sql")

# Desde dónde se aceptan envíos (la página pública de las escuelas). Se puede
# cambiar sin tocar el código: COMUNIDAD_ORIGENES="https://a,https://b".
ORIGENES = tuple(o.strip().rstrip("/") for o in os.environ.get(
    "COMUNIDAD_ORIGENES", "https://comoestaeltiempoentuescuela.github.io").split(",") if o.strip())

TIPOS = ("cielo", "lluvia", "rocio", "escarcha", "granizo", "niebla", "otro")
# Las mismas 8 que las tarjetas del formulario (ciencia-ciudadana.html, NUBES):
# bajas, medias, altas y la de desarrollo vertical, con su nombre en latín.
NUBES = ("cumulus", "stratus", "stratocumulus", "nimbostratus", "altocumulus", "altostratus", "cirrus", "cumulonimbus")
SOL = ("si", "parcial", "no")      # ¿se ve el sol? Sí / A medias / No
EXTRAS = ("lluvia", "truenos", "niebla", "viento")
INSTRUMENTOS = ("pluviometro_convencional", "pluviometro_casero", "estacion_automatica", "estimacion", "sin_dato")
PERIODOS = ("24h_9hs", "desde_ultima_lectura", "evento", "sin_dato")
ESTADOS = ("pendiente", "aprobado", "dudoso", "rechazado")

MAX_CUERPO = 4_500_000         # bytes del pedido entero (la foto va en base64: +33 %)
MAX_FOTO = 3_200_000           # bytes de la foto ya decodificada
FOTO_LADO = 1600               # se achica a este lado mayor
LIMITES = ((timedelta(minutes=10), 5), (timedelta(days=1), 20))   # envíos por IP
TOPE_DIA = 300                 # pendientes nuevos por día, entre todos
# Un "otro lugar" tiene que caer cerca de la región (y se redondea a ~1 km).
CAJA = (-40.0, -31.0, -64.0, -55.0)    # lat mín, lat máx, lon mín, lon máx


# ---------------------------------------------------------------------------
# Escuelas (config/estaciones.yaml, sección comunidad.escuelas)
# ---------------------------------------------------------------------------
_cache = {"mtime": None, "escuelas": []}


def escuelas():
    ruta = Path(os.environ.get("ESTACIONES_CONFIG", "/config/estaciones.yaml"))
    try:
        mtime = ruta.stat().st_mtime
    except OSError:
        return _cache["escuelas"]
    if mtime != _cache["mtime"]:
        cfg = yaml.safe_load(ruta.read_text(encoding="utf-8")) or {}
        _cache["escuelas"] = (cfg.get("comunidad") or {}).get("escuelas") or []
        _cache["mtime"] = mtime
    return _cache["escuelas"]


def _escuela(id_):
    return next((e for e in escuelas() if e["id"] == id_), None)


# ---------------------------------------------------------------------------
# Carpeta privada (fotos y la sal de las IP)
# ---------------------------------------------------------------------------
def _carpeta():
    d = Path(os.environ.get("ARCHIVO_DIR", "/archivo")) / "privado" / "comunidad"
    (d / "fotos").mkdir(parents=True, exist_ok=True)
    return d


def _sal():
    archivo = _carpeta() / "sal.txt"
    if not archivo.exists():
        archivo.write_text(secrets.token_hex(16), encoding="utf-8")
    return archivo.read_text(encoding="utf-8").strip()


def _ip(request: Request):
    """La IP de quien envía. Detrás de Tailscale Funnel (y de Docker) el pedido
    llega desde una dirección privada: ahí, y solo ahí, se cree en
    X-Forwarded-For (si no, cualquiera podría inventarse una IP)."""
    directa = request.client.host if request.client else ""
    try:
        privada = ipaddress.ip_address(directa).is_private or ipaddress.ip_address(directa).is_loopback
    except ValueError:
        privada = directa in ("testclient", "")
    if privada:
        reenviada = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if reenviada:
            return reenviada
    return directa


def _ip_huella(request):
    return hashlib.sha256(f"{_sal()}|{_ip(request)}".encode()).hexdigest()[:32]


# ---------------------------------------------------------------------------
# CORS: que la página de las escuelas (otro dominio) pueda leer las respuestas
# ---------------------------------------------------------------------------
def _origen_ok(origen):
    return bool(origen) and origen.rstrip("/") in ORIGENES


async def cors(request: Request, siguiente):
    """Se registra en app.py como el middleware de más afuera, para contestar
    la «consulta previa» (OPTIONS) del navegador antes que nada."""
    ruta = request.url.path
    if not ruta.startswith(("/api/comunidad/", "/api/pagina/")):
        return await siguiente(request)
    origen = request.headers.get("origin", "")
    cab = {}
    if _origen_ok(origen):
        cab = {"Access-Control-Allow-Origin": origen.rstrip("/"), "Vary": "Origin",
               "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
               "Access-Control-Allow-Headers": "Content-Type", "Access-Control-Max-Age": "86400"}
    if request.method == "OPTIONS":
        return Response(status_code=204 if cab else 403, headers=cab)
    r = await siguiente(request)
    r.headers.update(cab)
    return r


# ---------------------------------------------------------------------------
# Validación
# ---------------------------------------------------------------------------
def _texto(v, largo):
    v = (str(v) if v is not None else "").strip()
    return v[:largo] or None


def _numero(v, minimo, maximo, nombre):
    if v in (None, ""):
        return None
    try:
        x = float(str(v).replace(",", "."))
    except ValueError:
        raise HTTPException(400, f"{nombre}: tiene que ser un número")
    if not (minimo <= x <= maximo):
        raise HTTPException(400, f"{nombre}: fuera de rango")
    return x


def _cielo(v):
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            raise HTTPException(400, "cielo: JSON inválido")
    if not isinstance(v, dict):
        raise HTTPException(400, "falta cómo estaba el cielo")
    nubes = v.get("nubes") or []
    extras = v.get("extras") or []
    if not isinstance(nubes, list) or any(n not in NUBES for n in nubes):
        raise HTTPException(400, "cielo: tipo de nube desconocido")
    if not isinstance(extras, list) or any(x not in EXTRAS for x in extras):
        raise HTTPException(400, "cielo: extra desconocido")
    octas = v.get("octas")
    if not isinstance(octas, int) or isinstance(octas, bool) or not 0 <= octas <= 8:
        raise HTTPException(400, "cielo: las octas van de 0 a 8")
    if octas > 0 and not nubes:
        raise HTTPException(400, "cielo: si hay nubes, elegí cuáles")
    sol = v.get("sol")
    if sol is not None and sol not in SOL:
        raise HTTPException(400, "cielo: «sol» desconocido")
    return {"nubes": sorted(set(nubes), key=NUBES.index), "octas": octas, "sol": sol,
            "extras": sorted(set(extras), key=EXTRAS.index)}


def validar(d):
    """El JSON del formulario -> la fila a guardar (sin foto ni IP)."""
    if not isinstance(d, dict):
        raise HTTPException(400, "JSON inválido")
    tipo = d.get("tipo")
    if tipo not in TIPOS:
        raise HTTPException(400, "tipo de reporte desconocido")
    id_esc = d.get("escuela")
    esc = _escuela(id_esc)
    if esc:
        lat, lon, nombre, estacion = esc["lat"], esc["lon"], esc["nombre"], esc.get("estacion")
    elif id_esc == "otro":
        lat = _numero(d.get("lat"), CAJA[0], CAJA[1], "lat")
        lon = _numero(d.get("lon"), CAJA[2], CAJA[3], "lon")
        if lat is None or lon is None:
            raise HTTPException(400, "para «otro lugar» marcá el punto en el mapa")
        lat, lon = round(lat, 2), round(lon, 2)       # ~1 km: no la casa exacta
        nombre, estacion, id_esc = _texto(d.get("lugar"), 80) or "Otro lugar", None, None
    else:
        raise HTTPException(400, "escuela desconocida")
    instrumento = d.get("instrumento") or "sin_dato"
    periodo = d.get("periodo") or "sin_dato"
    if instrumento not in INSTRUMENTOS or periodo not in PERIODOS:
        raise HTTPException(400, "instrumento o período desconocido")
    lluvia = _numero(d.get("lluvia_mm"), 0, 500, "lluvia_mm")
    if tipo == "lluvia" and lluvia is None:
        raise HTTPException(400, "faltan los milímetros de lluvia")
    return {
        "tipo": tipo, "escuela_id": id_esc, "escuela": nombre, "estacion": estacion,
        "lat": lat, "lon": lon,
        "grado": _texto(d.get("grado"), 40),
        "reportero": _texto(d.get("reportero"), 60),       # privado: solo lo ven los coordinadores
        "resumen": _texto(d.get("resumen"), 1000),
        "lluvia_mm": lluvia if tipo == "lluvia" else None,
        "instrumento": instrumento if tipo == "lluvia" else "sin_dato",
        "periodo": periodo if tipo == "lluvia" else "sin_dato",
        "cielo": _cielo(d.get("cielo")) if tipo == "cielo" else None,
    }


def preparar_foto(texto):
    """base64 (con o sin «data:image/...;base64,») -> JPEG limpio y achicado."""
    from PIL import Image, ImageOps
    if "," in texto[:100]:
        texto = texto.split(",", 1)[1]
    try:
        crudo = base64.b64decode(texto, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "foto: no se pudo leer")
    if len(crudo) > MAX_FOTO:
        raise HTTPException(413, "foto: demasiado grande (achicala antes de mandarla)")
    Image.MAX_IMAGE_PIXELS = 40_000_000            # una "bomba" de píxeles no se abre
    try:
        img = Image.open(io.BytesIO(crudo))
        if img.format not in ("JPEG", "PNG", "WEBP"):
            raise HTTPException(400, "foto: tiene que ser JPG, PNG o WebP")
        img = ImageOps.exif_transpose(img)        # la deja derecha antes de borrar el EXIF
        img = img.convert("RGB")
        img.thumbnail((FOTO_LADO, FOTO_LADO))
        salida = io.BytesIO()
        img.save(salida, "JPEG", quality=85, optimize=True)   # sin exif=: no se copia nada
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "foto: no es una imagen válida")
    return salida.getvalue()


# ---------------------------------------------------------------------------
# Enviar (público)
# ---------------------------------------------------------------------------
def _guardar(fila, foto, ip_huella):
    ahora = datetime.now(timezone.utc)
    n = c._leer("""SELECT
          count(*) FILTER (WHERE ip_huella = %s AND ingestado > %s) AS corto,
          count(*) FILTER (WHERE ip_huella = %s AND ingestado > %s) AS largo,
          count(*) FILTER (WHERE origen = 'web' AND ingestado > %s) AS dia
        FROM reporte_comunidad WHERE ingestado > %s""",
                (ip_huella, ahora - LIMITES[0][0], ip_huella, ahora - LIMITES[1][0],
                 ahora - timedelta(days=1), ahora - timedelta(days=1)))[0]
    if n["corto"] >= LIMITES[0][1] or n["largo"] >= LIMITES[1][1]:
        raise HTTPException(429, "Llegaron muchos reportes seguidos desde acá. Probá de nuevo más tarde.")
    if n["dia"] >= TOPE_DIA:
        log.warning("comunidad: se llegó al tope de %d reportes nuevos por día", TOPE_DIA)
        raise HTTPException(429, "Hoy llegaron muchísimos reportes. Probá de nuevo mañana.")
    nombre_foto = None
    if foto:
        nombre_foto = f"{secrets.token_hex(12)}.jpg"
        (_carpeta() / "fotos" / nombre_foto).write_bytes(foto)
    try:
        filas = c._escribir("""
            INSERT INTO reporte_comunidad (ts, tipo, escuela, escuela_id, reportero, grado, lluvia_mm,
                instrumento, periodo, estacion_id, resumen, lat, lon, cielo, foto, ip_huella,
                estado, origen, qc, huella)
            VALUES (now(), %(tipo)s, %(escuela)s, %(escuela_id)s, %(reportero)s, %(grado)s, %(lluvia_mm)s,
                %(instrumento)s, %(periodo)s, (SELECT id FROM estacion WHERE id = %(estacion)s),
                %(resumen)s, %(lat)s, %(lon)s, %(cielo)s, %(foto)s, %(ip)s,
                'pendiente', 'web', 4, %(huella)s)
            RETURNING id""", {**fila, "cielo": Jsonb(fila["cielo"]) if fila["cielo"] else None,
                              "foto": nombre_foto, "ip": ip_huella, "huella": "web-" + secrets.token_hex(12)})
    except Exception:
        if nombre_foto:
            (_carpeta() / "fotos" / nombre_foto).unlink(missing_ok=True)
        raise
    return filas[0]["id"]


@router.post("/api/comunidad/reporte")
async def enviar(request: Request):
    if not _origen_ok(request.headers.get("origin", "")):
        raise HTTPException(403, "Los reportes se mandan desde la página de las escuelas.")
    largo = request.headers.get("content-length")
    if largo and largo.isdigit() and int(largo) > MAX_CUERPO:
        raise HTTPException(413, "El reporte es demasiado grande (¿la foto?).")
    cuerpo = await request.body()
    if len(cuerpo) > MAX_CUERPO:
        raise HTTPException(413, "El reporte es demasiado grande (¿la foto?).")
    try:
        d = json.loads(cuerpo)
    except ValueError:
        raise HTTPException(400, "JSON inválido")
    if isinstance(d, dict) and d.get("sitio_web"):
        # Trampa: una persona no ve este campo; un bot lo llena. Se le dice
        # que salió bien (así no prueba otra cosa) y no se guarda nada.
        log.info("comunidad: envío descartado por el campo trampa")
        return {"ok": True, "id": 0}
    fila = validar(d)
    foto = await run_in_threadpool(preparar_foto, d["foto"]) if d.get("foto") else None
    id_ = await run_in_threadpool(_guardar, fila, foto, _ip_huella(request))
    log.info("comunidad: reporte %d (%s, %s) pendiente de revisión", id_, fila["tipo"], fila["escuela"])
    return {"ok": True, "id": id_}


# ---------------------------------------------------------------------------
# Leer (público): solo lo aprobado y sin datos personales
# ---------------------------------------------------------------------------
@router.get("/api/comunidad/escuelas")
def listar_escuelas():
    # planilla: el valor que usa hoy el <select> del formulario ("EP 23 Bavio"...),
    # para que la página pueda pasar de ese valor al id sin cambiar el <select>.
    return [{"id": e["id"], "nombre": e["nombre"], "planilla": e.get("planilla"), "lat": e["lat"], "lon": e["lon"]}
            for e in escuelas()]


def _publico(f):
    esc = _escuela(f["escuela_id"]) if f["escuela_id"] else None
    if esc:
        lat, lon = esc["lat"], esc["lon"]
    else:   # lo viejo de la planilla: el punto que marcaron, redondeado a ~1 km
        lat = round(f["lat"], 2) if f["lat"] is not None else None
        lon = round(f["lon"], 2) if f["lon"] is not None else None
    foto = (f"/api/comunidad/fotos/{f['id']}.jpg" if f["foto"]
            else f["imagen_url"] if f["imagen_url"] else None)
    return {"id": f["id"], "ts": f["ts"].astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
            "tipo": f["tipo"], "escuela": f["escuela_id"], "escuela_nombre": esc["nombre"] if esc else f["escuela"],
            "lat": lat, "lon": lon, "cielo": f["cielo"], "lluvia_mm": f["lluvia_mm"],
            "instrumento": f["instrumento"], "periodo": f["periodo"], "resumen": f["resumen"],
            "foto_url": foto, "satelite": _satelite(f.get("satelite"))}


def _satelite(r):
    """Lo que se muestra de la comparación con el satélite (sin los detalles internos)."""
    if not r:
        return None
    return {k: r.get(k) for k in ("sat_octas", "altura_km", "nivel", "fase", "cobertura", "nivel_coincide", "mensaje")}


@router.get("/api/comunidad/reportes")
def listar_aprobados(dias: int = 7, desde: date | None = None, hasta: date | None = None,
                     tipo: str = "", escuela: str = ""):
    """Lo aprobado. Período: los últimos `dias`, o de `desde` a `hasta` (días
    argentinos, para mirar un evento pasado). `tipo` y `escuela`: uno o varios,
    separados por coma (ej. tipo=niebla,rocio)."""
    if desde or hasta:
        hasta = hasta or datetime.now(HORA_ARG).date()
        desde = desde or hasta
        if hasta < desde or (hasta - desde).days > 400:
            raise HTTPException(400, "Período inválido (hasta 400 días)")
        t0 = datetime.combine(desde, time(0), HORA_ARG)
        t1 = datetime.combine(hasta + timedelta(days=1), time(0), HORA_ARG)
    else:
        t1 = datetime.now(timezone.utc) + timedelta(minutes=5)
        t0 = t1 - timedelta(days=max(1, min(dias, 400)))
    tipos = [x for x in tipo.split(",") if x in TIPOS]
    escuelas_ = [x for x in escuela.split(",") if x][:50]
    filas = c._leer("""
        SELECT r.id, ts, tipo, escuela, escuela_id, lat, lon, cielo, lluvia_mm, instrumento, periodo,
               resumen, foto, imagen_url, s.resultado AS satelite
        FROM reporte_comunidad r LEFT JOIN reporte_satelite s ON s.reporte_id = r.id
        WHERE estado = 'aprobado' AND ts >= %s AND ts < %s
          AND (%s::text[] = '{}' OR tipo = ANY(%s::text[]))
          AND (%s::text[] = '{}' OR escuela_id = ANY(%s::text[]))
        ORDER BY ts DESC LIMIT 2000""", (t0, t1, tipos, tipos, escuelas_, escuelas_))
    return JSONResponse([_publico(f) for f in filas], headers={"Cache-Control": "public, max-age=60"})


def _foto(id_, solo_aprobado):
    filas = c._leer("SELECT foto, estado FROM reporte_comunidad WHERE id = %s", (id_,))
    if not filas or not filas[0]["foto"] or (solo_aprobado and filas[0]["estado"] != "aprobado"):
        raise HTTPException(404, "No hay foto")
    archivo = _carpeta() / "fotos" / Path(filas[0]["foto"]).name
    if not archivo.is_file():
        raise HTTPException(404, "No hay foto")
    return archivo.read_bytes()


@router.get("/api/comunidad/fotos/{id_}.jpg")
def foto_publica(id_: int):
    return Response(_foto(id_, True), media_type="image/jpeg",
                    headers={"Cache-Control": "public, max-age=86400"})


# ---------------------------------------------------------------------------
# Moderar (coordinadores; la pantalla viene en la etapa 2)
# ---------------------------------------------------------------------------
def puede_escuelas(u):
    """Administra la página de las escuelas: un administrador, o quien tenga
    el permiso «escuelas» (aparte del rol del grupo de pronóstico)."""
    return u.get("rol") == "admin" or u.get("rol_real") == "admin" or bool(u.get("escuelas"))


def _coordinador(request):
    u = c.requiere_usuario(request)
    if not puede_escuelas(u):
        raise HTTPException(403, "Hace falta el permiso para editar la página de las escuelas")
    return u


@router.get("/api/yo/comunidad/reportes")
def listar_para_moderar(request: Request, estado: str = "pendiente", dias: int = 30):
    _coordinador(request)
    if estado not in (*ESTADOS, "todos"):
        raise HTTPException(400, "estado desconocido")
    filas = c._leer(f"""
        SELECT id, ts, tipo, escuela, escuela_id, reportero, grado, lat, lon, cielo, lluvia_mm,
               instrumento, periodo, estacion_id, resumen, foto IS NOT NULL AS tiene_foto, imagen_url,
               estado, origen, revisado_por, revisado_el, nota_revision, s.resultado AS satelite
        FROM reporte_comunidad r LEFT JOIN reporte_satelite s ON s.reporte_id = r.id
        WHERE ts > now() - make_interval(days => %s) {"" if estado == "todos" else "AND estado = %s"}
        ORDER BY ts DESC LIMIT 1000""", (max(1, min(dias, 400)),) + (() if estado == "todos" else (estado,)))
    return [{**{k: (v.isoformat() if isinstance(v, datetime) else _satelite(v) if k == "satelite" else v) for k, v in f.items()},
             "foto_url": f"/api/yo/comunidad/fotos/{f['id']}.jpg" if f["tiene_foto"] else f["imagen_url"]}
            for f in filas]


@router.get("/api/yo/comunidad/fotos/{id_}.jpg")
def foto_para_moderar(request: Request, id_: int):
    _coordinador(request)
    return Response(_foto(id_, False), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@router.post("/api/yo/comunidad/reportes/{id_}/estado")
def cambiar_estado(request: Request, id_: int, cuerpo: dict):
    u = _coordinador(request)
    estado = cuerpo.get("estado")
    if estado not in ESTADOS:
        raise HTTPException(400, "estado desconocido")
    # qc: lo que no está aprobado queda afuera de las sumas de lluvia (qc 4).
    filas = c._escribir("""
        UPDATE reporte_comunidad SET estado = %s, qc = CASE WHEN %s = 'aprobado' THEN 0 ELSE 4 END,
               revisado_por = %s, revisado_el = now(), nota_revision = %s
        WHERE id = %s RETURNING id, estado""",
                        (estado, estado, u["id"], _texto(cuerpo.get("nota"), 300), id_))
    if not filas:
        raise HTTPException(404, "No existe ese reporte")
    return filas[0]


@router.get("/api/comunidad/satelite/resumen")
def resumen_satelite(dias: int = 365):
    """Cuántas veces coincidieron los chicos y el satélite, en total y por tipo
    de nube (lo aprobado). Para la página y para un trabajo: público."""
    filas = c._leer("""
        SELECT r.cielo, s.resultado FROM reporte_comunidad r JOIN reporte_satelite s ON s.reporte_id = r.id
        WHERE r.estado = 'aprobado' AND s.resultado IS NOT NULL AND r.ts > now() - make_interval(days => %s)""",
                    (max(1, min(dias, 3650)),))
    def contar(lista):
        out = {"total": len(lista), "coincide": 0, "mas_suelo": 0, "mas_satelite": 0}
        for x in lista:
            if x.get("cobertura") in out:
                out[x["cobertura"]] += 1
        return out
    por_nube = {}
    for f in filas:
        for n in (f["cielo"] or {}).get("nubes") or []:
            if n in NUBES:
                por_nube.setdefault(n, []).append(f["resultado"])
    return JSONResponse({"todos": contar([f["resultado"] for f in filas]),
                         "por_nube": {n: contar(v) for n, v in por_nube.items()}},
                        headers={"Cache-Control": "public, max-age=600"})
