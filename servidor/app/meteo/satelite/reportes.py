"""
Los reportes de cielo de las escuelas, comparados con el satélite (como GLOBE).

Para cada reporte de cielo (o de niebla) se busca el escaneo del GOES-19 más
cercano a esa hora (disco completo, cada 10 min) y se miran los píxeles en un
círculo de RADIO_KM alrededor de la escuela, en tres productos de NOAA
(nivel 2, del mismo bucket público que ya usamos):

    ABI-L2-ACMF   máscara de nubes (BCM: 0 despejado, 1 nublado), ~2 km
    ABI-L2-ACHAF  altura del tope de las nubes (HT, metros), ~10 km
    ABI-L2-ACTPF  fase del tope (agua líquida, sobreenfriada, mixta, hielo)

Con eso: fracción del círculo cubierta -> "octas del satélite", y la altura
del tope -> nubes bajas, medias o altas. Se compara con lo que anotaron los
chicos y se arma un mensaje para ellos («¡coinciden!» o por qué no).

Se lee SOLO la ventanita alrededor del punto (lectura parcial por HTTP, como
procesar.py): unos cientos de KB por producto, no los 20 MB del archivo.

El satélite mira desde arriba y los chicos desde abajo: cuando no coinciden
no es que alguien «se equivocó». Los cirros finos y los cúmulos chiquitos
(más chicos que un píxel) se le escapan al satélite; con varias capas, el
satélite solo ve la de arriba. Para eso sirve comparar.
"""
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import h5netcdf
import numpy as np

from .proyeccion import ParametrosGeo, ventana_de_recorte, xy_a_latlon
from .remoto import ArchivoRemoto

log = logging.getLogger(__name__)

BUCKET = "noaa-goes19"
RADIO_KM = 12            # el cielo que ve una persona: ~10 km a la redonda para nubes bajas
TOLERANCIA_MIN = 10      # el escaneo tiene que estar a menos de esto del reporte
ESPERA_MIN = 90          # NOAA publica la altura del tope con ~1 h de demora
PRODUCTOS = {             # clave -> (producto en el bucket, variables)
    "mascara": ("ABI-L2-ACMF", ("BCM",)),
    "altura": ("ABI-L2-ACHAF", ("HT",)),
    "fase": ("ABI-L2-ACTPF", ("Phase",)),
}
NS = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
INICIO = re.compile(r"_s(\d{14})_")

# Nubes por altura de la base (OMM, latitudes medias): baja < 2 km, media 2-6 km, alta > 6 km.
NIVEL_NUBE = {"cumulus": "bajas", "stratus": "bajas", "stratocumulus": "bajas", "nimbostratus": "bajas",
              "altocumulus": "medias", "altostratus": "medias", "cirrus": "altas", "cumulonimbus": "bajas"}
FASES = {1: "agua", 2: "agua sobreenfriada", 3: "mixta", 4: "hielo"}

ESQUEMA = """
CREATE TABLE IF NOT EXISTS reporte_satelite (
    reporte_id  bigint PRIMARY KEY REFERENCES reporte_comunidad(id) ON DELETE CASCADE,
    calculado   timestamptz NOT NULL DEFAULT now(),
    escaneo     timestamptz,            -- el escaneo del GOES usado
    resultado   jsonb,                  -- ver comparar()
    error       text                    -- si no se pudo (sin escaneo cerca, etc.)
);
"""


def _inicio(clave):
    m = INICIO.search(clave)
    if not m:
        return None
    s = m.group(1)
    return (datetime(int(s[:4]), 1, 1, int(s[7:9]), int(s[9:11]), int(s[11:13]), tzinfo=timezone.utc)
            + timedelta(days=int(s[4:7]) - 1))


def buscar(sesion, producto, ts, bucket=BUCKET):
    """El archivo de ese producto con el escaneo más cercano a ts (o None)."""
    mejor = None
    for hora in {(ts - timedelta(minutes=TOLERANCIA_MIN)).replace(minute=0, second=0, microsecond=0),
                 ts.replace(minute=0, second=0, microsecond=0),
                 (ts + timedelta(minutes=TOLERANCIA_MIN)).replace(minute=0, second=0, microsecond=0)}:
        r = sesion.get(f"https://{bucket}.s3.amazonaws.com/",
                       params={"list-type": "2", "prefix": f"{producto}/{hora:%Y}/{hora:%j}/{hora:%H}/"}, timeout=30)
        r.raise_for_status()
        for obj in ET.fromstring(r.content).findall("s3:Contents", NS):
            clave = obj.findtext("s3:Key", namespaces=NS)
            t = _inicio(clave or "")
            # el escaneo de "las 12:00" arranca 12:00:21 y dura ~10 min: se compara con su mitad
            if t and abs((t + timedelta(minutes=5) - ts).total_seconds()) <= TOLERANCIA_MIN * 60:
                d = abs((t + timedelta(minutes=5) - ts).total_seconds())
                if mejor is None or d < mejor[0]:
                    mejor = (d, clave, t)
    return (f"https://{bucket}.s3.amazonaws.com/{mejor[1]}", mejor[2]) if mejor else (None, None)


def _escalar(var, sl):
    crudo = var[sl]
    a = crudo.astype("float64") * float(var.attrs.get("scale_factor", 1.0)) + float(var.attrs.get("add_offset", 0.0))
    relleno = var.attrs.get("_FillValue")
    if relleno is not None:
        a[crudo == relleno] = np.nan
    return a


def leer_circulo(url, lat, lon, variables, sesion=None, radio_km=RADIO_KM):
    """Los valores de los píxeles a menos de radio_km del punto: {variable: array 1D}."""
    d = radio_km / 111.0 + 0.05
    region = (lon - d / np.cos(np.radians(lat)), lon + d / np.cos(np.radians(lat)), lat - d, lat + d)
    remoto = ArchivoRemoto(url, sesion=sesion, tam_bloque=256 * 1024)
    with h5netcdf.File(remoto, "r") as nc:
        geo = ParametrosGeo.desde_atributos(nc.variables["goes_imager_projection"].attrs)
        x = _escalar(nc.variables["x"], slice(None))
        y = _escalar(nc.variables["y"], slice(None))
        f0, f1, c0, c1 = ventana_de_recorte(x, y, region, geo, margen_px=1)
        la, lo = xy_a_latlon(*np.meshgrid(x[c0:c1], y[f0:f1]), geo)
        dist = 6371 * np.hypot(np.radians(la - lat), np.radians(lo - lon) * np.cos(np.radians(lat)))
        dentro = dist <= radio_km
        if not dentro.any():                         # píxel más grande que el círculo: el más cercano
            dentro = dist == np.nanmin(dist)
        return {v: _escalar(nc.variables[v], (slice(f0, f1), slice(c0, c1)))[dentro] for v in variables}


def niveles_observados(cielo):
    return sorted({NIVEL_NUBE[n] for n in (cielo or {}).get("nubes") or [] if n in NIVEL_NUBE}
                  | ({"altas"} if "cumulonimbus" in ((cielo or {}).get("nubes") or []) else set()))


def comparar(tipo, cielo, mascara, altura=None, fase=None):
    """Lo que vio el satélite y cómo se compara con el reporte. Todo número
    redondeado: es para mostrar, no para hacer cuentas finas."""
    bcm = mascara[~np.isnan(mascara)]
    if not bcm.size:
        return None
    frac = float((bcm >= 1).mean())
    sat_octas = int(round(frac * 8))
    ht = altura[~np.isnan(altura)] if altura is not None else np.array([])
    altura_km = round(float(np.median(ht)) / 1000, 1) if ht.size and frac >= 0.1 else None
    nivel = None if altura_km is None else "bajas" if altura_km < 2 else "medias" if altura_km < 6 else "altas"
    fs = fase[(~np.isnan(fase)) & (fase >= 1) & (fase <= 4)] if fase is not None else np.array([])
    fase_txt = FASES.get(int(np.bincount(fs.astype(int)).argmax())) if fs.size else None
    r = {"sat_octas": sat_octas, "fraccion": round(frac, 2), "altura_km": altura_km, "nivel": nivel,
         "fase": fase_txt, "pixeles": int(bcm.size)}
    obs = (cielo or {}).get("octas")
    if tipo == "niebla" and obs is None:
        obs = 8
    obs_niveles = ["bajas"] if tipo == "niebla" else niveles_observados(cielo)
    if obs is not None:
        dif = int(obs) - sat_octas
        r["cobertura"] = "coincide" if abs(dif) <= 2 else "mas_suelo" if dif > 0 else "mas_satelite"
    if nivel and obs_niveles:
        r["nivel_coincide"] = nivel in obs_niveles
    r["mensaje"] = mensaje(r, obs, obs_niveles)
    return r


def mensaje(r, obs, obs_niveles):
    """El texto para los chicos: corto, positivo y que enseñe algo."""
    s = r["sat_octas"]
    partes = []
    if obs is None:
        partes.append(f"🛰️ El satélite vio el cielo {s}/8 cubierto.")
    elif r["cobertura"] == "coincide":
        partes.append(f"🛰️ ¡Coinciden! Vos viste {obs}/8 de cielo cubierto y el satélite, {s}/8.")
    elif r["cobertura"] == "mas_suelo":
        partes.append(f"🛰️ Vos viste más nubes que el satélite ({obs}/8 contra {s}/8). Pasa con nubes finas, como los cirros, "
                      "o con nubes más chicas que lo que ve el satélite: por eso tu observación es tan importante.")
    else:
        partes.append(f"🛰️ El satélite vio más nubes que vos ({s}/8 contra {obs}/8). Puede ser una capa alta muy fina, "
                      "que desde abajo casi no se nota, o nubes que estaban lejos, cerca del horizonte.")
    if r["nivel"]:
        partes.append(f"Según el satélite, el tope de las nubes estaba a unos {str(r['altura_km']).replace('.', ',')} km de altura: nubes {r['nivel']}"
                      + (f", de {r['fase']}" if r["fase"] else "") + ".")
        if r.get("nivel_coincide") is True:
            partes.append("¡Como las que anotaste!")
        elif r.get("nivel_coincide") is False:
            partes.append(f"Vos anotaste nubes {' y '.join(obs_niveles)}: a veces hay varias capas y el satélite "
                          "solo ve la de más arriba, y vos, la de más abajo.")
    return " ".join(partes)


def procesar(conn, sesion, limite=15, dias=60, ahora=None):
    """Compara los reportes de cielo y niebla que todavía no tienen satélite.
    -> cuántos se calcularon."""
    ahora = ahora or datetime.now(timezone.utc)
    from ..web.comunidad import _escuela as escuela_por_id
    with conn.cursor() as cur:
        cur.execute(ESQUEMA)
        cur.execute("""
            SELECT r.id, r.ts, r.tipo, r.cielo, r.escuela_id, r.lat, r.lon
            FROM reporte_comunidad r LEFT JOIN reporte_satelite s ON s.reporte_id = r.id
            WHERE s.reporte_id IS NULL AND r.tipo IN ('cielo', 'niebla') AND r.estado <> 'rechazado'
              AND r.ts BETWEEN %s AND %s
            ORDER BY r.ts DESC LIMIT %s""", (ahora - timedelta(days=dias), ahora - timedelta(minutes=ESPERA_MIN), limite))
        filas = cur.fetchall()
    conn.commit()
    hechos = 0
    for id_, ts, tipo, cielo, escuela_id, lat, lon in filas:
        esc = escuela_por_id(escuela_id) if escuela_id else None
        if esc:
            lat, lon = esc["lat"], esc["lon"]
        resultado, escaneo, error = None, None, None
        try:
            if lat is None or lon is None:
                raise ValueError("el reporte no tiene ubicación")
            datos = {}
            for k, (prod, variables) in PRODUCTOS.items():
                url, t = buscar(sesion, prod, ts)
                if url is None:
                    if k == "mascara":
                        raise ValueError(f"no hay escaneo del GOES a menos de {TOLERANCIA_MIN} min")
                    continue
                escaneo = escaneo or t
                datos[k] = leer_circulo(url, lat, lon, variables, sesion)[variables[0]]
            resultado = comparar(tipo, cielo, datos["mascara"], datos.get("altura"), datos.get("fase"))
            if resultado is None:
                raise ValueError("el satélite no tiene datos buenos sobre la escuela")
            hechos += 1
        except Exception as ex:                       # queda anotado; no se reintenta en cada vuelta
            error = f"{type(ex).__name__}: {ex}"[:300]
            log.info("satélite y reporte %s: %s", id_, error)
            if isinstance(ex, OSError) and ahora - ts < timedelta(days=2):
                continue                               # un corte de red: se reintenta en la próxima vuelta
        from psycopg.types.json import Jsonb
        with conn.cursor() as cur:
            cur.execute("""INSERT INTO reporte_satelite (reporte_id, escaneo, resultado, error) VALUES (%s, %s, %s, %s)
                           ON CONFLICT (reporte_id) DO UPDATE SET escaneo = EXCLUDED.escaneo, resultado = EXCLUDED.resultado,
                               error = EXCLUDED.error, calculado = now()""",
                        (id_, escaneo, Jsonb(resultado) if resultado else None, error))
        conn.commit()
    return hechos
