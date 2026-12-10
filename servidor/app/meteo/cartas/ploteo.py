"""
Carta de ploteo de superficie: el modelo de estación de la OMM con los SYNOP
de Ogimet, como las cartas del SMN, con isobaras trazadas automáticamente.

Se arma en TRES capas del mismo tamaño y el mismo encuadre (así se apilan
exactas en el visor y el zoom las mueve juntas):

  fondo     geografía (costa, países, provincias): una sola vez por producto,
            en cartas/_fondos/ploteo_<producto>.png
  isobaras  transparente, una por hora (cartas/_capas/...): la que el botón
            "Isobaras" muestra u oculta
  carta     transparente, una por hora: las estaciones (es "la" carta)

Datos: Ogimet (https://www.ogimet.com/cgi-bin/getsynop) devuelve los SYNOP de
un bloque OMM entero en un solo pedido (87 Argentina, 86 Uruguay y Paraguay,
85 Chile y Bolivia, 83 Brasil). Los mensajes se guardan tal cual en
cartas/_synop/ para poder redibujar sin volver a pedir.

Modelo de estación (OMM, Hemisferio Sur: las barbas del viento van del otro
lado del asta):

                 CH
                 CM
       TT        N        PPP          TT temperatura, PPP presión al nivel
       ww       (o)----   ±pp a        del mar (3 últimas cifras en décimas:
       TdTd      CL                    138 = 1013,8 hPa), pp a tendencia de 3 h,
                                       ww tiempo presente, N nubosidad (octas),
                                       CL/CM/CH nubes bajas/medias/altas.
"""
import io
import logging
import math
import time
from datetime import timedelta, timezone
from functools import cache
from pathlib import Path

from ..ingesta import synop

log = logging.getLogger(__name__)

URL = "https://www.ogimet.com/cgi-bin/getsynop"
PAUSA_SEG = 21                    # Ogimet: "a query per remote IP every 20 seconds"
ESPERAS_REINTENTO = (30, 90)
NUDOS_POR_MS = 1 / 0.514444
ISOBARAS_CADA_HPA = 4
ANCHO_PX = 1400


# ---------------------------------------------------------------------------
# Estaciones
# ---------------------------------------------------------------------------
@cache
def ubicaciones():
    """{omm: (lat, lon, altura_m)} de estaciones_omm_ubicacion.csv."""
    salida = {}
    for linea in Path(__file__).with_name("estaciones_omm_ubicacion.csv").read_text(encoding="utf-8").splitlines():
        p = linea.split(";")
        if len(p) == 4 and p[0].isdigit():
            salida[p[0]] = (float(p[1]), float(p[2]), int(p[3]))
    return salida


# ---------------------------------------------------------------------------
# Decodificar el modelo de estación (lo que falta en ingesta/synop.py)
# ---------------------------------------------------------------------------
def _num(texto):
    return int(texto) if texto.isdigit() else None


def _temp(g):
    """'1sTTT' / '2sTTT' -> °C (s: 0 positivo, 1 negativo)."""
    if len(g) != 5 or "/" in g[2:] or g[1] not in "01":
        return None
    t = int(g[2:]) / 10
    return -t if g[1] == "1" else t


def modelo(mensaje):
    """Un SYNOP (AAXX ...) -> dict con lo que va en el modelo de estación, o
    None si no se puede leer. Ante un grupo raro se lo deja vacío: mejor un
    hueco en la carta que un dato mal ubicado."""
    texto = mensaje.replace("=", " ").split()
    if "NIL" in texto or "AAXX" not in texto:
        return None
    g = texto[texto.index("AAXX") + 1:]
    if len(g) < 4 or len(g[0]) != 5 or len(g[1]) != 5 or len(g[2]) != 5 or len(g[3]) != 5:
        return None
    iw = g[0][4]
    a_nudos = 1.0 if iw in "34" else NUDOS_POR_MS if iw in "01" else None
    d = {"omm": g[1]}
    irixhvv, nddff = g[2], g[3]
    d["ix"] = irixhvv[1]                      # 1 = estación con personal que informa tiempo (grupo 7)
    d["h"] = _num(irixhvv[2])                 # altura de la base de las nubes más bajas (código 0-9)
    d["vv"] = _num(irixhvv[3:5])
    d["N"] = _num(nddff[0])
    dd, ff = _num(nddff[1:3]), _num(nddff[3:5])
    k = 4
    if ff == 99 and len(g) > 4 and g[4].startswith("00"):    # viento >= 99: grupo 00fff
        ff = _num(g[4][2:5])
        k = 5
    if dd is not None and ff is not None and a_nudos is not None:
        if dd == 0 or ff == 0:
            d["viento"] = (0.0, 0.0)          # calma
        elif dd <= 36:
            d["viento"] = (dd * 10, ff * a_nudos)  # (de dónde viene, nudos)
        # dd 99 = variable: sin barba
    seccion1 = []
    for grupo in g[k:]:
        if grupo in ("333", "444", "555") or grupo.startswith("222"):
            break
        seccion1.append(grupo)
    for grupo in seccion1:
        if len(grupo) != 5:
            continue
        c, r = grupo[0], grupo[1:]
        if c == "1":
            d["T"] = _temp(grupo)
        elif c == "2" and grupo[1] in "01":
            d["Td"] = _temp(grupo)
        elif c == "4" and r[0] in "09" and "/" not in r:
            # 4PPPP: presión al nivel del mar. Las estaciones altas mandan 4a3hhh
            # (altura geopotencial de 850/700/500 hPa): esas empiezan con 1-8 y se ignoran.
            p = int(r) / 10
            d["pnm"] = p + 1000 if p < 500 else p
        elif c == "5" and "/" not in r:
            a = int(r[0])
            if a <= 8:
                d["tend_a"] = a
                ppp = int(r[1:]) / 10
                d["tend"] = -ppp if a >= 5 else ppp      # a 5-8: bajó
        elif c == "7":          # en teoría solo con ix 1 o 7, pero hay mensajes que lo mandan igual
            d["ww"] = _num(r[0:2])
            d["W1"], d["W2"] = _num(r[2]), _num(r[3])
        elif c == "8":
            d["Nh"], d["CL"], d["CM"], d["CH"] = (_num(x) for x in r)
        elif c == "6" and "/" not in r[0:3]:
            mm = int(r[0:3])
            d["lluvia"] = 0.0 if mm == 990 else (mm - 990) / 10 if mm > 990 else float(mm)
            d["lluvia_h"] = synop.PERIODO_LLUVIA.get(r[3])
    if d.get("pnm") is not None and not 930 <= d["pnm"] <= 1060:
        d.pop("pnm")                          # mal transmitida
    return d


# ---------------------------------------------------------------------------
# Ogimet
# ---------------------------------------------------------------------------
def bajar(ts, bloques, sesion, avisar=lambda m: None):
    """Los SYNOP de esa hora de cada bloque OMM -> texto con las líneas de
    Ogimet (formato getsynop), para guardar tal cual."""
    ts = ts.astimezone(timezone.utc)
    lineas = []
    for i, b in enumerate(bloques):
        if i:
            time.sleep(PAUSA_SEG)
        for intento in range(len(ESPERAS_REINTENTO) + 1):
            try:
                r = sesion.get(URL, params={"block": b, "begin": f"{ts:%Y%m%d%H}00", "end": f"{ts:%Y%m%d%H}00"},
                               timeout=90)
                r.raise_for_status()
                if "Status: 500" in r.text or "excess" in r.text.lower():
                    raise RuntimeError("Ogimet rechazó el pedido (límite de consultas)")
                lineas += [x for x in r.text.splitlines() if x[:5].isdigit()]
                avisar(f"bloque {b}: {sum(1 for x in r.text.splitlines() if x[:5].isdigit())} mensajes")
                break
            except Exception as ex:
                if intento == len(ESPERAS_REINTENTO):
                    log.warning("ploteo: bloque %s %s: %s", b, ts, str(ex)[:150])
                    break
                time.sleep(ESPERAS_REINTENTO[intento])
    return "\n".join(lineas) + "\n"


def ruta_synop(raiz, ts):
    ts = ts.astimezone(timezone.utc)
    return Path(raiz) / "cartas" / "_synop" / f"{ts:%Y}" / f"{ts:%m}" / f"synop_{ts:%Y%m%d%H}.txt"


def estaciones(texto, ts):
    """Texto de Ogimet -> [dict del modelo + lat/lon], una por estación (la
    última versión si vino corregida), solo las que tienen ubicación."""
    ubic = ubicaciones()
    por_omm = {}
    for indicativo, t, mensaje in synop.parsear_getsynop(texto):
        if t != ts or indicativo not in ubic:
            continue
        m = modelo(mensaje)
        if m:
            m["lat"], m["lon"], m["altura"] = ubic[indicativo]
            m["mensaje"] = mensaje
            por_omm[indicativo] = m
    return list(por_omm.values())


# ---------------------------------------------------------------------------
# Dibujo
# ---------------------------------------------------------------------------
def _proyeccion(region):
    import cartopy.crs as ccrs
    # Mercator, como las demás cartas del grupo (Bentley, GFS): así las
    # herramientas del visor (distancia, desplazamiento, área) andan igual.
    return ccrs.Mercator(central_longitude=(region[0] + region[1]) / 2)


def _figura(region, ancho_px):
    """Figura y ejes con el encuadre fijo: las tres capas salen idénticas."""
    import cartopy.crs as ccrs
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    lon0, lon1, lat0, lat1 = region
    proy = _proyeccion(region)
    dpi = 100
    # La figura toma la proporción de la región ya proyectada: el mapa la
    # llena entera, sin franjas vacías (se mide sobre todo el borde: sirve
    # también para proyecciones con paralelos curvos).
    import numpy as np
    n = 60
    borde_lon = np.concatenate([np.linspace(lon0, lon1, n), np.full(n, lon1), np.linspace(lon1, lon0, n), np.full(n, lon0)])
    borde_lat = np.concatenate([np.full(n, lat0), np.linspace(lat0, lat1, n), np.full(n, lat1), np.linspace(lat1, lat0, n)])
    xy = proy.transform_points(ccrs.PlateCarree(), borde_lon, borde_lat)
    x0, x1, y0, y1 = xy[:, 0].min(), xy[:, 0].max(), xy[:, 1].min(), xy[:, 1].max()
    fig = plt.figure(figsize=(ancho_px / dpi, round(ancho_px * (y1 - y0) / (x1 - x0)) / dpi), dpi=dpi)
    ax = fig.add_axes([0, 0, 1, 1], projection=proy)
    ax.set_extent((x0, x1, y0, y1), crs=proy)
    ax.axis("off")
    return fig, ax


def _png(fig, transparente=True):
    import matplotlib.pyplot as plt
    b = io.BytesIO()
    fig.savefig(b, format="png", dpi=fig.dpi, transparent=transparente)
    plt.close(fig)
    return b.getvalue()


def dibujar_fondo(region, ancho_px):
    import cartopy.feature as cf
    fig, ax = _figura(region, ancho_px)
    ax.add_feature(cf.OCEAN.with_scale("50m"), facecolor="#dceaf5", edgecolor="none", zorder=0)
    ax.add_feature(cf.LAND.with_scale("50m"), facecolor="#fbfaf5", edgecolor="none", zorder=0)
    ax.add_feature(cf.NaturalEarthFeature("cultural", "admin_1_states_provinces_lines", "50m"),
                   facecolor="none", edgecolor="#b9b6aa", linewidth=0.5)
    ax.add_feature(cf.BORDERS.with_scale("50m"), edgecolor="#8a877c", linewidth=0.8)
    ax.add_feature(cf.COASTLINE.with_scale("50m"), edgecolor="#6b8aa3", linewidth=0.8)
    return _png(fig, transparente=False)


# Análisis objetivo de la presión (Barnes de dos pasadas, Koch et al. 1983)
ALCANCE_KM = 450          # más lejos que esto de toda estación, no se dibuja (mar abierto)
DESVIO_MAX_HPA = 5.0      # control de calidad: una estación que se aparta tanto de sus vecinas queda afuera
GAMMA = 0.3               # la segunda pasada usa un radio más chico (gamma * kappa): recupera el detalle


def _xyz(lon, lat):
    """Puntos sobre la esfera (km): la distancia en línea recta entre dos es
    casi la de verdad, sin la deformación de Mercator (en la Patagonia, 1 cm
    del mapa son muchos menos km que en el norte)."""
    import numpy as np
    lo, la = np.radians(lon), np.radians(lat)
    return 6371 * np.stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)], axis=-1)


def _distancias(a, b):
    import numpy as np
    return np.sqrt(np.maximum(((a[:, None, :] - b[None, :, :]) ** 2).sum(-1), 0))


def _barnes(d, valores, kappa, gamma=GAMMA):
    """Dos pasadas: la primera da la forma grande; la segunda corrige con lo que
    le faltó a la primera en cada estación (los residuos), con pesos más angostos.
    d: distancias (puntos x estaciones) en km. kappa en km²."""
    import numpy as np
    w = np.exp(-d ** 2 / kappa)
    return (w @ valores) / np.maximum(w.sum(1), 1e-12), w


def campo_presion(lista, region, paso_km=30):
    """Presión al nivel del mar en una grilla que cubre TODA la carta, en
    coordenadas de la proyección.

    1. Control de calidad: cada estación se compara con lo que dicen sus
       vecinas (un Barnes sin ella); la que más se aparte, si son más de 5 hPa,
       se deja afuera (mal transmitida o mal reducida al nivel del mar), y se
       vuelve a comparar.
    2. Barnes de dos pasadas. El radio se adapta a la distancia típica entre
       estaciones (kappa de Koch: 5,052 (2·Δn/π)²).
    3. Solo queda vacío lo que está a más de ALCANCE_KM de toda estación."""
    import cartopy.crs as ccrs
    import numpy as np
    con_p = [e for e in lista if e.get("pnm") is not None]
    if len(con_p) < 8:
        return None
    lon = np.array([e["lon"] for e in con_p]); lat = np.array([e["lat"] for e in con_p])
    pnm = np.array([e["pnm"] for e in con_p], dtype=float)
    est = _xyz(lon, lat)
    dd = _distancias(est, est)
    np.fill_diagonal(dd, np.inf)
    # Distancia típica entre estaciones vecinas (con un mínimo: no "pegarse" a cada dato).
    dn = max(float(np.median(dd.min(1))), 80.0)
    kappa = 5.052 * (2 * dn / math.pi) ** 2
    # 1. Control de calidad (sin la propia estación: diagonal infinita = peso 0).
    # De a una, la peor primero: una estación mala también "desvía" a sus
    # vecinas buenas, que vuelven a estar bien cuando la mala sale.
    buenas = np.ones(len(pnm), dtype=bool)
    for _ in range(max(3, len(pnm) // 10)):
        sub = dd[np.ix_(buenas, buenas)]
        vecinas, w = _barnes(sub, pnm[buenas], kappa * 2)
        desvio = np.where(w.sum(1) < 0.05, 0, np.abs(pnm[buenas] - vecinas))   # aislada: no hay con qué comparar
        if desvio.max() <= DESVIO_MAX_HPA:
            break
        buenas[np.flatnonzero(buenas)[desvio.argmax()]] = False
    est, pnm, dd_b = est[buenas], pnm[buenas], dd[np.ix_(buenas, buenas)]
    np.fill_diagonal(dd_b, 0)
    # 2. Grilla de toda la carta (en metros de la proyección)
    proy = _proyeccion(region)
    lon0, lon1, lat0, lat1 = region
    n = 60
    borde = proy.transform_points(ccrs.PlateCarree(),
                                  np.concatenate([np.linspace(lon0, lon1, n), np.full(n, lon1), np.linspace(lon1, lon0, n), np.full(n, lon0)]),
                                  np.concatenate([np.full(n, lat0), np.linspace(lat0, lat1, n), np.full(n, lat1), np.linspace(lat1, lat0, n)]))
    x0, x1, y0, y1 = borde[:, 0].min(), borde[:, 0].max(), borde[:, 1].min(), borde[:, 1].max()
    # El paso de la grilla en metros de Mercator, para que en el centro de la carta sea ~paso_km.
    escala = 1 / math.cos(math.radians((lat0 + lat1) / 2))
    paso = paso_km * 1000 * escala
    gx, gy = np.meshgrid(np.arange(x0 - paso, x1 + 2 * paso, paso), np.arange(y0 - paso, y1 + 2 * paso, paso))
    ll = ccrs.PlateCarree().transform_points(proy, gx.ravel(), gy.ravel())
    puntos = _xyz(ll[:, 0], ll[:, 1])
    d = _distancias(puntos, est)
    # 3. Primera pasada en la grilla y en las estaciones; segunda con los residuos.
    p1, _ = _barnes(d, pnm, kappa)
    p1_est, _ = _barnes(dd_b, pnm, kappa)
    p2, _ = _barnes(d, pnm - p1_est, kappa * GAMMA)
    p = (p1 + p2).reshape(gx.shape)
    p[d.min(1).reshape(gx.shape) > ALCANCE_KM] = np.nan
    return gx, gy, p, proy


def dibujar_isobaras(lista, region, ancho_px):
    import numpy as np
    from scipy.ndimage import gaussian_filter
    fig, ax = _figura(region, ancho_px)
    campo = campo_presion(lista, region)
    if campo is not None:
        gx, gy, p, proy = campo
        # Suavizado leve que respeta los huecos (convolución normalizada: el
        # borde del área con datos no se "hunde" hacia el promedio).
        hueco = np.isnan(p)
        m = (~hueco).astype(float)
        p_s = gaussian_filter(np.where(hueco, 0, p), 1.0) / np.maximum(gaussian_filter(m, 1.0), 1e-6)
        p_s[hueco] = np.nan
        lo, hi = np.nanmin(p_s), np.nanmax(p_s)
        if np.isfinite(lo) and np.isfinite(hi):
            niveles = np.arange(math.floor(lo / ISOBARAS_CADA_HPA) * ISOBARAS_CADA_HPA,
                                hi + ISOBARAS_CADA_HPA, ISOBARAS_CADA_HPA)
            c = ax.contour(gx, gy, p_s, levels=niveles, colors="#1f4e9c", linewidths=1.1, transform=proy, zorder=2)
            ax.clabel(c, fmt="%d", fontsize=8, inline=True, inline_spacing=2)
    return _png(fig)


# Prioridad al ralear (cuando dos estaciones se superponen queda la más
# completa; las del grupo, siempre).
def ralear(lista, region, radio_km):
    """Las estaciones que entran en la carta, sin que se pisen: si dos están a
    menos de radio_km, queda la más completa (La Plata y las de Buenos Aires
    primero). -> (lista, coordenadas en la proyección)."""
    import cartopy.crs as ccrs
    import numpy as np
    from metpy.calc import reduce_point_density
    lon0, lon1, lat0, lat1 = region
    lista = [e for e in lista if lon0 - 1 <= e["lon"] <= lon1 + 1 and lat0 - 1 <= e["lat"] <= lat1 + 1]
    if not lista:
        return [], np.empty((0, 2))
    xy = _proyeccion(region).transform_points(ccrs.PlateCarree(), np.array([e["lon"] for e in lista]),
                                              np.array([e["lat"] for e in lista]))[:, :2]
    completitud = np.array([PRIORIDAD.get(e["omm"], 0) + sum(k in e for k in ("T", "Td", "pnm", "viento", "ww", "N"))
                            for e in lista])
    quedan = reduce_point_density(xy, radio_km * 1000, priority=completitud)
    return [e for e, q in zip(lista, quedan) if q], xy[quedan]


PRIORIDAD = {"87593": 100, "87576": 90, "87582": 90, "87585": 90}


def dibujar_estaciones(lista, region, ancho_px, titulo, radio_km=55):
    import numpy as np
    from metpy.plots import (StationPlot, current_weather, high_clouds, low_clouds, mid_clouds,
                             pressure_tendency, sky_cover)
    fig, ax = _figura(region, ancho_px)
    proy = ax.projection
    lista, xy = ralear(lista, region, radio_km)
    if lista:
        def col(clave, faltante=np.nan):
            return np.array([e.get(clave) if e.get(clave) is not None else faltante for e in lista], dtype=float)

        sp = StationPlot(ax, xy[:, 0], xy[:, 1], transform=proy, fontsize=9, spacing=13, clip_on=True)
        sp.plot_parameter("NW", col("T"), color="#c0392b", formatter=lambda v: f"{v:.0f}")
        sp.plot_parameter("SW", col("Td"), color="#1e8449", formatter=lambda v: f"{v:.0f}")
        # PPP: las tres últimas cifras en décimas de hPa (1013,8 -> 138), como en el SMN.
        sp.plot_parameter("NE", col("pnm"), color="#1f2d3d", formatter=lambda v: f"{int(round(v * 10)) % 1000:03d}")
        sp.plot_parameter("E", col("tend"), color="#1f2d3d", formatter=lambda v: f"{abs(v) * 10:02.0f}")
        sp.plot_symbol((1.9, 0), col("tend_a", -1).astype(int), pressure_tendency, color="#1f2d3d")
        sp.plot_symbol("C", col("N", 10).astype(int), sky_cover)
        sp.plot_symbol("W", col("ww", 0).astype(int), current_weather, color="#6c3483")
        sp.plot_symbol("S", col("CL", 0).astype(int), low_clouds, color="#1f2d3d")
        sp.plot_symbol("N", col("CM", 0).astype(int), mid_clouds, color="#1f2d3d")
        sp.plot_symbol("N2", col("CH", 0).astype(int), high_clouds, color="#1f2d3d")
        # Viento (de dónde viene, en nudos) -> componentes u, v hacia donde va.
        dd, ff = col_viento(lista)
        u, v = -ff * np.sin(np.radians(dd)), -ff * np.cos(np.radians(dd))
        sp.plot_barb(u, v, length=7.5, linewidth=0.9, flip_barb=True, sizes={"emptybarb": 0})
    fig.text(0.008, 0.995, titulo, ha="left", va="top", fontsize=10, weight="bold", color="#1f2d3d",
             bbox={"facecolor": "white", "alpha": 0.85, "edgecolor": "none", "pad": 3})
    fig.text(0.008, 0.005, f"{len(lista)} estaciones · Datos: SYNOP (OMM) vía Ogimet · viento en nudos · "
             "presión: 3 últimas cifras en décimas de hPa", ha="left", va="bottom", fontsize=7, color="#444",
             bbox={"facecolor": "white", "alpha": 0.85, "edgecolor": "none", "pad": 2})
    return _png(fig)


def col_viento(lista):
    import numpy as np
    dd = np.array([e["viento"][0] if e.get("viento") else np.nan for e in lista], dtype=float)
    ff = np.array([e["viento"][1] if e.get("viento") else np.nan for e in lista], dtype=float)
    return dd, ff


def nombre_fondo(p):
    """La geografía depende de la región y del ancho: si cambian en la
    configuración, es otro fondo (no se mezcla con el viejo)."""
    import hashlib
    clave = f"{tuple(float(x) for x in p['region'])}|{int(p.get('ancho_px') or ANCHO_PX)}"
    return f"ploteo_{p['id']}_{hashlib.md5(clave.encode()).hexdigest()[:8]}"


def dibujar(p, lista, ts):
    """Las capas de un producto -> (carta, isobaras, fondo o None si ya está)."""
    region, ancho = tuple(p["region"]), int(p.get("ancho_px") or ANCHO_PX)
    carta = dibujar_estaciones(lista, region, ancho, titulo(ts, p["nombre"]), float(p.get("radio_km", 55)))
    return carta, dibujar_isobaras(lista, region, ancho)


def zonas(p, lista):
    """Dónde quedó cada estación en la imagen y qué dice (para el cartel que
    aparece al tocarla en el visor): [{"omm", "caja", "nombre", "detalle",
    "grupos", "mensaje", "enlace"}], la caja en píxeles de la carta."""
    from . import ogimet, simbolos
    region, ancho = tuple(float(x) for x in p["region"]), int(p.get("ancho_px") or ANCHO_PX)
    alto = alto_px(region, ancho)
    g = georef(region)
    merc = lambda lat: math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
    nombres = ogimet.nombres_omm()
    salida = []
    for e in ralear(lista, region, float(p.get("radio_km", 55)))[0]:
        x = (g["ax"] * e["lon"] + g["bx"]) * ancho
        y = (g["ay"] * merc(e["lat"]) + g["by"]) * alto
        salida.append({
            "omm": e["omm"], "caja": [round(x - 16), round(y - 16), round(x + 16), round(y + 16)],
            "nombre": nombres.get(e["omm"]), "altura": e.get("altura"),
            "texto": " · ".join(f"{f['dato']}: {f['valor']}" for f in simbolos.detalle(e)[:4]),
            "detalle": simbolos.detalle(e), "grupos": simbolos.grupos(e["mensaje"]), "mensaje": e["mensaje"],
            "enlace": f"https://www.ogimet.com/cgi-bin/gsynres?ind={e['omm']}&lang=es",
        })
    return salida


def alto_px(region, ancho_px):
    """El alto de la carta (el mismo cálculo que _figura)."""
    import cartopy.crs as ccrs
    import numpy as np
    lon0, lon1, lat0, lat1 = region
    n = 60
    borde_lon = np.concatenate([np.linspace(lon0, lon1, n), np.full(n, lon1), np.linspace(lon1, lon0, n), np.full(n, lon0)])
    borde_lat = np.concatenate([np.full(n, lat0), np.linspace(lat0, lat1, n), np.full(n, lat1), np.linspace(lat1, lat0, n)])
    xy = _proyeccion(region).transform_points(ccrs.PlateCarree(), borde_lon, borde_lat)
    return round(ancho_px * (xy[:, 1].max() - xy[:, 1].min()) / (xy[:, 0].max() - xy[:, 0].min()))


def georef(region):
    """Para el visor: fracción x = ax·lon + bx ; fracción y = ay·Y + by, con Y
    la ordenada de Mercator en radianes (el formato "lineal" de app.py)."""
    lon0, lon1, lat0, lat1 = region
    merc = lambda lat: math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
    ax = 1 / (lon1 - lon0)
    ay = -1 / (merc(lat1) - merc(lat0))
    return {"tipo": "lineal", "ax": ax, "bx": -ax * lon0, "ay": ay, "by": -ay * merc(lat1), "y": "merc"}


def titulo(ts, nombre):
    local = ts.astimezone(timezone(timedelta(hours=-3)))
    return f"{nombre} · {ts:%d/%m/%Y %H} UTC ({local:%H} h ARG)"
