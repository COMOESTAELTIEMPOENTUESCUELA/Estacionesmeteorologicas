"""
Plumas del ENSAMBLE GEFS (NOAA, 31 miembros a 0,5°) en cada ciudad del grupo.

De dónde sale: el mismo repositorio público de NOAA que el GFS:

    https://noaa-gefs-pds.s3.amazonaws.com/gefs.20261204/00/atmos/pgrb2ap5/
        gec00.t00z.pgrb2a.0p50.f024      el control
        gep01 ... gep30                  los 30 perturbados
        (cada uno con su .idx, como el GFS: se piden solo los mensajes que se usan)

Cada archivo de un plazo múltiplo de 6 trae lo de las 6 HORAS anteriores (comprobado
el 05/12/2026): TMAX y TMIN a 2 m ("18-24 hour max/min") y APCP ("18-24 hour acc").
Con los 4 de cada día salen la máxima y la mínima diarias de cada miembro, y
sumando, la lluvia acumulada. La corrida de 00 UTC está completa ~05 UTC (02 hs de
la Argentina) y la de 12 UTC ~17 UTC.

Se bajan 31 miembros x 28 plazos (+6 a +168 h) x 3 mensajes (~0,55 MB) = ~480 MB por
corrida, con 4 descargas a la vez. Cada mensaje es de todo el planeta (no se puede
recortar al pedirlo); se decodifica recortado a la región y se toma el punto de
grilla más cercano a cada ciudad.

Se guarda en ARCHIVO_DIR/cartas/_gefs/<AAAAMMDDHH>.json (~150 kB; 60 días):
    {"inicio", "fin_6h": [ISO de cada fin de ventana], "ciudades": {ciudad:
        {"tmax": [[6h x 28] x 31 miembros], "tmin": [...], "lluvia": [...]}}}
Lo diario (día argentino) lo arma la página: cada ventana de 6 h cuenta para el día
de su punto medio (hora argentina), así la de 15 a 21 hs es de ese día.
"""
import json
import logging
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)

BASE = "https://noaa-gefs-pds.s3.amazonaws.com"
CARPETA = "_gefs"
MIEMBROS = ["gec00"] + [f"gep{i:02d}" for i in range(1, 31)]
PLAZOS = list(range(6, 169, 6))
PEDIDOS = {("APCP", "surface"), ("TMAX", "2 m above ground"), ("TMIN", "2 m above ground")}
REGION = (-64.6, -55.2, -41.6, -32.6)
CONSERVAR = timedelta(days=60)
HILOS = 4


def url(inicio, miembro, plazo):
    return (f"{BASE}/gefs.{inicio:%Y%m%d}/{inicio:%H}/atmos/pgrb2ap5/"
            f"{miembro}.t{inicio:%H}z.pgrb2a.0p50.f{plazo:03d}")


def ultima_corrida(sesion, corridas_utc=(0, 12), ahora=None):
    """La corrida más nueva que ya está COMPLETA (el último miembro tiene el +168 h), o None."""
    ahora = (ahora or datetime.now(timezone.utc)).astimezone(timezone.utc)
    t = ahora.replace(minute=0, second=0, microsecond=0)
    t -= timedelta(hours=t.hour % 6)
    for _ in range(12):
        if t.hour in corridas_utc:
            r = sesion.get(url(t, MIEMBROS[-1], PLAZOS[-1]) + ".idx", timeout=30)
            if r.status_code == 200:
                return t
        t -= timedelta(hours=6)
    return None


def bajar_uno(inicio, miembro, plazo, sesion, ciudades, region=REGION):
    """{ciudad: {"tmax", "tmin", "lluvia"}} de un miembro y un plazo (°C y mm)."""
    from .gfs import decodificar, leer_indice, tramos
    direccion = url(inicio, miembro, plazo)
    r = sesion.get(direccion + ".idx", timeout=60)
    if r.status_code != 200:
        raise FileNotFoundError(f"el GEFS no tiene {miembro} +{plazo} h")
    campos = {}
    for ini, fin, partes in tramos(leer_indice(r.text), PEDIDOS):
        datos = sesion.get(direccion, headers={"Range": f"bytes={ini}-{'' if fin is None else fin}"}, timeout=120)
        datos.raise_for_status()
        for clave, a, b in partes:
            campos[clave] = decodificar(datos.content[a - ini: None if b is None else b - ini + 1], region)
    salida = {}
    for nombre, (la, lo) in ciudades.items():
        v = {}
        for k, clave, conv in (("tmax", ("TMAX", "2 m above ground"), -273.15), ("tmin", ("TMIN", "2 m above ground"), -273.15),
                               ("lluvia", ("APCP", "surface"), 0.0)):
            c = campos.get(clave)
            if c is None:
                v[k] = None
                continue
            i = min(range(len(c.lat)), key=lambda n: abs(c.lat[n] - la))
            j = min(range(len(c.lon)), key=lambda n: abs(c.lon[n] - lo))
            x = float(c.valores[i, j]) + conv
            v[k] = round(x, 1) if math.isfinite(x) else None
        salida[nombre] = v
    return salida


def carpeta(raiz):
    return Path(raiz) / "cartas" / CARPETA


def corridas(raiz):
    """Las corridas guardadas, la más nueva primero: [(clave, ruta)]."""
    return [(f.stem, f) for f in sorted(carpeta(raiz).glob("[0-9]" * 10 + ".json"), reverse=True)]


def correr(cfg, raiz, sesion, ahora=None, latir=lambda: None):
    """Baja la última corrida completa si todavía no está. -> cuántos mensajes leyó.
    cfg: la sección "gefs" de cartas.yaml."""
    from ..ciudades import CIUDADES_COORD
    inicio = ultima_corrida(sesion, tuple(cfg.get("corridas_utc", (0, 12))), ahora)
    if inicio is None:
        return 0
    clave = f"{inicio:%Y%m%d%H}"
    destino = carpeta(raiz) / f"{clave}.json"
    if destino.exists():
        return 0
    log.info("GEFS: corrida %s, %d miembros x %d plazos", inicio, len(MIEMBROS), len(PLAZOS))
    ciudades = dict(CIUDADES_COORD)
    datos = {c: {k: [[None] * len(PLAZOS) for _ in MIEMBROS] for k in ("tmax", "tmin", "lluvia")} for c in ciudades}

    def tarea(m, p):
        return m, p, bajar_uno(inicio, MIEMBROS[m], PLAZOS[p], sesion, ciudades)
    hechos = 0
    with ThreadPoolExecutor(max_workers=int(cfg.get("hilos", HILOS))) as ex:
        for m in range(len(MIEMBROS)):
            for mm, p, valores in ex.map(lambda p: tarea(m, p), range(len(PLAZOS))):
                for c, v in valores.items():
                    for k in ("tmax", "tmin", "lluvia"):
                        datos[c][k][mm][p] = v[k]
                hechos += 1
            latir()                                       # un miembro listo
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({
        "inicio": inicio.isoformat(), "miembros": MIEMBROS,
        "fin_6h": [(inicio + timedelta(hours=p)).isoformat() for p in PLAZOS],
        "fuente": "Ensamble GEFS de NOAA (31 miembros, 0,5°)", "ciudades": datos,
    }, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(destino)
    limite = (ahora or datetime.now(timezone.utc)) - timedelta(days=float(cfg.get("conservar_dias", CONSERVAR.days)))
    for k, f in corridas(raiz)[1:]:
        try:
            if datetime.strptime(k, "%Y%m%d%H").replace(tzinfo=timezone.utc) < limite:
                f.unlink()
        except ValueError:
            continue
    log.info("GEFS: corrida %s lista", inicio)
    return hechos
