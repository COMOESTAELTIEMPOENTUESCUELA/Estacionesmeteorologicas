"""
🏫 Administración de la página de las escuelas («¿Cómo está el tiempo en tu
escuela?»), para el proyecto de extensión. La pantalla es /escuelas
(static/escuelas.html), aparte de la plataforma del grupo de pronóstico; la
página pública lee lo publicado.

Son dos proyectos con una sola lista de cuentas (ver pagina.sql): quien tiene
el permiso «escuelas» usa /escuelas; quien además está en el grupo usa también
la plataforma. Una cuenta solo de las escuelas no ve nada del grupo.

  Cuentas (admin)    GET  /api/yo/escuelas/permisos   POST /api/yo/escuelas/permisos/{id}
                     POST /api/yo/escuelas/cuentas  (una cuenta nueva, solo de las escuelas)
  Noticias           GET/POST /api/yo/escuelas/noticias   PUT/DELETE /api/yo/escuelas/noticias/{id}
  Galería            GET/POST /api/yo/escuelas/galeria    PUT/DELETE /api/yo/escuelas/galeria/{id}
  Datos de las EMAs  GET  /api/yo/escuelas/emas         GET /api/yo/escuelas/emas/{id}.csv?desde&hasta
  Público            GET  /api/pagina/noticias  /api/pagina/galeria  /api/pagina/imagenes/{archivo}

Los reportes de la comunidad (aprobar, dudoso, rechazar) están en comunidad.py.
Los datos de las EMAs se venden: la descarga es solo para quien tiene permiso.
"""
import csv
import io
import json
import re
import secrets
from datetime import date, datetime, time, timedelta
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from ..ingesta.base import HORA_ARG
from . import comunidad as com
from . import cuentas as c

router = APIRouter()
MAX_CUERPO = 4_500_000
VARIABLES_EMA = ["temp", "hum", "td", "pres_est", "pnm", "precip", "viento_vel", "racha", "viento_dir", "rad_solar"]
YOUTUBE = re.compile(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|embed/|shorts/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})")


# ---------------------------------------------------------------------------
# Permisos
# ---------------------------------------------------------------------------
def editor(request, cambia=False):
    """El usuario, si puede editar la página (si no, 401/403)."""
    u = c.requiere_usuario(request)
    if not com.puede_escuelas(u):
        raise HTTPException(403, "Hace falta el permiso para editar la página de las escuelas")
    return u


@router.get("/api/yo/escuelas/yo")
def mi_permiso(request: Request):
    u = c.usuario_actual(request)
    return {"puede": bool(u) and com.puede_escuelas(u), "admin": bool(u) and u["rol"] == "admin",
            "grupo": bool(u) and u.get("grupo", True), "nombre": u["nombre"] if u else None}


@router.get("/api/yo/escuelas/permisos")
def listar_permisos(request: Request):
    u = c.requiere_usuario(request)
    if u["rol"] != "admin":
        raise HTTPException(403, "Solo administradores")
    return c._leer("SELECT id, nombre, email, rol, grupo, escuelas FROM usuario WHERE activo AND email NOT LIKE '%%@local' "
                   "ORDER BY escuelas DESC, nombre")


@router.post("/api/yo/escuelas/cuentas")
def crear_cuenta(request: Request, cuerpo: dict):
    """Una cuenta para alguien del proyecto de las escuelas que no está en el
    grupo: entra con Google (ese mail) y solo puede usar /escuelas. Si el mail
    ya tiene cuenta, se le da el permiso y no se toca lo demás."""
    u = c.requiere_usuario(request)
    if u["rol"] != "admin":
        raise HTTPException(403, "Solo administradores")
    email = str(cuerpo.get("email") or "").strip().lower()
    nombre = com._texto(cuerpo.get("nombre"), 80)
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 200:
        raise HTTPException(400, "El mail no parece válido")
    if not nombre:
        raise HTTPException(400, "Falta el nombre")
    f = c._escribir("""INSERT INTO usuario (email, nombre, grupo, escuelas) VALUES (%s, %s, false, true)
                       ON CONFLICT (email) DO UPDATE SET escuelas = true, activo = true
                       RETURNING id, nombre, email, rol, grupo, escuelas""", (email, nombre))
    return f[0]


@router.post("/api/yo/escuelas/permisos/{id_}")
def cambiar_permiso(request: Request, id_: int, cuerpo: dict):
    u = c.requiere_usuario(request)
    if u["rol"] != "admin":
        raise HTTPException(403, "Solo administradores")
    filas = c._escribir("UPDATE usuario SET escuelas = %s WHERE id = %s RETURNING id, escuelas",
                        (bool(cuerpo.get("escuelas")), id_))
    if not filas:
        raise HTTPException(404, "No existe ese usuario")
    return filas[0]


# ---------------------------------------------------------------------------
# Imágenes de noticias y galería
# ---------------------------------------------------------------------------
def _carpeta():
    d = com._carpeta() / "pagina"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _guardar_imagen(texto):
    datos = com.preparar_foto(texto)          # achicada y sin EXIF, como las fotos de los reportes
    nombre = f"{secrets.token_hex(12)}.jpg"
    (_carpeta() / nombre).write_bytes(datos)
    return nombre


def _nueva(d):
    """La imagen nueva que vino en el pedido, si vino (base64: un texto largo).
    Si viene el nombre de la que ya estaba (al reenviar lo que se leyó), no es nueva."""
    v = d.get("imagen")
    return v if isinstance(v, str) and len(v) > 200 else None


def _borrar_imagen(nombre):
    if nombre:
        (_carpeta() / Path(nombre).name).unlink(missing_ok=True)


async def _leer_cuerpo(request):
    largo = request.headers.get("content-length")
    if largo and largo.isdigit() and int(largo) > MAX_CUERPO:
        raise HTTPException(413, "Demasiado grande (¿la imagen?)")
    cuerpo = await request.body()
    if len(cuerpo) > MAX_CUERPO:
        raise HTTPException(413, "Demasiado grande (¿la imagen?)")
    try:
        d = json.loads(cuerpo or b"{}")
    except ValueError:
        raise HTTPException(400, "JSON inválido")
    if not isinstance(d, dict):
        raise HTTPException(400, "JSON inválido")
    return d


def _fecha(v):
    if not v:
        return datetime.now(HORA_ARG).date()
    try:
        return date.fromisoformat(str(v))
    except ValueError:
        raise HTTPException(400, "fecha inválida")


def _titulo(d):
    t = com._texto(d.get("titulo"), 160)
    if not t:
        raise HTTPException(400, "falta el título")
    return t


# ---------------------------------------------------------------------------
# Noticias
# ---------------------------------------------------------------------------
CAMPOS_NOTICIA = "id, titulo, cuerpo, imagen, fecha, publicada, autor_id, creada, editada"


def _noticia(f, base="/api/pagina/imagenes/"):
    return {**{k: (v.isoformat() if isinstance(v, (date, datetime)) else v) for k, v in f.items()},
            "imagen_url": base + f["imagen"] if f.get("imagen") else None}


@router.get("/api/yo/escuelas/noticias")
def listar_noticias(request: Request):
    editor(request)
    return [_noticia(f) for f in c._leer(f"SELECT {CAMPOS_NOTICIA} FROM pagina_noticia ORDER BY fecha DESC, id DESC")]


def _datos_noticia(d):
    return {"titulo": _titulo(d), "cuerpo": com._texto(d.get("cuerpo"), 20000) or "",
            "fecha": _fecha(d.get("fecha")), "publicada": bool(d.get("publicada"))}


@router.post("/api/yo/escuelas/noticias")
async def crear_noticia(request: Request):
    u = editor(request)
    d = await _leer_cuerpo(request)
    datos = _datos_noticia(d)
    imagen = await run_in_threadpool(_guardar_imagen, _nueva(d)) if _nueva(d) else None
    f = c._escribir(f"""INSERT INTO pagina_noticia (titulo, cuerpo, fecha, publicada, imagen, autor_id)
                       VALUES (%(titulo)s, %(cuerpo)s, %(fecha)s, %(publicada)s, %(imagen)s, %(autor)s)
                       RETURNING {CAMPOS_NOTICIA}""", {**datos, "imagen": imagen, "autor": u["id"]})
    return _noticia(f[0])


@router.put("/api/yo/escuelas/noticias/{id_}")
async def editar_noticia(request: Request, id_: int):
    editor(request)
    d = await _leer_cuerpo(request)
    datos = _datos_noticia(d)
    antes = c._leer("SELECT imagen FROM pagina_noticia WHERE id = %s", (id_,))
    if not antes:
        raise HTTPException(404, "No existe esa noticia")
    imagen = antes[0]["imagen"]
    if _nueva(d) or d.get("quitar_imagen"):
        nueva = await run_in_threadpool(_guardar_imagen, _nueva(d)) if _nueva(d) else None
        _borrar_imagen(imagen)
        imagen = nueva
    f = c._escribir(f"""UPDATE pagina_noticia SET titulo = %(titulo)s, cuerpo = %(cuerpo)s, fecha = %(fecha)s,
                           publicada = %(publicada)s, imagen = %(imagen)s, editada = now()
                       WHERE id = %(id)s RETURNING {CAMPOS_NOTICIA}""", {**datos, "imagen": imagen, "id": id_})
    return _noticia(f[0])


@router.delete("/api/yo/escuelas/noticias/{id_}")
def borrar_noticia(request: Request, id_: int):
    editor(request)
    f = c._escribir("DELETE FROM pagina_noticia WHERE id = %s RETURNING imagen", (id_,))
    if not f:
        raise HTTPException(404, "No existe esa noticia")
    _borrar_imagen(f[0]["imagen"])
    return {"ok": True}


# ---------------------------------------------------------------------------
# Galería (imágenes que se suben, o videos de YouTube)
# ---------------------------------------------------------------------------
CAMPOS_GALERIA = "id, tipo, titulo, descripcion, imagen, video_id, escuela_id, fecha, publicada, autor_id, creada, editada"


def _galeria(f):
    esc = com._escuela(f["escuela_id"]) if f.get("escuela_id") else None
    return {**_noticia(f), "escuela_nombre": esc["nombre"] if esc else None,
            "video_url": f"https://www.youtube-nocookie.com/embed/{f['video_id']}" if f.get("video_id") else None,
            "miniatura_url": f"https://i.ytimg.com/vi/{f['video_id']}/hqdefault.jpg" if f.get("video_id") else None}


def _datos_galeria(d):
    tipo = d.get("tipo")
    if tipo not in ("imagen", "video"):
        raise HTTPException(400, "tipo: imagen o video")
    esc = d.get("escuela") or None
    if esc and not com._escuela(esc):
        raise HTTPException(400, "escuela desconocida")
    video = None
    if tipo == "video":
        m = YOUTUBE.search(str(d.get("video_url") or ""))
        if not m:
            raise HTTPException(400, "Pegá el enlace del video de YouTube (por ejemplo https://youtu.be/...)")
        video = m.group(1)
    return {"tipo": tipo, "titulo": _titulo(d), "descripcion": com._texto(d.get("descripcion"), 4000) or "",
            "escuela_id": esc, "fecha": _fecha(d.get("fecha")), "publicada": bool(d.get("publicada")),
            "video_id": video}


@router.get("/api/yo/escuelas/galeria")
def listar_galeria(request: Request):
    editor(request)
    return [_galeria(f) for f in c._leer(f"SELECT {CAMPOS_GALERIA} FROM pagina_galeria ORDER BY fecha DESC, id DESC")]


@router.post("/api/yo/escuelas/galeria")
async def crear_galeria(request: Request):
    u = editor(request)
    d = await _leer_cuerpo(request)
    datos = _datos_galeria(d)
    imagen = None
    if datos["tipo"] == "imagen":
        if not _nueva(d):
            raise HTTPException(400, "falta la imagen")
        imagen = await run_in_threadpool(_guardar_imagen, _nueva(d))
    f = c._escribir(f"""INSERT INTO pagina_galeria (tipo, titulo, descripcion, imagen, video_id, escuela_id, fecha,
                           publicada, autor_id)
                       VALUES (%(tipo)s, %(titulo)s, %(descripcion)s, %(imagen)s, %(video_id)s, %(escuela_id)s,
                           %(fecha)s, %(publicada)s, %(autor)s)
                       RETURNING {CAMPOS_GALERIA}""", {**datos, "imagen": imagen, "autor": u["id"]})
    return _galeria(f[0])


@router.put("/api/yo/escuelas/galeria/{id_}")
async def editar_galeria(request: Request, id_: int):
    editor(request)
    d = await _leer_cuerpo(request)
    antes = c._leer("SELECT tipo, imagen FROM pagina_galeria WHERE id = %s", (id_,))
    if not antes:
        raise HTTPException(404, "No existe ese elemento")
    datos = _datos_galeria({**d, "tipo": antes[0]["tipo"]})      # el tipo no cambia
    imagen = antes[0]["imagen"]
    if datos["tipo"] == "imagen" and _nueva(d):
        nueva = await run_in_threadpool(_guardar_imagen, _nueva(d))
        _borrar_imagen(imagen)
        imagen = nueva
    f = c._escribir(f"""UPDATE pagina_galeria SET titulo = %(titulo)s, descripcion = %(descripcion)s,
                           video_id = %(video_id)s, escuela_id = %(escuela_id)s, fecha = %(fecha)s,
                           publicada = %(publicada)s, imagen = %(imagen)s, editada = now()
                       WHERE id = %(id)s RETURNING {CAMPOS_GALERIA}""", {**datos, "imagen": imagen, "id": id_})
    return _galeria(f[0])


@router.delete("/api/yo/escuelas/galeria/{id_}")
def borrar_galeria(request: Request, id_: int):
    editor(request)
    f = c._escribir("DELETE FROM pagina_galeria WHERE id = %s RETURNING imagen", (id_,))
    if not f:
        raise HTTPException(404, "No existe ese elemento")
    _borrar_imagen(f[0]["imagen"])
    return {"ok": True}


# ---------------------------------------------------------------------------
# Público: lo publicado (lo lee la página de las escuelas)
# ---------------------------------------------------------------------------
@router.get("/api/pagina/noticias")
def noticias_publicas(n: int = 20):
    filas = c._leer("""SELECT id, titulo, cuerpo, imagen, fecha FROM pagina_noticia WHERE publicada
                       ORDER BY fecha DESC, id DESC LIMIT %s""", (max(1, min(n, 100)),))
    return JSONResponse([_noticia(f) for f in filas], headers={"Cache-Control": "public, max-age=120"})


@router.get("/api/pagina/galeria")
def galeria_publica(n: int = 60):
    filas = c._leer("""SELECT id, tipo, titulo, descripcion, imagen, video_id, escuela_id, fecha FROM pagina_galeria
                       WHERE publicada ORDER BY fecha DESC, id DESC LIMIT %s""", (max(1, min(n, 300)),))
    return JSONResponse([_galeria(f) for f in filas], headers={"Cache-Control": "public, max-age=120"})


@router.get("/api/pagina/imagenes/{archivo}")
def imagen_publica(request: Request, archivo: str):
    """Solo las imágenes de algo publicado (o de cualquiera, para quien edita)."""
    nombre = Path(archivo).name
    publicada = c._leer("""SELECT 1 FROM pagina_noticia WHERE imagen = %s AND publicada
                           UNION ALL SELECT 1 FROM pagina_galeria WHERE imagen = %s AND publicada""", (nombre, nombre))
    if not publicada:
        u = c.usuario_actual(request)
        if not (u and com.puede_escuelas(u)):
            raise HTTPException(404, "No existe")
    ruta = _carpeta() / nombre
    if not ruta.is_file():
        raise HTTPException(404, "No existe")
    return Response(ruta.read_bytes(), media_type="image/jpeg",
                    headers={"Cache-Control": "public, max-age=86400" if publicada else "private, no-store"})


# ---------------------------------------------------------------------------
# Datos de las EMAs (solo con permiso: se venden)
# ---------------------------------------------------------------------------
@router.get("/api/yo/escuelas/emas")
def listar_emas(request: Request):
    editor(request)
    return c._leer("""SELECT e.id, e.nombre, e.localidad, e.activa,
                             (SELECT max(ts) FROM observacion o WHERE o.estacion_id = e.id) AS ultimo
                      FROM estacion e WHERE e.tipo = 'ema' ORDER BY e.activa DESC, e.nombre""")


@router.get("/api/yo/escuelas/emas/{id_}.csv")
def descargar_ema(request: Request, id_: str, desde: date, hasta: date):
    editor(request)
    if hasta < desde or (hasta - desde).days > 366:
        raise HTTPException(400, "Elegí un período de hasta un año")
    est = c._leer("SELECT nombre FROM estacion WHERE id = %s AND tipo = 'ema'", (id_,))
    if not est:
        raise HTTPException(404, "No existe esa EMA")
    ini = datetime.combine(desde, time.min, HORA_ARG)
    fin = datetime.combine(hasta + timedelta(days=1), time.min, HORA_ARG)
    columnas = ",\n".join(f"max(valor) FILTER (WHERE variable = '{v}') AS {v}" for v in VARIABLES_EMA)
    filas = c._leer(f"""SELECT ts, {columnas} FROM observacion
                        WHERE estacion_id = %s AND ts >= %s AND ts < %s AND qc <> 4
                        GROUP BY ts ORDER BY ts""", (id_, ini, fin))
    usadas = [v for v in VARIABLES_EMA if any(f[v] is not None for f in filas)] or VARIABLES_EMA[:2]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["fecha_hora_argentina"] + usadas)
    for f in filas:
        w.writerow([f["ts"].astimezone(HORA_ARG).strftime("%Y-%m-%d %H:%M")] + ["" if f[v] is None else f[v] for v in usadas])
    nombre = f"{id_}_{desde:%Y%m%d}_{hasta:%Y%m%d}.csv"
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",      # \ufeff: Excel lee bien los acentos
                    headers={"Content-Disposition": f'attachment; filename="{nombre}"'})
