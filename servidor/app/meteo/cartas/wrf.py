"""
Pronóstico del WRF del SMN (4 km) para la provincia de Buenos Aires.

De dónde sale (datos abiertos del SMN, gratis, en el repositorio público de
Amazon, como el GFS de NOAA; hay que citar la fuente):

    https://smn-ar-wrf.s3-us-west-2.amazonaws.com/DATA/WRF/DET/2026/12/04/00/
        WRFDETAR_01H_20261204_00_012.nc     una hora de pronóstico (0 a 72)
        WRFDETAR_10M_20261204_00_012.nc     la lluvia cada 10 minutos de esa hora
        WRFDETAR_24H_20261204_00_001.nc     máxima y mínima del día (calibradas)

Corridas a las 00, 06, 12 y 18 UTC; cada una está completa ~2,5 h después.
Grilla Lambert de 999 x 1249 puntos (4 km) desde 11,6° S hasta 56,9° S.

Qué trae cada archivo 01H (lo comprobado el 05/12/2026):
    T2           temperatura a 2 m, calibrada (°C)
    HR2          humedad relativa a 2 m (%)
    magViento10  intensidad del viento a 10 m, calibrada (m/s)
    dirViento10  de dónde viene el viento (°, meteorológico)
    PP           lluvia de la ÚLTIMA HORA (mm), no acumulada desde el inicio:
                 la suma de los 6 cuadros de 10 minutos da exactamente la del 01H.
    (y presión en superficie, isoterma de 0 °C, radiación, suelo: no se usan)

Cada variable está guardada como UN bloque comprimido: con pedidos HTTP
"Range" (como hace gfs.py con el .idx) se baja solo lo que se usa. Las 5
variables de un plazo son ~16 MB de los 37 del archivo, y la lluvia sola ~3 MB.

Qué se arma por corrida (cada 3 h, de +0 a +72 h), en ARCHIVO_DIR/cartas/_wrf/<AAAAMMDDHH>/,
para cada ZONA (cartas.yaml, wrf.zonas: la provincia de Buenos Aires y todo el
dominio; como cada variable viene en un bloque para todo el dominio, una zona
más no suma descarga, solo ~1 s de dibujo por mapa):
    <zona>/lluvia_fPPP.png   lluvia de las 3 horas anteriores y viento a 10 m
    <zona>/temp_fPPP.png     temperatura a 2 m y viento a 10 m
    <zona>/acum_f024.png     lluvia ACUMULADA desde el inicio hasta +24, +48 y +72 h
                             (la suma de la lluvia de cada hora, que ya se baja: nada nuevo)
    puntos.json       los valores en cada ciudad (para el meteograma)
    corrida.json      qué corrida es y qué plazos hay
La lluvia de 3 h es la suma de las 3 horas (se baja la lluvia de cada hora).

LLUVIA CADA 10 MINUTOS ("radar del modelo", cartas.yaml wrf.animacion): con la
lluvia de cada hora ya se sabe si el WRF da tormenta en la zona. Solo si en las
primeras `horas` llueve al menos `umbral_mm_h` en algún punto, se bajan los
archivos 10M (~10 MB: los 6 cuadros de 10 minutos de esa hora) de las horas
con lluvia (`minimo_mm_h`, más una antes y una después) y se dibuja cada
cuadro como intensidad (mm/h = lo de 10 minutos x 6):
    anim/c_AAAAMMDDHHMM.png    (en corrida.json, "animacion": los cuadros)
El cuadro de las HH:MM es la lluvia de los 10 minutos que terminan a esa hora
(el archivo 10M de la hora H trae H:00 ... H:50; comprobado sumando contra el 01H).

MÁXIMA Y MÍNIMA DEL DÍA (archivos 24H, "calibradas a partir de la interpolación de
los coeficientes de la metodología RAFK", según el propio archivo): uno por día, con
su fecha en la variable time (00 UTC de ese día). La de 00 UTC trae hoy, mañana y
pasado; las de 12 y 18 UTC, también los días siguientes. Se guardan los valores en
cada ciudad en _wrf/_diarias/<corrida>.json (chico; no se borra a los 2 días como
los mapas): con eso se compara cada pronóstico del grupo con el WRF que había
cuando se publicó, y la portada muestra el del WRF más nuevo.
"""
import io
import json
import logging
import math
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

BASE = "https://smn-ar-wrf.s3-us-west-2.amazonaws.com"
CARPETA = "_wrf"
PLAZOS = list(range(0, 73, 3))
REGION = (-64.6, -55.2, -41.6, -32.6)            # lon mín, lon máx, lat mín, lat máx
# Zonas que se dibujan. "dominio": todo el WRF en su proyección (Lambert), sin recortar.
ZONAS = [{"id": "bsas", "nombre": "Provincia de Buenos Aires", "region": list(REGION)},
         {"id": "dominio", "nombre": "Todo el dominio (sur de Sudamérica)", "region": "dominio"}]
# Para la vista de todo el dominio: ciudades de referencia (sin valores en las del grupo).
REFERENCIAS = {"Buenos Aires": (-34.60, -58.38), "Córdoba": (-31.42, -64.18), "Rosario": (-32.95, -60.65),
               "Mendoza": (-32.89, -68.83), "Salta": (-24.79, -65.41), "Resistencia": (-27.46, -58.98),
               "Neuquén": (-38.95, -68.06), "Bahía Blanca": (-38.72, -62.27),
               "Mar del Plata": (-38.00, -57.56), "Comodoro Rivadavia": (-45.86, -67.48),
               "Río Gallegos": (-51.62, -69.22), "Ushuaia": (-54.80, -68.30), "Montevideo": (-34.90, -56.16),
               "Santiago": (-33.45, -70.67), "Asunción": (-25.28, -57.63)}
# La proyección del WRF del SMN (atributos de Lambert_Conformal en los archivos) y su extensión
# (la grilla va de -1996 a 1996 km en x y de -2496 a 2496 km en y, puntos cada 4 km).
LAMBERT = {"central_longitude": -65.0, "central_latitude": -35.0, "standard_parallels": (-35.0, -35.0), "radio": 6370000.0}
EXTENSION_XY = (-1998e3, 1998e3, -2498e3, 2498e3)
VARIABLES = ("T2", "HR2", "magViento10", "dirViento10", "PP")
CONSERVAR = timedelta(days=2)
KMH = 3.6
KT = 1.943844


def url(inicio, plazo, tipo="01H"):
    return (f"{BASE}/DATA/WRF/DET/{inicio:%Y/%m/%d/%H}/"
            f"WRFDETAR_{tipo}_{inicio:%Y%m%d_%H}_{plazo:03d}.nc")


class ArchivoRemoto(io.RawIOBase):
    """Un archivo de internet que se lee como si fuera local (h5py lo abre
    así), pidiendo con "Range" solo los pedazos que se leen. Guarda lo bajado
    en bloques de 256 kB. FileNotFoundError si el archivo no existe (todavía)."""

    def __init__(self, direccion, sesion, bloque=256 * 1024):
        super().__init__()
        self.url, self.sesion, self.bloque = direccion, sesion, bloque
        self.pos, self.cache, self.bajado = 0, {}, 0
        r = sesion.get(direccion, headers={"Range": "bytes=0-0"}, timeout=60)
        if r.status_code in (403, 404):
            raise FileNotFoundError(f"no está publicado: {direccion}")
        r.raise_for_status()
        self.tam = int(r.headers["Content-Range"].split("/")[1])

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, desplazamiento, desde=0):
        self.pos = {0: 0, 1: self.pos, 2: self.tam}[desde] + desplazamiento
        return self.pos

    def _traer(self, a, b):
        """Los bloques que cubren los bytes a..b (los seguidos, en un solo pedido)."""
        faltan = [i for i in range(a // self.bloque, b // self.bloque + 1) if i not in self.cache]
        while faltan:
            i0 = i1 = faltan.pop(0)
            while faltan and faltan[0] == i1 + 1:
                i1 = faltan.pop(0)
            ini, fin = i0 * self.bloque, min(self.tam, (i1 + 1) * self.bloque) - 1
            r = self.sesion.get(self.url, headers={"Range": f"bytes={ini}-{fin}"}, timeout=120)
            r.raise_for_status()
            datos = r.content
            self.bajado += len(datos)
            for i in range(i0, i1 + 1):
                self.cache[i] = datos[(i - i0) * self.bloque:(i - i0 + 1) * self.bloque]

    def readinto(self, destino):
        n = min(len(destino), self.tam - self.pos)
        if n <= 0:
            return 0
        self._traer(self.pos, self.pos + n - 1)
        salida, p = bytearray(), self.pos
        while len(salida) < n:
            i = p // self.bloque
            trozo = self.cache[i][p - i * self.bloque:p - i * self.bloque + n - len(salida)]
            salida += trozo
            p += len(trozo)
        destino[:n] = salida
        self.pos += n
        return n


def leer(direccion, variables, sesion, recorte=None, todos=False):
    """{variable: matriz 2D} de un archivo del WRF (solo esas variables).
    recorte: (fila0, fila1, col0, col1) para quedarse con la región.
    todos: devolver todos los tiempos (los 6 cuadros de un 10M) y no solo el primero."""
    import h5py
    archivo = ArchivoRemoto(direccion, sesion)
    salida = {}
    with h5py.File(archivo, "r") as h:
        for v in variables:
            a = np.asarray(h[v][...], dtype="float32")
            if a.ndim == 3 and not todos:
                a = a[0]                                   # (tiempo, y, x) -> (y, x)
            if recorte:
                f0, f1, c0, c1 = recorte
                a = a[..., f0:f1, c0:c1]
            salida[v] = a
    return salida


def grilla(raiz, sesion, inicio):
    """Latitud y longitud de TODA la grilla (999 x 1249). Es fija: se baja una
    vez (~3 MB) y se guarda en _wrf/grilla_completa.npz."""
    f = Path(raiz) / "cartas" / CARPETA / "grilla_completa.npz"
    if f.exists():
        g = np.load(f)
        return g["lat"], g["lon"]
    ll = leer(url(inicio, 0), ("lat", "lon"), sesion)
    f.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(f, lat=ll["lat"], lon=ll["lon"])
    return ll["lat"], ll["lon"]


def recorte_de(lat, lon, region):
    """(fila0, fila1, col0, col1) de la grilla que cubre la región (con 0,3° de margen)."""
    o, e, s, n = region
    dentro = (lon >= o - 0.3) & (lon <= e + 0.3) & (lat >= s - 0.3) & (lat <= n + 0.3)
    filas, cols = np.where(dentro.any(axis=1))[0], np.where(dentro.any(axis=0))[0]
    return (int(filas[0]), int(filas[-1]) + 1, int(cols[0]), int(cols[-1]) + 1)


def ultima_corrida(sesion, corridas_utc=(0, 6, 12, 18), ahora=None, plazo_final=72):
    """La corrida más nueva que ya está COMPLETA (tiene el +72 h), o None."""
    ahora = (ahora or datetime.now(timezone.utc)).astimezone(timezone.utc)
    t = ahora.replace(minute=0, second=0, microsecond=0)
    t -= timedelta(hours=t.hour % 6)
    for _ in range(12):                                   # hasta 3 días para atrás
        if t.hour in corridas_utc:
            r = sesion.get(url(t, plazo_final), headers={"Range": "bytes=0-0"}, timeout=30)
            if r.status_code in (200, 206):
                return t
        t -= timedelta(hours=6)
    return None


def viento_uv(intensidad, direccion):
    """(u, v) desde la intensidad y la dirección meteorológica (de dónde viene)."""
    d = np.radians(direccion)
    return -intensidad * np.sin(d), -intensidad * np.cos(d)


# ---------------------------------------------------------------------------
# Mapas
# ---------------------------------------------------------------------------
MAPA_PROVINCIA = Path(__file__).resolve().parents[1] / "web" / "static" / "placa" / "mapa_provincia.json"
TEMP = (list(range(-10, 45, 2)),)
ACUMULADA_HASTA = (24, 48, 72)               # plazos en los que se dibuja la lluvia acumulada desde el inicio


def proyeccion_wrf():
    import cartopy.crs as ccrs
    return ccrs.LambertConformal(central_longitude=LAMBERT["central_longitude"], central_latitude=LAMBERT["central_latitude"],
                                 standard_parallels=LAMBERT["standard_parallels"], cutoff=20,   # (por omisión corta en 30° S)
                                 globe=ccrs.Globe(semimajor_axis=LAMBERT["radio"], semiminor_axis=LAMBERT["radio"]))


def _base(titulo, inicio, plazo, region):
    """region: (lon mín, lon máx, lat mín, lat máx), o "dominio" (todo el WRF, en Lambert)."""
    import cartopy.crs as ccrs
    import cartopy.feature as cf
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Polygon
    if region == "dominio":
        x0, x1, y0, y1 = EXTENSION_XY
        alto = 11.5
        fig = plt.figure(figsize=(alto * (x1 - x0) / (y1 - y0) + 0.6, alto + 1.2), dpi=100)
        ax = fig.add_axes([0.03, 0.12, 0.94, 0.80], projection=proyeccion_wrf())
        ax.set_xlim(x0, x1); ax.set_ylim(y0, y1)
        ax.add_feature(cf.OCEAN.with_scale("50m"), facecolor="#cfe3f1", zorder=0)
        ax.add_feature(cf.LAND.with_scale("50m"), facecolor="#eceeef", zorder=0)
        ax.add_feature(cf.NaturalEarthFeature("cultural", "admin_1_states_provinces_lines", "50m"),
                       facecolor="none", edgecolor="#8a96a0", linewidth=0.5, zorder=4)
        ax.add_feature(cf.BORDERS.with_scale("50m"), edgecolor="#003f6b", linewidth=1.0, zorder=4)
        ax.add_feature(cf.COASTLINE.with_scale("50m"), edgecolor="#003f6b", linewidth=0.8, zorder=4)
        mapa = {"provincia": [], "vecinas": []}
    else:
        o, e, s, n = region
        alto = 10.0
        ancho = alto * (e - o) * math.cos(math.radians((s + n) / 2)) / (n - s) + 0.6
        fig = plt.figure(figsize=(ancho, alto + 1.2), dpi=100)
        ax = fig.add_axes([0.03, 0.12, 0.94, 0.80], projection=ccrs.PlateCarree())
        ax.set_extent(region, crs=ccrs.PlateCarree())
        # Un grado de longitud mide cos(lat) de uno de latitud: sin esto, el mapa sale ensanchado.
        ax.set_aspect(1 / math.cos(math.radians((s + n) / 2)))
        ax.set_facecolor("#cfe3f1")                              # el mar
        try:
            mapa = json.loads(MAPA_PROVINCIA.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            mapa = {"provincia": [], "vecinas": []}
    for anillo in mapa["vecinas"]:
        ax.add_patch(Polygon(anillo, closed=True, facecolor="#eceeef", edgecolor="#9aa5ad", lw=0.6,
                             transform=ccrs.PlateCarree(), zorder=0.5))
    for anillo in mapa["provincia"]:
        ax.add_patch(Polygon(anillo, closed=True, facecolor="#f7f7f5", edgecolor="none",
                             transform=ccrs.PlateCarree(), zorder=0.5))
    valida = inicio + timedelta(hours=plazo)
    local = valida - timedelta(hours=3)
    fig.text(0.03, 0.965, titulo, fontsize=17, fontweight="bold", va="center")
    dia = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"][local.weekday()]      # (sin depender del idioma del sistema)
    fig.text(0.03, 0.935, f"Corrida {inicio:%d/%m %H} UTC · +{plazo} h · válido {dia} {local:%d/%m %H} hs "
             f"({valida:%H} UTC)", fontsize=12.5, va="center")
    fig.text(0.97, 0.02, "WRF-SMN 4 km · Servicio Meteorológico Nacional (datos abiertos)",
             fontsize=9.5, ha="right", color="#555")
    return fig, ax, mapa


def _bordes(ax, mapa):
    import cartopy.crs as ccrs
    for anillo in mapa["provincia"]:
        x, y = zip(*anillo)
        ax.plot(x, y, color="#003f6b", lw=1.8, transform=ccrs.PlateCarree(), zorder=4)


def _ciudades(ax, ciudades, valores=None, fmt="{:.0f}", minimo=None, tam=11):
    import cartopy.crs as ccrs
    import matplotlib.patheffects as pe
    borde = [pe.withStroke(linewidth=3, foreground="white")]
    for nombre, (la, lo) in ciudades.items():
        ax.plot(lo, la, "o", ms=6, mfc="#003f6b", mec="white", mew=1.2, transform=ccrs.PlateCarree(), zorder=6)
        x = (valores or {}).get(nombre)
        con_valor = x is not None and (minimo is None or x >= minimo)
        txt = nombre + (f"  {fmt.format(x).replace('.', ',')}" if con_valor else "")
        ax.text(lo + 0.12, la + 0.08, txt, fontsize=tam, fontweight="bold", color="#0b2a44",
                transform=ccrs.PlateCarree(), zorder=7, path_effects=borde, clip_on=True)


def _barbas(ax, lat, lon, u, v, paso):
    import cartopy.crs as ccrs
    s = (slice(paso // 2, None, paso), slice(paso // 2, None, paso))
    ax.barbs(lon[s], lat[s], u[s] * KT, v[s] * KT, length=5.5, linewidth=0.6, color="#2b2b2b",
             transform=ccrs.PlateCarree(), zorder=5)


def _png(fig):
    import matplotlib.pyplot as plt
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def dibujar(campos, lluvia3, lat, lon, inicio, plazo, ciudades, region=REGION):
    """-> {"lluvia": PNG, "temp": PNG}. lluvia3: la lluvia de las 3 horas
    anteriores (None en el +0 h). region: la de la zona, o "dominio"."""
    import cartopy.crs as ccrs
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from .estilo_bentley import PRECIP_6H
    u, v = viento_uv(campos["magViento10"], campos["dirViento10"])
    paso = max(1, round(min(lat.shape) / 22))                     # ~22 barbas por lado
    tam = 9 if region == "dominio" else 11
    # Dónde se pintan los colores: en todo el dominio, en las coordenadas de la proyección del WRF
    # (su grilla ya está en esa proyección: sin reproyectar cada contorno, ~3 veces más rápido).
    if region == "dominio":
        proy = proyeccion_wrf()
        xy = proy.transform_points(ccrs.PlateCarree(), lon, lat)
        X, Y, tr = xy[..., 0], xy[..., 1], proy
    else:
        X, Y, tr = lon, lat, ccrs.PlateCarree()
    punto = lambda a: {n: valor_en(a, lat, lon, la, lo) for n, (la, lo) in ciudades.items()}
    salida = {}

    # 1) Lluvia de 3 h y viento
    fig, ax, mapa = _base("Lluvia en las 3 horas anteriores (mm) y viento a 10 m", inicio, plazo, region)
    limites, colores = PRECIP_6H
    cmap = ListedColormap(colores[1:-1]); cmap.set_under(colores[0]); cmap.set_over(colores[-1])
    norm = BoundaryNorm(limites, cmap.N)
    if lluvia3 is not None:
        m = ax.contourf(X, Y, lluvia3, levels=limites, cmap=cmap, norm=norm, extend="both",
                        transform=tr, zorder=2)
    else:
        m = ax.contourf(X, Y, np.zeros_like(lat), levels=limites, cmap=cmap, norm=norm, extend="both",
                        transform=tr, zorder=2)
        ax.text(0.5, 0.97, "Inicio de la corrida: todavía no hay lluvia acumulada", transform=ax.transAxes,
                ha="center", va="top", fontsize=12, zorder=8, bbox={"facecolor": "white", "alpha": 0.85, "lw": 0})
    _bordes(ax, mapa)
    _barbas(ax, lat, lon, u, v, paso)
    _ciudades(ax, ciudades, punto(lluvia3) if lluvia3 is not None else None, "{:.1f} mm", minimo=0.1, tam=tam)
    cax = fig.add_axes([0.05, 0.065, 0.90, 0.022])
    cb = fig.colorbar(m, cax=cax, orientation="horizontal", ticks=limites, extend="both", extendrect=True)
    cb.ax.set_xticklabels([f"{x:g}" for x in limites]); cb.ax.tick_params(labelsize=9.5)
    salida["lluvia"] = _png(fig)

    # 2) Temperatura y viento
    fig, ax, mapa = _base("Temperatura a 2 m (°C) y viento a 10 m", inicio, plazo, region)
    niveles = TEMP[0]
    m = ax.contourf(X, Y, campos["T2"], levels=niveles, cmap="turbo", extend="both",
                    transform=tr, zorder=2, alpha=0.9)
    if region != "dominio":           # en todo el dominio, sobre los Andes, las isotermas serían una mancha
        cs = ax.contour(lon, lat, campos["T2"], levels=niveles[::2], colors="#333", linewidths=0.5,
                        transform=ccrs.PlateCarree(), zorder=3)
        ax.clabel(cs, fmt="%d", fontsize=8.5, inline=True)
    _bordes(ax, mapa)
    _barbas(ax, lat, lon, u, v, paso)
    _ciudades(ax, ciudades, punto(campos["T2"]), "{:.0f}°", tam=tam)
    cax = fig.add_axes([0.05, 0.065, 0.90, 0.022])
    cb = fig.colorbar(m, cax=cax, orientation="horizontal", ticks=niveles[::2])
    cb.ax.tick_params(labelsize=9.5)
    salida["temp"] = _png(fig)
    return salida


# Intensidad de lluvia (mm/h) con colores de radar.
INTENSIDAD = ([0.5, 1, 2, 5, 10, 20, 30, 50, 75, 100],
              ["#a7d8f5", "#5cb3ec", "#2a8be0", "#1fbf4f", "#9ad61b", "#ffe11a", "#ffa412", "#f2511b", "#c8132b", "#9b2ad0",
               "#ff9bf0"])
ANIMACION = {"zona": "bsas", "horas": 24, "umbral_mm_h": 10.0, "minimo_mm_h": 2.0}


def dibujar_cuadro(intensidad, lat, lon, cuando, inicio, ciudades, region):
    """Un cuadro de la animación: la intensidad de la lluvia (mm/h) de los 10
    minutos que terminan en `cuando`, sobre la zona (más chico y liviano que las cartas)."""
    import cartopy.crs as ccrs
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.patheffects as pe
    import matplotlib.pyplot as plt
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from matplotlib.patches import Polygon
    o, e, s, n = region
    alto = 7.0
    fig = plt.figure(figsize=(alto * (e - o) * math.cos(math.radians((s + n) / 2)) / (n - s) + 0.4, alto + 1.0), dpi=90)
    ax = fig.add_axes([0.03, 0.11, 0.94, 0.80], projection=ccrs.PlateCarree())
    ax.set_extent(region, crs=ccrs.PlateCarree())
    ax.set_aspect(1 / math.cos(math.radians((s + n) / 2)))
    ax.set_facecolor("#24364a")                                   # oscuro, como una pantalla de radar
    try:
        mapa = json.loads(MAPA_PROVINCIA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        mapa = {"provincia": [], "vecinas": []}
    for anillo in mapa["vecinas"]:
        ax.add_patch(Polygon(anillo, closed=True, facecolor="#3a4a5c", edgecolor="#6b7d90", lw=0.5, transform=ccrs.PlateCarree(), zorder=0.5))
    for anillo in mapa["provincia"]:
        ax.add_patch(Polygon(anillo, closed=True, facecolor="#46576a", edgecolor="#e6ecf1", lw=1.4, transform=ccrs.PlateCarree(), zorder=0.6))
    limites, colores = INTENSIDAD
    cmap = ListedColormap(colores[1:-1]); cmap.set_under((0, 0, 0, 0)); cmap.set_over(colores[-1])
    datos = np.ma.masked_less(intensidad, limites[0])
    m = ax.pcolormesh(lon, lat, datos, cmap=cmap, norm=BoundaryNorm(limites, cmap.N), shading="auto",
                      transform=ccrs.PlateCarree(), zorder=2)
    borde = [pe.withStroke(linewidth=2.5, foreground="#0b1117")]
    for nombre, (la, lo) in ciudades.items():
        ax.plot(lo, la, "o", ms=4, mfc="white", mec="#0b1117", transform=ccrs.PlateCarree(), zorder=6)
        ax.text(lo + 0.1, la + 0.06, nombre, fontsize=9, color="white", transform=ccrs.PlateCarree(), zorder=7, path_effects=borde)
    local = cuando - timedelta(hours=3)
    dia = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"][local.weekday()]
    fig.text(0.03, 0.955, f"{dia} {local:%d/%m %H:%M} hs", fontsize=17, fontweight="bold", va="center")
    fig.text(0.97, 0.955, f"{cuando:%H:%M} UTC · +{(cuando - inicio).total_seconds() / 3600:.1f} h".replace(".", ","),
             fontsize=11, va="center", ha="right", color="#444")
    fig.text(0.03, 0.925, "Lluvia de los 10 minutos anteriores, como intensidad (mm/h) · WRF-SMN 4 km",
             fontsize=9.5, va="center", color="#444")
    cax = fig.add_axes([0.06, 0.055, 0.88, 0.02])
    cb = fig.colorbar(m, cax=cax, orientation="horizontal", ticks=limites, extend="max")
    cb.ax.set_xticklabels([f"{x:g}" for x in limites]); cb.ax.tick_params(labelsize=8.5)
    return _png(fig)


def horas_a_animar(maximos, cfg):
    """maximos: {hora: lluvia máxima de esa hora en la zona (mm)}. -> las horas
    que se animan (vacío si en ninguna se llega al umbral: no hay tormenta)."""
    a = {**ANIMACION, **(cfg or {})}
    dentro = {h: x for h, x in maximos.items() if 1 <= h <= a["horas"]}
    if not dentro or max(dentro.values()) < a["umbral_mm_h"]:
        return []
    con = {h for h, x in dentro.items() if x >= a["minimo_mm_h"]}
    return sorted({k for h in con for k in (h - 1, h, h + 1) if 1 <= k <= a["horas"]})


def archivos_24h(inicio, sesion):
    """Las direcciones de los archivos 24H de la corrida (listando la carpeta)."""
    import re
    r = sesion.get(f"{BASE}/?list-type=2&prefix=DATA/WRF/DET/{inicio:%Y/%m/%d/%H}/WRFDETAR_24H_", timeout=60)
    r.raise_for_status()
    return [f"{BASE}/{k}" for k in sorted(re.findall(r"<Key>([^<]+_24H_[^<]+\.nc)</Key>", r.text))]


def diarias_de(inicio, sesion, indice):
    """{ciudad: {"AAAA-MM-DD": {"tmin", "tmax"}}} de los archivos 24H de la corrida.
    indice: {ciudad: (fila, columna)} del punto de grilla de cada ciudad."""
    import h5py
    salida = {k: {} for k in indice}
    for direccion in archivos_24h(inicio, sesion):
        with h5py.File(ArchivoRemoto(direccion, sesion), "r") as h:
            t = h["time"]
            unidades = t.attrs.get("units", b"")
            unidades = unidades.decode() if isinstance(unidades, bytes) else str(unidades)
            # "hours since 2026-12-04" o "hours since 2026-12-04T12:00:00"
            base = datetime.fromisoformat(unidades.split("since", 1)[1].strip().replace(" ", "T")).replace(tzinfo=timezone.utc)
            fecha = (base + timedelta(hours=float(t[0]))).date().isoformat()
            # Algunos archivos traen solo una (ej. el último día de la corrida de 18 UTC: la
            # corrida no llega a cubrir ese día entero): la que falta queda en None.
            campos = {}
            for v in ("Tmin", "Tmax"):
                if v in h:
                    x = h[v][...]
                    campos[v] = x[0] if x.ndim == 3 else x
        valor = lambda v, ij: (round(float(campos[v][ij]), 1) if v in campos and math.isfinite(float(campos[v][ij])) else None)
        for k, ij in indice.items():
            previo = salida[k].get(fecha, {})
            salida[k][fecha] = {"tmin": valor("Tmin", ij) if "Tmin" in campos else previo.get("tmin"),
                                "tmax": valor("Tmax", ij) if "Tmax" in campos else previo.get("tmax")}
    return salida


def leer_diarias(raiz, clave):
    """El contenido de _wrf/_diarias/<clave>.json, o None."""
    try:
        return json.loads((carpeta(raiz) / "_diarias" / f"{clave}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def dibujar_acumulada(acum, lat, lon, inicio, horas, ciudades, region=REGION):
    """La lluvia acumulada desde el inicio de la corrida hasta +`horas` (mm). -> PNG"""
    import cartopy.crs as ccrs
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from .estilo_bentley import PRECIP_6H
    fig, ax, mapa = _base(f"Lluvia acumulada en las primeras {horas} h de la corrida (mm)", inicio, horas, region)
    limites, colores = PRECIP_6H
    cmap = ListedColormap(colores[1:-1]); cmap.set_under(colores[0]); cmap.set_over(colores[-1])
    if region == "dominio":
        proy = proyeccion_wrf()
        xy = proy.transform_points(ccrs.PlateCarree(), lon, lat)
        X, Y, tr = xy[..., 0], xy[..., 1], proy
    else:
        X, Y, tr = lon, lat, ccrs.PlateCarree()
    m = ax.contourf(X, Y, acum, levels=limites, cmap=cmap, norm=BoundaryNorm(limites, cmap.N), extend="both",
                    transform=tr, zorder=2)
    _bordes(ax, mapa)
    punto = {n: valor_en(acum, lat, lon, la, lo) for n, (la, lo) in ciudades.items()}
    _ciudades(ax, ciudades, punto, "{:.0f} mm", minimo=0.5, tam=9 if region == "dominio" else 11)
    fin = inicio + timedelta(hours=horas)
    dia = lambda t: ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"][(t - timedelta(hours=3)).weekday()]
    ini_l, fin_l = inicio - timedelta(hours=3), fin - timedelta(hours=3)
    fig.text(0.97, 0.935, f"desde {dia(inicio)} {ini_l:%d/%m %H} hs hasta {dia(fin)} {fin_l:%d/%m %H} hs",
             fontsize=11, va="center", ha="right", color="#444")
    cax = fig.add_axes([0.05, 0.065, 0.90, 0.022])
    cb = fig.colorbar(m, cax=cax, orientation="horizontal", ticks=limites, extend="both", extendrect=True)
    cb.ax.set_xticklabels([f"{x:g}" for x in limites]); cb.ax.tick_params(labelsize=9.5)
    return _png(fig)


def valor_en(a, lat, lon, la, lo):
    """El valor del punto de grilla más cercano (a 4 km, alcanza)."""
    if a is None:
        return None
    d = (lat - la) ** 2 + ((lon - lo) * math.cos(math.radians(la))) ** 2
    i = np.unravel_index(np.argmin(d), d.shape)
    x = float(a[i])
    return round(x, 2) if math.isfinite(x) else None


# ---------------------------------------------------------------------------
# Una corrida entera
# ---------------------------------------------------------------------------
def carpeta(raiz):
    return Path(raiz) / "cartas" / CARPETA


def corridas(raiz):
    """Las corridas guardadas (la más nueva primero): [contenido de su corrida.json]."""
    salida = []
    for d in sorted(carpeta(raiz).glob("[0-9]" * 10), reverse=True):
        try:
            salida.append(json.loads((d / "corrida.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return salida


def correr(cfg, raiz, sesion, ahora=None, latir=lambda: None):
    """Baja y dibuja la última corrida completa si todavía no está. -> cuántos
    mapas dibujó (0 si ya estaba). cfg: la sección "wrf" de cartas.yaml."""
    from ..ciudades import CIUDADES_COORD
    inicio = ultima_corrida(sesion, tuple(cfg.get("corridas_utc", (0, 6, 12, 18))), ahora)
    if inicio is None:
        return 0
    clave = f"{inicio:%Y%m%d%H}"
    final = carpeta(raiz) / clave
    if (final / "corrida.json").exists():
        return 0
    lat, lon = grilla(raiz, sesion, inicio)
    # Cada zona: qué parte de la grilla (la de todo el dominio, de a 2 puntos: 8 km alcanzan para
    # verlo entero y dibuja 4 veces más rápido) y qué ciudades lleva.
    zonas = []
    for z in cfg.get("zonas") or [{**ZONAS[0], "region": cfg.get("region", REGION)}, ZONAS[1]]:
        if z["region"] == "dominio":
            sel, ciudades = (slice(None, None, 2), slice(None, None, 2)), REFERENCIAS
        else:
            f0, f1, c0, c1 = recorte_de(lat, lon, z["region"])
            sel = (slice(f0, f1), slice(c0, c1))
            o, e, so, n = z["region"]
            ciudades = {k: c for k, c in CIUDADES_COORD.items() if o <= c[1] <= e and so <= c[0] <= n}
        zonas.append({**z, "region": z["region"] if z["region"] == "dominio" else tuple(z["region"]),
                      "sel": sel, "ciudades": ciudades})
    # Los valores de las ciudades del grupo: el punto de grilla más cercano (una vez por corrida).
    cos = lambda la: math.cos(math.radians(la))
    indice = {k: np.unravel_index(np.argmin((lat - la) ** 2 + ((lon - lo) * cos(la)) ** 2), lat.shape)
              for k, (la, lo) in CIUDADES_COORD.items()}
    en = lambda a, k: (None if a is None else (round(float(a[indice[k]]), 2) if math.isfinite(float(a[indice[k]])) else None))
    tmp = final.with_name(clave + ".nueva")
    shutil.rmtree(tmp, ignore_errors=True)
    for z in zonas:
        (tmp / z["id"]).mkdir(parents=True)
    log.info("WRF: corrida %s, dibujando %d plazos en %d zonas", inicio, len(PLAZOS), len(zonas))
    lluvia_h = {}                                    # plazo -> lluvia de esa hora (toda la grilla)
    puntos = {k: {} for k in CIUDADES_COORD}
    anim_cfg = {**ANIMACION, **(cfg.get("animacion") or {})}
    zona_anim = next((z for z in zonas if z["id"] == anim_cfg["zona"] and z["region"] != "dominio"), None)
    maximos = {}                                     # hora -> lluvia máxima de esa hora en la zona de la animación
    acumulada = np.zeros(lat.shape, dtype="float64")  # la lluvia desde el inicio (cada hora se suma una vez)
    sumadas = set()
    # Entorno de cada ciudad (20 km): la lluvia del día argentino sumada en cada punto del entorno
    # y el viento máximo, para guardar "en el punto" y "el máximo en 20 km" (sin guardar grillas).
    radio = float(cfg.get("radio_km", RADIO_KM))
    entorno = {k: vecinos(lat, lon, la, lo, radio) for k, (la, lo) in CIUDADES_COORD.items()}
    lluvia_dia = {}                                   # (ciudad, fecha) -> array de lluvias del entorno
    viento_dia = {}                                   # (ciudad, fecha) -> [viento en el punto, máximo en el entorno]
    def sumar(h, pp):
        if h >= 1 and h not in sumadas:              # (la del +0 h es la hora ANTERIOR al inicio: no va)
            acumulada[...] += np.nan_to_num(pp)
            sumadas.add(h)
            fecha = dia_9a9(inicio + timedelta(hours=h, minutes=-30))    # la hora (h-1, h]: su mitad
            for k, (ff, cc) in entorno.items():
                x = np.nan_to_num(pp[ff, cc])
                if (k, fecha) in lluvia_dia:
                    lluvia_dia[k, fecha] += x
                else:
                    lluvia_dia[k, fecha] = x.astype("float64")
    def anotar_maximo(h, pp):
        if zona_anim:
            x = pp[zona_anim["sel"]]
            maximos[h] = float(np.nanmax(x)) if x.size else 0.0
    try:
        for plazo in PLAZOS:
            campos = leer(url(inicio, plazo), VARIABLES, sesion)
            lluvia_h[plazo] = campos["PP"]
            anotar_maximo(plazo, campos["PP"]); sumar(plazo, campos["PP"])
            for h in range(max(1, plazo - 2), plazo):          # las 2 horas de antes: solo la lluvia
                if h not in lluvia_h:
                    lluvia_h[h] = leer(url(inicio, h), ("PP",), sesion)["PP"]
                    anotar_maximo(h, lluvia_h[h]); sumar(h, lluvia_h[h])
            lluvia3 = sum(lluvia_h[h] for h in range(plazo - 2, plazo + 1)) if plazo >= 3 else None
            for z in zonas:
                sel = z["sel"]
                imagenes = dibujar({k: a[sel] for k, a in campos.items()}, None if lluvia3 is None else lluvia3[sel],
                                   lat[sel], lon[sel], inicio, plazo, z["ciudades"], z["region"])
                for k, png in imagenes.items():
                    (tmp / z["id"] / f"{k}_f{plazo:03d}.png").write_bytes(png)
                if plazo in ACUMULADA_HASTA and len(sumadas) == plazo:          # tiene todas las horas
                    (tmp / z["id"] / f"acum_f{plazo:03d}.png").write_bytes(
                        dibujar_acumulada(acumulada[sel], lat[sel], lon[sel], inicio, plazo, z["ciudades"], z["region"]))
            for k in CIUDADES_COORD:
                ve = en(campos["magViento10"], k)
                puntos[k][str(plazo)] = {
                    "t": en(campos["T2"], k), "hr": en(campos["HR2"], k),
                    "viento": round(ve * KMH, 1) if ve is not None else None,
                    "dir": en(campos["dirViento10"], k), "lluvia3": en(lluvia3, k),
                    "lluvia_h": [en(lluvia_h[h], k) for h in range(max(1, plazo - 2), plazo + 1)] if plazo else []}
            fecha = dia_9a9(inicio + timedelta(hours=plazo))
            for k, (ff, cc) in entorno.items():
                vv = np.nan_to_num(campos["magViento10"][ff, cc]) * KMH
                punto = en(campos["magViento10"], k)
                previo = viento_dia.get((k, fecha), [0.0, 0.0])
                viento_dia[k, fecha] = [max(previo[0], (punto or 0) * KMH), max(previo[1], float(vv.max()) if vv.size else 0.0)]
            for h in [h for h in lluvia_h if h < plazo - 2]:
                del lluvia_h[h]                                   # ya no se usa: memoria
            latir()
        # La lluvia cada 10 minutos, solo si el WRF da tormenta en la zona.
        animacion = None
        horas = horas_a_animar(maximos, anim_cfg) if zona_anim else []
        if horas:
            log.info("WRF: lluvia de hasta %.0f mm/h: animación de %d horas", max(maximos.values()), len(horas))
            (tmp / "anim").mkdir()
            cuadros, sel = [], zona_anim["sel"]
            for h in horas:
                diez = leer(url(inicio, h, "10M"), ("PP",), sesion, todos=True)["PP"]
                diez = diez if diez.ndim == 3 else diez[None]
                for k in range(diez.shape[0]):
                    cuando = inicio + timedelta(hours=h, minutes=10 * k)
                    nombre = f"anim/c_{cuando:%Y%m%d%H%M}.png"
                    (tmp / nombre).write_bytes(dibujar_cuadro(diez[k][sel] * 6, lat[sel], lon[sel], cuando, inicio,
                                                              zona_anim["ciudades"], zona_anim["region"]))
                    cuadros.append({"t": cuando.isoformat(), "archivo": nombre})
                latir()
            animacion = {"zona": zona_anim["id"], "maximo_mm_h": round(max(maximos[h] for h in horas), 1),
                         "horas": anim_cfg["horas"], "umbral_mm_h": anim_cfg["umbral_mm_h"], "cuadros": cuadros}
        # El entorno de cada ciudad por día de 9 a 9 hs (solo los días que la corrida cubre enteros).
        horas_dia = {}
        for h in sumadas:
            f = dia_9a9(inicio + timedelta(hours=h, minutes=-30))
            horas_dia[f] = horas_dia.get(f, 0) + 1
        vecindad = {k: {} for k in CIUDADES_COORD}
        for (k, f), x in lluvia_dia.items():
            if horas_dia.get(f) != 24:
                continue
            ij = indice[k]
            punto_ll = None
            ff, cc = entorno[k]
            cerca = [n for n in range(len(ff)) if (ff[n], cc[n]) == tuple(int(v) for v in ij)]
            punto_ll = float(x[cerca[0]]) if cerca else None
            vv = viento_dia.get((k, f), [None, None])
            vecindad[k][f] = {"lluvia": round(punto_ll, 1) if punto_ll is not None else None,
                              "lluvia_max": round(float(x.max()), 1) if x.size else None,
                              "viento": round(vv[0], 0) if vv[0] is not None else None,
                              "viento_max": round(vv[1], 0) if vv[1] is not None else None}
        # Máxima y mínima del día (24H). Si falla, la corrida sigue igual (es un agregado).
        diarias = {}
        try:
            diarias = diarias_de(inicio, sesion, indice)
        except Exception as ex:
            log.warning("WRF: no se pudo leer la máxima y la mínima del día (%s)", str(ex)[:150])
        d = carpeta(raiz) / "_diarias"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{clave}.json.tmp").write_text(json.dumps({"inicio": inicio.isoformat(), "ciudades": diarias,
                                                       "vecindad": vecindad, "radio_km": radio},
                                                      ensure_ascii=False), encoding="utf-8")
        (d / f"{clave}.json.tmp").replace(d / f"{clave}.json")
        (tmp / "puntos.json").write_text(json.dumps({"inicio": inicio.isoformat(), "ciudades": puntos, "diarias": diarias},
                                                    ensure_ascii=False), encoding="utf-8")
        (tmp / "corrida.json").write_text(json.dumps({
            "inicio": inicio.isoformat(), "clave": clave, "plazos": PLAZOS,
            "zonas": [{"id": z["id"], "nombre": z["nombre"]} for z in zonas], "animacion": animacion,
            "acumulada": [h for h in ACUMULADA_HASTA if (tmp / zonas[0]["id"] / f"acum_f{h:03d}.png").exists()],
            "maximos_zona": {str(h): round(x, 1) for h, x in sorted(maximos.items()) if h <= anim_cfg["horas"]},
            "productos": {"lluvia": "Lluvia en 3 h y viento a 10 m", "temp": "Temperatura a 2 m y viento a 10 m"},
            "fuente": "WRF-SMN 4 km, Servicio Meteorológico Nacional (datos abiertos en AWS)",
        }, ensure_ascii=False), encoding="utf-8")
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)            # queda la corrida anterior; se reintenta en la próxima vuelta
        raise
    tmp.rename(final)
    limpiar(raiz, (ahora or datetime.now(timezone.utc)) - timedelta(days=float(cfg.get("conservar_dias", 2))))
    log.info("WRF: corrida %s lista", inicio)
    return len(PLAZOS) * 2 * len(zonas)


RADIO_KM = 20.0           # el "entorno" de cada ciudad para la lluvia y el viento (la convección no cae justo en el punto)


def vecinos(lat, lon, la, lo, radio_km=RADIO_KM):
    """Los puntos de grilla a menos de radio_km de (la, lo): (filas, columnas)."""
    i, j = np.unravel_index(np.argmin((lat - la) ** 2 + ((lon - lo) * math.cos(math.radians(la))) ** 2), lat.shape)
    m = int(radio_km / 4) + 2                       # la grilla es de 4 km: una ventana chica alrededor
    f0, f1, c0, c1 = max(0, i - m), i + m + 1, max(0, j - m), j + m + 1
    sl, so = lat[f0:f1, c0:c1], lon[f0:f1, c0:c1]
    d = 111.2 * np.hypot(sl - la, (so - lo) * math.cos(math.radians(la)))
    d[i - f0, j - c0] = 0.0                         # el punto de la ciudad va siempre (aunque la grilla sea gruesa)
    ff, cc = np.where(d <= radio_km)
    return ff + f0, cc + c0


def dia_9a9(t):
    """La fecha (ISO) del "día pluviométrico" de un instante UTC: de 9 a 9 hs
    argentinas (12 a 12 UTC), como el pluviómetro, las probabilidades del ECMWF
    y la lluvia del pronóstico publicado. Lleva la fecha del día en que empieza."""
    return (t - timedelta(hours=12)).date().isoformat()


DIARIAS_CONSERVAR = timedelta(days=400)        # como los valores del GFS en cada ciudad (puntos.py)


def limpiar(raiz, limite):
    """Borra las corridas que empezaron antes de `limite` (siempre queda la más nueva).
    Las máximas y mínimas (_diarias) se guardan 400 días: con ellas se verifica."""
    for f in (carpeta(raiz) / "_diarias").glob("*.json"):
        try:
            if datetime.strptime(f.stem, "%Y%m%d%H").replace(tzinfo=timezone.utc) < limite - DIARIAS_CONSERVAR:
                f.unlink()
        except ValueError:
            continue
    dirs = sorted(carpeta(raiz).glob("[0-9]" * 10), reverse=True)
    for d in dirs[1:]:
        try:
            ini = datetime.strptime(d.name, "%Y%m%d%H").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if ini < limite:
            shutil.rmtree(d, ignore_errors=True)
