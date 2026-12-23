"""
SEGUIMIENTO DE CELDAS DE TORMENTA CON RAYOS (GLM del GOES-19) · EXPERIMENTAL, solo
coordinadores y administradores.

Sin radar: los destellos del GLM marcan bastante bien los NÚCLEOS convectivos
(donde hay rayos hay corriente ascendente fuerte). Si se agrupan los destellos
cercanos en "celdas" cada pocos minutos y se sigue cada celda en el tiempo, el
desplazamiento de su centro da la velocidad y la dirección REALES de la tormenta.

PASOS
1. Destellos de la región en el período (rayos.listar_glm / leer_destellos: un
   archivo cada 20 s; se bajan con varios hilos).
2. Ventanas de `ventana_min` minutos (10 por omisión).
3. AGRUPAR (en cada ventana): se ponen los destellos en una grilla de `paso_km`
   (8 km, más o menos el píxel del GLM) y se juntan las casillas vecinas (las 8
   de alrededor) con destellos: cada grupo conectado con al menos `min_destellos`
   es una celda. Su centro: el promedio de sus destellos.
4. SEGUIR: cada celda de una ventana se empareja con la celda abierta más
   cercana a donde se esperaba que estuviera (su última posición más su velocidad
   hasta ese momento), si está a menos de `max_km`. Las que no se emparejan
   empiezan una trayectoria nueva; una trayectoria sin celda por más de una
   ventana se cierra.
5. VELOCIDAD: recta de mínimos cuadrados de la posición (en km, plano tangente)
   contra el tiempo, con al menos 3 ventanas (20 min). El desvío de los puntos
   respecto de la recta (rms) dice qué tan confiable es.

LIMITACIONES (se muestran en la página)
- Solo ve celdas con rayos: la lluvia sin actividad eléctrica no aparece.
- Píxel del GLM ~8-10 km y error de paralaje (la posición es la del tope).
- De día el GLM detecta algo menos.
- Si dos celdas se juntan o una se parte, el centro "salta": la recta lo
  suaviza, pero esas trayectorias quedan con confianza baja.
- Un sistema grande (línea de tormentas, complejo convectivo) queda como UNA
  "celda": su centro se corre también porque CRECE (núcleos nuevos de un lado),
  no solo porque se mueve. Las trayectorias con radio mediano de más de 25 km se
  marcan como "sistema" y su confianza no pasa de media (en las tormentas del
  08/12/2026 a la noche, un sistema que crecía daba 47 km/h hacia el SSO
  mientras las celdas de alrededor iban hacia el E).

Direcciones: "hacia" = hacia dónde va (0° = norte, 90° = este); "desde" = de
dónde viene (como el viento).
"""
import json
import logging
import math
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

REGION = (-64.0, -53.0, -41.3, -30.0)      # la del mapa de rayos de Buenos Aires (cartas.yaml)
PARAM = {"ventana_min": 10, "paso_km": 8.0, "min_destellos": 3, "max_km": 30.0, "min_ventanas": 3,
         "radio_sistema_km": 25.0}     # radio mediano desde el que es un SISTEMA (no una celda): ver analizar()
KM_LAT = 110.57
RUMBOS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSO", "SO", "OSO", "O", "ONO", "NO", "NNO"]


def a_km(lat, lon, lat0, lon0):
    """Plano tangente local: (x este, y norte) en km."""
    return (lon - lon0) * 111.32 * math.cos(math.radians(lat0)), (lat - lat0) * KM_LAT


def de_km(x, y, lat0, lon0):
    return lat0 + y / KM_LAT, lon0 + x / (111.32 * math.cos(math.radians(lat0)))


def rumbo(grados):
    return RUMBOS[round((grados % 360) / 22.5) % 16]


def agrupar(puntos, lat0, lon0, paso_km=PARAM["paso_km"], min_destellos=PARAM["min_destellos"]):
    """puntos: [(lat, lon)] -> [{"lat", "lon", "n", "radio_km"}] (las celdas de una ventana)."""
    casillas = {}
    for k, (la, lo) in enumerate(puntos):
        x, y = a_km(la, lo, lat0, lon0)
        casillas.setdefault((math.floor(y / paso_km), math.floor(x / paso_km)), []).append(k)
    vistas, celdas = set(), []
    for inicio in casillas:
        if inicio in vistas:
            continue
        pila, miembros = [inicio], []
        vistas.add(inicio)
        while pila:                                     # recorrido de las casillas conectadas
            i, j = pila.pop()
            miembros += casillas[(i, j)]
            for di in (-1, 0, 1):
                for dj in (-1, 0, 1):
                    v = (i + di, j + dj)
                    if v in casillas and v not in vistas:
                        vistas.add(v)
                        pila.append(v)
        if len(miembros) < min_destellos:
            continue
        la = float(np.mean([puntos[m][0] for m in miembros]))
        lo = float(np.mean([puntos[m][1] for m in miembros]))
        radio = max(math.hypot(*a_km(puntos[m][0], puntos[m][1], la, lo)) for m in miembros)
        celdas.append({"lat": round(la, 4), "lon": round(lo, 4), "n": len(miembros), "radio_km": round(radio, 1)})
    return sorted(celdas, key=lambda c: -c["n"])


def velocidad(puntos, lat0, lon0, min_ventanas=PARAM["min_ventanas"]):
    """puntos: [(minutos, lat, lon)] de una trayectoria -> velocidad o None."""
    if len(puntos) < min_ventanas:
        return None
    t = np.array([p[0] for p in puntos], dtype=float) / 60.0            # horas
    if t.max() - t.min() < 0.3:
        return None
    xy = np.array([a_km(p[1], p[2], lat0, lon0) for p in puntos])
    A = np.vstack([t, np.ones_like(t)]).T
    (u, x0), *_ = np.linalg.lstsq(A, xy[:, 0], rcond=None)
    (v, y0), *_ = np.linalg.lstsq(A, xy[:, 1], rcond=None)
    rms = float(np.sqrt(np.mean((xy[:, 0] - (u * t + x0)) ** 2 + (xy[:, 1] - (v * t + y0)) ** 2)))
    hacia = math.degrees(math.atan2(u, v)) % 360
    conf = "alta" if len(puntos) >= 4 and rms < 5 else "media" if rms < 10 else "baja"
    return {"kmh": round(math.hypot(u, v), 1), "u": round(float(u), 1), "v": round(float(v), 1),
            "hacia": round(hacia), "hacia_txt": rumbo(hacia), "desde": round((hacia + 180) % 360), "desde_txt": rumbo(hacia + 180),
            "rms_km": round(rms, 1), "confianza": conf}


def seguir(ventanas, p=PARAM):
    """ventanas: [(minutos, [celdas])] en orden -> [trayectorias]: {"id", "puntos": [[minutos, lat, lon, n, radio_km]]}."""
    abiertas, cerradas, siguiente = [], [], 1
    for minutos, celdas in ventanas:
        # Posición esperada de cada trayectoria abierta en este momento.
        esperadas = []
        for tr in abiertas:
            m0, la, lo = tr["puntos"][-1][:3]
            if len(tr["puntos"]) >= 2:
                m1, la1, lo1 = tr["puntos"][-2][:3]
                f = (minutos - m0) / max(m0 - m1, 1e-6)
                x, y = a_km(la, lo, la1, lo1)
                la, lo = de_km(x * (1 + f), y * (1 + f), la1, lo1)
            esperadas.append((la, lo))
        pares = sorted((math.hypot(*a_km(c["lat"], c["lon"], *esperadas[i])), i, j)
                       for i in range(len(abiertas)) for j, c in enumerate(celdas))
        usadas_t, usadas_c = set(), set()
        for d, i, j in pares:
            if d > p["max_km"] or i in usadas_t or j in usadas_c:
                continue
            usadas_t.add(i); usadas_c.add(j)
            c = celdas[j]
            abiertas[i]["puntos"].append([minutos, c["lat"], c["lon"], c["n"], c["radio_km"]])
        for j, c in enumerate(celdas):
            if j not in usadas_c:
                abiertas.append({"id": siguiente, "puntos": [[minutos, c["lat"], c["lon"], c["n"], c["radio_km"]]]})
                siguiente += 1
        # Se cierra la que lleva más de una ventana sin celda.
        quedan = []
        for tr in abiertas:
            (cerradas if minutos - tr["puntos"][-1][0] > p["ventana_min"] * 1.5 else quedan).append(tr)
        abiertas = quedan
    return cerradas + abiertas


def analizar(lista, desde, hasta, p=PARAM, region=REGION):
    """lista: [(t, lat, lon, energía)] (rayos.destellos) -> el resultado para guardar y mostrar."""
    lat0, lon0 = (region[2] + region[3]) / 2, (region[0] + region[1]) / 2
    n_v = max(1, round((hasta - desde).total_seconds() / 60 / p["ventana_min"]))
    por_ventana = [[] for _ in range(n_v)]
    for t, la, lo, _ in lista:
        k = int((t - desde).total_seconds() // (p["ventana_min"] * 60))
        if 0 <= k < n_v:
            por_ventana[k].append((la, lo))
    # Cada ventana se ubica en su mitad (minutos desde `desde`).
    ventanas = [((k + 0.5) * p["ventana_min"], agrupar(pts, lat0, lon0, p["paso_km"], p["min_destellos"]))
                for k, pts in enumerate(por_ventana)]
    trayectorias = []
    for tr in seguir(ventanas, p):
        vel = velocidad([x[:3] for x in tr["puntos"]], lat0, lon0, p["min_ventanas"])
        tr["radio_km"] = round(float(np.median([x[4] for x in tr["puntos"]])), 1)
        tr["sistema"] = tr["radio_km"] > p["radio_sistema_km"]
        if vel and tr["sistema"] and vel["confianza"] == "alta":
            vel["confianza"] = "media"              # el centro de un sistema grande se corre también porque crece
        tr["vel"] = vel
        tr["destellos"] = sum(x[3] for x in tr["puntos"])
        if vel:                                     # dónde estaría en 30 min si sigue igual
            m, la, lo = tr["puntos"][-1][:3]
            tr["en_30min"] = [round(v, 4) for v in de_km(vel["u"] / 2, vel["v"] / 2, la, lo)]
        trayectorias.append(tr)
    trayectorias.sort(key=lambda tr: -tr["destellos"])
    buenas = [tr["vel"]["kmh"] for tr in trayectorias if tr["vel"] and tr["vel"]["confianza"] != "baja"]
    # Los destellos para dibujar (como mucho 20000, salteando parejo): [minutos, lat, lon].
    paso = max(1, len(lista) // 20000)
    return {"desde": desde.isoformat(), "hasta": hasta.isoformat(), "region": list(region), "param": dict(p),
            "n_destellos": len(lista), "n_ventanas": n_v,
            "celdas_por_ventana": [len(c) for _, c in ventanas],
            "destellos": [[round((t - desde).total_seconds() / 60, 1), round(la, 3), round(lo, 3)] for t, la, lo, _ in lista[::paso]],
            "trayectorias": trayectorias,
            "resumen": {"con_velocidad": sum(1 for tr in trayectorias if tr["vel"]),
                        "confiables": len(buenas), "mediana_kmh": round(float(np.median(buenas)), 1) if buenas else None}}


# ---------------------------------------------------------------------------
# Correr a pedido (un solo análisis a la vez) y guardar en ARCHIVO_DIR/privado
# (fuera de /cartas-img: no es público).
# ---------------------------------------------------------------------------
CLAVE = re.compile(r"^\d{12}_\d{2,3}$")
_estado = {"corriendo": False, "mensaje": "", "clave": None}
_candado = threading.Lock()


def carpeta(raiz):
    return Path(raiz) / "privado" / "celdas_glm"


def se_puede_guardar(raiz):
    """La web monta el archivo en solo lectura; solo `privado/` se monta con escritura
    (docker-compose.yml). Si falta ese montaje, avisar antes de bajar nada."""
    d = carpeta(raiz)
    try:
        d.mkdir(parents=True, exist_ok=True)
        prueba = d / ".prueba_escritura"
        prueba.write_text("")
        prueba.unlink()
        return True
    except OSError:
        return False


def estado():
    return dict(_estado)


def bajar(desde, hasta, sesion_fabrica, region=REGION, hilos=6, avisar=lambda m: None):
    """Los destellos del período, bajando los archivos de a varios a la vez."""
    from . import rayos
    s = sesion_fabrica()
    archivos = rayos.listar_glm(desde, hasta, s)
    if not archivos:
        raise FileNotFoundError("no hay archivos del GLM para ese período en el bucket de NOAA")
    avisar(f"bajando {len(archivos)} archivos del GLM…")
    locales = threading.local()

    def uno(item):
        inicio, url = item
        if not hasattr(locales, "s"):
            locales.s = sesion_fabrica()
        r = locales.s.get(url, timeout=60)
        r.raise_for_status()
        return [d for d in rayos.leer_destellos(r.content, inicio, region) if desde <= d[0] < hasta]

    lista = []
    with ThreadPoolExecutor(hilos) as ex:
        for k, parte in enumerate(ex.map(uno, archivos)):
            lista += parte
            if k % 30 == 29:
                avisar(f"bajados {k + 1} de {len(archivos)} archivos ({len(lista)} destellos)")
    return sorted(lista)


def lanzar(raiz, hasta, minutos, sesion_fabrica):
    """Empieza un análisis en un hilo. -> la clave, o None si ya hay uno corriendo."""
    with _candado:
        if _estado["corriendo"]:
            return None
        clave = f"{hasta:%Y%m%d%H%M}_{minutos:02d}"
        _estado.update(corriendo=True, mensaje="empezando…", clave=clave)

    def trabajo():
        try:
            desde = hasta - timedelta(minutes=minutos)
            lista = bajar(desde, hasta, sesion_fabrica, avisar=lambda m: _estado.update(mensaje=m))
            _estado["mensaje"] = f"{len(lista)} destellos: agrupando y siguiendo las celdas…"
            r = analizar(lista, desde, hasta)
            r["calculado"] = datetime.now(timezone.utc).isoformat()
            d = carpeta(raiz)
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{clave}.json.tmp").write_text(json.dumps(r, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            (d / f"{clave}.json.tmp").replace(d / f"{clave}.json")
            _estado["mensaje"] = f"listo: {len(lista)} destellos, {r['resumen']['con_velocidad']} celdas con velocidad"
        except Exception as ex:                                   # que la página lo muestre
            log.exception("celdas GLM")
            _estado["mensaje"] = f"error: {str(ex)[:200]}"
        finally:
            _estado["corriendo"] = False

    threading.Thread(target=trabajo, daemon=True, name="celdas-glm").start()
    return clave


def _periodo(clave):
    """'202612082100_60' -> (desde, hasta) en UTC, sin abrir el archivo."""
    hasta = datetime.strptime(clave[:12], "%Y%m%d%H%M").replace(tzinfo=timezone.utc)
    return hasta - timedelta(minutes=int(clave.split("_")[1])), hasta


def listar(raiz, dia=None):
    """Los últimos 30 análisis guardados, o (con `dia`, una fecha) todos los que
    tocan ese día en hora argentina (00 a 24 h), del más viejo al más nuevo."""
    archivos = sorted((f for f in carpeta(raiz).glob("*.json") if CLAVE.match(f.stem)), reverse=True)
    if dia is None:
        archivos = archivos[:30]
    else:
        ini = datetime(dia.year, dia.month, dia.day, tzinfo=timezone(timedelta(hours=-3)))
        fin = ini + timedelta(days=1)
        archivos = [f for f in reversed(archivos) if _periodo(f.stem)[0] < fin and _periodo(f.stem)[1] > ini]
    salida = []
    for f in archivos:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        salida.append({"clave": f.stem, "desde": d["desde"], "hasta": d["hasta"], "n_destellos": d["n_destellos"], "resumen": d["resumen"]})
    return salida


def leer(raiz, clave):
    if not CLAVE.match(clave):
        return None
    f = carpeta(raiz) / f"{clave}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
