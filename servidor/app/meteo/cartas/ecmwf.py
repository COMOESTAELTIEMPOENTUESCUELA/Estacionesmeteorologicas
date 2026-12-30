"""
Probabilidades del ENSAMBLE del ECMWF (centro europeo, 51 miembros a 0,25°).

De dónde salen: los datos abiertos del ECMWF (licencia CC BY 4.0: hay que
citar al ECMWF), también en Amazon como el GFS:

    https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/20261204/00z/ifs/0p25/enfo/
        20261204000000-240h-enfo-ep.grib2    los productos del ensamble hasta +240 h
        20261204000000-240h-enfo-ep.index    un renglón JSON por campo: dónde empieza y cuánto mide

El "ep" trae los productos YA CALCULADOS por el ECMWF con sus 51 miembros (no
hay que bajar los miembros). Lo comprobado el 05/12/2026:
    tpg1, tpg5, tpg10, tpg20, tpg25, tpg50, tpg100   probabilidad (%) de lluvia
                                                      de más de 1, 5, ... mm en 24 h
    10fgg10, 10fgg15, 10fgg25                         probabilidad (%) de ráfagas de más
                                                      de 10, 15 y 25 m/s en 24 h
    (y anomalías de temperatura en 850 hPa, media y dispersión de presión,
     alturas, temperatura y viento: no se usan todavía)
Las ventanas de 24 h van cada 12 h ("0-24", "12-36", ...). Solo las corridas de
00 y 12 UTC; salen ~8 h después (la de 00 UTC a las 05 hs de la Argentina).

Se usan las ventanas de 12 a 12 UTC = de 9 a 9 hs (el DÍA PLUVIOMÉTRICO del SMN,
el mismo de los pluviómetros): en la de 00 UTC, "12-36", "36-60"...; en la de 12
UTC, "0-24", "24-48"... Siete días. Con el índice se piden solo esos campos
(~15 MB por corrida de los ~1,5 GB del archivo).

Se guarda en ARCHIVO_DIR/cartas/_ecmwf/<AAAAMMDDHH>/:
    <zona>/<producto>_d<k>.png   el mapa del día k (0 = el primero)
    puntos.json                   la probabilidad en cada ciudad, por día
    corrida.json                  las ventanas, los productos y las zonas
y en _ecmwf/_puntos/<corrida>.json (400 días: para verificar).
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

BASE = "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com"
CARPETA = "_ecmwf"
DIAS = 7
CONSERVAR = timedelta(days=3)
PUNTOS_CONSERVAR = timedelta(days=400)
# id -> (parámetro del ECMWF, título, unidad del umbral, paleta)
PRODUCTOS = {
    "lluvia1":   ("tpg1", "Probabilidad de lluvia (más de 1 mm en 24 h)", "lluvia"),
    "lluvia10":  ("tpg10", "Probabilidad de más de 10 mm en 24 h", "lluvia"),
    "lluvia25":  ("tpg25", "Probabilidad de más de 25 mm en 24 h", "lluvia"),
    "rafagas54": ("10fgg15", "Probabilidad de ráfagas de más de 54 km/h", "viento"),
    "rafagas90": ("10fgg25", "Probabilidad de ráfagas de más de 90 km/h", "viento"),
}
# Umbrales que se guardan SOLO como valores por ciudad (para el panel de consenso), sin mapas.
PUNTOS_EXTRA = {"lluvia5": "tpg5", "lluvia20": "tpg20", "lluvia50": "tpg50", "rafagas36": "10fgg10"}
ZONAS = [{"id": "bsas", "nombre": "Provincia de Buenos Aires", "region": [-64.6, -55.2, -41.6, -32.6]},
         {"id": "argentina", "nombre": "Argentina", "region": [-76.0, -50.0, -56.0, -20.5]}]
NIVELES = [5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100]
PALETAS = {"lluvia": ["#e0f3db", "#bfe6bf", "#8fd3a3", "#5bbf9a", "#2fa6a8", "#1f87b8", "#2266b5", "#2f43a0", "#3b2b8a", "#2a1660"],
           "viento": ["#fff3c4", "#ffe08a", "#ffc65c", "#ffa63d", "#ff8330", "#f25c2a", "#d93a2b", "#b51f2e", "#8c1233", "#5e0a2e"]}


DEMORA_MIN_H = 6          # antes de esto, la corrida seguro no está publicada


def url(inicio, extension):
    return f"{BASE}/{inicio:%Y%m%d}/{inicio:%H}z/ifs/0p25/enfo/{inicio:%Y%m%d%H}0000-240h-enfo-ep.{extension}"


def ultima_corrida(sesion, ahora=None):
    """La corrida (00 o 12 UTC) más nueva con los productos publicados, o None."""
    ahora = (ahora or datetime.now(timezone.utc)).astimezone(timezone.utc)
    # ECMWF publica cada corrida ~7 h después de su hora: no se pregunta por una
    # que no puede existir (si Amazon contesta 503, no se sabe si «no está» y fallaba).
    t = (ahora - timedelta(hours=DEMORA_MIN_H)).replace(minute=0, second=0, microsecond=0)
    t -= timedelta(hours=t.hour % 12)
    from .ecmwf_det import _pedir         # reintenta ante un 503 (Amazon: «más despacio»)
    for _ in range(8):                                    # hasta 4 días para atrás
        try:
            _pedir(sesion, url(t, "index"), headers={"Range": "bytes=0-0"}, timeout=30)
            return t
        except FileNotFoundError:                         # todavía no está: la anterior
            t -= timedelta(hours=12)
        except RuntimeError as ex:                        # un 503 que no se fue: NO se saltea a una más vieja
            log.info("ECMWF: no se pudo ver si salió la corrida %s (%s): se reintenta en la próxima vuelta", t, ex)
            return None
    return None


def ventanas(inicio):
    """Las ventanas de 12 a 12 UTC (9 a 9 hs) de la corrida: [(paso "a-b", desde, hasta)]."""
    primero = 12 if inicio.hour == 0 else 0
    salida = []
    for k in range(DIAS):
        a = primero + 24 * k
        if a + 24 > 240:
            break
        salida.append((f"{a}-{a + 24}", inicio + timedelta(hours=a), inicio + timedelta(hours=a + 24)))
    return salida


def bajar(inicio, sesion, region):
    """{(producto, paso): Campo} de los campos que se usan (recortados a la región con margen)."""
    from .gfs import decodificar
    r = sesion.get(url(inicio, "index"), timeout=60)
    r.raise_for_status()
    indice = {}
    for linea in r.text.splitlines():
        try:
            x = json.loads(linea)
        except ValueError:
            continue
        indice.setdefault((x.get("param"), x.get("step")), (int(x["_offset"]), int(x["_length"])))
    todos = {**{k: v[0] for k, v in PRODUCTOS.items()}, **PUNTOS_EXTRA}
    pedidos = sorted((indice[(p, paso)], (prod, paso)) for prod, p in todos.items()
                     for paso, _, _ in ventanas(inicio) if (p, paso) in indice)
    # Los campos seguidos en el archivo, en un solo pedido (menos pedidos HTTP).
    grupos = []
    for (ini, largo), clave in pedidos:
        if grupos and grupos[-1][1] == ini:
            grupos[-1][1] = ini + largo
            grupos[-1][2].append((clave, ini, largo))
        else:
            grupos.append([ini, ini + largo, [(clave, ini, largo)]])
    campos = {}
    for ini, fin, partes in grupos:
        datos = sesion.get(url(inicio, "grib2"), headers={"Range": f"bytes={ini}-{fin - 1}"}, timeout=120)
        datos.raise_for_status()
        for clave, a, largo in partes:
            campos[clave] = decodificar(datos.content[a - ini:a - ini + largo], region)
    return campos


def _texto_ventana(desde, hasta):
    dia = lambda t: ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"][(t - timedelta(hours=3)).weekday()]
    a, b = desde - timedelta(hours=3), hasta - timedelta(hours=3)
    return f"de {dia(desde)} {a:%d/%m %H} hs a {dia(hasta)} {b:%d/%m %H} hs"


def dibujar(campo, producto, inicio, desde, hasta, ciudades, zona):
    """El mapa de probabilidad de un producto en una ventana. -> PNG"""
    import cartopy.crs as ccrs
    import cartopy.feature as cf
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.patheffects as pe
    import matplotlib.pyplot as plt
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from matplotlib.patches import Polygon
    from .wrf import MAPA_PROVINCIA
    _, titulo, paleta = PRODUCTOS[producto]
    o, e, s, n = zona["region"]
    latc = (s + n) / 2
    alto = 10.0
    fig = plt.figure(figsize=(alto * (e - o) * math.cos(math.radians(latc)) / (n - s) + 0.6, alto + 1.3), dpi=90)
    ax = fig.add_axes([0.03, 0.11, 0.94, 0.78], projection=ccrs.PlateCarree())
    ax.set_extent(zona["region"], crs=ccrs.PlateCarree())
    ax.set_aspect(1 / math.cos(math.radians(latc)))
    if zona["id"] == "bsas":
        ax.set_facecolor("#cfe3f1")
        try:
            mapa = json.loads(MAPA_PROVINCIA.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            mapa = {"provincia": [], "vecinas": []}
        for anillo in mapa["vecinas"]:
            ax.add_patch(Polygon(anillo, closed=True, facecolor="#eceeef", edgecolor="#9aa5ad", lw=0.6, transform=ccrs.PlateCarree(), zorder=0.5))
        for anillo in mapa["provincia"]:
            ax.add_patch(Polygon(anillo, closed=True, facecolor="#f7f7f5", edgecolor="#003f6b", lw=1.8, transform=ccrs.PlateCarree(), zorder=0.6))
            ax.add_patch(Polygon(anillo, closed=True, facecolor="none", edgecolor="#003f6b", lw=1.8, transform=ccrs.PlateCarree(), zorder=4))
    else:
        ax.add_feature(cf.OCEAN.with_scale("50m"), facecolor="#cfe3f1", zorder=0)
        ax.add_feature(cf.LAND.with_scale("50m"), facecolor="#eceeef", zorder=0)
        ax.add_feature(cf.NaturalEarthFeature("cultural", "admin_1_states_provinces_lines", "50m"),
                       facecolor="none", edgecolor="#8a96a0", linewidth=0.5, zorder=4)
        ax.add_feature(cf.BORDERS.with_scale("50m"), edgecolor="#003f6b", linewidth=1.0, zorder=4)
        ax.add_feature(cf.COASTLINE.with_scale("50m"), edgecolor="#003f6b", linewidth=0.8, zorder=4)
    colores = PALETAS[paleta]
    cmap = ListedColormap(colores); cmap.set_under((1, 1, 1, 0))
    lon, lat = np.meshgrid(campo.lon, campo.lat)
    # Contornos (no cuadraditos de 0,25°): por debajo del 5 % no se pinta.
    m = ax.contourf(lon, lat, campo.valores, levels=NIVELES, cmap=cmap, norm=BoundaryNorm(NIVELES, cmap.N),
                    transform=ccrs.PlateCarree(), zorder=2, alpha=0.9)
    borde = [pe.withStroke(linewidth=3, foreground="white")]
    tam = 11 if zona["id"] == "bsas" else 9
    for nombre, (la, lo) in ciudades.items():
        v = valor_en(campo, la, lo)
        ax.plot(lo, la, "o", ms=5, mfc="#003f6b", mec="white", mew=1, transform=ccrs.PlateCarree(), zorder=6)
        ax.text(lo + 0.12, la + 0.08, f"{nombre}  {v:.0f} %" if v is not None else nombre, fontsize=tam, fontweight="bold",
                color="#0b2a44", transform=ccrs.PlateCarree(), zorder=7, path_effects=borde, clip_on=True)
    fig.text(0.03, 0.97, titulo, fontsize=15 if zona["id"] == "bsas" else 13, fontweight="bold", va="center")
    fig.text(0.03, 0.942, _texto_ventana(desde, hasta).capitalize(), fontsize=12, va="center")
    fig.text(0.03, 0.917, f"Ensamble del ECMWF (51 miembros) · corrida {inicio:%d/%m %H} UTC", fontsize=10.5, va="center", color="#444")
    fig.text(0.97, 0.02, "Fuente: ECMWF, datos abiertos (CC BY 4.0)", fontsize=9, ha="right", color="#555")
    cax = fig.add_axes([0.06, 0.06, 0.88, 0.02])
    cb = fig.colorbar(m, cax=cax, orientation="horizontal", ticks=NIVELES)
    cb.ax.set_xticklabels([f"{x}%" for x in NIVELES]); cb.ax.tick_params(labelsize=9)
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def valor_en(campo, la, lo):
    """La probabilidad del punto de grilla más cercano (0,25°), o None."""
    if campo is None or not len(campo.lat) or not len(campo.lon):
        return None
    i, j = int(np.argmin(np.abs(campo.lat - la))), int(np.argmin(np.abs(campo.lon - lo)))
    x = float(campo.valores[i, j])
    return round(x) if math.isfinite(x) else None


def carpeta(raiz):
    return Path(raiz) / "cartas" / CARPETA


def corridas(raiz):
    salida = []
    for d in sorted(carpeta(raiz).glob("[0-9]" * 10), reverse=True):
        try:
            salida.append(json.loads((d / "corrida.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return salida


def leer_puntos(raiz, clave):
    try:
        return json.loads((carpeta(raiz) / "_puntos" / f"{clave}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def correr(cfg, raiz, sesion, ahora=None, latir=lambda: None):
    """Baja y dibuja la última corrida si todavía no está. -> cuántos mapas dibujó.
    cfg: la sección "ecmwf" de cartas.yaml."""
    from ..ciudades import CIUDADES_COORD
    from .wrf import REFERENCIAS
    inicio = ultima_corrida(sesion, ahora)
    if inicio is None:
        return 0
    clave = f"{inicio:%Y%m%d%H}"
    final = carpeta(raiz) / clave
    if (final / "corrida.json").exists():
        return 0
    if any(datetime.fromisoformat(c["inicio"]) > inicio for c in corridas(raiz)):   # ya hay una más nueva: no se dibuja una vieja
        return 0
    zonas = cfg.get("zonas") or ZONAS
    # Una sola descarga con la región que cubre todas las zonas.
    region = (min(z["region"][0] for z in zonas), max(z["region"][1] for z in zonas),
              min(z["region"][2] for z in zonas), max(z["region"][3] for z in zonas))
    log.info("ECMWF: ensamble de la corrida %s", inicio)
    campos = bajar(inicio, sesion, region)
    vents = ventanas(inicio)
    tmp = final.with_name(clave + ".nueva")
    shutil.rmtree(tmp, ignore_errors=True)
    n = 0
    try:
        for z in zonas:
            (tmp / z["id"]).mkdir(parents=True)
            o, e, s, nn = z["region"]
            ciudades = ({k: c for k, c in CIUDADES_COORD.items() if o <= c[1] <= e and s <= c[0] <= nn}
                        if z["id"] == "bsas" else REFERENCIAS)
            for k, (paso, desde, hasta) in enumerate(vents):
                for prod in PRODUCTOS:
                    c = campos.get((prod, paso))
                    if c is None:
                        continue
                    (tmp / z["id"] / f"{prod}_d{k}.png").write_bytes(dibujar(c, prod, inicio, desde, hasta, ciudades, z))
                    n += 1
                latir()
        puntos = {ciudad: [{prod: valor_en(campos.get((prod, paso)), la, lo) for prod in [*PRODUCTOS, *PUNTOS_EXTRA]}
                           for paso, _, _ in vents] for ciudad, (la, lo) in CIUDADES_COORD.items()}
        datos = {"inicio": inicio.isoformat(), "ventanas": [{"desde": d.isoformat(), "hasta": h.isoformat()} for _, d, h in vents],
                 "ciudades": puntos}
        (tmp / "puntos.json").write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
        p = carpeta(raiz) / "_puntos"
        p.mkdir(parents=True, exist_ok=True)
        (p / f"{clave}.json").write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
        (tmp / "corrida.json").write_text(json.dumps({
            "inicio": inicio.isoformat(), "clave": clave,
            "ventanas": [{"desde": d.isoformat(), "hasta": h.isoformat()} for _, d, h in vents],
            "productos": {k: v[1] for k, v in PRODUCTOS.items()},
            "zonas": [{"id": z["id"], "nombre": z["nombre"]} for z in zonas],
            "fuente": "Ensamble del ECMWF (51 miembros, 0,25°), datos abiertos CC BY 4.0",
        }, ensure_ascii=False), encoding="utf-8")
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    tmp.rename(final)
    limpiar(raiz, (ahora or datetime.now(timezone.utc)) - timedelta(days=float(cfg.get("conservar_dias", 3))))
    log.info("ECMWF: corrida %s lista (%d mapas)", inicio, n)
    return n


def limpiar(raiz, limite):
    """Borra las corridas que empezaron antes de `limite` (queda siempre la más nueva);
    los valores por ciudad (_puntos) se guardan 400 días."""
    for f in (carpeta(raiz) / "_puntos").glob("*.json"):
        try:
            if datetime.strptime(f.stem, "%Y%m%d%H").replace(tzinfo=timezone.utc) < limite - PUNTOS_CONSERVAR:
                f.unlink()
        except ValueError:
            continue
    for d in sorted(carpeta(raiz).glob("[0-9]" * 10), reverse=True)[1:]:
        try:
            if datetime.strptime(d.name, "%Y%m%d%H").replace(tzinfo=timezone.utc) < limite:
                shutil.rmtree(d, ignore_errors=True)
        except ValueError:
            continue
