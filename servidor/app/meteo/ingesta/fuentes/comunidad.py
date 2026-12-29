"""
Reportes de la comunidad (formulario de ciencia-ciudadana.html).

Se lee la pestaña "Reportes" de la planilla (la que ya es pública y lee el
sitio) en formato CSV, mediante la API de visualización de Google:

    https://docs.google.com/spreadsheets/d/<ID>/gviz/tq?tqx=out:csv&gid=0

Las columnas se buscan por NOMBRE de encabezado (no por posición), así que
agregar columnas nuevas a la planilla no rompe nada. Las columnas
"Instrumento" y "Periodo" son las nuevas que propone el formulario para
saber con qué se midió la lluvia; si todavía no existen, quedan "sin_dato".
"""
import csv
import hashlib
import io
import logging
import re
from datetime import datetime
from pathlib import Path

from ..base import HORA_ARG, num

log = logging.getLogger(__name__)

URL = "https://docs.google.com/spreadsheets/d/{sheet}/gviz/tq"
# Las columnas de la moderación (estado, origen, cielo...): las crea la web al
# arrancar, y también la ingesta antes de guardar, por si arranca primero.
ESQUEMA = Path(__file__).resolve().parents[2] / "web" / "comunidad.sql"
ESTADOS = {"pendiente": "pendiente", "aprobado": "aprobado", "dudoso": "dudoso", "rechazado": "rechazado"}

# Texto que puede aparecer en la planilla -> valor normalizado de la base.
INSTRUMENTOS = {
    "pluviometro_convencional": "pluviometro_convencional",
    "pluviómetro convencional": "pluviometro_convencional",
    "pluviometro convencional": "pluviometro_convencional",
    "pluviometro_casero": "pluviometro_casero",
    "pluviómetro casero": "pluviometro_casero",
    "pluviometro casero": "pluviometro_casero",
    "estacion_automatica": "estacion_automatica",
    "estación automática": "estacion_automatica",
    "estacion automatica": "estacion_automatica",
    "estimacion": "estimacion",
    "estimación": "estimacion",
}
PERIODOS = {
    "24h_9hs": "24h_9hs", "24 h hasta las 9": "24h_9hs",
    "desde_ultima_lectura": "desde_ultima_lectura", "desde la última lectura": "desde_ultima_lectura",
    "evento": "evento", "solo esta lluvia": "evento",
}


def parsear_fecha(texto):
    """Las fechas de la planilla pueden venir como '10/10/2026 14:23:11',
    '10/10/2026', '2026-10-10 14:23:11'... Se interpretan en hora argentina."""
    t = (texto or "").strip()
    # Primero día/mes (Argentina); si no encaja, mes/día (planilla con
    # configuración regional de EE.UU.: "6/18/2026" no puede ser día/mes).
    for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y",
                "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y",
                "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(t, fmt).replace(tzinfo=HORA_ARG)
        except ValueError:
            pass
    m = re.match(r"Date\((\d+),(\d+),(\d+)(?:,(\d+),(\d+),(\d+))?\)", t)
    if m:  # formato interno de gviz, mes 0-indexado
        a, mes, d, hh, mm, ss = (int(x) if x else 0 for x in m.groups())
        return datetime(a, mes + 1, d, hh, mm, ss, tzinfo=HORA_ARG)
    return None


def _normalizar(texto, tabla):
    return tabla.get((texto or "").strip().lower(), "sin_dato")


def parsear_csv(texto, escuela_a_estacion=None, escuela_a_id=None):
    escuela_a_estacion = escuela_a_estacion or {}
    escuela_a_id = escuela_a_id or {}
    lector = csv.DictReader(io.StringIO(texto))
    reportes = []
    for fila in lector:
        f = {k.strip().lower(): (v or "").strip() for k, v in fila.items() if k}
        ts = parsear_fecha(f.get("fecha"))
        if ts is None or not (f.get("resumen") or f.get("escuela")):
            continue
        escuela = f.get("escuela") or None
        rep = {
            "ts": ts,
            "tipo": (f.get("tipo") or "otro").lower(),
            "escuela": escuela,
            "reportero": f.get("reportero") or None,
            "lluvia_mm": num(f.get("lluvia_mm")),
            "instrumento": _normalizar(f.get("instrumento"), INSTRUMENTOS),
            "periodo": _normalizar(f.get("periodo"), PERIODOS),
            "estacion_id": escuela_a_estacion.get(escuela),
            "escuela_id": escuela_a_id.get(escuela),
            "estado_camino": f.get("estado_camino") or None,
            "resumen": f.get("resumen") or None,
            "imagen_url": f.get("imagen_url") or None,
            "lat": num(f.get("lat")),
            "lon": num(f.get("lon")),
            # Solo cuenta en la importación de "Pendientes": ahí un estado vacío
            # es que nadie lo revisó. (La pestaña publicada se guarda siempre
            # como aprobada: SQL no usa este campo.)
            "estado": (ESTADOS.get((f.get("estado") or "pendiente").strip().lower(), "pendiente")
                       if "estado" in f else "aprobado"),
        }
        clave = "|".join(str(rep[k]) for k in ("ts", "escuela", "reportero", "tipo", "resumen"))
        rep["huella"] = hashlib.sha256(clave.encode()).hexdigest()[:24]
        reportes.append(rep)
    return reportes


def traer(cfg, sesion, pestana=None):
    """La pestaña publicada (gid de la config) o, con `pestana`, otra por su
    nombre (la importación de "Pendientes", ver herramientas/importar_reportes.py)."""
    # headers=1: la primera fila son los títulos (si no, Google a veces lo adivina mal).
    donde = {"sheet": pestana} if pestana else {"gid": cfg.get("gid", "0")}
    r = sesion.get(URL.format(sheet=cfg["sheet_id"]),
                   params={"tqx": "out:csv", **donde, "headers": "1"}, timeout=60)
    r.raise_for_status()
    r.encoding = "utf-8"
    if r.text.lstrip().startswith("<"):
        raise RuntimeError("La planilla devolvió una página web, no un CSV: ¿sigue siendo pública?")
    reportes = parsear_csv(r.text, cfg.get("escuela_a_estacion"),
                           {e["planilla"]: e["id"] for e in cfg.get("escuelas") or [] if e.get("planilla")})
    filas = max(len(r.text.strip().splitlines()) - 1, 0)
    if filas and not reportes:
        primera = r.text.splitlines()[0][:200]
        log.warning("comunidad: %d filas en la planilla pero ninguna se pudo leer. Encabezados: %s",
                    filas, primera)
    return reportes


SQL = """
INSERT INTO reporte_comunidad (ts, tipo, escuela, reportero, lluvia_mm, instrumento, periodo,
    estacion_id, estado_camino, resumen, imagen_url, lat, lon, huella, escuela_id)
VALUES (%(ts)s, %(tipo)s, %(escuela)s, %(reportero)s, %(lluvia_mm)s, %(instrumento)s, %(periodo)s,
    %(estacion_id)s, %(estado_camino)s, %(resumen)s, %(imagen_url)s, %(lat)s, %(lon)s, %(huella)s, %(escuela_id)s)
ON CONFLICT (huella) DO UPDATE SET
    lluvia_mm = EXCLUDED.lluvia_mm, instrumento = EXCLUDED.instrumento,
    periodo = EXCLUDED.periodo, estacion_id = EXCLUDED.estacion_id, escuela_id = EXCLUDED.escuela_id,
    -- Si está en la pestaña publicada, se aprobó en la planilla; salvo que
    -- ya lo haya revisado un coordinador en la plataforma (manda eso).
    estado = CASE WHEN reporte_comunidad.revisado_el IS NULL THEN 'aprobado' ELSE reporte_comunidad.estado END,
    qc = CASE WHEN reporte_comunidad.revisado_el IS NULL THEN 0 ELSE reporte_comunidad.qc END
"""

# La importación de "Pendientes": cada uno con SU estado (lo no aprobado no se
# publica). Lo aprobado ya estaba (misma huella): solo se le corrige el estado.
SQL_PENDIENTES = """
INSERT INTO reporte_comunidad (ts, tipo, escuela, reportero, lluvia_mm, instrumento, periodo,
    estacion_id, estado_camino, resumen, imagen_url, lat, lon, huella, escuela_id, estado, qc)
VALUES (%(ts)s, %(tipo)s, %(escuela)s, %(reportero)s, %(lluvia_mm)s, %(instrumento)s, %(periodo)s,
    %(estacion_id)s, %(estado_camino)s, %(resumen)s, %(imagen_url)s, %(lat)s, %(lon)s, %(huella)s,
    %(escuela_id)s, %(estado)s, CASE WHEN %(estado)s = 'aprobado' THEN 0 ELSE 4 END)
ON CONFLICT (huella) DO UPDATE SET
    estado = CASE WHEN reporte_comunidad.revisado_el IS NULL THEN EXCLUDED.estado ELSE reporte_comunidad.estado END,
    qc = CASE WHEN reporte_comunidad.revisado_el IS NULL THEN EXCLUDED.qc ELSE reporte_comunidad.qc END
"""


def preparar(conn):
    conn.execute(ESQUEMA.read_text(encoding="utf-8"))


def guardar(conn, reportes, sql=SQL):
    preparar(conn)
    with conn.cursor() as cur:
        cur.executemany(sql, reportes)
        n = cur.rowcount
    conn.commit()
    return max(n, 0)
