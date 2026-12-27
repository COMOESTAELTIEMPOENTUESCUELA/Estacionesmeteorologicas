"""
ALERTAS DEL SMN (formato CAP 1.2): leerlas, guardarlas y ver qué pasó.

DE DÓNDE SALEN
El SMN publica sus alertas en CAP (Common Alerting Protocol), el estándar
internacional para avisos: la OMM registra https://ssl.smn.gob.ar/CAP/AR.php
como su canal oficial. Esa página lista los avisos vigentes, cada uno con un
enlace a su XML; también hay un RSS de los avisos a muy corto plazo. Es el canal
que el SMN ofrece para que otros sistemas los lean: no es "scraping" de su web.

CÓMO ES UN CAP (lo que se usa de él)
  <alert>
    <identifier>   único de cada mensaje (un archivo por zona)
    <sent>         cuándo se emitió
    <msgType>      Alert (nuevo) | Update (reemplaza a otro) | Cancel
    <references>   a qué mensajes anteriores actualiza o cancela
    <info>
      <event> <severity> <urgency> <certainty>
      <onset> <expires>   desde y hasta cuándo rige
      <description> <instruction>
      <area><areaDesc/><polygon>lat,lon lat,lon ...</polygon></area>

Solo se pueden guardar las que se publiquen desde que esto anda: el canal
muestra las vigentes, no el historial.

QUÉ PASÓ (analizar)
Con lo que ya hay en la base, dentro del polígono y entre onset y expires:
- estaciones (de todas las redes) adentro: lluvia total, ráfaga máxima,
  temperaturas extremas y si algún SYNOP informó tormenta (ww);
- destellos del GLM guardados (solo las horas en que se armó el mapa de rayos
  de Buenos Aires: es parcial, se aclara cuántas horas había);
- "indicios": se compara con los números que da el propio texto de la alerta
  ("entre 30 y 70 mm", "ráfagas de hasta 90 km/h"). Son INDICIOS: con pocas
  estaciones adentro, que no se haya medido no quiere decir que no pasó.
"""
import csv
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

NS = {"c": "urn:oasis:names:tc:emergency:cap:1.2"}
LISTA = "https://ssl.smn.gob.ar/CAP/AR.php"
RSS_CORTO_PLAZO = "https://ssl.smn.gob.ar/feeds/CAP/avisocortoplazo/rss_acpCAP.xml"
ENLACE = re.compile(r"""https?://[\w.-]*smn\.gob\.ar/feeds/CAP/[^"'<>\s]+?\.xml""")

# Nivel de la alerta según la "severidad" CAP. Según cómo publica el SMN:
# amarillo = Moderate, naranja = Severe, rojo = Extreme (Minor: aviso menor).
NIVEL = {"Minor": "menor", "Moderate": "amarillo", "Severe": "naranja", "Extreme": "rojo"}

PRODUCTO_RAYOS = "satelite_rayos_bsas"      # el mapa de rayos que guarda los destellos (cartas.yaml)
MAX_ESTACIONES = 300

ESQUEMA = """
CREATE TABLE IF NOT EXISTS alerta_smn (
    id          bigserial PRIMARY KEY,
    identifier  text        NOT NULL UNIQUE,
    url         text        NOT NULL,
    tipo        text        NOT NULL,          -- alerta | corto_plazo
    sent        timestamptz NOT NULL,
    msg_type    text        NOT NULL,          -- Alert | Update | Cancel
    referencias jsonb       NOT NULL DEFAULT '[]',   -- identifiers a los que actualiza o cancela
    evento      text,
    severidad   text,
    urgencia    text,
    certeza     text,
    nivel       text,
    onset       timestamptz,
    expires     timestamptz,
    titulo      text,
    descripcion text,
    instruccion text,
    areas       jsonb       NOT NULL DEFAULT '[]',   -- [{"desc", "poligonos": [[[lat, lon], ...]]}]
    caja        jsonb,                              -- [lat mín, lat máx, lon mín, lon máx]
    xml         text        NOT NULL,
    capturado   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS alerta_smn_onset ON alerta_smn (onset);
CREATE INDEX IF NOT EXISTS alerta_smn_sent ON alerta_smn (sent);
"""


def enlaces(texto):
    """Los enlaces a XML CAP de la página o del RSS, sin repetir y en orden."""
    return list(dict.fromkeys(m.group(0).replace("&amp;", "&") for m in ENLACE.finditer(texto or "")))


def _t(el, nombre):
    x = el.find(f"c:{nombre}", NS) if el is not None else None
    return x.text.strip() if x is not None and x.text and x.text.strip() else None


def _fecha(s):
    return datetime.fromisoformat(s) if s else None


def poligono(texto):
    """'lat,lon lat,lon ...' -> [[lat, lon], ...] (se ignora lo que no se entienda)."""
    puntos = []
    for par in (texto or "").split():
        try:
            la, lo = (float(x) for x in par.split(","))
        except ValueError:
            continue
        if -90 <= la <= 90 and -180 <= lo <= 180:
            puntos.append([la, lo])
    return puntos if len(puntos) >= 3 else None


def leer_cap(contenido):
    """Bytes de un XML CAP 1.2 -> dict listo para guardar (ValueError si no lo es)."""
    try:
        raiz = ET.fromstring(contenido)
    except ET.ParseError as ex:
        raise ValueError(f"no es XML: {ex}")
    if raiz.tag != "{urn:oasis:names:tc:emergency:cap:1.2}alert":
        raise ValueError("no es un CAP 1.2")
    ident, sent = _t(raiz, "identifier"), _fecha(_t(raiz, "sent"))
    if not ident or not sent:
        raise ValueError("CAP sin identifier o sin sent")
    # references: "remitente,identifier,enviado" separados por espacios.
    refs = [r.split(",")[1] for r in (_t(raiz, "references") or "").split() if r.count(",") >= 2]
    info = raiz.find("c:info", NS)              # el SMN manda una sola (en español)
    areas = []
    for a in (info.findall("c:area", NS) if info is not None else []):
        pols = [p for p in (poligono(x.text) for x in a.findall("c:polygon", NS)) if p]
        areas.append({"desc": _t(a, "areaDesc"), "poligonos": pols})
    todos = [pt for a in areas for p in a["poligonos"] for pt in p]
    caja = ([min(p[0] for p in todos), max(p[0] for p in todos), min(p[1] for p in todos), max(p[1] for p in todos)]
            if todos else None)
    sev = _t(info, "severity")
    return {"identifier": ident, "sent": sent, "msg_type": _t(raiz, "msgType") or "Alert", "referencias": refs,
            "evento": _t(info, "event"), "severidad": sev, "urgencia": _t(info, "urgency"), "certeza": _t(info, "certainty"),
            "nivel": NIVEL.get(sev), "onset": _fecha(_t(info, "onset")) or _fecha(_t(info, "effective")) or sent,
            "expires": _fecha(_t(info, "expires")), "titulo": _t(info, "headline"),
            "descripcion": _t(info, "description"), "instruccion": _t(info, "instruction"),
            "areas": areas, "caja": caja}


def lote(identifier):
    """Las alertas de una misma emisión comparten el identifier salvo el último
    número (uno por zona): ...2026.12.27.12.27.27.10 -> ...2026.12.27.12.27.27.
    Las <references> de una actualización apuntan a veces al lote entero."""
    return identifier.rsplit(".", 1)[0]


def estados(alertas, ahora=None):
    """Agrega a cada alerta "estado": cancelada | reemplazada | vigente | futura | vencida."""
    ahora = ahora or datetime.now(timezone.utc)
    referidas, canceladas = set(), set()
    for a in alertas:
        for r in a.get("referencias") or []:
            (canceladas if a["msg_type"] == "Cancel" else referidas).add(r)
    for a in alertas:
        claves = {a["identifier"], lote(a["identifier"])}
        if a["msg_type"] == "Cancel" or claves & canceladas:
            a["estado"] = "cancelada"
        elif claves & referidas:
            a["estado"] = "reemplazada"
        elif a["expires"] and a["expires"] < ahora:
            a["estado"] = "vencida"
        elif a["onset"] and a["onset"] > ahora:
            a["estado"] = "futura"
        else:
            a["estado"] = "vigente"
    return alertas


def adentro(lat, lon, pol):
    """¿El punto está dentro del polígono [[lat, lon], ...]? (rayo hacia el este)."""
    dentro, n = False, len(pol)
    for i in range(n):
        (y1, x1), (y2, x2) = pol[i], pol[i - 1]
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            dentro = not dentro
    return dentro


def en_alguna(lat, lon, areas):
    return any(adentro(lat, lon, p) for a in areas for p in a["poligonos"])


# ---------------------------------------------------------------------------
# Qué pasó
# ---------------------------------------------------------------------------
def umbrales(descripcion):
    """Los números del texto: lluvia "entre 30 y 70 mm" y ráfagas "de hasta 90 km/h"."""
    d = (descripcion or "").lower()
    u = {}
    m = re.search(r"entre (\d+) y (\d+) mm", d)
    if m:
        u["lluvia_mm"] = [int(m.group(1)), int(m.group(2))]
    m = re.search(r"r[aá]fagas[^.]*?(\d+) ?km/h", d)
    if m:
        u["rafaga_kmh"] = int(m.group(1))
    return u


def _estaciones(conn, a):
    la0, la1, lo0, lo1 = a["caja"]
    filas = conn.execute("""SELECT id, nombre, red, lat, lon FROM estacion
                            WHERE lat BETWEEN %s AND %s AND lon BETWEEN %s AND %s""", (la0, la1, lo0, lo1)).fetchall()
    return [f for f in filas if en_alguna(f[3], f[4], a["areas"])][:MAX_ESTACIONES]


def _observado(conn, ids, desde, hasta):
    from .cartas.rayos import WW_TORMENTA
    datos = {i: {} for i in ids}
    for est, var, ts, v in conn.execute("""
            SELECT estacion_id, variable, ts, valor FROM observacion
            WHERE estacion_id = ANY(%s) AND ts > %s AND ts <= %s AND qc <> 4
              AND variable IN ('precip', 'precip_1h', 'racha', 'viento_vel', 'temp', 'tmax', 'tmin', 'ww')""",
            (list(ids), desde, hasta)):
        datos[est].setdefault(var, []).append((ts, v))
    salida = {}
    for i, d in datos.items():
        lluvia = d.get("precip") or d.get("precip_1h")   # una sola de las dos: si no, se sumaría dos veces
        rachas = d.get("racha") or []
        tormenta = sorted(ts for ts, v in d.get("ww", []) if int(v) in WW_TORMENTA)
        temps = [v for ts, v in d.get("temp", []) + d.get("tmax", []) + d.get("tmin", [])]
        r = {"lluvia_mm": round(sum(v for _, v in lluvia), 1) if lluvia else None,
             "rafaga_kmh": round(max(v for _, v in rachas) * 3.6) if rachas else None,
             "viento_max_kmh": round(max(v for _, v in d["viento_vel"]) * 3.6) if d.get("viento_vel") else None,
             "tmax": max(temps) if temps else None, "tmin": min(temps) if temps else None,
             "tormenta": [t.isoformat() for t in tormenta[:3]], "datos": sum(len(x) for x in d.values())}
        if rachas:
            r["rafaga_ts"] = max(rachas, key=lambda x: x[1])[0].isoformat()
        salida[i] = r
    return salida


def _rayos(archivo_dir, a, desde, hasta):
    """Destellos del GLM guardados (CSV de cada mapa de rayos: los 60 min previos a su hora)."""
    if not archivo_dir:
        return None
    base = Path(archivo_dir) / "cartas" / "_rayos" / PRODUCTO_RAYOS
    horas, n, primero, ultimo = 0, 0, None, None
    t = desde.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    fin = hasta.astimezone(timezone.utc) + timedelta(hours=1)
    while t <= fin:
        f = base / f"{t:%Y}" / f"{t:%m}" / f"{PRODUCTO_RAYOS}_{t:%Y%m%d%H}.csv"
        if f.exists():
            horas += 1
            with open(f, encoding="utf-8") as fh:
                for fila in csv.DictReader(fh):
                    ts = datetime.fromisoformat(fila["ts_utc"].replace("Z", "+00:00"))
                    if desde <= ts <= hasta and en_alguna(float(fila["lat"]), float(fila["lon"]), a["areas"]):
                        n += 1
                        primero, ultimo = min(primero or ts, ts), max(ultimo or ts, ts)
        t += timedelta(hours=1)
    return {"horas_con_archivo": horas, "destellos": n,
            "primero": primero.isoformat() if primero else None, "ultimo": ultimo.isoformat() if ultimo else None}


def analizar(conn, a, archivo_dir=None, ahora=None):
    """a: una fila de alerta_smn (dict). Lo observado dentro del área mientras regía."""
    ahora = ahora or datetime.now(timezone.utc)
    if not a.get("caja") or not a.get("onset") or not a.get("expires"):
        return {"aviso": "La alerta no trae polígono o período: no se puede cruzar con lo observado."}
    desde, hasta = a["onset"], min(a["expires"], ahora)
    if hasta <= desde:
        return {"aviso": "Todavía no empezó a regir."}
    ests = _estaciones(conn, a)
    obs = _observado(conn, [e[0] for e in ests], desde, hasta) if ests else {}
    filas = [{"id": e[0], "nombre": e[1], "red": e[2], "lat": e[3], "lon": e[4], **obs.get(e[0], {})} for e in ests]
    con_datos = [f for f in filas if f.get("datos")]
    con_datos.sort(key=lambda f: (-(f.get("lluvia_mm") or 0), -(f.get("rafaga_kmh") or 0)))
    rayos = _rayos(archivo_dir, a, desde, hasta)
    u = umbrales(a.get("descripcion"))
    indicios = []

    def maximo(campo):
        v = [f[campo] for f in con_datos if f.get(campo) is not None]
        return (max(v), next(f["nombre"] for f in con_datos if f.get(campo) == max(v))) if v else (None, None)

    if "lluvia_mm" in u:
        mx, donde = maximo("lluvia_mm")
        lo = u["lluvia_mm"][0]
        indicios.append({"que": "lluvia", "esperado": f"{u['lluvia_mm'][0]} a {u['lluvia_mm'][1]} mm",
                         "medido": None if mx is None else f"{mx:g} mm en {donde}",
                         "resultado": "sin datos" if mx is None else "se alcanzó" if mx >= lo else "cerca" if mx >= 0.7 * lo else "no se alcanzó"})
    if "rafaga_kmh" in u:
        mx, donde = maximo("rafaga_kmh")
        lo = u["rafaga_kmh"]
        indicios.append({"que": "ráfagas", "esperado": f"hasta {lo} km/h",
                         "medido": None if mx is None else f"{mx} km/h en {donde}",
                         "resultado": "sin datos" if mx is None else "se alcanzó" if mx >= lo else "cerca" if mx >= 0.8 * lo else "no se alcanzó"})
    if "tormenta" in (a.get("evento") or "").lower():
        synop = [f["nombre"] for f in con_datos if f.get("tormenta")]
        glm = (rayos or {}).get("destellos") or 0
        partes = []
        if synop:
            partes.append(f"SYNOP con tormenta en {', '.join(synop[:4])}")
        if glm:
            partes.append(f"{glm} destellos del GLM adentro")
        hay_datos = con_datos or (rayos or {}).get("horas_con_archivo")
        indicios.append({"que": "tormentas", "esperado": "tormentas en el área",
                         "medido": "; ".join(partes) or None,
                         "resultado": "hubo" if partes else "no se vio" if hay_datos else "sin datos"})
    return {"desde": desde.isoformat(), "hasta": hasta.isoformat(), "en_curso": a["expires"] > ahora,
            "umbrales": u, "indicios": indicios, "estaciones": con_datos,
            "estaciones_sin_datos": len(filas) - len(con_datos), "rayos": rayos}

