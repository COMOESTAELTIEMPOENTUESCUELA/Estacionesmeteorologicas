"""
Pronóstico DETERMINÍSTICO del ECMWF (IFS, el modelo del centro europeo)
dibujado en el servidor con el MISMO formato que las cartas del GFS
(estilo_bentley.py): mismas cartas, colores y marco, para compararlos lado a
lado (en la página: Pronóstico → Modelo → GFS | ECMWF).

DE DÓNDE SALE: los datos abiertos del ECMWF (licencia CC BY 4.0: se cita al
ECMWF en cada mapa), en Amazon, al lado del ensamble que ya usa ecmwf.py:

    https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/20261227/00z/ifs/0p25/oper/
        20261227000000-24h-oper-fc.grib2    un archivo por plazo (todos los campos)
        20261227000000-24h-oper-fc.index    un renglón JSON por campo: param,
                                             levtype (sfc | pl), levelist, _offset, _length

- Solo las corridas de 00 y 12 UTC (las de 06 y 18 llegan nada más a +90 h).
  Salen unas 7-9 h después de su hora.
- Con el índice se piden SOLO los campos que se usan ("Range"), pero cada
  campo viene GLOBAL (no se puede pedir una región, como con el GFS): ~1 MB.
  20 campos por plazo: ~20-30 MB por plazo, ~0,7-1 GB por corrida (estimado:
  el tamaño real se ve en el registro de la primera corrida).
  La carta del IVT pide 20 campos más (q, u y v en los niveles que faltan): el doble.
  Por eso va apagada por omisión (cartas.yaml: ecmwf_pronostico.ivt).
- Se recorta a la región y se toma uno de cada dos puntos (0,25° -> 0,5°): el
  mismo detalle que el GFS de las cartas, y la mitad de cálculo.

DIFERENCIAS CON EL GFS (y cómo se resuelven, para que las cartas sean iguales):
- Nombres: msl, gh, u, v, t, r, w, q, 10u, 10v, sp, tp -> los del GFS.
- Vorticidad: el ECMWF da la RELATIVA (vo); la carta usa la ABSOLUTA del GFS
  (ABSV) y le resta f: se le suma f = 2Ω sen(lat) para que la cuenta sea igual.
- Lluvia: tp es la ACUMULADA desde el inicio (en metros): la de las últimas 6 h
  es tp(plazo) - tp(plazo - 6), por 1000 (mm).
- Niveles del IVT: el ECMWF abierto trae 1000, 925, 850, 700, 600, 500, 400 y
  300 hPa (el GFS, 17): el IVT sale un poco más suave.
"""
import json
import logging
import time
from datetime import datetime, timedelta, timezone

import numpy as np

from .ecmwf_plumas import BASES, ESPERAS

BASE = BASES[0]

log = logging.getLogger(__name__)

PLAZOS = list(range(0, 193, 6))          # como el GFS: +0 a +192 h, cada 6 h
NIVELES_IVT = [1000, 925, 850, 700, 600, 500, 400, 300]
ETIQUETA = "ECMWF IFS 0,25° (datos abiertos, CC BY 4.0)"
OMEGA = 7.2921e-5
CARTAS_SIN_IVT = ("mslp_jet", "850_thetae", "500_vort", "pcpn_850t")


PAUSA_S = 0.5                            # entre plazos: Amazon pide "más despacio" (503) con muchos pedidos seguidos


def _pedir(sesion, direccion, esperas=None, **kw):
    """GET con reintentos ante un 5xx o un corte, alternando Amazon y la copia
    de Google (como las plumas: Amazon responde 503 «SlowDown» de vez en cuando).
    404 en Amazon -> FileNotFoundError (todavía no está publicado)."""
    esperas = ESPERAS if esperas is None else esperas
    relativa = direccion.removeprefix(BASE + "/")
    for intento, espera in enumerate((*esperas, None)):
        copia = intento % len(BASES)
        try:
            r = sesion.get(f"{BASES[copia]}/{relativa}", **kw)
            if r.status_code == 404 and copia == 0:
                raise FileNotFoundError(f"{relativa.rsplit('/', 1)[-1]}: todavía no está")
            if r.status_code < 400:
                return r
            error = f"HTTP {r.status_code}"
            if r.status_code < 500 and r.status_code != 404:      # 403, 416...: no se arregla reintentando
                raise RuntimeError(f"{relativa.rsplit('/', 1)[-1]}: {error}")
        except (FileNotFoundError, RuntimeError):
            raise
        except Exception as ex:                    # corte de conexión, etc.
            error = str(ex)[:80]
        if espera is None:
            raise RuntimeError(f"{relativa.rsplit('/', 1)[-1]}: {error}")
        log.info("ECMWF (determinístico): %s, reintento en %d s", error, espera)
        time.sleep(espera)


DEMORA_MIN_H = 6          # antes de esto, la corrida seguro no está publicada


def url(inicio, plazo, extension):
    return (f"{BASE}/{inicio:%Y%m%d}/{inicio:%H}z/ifs/0p25/oper/"
            f"{inicio:%Y%m%d%H}0000-{plazo}h-oper-fc.{extension}")


def pedidos(con_ivt=False):
    """{(param, levtype, nivel o None): (variable GFS, nivel GFS)}."""
    p = {("msl", "sfc", None): ("PRMSL", "mean sea level"), ("sp", "sfc", None): ("PRES", "surface"),
         ("10u", "sfc", None): ("UGRD", "10 m above ground"), ("10v", "sfc", None): ("VGRD", "10 m above ground"),
         ("tp", "sfc", None): ("TP", "acumulada"),
         ("t", "pl", "850"): ("TMP", "850 mb"), ("t", "pl", "500"): ("TMP", "500 mb"),
         ("r", "pl", "850"): ("RH", "850 mb"), ("vo", "pl", "500"): ("VO", "500 mb"), ("w", "pl", "500"): ("VVEL", "500 mb")}
    for n in (1000, 850, 700, 500):
        p[("gh", "pl", str(n))] = ("HGT", f"{n} mb")
    for n in {250, 850, 500} | (set(NIVELES_IVT) if con_ivt else set()):
        p[("u", "pl", str(n))] = ("UGRD", f"{n} mb")
        p[("v", "pl", str(n))] = ("VGRD", f"{n} mb")
    if con_ivt:
        for n in NIVELES_IVT:
            p[("q", "pl", str(n))] = ("SPFH", f"{n} mb")
    return p


def leer_indice(texto):
    """Texto del .index -> {(param, levtype, nivel o None): (inicio, largo)}."""
    salida = {}
    for linea in texto.splitlines():
        try:
            x = json.loads(linea)
        except ValueError:
            continue
        clave = (x.get("param"), x.get("levtype"), x.get("levelist") if x.get("levtype") == "pl" else None)
        salida.setdefault(clave, (int(x["_offset"]), int(x["_length"])))
    return salida


def _a_media_grilla(campo):
    from .gfs import Campo
    return Campo(campo.lat[::2], campo.lon[::2], campo.valores[::2, ::2])


def bajar(inicio, plazo, sesion, region, con_ivt=False):
    """{(variable GFS, nivel GFS): Campo} del plazo. FileNotFoundError si no está publicado.
    Faltan campos en el índice -> KeyError (con cuáles), para verlo en el registro."""
    from .gfs import decodificar
    r = _pedir(sesion, url(inicio, plazo, "index"), timeout=60)
    indice = leer_indice(r.text)
    quiero = pedidos(con_ivt)
    faltan = [k for k in quiero if k not in indice]
    if faltan:
        raise KeyError(f"el índice del ECMWF no trae {faltan[:6]}")
    orden = sorted((indice[k], k) for k in quiero)
    grupos = []                                      # los campos seguidos, en un solo pedido
    for (ini, largo), clave in orden:
        if grupos and grupos[-1][1] == ini:
            grupos[-1][1] = ini + largo
            grupos[-1][2].append((clave, ini, largo))
        else:
            grupos.append([ini, ini + largo, [(clave, ini, largo)]])
    campos = {}
    for ini, fin, partes in grupos:
        d = _pedir(sesion, url(inicio, plazo, "grib2"), headers={"Range": f"bytes={ini}-{fin - 1}"}, timeout=180)
        for clave, a, largo in partes:
            campos[quiero[clave]] = _a_media_grilla(decodificar(d.content[a - ini:a - ini + largo], region))
    return campos


def traducir(campos, tp_anterior=None):
    """Los del ECMWF -> como los espera estilo_bentley.dibujar. Devuelve (campos, tp de este plazo)."""
    from .gfs import Campo
    salida = dict(campos)
    vo = salida.pop(("VO", "500 mb"))
    f = 2 * OMEGA * np.sin(np.radians(vo.lat))[:, None]
    salida[("ABSV", "500 mb")] = Campo(vo.lat, vo.lon, vo.valores + f)
    tp = salida.pop(("TP", "acumulada"))
    if tp_anterior is not None:
        mm = np.clip((tp.valores - tp_anterior.valores) * 1000.0, 0, None)    # m -> mm; nunca negativa
        salida[("APCP", "surface")] = Campo(tp.lat, tp.lon, mm)
    return salida, tp


def ultima_corrida(sesion, ahora=None, plazo_final=None):
    """La corrida de 00 o 12 UTC más nueva que ya tiene el último plazo, o None."""
    plazo_final = PLAZOS[-1] if plazo_final is None else plazo_final
    ahora = (ahora or datetime.now(timezone.utc)).astimezone(timezone.utc)
    # ECMWF publica cada corrida ~7 h después de su hora: no se pregunta por una
    # que no puede existir (si Amazon contesta 503, no se sabe si «no está» y fallaba).
    t = (ahora - timedelta(hours=DEMORA_MIN_H)).replace(minute=0, second=0, microsecond=0)
    t -= timedelta(hours=t.hour % 12)
    for _ in range(6):
        try:
            _pedir(sesion, url(t, plazo_final, "index"), headers={"Range": "bytes=0-0"}, timeout=30)
            return t
        except FileNotFoundError:
            pass
        t -= timedelta(hours=12)
    return None


def correr(cfg, productos, raiz, sesion, ahora=None, latir=lambda: None):
    """Dibuja todos los plazos de la última corrida si todavía no están.
    productos: los de cartas.yaml con fuente ecmwf_pronostico. -> imágenes dibujadas."""
    from . import estilo_bentley as eb, pronostico
    inicio = ultima_corrida(sesion, ahora)
    if inicio is None:
        return 0
    con_ivt = bool(cfg.get("ivt", False))
    productos = [p for p in productos if con_ivt or p.get("carta") != "ivt"]
    cartas = {p["carta"] for p in productos}

    def al_dia(p):
        d = pronostico.leer(raiz, p["id"])
        return d and datetime.fromisoformat(d["inicio"]) >= inicio and len(d["cuadros"]) >= len(PLAZOS)
    if not productos or all(al_dia(p) for p in productos):
        return 0
    log.info("cartas: pronóstico ECMWF de la corrida %s, dibujando %d plazos", inicio, len(PLAZOS))
    tmps = {p["id"]: pronostico.empezar(raiz, p["id"]) for p in productos}
    cuadros = {p["id"]: [] for p in productos}
    tp_ant = None
    try:
        for plazo in PLAZOS:
            crudos = bajar(inicio, plazo, sesion, eb.REGION, con_ivt)
            campos, tp_ant = traducir(crudos, tp_ant)
            imagenes = eb.dibujar(campos, inicio, plazo, niveles_ivt=NIVELES_IVT, etiqueta=ETIQUETA, cartas=cartas)
            for p in productos:
                nom = pronostico.nombre(p["id"], inicio, plazo)
                (tmps[p["id"]] / nom).write_bytes(imagenes[p["carta"]])
                cuadros[p["id"]].append((plazo, inicio + timedelta(hours=plazo), nom))
            latir()
            time.sleep(PAUSA_S)
    except Exception:
        for t in tmps.values():
            pronostico.descartar(t)        # queda la corrida anterior; se reintenta en la próxima vuelta
        raise
    conservar = timedelta(days=int(cfg.get("conservar_dias", 8)))
    for p in productos:
        pronostico.publicar(raiz, p["id"], tmps[p["id"]], inicio, cuadros[p["id"]],
                            conservar=conservar, ahora=ahora, extra={"marco": eb.marco(), "modelo": "ECMWF"})
    log.info("cartas: pronóstico ECMWF de la corrida %s listo", inicio)
    return len(PLAZOS) * len(productos)
