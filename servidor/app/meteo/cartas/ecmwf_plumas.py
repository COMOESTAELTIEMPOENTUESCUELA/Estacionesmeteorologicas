"""
Plumas del ENSAMBLE del ECMWF (50 miembros perturbados a 0,25°) en cada ciudad.

Los mismos datos abiertos del ECMWF que las probabilidades (ecmwf.py; CC BY 4.0),
pero los MIEMBROS uno por uno (archivos "-ef", uno por plazo con los 50 miembros y
todas las variables, ~4 GB; su .index dice dónde está cada campo):

    .../20261204/00z/ifs/0p25/enfo/20261204000000-<paso>h-enfo-ef.grib2 (+ .index)

Lo comprobado el 05/12/2026:
    mx2t3 / mn2t3   máxima / mínima de las 3 HORAS anteriores (pasos cada 3 h hasta +144 h)
    mx2t6 / mn2t6   lo mismo de las 6 horas anteriores (pasos cada 6 h, después de +144 h)
    tp              lluvia ACUMULADA desde el inicio (en metros)
    (el control no viene en estos archivos: son los 50 perturbados)

Para no bajar los 8 campos de cada día, se toman los que cubren las horas de la
máxima y de la mínima (corrida de 00 UTC, día k = la fecha de la corrida + k):
    máxima del día  = máx(mx2t3 a +24k+18 y +24k+21)  -> de 15 a 21 hs de la Argentina
                      (después de +144 h: mx2t6 a +24k+24, de 15 a 21 hs igual)
    mínima del día  = mín(mn2t3 a +24k+9 y +24k+12)   -> de 03 a 09 hs
                      (después de +144 h: mn2t6 a +24k+12)
    lluvia del día  = tp(+24k+36) - tp(+24k+12)       -> de 9 a 9 hs (día pluviométrico,
                      como las probabilidades del ECMWF y los pluviómetros)
~34 campos por miembro (~11 MB) x 50 = ~550 MB por corrida, solo la de 00 UTC.

Se guarda en ARCHIVO_DIR/cartas/_ecmwf_plumas/<AAAAMMDDHH>.json (~60 kB; 60 días):
    {"inicio", "fechas": [7 fechas], "ciudades": {ciudad: {"tmax": [[7] x 50],
     "tmin": [...], "lluvia": [...]}}}
"""
import json
import logging
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)

# Dos copias oficiales de los datos abiertos del ECMWF: si una responde 503 ("más despacio"),
# se prueba en la otra (el 05/12/2026 Amazon dio 503 seguidos con 4 descargas a la vez).
BASES = ("https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com", "https://storage.googleapis.com/ecmwf-open-data")
BASE = BASES[0]
CARPETA = "_ecmwf_plumas"
DIAS = 7
MIEMBROS = 50
ULTIMO_3H = 144                      # hasta acá los pasos van cada 3 h (mx2t3 / mn2t3)
REGION = (-64.6, -55.2, -41.6, -32.6)
HILOS = 2


ESPERAS = (2, 5, 15, 30)             # reintentos ante un 5xx o un corte (S3 a veces pide "más despacio")


def _pedir(sesion, direccion, **kw):
    """GET con reintentos, alternando entre las dos copias (Amazon y Google): Amazon
    responde 503 ("SlowDown") de vez en cuando con muchos pedidos."""
    import time
    relativa = direccion.removeprefix(BASES[0] + "/")
    for intento, espera in enumerate((*ESPERAS, None)):
        try:
            r = sesion.get(f"{BASES[intento % len(BASES)]}/{relativa}", **kw)
            if r.status_code < 500:
                r.raise_for_status()
                return r
            error = f"HTTP {r.status_code}"
        except Exception as ex:                       # corte de conexión, etc.
            if getattr(getattr(ex, "response", None), "status_code", 500) < 500:
                raise
            error = str(ex)[:80]
        if espera is None:
            raise RuntimeError(f"{direccion.rsplit('/', 1)[-1]}: {error}")
        log.info("ECMWF (miembros): %s, reintento en %d s", error, espera)
        time.sleep(espera)


def url(inicio, paso, extension):
    return f"{BASES[0]}/{inicio:%Y%m%d}/{inicio:%H}z/ifs/0p25/enfo/{inicio:%Y%m%d%H}0000-{paso}h-enfo-ef.{extension}"


def pedidos(dias=DIAS):
    """{paso: {(parámetro, para qué)}} de la corrida de 00 UTC. para qué: ("max", k),
    ("min", k) o ("tp", k) (tp(paso) para la ventana de 9 a 9 hs que empieza el día k)."""
    salida = {}
    agregar = lambda paso, p, uso: salida.setdefault(paso, set()).add((p, uso))
    for k in range(dias):
        if 24 * k + 21 <= ULTIMO_3H:
            agregar(24 * k + 18, "mx2t3", ("max", k)); agregar(24 * k + 21, "mx2t3", ("max", k))
        else:
            agregar(24 * k + 24, "mx2t6", ("max", k))
        if 24 * k + 12 <= ULTIMO_3H:
            agregar(24 * k + 9, "mn2t3", ("min", k)); agregar(24 * k + 12, "mn2t3", ("min", k))
        else:
            agregar(24 * k + 12, "mn2t6", ("min", k))
    for k in range(dias + 1):
        agregar(12 + 24 * k, "tp", ("tp", k))
    return salida


def ultima_corrida(sesion, ahora=None):
    """La corrida de 00 UTC más nueva con su último paso publicado, o None."""
    ahora = (ahora or datetime.now(timezone.utc)).astimezone(timezone.utc)
    t = ahora.replace(hour=0, minute=0, second=0, microsecond=0)
    ultimo = max(pedidos())
    for _ in range(4):
        try:
            _pedir(sesion, url(t, ultimo, "index"), headers={"Range": "bytes=0-0"}, timeout=30)
            return t
        except Exception as ex:          # 404/403: todavía no está; un 503 que no se fue: no se saltea, se sigue otro día
            if "503" in str(ex) or "50" in str(getattr(getattr(ex, "response", None), "status_code", "")):
                return None
        t -= timedelta(days=1)
    return None


def bajar_paso(inicio, paso, que, sesion, ciudades, region=REGION):
    """Los campos de un paso: {(parámetro, miembro): {ciudad: valor}} (temperaturas en °C, tp en mm)."""
    from .gfs import decodificar
    r = _pedir(sesion, url(inicio, paso, "index"), timeout=120)
    parametros = {p for p, _ in que}
    campos = []
    for linea in r.text.splitlines():
        try:
            x = json.loads(linea)
        except ValueError:
            continue
        if x.get("param") in parametros and x.get("type") == "pf":
            campos.append((int(x["_offset"]), int(x["_length"]), (x["param"], int(x["number"]))))
    campos.sort()
    # Los campos seguidos en el archivo, en un solo pedido (los 50 miembros suelen ir juntos).
    grupos = []
    for ini, largo, clave in campos:
        if grupos and grupos[-1][1] == ini and grupos[-1][1] - grupos[-1][0] < 64 * 2 ** 20:
            grupos[-1][1] = ini + largo
            grupos[-1][2].append((clave, ini, largo))
        else:
            grupos.append([ini, ini + largo, [(clave, ini, largo)]])
    salida = {}
    for ini, fin, partes in grupos:
        datos = _pedir(sesion, url(inicio, paso, "grib2"), headers={"Range": f"bytes={ini}-{fin - 1}"}, timeout=300)
        for clave, a, largo in partes:
            c = decodificar(datos.content[a - ini:a - ini + largo], region)
            conv = (lambda v: v * 1000.0) if clave[0] == "tp" else (lambda v: v - 273.15)
            valores = {}
            for nombre, (la, lo) in ciudades.items():
                i = min(range(len(c.lat)), key=lambda n: abs(c.lat[n] - la))
                j = min(range(len(c.lon)), key=lambda n: abs(c.lon[n] - lo))
                v = float(c.valores[i, j])
                valores[nombre] = round(conv(v), 2) if math.isfinite(v) else None
            salida[clave] = valores
    return salida


def carpeta(raiz):
    return Path(raiz) / "cartas" / CARPETA


def corridas(raiz):
    return [(f.stem, f) for f in sorted(carpeta(raiz).glob("[0-9]" * 10 + ".json"), reverse=True)]


def correr(cfg, raiz, sesion, ahora=None, latir=lambda: None):
    """Baja la última corrida de 00 UTC si todavía no está. -> cuántos pasos leyó."""
    from ..ciudades import CIUDADES_COORD
    inicio = ultima_corrida(sesion, ahora)
    if inicio is None:
        return 0
    clave = f"{inicio:%Y%m%d%H}"
    destino = carpeta(raiz) / f"{clave}.json"
    if destino.exists():
        return 0
    plan = pedidos()
    log.info("ECMWF (miembros): corrida %s, %d pasos", inicio, len(plan))
    ciudades = dict(CIUDADES_COORD)
    leido = {}

    def tarea(paso):
        return paso, bajar_paso(inicio, paso, plan[paso], sesion, ciudades)
    with ThreadPoolExecutor(max_workers=int(cfg.get("hilos", HILOS))) as ex:
        for paso, campos in ex.map(tarea, sorted(plan)):
            leido[paso] = campos
            latir()
    # De los campos de cada paso, a la máxima, la mínima y la lluvia de cada día y miembro.
    vacio = lambda: [[None] * DIAS for _ in range(MIEMBROS)]
    datos = {c: {"tmax": vacio(), "tmin": vacio(), "lluvia": vacio()} for c in ciudades}
    tp = {c: [[None] * (DIAS + 1) for _ in range(MIEMBROS)] for c in ciudades}
    for paso, que in plan.items():
        for parametro, (uso, k) in que:
            for m in range(1, MIEMBROS + 1):
                valores = leido[paso].get((parametro, m), {})
                for c, v in valores.items():
                    if v is None:
                        continue
                    fila = m - 1
                    if uso == "max":
                        x = datos[c]["tmax"][fila][k]
                        datos[c]["tmax"][fila][k] = round(v, 1) if x is None else max(x, round(v, 1))
                    elif uso == "min":
                        x = datos[c]["tmin"][fila][k]
                        datos[c]["tmin"][fila][k] = round(v, 1) if x is None else min(x, round(v, 1))
                    else:
                        tp[c][fila][k] = v
    for c in ciudades:
        for fila in range(MIEMBROS):
            for k in range(DIAS):
                a, b = tp[c][fila][k], tp[c][fila][k + 1]
                datos[c]["lluvia"][fila][k] = round(max(0.0, b - a), 1) if a is not None and b is not None else None
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({
        "inicio": inicio.isoformat(), "fechas": [(inicio + timedelta(days=k)).date().isoformat() for k in range(DIAS)],
        "lluvia_ventana": "de 9 a 9 hs (la que empieza ese día)",
        "fuente": "Ensamble del ECMWF (50 miembros, 0,25°), datos abiertos CC BY 4.0", "ciudades": datos,
    }, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(destino)
    limite = (ahora or datetime.now(timezone.utc)) - timedelta(days=float(cfg.get("conservar_dias", 60)))
    for k, f in corridas(raiz)[1:]:
        try:
            if datetime.strptime(k, "%Y%m%d%H").replace(tzinfo=timezone.utc) < limite:
                f.unlink()
        except ValueError:
            continue
    log.info("ECMWF (miembros): corrida %s lista", inicio)
    return len(plan)
