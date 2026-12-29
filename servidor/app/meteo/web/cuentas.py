"""
Cuentas de los pronosticadores: ingreso con Google, perfil, "Mis pronósticos"
y la libreta de notas (con el tablero de la reunión sinóptica).

La página pública de Cartas sigue igual para todos; quien INGRESA ve además
su perfil y puede anotar. Ver docs/07-cuentas.md.

Seguridad, paso por paso:
- Dos formas de entrar: con Google (dice QUIÉN es, con su mail verificado)
  o con mail y contraseña. En las dos, la tabla `usuario` dice si puede
  entrar: solo los mails cargados por un administrador (lista de permitidos).
- Contraseñas: se guarda solo su huella scrypt (con sal propia; calcularla
  cuesta a propósito ~50 ms y 16 MB, así probar millones es carísimo). La
  primera la genera un administrador al azar y es temporal: la página pide
  cambiarla. Después de 5 intentos fallidos con un mail (o 20 desde una
  dirección) en 15 minutos, se frena el ingreso con contraseña un rato.
- El ingreso usa el flujo "código de autorización" de OAuth con `state` (que
  la respuesta venga del pedido que hicimos nosotros) y PKCE (que el código,
  si alguien lo intercepta, no sirva sin el secreto que quedó acá). El
  canje del código y la consulta del mail se hacen servidor a servidor con
  Google, por HTTPS.
- La sesión es un token aleatorio en una cookie HttpOnly (el JavaScript de la
  página no la puede leer), Secure (solo por HTTPS) y SameSite=Lax (otro
  sitio no la puede usar para mandar pedidos en nombre del usuario). En la
  base se guarda solo su huella (sha256). Vence a los 30 días.
- Todo lo que modifica algo (/api/yo con POST, PUT, DELETE) exige además el
  encabezado "X-Pedido": un formulario de otro sitio no lo puede agregar sin
  permiso del navegador (CORS), así que no puede falsificar pedidos.
- Permisos: las notas privadas las ve quien las escribió y los
  administradores (la página lo avisa); las compartidas, todos los que
  ingresaron. Las métricas de cada uno, él y los coordinadores.

Configuración (.env): GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET y URL_PUBLICA
(la dirección https con que se entra, ej. https://xxx.ts.net). Sin eso, el
botón de ingresar no aparece y todo sigue como antes.
"""
import argparse
import base64
import hashlib
import hmac
import logging
import os
import secrets
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

import requests
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from psycopg.types.json import Jsonb

log = logging.getLogger(__name__)
router = APIRouter()

GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
URL_PUBLICA = os.environ.get("URL_PUBLICA", "").rstrip("/")
GOOGLE_AUTORIZAR = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_USUARIO = "https://openidconnect.googleapis.com/v1/userinfo"

COOKIE = "meteo_sesion"
COOKIE_OAUTH = "meteo_oauth"
# "Ver como pronosticador": un administrador o coordinador puede ver la página
# con los permisos de un pronosticador común. Solo BAJA permisos (nunca los
# sube), así que no importa que la cookie la pueda poner el JavaScript.
COOKIE_VER_COMO = "meteo_ver_como"
DURACION = timedelta(days=30)
TIPOS_NOTA = ("vi", "llamo_atencion", "duda", "pregunta")
# Del contexto de una nota solo se guardan estas claves (texto o número corto).
CLAVES_CONTEXTO = ("ts", "producto", "corrida", "plazo", "carta", "vista", "ciudad", "desde", "hasta", "seccion",
                   "para",          # "para": el día pronosticado del que habla la nota (AAAA-MM-DD)
                   "pron",          # "pron": un pronóstico publicado que la nota trae adjunto (desde un mensaje)
                   "lat", "lon",    # dónde se vio (GPS del celular o tocando el mapa): se ve sobre las cartas
                   "visto")         # cuándo se vio (ISO, UTC); si no está, cuenta la hora de la nota          # "para": el día pronosticado del que habla la nota (AAAA-MM-DD)
# La imagen pegada a una nota ("pizarra"): lo que manda la página (data URL
# PNG/JPEG/WebP) se abre con Pillow y se vuelve a codificar en WebP, así se
# guarda siempre una imagen limpia y chica, sin importar lo que llegó.
MAX_IMAGEN_ENTRADA = 4_000_000        # bytes de la data URL
MAX_LADO = 1600                       # px: más grande se achica
SQL = Path(__file__).parent / "cuentas.sql"

_pools = {}


def configurar(pool_lectura, pool_escritura):
    """La app le pasa sus conexiones a la base (las de lectura y escritura)."""
    _pools["l"], _pools["e"] = pool_lectura, pool_escritura


def login_disponible():
    return bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET and URL_PUBLICA)


def _leer(sql, params=()):
    with _pools["l"].connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def _escribir(sql, params=()):
    with _pools["e"].connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        filas = cur.fetchall() if cur.description else []
        conn.commit()
        return filas


def _huella(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _seguro():
    return URL_PUBLICA.startswith("https://")


# ---------------------------------------------------------------------------
# Quién es el que pide
# ---------------------------------------------------------------------------
def usuario_actual(request: Request):
    """El usuario con sesión válida, o None (y se recuerda en el pedido)."""
    ya = getattr(request.state, "usuario", False)
    if ya is not False:
        return ya
    u = None
    token = request.cookies.get(COOKIE)
    if token and _pools:
        filas = _leer("""
            SELECT u.id, u.email, u.nombre, u.rol, u.firmas, u.bio, u.metricas_publicas, u.grupo, u.escuelas,
                   s.ultimo_uso IS NULL OR s.ultimo_uso < now() - interval '10 minutes' AS anotar_uso
            FROM sesion s JOIN usuario u ON u.id = s.usuario_id
            WHERE s.huella = %s AND s.expira > now() AND u.activo""", (_huella(token),))
        u = filas[0] if filas else None
        if u and u.pop("anotar_uso", False):
            try:                      # «se usó»: como mucho una vez cada 10 min por sesión (Administración → Actividad)
                _escribir("UPDATE sesion SET ultimo_uso = now(), ultima_copia = %s WHERE huella = %s",
                          (os.environ.get("WEB_MODO", "completo"), _huella(token)))
            except Exception:
                pass
        if u and u["rol"] in ("coordinador", "admin") and request.cookies.get(COOKIE_VER_COMO) == "pronosticador":
            u = {**u, "rol": "pronosticador", "rol_real": u["rol"]}
    request.state.usuario = u
    return u


def requiere_usuario(request: Request):
    u = usuario_actual(request)
    if not u:
        raise HTTPException(401, "Hay que ingresar")
    if request.method not in ("GET", "HEAD") and request.headers.get("x-pedido") != "libreta":
        raise HTTPException(403, "Pedido no válido")      # protección contra pedidos falsificados (CSRF)
    return u


def es_coordinador(u):
    return u["rol"] in ("coordinador", "admin")


def puede_ver_metricas(u, de):
    """Las métricas de alguien las ve esa persona, los coordinadores y, si
    eligió mostrarlas, todo el grupo."""
    return de.get("id") == u["id"] or es_coordinador(u) or bool(de.get("metricas_publicas"))


# ---------------------------------------------------------------------------
# Ingreso con Google
# ---------------------------------------------------------------------------
def _pagina(titulo, texto, codigo=200):
    return HTMLResponse(f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{titulo}</title><body style="font-family:system-ui,sans-serif;max-width:560px;margin:60px auto;padding:0 16px">
<h1 style="font-size:22px">{titulo}</h1><p>{texto}</p><p><a href="/">Volver a las cartas</a></p></body>""", status_code=codigo)


@router.get("/auth/google")
def ingresar(a: str = ""):
    if not login_disponible():
        return _pagina("Ingreso no configurado", "Falta configurar el ingreso con Google en el servidor.", 503)
    state = secrets.token_urlsafe(24)
    verificador = secrets.token_urlsafe(48)
    desafio = base64.urlsafe_b64encode(hashlib.sha256(verificador.encode()).digest()).rstrip(b"=").decode()
    url = GOOGLE_AUTORIZAR + "?" + urlencode({
        "client_id": GOOGLE_CLIENT_ID, "redirect_uri": URL_PUBLICA + "/auth/google/volver",
        "response_type": "code", "scope": "openid email profile", "state": state,
        "code_challenge": desafio, "code_challenge_method": "S256", "prompt": "select_account"})
    r = RedirectResponse(url, status_code=302)
    # state y verificador quedan en una cookie corta, solo para /auth.
    destino = "escuelas" if a == "escuelas" else ""          # de dónde vino: /escuelas o la plataforma
    r.set_cookie(COOKIE_OAUTH, f"{state}.{verificador}.{destino}", max_age=600, httponly=True, secure=_seguro(),
                 samesite="lax", path="/auth")
    return r


@router.get("/auth/google/volver")
def volver(request: Request, code: str = "", state: str = "", error: str = ""):
    guardado = request.cookies.get(COOKIE_OAUTH, "")
    st, _, resto = guardado.partition(".")
    verificador, _, destino = resto.partition(".")
    if error or not code or not st or not secrets.compare_digest(st, state):
        return _pagina("No se pudo ingresar", "El ingreso se canceló o venció. Probá de nuevo.", 400)
    try:
        t = requests.post(GOOGLE_TOKEN, data={
            "client_id": GOOGLE_CLIENT_ID, "client_secret": GOOGLE_CLIENT_SECRET, "code": code,
            "code_verifier": verificador, "grant_type": "authorization_code",
            "redirect_uri": URL_PUBLICA + "/auth/google/volver"}, timeout=20)
        t.raise_for_status()
        info = requests.get(GOOGLE_USUARIO, headers={"Authorization": f"Bearer {t.json()['access_token']}"}, timeout=20)
        info.raise_for_status()
        info = info.json()
    except Exception as ex:
        log.warning("ingreso con Google: %s", ex)
        return _pagina("No se pudo ingresar", "Google no respondió. Probá de nuevo en un rato.", 502)
    email = (info.get("email") or "").lower()
    if not email or not info.get("email_verified"):
        return _pagina("No se pudo ingresar", "Google no confirmó el mail de esa cuenta.", 403)
    filas = _leer("SELECT id, grupo FROM usuario WHERE email = %s AND activo", (email,))
    if not filas:
        log.info("ingreso rechazado: %s", email)
        return _pagina("Cuenta no habilitada",
                       f"La cuenta <b>{email}</b> no está en la lista del grupo. Pedile a un coordinador que la agregue.", 403)
    token = _abrir_sesion(request, filas[0]["id"])
    log.info("ingresó %s", email)
    # Quien es solo del proyecto de las escuelas, o vino de /escuelas, vuelve ahí.
    r = RedirectResponse("/escuelas" if destino == "escuelas" or not filas[0]["grupo"] else "/#perfil", status_code=302)
    r.set_cookie(COOKIE, token, max_age=int(DURACION.total_seconds()), httponly=True, secure=_seguro(), samesite="lax")
    r.delete_cookie(COOKIE_OAUTH, path="/auth")
    return r


# ---------------------------------------------------------------------------
# Ingreso con mail y contraseña
# ---------------------------------------------------------------------------
SCRYPT = (2 ** 14, 8, 1)              # n, r, p: ~16 MB de memoria por intento
MIN_CLAVE = 10
MAX_FALLOS_MAIL, MAX_FALLOS_IP, VENTANA_FALLOS = 5, 20, timedelta(minutes=15)


def huella_clave(clave):
    n, r, p = SCRYPT
    sal = secrets.token_bytes(16)
    h = hashlib.scrypt(clave.encode(), salt=sal, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${sal.hex()}${h.hex()}"


def clave_correcta(clave, guardada):
    try:
        _, n, r, p, sal, h = guardada.split("$")
        calc = hashlib.scrypt(clave.encode(), salt=bytes.fromhex(sal), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(calc.hex(), h)       # comparación en tiempo constante
    except (ValueError, AttributeError):
        return False


_HUELLA_FALSA = None


def _abrir_sesion(request, usuario_id):
    """Crea la sesión y devuelve el token (para la cookie)."""
    token = secrets.token_urlsafe(32)
    _escribir("INSERT INTO sesion (huella, usuario_id, expira, ip, agente) VALUES (%s, %s, %s, %s, %s)",
              (_huella(token), usuario_id, datetime.now(timezone.utc) + DURACION, _ip(request),
               (request.headers.get("user-agent") or "")[:200]))
    _escribir("UPDATE usuario SET ultimo_ingreso = now() WHERE id = %s", (usuario_id,))
    _escribir("DELETE FROM sesion WHERE expira < now()")
    return token


def _ip(request):
    return request.headers.get("x-forwarded-for", request.client.host if request.client else None)


def _poner_cookie(r, request, token):
    # Secure solo si se entró por https (por la red de Tailscale, con http, va cifrado igual por el túnel).
    r.set_cookie(COOKIE, token, max_age=int(DURACION.total_seconds()), httponly=True,
                 secure=request.url.scheme == "https" or _seguro() and request.headers.get("x-forwarded-proto") == "https",
                 samesite="lax")


@router.post("/auth/clave")
async def ingresar_con_clave(request: Request):
    """Mail (o nombre de usuario) y contraseña -> sesión. El mismo mensaje si
    no existe o la contraseña está mal (así no se puede averiguar quién tiene cuenta)."""
    global _HUELLA_FALSA
    if request.headers.get("x-pedido") != "libreta":
        raise HTTPException(403, "Pedido no válido")
    try:
        datos = await request.json()
    except Exception:
        raise HTTPException(400, "Faltan los datos")
    email = str(datos.get("email") or "").strip().lower()[:200]
    clave = str(datos.get("clave") or "")[:200]
    ip = _ip(request)
    fallos = _leer("""SELECT count(*) FILTER (WHERE email = %s) AS mail, count(*) FILTER (WHERE ip = %s) AS ip
                      FROM ingreso_fallido WHERE ts > now() - %s""", (email, ip, VENTANA_FALLOS))[0]
    if fallos["mail"] >= MAX_FALLOS_MAIL or fallos["ip"] >= MAX_FALLOS_IP:
        log.warning("ingreso con contraseña frenado: %s desde %s", email, ip)
        raise HTTPException(429, "Demasiados intentos fallidos. Esperá 15 minutos y probá de nuevo.")
    filas = _leer("SELECT id, clave, clave_temporal FROM usuario WHERE (email = %s OR lower(nombre_usuario) = %s) AND activo",
                  (email, email))
    if filas and filas[0]["clave"]:
        ok = clave_correcta(clave, filas[0]["clave"])
    else:
        _HUELLA_FALSA = _HUELLA_FALSA or huella_clave(secrets.token_hex(8))
        clave_correcta(clave, _HUELLA_FALSA)       # tarda lo mismo: no delata si el mail existe
        ok = False
    if not ok:
        _escribir("INSERT INTO ingreso_fallido (email, ip) VALUES (%s, %s)", (email, ip))
        _escribir("DELETE FROM ingreso_fallido WHERE ts < now() - interval '1 day'")
        log.info("contraseña incorrecta: %s desde %s", email, ip)
        raise HTTPException(401, "Usuario o contraseña incorrectos.")
    _escribir("DELETE FROM ingreso_fallido WHERE email = %s", (email,))
    log.info("ingresó con contraseña %s", email)
    r = Response('{"ok": true, "temporal": %s}' % ("true" if filas[0]["clave_temporal"] else "false"),
                 media_type="application/json")
    _poner_cookie(r, request, _abrir_sesion(request, filas[0]["id"]))
    return r


@router.put("/api/yo/clave")
async def cambiar_clave(request: Request):
    """Cambiar la propia contraseña (pide la actual). Cierra las otras sesiones."""
    u = requiere_usuario(request)
    datos = await request.json()
    actual, nueva = str(datos.get("actual") or ""), str(datos.get("nueva") or "")
    guardada = _leer("SELECT clave FROM usuario WHERE id = %s", (u["id"],))[0]["clave"]
    if guardada and not clave_correcta(actual, guardada):
        raise HTTPException(403, "La contraseña actual no es esa.")
    if len(nueva) < MIN_CLAVE or len(nueva) > 200:
        raise HTTPException(400, f"La nueva tiene que tener al menos {MIN_CLAVE} caracteres.")
    if nueva.strip().lower() in (u["email"], actual.strip().lower()):
        raise HTTPException(400, "La nueva tiene que ser distinta de la actual y del mail.")
    _escribir("UPDATE usuario SET clave = %s, clave_temporal = false WHERE id = %s", (huella_clave(nueva), u["id"]))
    _escribir("DELETE FROM sesion WHERE usuario_id = %s AND huella <> %s", (u["id"], _huella(request.cookies.get(COOKIE, ""))))
    return {"ok": True}


@router.post("/auth/salir")
def salir(request: Request):
    token = request.cookies.get(COOKIE)
    if token:
        _escribir("DELETE FROM sesion WHERE huella = %s", (_huella(token),))
    r = Response(status_code=204)
    r.delete_cookie(COOKIE)
    return r


# ---------------------------------------------------------------------------
# Perfil
# ---------------------------------------------------------------------------
@router.get("/api/yo")
def yo(request: Request):
    u = usuario_actual(request)
    if u:
        f = _leer("SELECT clave IS NOT NULL AS tiene, clave_temporal FROM usuario WHERE id = %s", (u["id"],))[0]
        u = {**u, "tiene_clave": f["tiene"], "clave_temporal": f["clave_temporal"]}
    # Quién tiene foto (id -> versión): la página arma /api/yo/foto/ID?v=VERSIÓN.
    fotos = {str(r["usuario_id"]): int(r["v"]) for r in _leer(
        "SELECT usuario_id, extract(epoch FROM actualizada)::bigint AS v FROM usuario_foto")} if u else {}
    return {"login": login_disponible(), "login_clave": True, "url_publica": URL_PUBLICA, "usuario": u, "fotos": fotos}


# ---------------------------------------------------------------------------
# Foto de perfil
# ---------------------------------------------------------------------------
LADO_FOTO = 320


def _foto_cuadrada(dato):
    """data URL -> WebP cuadrado de LADO_FOTO (recorta el centro; respeta la
    orientación de las fotos de celular). Se vuelve a codificar: no queda
    nada de lo que traía el archivo (ni la ubicación GPS de la foto)."""
    import io

    from PIL import Image, ImageOps
    webp, _, _ = _limpiar_imagen(dato)            # valida y la deja limpia
    img = Image.open(io.BytesIO(webp))
    img = ImageOps.fit(img, (LADO_FOTO, LADO_FOTO), Image.LANCZOS, centering=(0.5, 0.4))   # un poco arriba: las caras
    salida = io.BytesIO()
    img.save(salida, "WEBP", quality=85, method=4)
    return salida.getvalue()


@router.put("/api/yo/foto")
async def subir_foto(request: Request):
    u = requiere_usuario(request)
    datos = await request.json()
    foto = _foto_cuadrada(datos.get("imagen"))
    filas = _escribir("""INSERT INTO usuario_foto (usuario_id, datos, actualizada) VALUES (%s, %s, now())
                         ON CONFLICT (usuario_id) DO UPDATE SET datos = EXCLUDED.datos, actualizada = now()
                         RETURNING extract(epoch FROM actualizada)::bigint AS v""", (u["id"], foto))
    return {"v": int(filas[0]["v"])}


@router.delete("/api/yo/foto")
def quitar_foto(request: Request):
    u = requiere_usuario(request)
    _escribir("DELETE FROM usuario_foto WHERE usuario_id = %s", (u["id"],))
    return {"ok": True}


@router.get("/api/yo/foto/{usuario_id}")
def ver_foto(request: Request, usuario_id: int):
    """Solo para los que ingresaron (las fotos son del grupo, no públicas)."""
    requiere_usuario(request)
    filas = _leer("SELECT datos FROM usuario_foto WHERE usuario_id = %s", (usuario_id,))
    if not filas:
        raise HTTPException(404, "Sin foto")
    # La dirección lleva ?v=versión: si cambia la foto, cambia la dirección. Por eso se puede guardar mucho.
    return Response(bytes(filas[0]["datos"]), media_type="image/webp",
                    headers={"Cache-Control": "private, max-age=31536000, immutable"})


def _rango(desde, hasta):
    hasta = hasta or datetime.now(timezone(timedelta(hours=-3))).date() - timedelta(days=1)
    desde = desde or hasta - timedelta(days=90)
    if desde > hasta or (hasta - desde).days > 3 * 366:
        raise HTTPException(400, "Rango de fechas inválido (máximo 3 años)")
    return desde, hasta


def _vigentes(desde, hasta):
    """La versión VIGENTE de cada pronóstico del período (de quien sea)."""
    from ..verificacion import puntajes
    dias = _leer("""
        SELECT e.ciudad, e.fecha_pronostico, e.capturado, e.publicado_por, e.es_correccion, e.hora_emision,
               COALESCE((e.contenido -> 'publicado_el' ->> 0)::date,
                        (e.capturado AT TIME ZONE 'America/Argentina/Buenos_Aires')::date) AS publicado_el,
               d.fecha, d.plazo_dias, d.temp_min, d.temp_max, d.temp_min_suburbana, d.temp_max_suburbana, d.periodos
        FROM pronostico_dia d JOIN pronostico_emision e ON e.id = d.emision_id
        WHERE d.fecha BETWEEN %s AND %s""", (desde, hasta))
    return puntajes.elegir_emisiones(dias, "final")


def _pares(vigentes, desde, hasta):
    """Pronóstico contra lo observado, día por día."""
    from ..verificacion import puntajes
    ciudades = sorted({d["ciudad"] for d in vigentes})
    observado = {(r["ciudad"], r["fecha"], r["elemento"]): r for r in _leer("""
        SELECT ciudad, fecha, elemento, valor, categoria, estacion_id, detalle FROM verif_observado
        WHERE ciudad = ANY(%s) AND fecha BETWEEN %s AND %s""", (ciudades, desde - timedelta(days=5), hasta))}
    filas = puntajes.armar_pares(vigentes, observado)
    filas.sort(key=lambda f: (f["fecha"], f["ciudad"], f["plazo"]))
    return filas


@router.get("/api/yo/pronosticos")
def mis_pronosticos(request: Request, desde: date | None = None, hasta: date | None = None,
                    usuario_id: int | None = None, firma: str = ""):
    """Los pronósticos del usuario (por su firma) contra lo observado, y sus
    medidas de error por plazo (las mismas de la pestaña Verificación).
    Un coordinador puede pedir los de otro (usuario_id) o los de una firma
    (aunque esa persona no tenga usuario)."""
    from ..verificacion import puntajes
    u = requiere_usuario(request)
    quien = u
    if firma:
        if not es_coordinador(u):
            raise HTTPException(403, "Solo los coordinadores ven las métricas de una firma sin usuario")
        quien = {"id": None, "nombre": firma, "firmas": [firma]}
    elif usuario_id and usuario_id != u["id"]:
        filas = _leer("SELECT id, email, nombre, rol, firmas, metricas_publicas FROM usuario WHERE id = %s", (usuario_id,))
        if not filas:
            raise HTTPException(404, "usuario desconocido")
        quien = filas[0]
        if not puede_ver_metricas(u, quien):
            raise HTTPException(403, "Sus métricas son privadas (las ven esa persona y los coordinadores)")
    desde, hasta = _rango(desde, hasta)
    salida = {"usuario": {k: quien[k] for k in ("id", "nombre", "firmas")}, "desde": desde, "hasta": hasta,
              "resumen": {}, "dias": []}
    if not quien["firmas"]:
        return salida
    # Primero la versión vigente de cada pronóstico (de quien sea) y DESPUÉS
    # las de esta persona: si otro corrigió su pronóstico, cuenta la corrección.
    filas = _pares([d for d in _vigentes(desde, hasta) if d["publicado_por"] in quien["firmas"]], desde, hasta)
    salida["resumen"] = puntajes.resumen(filas)
    salida["dias"] = filas
    return salida


@router.get("/api/yo/pronosticos/grupo")
def pronosticos_del_grupo(request: Request, desde: date | None = None, hasta: date | None = None):
    """Para los coordinadores: el resumen de CADA firma del período (aunque no
    tenga usuario), con el mismo criterio que Mis pronósticos."""
    from ..verificacion import puntajes
    u = requiere_usuario(request)
    if not es_coordinador(u):
        raise HTTPException(403, "Solo coordinadores")
    desde, hasta = _rango(desde, hasta)
    vigentes = _vigentes(desde, hasta)
    todas = _pares(vigentes, desde, hasta)
    usuarios = {f: x for x in _leer("SELECT id, nombre, firmas FROM usuario WHERE activo") for f in x["firmas"]}
    # Una fila por PERSONA: las firmas de un mismo usuario («Mate» y «Matias»)
    # se juntan; una firma sin usuario va sola.
    grupos = {}
    for firma in sorted({f["pronosticador"] for f in todas if f["pronosticador"]}):
        us = usuarios.get(firma)
        grupos.setdefault(("u", us["id"]) if us else ("f", firma), (us, []))[1].append(firma)
    salida = []
    for us, firmas in grupos.values():
        filas = [f for f in todas if f["pronosticador"] in firmas]
        salida.append({"firma": firmas[0], "firmas": firmas,
                       "usuario": {"id": us["id"], "nombre": us["nombre"]} if us else None,
                       "dias": len(filas), "emisiones": len({(f["ciudad"], f["fecha_emision"]) for f in filas}),
                       "resumen": puntajes.resumen(filas)})
    return {"desde": desde, "hasta": hasta, "pronosticadores": salida}


# Todos los pronósticos del grupo, celda por celda (Verificación → 📋, coordinadores y admin):
# una fila por emisión, día pronosticado y período, con TODOS los campos que
# cargó el formulario (los que haya: no hay una lista fija). Se ve en una tabla
# y se baja en CSV. Lo que parezca una clave no sale nunca.
_NO_SALE = ("pass", "clave", "token", "secret")
_FIJOS_EMISION = {"city", "forecast_date", "emission_time", "publicado_por", "daily_forecasts"}


def _sale(k):
    return not any(x in str(k).lower() for x in _NO_SALE)


def _limpio(x):
    """Copia sin nada que parezca una clave, a cualquier profundidad."""
    if isinstance(x, dict):
        return {k: _limpio(v) for k, v in x.items() if _sale(k)}
    if isinstance(x, list):
        return [_limpio(v) for v in x]
    return x


def _celda(v):
    import json
    return json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v


@router.get("/api/yo/pronosticos/todos")
def pronosticos_todos(request: Request, desde: date | None = None, hasta: date | None = None,
                      ciudad: str = "", version: str = "final", formato: str = "json"):
    """Coordinadores y admin. Emisiones entre `desde` y `hasta` (con todos sus días); `version`:
    final (la última corrección de cada emisión), original (lo primero publicado)
    o todas (cada versión capturada, una por una)."""
    from ..verificacion import puntajes
    requiere_coordinador(request)
    if version not in ("final", "original", "todas"):
        raise HTTPException(400, "version: final, original o todas")
    desde, hasta = _rango(desde, hasta)
    dias = _leer("""
        SELECT e.id AS emision_id, e.ciudad, e.fecha_pronostico, e.hora_emision, e.publicado_por, e.es_correccion,
               e.capturado, e.contenido, d.fecha, d.plazo_dias, d.temp_min, d.temp_max,
               d.temp_min_suburbana, d.temp_max_suburbana, d.periodos
        FROM pronostico_dia d JOIN pronostico_emision e ON e.id = d.emision_id
        WHERE e.fecha_pronostico BETWEEN %s AND %s AND (%s = '' OR e.ciudad = %s)   -- cada emisión completa
        -- Como se lee una planilla: la emisión más nueva arriba, y de cada una
        -- sus días en orden (Día 1, 2, 3, 4) y los períodos en el orden del formulario.
        ORDER BY e.fecha_pronostico DESC, e.ciudad, e.capturado DESC, d.fecha""", (desde, hasta, ciudad, ciudad))
    if version != "todas":
        dias = puntajes.elegir_emisiones(dias, version)
    filas, extras_em, extras_per = [], [], []
    for d in dias:
        cont = d.pop("contenido") or {}
        base = {"emision_id": d["emision_id"], "ciudad": d["ciudad"], "emitido": d["fecha_pronostico"],
                "hora_emision": d["hora_emision"], "publicado_por": d["publicado_por"],
                "correccion": bool(d["es_correccion"]), "capturado": d["capturado"],
                "dia": d["fecha"], "plazo": d["plazo_dias"],
                "tmin_urbana": d["temp_min"], "tmax_urbana": d["temp_max"],
                "tmin_suburbana": d["temp_min_suburbana"], "tmax_suburbana": d["temp_max_suburbana"]}
        for k, v in cont.items():                    # lo demás de la emisión (comentarios, avisos…)
            if k not in _FIJOS_EMISION and _sale(k):
                col = f"emision_{k}"
                base[col] = _celda(_limpio(v))
                if col not in extras_em:
                    extras_em.append(col)
        periodos = [p for p in (d["periodos"] or []) if isinstance(p, dict)] or [{}]
        for p in periodos:
            fila = dict(base, periodo=p.get("period"))
            for k, v in p.items():
                if k != "period" and _sale(k):
                    fila[k] = _celda(_limpio(v))
                    if k not in extras_per:
                        extras_per.append(k)
            filas.append(fila)
    columnas = ["emision_id", "ciudad", "emitido", "hora_emision", "publicado_por", "correccion", "capturado",
                "dia", "plazo", "tmin_urbana", "tmax_urbana", "tmin_suburbana", "tmax_suburbana",
                "periodo"] + extras_per + extras_em
    filas = [{c: f.get(c) for c in columnas} for f in filas]
    if formato == "csv":
        from .app import _csv
        return _csv(filas, f"pronosticos_grupo_{version}_{desde}_{hasta}", columnas)
    return {"desde": desde, "hasta": hasta, "version": version, "columnas": columnas, "filas": filas}


@router.get("/api/yo/pronosticos/emision/{emision_id}")
def pronostico_emision(request: Request, emision_id: int):
    """Coordinadores y admin: una emisión completa, tal cual llegó (sin claves)."""
    requiere_coordinador(request)
    filas = _leer("""SELECT id, ciudad, fecha_pronostico, hora_emision, publicado_por, es_correccion, capturado, contenido
                     FROM pronostico_emision WHERE id = %s""", (emision_id,))
    if not filas:
        raise HTTPException(404, "No existe esa emisión")
    f = filas[0]
    f["contenido"] = _limpio(f["contenido"])
    return f


@router.get("/api/yo/usuarios")
def usuarios(request: Request):
    """Para los coordinadores: quiénes están (para ver sus métricas)."""
    u = requiere_usuario(request)
    if not es_coordinador(u):
        raise HTTPException(403, "Solo coordinadores")
    return _leer("SELECT id, nombre, rol, firmas, ultimo_ingreso FROM usuario WHERE activo AND grupo ORDER BY nombre")


# ---------------------------------------------------------------------------
# Libreta
# ---------------------------------------------------------------------------
def _limpiar_ubicacion(contexto):
    """lat/lon: números en rango (4 decimales, ~10 m; van juntos o no van).
    visto: una fecha y hora ISO válida, guardada en UTC."""
    c = dict(contexto)
    try:
        lat, lon = float(c.pop("lat")), float(c.pop("lon"))
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            c["lat"], c["lon"] = round(lat, 4), round(lon, 4)
    except (KeyError, TypeError, ValueError):
        pass
    if "visto" in c:
        try:
            t = datetime.fromisoformat(str(c.pop("visto")).replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone(timedelta(hours=-3)))      # sin zona: hora argentina
            c["visto"] = t.astimezone(timezone.utc).isoformat(timespec="minutes")
        except ValueError:
            pass
    return c


def _limpiar_nota(datos):
    tipo = datos.get("tipo", "vi")
    if tipo not in TIPOS_NOTA:
        raise HTTPException(400, f"tipo: uno de {', '.join(TIPOS_NOTA)}")
    texto = str(datos.get("texto") or "").strip()
    if not 1 <= len(texto) <= 10000:
        raise HTTPException(400, "El texto tiene que tener entre 1 y 10.000 caracteres")
    etiquetas = [str(e).strip().lower()[:30] for e in (datos.get("etiquetas") or []) if str(e).strip()][:10]
    contexto = {k: v for k, v in (datos.get("contexto") or {}).items()
                if k in CLAVES_CONTEXTO and isinstance(v, (str, int, float)) and len(str(v)) <= 60}
    contexto = _limpiar_ubicacion(contexto)
    fecha = datos.get("fecha_evento")
    try:
        fecha = date.fromisoformat(fecha) if fecha else None
    except (TypeError, ValueError):
        raise HTTPException(400, "fecha_evento: AAAA-MM-DD")
    # Las preguntas para la reunión son siempre del grupo.
    return tipo, texto, etiquetas, bool(datos.get("compartida")) or tipo == "pregunta", contexto, fecha


def _limpiar_imagen(dato):
    """data URL -> (bytes WebP, ancho, alto). Rechaza lo que no sea imagen."""
    import binascii
    import io

    from PIL import Image, UnidentifiedImageError
    if not isinstance(dato, str) or len(dato) > MAX_IMAGEN_ENTRADA:
        raise HTTPException(400, "imagen: muy grande (hasta ~3 MB)")
    cabeza, _, cuerpo = dato.partition(",")
    if cabeza not in ("data:image/png;base64", "data:image/jpeg;base64", "data:image/webp;base64"):
        raise HTTPException(400, "imagen: PNG, JPEG o WebP en base64")
    try:
        img = Image.open(io.BytesIO(base64.b64decode(cuerpo, validate=True)))
        if img.width * img.height > 40_000_000:
            raise HTTPException(400, "imagen: demasiados píxeles")
        img.load()
    except (binascii.Error, UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise HTTPException(400, "imagen: no se pudo leer")
    from PIL import ImageOps
    img = ImageOps.exif_transpose(img).convert("RGB")       # fotos de celular: derechas, como se sacaron
    img.thumbnail((MAX_LADO, MAX_LADO * 3))
    salida = io.BytesIO()
    img.save(salida, "WEBP", quality=82, method=4)
    return salida.getvalue(), img.width, img.height


def _preparar_imagen(datos):
    """Con "imagen" en el pedido: una data URL la reemplaza, null la saca.
    Sin esa clave, la imagen queda como estaba (devuelve None). Con "capa",
    el dibujo encima (elementos, como los dibujos de las cartas)."""
    if "imagen" not in datos:
        return None
    if datos["imagen"] is None:
        return "sacar"
    capa = None
    if datos.get("capa"):
        import json
        from .app import _validar_dibujo
        if len(json.dumps(datos["capa"])) > 400_000:
            raise HTTPException(400, "capa: el dibujo es demasiado grande")
        capa = _validar_dibujo(datos["capa"])
    return (*_limpiar_imagen(datos["imagen"]), capa)


def _guardar_imagen(nota_id, imagen):
    if imagen is None:
        return
    if imagen == "sacar":
        _escribir("DELETE FROM nota_imagen WHERE nota_id = %s", (nota_id,))
        return
    webp, ancho, alto, capa = imagen
    _escribir("""INSERT INTO nota_imagen (nota_id, datos, ancho, alto, capa) VALUES (%s, %s, %s, %s, %s)
                 ON CONFLICT (nota_id) DO UPDATE SET datos = EXCLUDED.datos, ancho = EXCLUDED.ancho,
                 alto = EXCLUDED.alto, capa = EXCLUDED.capa, creada = now()""",
              (nota_id, webp, ancho, alto, Jsonb(capa) if capa else None))


@router.get("/api/yo/notas")
def notas(request: Request, desde: date | None = None, hasta: date | None = None, tipo: str = "",
          mias: bool = False, pendientes: bool = False, etiqueta: str = "", autor_id: int | None = None,
          todas: bool = False):
    """Las notas propias y las compartidas por los demás (con su autor).
    Un ADMINISTRADOR, con todas=true, ve también las privadas de todos (la
    página avisa a cada uno que las privadas las ven los administradores)."""
    u = requiere_usuario(request)
    if todas and u["rol"] != "admin":
        raise HTTPException(403, "Solo los administradores ven las notas privadas de otros")
    cond, params = (["true"], []) if todas else (["(n.usuario_id = %s OR n.compartida)"], [u["id"]])
    if mias:
        cond.append("n.usuario_id = %s"); params.append(u["id"])
    if autor_id:
        cond.append("n.usuario_id = %s"); params.append(autor_id)
    if desde:
        cond.append("n.fecha_evento >= %s"); params.append(desde)
    if hasta:
        cond.append("n.fecha_evento <= %s"); params.append(hasta)
    if tipo:
        cond.append("n.tipo = %s"); params.append(tipo)
    if pendientes:
        cond.append("NOT n.tratada")
    if etiqueta:
        cond.append("%s = ANY(n.etiquetas)"); params.append(etiqueta.lower())
    return _notas_con_extras(u, cond, params)


def _notas_con_extras(u, cond, params, limite=500):
    """Las notas que cumplen `cond`, con su autor, imagen, comentarios y reacciones."""
    filas = _leer(f"""
        SELECT n.id, n.usuario_id, us.nombre AS autor, n.creada, n.actualizada, n.tipo, n.texto, n.etiquetas,
               n.compartida, n.fecha_evento, n.contexto, n.tratada, n.estado, n.respuesta, tr.nombre AS tratada_por,
               ni.creada AS captura_el, ni.capa
        FROM nota n JOIN usuario us ON us.id = n.usuario_id LEFT JOIN usuario tr ON tr.id = n.tratada_por
        LEFT JOIN nota_imagen ni ON ni.nota_id = n.id
        WHERE {' AND '.join(cond)} ORDER BY COALESCE(n.fecha_evento, n.creada::date) DESC, n.creada DESC LIMIT {int(limite)}""",
                  tuple(params))
    for f in filas:
        f["autor_id"] = f.pop("usuario_id")
        f["mia"] = f["autor_id"] == u["id"]
        f["imagen"] = _miniatura(f["contexto"] or {})
        cap = f.pop("captura_el")
        f["captura"] = f"/api/yo/notas/{f['id']}/imagen?v={int(cap.timestamp())}" if cap else None
    # Comentarios (los muestra el muro del grupo).
    ids = [f["id"] for f in filas]
    comentarios = {}
    if ids:
        for c in _leer("""
            SELECT c.id, c.nota_id, c.usuario_id, us.nombre AS autor, c.creada, c.texto, c.responde_a
            FROM nota_comentario c JOIN usuario us ON us.id = c.usuario_id
            WHERE c.nota_id = ANY(%s) ORDER BY c.creada""", (ids,)):
            c["mio"] = c.pop("usuario_id") == u["id"]
            comentarios.setdefault(c.pop("nota_id"), []).append(c)
    reac = _reacciones(u, [f"nota:{f['id']}" for f in filas])
    for f in filas:
        f["comentarios"] = comentarios.get(f["id"], [])
        f["reacciones"] = reac.get(f"nota:{f['id']}", {"conteo": {}, "mias": [], "quienes": {}})
        f["insignias"] = _insignia_nota(f)
    return filas


# ---------------------------------------------------------------------------
# Red del grupo: reacciones, comentarios en los pronósticos, perfil y el muro
# ---------------------------------------------------------------------------
TIPOS_REACCION = ("util", "acuerdo", "duda", "aplauso")


def _reacciones(u, objetos):
    """{objeto: {"conteo": {tipo: n}, "mias": [tipos], "quienes": {tipo: [nombres]}}}"""
    if not objetos:
        return {}
    salida = {}
    for r in _leer("""SELECT r.objeto, r.tipo, r.usuario_id, us.nombre FROM reaccion r JOIN usuario us ON us.id = r.usuario_id
                      WHERE r.objeto = ANY(%s) ORDER BY r.creada""", (list(objetos),)):
        x = salida.setdefault(r["objeto"], {"conteo": {}, "mias": [], "quienes": {}})
        x["conteo"][r["tipo"]] = x["conteo"].get(r["tipo"], 0) + 1
        x["quienes"].setdefault(r["tipo"], []).append(r["nombre"])
        if r["usuario_id"] == u["id"]:
            x["mias"].append(r["tipo"])
    return salida


def objeto_pronostico(ciudad, fecha, firma):
    return f"pron|{ciudad}|{fecha}|{firma}"


def _existe_objeto(u, objeto):
    """¿Existe y lo puede ver? (una nota visible o una publicación de pronóstico)."""
    if objeto.startswith("nota:") and objeto[5:].isdigit():
        return bool(_leer("SELECT 1 FROM nota WHERE id = %s AND (compartida OR usuario_id = %s OR %s)",
                          (int(objeto[5:]), u["id"], u["rol"] == "admin")))
    partes = objeto.split("|")
    if len(partes) == 4 and partes[0] == "pron":
        try:
            fecha = date.fromisoformat(partes[2])
        except ValueError:
            return False
        return bool(_leer("SELECT 1 FROM pronostico_emision WHERE ciudad = %s AND fecha_pronostico = %s AND publicado_por = %s LIMIT 1",
                          (partes[1], fecha, partes[3])))
    return False


@router.post("/api/yo/reacciones")
async def reaccionar(request: Request):
    """Poner o sacar una reacción (es un interruptor)."""
    u = requiere_usuario(request)
    datos = await request.json()
    objeto, tipo = str(datos.get("objeto") or "")[:300], datos.get("tipo")
    if tipo not in TIPOS_REACCION:
        raise HTTPException(400, f"tipo: uno de {', '.join(TIPOS_REACCION)}")
    if not _existe_objeto(u, objeto):
        raise HTTPException(404, "No existe o no lo podés ver")
    if not _escribir("DELETE FROM reaccion WHERE objeto = %s AND usuario_id = %s AND tipo = %s RETURNING 1", (objeto, u["id"], tipo)):
        _escribir("INSERT INTO reaccion (objeto, usuario_id, tipo) VALUES (%s, %s, %s)", (objeto, u["id"], tipo))
        from . import avisos
        avisos.notificar(avisos.dueño_de(objeto), "reaccion", f"reac:{objeto}", {"objeto": objeto}, u["id"])
    return _reacciones(u, [objeto]).get(objeto, {"conteo": {}, "mias": [], "quienes": {}})


@router.post("/api/yo/pronostico/comentarios")
async def comentar_pronostico(request: Request):
    u = requiere_usuario(request)
    datos = await request.json()
    objeto, texto = str(datos.get("objeto") or "")[:300], str(datos.get("texto") or "").strip()
    if not 1 <= len(texto) <= 2000:
        raise HTTPException(400, "El comentario tiene que tener entre 1 y 2.000 caracteres")
    if not objeto.startswith("pron|") or not _existe_objeto(u, objeto):
        raise HTTPException(404, "Ese pronóstico no existe")
    responde = _responde_a(datos, "SELECT 1 FROM comentario_pronostico WHERE id = %s AND objeto = %s", objeto)
    fila = _escribir("INSERT INTO comentario_pronostico (objeto, usuario_id, texto, responde_a) VALUES (%s, %s, %s, %s) RETURNING id",
                     (objeto, u["id"], texto, responde))[0]
    _avisar_comentario(u, objeto, texto, responde, "SELECT usuario_id FROM comentario_pronostico WHERE id = %s")
    return fila


@router.delete("/api/yo/pronostico/comentarios/{comentario_id}")
def borrar_comentario_pronostico(comentario_id: int, request: Request):
    u = requiere_usuario(request)
    if not _escribir("DELETE FROM comentario_pronostico WHERE id = %s AND (usuario_id = %s OR %s) RETURNING id",
                     (comentario_id, u["id"], u["rol"] == "admin")):
        raise HTTPException(404, "No existe o no es tuyo")
    return {"ok": True}


@router.put("/api/yo/perfil")
async def editar_perfil(request: Request):
    """La presentación propia y si se muestran las métricas al grupo."""
    u = requiere_usuario(request)
    datos = await request.json()
    bio = str(datos.get("bio") or "").strip()[:500] or None
    _escribir("UPDATE usuario SET bio = %s, metricas_publicas = %s WHERE id = %s",
              (bio, bool(datos.get("metricas_publicas")), u["id"]))
    return {"ok": True}


HOY_ARG = lambda: datetime.now(timezone(timedelta(hours=-3))).date()

# Insignias (solo cosas buenas: para incentivar, no para exponer a nadie).
INSIGNIAS = {
    "clavadas": ("🎯", "Temperaturas clavadas", "todas las temperaturas verificadas del pronóstico a ±1 °C o menos (al menos 2)"),
    "lluvia": ("☔", "Acertó la lluvia", "acertó si llovía o no en todos los días verificados (al menos 2)"),
    "kamikaze": ("🔮", "Kamikaze", "se apartó 3 °C o más del GFS y acertó (±1 °C) donde el modelo erró por 2,5 °C o más"),
    "halcon": ("🦅", "Ojo de halcón", "una nota de lo que vio con 3 o más 👍 Útil de otros"),
}
MIN_UTIL_HALCON = 3


def _insignias_pron(dias):
    """dias: [{"tmin": {"pron", "obs"}, "tmax": ..., "pp": {"pron", "obs"}, "gfs": {"tmin", "tmax"} | None}]"""
    ok = lambda v: v is not None
    errs = [abs(d[k]["obs"] - d[k]["pron"]) for d in dias for k in ("tmin", "tmax")
            if d.get(k) and ok(d[k].get("pron")) and ok(d[k].get("obs"))]
    pp = [d["pp"] for d in dias if d.get("pp") and ok(d["pp"].get("pron")) and ok(d["pp"].get("obs"))]
    salida = []
    if len(errs) >= 2 and all(e <= 1 for e in errs):
        salida.append("clavadas")
    if len(pp) >= 2 and all(x["pron"] == x["obs"] for x in pp):
        salida.append("lluvia")
    for d in dias:
        g = d.get("gfs") or {}
        if any(d.get(k) and ok(d[k].get("pron")) and ok(d[k].get("obs")) and ok(g.get(k))
               and abs(d[k]["pron"] - g[k]) >= 3 and abs(d[k]["obs"] - d[k]["pron"]) <= 1 and abs(d[k]["obs"] - g[k]) >= 2.5
               for k in ("tmin", "tmax")):
            salida.append("kamikaze")
            break
    return salida


def _insignia_nota(n):
    util_de_otros = [x for x in (n.get("reacciones") or {}).get("quienes", {}).get("util", []) if x != n.get("autor")]
    return ["halcon"] if n["tipo"] in ("vi", "llamo_atencion") and len(util_de_otros) >= MIN_UTIL_HALCON else []
_MODELO_CACHE = {}


def _gfs_diario(ciudad, capturado):
    """La mínima y la máxima del GFS para cada día (argentino) en la ciudad,
    según la corrida que estaba disponible al publicar (el GFS sale ~5 h
    después de su hora de inicio; si no está guardada, las anteriores).
    Con los valores cada 6 h (03, 09, 15 y 21 UTC): da una idea del modelo,
    no sus extremos exactos. -> ({fecha: {"tmin", "tmax"}}, "AAAAMMDDHH") o ({}, None)"""
    from ..cartas import puntos
    t = capturado.astimezone(timezone.utc) - timedelta(hours=5)
    inicio = t.replace(hour=t.hour - t.hour % 6, minute=0, second=0, microsecond=0)
    for _ in range(4):
        clave = inicio.strftime("%Y%m%d%H")
        if clave not in _MODELO_CACHE:
            if len(_MODELO_CACHE) > 400:
                _MODELO_CACHE.clear()
            _MODELO_CACHE[clave] = puntos.leer_pronostico(ARCHIVO_DIR, inicio)
        d = _MODELO_CACHE[clave]
        if d and d.get("plazos"):
            dias = {}
            for plazo, ciudades in d["plazos"].items():
                t2 = (ciudades.get(ciudad) or {}).get("sup", {}).get("t")
                if t2 is None:
                    continue
                dia = (inicio + timedelta(hours=int(plazo)) - timedelta(hours=3)).date()     # día argentino
                x = dias.setdefault(dia, {"tmin": t2, "tmax": t2})
                x["tmin"], x["tmax"] = min(x["tmin"], t2), max(x["tmax"], t2)
            return dias, clave
        inicio -= timedelta(hours=6)
    return {}, None


def _wrf_diario(ciudad, capturado):
    """La mínima y la máxima calibradas del WRF del SMN para cada día en la
    ciudad, de la corrida que estaba disponible al publicar (cada corrida está
    completa ~2,5 h después de su hora de inicio: la de 3 h antes, redondeada; si no
    se guardó, las anteriores). -> ({fecha: {"tmin", "tmax"}}, "AAAAMMDDHH") o ({}, None)"""
    from ..cartas import wrf
    t = capturado.astimezone(timezone.utc) - timedelta(hours=3)
    inicio = t.replace(hour=t.hour - t.hour % 6, minute=0, second=0, microsecond=0)
    for _ in range(4):
        clave = inicio.strftime("%Y%m%d%H")
        k = "wrf" + clave
        if k not in _MODELO_CACHE:
            if len(_MODELO_CACHE) > 400:
                _MODELO_CACHE.clear()
            _MODELO_CACHE[k] = wrf.leer_diarias(ARCHIVO_DIR, clave)
        d = _MODELO_CACHE[k]
        if d and (d.get("ciudades") or {}).get(ciudad):
            return {date.fromisoformat(f): v for f, v in d["ciudades"][ciudad].items()}, clave
        inicio -= timedelta(hours=6)
    return {}, None


@router.get("/api/yo/personas")
def personas(request: Request):
    """Quiénes están en el grupo: cada usuario (y las firmas sin usuario), con
    su actividad de los últimos 90 días y, si se pueden ver, sus números."""
    from ..verificacion import puntajes
    u = requiere_usuario(request)
    hasta = HOY_ARG() - timedelta(days=1)
    desde = hasta - timedelta(days=90)
    pares = _pares(_vigentes(desde, hasta), desde, hasta)
    # Insignias de los 90 días, por firma (con el GFS que había al publicar cada uno).
    capturas = {(e["ciudad"], e["fecha_pronostico"], e["publicado_por"]): e["capturado"] for e in _leer("""
        SELECT ciudad, fecha_pronostico, publicado_por, max(capturado) AS capturado FROM pronostico_emision
        WHERE fecha_pronostico BETWEEN %s AND %s GROUP BY 1, 2, 3""", (desde - timedelta(days=4), hasta))}
    por_emision = {}
    for f in pares:
        por_emision.setdefault((f["ciudad"], f["fecha_emision"], f["pronosticador"]), []).append(f)
    ins_firma = {}
    for clave, filas in por_emision.items():
        cap = capturas.get(clave)
        modelo = _gfs_diario(clave[0], cap)[0] if cap else {}
        dias = [{"tmin": f["tmin_urbana"], "tmax": f["tmax_urbana"], "pp": f["pp"], "gfs": modelo.get(f["fecha"])} for f in filas]
        for i in _insignias_pron(dias):
            c = ins_firma.setdefault(clave[2], {})
            c[i] = c.get(i, 0) + 1
    halcon = {r["usuario_id"]: r["n"] for r in _leer(f"""
        SELECT n.usuario_id, count(*) AS n FROM nota n
        WHERE n.tipo IN ('vi', 'llamo_atencion') AND n.compartida AND n.creada::date >= %s
          AND (SELECT count(*) FROM reaccion r WHERE r.objeto = 'nota:' || n.id AND r.tipo = 'util' AND r.usuario_id <> n.usuario_id) >= {MIN_UTIL_HALCON}
        GROUP BY 1""", (desde,))}
    notas_n = {r["usuario_id"]: r["n"] for r in _leer(
        "SELECT usuario_id, count(*) AS n FROM nota WHERE compartida OR usuario_id = %s GROUP BY usuario_id", (u["id"],))}
    salida, con_usuario = [], set()
    for p in _leer("SELECT id, nombre, rol, firmas, bio, metricas_publicas, ultimo_ingreso FROM usuario WHERE activo AND grupo AND email NOT LIKE '%%@local' ORDER BY nombre"):
        mias = [f for f in pares if f["pronosticador"] in p["firmas"]]
        con_usuario.update(p["firmas"])
        ver = puede_ver_metricas(u, p)
        ins = {}
        for f in p["firmas"]:
            for k, n in ins_firma.get(f, {}).items():
                ins[k] = ins.get(k, 0) + n
        if halcon.get(p["id"]):
            ins["halcon"] = halcon[p["id"]]
        salida.append({**p, "insignias": ins, "notas": notas_n.get(p["id"], 0), "dias_pronosticados": len(mias),
                       "emisiones": len({(f["ciudad"], f["fecha_emision"]) for f in mias}),
                       "metricas_visibles": ver, "resumen": puntajes.resumen(mias) if ver and mias else None,
                       "yo": p["id"] == u["id"]})
    for firma in sorted({f["pronosticador"] for f in pares if f["pronosticador"]} - con_usuario):
        mias = [f for f in pares if f["pronosticador"] == firma]
        ver = es_coordinador(u)
        salida.append({"id": None, "nombre": firma, "rol": None, "firmas": [firma], "bio": None, "sin_cuenta": True,
                       "insignias": ins_firma.get(firma, {}),
                       "notas": 0, "dias_pronosticados": len(mias), "emisiones": len({(f["ciudad"], f["fecha_emision"]) for f in mias}),
                       "metricas_visibles": ver, "resumen": puntajes.resumen(mias) if ver else None, "yo": False})
    return {"desde": desde, "hasta": hasta, "personas": salida,
            "insignias": {k: {"emoji": e, "nombre": n, "que": q} for k, (e, n, q) in INSIGNIAS.items()}}


# ---------------------------------------------------------------------------
# Observaciones por hora: isla de calor y meteograma "en vivo"
# ---------------------------------------------------------------------------
ICU_URBANAS = ("observatorio_campbell", "observatorio_davis")      # el Observatorio, en el casco urbano
ICU_SUBURBANA = "omm_87593"                                        # La Plata Aero


def _horarias(estaciones, desde, hasta, variable="temp"):
    """{hora (UTC): valor}: el promedio de cada estación entre :45 y :15 de
    cada hora (las EMAs miden cada 5 min; el SYNOP, en punto) y después el
    promedio entre las estaciones que tengan dato."""
    por_hora = {}
    for r in _leer("""
        SELECT estacion_id, date_trunc('hour', ts + interval '15 minutes') AS h, avg(valor) AS v FROM observacion
        WHERE variable = %s AND estacion_id = ANY(%s) AND ts BETWEEN %s AND %s
          AND (extract(minute FROM ts) >= 45 OR extract(minute FROM ts) <= 15)
        GROUP BY 1, 2""", (variable, list(estaciones), desde, hasta)):
        por_hora.setdefault(r["h"], []).append(r["v"])
    return {h: round(sum(v) / len(v), 2) for h, v in sorted(por_hora.items())}


@router.get("/api/yo/icu")
def isla_de_calor(request: Request, horas: int = 36):
    """Isla de calor urbana de La Plata: ΔT = T urbana (Observatorio: Campbell y
    Davis) − T suburbana (La Plata Aero), hora por hora, con el viento y la
    nubosidad del aeropuerto (la brisa del río y el cielo despejado mandan)."""
    requiere_usuario(request)
    hasta = datetime.now(timezone.utc)
    desde = hasta - timedelta(hours=max(6, min(horas, 24 * 7)))
    urb, sub = _horarias(ICU_URBANAS, desde, hasta), _horarias([ICU_SUBURBANA], desde, hasta)
    dirv, velv, nub = (_horarias([ICU_SUBURBANA], desde, hasta, v) for v in ("viento_dir", "viento_vel", "nubosidad"))
    horas_ = sorted(set(urb) | set(sub))
    filas = [{"ts": h.isoformat(), "urbana": urb.get(h), "suburbana": sub.get(h),
              "delta": round(urb[h] - sub[h], 1) if h in urb and h in sub else None,
              "viento_dir": dirv.get(h), "viento_kmh": round(velv[h] * 3.6) if h in velv else None, "nubosidad": nub.get(h)} for h in horas_]
    ultimo = next((f for f in reversed(filas) if f["delta"] is not None), None)
    return {"urbanas": ICU_URBANAS, "suburbana": ICU_SUBURBANA, "filas": filas, "ultimo": ultimo}


@router.get("/api/yo/observado")
def observado_horario(request: Request, ciudad: str, desde: datetime, hasta: datetime):
    """La temperatura medida hora por hora en una ciudad: la del SMN (su
    aeropuerto) y, en La Plata, la del Observatorio (EMA). Para dibujarla
    encima del GFS a medida que llega."""
    from ..ciudades import CIUDADES_SYNOP
    requiere_usuario(request)
    if ciudad not in CIUDADES_SYNOP:
        raise HTTPException(404, "ciudad desconocida")
    if hasta - desde > timedelta(days=12):
        raise HTTPException(400, "hasta 12 días")
    smn = _horarias([CIUDADES_SYNOP[ciudad]], desde, hasta)
    ema = _horarias(ICU_URBANAS, desde, hasta) if ciudad == "La Plata" else {}
    return {"ciudad": ciudad, "smn": [[h.isoformat(), v] for h, v in smn.items()], "ema": [[h.isoformat(), v] for h, v in ema.items()]}


def _armar_pronosticos(u, emisiones, desde, hasta):
    """Las publicaciones de pronóstico (como en el muro): cada emisión con sus
    días contra lo observado, el GFS de ese momento, reacciones, comentarios
    e insignias. emisiones: filas con ciudad, fecha_pronostico,
    publicado_por, capturado, correccion."""
    items = []
    pares = _pares(_vigentes(desde, hasta + timedelta(days=6)), desde, hasta + timedelta(days=6))
    usuarios = {f: x for x in _leer("SELECT id, nombre, firmas FROM usuario WHERE activo") for f in x["firmas"]}
    por_emision = {}
    for f in pares:
        por_emision.setdefault((f["ciudad"], f["fecha_emision"], f["pronosticador"]), []).append(f)
    objetos = [objeto_pronostico(e["ciudad"], e["fecha_pronostico"], e["publicado_por"]) for e in emisiones]
    reac = _reacciones(u, objetos)
    coment = {}
    for c in _leer("""SELECT c.id, c.objeto, c.usuario_id, us.nombre AS autor, c.creada, c.texto, c.responde_a
                      FROM comentario_pronostico c JOIN usuario us ON us.id = c.usuario_id
                      WHERE c.objeto = ANY(%s) ORDER BY c.creada""", (objetos,)):
        c["mio"] = c.pop("usuario_id") == u["id"]
        coment.setdefault(c.pop("objeto"), []).append(c)
    for e, obj in zip(emisiones, objetos):
        filas = sorted(por_emision.get((e["ciudad"], e["fecha_pronostico"], e["publicado_por"]), []), key=lambda f: f["plazo"])
        if not filas:
            continue        # todos sus días los corrigió otro: aparece la corrección
        us = usuarios.get(e["publicado_por"])
        modelo, corrida = _gfs_diario(e["ciudad"], e["capturado"])
        modelo_wrf, corrida_wrf = _wrf_diario(e["ciudad"], e["capturado"])
        items.append({"tipo": "pronostico", "corrida_gfs": corrida, "corrida_wrf": corrida_wrf, "ts": e["capturado"], "objeto": obj, "ciudad": e["ciudad"],
                      "fecha_emision": e["fecha_pronostico"], "firma": e["publicado_por"], "correccion": e["correccion"],
                      "usuario": {"id": us["id"], "nombre": us["nombre"]} if us else None,
                      "anticipado": any(f["anticipado"] for f in filas),
                      "dias": [{"fecha": f["fecha"], "plazo": f["plazo"], "tmin": f["tmin_urbana"], "tmax": f["tmax_urbana"],
                                "tmin_sub": f["tmin_suburbana"], "tmax_sub": f["tmax_suburbana"],
                                "pp": {k: f["pp"].get(k) for k in ("pron", "obs", "tipo", "desde", "obs_dia")},
                                "gfs": modelo.get(f["fecha"]), "wrf": modelo_wrf.get(f["fecha"])} for f in filas],
                      "reacciones": reac.get(obj, {"conteo": {}, "mias": [], "quienes": {}}),
                      "comentarios": coment.get(obj, [])})
        items[-1]["insignias"] = _insignias_pron(items[-1]["dias"])
    return items


@router.get("/api/yo/pronostico/placa")
def placa_pronostico(request: Request, objeto: str):
    """El JSON completo de una publicación ("pron|ciudad|fecha|firma"), tal
    cual lo armó el formulario de Pronóstico-UNLP, para redibujar su placa.
    Si hubo correcciones, la última versión."""
    requiere_usuario(request)
    if objeto.startswith("emision|"):              # del archivo de placas: una emisión exacta
        from .placas import emision_por_id
        c = emision_por_id(objeto)
        c.pop("team_password", None)
        return c
    partes = objeto.split("|")
    if len(partes) != 4 or partes[0] != "pron":
        raise HTTPException(400, "objeto inválido")
    try:
        fecha = date.fromisoformat(partes[2])
    except ValueError:
        raise HTTPException(400, "objeto inválido")
    filas = _leer("""SELECT contenido FROM pronostico_emision
                     WHERE ciudad = %s AND fecha_pronostico = %s AND publicado_por = %s
                     ORDER BY capturado DESC LIMIT 1""", (partes[1], fecha, partes[3]))
    if not filas:
        raise HTTPException(404, "No existe ese pronóstico")
    c = dict(filas[0]["contenido"])
    c.pop("team_password", None)
    return c


PROVINCIA_DIAS_ATRAS = 10        # una ciudad sin pronóstico en estos días no aparece en el mapa
CLAVES_TRAMO = ("period", "sky_condition", "precipitation_description", "probability_of_precipitation", "temperature",
                "wind_intensity", "wind_direction", "wind_gusts", "weather_icon_code")


def datos_provincia():
    """El ÚLTIMO pronóstico publicado de cada ciudad (la última versión, con
    correcciones), con sus cuatro días y la ubicación de la ciudad para el mapa.
    Lo usan la portada de Pronóstico (pública, como "Lo que pronosticamos") y el
    mapa de la reunión sinóptica: todas las ciudades a la vez, para comparar."""
    from ..ciudades import CIUDADES_COORD
    hoy = datetime.now(timezone(timedelta(hours=-3))).date()
    filas = _leer("""
        SELECT DISTINCT ON (ciudad) ciudad, fecha_pronostico, publicado_por, capturado, contenido
        FROM pronostico_emision WHERE fecha_pronostico BETWEEN %s AND %s
        ORDER BY ciudad, fecha_pronostico DESC, capturado DESC""", (hoy - timedelta(days=PROVINCIA_DIAS_ATRAS), hoy + timedelta(days=2)))
    salida = []
    for f in filas:
        if f["ciudad"] not in CIUDADES_COORD:
            continue
        c = f["contenido"] or {}
        dias = [{"fecha": d.get("date"), "temp_max": d.get("temp_max"), "temp_min": d.get("temp_min"),
                 "temp_max_suburbana": d.get("temp_max_suburban"), "temp_min_suburbana": d.get("temp_min_suburban"),
                 "descripcion": d.get("custom_description"),
                 "tramos": [{k: p.get(k) for k in CLAVES_TRAMO} for p in (d.get("period_forecasts") or [])]}
                for d in (c.get("daily_forecasts") or [])[:4]]
        lat, lon = CIUDADES_COORD[f["ciudad"]]
        salida.append({"ciudad": f["ciudad"], "lat": lat, "lon": lon, "fecha": f["fecha_pronostico"],
                       "firma": f["publicado_por"], "emision": c.get("emission_time"), "capturado": f["capturado"],
                       "objeto": f"pron|{f['ciudad']}|{f['fecha_pronostico']}|{f['publicado_por']}", "dias": dias})
    # El WRF del SMN para cada fecha: el de la corrida más nueva que la tenga (máxima y mínima calibradas).
    from ..cartas import wrf
    archivos = sorted((wrf.carpeta(ARCHIVO_DIR) / "_diarias").glob("[0-9]" * 10 + ".json"), reverse=True)[:8]
    por_ciudad = {}
    for f in archivos:
        d = wrf.leer_diarias(ARCHIVO_DIR, f.stem) or {}
        for ciudad, dias in (d.get("ciudades") or {}).items():
            for fecha, v in dias.items():
                x = por_ciudad.setdefault(ciudad, {}).setdefault(fecha, {"corrida": f.stem})
                for k in ("tmin", "tmax"):                  # el más nuevo manda; si no la trae, la de una anterior
                    if x.get(k) is None and v.get(k) is not None:
                        x[k] = v[k]
    # El ensamble del ECMWF: la probabilidad de la ventana de 9 a 9 hs que empieza ese día (corrida más nueva).
    from ..cartas import ecmwf
    ens = {}
    for f in sorted((ecmwf.carpeta(ARCHIVO_DIR) / "_puntos").glob("[0-9]" * 10 + ".json"), reverse=True)[:4]:
        d = ecmwf.leer_puntos(ARCHIVO_DIR, f.stem) or {}
        fechas = [(datetime.fromisoformat(v["desde"]) - timedelta(hours=3)).date().isoformat() for v in d.get("ventanas", [])]
        for ciudad, valores in (d.get("ciudades") or {}).items():
            for fecha, v in zip(fechas, valores):
                ens.setdefault(ciudad, {}).setdefault(fecha, {**v, "corrida": f.stem})
    for c in salida:
        c["wrf"] = por_ciudad.get(c["ciudad"], {})
        c["ecmwf"] = ens.get(c["ciudad"], {})
    return {"hoy": hoy, "ciudades": salida}


@router.get("/api/yo/pronostico/provincia")
def pronostico_provincia(request: Request):
    """El mapa de la reunión sinóptica (con usuario). Ver datos_provincia."""
    requiere_usuario(request)
    return datos_provincia()


@router.get("/api/yo/pronostico")
def un_pronostico(request: Request, objeto: str):
    """Una publicación de pronóstico ("pron|ciudad|fecha|firma"), como en el
    muro. Para mostrarla adjunta en un mensaje o en una nota compartida."""
    u = requiere_usuario(request)
    partes = objeto.split("|")
    if len(partes) != 4 or partes[0] != "pron":
        raise HTTPException(400, "objeto inválido")
    try:
        fecha = date.fromisoformat(partes[2])
    except ValueError:
        raise HTTPException(400, "objeto inválido")
    emisiones = _leer("""
        SELECT ciudad, fecha_pronostico, publicado_por, max(capturado) AS capturado, bool_or(es_correccion) AS correccion
        FROM pronostico_emision WHERE ciudad = %s AND fecha_pronostico = %s AND publicado_por = %s GROUP BY 1, 2, 3""",
                      (partes[1], fecha, partes[3]))
    items = _armar_pronosticos(u, emisiones, fecha, fecha) if emisiones else []
    if not items:
        raise HTTPException(404, "No existe ese pronóstico")
    return items[0]


@router.get("/api/yo/muro")
def muro(request: Request, hasta: date | None = None, dias: int = 7, autor_id: int | None = None, firma: str = "",
         objeto: str = ""):
    """El inicio de la red: notas compartidas (y las propias) y pronósticos
    publicados, con lo observado, de `dias` días hasta `hasta` (lo más nuevo
    primero). Con autor_id (o firma), solo lo de esa persona. Con objeto
    ("nota:5" o "pron|ciudad|fecha|firma"), solo esa publicación (al tocar un aviso)."""
    u = requiere_usuario(request)
    if objeto:
        return _muro_uno(u, objeto)
    hasta = hasta or HOY_ARG()
    dias = max(1, min(dias, 31))
    desde = hasta - timedelta(days=dias - 1)
    firmas = None
    if autor_id:
        p = _leer("SELECT firmas FROM usuario WHERE id = %s", (autor_id,))
        if not p:
            raise HTTPException(404, "usuario desconocido")
        firmas = set(p[0]["firmas"])
    elif firma:
        firmas = {firma}
    items = []
    # Notas: por el día en que se escribieron.
    if not firma:
        cond = ["(n.usuario_id = %s OR n.compartida)",
                "(n.creada AT TIME ZONE 'America/Argentina/Buenos_Aires')::date BETWEEN %s AND %s"]
        params = [u["id"], desde, hasta]
        if autor_id:
            cond.append("n.usuario_id = %s"); params.append(autor_id)
        for n in _notas_con_extras(u, cond, params, limite=300):
            items.append({"tipo": "nota", "ts": n["creada"], "nota": n})
    # Pronósticos: los publicados en el período (con sus 4 días, aunque los
    # últimos todavía no tengan observación).
    emisiones = _leer("""
        SELECT ciudad, fecha_pronostico, publicado_por, max(capturado) AS capturado, bool_or(es_correccion) AS correccion
        FROM pronostico_emision WHERE fecha_pronostico BETWEEN %s AND %s AND publicado_por IS NOT NULL
        GROUP BY 1, 2, 3""", (desde, hasta))
    if firmas is not None:
        emisiones = [e for e in emisiones if e["publicado_por"] in firmas]
    if emisiones:
        items += _armar_pronosticos(u, emisiones, desde, hasta)
    items.sort(key=lambda x: x["ts"], reverse=True)
    # ¿Hay algo más viejo? (para el botón "Ver más")
    mas_viejo = _leer("""SELECT least((SELECT min(fecha_pronostico) FROM pronostico_emision),
                                      (SELECT min(creada)::date FROM nota)) AS f""")[0]["f"]
    return {"desde": desde, "hasta": hasta, "items": items,
            "siguiente": (desde - timedelta(days=1)) if mas_viejo and mas_viejo < desde else None}



def _muro_uno(u, objeto):
    items = []
    if objeto.startswith("nota:") and objeto[5:].isdigit():
        for n in _notas_con_extras(u, ["(n.usuario_id = %s OR n.compartida)", "n.id = %s"], [u["id"], int(objeto[5:])], limite=1):
            items.append({"tipo": "nota", "ts": n["creada"], "nota": n})
    else:
        partes = objeto.split("|")
        try:
            fecha = date.fromisoformat(partes[2]) if len(partes) == 4 and partes[0] == "pron" else None
        except ValueError:
            fecha = None
        if fecha:
            emisiones = _leer("""
                SELECT ciudad, fecha_pronostico, publicado_por, max(capturado) AS capturado, bool_or(es_correccion) AS correccion
                FROM pronostico_emision WHERE ciudad = %s AND fecha_pronostico = %s AND publicado_por = %s
                GROUP BY 1, 2, 3""", (partes[1], fecha, partes[3]))
            if emisiones:
                items = _armar_pronosticos(u, emisiones, fecha, fecha)
    return {"desde": None, "hasta": None, "items": items, "siguiente": None}


@router.get("/api/yo/dia")
def panorama_del_dia(request: Request, ciudad: str, fecha: date):
    """El panorama de UN día en una ciudad: lo que se observó y lo que cada uno
    había pronosticado para ese día con 1, 2, 3 y 4 días de anticipación
    (y el GFS que había en cada momento), más las notas de ese día.
    Es la misma información que el muro (los pronósticos son del grupo),
    ordenada por fecha en vez de por publicación."""
    u = requiere_usuario(request)
    filas = [f for f in _pares(_vigentes(fecha, fecha), fecha, fecha) if f["ciudad"] == ciudad]
    capturas = {(e["fecha_pronostico"], e["publicado_por"]): e["capturado"] for e in _leer("""
        SELECT fecha_pronostico, publicado_por, max(capturado) AS capturado FROM pronostico_emision
        WHERE ciudad = %s AND fecha_pronostico BETWEEN %s AND %s GROUP BY 1, 2""", (ciudad, fecha - timedelta(days=6), fecha))}
    usuarios = {f: x for x in _leer("SELECT id, nombre, firmas FROM usuario WHERE activo") for f in x["firmas"]}
    obs, pron, gfs = {}, [], {}
    for f in sorted(filas, key=lambda f: (f["plazo"], f["pronosticador"] or "")):
        for k in ("tmin_urbana", "tmax_urbana", "tmin_suburbana", "tmax_suburbana"):
            v = f[k]["obs"] if f[k]["obs"] is not None else f[k].get("ya_conocida")
            if v is not None:
                obs[k] = v
        dia_pp = f["pp"].get("obs_dia", f["pp"]["obs"])     # el día entero (en el Día 1 se verifica desde que se publicó)
        if dia_pp is not None:
            obs["pp"] = dia_pp
        cap = capturas.get((f["fecha_emision"], f["pronosticador"]))
        modelo, corrida = _gfs_diario(ciudad, cap) if cap else ({}, None)
        g = modelo.get(fecha)
        if g and corrida and f["plazo"] not in gfs:
            gfs[f["plazo"]] = {**g, "corrida": corrida}          # el GFS que había cuando se pronosticó a ese plazo
        us = usuarios.get(f["pronosticador"])
        pron.append({"plazo": f["plazo"], "fecha_emision": f["fecha_emision"], "firma": f["pronosticador"],
                     "usuario": {"id": us["id"], "nombre": us["nombre"]} if us else None,
                     "objeto": objeto_pronostico(ciudad, f["fecha_emision"], f["pronosticador"]),
                     "tmin": f["tmin_urbana"]["pron"], "tmax": f["tmax_urbana"]["pron"],
                     "tmin_sub": f["tmin_suburbana"]["pron"], "tmax_sub": f["tmax_suburbana"]["pron"],
                     "pp": f["pp"]["pron"], "pp_tipo": f["pp"]["tipo"], "pp_obs": f["pp"]["obs"], "pp_desde": f["pp"].get("desde"),
                     "tmin_conocida": f["tmin_urbana"].get("desde"), "tmin_sub_conocida": f["tmin_suburbana"].get("desde")})
    notas = _notas_con_extras(u, ["(n.usuario_id = %s OR n.compartida)", "n.fecha_evento = %s"], [u["id"], fecha], limite=50)
    return {"ciudad": ciudad, "fecha": fecha, "observado": obs, "pronosticos": pron,
            "gfs": [{"plazo": k, **v} for k, v in sorted(gfs.items())], "notas": notas}

# ---------------------------------------------------------------------------
# Marcas sobre las series observadas (un momento o un período, con texto)
# ---------------------------------------------------------------------------
def _ambito_valido(ambito):
    tipo, _, cual = str(ambito or "").partition(":")
    if tipo == "ciudad":
        from ..ciudades import CIUDADES_COORD
        if cual in CIUDADES_COORD:
            return f"ciudad:{cual}"
    elif tipo == "estacion" and cual and _leer("SELECT 1 FROM estacion WHERE id = %s", (cual,)):
        return f"estacion:{cual}"
    raise HTTPException(400, "ámbito inválido (ciudad:<nombre> o estacion:<id>)")


def _datos_marca(datos):
    texto = str(datos.get("texto") or "").strip()
    if not 1 <= len(texto) <= 2000:
        raise HTTPException(400, "texto: de 1 a 2000 caracteres")
    desde = _ts_carta(datos.get("desde"))
    hasta = _ts_carta(datos["hasta"]) if datos.get("hasta") else None
    if hasta and hasta < desde:
        desde, hasta = hasta, desde
    if hasta and hasta - desde > timedelta(days=31):
        raise HTTPException(400, "un período de hasta 31 días")
    return texto, desde, hasta, bool(datos.get("compartida"))


_SQL_MARCAS = """SELECT m.id, m.ambito, m.desde, m.hasta, m.texto, m.compartida, m.creada,
                        us.nombre AS autor, m.usuario_id = %s AS mia
                 FROM serie_marca m JOIN usuario us ON us.id = m.usuario_id
                 WHERE (m.usuario_id = %s OR (m.compartida AND us.activo))"""


@router.get("/api/yo/marcas")
def marcas(request: Request, ambito: str, desde: str, hasta: str):
    """Las marcas de un lugar que tocan un período: las propias y las compartidas."""
    u = requiere_usuario(request)
    a, d, h = _ambito_valido(ambito), _ts_carta(desde), _ts_carta(hasta)
    return _leer(_SQL_MARCAS + " AND m.ambito = %s AND m.desde <= %s AND COALESCE(m.hasta, m.desde) >= %s ORDER BY m.desde",
                 (u["id"], u["id"], a, h, d))


@router.post("/api/yo/marcas")
async def crear_marca(request: Request):
    u = requiere_usuario(request)
    datos = await request.json()
    ambito = _ambito_valido(datos.get("ambito"))
    texto, desde, hasta, compartida = _datos_marca(datos)
    return _escribir("""INSERT INTO serie_marca (usuario_id, ambito, desde, hasta, texto, compartida)
                        VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""", (u["id"], ambito, desde, hasta, texto, compartida))[0]


@router.put("/api/yo/marcas/{marca_id}")
async def editar_marca(request: Request, marca_id: int):
    u = requiere_usuario(request)
    texto, desde, hasta, compartida = _datos_marca(await request.json())
    if not _escribir("""UPDATE serie_marca SET texto = %s, desde = %s, hasta = %s, compartida = %s
                        WHERE id = %s AND usuario_id = %s RETURNING id""", (texto, desde, hasta, compartida, marca_id, u["id"])):
        raise HTTPException(404, "no existe (o no es tuya)")
    return {"ok": True}


@router.delete("/api/yo/marcas/{marca_id}")
def borrar_marca(request: Request, marca_id: int):
    u = requiere_usuario(request)
    if not _escribir("DELETE FROM serie_marca WHERE id = %s AND usuario_id = %s RETURNING id", (marca_id, u["id"])):
        raise HTTPException(404, "no existe (o no es tuya)")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Agenda: un calendario con lo que hay en cada día (notas, dibujos, pronósticos,
# lo que pasó) y la ficha de un día con todo junto
# ---------------------------------------------------------------------------
DIA_LOCAL = "(%s AT TIME ZONE 'America/Argentina/Buenos_Aires')::date"
DIA_NOTA = "COALESCE(n.fecha_evento, " + DIA_LOCAL % "n.creada" + ")"


@router.get("/api/yo/agenda")
def agenda_del_mes(request: Request, mes: str):
    """Por día del mes (AAAA-MM): cuántas notas propias y del grupo, cuántos
    dibujos sobre cartas (propios y compartidos), cuántos pronósticos se
    publicaron, en qué ciudades llovió y qué pasó (etiquetas)."""
    u = requiere_usuario(request)
    try:
        d0 = date.fromisoformat(mes + "-01")
    except ValueError:
        raise HTTPException(400, "mes: AAAA-MM")
    d1 = (d0 + timedelta(days=32)).replace(day=1)
    dias = {}
    dia = lambda f: dias.setdefault(str(f), {"notas_mias": 0, "notas_grupo": 0, "capas_mias": 0, "capas_grupo": 0,
                                             "marcas": 0, "pronosticos": 0, "lluvia": [], "etiquetas": [], "situacion": {}})
    for f in _leer(f"""SELECT {DIA_NOTA} AS d, n.usuario_id = %s AS mia, count(*) AS n FROM nota n
                       WHERE (n.usuario_id = %s OR n.compartida) AND {DIA_NOTA} >= %s AND {DIA_NOTA} < %s GROUP BY 1, 2""",
                   (u["id"], u["id"], d0, d1)):
        dia(f["d"])["notas_mias" if f["mia"] else "notas_grupo"] += f["n"]
    for f in _leer(f"""SELECT {DIA_LOCAL % "c.ts"} AS d, c.usuario_id = %s AS mia, count(*) AS n FROM carta_capa c
                       WHERE (c.usuario_id = %s OR c.compartida) AND c.ts >= %s AND c.ts < %s GROUP BY 1, 2""",
                   (u["id"], u["id"], d0 - timedelta(days=1), d1 + timedelta(days=1))):
        if d0 <= f["d"] < d1:
            dia(f["d"])["capas_mias" if f["mia"] else "capas_grupo"] += f["n"]
    for f in _leer(f"""SELECT {DIA_LOCAL % "m.desde"} AS d, count(*) AS n FROM serie_marca m JOIN usuario us ON us.id = m.usuario_id
                       WHERE (m.usuario_id = %s OR (m.compartida AND us.activo)) AND m.desde >= %s AND m.desde < %s GROUP BY 1""",
                   (u["id"], d0 - timedelta(days=1), d1 + timedelta(days=1))):
        if d0 <= f["d"] < d1:
            dia(f["d"])["marcas"] += f["n"]
    for f in _leer("""SELECT fecha_pronostico AS d, count(DISTINCT (ciudad, publicado_por)) AS n FROM pronostico_emision
                      WHERE fecha_pronostico >= %s AND fecha_pronostico < %s GROUP BY 1""", (d0, d1)):
        dia(f["d"])["pronosticos"] = f["n"]
    try:
        for f in _leer("""SELECT fecha AS d, ciudad, elemento, categoria FROM verif_observado
                          WHERE fecha >= %s AND fecha < %s AND elemento IN ('pp', 'etiquetas') ORDER BY ciudad""", (d0, d1)):
            x = dia(f["d"])
            if f["elemento"] == "pp" and f["categoria"] == "SI":
                x["lluvia"].append(f["ciudad"])
            elif f["elemento"] == "etiquetas" and f["categoria"]:
                x["etiquetas"] += [e for e in f["categoria"].split(",") if e and e not in x["etiquetas"]]
                x["situacion"][f["ciudad"]] = [e for e in f["categoria"].split(",") if e]     # cada ciudad, las suyas
    except Exception:          # sin verificación todavía: el resto anda igual
        pass
    return {"mes": mes, "dias": dias}


@router.get("/api/yo/agenda/dia")
def agenda_del_dia(request: Request, fecha: date):
    """Todo lo de un día: las notas (propias y compartidas, del día que
    analizan o, si no dicen, del día en que se escribieron), los dibujos sobre
    las cartas de ese día, los pronósticos publicados y lo observado."""
    u = requiere_usuario(request)
    notas = _notas_con_extras(u, ["(n.usuario_id = %s OR n.compartida)", f"{DIA_NOTA} = %s"], [u["id"], fecha], limite=100)
    from .app import _cartas_productos
    productos = {p["id"]: p for p in _cartas_productos(con_pronosticos=True)}
    capas = []
    for c in _leer(f"""SELECT c.producto, c.ts, us.nombre AS autor, c.usuario_id = %s AS mia, c.compartida,
                              jsonb_array_length(c.dibujo -> 'elementos') AS elementos
                       FROM carta_capa c JOIN usuario us ON us.id = c.usuario_id
                       WHERE (c.usuario_id = %s OR (c.compartida AND us.activo)) AND {DIA_LOCAL % "c.ts"} = %s
                       ORDER BY c.ts, us.nombre""", (u["id"], u["id"], fecha)):
        base, _, corrida = c["producto"].partition("@")      # las del pronóstico GFS: "carta@corrida"
        p = productos.get(base, {"nombre": "Las 4 cartas del pronóstico"} if base == CAPA_LAS4 else {})
        extra = {}
        if corrida:
            try:
                plazo = int((c["ts"] - _clave_corrida(corrida)).total_seconds() // 3600)
                extra = {"corrida": corrida, "plazo": plazo, "base": base}
            except HTTPException:
                continue
        capas.append({**c, **extra, "nombre": p.get("nombre", c["producto"]), "nivel": p.get("nivel", "")})
    usuarios = {f: x for x in _leer("SELECT id, nombre, firmas FROM usuario WHERE activo") for f in x["firmas"]}
    pron = []
    for e in _leer("""SELECT ciudad, publicado_por, max(hora_emision) AS hora, bool_or(es_correccion) AS correccion
                      FROM pronostico_emision WHERE fecha_pronostico = %s GROUP BY 1, 2 ORDER BY 1, 2""", (fecha,)):
        us = usuarios.get(e["publicado_por"])
        pron.append({"ciudad": e["ciudad"], "firma": e["publicado_por"], "hora": e["hora"], "correccion": e["correccion"],
                     "usuario": {"id": us["id"], "nombre": us["nombre"]} if us else None,
                     "objeto": objeto_pronostico(e["ciudad"], fecha, e["publicado_por"])})
    obs = {}
    try:
        for f in _leer("""SELECT v.ciudad, v.elemento, v.valor, v.categoria, v.estacion_id, v.detalle, e.nombre AS est_nombre, e.omm
                          FROM verif_observado v LEFT JOIN estacion e ON e.id = v.estacion_id
                          WHERE v.fecha = %s AND v.elemento IN ('tmax_urbana', 'tmin_urbana', 'pp', 'etiquetas')""", (fecha,)):
            x = obs.setdefault(f["ciudad"], {})
            x[f["elemento"]] = f["categoria"] if f["elemento"] in ("pp", "etiquetas") else f["valor"]
            if f["elemento"] == "etiquetas":
                # Cada etiqueta con su evidencia y la estación de la que sale (para controlarla en Ogimet).
                from ..verificacion.etiquetas import ETIQUETAS
                d = f["detalle"] or {}
                x["situacion"] = [{"clave": k, "nombre": ETIQUETAS.get(k, k), "evidencia": (d.get("evidencias") or {}).get(k)}
                                  for k in (f["categoria"] or "").split(",") if k]
                x["no_evaluadas"] = [ETIQUETAS.get(k, k) for k in d.get("no_evaluadas") or []]
                x["estacion"] = {"id": f["estacion_id"], "nombre": f["est_nombre"], "omm": f["omm"]}
    except Exception:
        pass
    marcas_dia = _leer(_SQL_MARCAS + f" AND {DIA_LOCAL % 'm.desde'} = %s ORDER BY m.desde", (u["id"], u["id"], fecha))
    return {"fecha": fecha, "notas": notas, "capas": capas, "marcas": marcas_dia, "pronosticos": pron, "observado": obs}


# Buscar en lo anotado: notas (texto y etiquetas) y marcas de las series.
# Sin tildes y sin mayúsculas: "frio" encuentra "Frío".
_SIN_TILDES = "translate(lower({}), 'áéíóúüñ', 'aeiouun')"


def _palabras(q):
    import unicodedata
    q = unicodedata.normalize("NFKD", q.lower())
    q = "".join(c for c in q if not unicodedata.combining(c))
    return [w for w in q.replace("%", " ").replace("_", " ").split() if w][:8]


@router.get("/api/yo/buscar")
def buscar(request: Request, q: str = "", tipo: str = "todo", ciudad: str = "", desde: date | None = None,
           hasta: date | None = None, mias: bool = False):
    """Notas y marcas (propias y compartidas) que tienen TODAS las palabras de
    q, con filtros por tipo (todo, notas, marcas), ciudad, fechas y solo mías."""
    u = requiere_usuario(request)
    palabras = _palabras(q)
    if not palabras and not (ciudad or desde or hasta):
        raise HTTPException(400, "escribí algo para buscar (o elegí una ciudad o fechas)")
    salida = []
    if tipo in ("todo", "notas"):
        texto = _SIN_TILDES.format("n.texto || ' ' || array_to_string(n.etiquetas, ' ')")
        cond, params = ["(n.usuario_id = %s OR n.compartida)"], [u["id"]]
        for w in palabras:
            cond.append(f"{texto} LIKE %s"); params.append(f"%{w}%")
        if mias:
            cond.append("n.usuario_id = %s"); params.append(u["id"])
        if ciudad:
            cond.append("(n.contexto ->> 'ciudad' = %s OR " + _SIN_TILDES.format("n.texto") + " LIKE %s)")
            params += [ciudad, f"%{_palabras(ciudad)[0] if _palabras(ciudad) else ciudad}%"]
        if desde:
            cond.append(f"{DIA_NOTA} >= %s"); params.append(desde)
        if hasta:
            cond.append(f"{DIA_NOTA} <= %s"); params.append(hasta)
        for n in _leer(f"""SELECT n.id, {DIA_NOTA} AS fecha, n.tipo AS tipo_nota, n.texto, n.etiquetas, n.compartida, n.contexto,
                                  us.nombre AS autor, n.usuario_id = %s AS mia
                           FROM nota n JOIN usuario us ON us.id = n.usuario_id
                           WHERE {' AND '.join(cond)} ORDER BY 2 DESC, n.id DESC LIMIT 80""", [u["id"]] + params):
            salida.append({"tipo": "nota", **n, "lugar": (n.pop("contexto") or {}).get("ciudad")})
    if tipo in ("todo", "marcas"):
        cond, params = ["(m.usuario_id = %s OR (m.compartida AND us.activo))"], [u["id"]]
        for w in palabras:
            cond.append(_SIN_TILDES.format("m.texto") + " LIKE %s"); params.append(f"%{w}%")
        if mias:
            cond.append("m.usuario_id = %s"); params.append(u["id"])
        if ciudad:
            cond.append("m.ambito = %s"); params.append(f"ciudad:{ciudad}")
        dia = DIA_LOCAL % "m.desde"
        if desde:
            cond.append(f"{dia} >= %s"); params.append(desde)
        if hasta:
            cond.append(f"{dia} <= %s"); params.append(hasta)
        for m in _leer(f"""SELECT m.id, {dia} AS fecha, m.desde, m.hasta, m.texto, m.compartida, m.ambito,
                                  us.nombre AS autor, m.usuario_id = %s AS mia
                           FROM serie_marca m JOIN usuario us ON us.id = m.usuario_id
                           WHERE {' AND '.join(cond)} ORDER BY m.desde DESC LIMIT 80""", [u["id"]] + params):
            salida.append({"tipo": "marca", **m, "lugar": m["ambito"].split(":", 1)[1]})
    salida.sort(key=lambda x: (x["fecha"], x["tipo"] == "nota"), reverse=True)
    return {"resultados": salida[:120], "palabras": palabras}


ARCHIVO_DIR = os.environ.get("ARCHIVO_DIR", "/archivo")


def _miniatura(c):
    """La imagen de la carta donde se escribió la nota (para el muro), o None:
    la carta de análisis (su miniatura, o la imagen) o la del pronóstico GFS."""
    from ..cartas import archivo, pronostico
    try:
        if c.get("seccion") == "gfs" and c.get("carta") and c.get("corrida"):
            nombre = f"{c['carta']}_{c['corrida']}_f{int(c['plazo']):03d}.png"
            ruta = pronostico.carpeta(ARCHIVO_DIR, c["carta"]) / nombre
            return f"/cartas-img/{pronostico.CARPETA}/{c['carta']}/{nombre}" if ruta.exists() else None
        if c.get("ts"):
            exacta = datetime.fromisoformat(str(c["ts"]).replace("Z", "+00:00")).replace(minute=0, second=0, microsecond=0)
            ts = exacta.replace(hour=exacta.hour - exacta.hour % 6)
            raiz = Path(ARCHIVO_DIR) / "cartas"
            # Primero la carta de la nota a su hora exacta (el bot elige una que existe), después la sinóptica.
            for producto, ts in [(c.get("producto"), exacta), (c.get("producto"), ts), ("gfs_ana_mslp_jet", ts), ("bentley_mslp_jet", ts)]:
                if not producto:
                    continue
                m = archivo.ruta_miniatura(ARCHIVO_DIR, producto, ts)
                if m.exists():
                    return "/cartas-img/" + m.relative_to(raiz).as_posix()
                base = archivo.ruta(ARCHIVO_DIR, producto, ts)
                for ext in ("png", "jpg", "gif"):
                    if base.with_suffix(f".{ext}").exists():
                        return "/cartas-img/" + base.with_suffix(f".{ext}").relative_to(raiz).as_posix()
    except (ValueError, TypeError, KeyError):
        return None
    return None


@router.post("/api/yo/notas")
async def nueva_nota(request: Request):
    u = requiere_usuario(request)
    datos = await request.json()
    tipo, texto, etiquetas, compartida, contexto, fecha = _limpiar_nota(datos)
    imagen = _preparar_imagen(datos)          # antes: que una imagen mala no deje la nota a medias
    fila = _escribir("""
        INSERT INTO nota (usuario_id, tipo, texto, etiquetas, compartida, contexto, fecha_evento)
        VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                     (u["id"], tipo, texto, etiquetas, compartida, Jsonb(contexto), fecha))[0]
    _guardar_imagen(fila["id"], imagen)
    return fila


@router.put("/api/yo/notas/{nota_id}")
async def editar_nota(nota_id: int, request: Request):
    u = requiere_usuario(request)
    datos = await request.json()
    tipo, texto, etiquetas, compartida, contexto, fecha = _limpiar_nota(datos)
    imagen = _preparar_imagen(datos)
    filas = _escribir("""
        UPDATE nota SET tipo = %s, texto = %s, etiquetas = %s, compartida = %s, contexto = %s, fecha_evento = %s,
                        actualizada = now()
        WHERE id = %s AND usuario_id = %s RETURNING id""",
                      (tipo, texto, etiquetas, compartida, Jsonb(contexto), fecha, nota_id, u["id"]))
    if not filas:
        raise HTTPException(404, "No existe o no es tuya")
    _guardar_imagen(nota_id, imagen)
    return filas[0]


@router.get("/api/yo/notas/mapa")
def notas_en_el_mapa(request: Request, desde: datetime, hasta: datetime):
    """Las notas CON UBICACIÓN que la persona puede ver (las suyas y las
    compartidas) cuya hora (la de "visto", o la de la nota) cae entre desde y
    hasta: se dibujan sobre las cartas y el satélite de esa hora."""
    u = requiere_usuario(request)
    desde, hasta = (t if t.tzinfo else t.replace(tzinfo=timezone.utc) for t in (desde, hasta))
    if hasta < desde or hasta - desde > timedelta(days=3):
        raise HTTPException(400, "Rango inválido (hasta 3 días)")
    # Por la hora en que SE VIO (no la de escribirla: se suele contar después).
    # "visto" se guarda siempre validado (_limpiar_ubicacion), así que el ::timestamptz no falla.
    filas = _leer("""
        SELECT * FROM (
          SELECT n.id, n.usuario_id, us.nombre AS autor, n.tipo, n.texto, n.contexto, n.compartida,
                 (ni.nota_id IS NOT NULL) AS con_imagen,
                 coalesce((n.contexto ->> 'visto')::timestamptz, n.creada) AS cuando
          FROM nota n JOIN usuario us ON us.id = n.usuario_id LEFT JOIN nota_imagen ni ON ni.nota_id = n.id
          WHERE (n.usuario_id = %s OR n.compartida) AND n.contexto ? 'lat' AND n.contexto ? 'lon') x
        WHERE cuando BETWEEN %s AND %s ORDER BY cuando LIMIT 500""", (u["id"], desde, hasta))
    return [{"id": f["id"], "autor": f["autor"], "autor_id": f["usuario_id"], "mia": f["usuario_id"] == u["id"],
             "tipo": f["tipo"], "texto": f["texto"][:3000], "lat": f["contexto"]["lat"], "lon": f["contexto"]["lon"],
             "cuando": f["cuando"], "compartida": f["compartida"], "con_imagen": f["con_imagen"]} for f in filas]


@router.get("/api/yo/notas/{nota_id}/imagen")
def imagen_nota(nota_id: int, request: Request):
    """La imagen pegada a la nota: solo para quien puede ver la nota."""
    u = requiere_usuario(request)
    filas = _leer("""SELECT ni.datos FROM nota_imagen ni JOIN nota n ON n.id = ni.nota_id
                     WHERE ni.nota_id = %s AND (n.compartida OR n.usuario_id = %s OR %s)""",
                  (nota_id, u["id"], u["rol"] == "admin"))
    if not filas:
        raise HTTPException(404, "No existe o no la podés ver")
    return Response(bytes(filas[0]["datos"]), media_type="image/webp",
                    headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})


@router.put("/api/yo/notas/{nota_id}/reunion")
async def tratar_en_reunion(nota_id: int, request: Request):
    """Mover una pregunta en el tablero de la reunión: estado "propuesta",
    "discusion" (la que se está tratando) o "tratada" (con la conclusión).
    Lo puede hacer quien la escribió o un coordinador. (Compatible con el
    formato viejo: {"tratada": true}.)"""
    u = requiere_usuario(request)
    datos = await request.json()
    estado = datos.get("estado") or ("tratada" if datos.get("tratada") else "propuesta")
    if estado not in ("propuesta", "discusion", "tratada"):
        raise HTTPException(400, "estado: propuesta, discusion o tratada")
    respuesta = str(datos.get("respuesta") or "").strip()[:5000] or None
    tratada = estado == "tratada"
    filas = _escribir("""
        UPDATE nota SET estado = %s, tratada = %s, respuesta = CASE WHEN %s THEN %s ELSE respuesta END,
                        tratada_por = CASE WHEN %s THEN %s ELSE tratada_por END
        WHERE id = %s AND compartida AND (usuario_id = %s OR %s) RETURNING id""",
                      (estado, tratada, tratada, respuesta, tratada, u["id"], nota_id, u["id"], es_coordinador(u)))
    if not filas:
        raise HTTPException(404, "No existe, no es compartida o no la podés modificar")
    if tratada:
        from . import avisos
        avisos.notificar(avisos.dueño_de(f"nota:{nota_id}"), "reunion", f"reunion:{nota_id}", {"objeto": f"nota:{nota_id}"},
                         u["id"], respuesta or "")
    return filas[0]


@router.post("/api/yo/notas/{nota_id}/comentarios")
async def comentar(nota_id: int, request: Request):
    """Comentar una nota compartida (o una propia)."""
    u = requiere_usuario(request)
    datos = await request.json()
    texto = str(datos.get("texto") or "").strip()
    if not 1 <= len(texto) <= 2000:
        raise HTTPException(400, "El comentario tiene que tener entre 1 y 2.000 caracteres")
    if not _leer("SELECT 1 FROM nota WHERE id = %s AND (compartida OR usuario_id = %s OR %s)",
                 (nota_id, u["id"], u["rol"] == "admin")):
        raise HTTPException(404, "No existe o no la podés ver")
    responde = _responde_a(datos, "SELECT 1 FROM nota_comentario WHERE id = %s AND nota_id = %s", nota_id)
    fila = _escribir("INSERT INTO nota_comentario (nota_id, usuario_id, texto, responde_a) VALUES (%s, %s, %s, %s) RETURNING id",
                     (nota_id, u["id"], texto, responde))[0]
    _avisar_comentario(u, f"nota:{nota_id}", texto, responde, "SELECT usuario_id FROM nota_comentario WHERE id = %s")
    return fila


def _avisar_comentario(u, objeto, texto, responde, sql_autor):
    """Avisa al autor de la nota o del pronóstico y, si es una respuesta, al
    autor del comentario respondido (una sola vez si es la misma persona)."""
    from . import avisos
    dueño = avisos.dueño_de(objeto)
    respondido = None
    if responde:
        f = _leer(sql_autor, (responde,))
        respondido = f[0]["usuario_id"] if f else None
    if respondido and respondido != dueño:
        avisos.notificar(respondido, "respuesta", f"resp:{objeto}", {"objeto": objeto}, u["id"], texto)
    avisos.notificar(dueño, "comentario", f"coment:{objeto}", {"objeto": objeto}, u["id"], texto)


def _responde_a(datos, sql, dueño):
    """El comentario al que responde (tiene que ser del mismo hilo) o None."""
    r = datos.get("responde_a")
    if r in (None, ""):
        return None
    if not isinstance(r, int) or not _leer(sql, (r, dueño)):
        raise HTTPException(400, "responde_a: ese comentario no es de este hilo")
    return r


@router.delete("/api/yo/comentarios/{comentario_id}")
def borrar_comentario(comentario_id: int, request: Request):
    u = requiere_usuario(request)
    if not _escribir("DELETE FROM nota_comentario WHERE id = %s AND (usuario_id = %s OR %s) RETURNING id",
                     (comentario_id, u["id"], u["rol"] == "admin")):
        raise HTTPException(404, "No existe o no es tuyo")
    return {"ok": True}


@router.delete("/api/yo/notas/{nota_id}")
def borrar_nota(nota_id: int, request: Request):
    u = requiere_usuario(request)
    filas = _escribir("DELETE FROM nota WHERE id = %s AND (usuario_id = %s OR %s) RETURNING id",
                      (nota_id, u["id"], u["rol"] == "admin"))
    if not filas:
        raise HTTPException(404, "No existe o no es tuya")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Capas de análisis sobre las cartas: una por persona, privada o compartida
# ---------------------------------------------------------------------------
def _ts_carta(ts):
    try:
        t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(400, "ts inválido")
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


CAPA_LAS4 = "gfs_pro_las4"


def _producto_capa(producto, t):
    """La carta de una capa. Las de análisis: su id. Las del PRONÓSTICO GFS:
    "gfs_pro_mslp_jet@AAAAMMDDHH" (la carta y la corrida), y t es la hora
    válida, que tiene que ser un plazo de esa corrida (+0 a +384 h, cada 6 h)."""
    from .app import _cartas_productos, _producto_valido
    if "@" not in producto:
        _producto_valido(producto)
        return
    base, _, clave = producto.partition("@")
    # "gfs_pro_las4": la capa común a las cuatro cartas del pronóstico (comparten el mapa).
    if base != CAPA_LAS4 and base not in {p["id"] for p in _cartas_productos(con_pronosticos=True) if p["fuente"] == "gfs_pronostico"}:
        raise HTTPException(404, "carta desconocida")
    horas = (t - _clave_corrida(clave)).total_seconds() / 3600
    if not (0 <= horas <= 384 and horas % 6 == 0):
        raise HTTPException(400, "esa hora no es un plazo de esa corrida")


@router.get("/api/yo/capas")
def capas_de_la_hora(request: Request, ts: str):
    """Las capas de una hora (todas las cartas): la propia (privada o no) y las
    que los demás compartieron, con el nombre de quien la hizo."""
    u = requiere_usuario(request)
    t = _ts_carta(ts)
    filas = _leer("""SELECT c.producto, c.usuario_id, us.nombre AS autor, c.compartida, c.dibujo, c.actualizado
                     FROM carta_capa c JOIN usuario us ON us.id = c.usuario_id
                     WHERE c.ts = %s AND (c.usuario_id = %s OR (c.compartida AND us.activo))
                     ORDER BY us.nombre""", (t, u["id"]))
    for f in filas:
        f["mia"] = f.pop("usuario_id") == u["id"]
    return {"ts": t, "capas": filas}


@router.put("/api/yo/capa")
async def guardar_capa(request: Request, producto: str, ts: str):
    """Guarda la capa propia de una carta y hora: {"dibujo": {...}, "compartida": bool}.
    Si queda vacía, se borra. Anda también en la copia pública (es de cada cuenta)."""
    from .app import _validar_dibujo
    u = requiere_usuario(request)
    t = _ts_carta(ts)
    _producto_capa(producto, t)
    datos = await request.json()
    import json
    if len(json.dumps(datos.get("dibujo") or {})) > 400_000:
        raise HTTPException(400, "el dibujo es demasiado grande")
    d = _validar_dibujo(datos.get("dibujo") or {})
    compartida = bool(datos.get("compartida"))
    if not d["elementos"]:
        _escribir("DELETE FROM carta_capa WHERE usuario_id = %s AND producto = %s AND ts = %s", (u["id"], producto, t))
        return {"ok": True, "elementos": 0}
    _escribir("""INSERT INTO carta_capa (usuario_id, producto, ts, dibujo, compartida) VALUES (%s, %s, %s, %s, %s)
                 ON CONFLICT (usuario_id, producto, ts) DO UPDATE
                 SET dibujo = EXCLUDED.dibujo, compartida = EXCLUDED.compartida, actualizado = now()""",
              (u["id"], producto, t, Jsonb(d), compartida))
    return {"ok": True, "elementos": len(d["elementos"]), "compartida": compartida}


# ---------------------------------------------------------------------------
# Calibración compartida de las cartas sin coordenadas
# ---------------------------------------------------------------------------
@router.put("/api/yo/calibracion")
async def guardar_calibracion(request: Request):
    """La calibración que alguien hizo en el visor (lugares conocidos) queda
    para todos. Solo números: dos rectas (ax, bx, ay, by) y los puntos usados."""
    import math
    u = requiere_usuario(request)
    datos = await request.json()
    producto = str(datos.get("producto") or "")[:80]
    g = datos.get("georef") or {}
    if not producto or not producto.replace("_", "").isalnum():
        raise HTTPException(400, "producto inválido")
    try:
        limpio = {k: float(g[k]) for k in ("ax", "bx", "ay", "by")}
        if not all(math.isfinite(v) for v in limpio.values()) or not limpio["ax"] or not limpio["ay"]:
            raise ValueError
        error = float(g.get("error_km") or 0)
        puntos = [{"p": [float(c["p"][0]), float(c["p"][1])], "ll": [float(c["ll"][0]), float(c["ll"][1])],
                   "nombre": str(c.get("nombre") or "")[:60], "alto": float(c.get("alto") or 0)}
                  for c in (g.get("puntos") or [])[:40]]
    except (KeyError, TypeError, ValueError, IndexError):
        raise HTTPException(400, "calibración inválida")
    if g.get("y") not in ("lat", "merc") or len(puntos) < 2:
        raise HTTPException(400, "calibración inválida (hacen falta al menos 2 lugares)")
    georef = {"tipo": "lineal", **limpio, "y": g["y"], "error_km": round(error, 1), "puntos": puntos}
    _escribir("""INSERT INTO carta_calibracion (producto, georef, por, actualizada) VALUES (%s, %s, %s, now())
                 ON CONFLICT (producto) DO UPDATE SET georef = EXCLUDED.georef, por = EXCLUDED.por, actualizada = now()""",
              (producto, Jsonb(georef), u["nombre"]))
    return {"ok": True}


@router.delete("/api/yo/calibracion/{producto}")
def borrar_calibracion(request: Request, producto: str):
    requiere_usuario(request)
    _escribir("DELETE FROM carta_calibracion WHERE producto = %s", (producto,))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Mensajes: chats privados, grupales y "dudas y sugerencias" a los admins
# ---------------------------------------------------------------------------
MAX_MENSAJE = 4000
MAX_MIEMBROS = 60


def _miembro(u, cid):
    if not _leer("SELECT 1 FROM conversacion_miembro WHERE conversacion_id = %s AND usuario_id = %s", (cid, u["id"])):
        raise HTTPException(404, "No existe o no sos parte de esa conversación")


@router.get("/api/yo/chats")
def chats(request: Request):
    """Mis conversaciones: con quiénes, el último mensaje y cuántos no leí."""
    u = requiere_usuario(request)
    convs = _leer("""
        SELECT c.id, c.tipo, c.nombre, c.creada, m.leido_hasta,
               (SELECT count(*) FROM mensaje x WHERE x.conversacion_id = c.id AND x.id > m.leido_hasta
                  AND x.usuario_id IS DISTINCT FROM %s) AS no_leidos,
               (SELECT row_to_json(y) FROM (SELECT x.id, x.texto, x.adjunto IS NOT NULL AS adjunto, x.creado, us.nombre AS autor
                  FROM mensaje x LEFT JOIN usuario us ON us.id = x.usuario_id WHERE x.conversacion_id = c.id
                  ORDER BY x.id DESC LIMIT 1) y) AS ultimo
        FROM conversacion c JOIN conversacion_miembro m ON m.conversacion_id = c.id AND m.usuario_id = %s""", (u["id"], u["id"]))
    miembros = {}
    if convs:
        for r in _leer("""SELECT cm.conversacion_id, us.id, us.nombre FROM conversacion_miembro cm JOIN usuario us ON us.id = cm.usuario_id
                          WHERE cm.conversacion_id = ANY(%s) ORDER BY us.nombre""", ([c["id"] for c in convs],)):
            miembros.setdefault(r["conversacion_id"], []).append({"id": r["id"], "nombre": r["nombre"]})
    for c in convs:
        c["miembros"] = miembros.get(c["id"], [])
    convs.sort(key=lambda c: (c["ultimo"] or {}).get("creado") or c["creada"].isoformat(), reverse=True)
    return convs


@router.post("/api/yo/chats")
async def nuevo_chat(request: Request):
    """Una conversación nueva. Con una sola persona y sin nombre es privada (si
    ya existe una entre los dos, devuelve esa). Con más, o con nombre, grupal."""
    u = requiere_usuario(request)
    datos = await request.json()
    try:
        otros = sorted({int(x) for x in (datos.get("miembros") or [])} - {u["id"]})
    except (TypeError, ValueError):
        raise HTTPException(400, "miembros inválidos")
    nombre = str(datos.get("nombre") or "").strip()[:60] or None
    if not otros or len(otros) > MAX_MIEMBROS:
        raise HTTPException(400, f"Elegí de 1 a {MAX_MIEMBROS} personas")
    validos = {r["id"] for r in _leer("SELECT id FROM usuario WHERE id = ANY(%s) AND activo AND email NOT LIKE '%%@local'", (otros,))}
    if validos != set(otros):
        raise HTTPException(400, "Alguna de esas personas no existe")
    if len(otros) == 1 and not nombre:
        ya = _leer("""SELECT c.id FROM conversacion c WHERE c.tipo = 'privada'
                        AND (SELECT array_agg(usuario_id ORDER BY usuario_id) FROM conversacion_miembro WHERE conversacion_id = c.id) = %s::int[]""",
                   (sorted([u["id"], otros[0]]),))
        if ya:
            return {"id": ya[0]["id"]}
    tipo = "privada" if len(otros) == 1 and not nombre else "grupo"
    cid = _escribir("INSERT INTO conversacion (tipo, nombre, creada_por) VALUES (%s, %s, %s) RETURNING id",
                    (tipo, nombre, u["id"]))[0]["id"]
    for uid in [u["id"], *otros]:
        _escribir("INSERT INTO conversacion_miembro (conversacion_id, usuario_id) VALUES (%s, %s)", (cid, uid))
    return {"id": cid}


@router.post("/api/yo/chats/soporte")
def chat_soporte(request: Request):
    """"Dudas y sugerencias": la conversación de esta persona con los
    administradores (una sola por persona; los admins nuevos se suman solos)."""
    u = requiere_usuario(request)
    admins = [r["id"] for r in _leer("SELECT id FROM usuario WHERE rol = 'admin' AND activo AND email NOT LIKE '%%@local'")]
    if not admins:
        raise HTTPException(400, "Todavía no hay administradores")
    ya = _leer("SELECT id FROM conversacion WHERE tipo = 'soporte' AND creada_por = %s", (u["id"],))
    cid = ya[0]["id"] if ya else _escribir(
        "INSERT INTO conversacion (tipo, nombre, creada_por) VALUES ('soporte', %s, %s) RETURNING id",
        (f"Dudas y sugerencias · {u['nombre']}", u["id"]))[0]["id"]
    for uid in {u["id"], *admins}:
        _escribir("INSERT INTO conversacion_miembro (conversacion_id, usuario_id) VALUES (%s, %s) ON CONFLICT DO NOTHING", (cid, uid))
    return {"id": cid}


@router.get("/api/yo/chats/{cid}/mensajes")
def mensajes(request: Request, cid: int, desde: int = 0):
    """Los mensajes (los últimos 300, o los posteriores a `desde`). Los marca como leídos."""
    u = requiere_usuario(request)
    _miembro(u, cid)
    filas = _leer(f"""
        SELECT * FROM (SELECT m.id, m.usuario_id, us.nombre AS autor, m.creado, m.texto, m.adjunto, m.compartido_nota
                       FROM mensaje m LEFT JOIN usuario us ON us.id = m.usuario_id
                       WHERE m.conversacion_id = %s AND m.id > %s ORDER BY m.id DESC LIMIT 300) x ORDER BY id""", (cid, desde))
    for f in filas:
        f["mio"] = f["usuario_id"] == u["id"]
    if filas:
        _escribir("UPDATE conversacion_miembro SET leido_hasta = greatest(leido_hasta, %s) WHERE conversacion_id = %s AND usuario_id = %s",
                  (filas[-1]["id"], cid, u["id"]))
        from . import avisos
        avisos.leer_chat(u["id"], cid)
    return filas


@router.post("/api/yo/chats/{cid}/mensajes")
async def mandar_mensaje(request: Request, cid: int):
    """Un mensaje: texto y/o un pronóstico publicado adjunto."""
    u = requiere_usuario(request)
    _miembro(u, cid)
    datos = await request.json()
    texto = str(datos.get("texto") or "").strip()
    adjunto = str(datos.get("adjunto") or "").strip()[:300] or None
    if len(texto) > MAX_MENSAJE:
        raise HTTPException(400, f"El mensaje es muy largo (hasta {MAX_MENSAJE} caracteres)")
    if adjunto and not (adjunto.startswith("pron|") and _existe_objeto(u, adjunto)):
        raise HTTPException(400, "Ese pronóstico no existe")
    if not texto and not adjunto:
        raise HTTPException(400, "Mensaje vacío")
    mid = _escribir("INSERT INTO mensaje (conversacion_id, usuario_id, texto, adjunto) VALUES (%s, %s, %s, %s) RETURNING id",
                    (cid, u["id"], texto, adjunto))[0]["id"]
    _escribir("UPDATE conversacion_miembro SET leido_hasta = %s WHERE conversacion_id = %s AND usuario_id = %s", (mid, cid, u["id"]))
    from . import avisos
    conv = _leer("SELECT tipo, nombre FROM conversacion WHERE id = %s", (cid,))[0]
    enlace = {"chat": cid, "nombre": conv["nombre"] if conv["tipo"] != "privada" else None}
    for m in _leer("SELECT usuario_id FROM conversacion_miembro WHERE conversacion_id = %s AND usuario_id <> %s", (cid, u["id"])):
        avisos.notificar(m["usuario_id"], "mensaje", f"chat:{cid}", enlace, u["id"], texto or "🌡️ un pronóstico")
    return {"id": mid}


@router.post("/api/yo/chats/mensajes/{mid}/compartir")
def compartir_mensaje(request: Request, mid: int):
    """Pasa un mensaje PROPIO al Inicio, como nota compartida (con el
    pronóstico adjunto, si tiene). Solo el autor: lo que otro escribió en
    privado no se publica sin que esa persona lo decida."""
    u = requiere_usuario(request)
    filas = _leer("SELECT texto, adjunto, compartido_nota FROM mensaje WHERE id = %s AND usuario_id = %s", (mid, u["id"]))
    if not filas:
        raise HTTPException(404, "Solo se pueden compartir los mensajes propios")
    m = filas[0]
    if m["compartido_nota"]:
        return {"nota": m["compartido_nota"]}
    contexto = {"pron": m["adjunto"]} if m["adjunto"] else {}
    nid = _escribir("""INSERT INTO nota (usuario_id, tipo, texto, compartida, fecha_evento, contexto)
                       VALUES (%s, 'vi', %s, true, %s, %s) RETURNING id""",
                    (u["id"], m["texto"] or "Comparto este pronóstico.", HOY_ARG(), Jsonb(contexto)))[0]["id"]
    _escribir("UPDATE mensaje SET compartido_nota = %s WHERE id = %s", (nid, mid))
    return {"nota": nid}


# ---------------------------------------------------------------------------
# Administración (solo rol admin): parámetros de la verificación y la base
# ---------------------------------------------------------------------------
CODIGO_VERIFICACION = ("observado.py", "pronostico.py", "puntajes.py", "etiquetas.py", "ajustes.py")
# Columnas que no se muestran nunca (huellas de contraseñas y sesiones).
COLUMNAS_OCULTAS = {("usuario", "clave"), ("sesion", "huella"), ("visita_sal", "sal"), ("push_clave", "privada"),
                    ("push_suscripcion", "auth"), ("push_suscripcion", "p256dh")}
FILAS_POR_PAGINA = 100


def requiere_admin(request):
    u = requiere_usuario(request)
    if u["rol"] != "admin":
        raise HTTPException(403, "Solo administradores")
    return u


def requiere_coordinador(request):
    u = requiere_usuario(request)
    if not es_coordinador(u):
        raise HTTPException(403, "Solo coordinadores y administradores")
    return u


def registrar_visita(request: Request):
    """Una visita por persona, por día y por copia (la página la anuncia al
    cargar, con /api/modo). Sin cuenta, se cuenta igual, con una huella de la IP
    que no se puede revertir; con cuenta, además quién es."""
    try:
        hoy = datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=-3))).date()
        sal = _leer("SELECT sal FROM visita_sal WHERE dia = %s", (hoy,))
        if not sal:                      # una sal nueva cada día: no se puede seguir a nadie entre días
            _escribir("INSERT INTO visita_sal (dia, sal) VALUES (%s, %s) ON CONFLICT (dia) DO NOTHING", (hoy, secrets.token_hex(16)))
            _escribir("DELETE FROM visita_sal WHERE dia < %s", (hoy - timedelta(days=1),))   # la vieja ya no sirve: se borra
            sal = _leer("SELECT sal FROM visita_sal WHERE dia = %s", (hoy,))
        ip = request.client.host if request.client else ""
        huella = hashlib.sha256(f"{sal[0]['sal']}|{ip}|{request.headers.get('user-agent', '')}".encode()).hexdigest()[:24]
        u = usuario_actual(request)
        _escribir("""INSERT INTO visita (dia, copia, huella, usuario_id, aparato) VALUES (%s, %s, %s, %s, %s)
                     ON CONFLICT (dia, copia, huella) DO UPDATE SET usuario_id = COALESCE(EXCLUDED.usuario_id, visita.usuario_id)""",
                  (hoy, os.environ.get("WEB_MODO", "completo"), huella, u["id"] if u else None,
                   _dispositivo(request.headers.get("user-agent"))))
        if secrets.randbelow(200) == 0:  # de vez en cuando, lo de hace más de 400 días se borra
            _escribir("DELETE FROM visita WHERE dia < now() - interval '400 days'")
    except Exception as ex:              # contar visitas nunca puede romper la página
        logging.getLogger(__name__).debug("visita: %s", ex)


def _dispositivo(agente):
    """'Mozilla/5.0 (Linux; Android 13; …) Chrome/…' -> 'Android · Chrome'."""
    a = agente or ""
    so = next((n for k, n in (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Windows", "Windows"),
                              ("Mac OS", "Mac"), ("CrOS", "Chromebook"), ("Linux", "Linux")) if k in a), "?")
    nav = next((n for k, n in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
                               ("Safari/", "Safari")) if k in a), "?")
    return f"{so} · {nav}"


# Seguimiento de celdas de tormenta con rayos del GLM (cartas/celdas_glm.py):
# EXPERIMENTAL, solo COORDINADORES y ADMINISTRADORES. A pedido: baja los rayos del período, agrupa,
# sigue las celdas y calcula su velocidad. Se guarda en ARCHIVO_DIR/privado
# (fuera de /cartas-img, que es público).
@router.get("/api/yo/admin/celdas-glm")
def admin_celdas_glm(request: Request, dia: date | None = None):
    """El estado y los análisis guardados: los últimos 30, o los de un día
    (hora argentina) con ?dia=AAAA-MM-DD (Verificación → ⚡ el caso del día)."""
    requiere_coordinador(request)
    from ..cartas import celdas_glm
    return {"estado": celdas_glm.estado(), "analisis": celdas_glm.listar(ARCHIVO_DIR, dia)}


@router.post("/api/yo/admin/celdas-glm")
async def admin_celdas_glm_lanzar(request: Request):
    """{"hasta": ISO (UTC) o null = ahora, "minutos": 30 a 180}"""
    requiere_coordinador(request)
    from ..cartas import celdas_glm
    from ..ingesta.base import sesion_http
    d = await request.json()
    try:
        minutos = int(d.get("minutos") or 60)
        hasta = datetime.fromisoformat(d["hasta"].replace("Z", "+00:00")) if d.get("hasta") else None
    except (TypeError, ValueError, AttributeError):
        raise HTTPException(400, "Fecha u horas inválidas")
    if not 30 <= minutos <= 180:
        raise HTTPException(400, "El período va de 30 a 180 minutos")
    ahora = datetime.now(timezone.utc)
    # El GLM tarda un par de minutos en estar en el bucket.
    hasta = min((hasta or ahora).astimezone(timezone.utc), ahora - timedelta(minutes=3)).replace(second=0, microsecond=0)
    if os.environ.get("WEB_MODO") == "cartas":            # la copia pública monta todo en solo lectura
        raise HTTPException(403, "Desde la copia pública no se corren análisis: entrá por la completa "
                                 "(por Tailscale, puerto 8080). Los ya hechos sí se ven acá.")
    if not celdas_glm.se_puede_guardar(ARCHIVO_DIR):
        raise HTTPException(503, "No se puede guardar en ARCHIVO_DIR/privado: falta montar esa carpeta con escritura "
                                 "en el contenedor web (ver docs/07-cuentas.md, «Celdas GLM»)")
    clave = celdas_glm.lanzar(ARCHIVO_DIR, hasta, minutos, sesion_http)
    if clave is None:
        raise HTTPException(409, "Ya hay un análisis corriendo: esperá a que termine")
    return {"clave": clave}


@router.get("/api/yo/admin/celdas-glm/{clave}")
def admin_celdas_glm_ver(request: Request, clave: str):
    requiere_coordinador(request)
    from ..cartas import celdas_glm
    d = celdas_glm.leer(ARCHIVO_DIR, clave)
    if d is None:
        raise HTTPException(404, "No existe ese análisis")
    return d


@router.get("/api/yo/admin/actividad")
def admin_actividad(request: Request):
    """Quién usa la página (solo administradores): por persona, el último uso,
    el último ingreso, las sesiones abiertas y desde qué aparatos; lo publicado
    y anotado en los últimos 30 días; y los intentos de ingreso fallidos de la
    última semana. No hay registro de cada pedido: el detalle está en los logs
    del contenedor web (docker compose logs web)."""
    requiere_admin(request)
    personas = _leer("""
        SELECT u.id, u.nombre, u.rol, u.activo, u.firmas,
               max(s.ultimo_uso) AS ultimo_uso, max(s.creada) AS ultimo_ingreso,
               count(s.huella) FILTER (WHERE s.expira > now()) AS sesiones,
               array_remove(array_agg(DISTINCT s.agente) FILTER (WHERE s.expira > now()), NULL) AS agentes,
               array_remove(array_agg(DISTINCT s.ultima_copia), NULL) AS copias,
               (SELECT count(*) FROM nota n WHERE n.usuario_id = u.id AND n.creada > now() - interval '30 days') AS notas_30d,
               (SELECT count(*) FROM mensaje m WHERE m.usuario_id = u.id AND m.creado > now() - interval '30 days') AS mensajes_30d
        FROM usuario u LEFT JOIN sesion s ON s.usuario_id = u.id
        GROUP BY u.id ORDER BY max(s.ultimo_uso) DESC NULLS LAST, u.nombre""")
    pron = {}
    try:
        for f in _leer("""SELECT publicado_por, count(DISTINCT (ciudad, fecha_pronostico)) AS n FROM pronostico_emision
                          WHERE capturado > now() - interval '30 days' GROUP BY 1"""):
            pron[f["publicado_por"]] = f["n"]
    except Exception:
        pass
    salida = [{"id": p["id"], "nombre": p["nombre"], "rol": p["rol"], "activo": p["activo"],
               "ultimo_uso": p["ultimo_uso"], "ultimo_ingreso": p["ultimo_ingreso"], "sesiones": p["sesiones"],
               "dispositivos": sorted({_dispositivo(a) for a in (p["agentes"] or [])}),
               "copias": sorted(p["copias"] or []),
               "notas_30d": p["notas_30d"], "mensajes_30d": p["mensajes_30d"],
               "pronosticos_30d": sum(pron.get(f, 0) for f in (p["firmas"] or []))} for p in personas]
    fallidos = _leer("""SELECT email, count(*) AS n, max(ts) AS ultimo FROM ingreso_fallido
                        WHERE ts > now() - interval '7 days' GROUP BY email ORDER BY n DESC LIMIT 20""")
    # Visitas de los últimos 14 días por copia: personas distintas en el día, con y sin cuenta.
    visitas = _leer("""SELECT v.dia, v.copia, count(*) AS total, count(*) FILTER (WHERE v.usuario_id IS NULL) AS sin_cuenta,
                              array_remove(array_agg(DISTINCT u.nombre), NULL) AS quienes
                       FROM visita v LEFT JOIN usuario u ON u.id = v.usuario_id
                       WHERE v.dia > now() - interval '14 days' GROUP BY 1, 2 ORDER BY 1 DESC, 2""")
    return {"personas": salida, "fallidos": fallidos, "visitas": visitas, "ahora": datetime.now(timezone.utc)}


@router.get("/api/yo/admin/verificacion")
def admin_verificacion(request: Request):
    """Los parámetros (con su valor, el de siempre y los límites), las
    estaciones de cada ciudad y el código, para leer."""
    import yaml

    from ..verificacion import ajustes
    requiere_admin(request)
    cambios = {r["clave"].removeprefix("verificacion."): r for r in _leer(
        "SELECT clave, valor, actualizado, actualizado_por FROM ajuste WHERE clave LIKE 'verificacion.%%'")}
    defecto = ajustes.por_defecto()
    parametros = [{"clave": c, "nombre": n, "explicacion": e, "min": a, "max": b, "paso": paso, "unidad": unidad,
                   "defecto": defecto[c], "valor": cambios[c]["valor"] if c in cambios else defecto[c],
                   "cambiado": ({"cuando": cambios[c]["actualizado"], "quien": cambios[c]["actualizado_por"]}
                                if c in cambios else None)}
                  for c, n, e, a, b, paso, unidad in ajustes.PARAMETROS]
    try:
        cfg = yaml.safe_load(Path(os.environ.get("ESTACIONES_CONFIG", "/config/estaciones.yaml")).read_text(encoding="utf-8"))
        ciudades = (cfg.get("verificacion") or {}).get("ciudades") or {}
    except OSError:
        ciudades = {}
    carpeta = Path(__file__).parents[1] / "verificacion"
    codigo = {n: (carpeta / n).read_text(encoding="utf-8") for n in CODIGO_VERIFICACION if (carpeta / n).exists()}
    return {"parametros": parametros, "ciudades": ciudades, "codigo": codigo}


@router.put("/api/yo/admin/verificacion")
async def admin_guardar_verificacion(request: Request):
    """Guarda los parámetros (revisados: solo números entre su mínimo y su
    máximo). Un valor igual al de siempre borra el cambio."""
    from ..verificacion import ajustes
    u = requiere_admin(request)
    datos = await request.json()
    try:
        valores = ajustes.validar(datos.get("valores") or {})
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    defecto = ajustes.por_defecto()
    for clave, v in valores.items():
        if abs(v - defecto[clave]) < 1e-3:          # (la página redondea: 0,3333 es 8/24)
            _escribir("DELETE FROM ajuste WHERE clave = %s", (f"verificacion.{clave}",))
        else:
            _escribir("""INSERT INTO ajuste (clave, valor, actualizado, actualizado_por) VALUES (%s, %s, now(), %s)
                         ON CONFLICT (clave) DO UPDATE SET valor = EXCLUDED.valor, actualizado = now(),
                             actualizado_por = EXCLUDED.actualizado_por""", (f"verificacion.{clave}", Jsonb(v), u["nombre"]))
    log.info("ajustes de la verificación cambiados por %s: %s", u["email"], valores)
    return {"ok": True}


@router.post("/api/yo/admin/verificacion/recalcular")
async def admin_recalcular(request: Request):
    """Recalcula lo observado de los últimos `dias` días (hasta 31) con los
    parámetros actuales. La ingesta igual lo hace sola con los últimos 5 días."""
    import psycopg
    import yaml

    from ..verificacion import observado
    u = requiere_admin(request)
    datos = await request.json()
    dias = int(datos.get("dias") or 7)
    if not 1 <= dias <= 31:
        raise HTTPException(400, "dias: de 1 a 31")
    cfg = yaml.safe_load(Path(os.environ.get("ESTACIONES_CONFIG", "/config/estaciones.yaml")).read_text(encoding="utf-8"))
    hoy = HOY_ARG()
    from .app import DSN
    # Conexión propia (filas como tuplas, como en la ingesta) y con más tiempo.
    with psycopg.connect(DSN, options="-c statement_timeout=120000") as conn:
        filas = observado.calcular(conn, cfg["verificacion"], hoy - timedelta(days=dias), hoy)
    log.info("verificación recalculada desde la página por %s: %d días, %d valores", u["email"], dias, filas)
    return {"filas": filas, "dias": dias}


def _tablas():
    return [r["tabla"] for r in _leer("""
        SELECT c.relname AS tabla FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v') ORDER BY c.relname""")]


@router.get("/api/yo/admin/tablas")
def admin_tablas(request: Request):
    """Las tablas de la base, con sus columnas y una cuenta aproximada de filas."""
    requiere_admin(request)
    columnas = {}
    for r in _leer("""SELECT table_name, column_name, data_type FROM information_schema.columns
                      WHERE table_schema = 'public' ORDER BY table_name, ordinal_position"""):
        columnas.setdefault(r["table_name"], []).append({"nombre": r["column_name"], "tipo": r["data_type"]})
    estimadas = {r["relname"]: int(r["n"]) for r in _leer(
        "SELECT relname, greatest(reltuples, 0) AS n FROM pg_class WHERE relnamespace = 'public'::regnamespace")}
    return [{"tabla": t, "filas_aprox": estimadas.get(t), "columnas": columnas.get(t, [])} for t in _tablas()]


@router.get("/api/yo/admin/tabla/{tabla}")
def admin_tabla(request: Request, tabla: str, pagina: int = 0, orden: str = "", desc: bool = True,
                columna: str = "", buscar: str = ""):
    """Filas de una tabla, de a 100. Solo lectura: va por la conexión de la
    web que la base tiene en modo SOLO LECTURA, y los nombres de tabla y
    columna se aceptan solo si existen (no se arma SQL con texto libre)."""
    from psycopg import sql
    requiere_admin(request)
    if tabla not in _tablas():
        raise HTTPException(404, "tabla desconocida")
    cols = [r["column_name"] for r in _leer("""SELECT column_name FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s ORDER BY ordinal_position""", (tabla,))]
    tipos = {r["column_name"]: r["data_type"] for r in _leer("""SELECT column_name, data_type FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s""", (tabla,))}
    if orden and orden not in cols:
        raise HTTPException(400, "columna de orden desconocida")
    if columna and columna not in cols:
        raise HTTPException(400, "columna de búsqueda desconocida")
    orden = orden or next((c for c in ("ts", "creada", "fecha", "id") if c in cols), cols[0])
    pagina = max(0, min(pagina, 100_000))
    donde, params = sql.SQL(""), []
    if columna and buscar:
        donde = sql.SQL(" WHERE {}::text ILIKE %s").format(sql.Identifier(columna))
        params.append(f"%{buscar[:100]}%")
    consulta = sql.SQL("SELECT * FROM {} {} ORDER BY {} {} NULLS LAST LIMIT {} OFFSET {}").format(
        sql.Identifier(tabla), donde, sql.Identifier(orden), sql.SQL("DESC" if desc else "ASC"),
        sql.Literal(FILAS_POR_PAGINA + 1), sql.Literal(pagina * FILAS_POR_PAGINA))
    with _pools["l"].connection() as conn, conn.cursor() as cur:
        cur.execute(consulta, params)
        filas = cur.fetchall()

    def mostrar(c, v):
        if (tabla, c) in COLUMNAS_OCULTAS and v is not None:
            return "•••• (oculto)"
        if isinstance(v, (bytes, memoryview)):
            return f"({len(bytes(v)):,} bytes)".replace(",", ".")
        if isinstance(v, (dict, list)):
            import json
            t = json.dumps(v, ensure_ascii=False, default=str)
            return t if len(t) <= 400 else t[:400] + "…"
        if isinstance(v, (datetime, date)):
            return v.isoformat()
        if v is None or isinstance(v, (int, float, bool)):
            return v
        t = str(v)
        return t if len(t) <= 400 else t[:400] + "…"
    return {"tabla": tabla, "columnas": [{"nombre": c, "tipo": tipos.get(c)} for c in cols], "orden": orden, "desc": desc,
            "pagina": pagina, "hay_mas": len(filas) > FILAS_POR_PAGINA,
            "filas": [[mostrar(c, f[c]) for c in cols] for f in filas[:FILAS_POR_PAGINA]]}


# ---------------------------------------------------------------------------
# Alta y baja de usuarios (desde la terminal del servidor)
# ---------------------------------------------------------------------------
def clave_al_azar():
    """Contraseña temporal: 4 grupos de 4 letras/números, sin los que se
    confunden (l/1, o/0). Fácil de dictar, difícil de adivinar."""
    letras = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(letras) for _ in range(4)) for _ in range(4))


def claves_iniciales(conn, todos=False):
    """Para el lanzamiento: una contraseña temporal DISTINTA a cada usuario
    activo que todavía no tiene (con todos=True, a todos). Al entrar, la página
    le pide elegir una propia. Se imprime una sola vez y no queda guardada."""
    filas = conn.execute(f"""SELECT id, email, nombre, nombre_usuario FROM usuario WHERE activo
                             {"" if todos else "AND clave IS NULL"} ORDER BY nombre""").fetchall()
    if not filas:
        print("No hay usuarios activos sin clave (con --todos se les genera a todos).")
        return 0
    print(f"{'Nombre':24} {'Usuario':16} {'Mail':34} Clave temporal")
    for u in filas:
        clave = clave_al_azar()
        conn.execute("UPDATE usuario SET clave = %s, clave_temporal = true WHERE id = %s", (huella_clave(clave), u["id"]))
        conn.execute("DELETE FROM sesion WHERE usuario_id = %s", (u["id"],))
        print(f"{u['nombre'][:24]:24} {(u['nombre_usuario'] or '-')[:16]:16} {u['email'][:34]:34} {clave}")
    print(f"\n{len(filas)} claves temporales. Pasale a cada uno la suya por un canal privado: al entrar,")
    print("la página le pide cambiarla. No quedan guardadas en ningún lado (si se pierde, se genera otra).")
    return 0


def _normal(firma):
    """«Matías », «matias» y «MATIAS» son la misma firma mal tipeada."""
    import unicodedata
    sin_tildes = "".join(c for c in unicodedata.normalize("NFD", firma) if unicodedata.category(c) != "Mn")
    return " ".join(sin_tildes.lower().split())


def _firmas_cargadas(conn):
    """Cada firma de los pronósticos: cuántos publicó, desde y hasta cuándo, y de quién es."""
    duenios = {f: u["nombre"] for u in conn.execute("SELECT nombre, firmas FROM usuario") for f in u["firmas"]}
    filas = conn.execute("""SELECT publicado_por AS firma, count(*) AS n, min(fecha_pronostico) AS desde,
                                   max(fecha_pronostico) AS hasta
                            FROM pronostico_emision WHERE coalesce(trim(publicado_por), '') <> ''
                            GROUP BY 1 ORDER BY 2 DESC""").fetchall()
    return [{**f, "duenio": duenios.get(f["firma"])} for f in filas]


def listar_firmas(conn):
    filas = _firmas_cargadas(conn)
    parecidas = {}
    for f in filas:
        parecidas.setdefault(_normal(f["firma"]), []).append(f["firma"])
    print(f"{'Firma':20} {'Pronósticos':>11}  {'Desde':10}  {'Hasta':10}  Cuenta")
    for f in filas:
        otras = [x for x in parecidas[_normal(f["firma"])] if x != f["firma"]]
        print(f"{f['firma'][:20]:20} {f['n']:>11}  {f['desde']!s:10}  {f['hasta']!s:10}  {f['duenio'] or '-'}"
              + (f"   (¿igual a {', '.join(otras)}?)" if otras else ""))
    return 0


def _usuario_libre(conn, nombre):
    import unicodedata
    base = "".join(c for c in unicodedata.normalize("NFD", nombre.lower()) if c.isalnum() and c.isascii()) or "usuario"
    candidato, i = base, 2
    while conn.execute("SELECT 1 FROM usuario WHERE lower(nombre_usuario) = %s OR email = %s",
                       (candidato, f"{candidato}@sin-mail.invalid")).fetchone():
        candidato, i = f"{base}{i}", i + 1
    return candidato


def alta_firmas(conn, juntar=(), excluir=(), rol="pronosticador", probar=False):
    """Una cuenta por PERSONA para cada firma de los pronósticos que todavía no
    tiene: las firmas que solo difieren en mayúsculas, tildes o espacios van
    juntas, y --juntar "Matias,Mate" junta las que uno sabe que son la misma
    persona (si alguna ya tiene cuenta, las otras se le suman a esa cuenta).
    Cada cuenta nueva sale con un nombre de usuario para entrar sin mail y una
    contraseña temporal DISTINTA, que se imprime una sola vez. El mail queda
    provisorio (usuario@sin-mail.invalid): con el real, «cuentas mail» lo
    cambia y desde ahí también puede entrar con Google."""
    filas = _firmas_cargadas(conn)
    usos = {f["firma"]: f["n"] for f in filas}
    excluir = {_normal(x) for x in excluir}
    # Grupos: primero por firma normalizada, después los --juntar.
    grupo_de = {}
    for f in filas:
        if _normal(f["firma"]) not in excluir:
            grupo_de[f["firma"]] = _normal(f["firma"])
    for lista in juntar:
        nombres = [x.strip() for x in lista.split(",") if x.strip()]
        claves = {_normal(x) for x in nombres}
        destino = _normal(nombres[0])
        for firma, g in list(grupo_de.items()):
            if g in claves:
                grupo_de[firma] = destino
        for x in nombres:                      # una firma de --juntar que todavía no publicó nada
            grupo_de.setdefault(x, destino)
    grupos = {}
    for firma, g in grupo_de.items():
        grupos.setdefault(g, []).append(firma)
    preferido = {_normal(l.split(",")[0]): l.split(",")[0].strip() for l in juntar}

    cuentas = conn.execute("SELECT id, nombre, firmas FROM usuario").fetchall()
    duenio = {f: u for u in cuentas for f in u["firmas"]}
    nuevas, sumadas = [], []
    for g, firmas in grupos.items():
        firmas.sort(key=lambda f: -usos.get(f, 0))
        ya = next((duenio[f] for f in firmas if f in duenio), None)
        if ya:
            faltan = [f for f in firmas if f not in ya["firmas"]]
            if faltan:
                sumadas.append((ya["nombre"], faltan))
                if not probar:
                    conn.execute("UPDATE usuario SET firmas = firmas || %s WHERE id = %s", (faltan, ya["id"]))
            continue
        nombre = preferido.get(g, firmas[0])
        usuario = _usuario_libre(conn, nombre)
        nuevas.append((nombre, usuario, firmas))
        if not probar:
            conn.execute("""INSERT INTO usuario (email, nombre, rol, firmas, nombre_usuario)
                            VALUES (%s, %s, %s, %s, %s)""", (f"{usuario}@sin-mail.invalid", nombre, rol, firmas, usuario))

    for nombre, faltan in sumadas:
        print(f"{'(prueba) ' if probar else ''}a la cuenta de {nombre} se le suman las firmas: {', '.join(faltan)}")
    if not nuevas:
        print("No hay firmas sin cuenta." if not sumadas else "")
        return 0
    print(f"\n{'Nombre':16} {'Usuario':14} {'Firmas':28} Contraseña temporal")
    for nombre, usuario, firmas in nuevas:
        clave = "(se genera al correrlo sin --probar)"
        if not probar:
            clave = clave_al_azar()
            conn.execute("UPDATE usuario SET clave = %s, clave_temporal = true WHERE nombre_usuario = %s",
                         (huella_clave(clave), usuario))
        print(f"{nombre[:16]:16} {usuario:14} {', '.join(firmas)[:28]:28} {clave}")
    if probar:
        print("\nEs una PRUEBA: no se cambió nada. Si está bien, correlo igual sin --probar.")
    else:
        print(f"\n{len(nuevas)} cuentas nuevas. Se entra con el USUARIO (sin mail) y la contraseña; al entrar,")
        print("la página pide elegir una propia. Las contraseñas no quedan guardadas: pasale a cada uno la suya")
        print("por un canal privado (si se pierde una: «cuentas clave --email usuario@sin-mail.invalid»).")
    return 0


def main(argv=None):
    """docker compose exec web python -m meteo.web.cuentas agregar --email ... --nombre ... [--firma Mate] [--rol coordinador]
    docker compose exec web python -m meteo.web.cuentas listar
    docker compose exec web python -m meteo.web.cuentas desactivar --email ...
    docker compose exec web python -m meteo.web.cuentas claves-iniciales   (una clave temporal a cada uno que no tenga)
    docker compose exec web python -m meteo.web.cuentas firmas            (las firmas de los pronósticos y de quién son)
    docker compose exec web python -m meteo.web.cuentas alta-firmas [--juntar "Matias,Mate"] [--excluir "Equipo FCAG"] [--probar]
    docker compose exec web python -m meteo.web.cuentas mail --email viejo@... --nuevo nuevo@..."""
    import psycopg
    from psycopg.rows import dict_row
    ap = argparse.ArgumentParser(prog="python -m meteo.web.cuentas", description=main.__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("comando", choices=["agregar", "listar", "desactivar", "activar", "clave", "claves-iniciales",
                                            "firmas", "alta-firmas", "mail"])
    ap.add_argument("--email")
    ap.add_argument("--nombre")
    ap.add_argument("--rol", choices=["pronosticador", "coordinador", "admin"], default="pronosticador")
    ap.add_argument("--firma", action="append", default=[],
                    help="cómo firma los pronósticos en el portal (se puede repetir)")
    ap.add_argument("--con-clave", action="store_true",
                    help="al agregar, generarle también una contraseña temporal")
    ap.add_argument("--usuario", help="nombre de usuario para entrar sin escribir el mail (ej. meteodylan)")
    ap.add_argument("--todos", action="store_true",
                    help="con 'claves-iniciales': también a los que ya tienen clave (se la reemplaza)")
    ap.add_argument("--elegir", action="store_true",
                    help="con 'clave': escribir vos la contraseña (la pide sin mostrarla) en vez de generarla al azar")
    ap.add_argument("--juntar", action="append", default=[],
                    help='con alta-firmas: firmas de la MISMA persona, separadas por coma ("Matias,Mate"); se repite')
    ap.add_argument("--excluir", action="append", default=[],
                    help='con alta-firmas: firma que no es una persona ("Equipo FCAG"); se repite')
    ap.add_argument("--probar", action="store_true", help="con alta-firmas: mostrar qué haría sin cambiar nada")
    ap.add_argument("--nuevo", help="con mail: el mail nuevo")
    a = ap.parse_args(argv)
    dsn = os.environ.get("DATABASE_URL", "postgresql://meteo:meteo@db:5432/meteo")
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        conn.execute(SQL.read_text(encoding="utf-8"))
        if a.comando == "listar":
            for u in conn.execute("SELECT * FROM usuario ORDER BY nombre"):
                cl = "con clave (temporal)" if u["clave_temporal"] else "con clave" if u["clave"] else "solo Google"
                print(f"{u['email']:35} {u['nombre_usuario'] or '-':14} {u['nombre']:20} {u['rol']:13} firmas={','.join(u['firmas']) or '-':20} "
                      f"{'activo' if u['activo'] else 'INACTIVO'}  {cl:20} último ingreso: {u['ultimo_ingreso'] or '-'}")
            return
        if a.comando == "claves-iniciales":
            return claves_iniciales(conn, todos=a.todos)
        if a.comando == "firmas":
            return listar_firmas(conn)
        if a.comando == "alta-firmas":
            return alta_firmas(conn, a.juntar, a.excluir, a.rol, a.probar)
        if a.comando == "mail":
            if not (a.email and a.nuevo):
                ap.error("mail necesita --email (el actual) y --nuevo")
            nuevo = a.nuevo.strip().lower()
            if conn.execute("SELECT 1 FROM usuario WHERE email = %s", (nuevo,)).fetchone():
                print(f"{nuevo} ya es de otra cuenta")
                return 1
            n = conn.execute("UPDATE usuario SET email = %s WHERE email = %s", (nuevo, a.email.strip().lower())).rowcount
            print(f"listo: ahora es {nuevo} (puede entrar también con Google)" if n else "no existe ese mail")
            return 0 if n else 1
        if not a.email:
            ap.error("falta --email")
        email = a.email.strip().lower()
        if a.comando == "agregar":
            if not a.nombre:
                ap.error("falta --nombre")
            usuario = (a.usuario or "").strip().lower() or None
            if usuario and conn.execute("SELECT 1 FROM usuario WHERE lower(nombre_usuario) = %s AND email <> %s",
                                        (usuario, email)).fetchone():
                print(f"el usuario '{usuario}' ya lo tiene otra persona")
                return 1
            conn.execute("""
                INSERT INTO usuario (email, nombre, rol, firmas, nombre_usuario) VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (email) DO UPDATE SET nombre = EXCLUDED.nombre, rol = EXCLUDED.rol, firmas = EXCLUDED.firmas,
                    nombre_usuario = COALESCE(EXCLUDED.nombre_usuario, usuario.nombre_usuario), activo = true""",
                         (email, a.nombre, a.rol, a.firma, usuario))
            print(f"listo: {email} ({a.rol}) puede ingresar")
        if a.comando == "clave" or (a.comando == "agregar" and a.con_clave):
            clave = clave_al_azar()
            if a.elegir:
                # Se pide sin mostrarla y sin pasarla en el comando (no queda en el historial de la terminal).
                import getpass
                clave = getpass.getpass("Contraseña (no se ve al escribir): ")
                if clave != getpass.getpass("Repetila: "):
                    print("no coinciden; no se cambió nada")
                    return 1
                if len(clave) < MIN_CLAVE:
                    print(f"tiene que tener al menos {MIN_CLAVE} caracteres; no se cambió nada")
                    return 1
            n = conn.execute("UPDATE usuario SET clave = %s, clave_temporal = true WHERE email = %s",
                             (huella_clave(clave), email)).rowcount
            if not n:
                print("no existe ese mail (agregalo primero)")
                return 1
            conn.execute("DELETE FROM sesion WHERE usuario_id IN (SELECT id FROM usuario WHERE email = %s)", (email,))
            if a.elegir:
                print(f"listo: contraseña de {email} cambiada (temporal: al entrar la página le pide elegir una propia)")
            else:
                print(f"contraseña temporal de {email}:  {clave}\n"
                      "Pasásela por un canal privado; al entrar la página le pide cambiarla. No queda guardada en ningún lado.")
        if a.comando not in ("agregar", "clave"):
            activo = a.comando == "activar"
            n = conn.execute("UPDATE usuario SET activo = %s WHERE email = %s", (activo, email)).rowcount
            if not activo:
                conn.execute("DELETE FROM sesion WHERE usuario_id IN (SELECT id FROM usuario WHERE email = %s)", (email,))
            print(f"{'activado' if activo else 'desactivado (y se cerraron sus sesiones)'}: {email}" if n else "no existe ese mail")


if __name__ == "__main__":
    sys.exit(main())


# ---------------------------------------------------------------------------
# Corridas del GFS guardadas: las cartas de pronóstico se borran a los 8 días,
# salvo las que se usan (notas, pronósticos), las 📌 fijadas y las que se
# vuelven a dibujar a pedido desde el archivo de NOAA (lo hace la ingesta).
# ---------------------------------------------------------------------------
GFS_DESDE = datetime(2021, 3, 23, tzinfo=timezone.utc)     # desde ahí NOAA tiene las corridas con el formato que usamos
GFS_CONSERVAR_DIAS = 8
PEDIDOS_POR_PERSONA = 3                                    # a la vez (pendientes o dibujándose)


def _clave_corrida(clave):
    try:
        t = datetime.strptime(str(clave), "%Y%m%d%H").replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(400, "corrida: AAAAMMDDHH")
    if t.hour % 6:
        raise HTTPException(400, "las corridas del GFS son a las 00, 06, 12 y 18 UTC")
    return t


def _gfs_guardada(t):
    """(plazos guardados de la corrida t, la corrida actual, cuántos plazos tiene una corrida)."""
    from ..cartas import estilo_bentley, pronostico
    from .app import _cartas_productos
    prod = next((p["id"] for p in _cartas_productos(con_pronosticos=True) if p["fuente"] == "gfs_pronostico"), None)
    if not prod:
        raise HTTPException(404, "no hay cartas de pronóstico del GFS activas")
    todas = pronostico.corridas(ARCHIVO_DIR, prod)
    actual = datetime.fromisoformat(todas[0]["inicio"]) if todas else None
    d = next((x for x in todas if datetime.fromisoformat(x["inicio"]) == t), None)
    return (len(d["cuadros"]) if d else 0), actual, len(estilo_bentley.PLAZOS)


_FIJAR_CACHE = {}       # mtime del YAML -> valor (el cuadro consulta cada 15 s: no releer el archivo cada vez)


def _fijar_pronosticos():
    import yaml
    from .app import CARTAS_CONFIG
    try:
        mtime = os.path.getmtime(CARTAS_CONFIG)
        if mtime not in _FIJAR_CACHE:
            with open(CARTAS_CONFIG, encoding="utf-8") as f:
                _FIJAR_CACHE.clear()
                _FIJAR_CACHE[mtime] = bool((yaml.safe_load(f) or {}).get("gfs_fijar_pronosticos", True))
        return _FIJAR_CACHE[mtime]
    except OSError:
        return True


def _pronosticos_con_corrida(t):
    """Cuántos pronósticos publicados comparan con la corrida t (la que había
    al publicar, o la anterior si esa no se dibujó: puntos.corrida_al_publicar)."""
    from ..cartas import puntos
    # Candidatas de un pronóstico: hasta 4 corridas (18 h) antes de capturado−5h.
    filas = _leer("SELECT capturado FROM pronostico_emision WHERE capturado >= %s AND capturado < %s",
                  (t + timedelta(hours=5), t + timedelta(hours=5 + 24)))
    return sum(1 for f in filas if puntos.corrida_al_publicar(ARCHIVO_DIR, f["capturado"]) == t)


def _estado_corrida(t, u):
    guardados, actual, total = _gfs_guardada(t)
    fila = (_leer("""SELECT g.fijada, g.estado, g.hechos, g.error, g.plazo, uf.nombre AS fijada_por, up.nombre AS pedida_por,
                            (SELECT count(*) FROM gfs_corrida o WHERE o.estado IN ('pendiente', 'dibujando') AND o.pedida < g.pedida) AS antes
                     FROM gfs_corrida g LEFT JOIN usuario uf ON uf.id = g.fijada_por LEFT JOIN usuario up ON up.id = g.pedida_por
                     WHERE g.corrida = %s""", (t,)) or [{}])[0]
    clave = t.strftime("%Y%m%d%H")
    dibujos = _leer("""SELECT count(*) AS n FROM carta_capa c JOIN usuario us ON us.id = c.usuario_id
                       WHERE c.producto LIKE %s AND (c.usuario_id = %s OR (c.compartida AND us.activo))""",
                    (f"%@{t:%Y%m%d%H}", u["id"]))[0]["n"]
    # Solo las notas que esta persona puede ver (las privadas ajenas igual la fijan, pero no se cuentan acá).
    notas = _leer("SELECT count(*) AS n FROM nota WHERE contexto->>'corrida' = %s AND (usuario_id = %s OR compartida)",
                  (clave, u["id"]))[0]["n"]
    pron = _pronosticos_con_corrida(t) if _fijar_pronosticos() else 0
    motivos = ([f"📌 fijada por {fila['fijada_por'] or 'alguien'}"] if fila.get("fijada") else []) \
        + ([f"la usa{'n' if notas > 1 else ''} {notas} nota{'s' if notas > 1 else ''}"] if notas else []) \
        + ([f"tiene {dibujos} dibujo{'s' if dibujos > 1 else ''}"] if dibujos else []) \
        + ([f"había al publicar {pron} pronóstico{'s' if pron > 1 else ''}"] if pron else []) \
        + (["se pidió volver a dibujarla"] if fila.get("estado") else [])
    vieja = datetime.now(timezone.utc) - t > timedelta(days=GFS_CONSERVAR_DIAS)
    borra = None if motivos or not guardados else (t + timedelta(days=GFS_CONSERVAR_DIAS, hours=6)).isoformat()
    return {"corrida": clave, "inicio": t.isoformat(), "guardados": guardados, "total": total,
            "actual": actual.isoformat() if actual else None, "es_actual_o_nueva": bool(actual and t >= actual),
            "vieja": vieja, "se_borra": borra, "motivos": motivos, "fijada": bool(fila.get("fijada")),
            "estado": fila.get("estado"), "hechos": fila.get("hechos") or 0, "error": fila.get("error"),
            "pedida_por": fila.get("pedida_por"), "en_cola_antes": fila.get("antes") or 0,
            "disponible_en_noaa": t >= GFS_DESDE}


@router.get("/api/yo/gfs/corrida")
def estado_corrida_gfs(request: Request, corrida: str):
    u = requiere_usuario(request)
    return _estado_corrida(_clave_corrida(corrida), u)


@router.post("/api/yo/gfs/corrida")
async def pedir_corrida_gfs(request: Request):
    """{corrida, accion: "fijar" | "soltar" | "dibujar", plazo}: 📌 guardarla
    para siempre (o dejar de fijarla), o pedir que se vuelva a dibujar."""
    u = requiere_usuario(request)
    datos = await request.json()
    t = _clave_corrida(datos.get("corrida"))
    accion = datos.get("accion")
    if accion == "soltar" and not es_coordinador(u):
        fila = _leer("SELECT fijada_por FROM gfs_corrida WHERE corrida = %s AND fijada", (t,))
        if fila and fila[0]["fijada_por"] not in (None, u["id"]):
            raise HTTPException(403, "La fijó otra persona: solo ella o un coordinador la pueden soltar")
    if accion in ("fijar", "soltar"):
        _escribir("""INSERT INTO gfs_corrida (corrida, fijada, fijada_por) VALUES (%s, %s, %s)
                     ON CONFLICT (corrida) DO UPDATE SET fijada = EXCLUDED.fijada, fijada_por = EXCLUDED.fijada_por, actualizada = now()""",
                  (t, accion == "fijar", u["id"] if accion == "fijar" else None))
        return _estado_corrida(t, u)
    if accion != "dibujar":
        raise HTTPException(400, "accion: fijar, soltar o dibujar")
    if t < GFS_DESDE or t > datetime.now(timezone.utc):
        raise HTTPException(400, f"NOAA tiene las corridas desde el {GFS_DESDE:%d/%m/%Y}")
    guardados, actual, total = _gfs_guardada(t)
    if actual and t >= actual:
        raise HTTPException(400, "es la corrida actual (o una que todavía no salió): se dibuja sola")
    if guardados >= total:
        return _estado_corrida(t, u)              # ya está entera
    try:
        plazo = max(0, min(192, int(datos.get("plazo") or 0)))
    except (TypeError, ValueError):
        plazo = 0
    plazo -= plazo % 6
    if not es_coordinador(u):
        n = _leer("""SELECT count(*) AS n FROM gfs_corrida WHERE pedida_por = %s AND estado IN ('pendiente', 'dibujando')
                     AND corrida <> %s""", (u["id"], t))[0]["n"]
        if n >= PEDIDOS_POR_PERSONA:
            raise HTTPException(429, f"Ya tenés {n} corridas dibujándose; esperá a que terminen")
    _escribir("""INSERT INTO gfs_corrida (corrida, estado, pedida_por, pedida, plazo, hechos)
                 VALUES (%s, 'pendiente', %s, now(), %s, %s)
                 ON CONFLICT (corrida) DO UPDATE SET
                   estado = CASE WHEN gfs_corrida.estado = 'dibujando' THEN 'dibujando' ELSE 'pendiente' END,
                   pedida_por = COALESCE(gfs_corrida.pedida_por, EXCLUDED.pedida_por),
                   pedida = CASE WHEN gfs_corrida.estado IN ('pendiente', 'dibujando') THEN gfs_corrida.pedida ELSE now() END,
                   plazo = EXCLUDED.plazo, error = NULL, actualizada = now()""", (t, u["id"], plazo, guardados))
    return _estado_corrida(t, u)
