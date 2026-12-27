"""
Lo que REALMENTE pasó cada día, en los mismos términos en que se pronostica.

El día es el día CIVIL en hora argentina (00 a 24 hs), también para la
MÍNIMA (MINIMA_CIVIL, por defecto). Con MINIMA_CIVIL = False la mínima va de
21 a 21 hs (00 a 00 UTC), como la verificaba antes el equipo: la menor de
los dos termómetros de mínima del SMN, el de las 12 UTC (21 a 09 hs, la
madrugada) y el de las 00 UTC del día siguiente (09 a 21 hs). Ver
temperaturas().

Además de los valores del día se guarda el detalle por período (madrugada,
mañana, tarde, noche) para poder verificar por período más adelante.

Las funciones de este archivo son "puras" (reciben listas, devuelven dicts):
se prueban sin base de datos. `calcular` es la única que lee y escribe.
"""
import logging
import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from psycopg.types.json import Jsonb

from ..ingesta.base import HORA_ARG
from . import etiquetas as et

log = logging.getLogger(__name__)

# Un día cuenta como completo si hay datos en al menos 18 de sus 24 horas.
COMPLETITUD_MINIMA = COMPLETITUD_MINIMA_DEFECTO = 0.75
# Para el viento alcanza con 8 horas: varias estaciones del SMN (Bolívar,
# Tandil, Dolores) solo reportan de 09 a 21 hs, a veces con huecos, y lo que
# se pronostica es sobre todo el viento del día.
COMPLETITUD_VIENTO = COMPLETITUD_VIENTO_DEFECTO = 8 / 24

PERIODOS = (("madrugada", 0, 6), ("mañana", 6, 12), ("tarde", 12, 18), ("noche", 18, 24))

# Los grupos 1sTTT / 2sTTT de la sección 3 del SYNOP traen la máxima y la
# mínima de las 12 horas ANTERIORES al reporte (00 y 12 UTC).
HORAS_EXTREMO = 12

# Tiempo presente (ww, tabla 4677 de la OMM) que indica precipitación en la
# estación: 20-27 (en la última hora, no ahora), 50-97 y 99 (ahora).
# No cuentan: 28 (niebla), 29 y 98 (tormenta sin precipitación informada).
WW_PRECIPITACION = set(range(20, 28)) | set(range(50, 98)) | {99}

# Umbrales del equipo de Pronóstico UNLP (km/h), los mismos que usan sus
# importadores (viento_a_categoria / vientoACategoria). Se aplican al viento
# MEDIO horario más alto del día, no a las ráfagas.
CATEGORIAS_VIENTO = CATEGORIAS_VIENTO_DEFECTO = (("LEVES", 22), ("MODERADOS", 29), ("REGULARES", 39), ("FUERTES", math.inf))
SECTORES = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
CALMA_MS = 0.5

UMBRAL_PP_MM = UMBRAL_PP_MM_DEFECTO = 0.1
# ¿La traza (precipitación inapreciable, menos de 0,1 mm) cuenta como día con
# precipitación? Sí: alcanza con que el SYNOP informe lluvia o llovizna (ww).
# No: además el pluviómetro tiene que haber medido algo (0,1 mm o más); una
# llovizna que dejó solo traza cuenta como día sin precipitación.
TRAZA_CUENTA = TRAZA_CUENTA_DEFECTO = True
# Una cantidad del SYNOP (ej. 24 h de 9 a 9) cuenta para el día si su período
# cae al menos en esta fracción dentro del día.
SUPERPOSICION_LLUVIA = SUPERPOSICION_LLUVIA_DEFECTO = 0.75
# Los valores de arriba se pueden cambiar desde la página (Administración):
# ver ajustes.py. Los *_DEFECTO son los de siempre.
# ¿La mínima es la del día civil (00 a 24 hs, como la máxima)? Si no, de 21 a
# 21 hs (los dos termómetros de mínima del SMN, como se verificaba antes).
MINIMA_CIVIL = MINIMA_CIVIL_DEFECTO = True
INTERVALO_EMA = timedelta(minutes=10)      # lo que suele abarcar cada lectura de lluvia de una EMA


def limites(dia):
    """Día civil argentino -> (inicio, fin) en UTC."""
    inicio = datetime(dia.year, dia.month, dia.day, tzinfo=HORA_ARG).astimezone(timezone.utc)
    return inicio, inicio + timedelta(days=1)


def hora_local(ts):
    return ts.astimezone(HORA_ARG).hour


def periodo_de(hora):
    return next(n for n, a, b in PERIODOS if a <= hora < b)


def categoria_viento(kmh):
    return next(c for c, tope in CATEGORIAS_VIENTO if kmh <= tope)


def sector(grados):
    return SECTORES[round(grados / 45) % 8]


def _completitud(tiempos, inicio, fin):
    horas = {(t - inicio) // timedelta(hours=1) for t in tiempos if inicio <= t < fin}
    return round(len(horas) / ((fin - inicio) / timedelta(hours=1)), 2)


# ---------------------------------------------------------------------------
# Temperatura
# ---------------------------------------------------------------------------
def ventana_minima(dia):
    """Período de la mínima del día: de 21 hs del día anterior a 21 hs del
    día (00 a 00 UTC). Es justo la suma de los períodos de los dos
    termómetros de mínima del SMN: el de las 12 UTC (21 a 09 hs) y el de
    las 00 UTC del día siguiente (09 a 21 hs)."""
    inicio, fin = limites(dia)
    return inicio - timedelta(hours=3), fin - timedelta(hours=3)


def temperaturas(lecturas, extremos, dia):
    """Máxima y mínima del día.

    lecturas: [(ts, °C)] de temperatura (horarias del SYNOP o cada pocos
        minutos de una EMA).
    extremos: [(ts, 'tmax'|'tmin', °C)] de los grupos del SYNOP; cada uno
        vale para las 12 h anteriores a ts.

    MÍNIMA con MINIMA_CIVIL (por defecto): del día civil (00 a 24 hs), con
    el mismo cuidado que la máxima para los grupos del SYNOP que caen en
    parte afuera (el de las 12 UTC cubre de 21 a 09 hs: vale solo si la
    mínima fue dentro del día). Se guarda también la de 21 a 21 ("tmin_2121").

    MÍNIMA sin MINIMA_CIVIL: de 21 a 21 hs (ventana_minima), como la verificaba el equipo: la
    menor entre los termómetros de mínima de las 12 UTC del día y de las
    00 UTC del día siguiente, y las lecturas de ese período (por si falta
    algún parte; las EMA no tienen termómetros). Los dos grupos caen enteros
    dentro de la ventana: no hay que adivinar de qué día son. Así cuenta la
    mínima de la madrugada y también la "nocturna" de un frente frío que
    pasa de día (la temperatura baja hasta las 21 hs). Se guarda también la
    del día civil (00 a 24 hs, "tmin_civil"), para comparar.

    MÁXIMA: del día civil (00 a 24 hs). Las lecturas horarias pueden
    perderse el extremo real (que ocurre entre dos horas), por eso se suma el
    grupo del SYNOP de las 00 UTC (09 a 21 hs, todo dentro del día). Un grupo
    que cae en parte afuera del día se usa solo si ocurrió dentro: la lectura
    más extrema de su período tiene que estar dentro del día, y el valor ser
    más extremo que todas las lecturas de afuera (el extremo real casi
    siempre cae ENTRE dos lecturas: ser apenas más extremo que la lectura de
    afuera no prueba nada). Si de las horas de afuera no hay lecturas
    (estaciones que no reportan de noche), se usa si la mayor parte de su
    período cae dentro del día.

    Cada extremo vale si el período tiene lecturas casi completas o si lo
    respalda un grupo del SYNOP ("tmax_ok", "tmin_ok").
    """
    inicio, fin = limites(dia)
    del_dia = [(t, v) for t, v in lecturas if inicio <= t < fin]
    v0, v1 = ventana_minima(dia)
    de_la_ventana = [(t, v) for t, v in lecturas if v0 < t <= v1]
    civil = _minima_civil(lecturas, extremos, dia)
    if not del_dia and not de_la_ventana:
        return None
    completitud = _completitud([t for t, _ in del_dia], inicio, fin)
    fuente = {"tmax": "lecturas", "tmin": "lecturas"}
    con_grupo = {"tmax": False, "tmin": False}

    # ---- Máxima (día civil) ----
    tmax_t, tmax = max(del_dia, key=lambda x: x[1]) if del_dia else (None, None)
    for ts, tipo, valor in extremos:
        desde = ts - timedelta(hours=HORAS_EXTREMO)
        if tipo != "tmax" or ts <= inicio or desde >= fin or not del_dia:
            continue
        afuera = [(t, v) for t, v in lecturas if desde <= t < inicio or fin <= t <= ts]
        horas_afuera = (max(inicio - desde, timedelta(0)) + max(ts - fin, timedelta(0))) / timedelta(hours=1)
        if horas_afuera:
            if len({t.replace(minute=0) for t, _ in afuera}) >= 0.6 * horas_afuera:
                adentro = [v for t, v in del_dia if desde <= t <= ts]
                if not (adentro and valor > max(v for _, v in afuera) + 0.05 and max(adentro) >= max(v for _, v in afuera)):
                    continue
            elif horas_afuera > HORAS_EXTREMO / 2:
                continue   # sin lecturas para comprobar y casi todo afuera
        con_grupo["tmax"] = True
        if valor > tmax:
            dentro = [(t, v) for t, v in del_dia if desde <= t <= ts] or del_dia
            tmax, fuente["tmax"] = valor, "synop"
            tmax_t = max(dentro, key=lambda x: x[1])[0]

    # ---- Mínima (21 a 21 hs) ----
    tmin_t, tmin = min(de_la_ventana, key=lambda x: x[1]) if de_la_ventana else (None, None)
    grupos = [(ts, valor) for ts, tipo, valor in extremos
              if tipo == "tmin" and v0 < ts <= v1 and ts - timedelta(hours=HORAS_EXTREMO) >= v0]
    for ts, valor in grupos:
        con_grupo["tmin"] = True
        if tmin is None or valor < tmin:
            dentro = [(t, v) for t, v in de_la_ventana if ts - timedelta(hours=HORAS_EXTREMO) < t <= ts]
            tmin, fuente["tmin"] = valor, "synop"
            # La hora: la de la lectura más fría del período del termómetro.
            tmin_t = min(dentro, key=lambda x: x[1])[0] if dentro else ts
    completitud_min = _completitud([t - timedelta(seconds=1) for t, _ in de_la_ventana], v0, v1)
    # Con un solo termómetro, la otra mitad tiene que tener lecturas (al
    # menos una cada 3 horas, como las estaciones que reportan cada 3 h).
    mitades = {ts.astimezone(timezone.utc).hour for ts, _ in grupos}
    tmin_ok = (completitud_min >= COMPLETITUD_MINIMA or mitades >= {0, 12}
               or (bool(mitades) and _completitud([t - timedelta(seconds=1) for t, _ in de_la_ventana],
                                                 *((v0, v0 + timedelta(hours=12)) if 0 in mitades
                                                   else (v0 + timedelta(hours=12), v1))) >= 0.33))
    tmin_civil = min((v for _, v in del_dia), default=None)
    tmin_2121 = tmin if tmin_ok else None
    if MINIMA_CIVIL:                     # la del día civil reemplaza a la de 21 a 21
        tmin_t, tmin, tmin_ok = civil["ts"], civil["valor"], civil["ok"]
        fuente["tmin"] = civil["fuente"]
        tmin_civil = tmin

    por_periodo = {}
    for nombre, a, b in PERIODOS:
        vals = [v for t, v in del_dia if a <= hora_local(t) < b]
        if vals:
            por_periodo[nombre] = {"min": min(vals), "max": max(vals), "media": round(sum(vals) / len(vals), 1)}
    # Una mínima de entre las 21 y las 24 del día anterior es de la noche
    # que lleva al día: cuenta como de la madrugada.
    tmin_antes = not MINIMA_CIVIL and tmin_t is not None and tmin_t <= inicio      # en el día civil, nunca
    return {
        "tmax": tmax, "tmax_hora": hora_local(tmax_t) if tmax_t else None,
        "tmin": tmin, "tmin_hora": hora_local(tmin_t) if tmin_t else None,
        # Cuándo fue (para el Día 1: si fue antes de publicar el pronóstico, ya se sabía).
        "tmin_ts": tmin_t.isoformat() if tmin_t else None,
        "tmin_periodo": None if tmin_t is None else ("madrugada" if tmin_antes else periodo_de(hora_local(tmin_t))),
        "tmin_dia_anterior": tmin_antes, "tmin_civil": tmin_civil, "tmin_2121": tmin_2121,
        "tmin_ventana": "civil" if MINIMA_CIVIL else "21a21",
        "tmin_sin_comprobar": civil["sin_comprobar"] if MINIMA_CIVIL else None,
        "completitud": completitud, "fuente": fuente, "periodos": por_periodo,
        "tmax_ok": tmax is not None and (completitud >= COMPLETITUD_MINIMA or con_grupo["tmax"]),
        "tmin_ok": tmin is not None and tmin_ok,
    }


def _minima_civil(lecturas, extremos, dia):
    """La mínima del día civil (00 a 24 hs): la menor lectura del día y, de
    los grupos 2sTTT del SYNOP (mínima de las 12 h anteriores), los que caen
    dentro. Uno que cae en parte afuera (el de las 12 UTC: de 21 a 09 hs) vale
    solo si la mínima fue DENTRO del día: la lectura más fría de su período
    está dentro y el valor es más frío que todas las de afuera (como la
    máxima). Sin lecturas de afuera para comprobarlo, vale si la mayor parte
    de su período cae dentro. -> {"valor", "ts", "ok", "fuente"}"""
    inicio, fin = limites(dia)
    del_dia = [(t, v) for t, v in lecturas if inicio <= t < fin]
    t_min, v_min = min(del_dia, key=lambda x: x[1]) if del_dia else (None, None)
    fuente, con_grupo, sin_comprobar = "lecturas", False, None
    for ts, tipo, valor in extremos:
        desde = ts - timedelta(hours=HORAS_EXTREMO)
        if tipo != "tmin" or ts <= inicio or desde >= fin:
            continue
        afuera = [(t, v) for t, v in lecturas if desde <= t < inicio or fin <= t <= ts]
        horas_afuera = (max(inicio - desde, timedelta(0)) + max(ts - fin, timedelta(0))) / timedelta(hours=1)
        comprobado = True
        if horas_afuera:
            if len({t.replace(minute=0) for t, _ in afuera}) >= 0.6 * horas_afuera:
                adentro = [v for t, v in del_dia if desde <= t <= ts]
                if not (adentro and valor < min(v for _, v in afuera) - 0.05 and min(adentro) <= min(v for _, v in afuera)):
                    continue
            elif horas_afuera > HORAS_EXTREMO / 2:
                continue        # sin lecturas para comprobar y casi todo afuera
            else:
                comprobado = False   # se acepta (la mayor parte cae en el día), pero sin poder comprobarlo
        con_grupo = True
        if v_min is None or valor < v_min:
            dentro = [(t, v) for t, v in del_dia if desde <= t <= ts]
            v_min, fuente = valor, "synop"
            # Por qué no se puede asegurar que sea del día (se muestra en la página).
            a0, a1 = hora_local(desde), hora_local(desde + timedelta(hours=horas_afuera))
            sin_comprobar = None if comprobado else (
                f"El termómetro de mínima del SYNOP de las {ts.astimezone(timezone.utc):%H} UTC registra la menor temperatura "
                f"de las 12 horas anteriores ({hora_local(desde):02d} a {hora_local(ts):02d} hs). {int(horas_afuera)} de esas horas "
                f"({a0:02d} a {a1 if a1 else 24:02d} hs) son del día anterior, y la estación no informó la temperatura a esas horas: "
                f"no se puede saber si los {str(valor).replace('.', ',')} °C fueron antes o después de las 00 hs. Se toma como "
                f"mínima del día porque la mayor parte del período del termómetro cae dentro del día.")
            t_min = min(dentro, key=lambda x: x[1])[0] if dentro else min(ts, fin - timedelta(seconds=1))
    completitud = _completitud([t for t, _ in del_dia], inicio, fin)
    return {"valor": v_min, "ts": t_min, "fuente": fuente, "sin_comprobar": sin_comprobar,
            "ok": v_min is not None and (completitud >= COMPLETITUD_MINIMA or con_grupo)}


# ---------------------------------------------------------------------------
# Precipitación (¿día con o sin precipitación?)
# ---------------------------------------------------------------------------
def lluvia_ema(lecturas, dia):
    """lecturas: [(ts, mm caídos en el intervalo que termina en ts)]."""
    inicio, fin = limites(dia)
    del_dia = [(t, v) for t, v in lecturas if inicio < t <= fin]
    if not del_dia:
        return None
    mm = round(sum(v for _, v in del_dia), 1)
    completitud = _completitud([t for t, _ in del_dia], inicio, fin)
    # Cuándo llovió y qué horas hay datos: para el Día 1, que se verifica
    # solo desde que se publicó el pronóstico (ver lluvia_despues).
    lluvias = [[(t - INTERVALO_EMA).isoformat(), t.isoformat(), v, "ema"] for t, v in del_dia if v and v > 0]
    horas = sorted({hora_local(t - timedelta(seconds=1)) for t, _ in del_dia})
    por_periodo = defaultdict(float)
    for t, v in del_dia:
        por_periodo[periodo_de(hora_local(t - timedelta(seconds=1)))] += v
    if mm >= UMBRAL_PP_MM:
        pp = True
    elif completitud >= COMPLETITUD_MINIMA:
        pp = False
    else:
        pp = None
    return {"pp": pp, "mm": mm, "completitud": completitud,
            "periodos": {k: round(v, 1) for k, v in por_periodo.items()}, "lluvias": lluvias, "horas": horas}


def lluvia_synop(cantidades, ww, reportes, dia):
    """Precipitación de una estación sinóptica.

    cantidades: [(ts, horas, mm)] de los grupos 6RRRtR / 7RRRR.
    ww: [(ts, código)] de tiempo presente.
    reportes: [ts] de todos los mensajes recibidos (para la completitud).

    Hubo precipitación si (a) algún reporte del día tiene ww de
    precipitación, o (b) alguna cantidad > 0 cuyo período cae al menos en un
    75 % dentro del día. Lo segundo evita que la lluvia de 24 h de las 9 hs
    (que es de 9 a 9) se le asigne entera a un solo día civil.
    No hubo si no hay nada de eso y el día está cubierto: por reportes en
    18 de las 24 horas, o por cantidades en 0 cuyos períodos tapan al menos
    18 horas del día (las estaciones que no reportan de noche igual informan
    la lluvia acumulada de 12 y 24 horas).
    La "traza" (inapreciable) se guarda como 0 mm: cuenta solo si el ww dice
    que hubo llovizna o lluvia, y solo si TRAZA_CUENTA. Si no, un ww de lluvia
    no alcanza cuando el pluviómetro midió 0 o traza en el período que lo
    incluye.
    """
    inicio, fin = limites(dia)
    completitud = _completitud(reportes, inicio, fin)
    if not completitud and not cantidades:
        return None
    evidencias, lluvias = [], []
    # Períodos en que el pluviómetro midió 0 o traza (para TRAZA_CUENTA = False).
    secos = [(t - timedelta(hours=horas), t) for t, horas, mm in cantidades if mm == 0]
    for t, codigo in ww:
        if not TRAZA_CUENTA and any(a < t <= b for a, b in secos):
            continue          # llovió, pero dejó solo traza: no cuenta
        if inicio < t <= fin and codigo in WW_PRECIPITACION:
            evidencias.append(f"ww {codigo} a las {hora_local(t):02d} hs")
            lluvias.append([(t - timedelta(hours=1)).isoformat(), t.isoformat(), None, "ww"])   # la última hora
    horas_secas = set()
    for t, horas, mm in cantidades:
        desde = t - timedelta(hours=horas)
        dentro = (min(t, fin) - max(desde, inicio)) / timedelta(hours=horas)
        if dentro >= SUPERPOSICION_LLUVIA and mm and mm > 0:
            evidencias.append(f"{mm:g} mm en {horas} h hasta las {hora_local(t):02d} hs")
            lluvias.append([desde.isoformat(), t.isoformat(), mm, "cantidad"])
        if mm == 0:
            # Si no llovió en todo el período, tampoco en la parte que cae en el día.
            h = max(desde, inicio)
            while h < min(t, fin):
                horas_secas.add(h)
                h += timedelta(hours=1)
    if evidencias:
        pp = True
    elif completitud >= COMPLETITUD_MINIMA or len(horas_secas) >= 24 * COMPLETITUD_MINIMA:
        pp = False
    else:
        pp = None
    cubiertas = {hora_local(t - timedelta(seconds=1)) for t in reportes if inicio < t <= fin} | {hora_local(h) for h in horas_secas}
    return {"pp": pp, "completitud": completitud, "evidencias": evidencias[:8], "lluvias": lluvias, "horas": sorted(cubiertas)}


def lluvia_antes(detalle, hasta):
    """¿Alguna de las lluvias del día fue (al menos en parte) ANTES de `hasta`?
    Para avisar en el Día 1 que la lluvia de la madrugada ya se conocía. Una
    lluvia que empezó después de publicar no cuenta."""
    if not detalle or "lluvias" not in detalle:
        return False
    for a, b, _, tipo in detalle["lluvias"]:
        a, b = datetime.fromisoformat(a), datetime.fromisoformat(b)
        if tipo == "cantidad":
            # Una cantidad abarca varias horas (6, 12, 24): no se sabe en qué
            # momento cayó; cuenta como "antes" si su período es mayormente antes.
            if b > a and (min(b, hasta) - a) / (b - a) >= 0.5:
                return True
        elif a < hasta:
            return True
    return False


def lluvia_despues(detalle, desde):
    """¿Llovió en el resto del día DESPUÉS de `desde`? Para el Día 1: el
    pronóstico se publica a la mañana y quien lo hizo ya sabía si había
    llovido de madrugada; si el pronóstico dice "sin lluvias" para el resto
    del día y no llovió más, es un acierto.
    detalle: el de la fila "pp" de verif_observado (con "lluvias" y "horas").
    Cada lluvia es un intervalo [desde, hasta, mm, tipo]: cuenta si cae
    mayormente después (una cantidad del SYNOP, en un 75 %, como para el día).
    -> True / False / None (no se sabe: filas viejas o pocos datos después)."""
    if not detalle or "lluvias" not in detalle:
        return None
    fin = limites(desde.astimezone(HORA_ARG).date())[1]
    mm, hubo = 0.0, False
    for a, b, cant, tipo in detalle["lluvias"]:
        a, b = datetime.fromisoformat(a), datetime.fromisoformat(b)
        if b <= desde or b <= a:
            continue
        if (b - max(a, desde)) / (b - a) >= (SUPERPOSICION_LLUVIA if tipo == "cantidad" else 0.5):
            if tipo == "ema":
                mm += cant or 0
            else:
                hubo = True
    if hubo or mm >= UMBRAL_PP_MM:
        return True
    restantes = set(range(hora_local(desde), 24)) if desde < fin else set()
    if not restantes:
        return None
    return False if len(restantes & set(detalle.get("horas") or [])) >= COMPLETITUD_MINIMA * len(restantes) else None


# ---------------------------------------------------------------------------
# Viento
# ---------------------------------------------------------------------------
def viento(lecturas, dia):
    """lecturas: [(ts, m/s, grados)]. Se lleva a valores horarios (media de la
    hora; la dirección con promedio circular) para que una EMA que mide cada
    5 minutos se compare igual que el SYNOP, que da un valor por hora."""
    inicio, fin = limites(dia)
    por_hora = defaultdict(list)
    for t, vel, dire in lecturas:
        if inicio <= t < fin and vel is not None:
            por_hora[t.astimezone(HORA_ARG).replace(minute=0, second=0, microsecond=0)].append((vel, dire))
    if not por_hora:
        return None
    horarios = []
    for h, vals in sorted(por_hora.items()):
        vel = sum(v for v, _ in vals) / len(vals)
        con_dir = [(v, d) for v, d in vals if d is not None and v >= CALMA_MS and d != 0]
        dire = None
        if con_dir and vel >= CALMA_MS:
            s = sum(math.sin(math.radians(d)) for _, d in con_dir)
            c = sum(math.cos(math.radians(d)) for _, d in con_dir)
            dire = (math.degrees(math.atan2(s, c)) + 360) % 360
        horarios.append((h, vel, dire))

    conteo = Counter(sector(d) for _, _, d in horarios if d is not None)
    calmas = sum(1 for _, _, d in horarios if d is None)
    vmax_h, vmax, _ = max(horarios, key=lambda x: x[1])
    predominante = None
    if conteo:
        # Desempate: el sector con más viento acumulado.
        fuerza = Counter()
        for _, v, d in horarios:
            if d is not None:
                fuerza[sector(d)] += v
        predominante = max(conteo, key=lambda s: (conteo[s], fuerza[s]))
    kmh = round(vmax * 3.6, 1)
    por_periodo = {}
    for nombre, a, b in PERIODOS:
        hs = [(v, d) for h, v, d in horarios if a <= h.hour < b]
        if hs:
            c = Counter(sector(d) for _, d in hs if d is not None)
            por_periodo[nombre] = {"max_kmh": round(max(v for v, _ in hs) * 3.6, 1),
                                   "sector": c.most_common(1)[0][0] if c else None}
    return {
        "predominante": predominante, "sectores": dict(conteo), "calmas": calmas,
        "max_kmh": kmh, "max_hora": vmax_h.hour, "intensidad": categoria_viento(kmh),
        "media_kmh": round(sum(v for _, v, _ in horarios) / len(horarios) * 3.6, 1),
        "completitud": round(len(horarios) / 24, 2), "periodos": por_periodo,
    }


# ---------------------------------------------------------------------------
# Cálculo para todas las ciudades y guardado
# ---------------------------------------------------------------------------
VARIABLES = ("temp", "tmax", "tmin", "precip", "precip_1h", "precip_3h", "precip_6h",
             "precip_12h", "precip_24h", "ww", "viento_vel", "viento_dir",
             "pnm", "pres_est", "nubosidad", "visibilidad")


def _leer(conn, estaciones, inicio, fin):
    datos = defaultdict(lambda: defaultdict(list))
    with conn.cursor() as cur:
        cur.execute("SELECT id, tipo FROM estacion WHERE id = ANY(%s)", (list(estaciones),))
        tipos = dict(cur.fetchall())
        cur.execute("""SELECT estacion_id, variable, ts, valor FROM observacion
                       WHERE estacion_id = ANY(%s) AND variable = ANY(%s)
                         AND ts >= %s AND ts <= %s AND qc <> 4
                       ORDER BY ts""", (list(estaciones), list(VARIABLES), inicio, fin))
        for est, var, ts, valor in cur:
            datos[est][var].append((ts, valor))
    return tipos, datos


def _armar(tipo, d):
    """Datos crudos de una estación -> argumentos para las funciones de arriba."""
    vel = dict(d["viento_vel"])
    dire = dict(d["viento_dir"])
    reportes = sorted({t for var in VARIABLES for t, _ in d[var]})
    cantidades = [(t, int(var.split("_")[1][:-1]), v)
                  for var in ("precip_1h", "precip_3h", "precip_6h", "precip_12h", "precip_24h")
                  for t, v in d[var]]
    return {
        "sinoptica": tipo == "sinoptica",
        "temp": d["temp"],
        "extremos": [(t, "tmax", v) for t, v in d["tmax"]] + [(t, "tmin", v) for t, v in d["tmin"]],
        "precip": d["precip"], "cantidades": cantidades,
        "ww": [(t, int(v)) for t, v in d["ww"]], "reportes": reportes,
        "viento": [(t, v, dire.get(t)) for t, v in sorted(vel.items())],
        # Para las etiquetas. La presión a nivel de la estación o del mar da
        # igual para ver subidas y bajadas: se usa la que tenga más datos.
        "presion": max(d["pres_est"], d["pnm"], key=len),
        "nubes": d["nubosidad"], "vis": d["visibilidad"],
    }


def observar_dia(est, dia):
    """Todo lo observado en una estación en un día (o None por elemento)."""
    temp = temperaturas(est["temp"], est["extremos"] if est["sinoptica"] else [], dia)
    if est["sinoptica"]:
        pp = lluvia_synop(est["cantidades"], est["ww"], est["reportes"], dia)
    else:
        pp = lluvia_ema(est["precip"], dia)
    return {"temp": temp, "pp": pp, "viento": viento(est["viento"], dia)}


def filas_ciudad(ciudad, defs, estaciones, dia):
    """Elige, para cada elemento, la primera estación de la lista con el día
    completo. Devuelve filas para verif_observado."""
    filas = []
    cache = {}

    def obs(est_id):
        if est_id not in cache:
            cache[est_id] = observar_dia(estaciones[est_id], dia) if est_id in estaciones else {}
        return cache[est_id]

    for ambito in ("urbana", "suburbana"):
        for est_id in defs.get(ambito) or []:
            t = obs(est_id).get("temp")
            if t and (t["tmax_ok"] or t["tmin_ok"]):
                detalle = {k: t[k] for k in ("completitud", "fuente", "periodos", "tmax_hora", "tmin_hora",
                                             "tmin_dia_anterior", "tmin_civil", "tmin_2121", "tmin_ventana", "tmin_ts",
                                             "tmin_sin_comprobar")}
                if t["tmax_ok"]:
                    filas.append((ciudad, dia, f"tmax_{ambito}", t["tmax"], None, est_id, detalle))
                if t["tmin_ok"]:
                    filas.append((ciudad, dia, f"tmin_{ambito}", t["tmin"], t["tmin_periodo"], est_id, detalle))
                break
    for est_id in defs.get("lluvia") or defs.get("urbana") or []:
        p = obs(est_id).get("pp")
        if p and p["pp"] is not None:
            filas.append((ciudad, dia, "pp", 1.0 if p["pp"] else 0.0, "SI" if p["pp"] else "NO", est_id, p))
            break
    for est_id in defs.get("viento") or defs.get("urbana") or []:
        v = obs(est_id).get("viento")
        if v and v["completitud"] >= COMPLETITUD_VIENTO:
            filas.append((ciudad, dia, "viento_dir", None, v["predominante"], est_id, v))
            filas.append((ciudad, dia, "viento_int", v["max_kmh"], v["intensidad"], est_id, v))
            break

    # Etiquetas de situación: de la primera estación SINÓPTICA de la ciudad
    # (tiene viento, presión, nubes y tiempo presente cada hora).
    ids = [e for clave in ("suburbana", "viento", "lluvia", "urbana") for e in defs.get(clave) or []]
    sinop = next((e for e in ids if e in estaciones and estaciones[e]["sinoptica"]), None)
    if sinop:
        o, est = obs(sinop), estaciones[sinop]
        inicio, fin = limites(dia)
        if any(inicio <= t < fin for t in est["reportes"]):
            r = et.etiquetar(est, dia, temp=o.get("temp"), viento=o.get("viento"),
                             mm_24h=et.mm_24h_synop(est["cantidades"], dia))
            filas.append((ciudad, dia, "etiquetas", len(r["etiquetas"]), ",".join(r["etiquetas"]), sinop, r))
            c = cielo(est.get("nubes") or [], dia)
            if c:
                filas.append((ciudad, dia, "cielo", c["octas"], c["categoria"], sinop, c))
    return filas


# Cielo: nubosidad total (octas, del SYNOP) promediada en cada período del
# día, llevada a las palabras del formulario. 0 = despejado; 1-2 ligeramente;
# 3-4 algo; 5-6 parcialmente nublado; 7-8 cubierto (el promedio se redondea).
CIELO_OCTAS = (("despejado", 0.5), ("ligeramente nublado", 2.5), ("algo nublado", 4.5),
               ("parcialmente nublado", 6.5), ("cubierto", 8))
CIELO_MIN_REPORTES = 2           # por período (los SYNOP son cada 1 a 3 h)


def categoria_cielo(octas):
    return next(c for c, tope in CIELO_OCTAS if octas <= tope)


def cielo(nubes, dia):
    """[(ts, octas)] -> {"octas", "categoria" (del día), "periodos": {madrugada…noche},
    "mitades": {"mañana": 0-12 h, "tarde": 12-24 h}} o None si no hay datos."""
    inicio = limites(dia)[0]
    vals = [(t, n) for t, n in nubes if n is not None and 0 <= n <= 8 and inicio <= t < inicio + timedelta(days=1)]
    if not vals:
        return None

    def tramo(a, b):
        v = [n for t, n in vals if a <= (t - inicio) / timedelta(hours=1) < b]
        if len(v) < CIELO_MIN_REPORTES:
            return None
        m = round(sum(v) / len(v), 1)
        return {"octas": m, "categoria": categoria_cielo(m), "n": len(v)}

    dia_ = tramo(0, 24)
    if not dia_:
        return None
    return {**dia_, "periodos": {nombre: tramo(a, b) for nombre, a, b in PERIODOS},
            "mitades": {"mañana": tramo(0, 12), "tarde": tramo(12, 24)}}


# Se procesa de a tramos: leer años de datos de una vez tarda demasiado (cada
# día recorre la lista entera) y deja la conexión abierta sin actividad más
# de lo que la base permite (idle_in_transaction_session_timeout).
DIAS_POR_TRAMO = 31


def calcular(conn, cfg, desde, hasta):
    """Recalcula verif_observado para los días civiles [desde, hasta].
    Solo días ya terminados. Devuelve cuántas filas se guardaron."""
    from . import ajustes
    ajustes.aplicar(ajustes.leer(conn))          # los parámetros que cambió un administrador
    conn.commit()
    ayer = (datetime.now(HORA_ARG) - timedelta(days=1)).date()
    hasta = min(hasta, ayer)
    total = 0
    tramo = desde
    while tramo <= hasta:
        fin_tramo = min(tramo + timedelta(days=DIAS_POR_TRAMO - 1), hasta)
        total += _calcular_tramo(conn, cfg, tramo, fin_tramo)
        tramo = fin_tramo + timedelta(days=1)
    log.info("verificación: %d valores observados entre %s y %s", total, desde, hasta)
    return total


def _calcular_tramo(conn, cfg, desde, hasta):
    ciudades = cfg["ciudades"]
    ids = {e for defs in ciudades.values() for lista in defs.values() for e in lista or []}
    inicio = limites(desde)[0] - timedelta(hours=HORAS_EXTREMO)
    fin = limites(hasta)[1] + timedelta(hours=HORAS_EXTREMO)
    tipos, crudos = _leer(conn, ids, inicio, fin)
    conn.commit()   # cierra la transacción de lectura mientras se calcula
    estaciones = {e: _armar(tipos.get(e), crudos[e]) for e in ids if e in crudos}

    filas = []
    dia = desde
    while dia <= hasta:
        for ciudad, defs in ciudades.items():
            filas += filas_ciudad(ciudad, defs, estaciones, dia)
        dia += timedelta(days=1)

    with conn.cursor() as cur:
        # Reemplazo completo del tramo: si una estación dejó de cumplir (ej.
        # se corrigió un dato), no queda una fila vieja.
        cur.execute("DELETE FROM verif_observado WHERE ciudad = ANY(%s) AND fecha BETWEEN %s AND %s",
                    (list(ciudades), desde, hasta))
        cur.executemany(
            """INSERT INTO verif_observado (ciudad, fecha, elemento, valor, categoria, estacion_id, detalle)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            [(*f[:6], Jsonb(f[6])) for f in filas])
    conn.commit()
    log.info("verificación: %s a %s, %d valores", desde, hasta, len(filas))
    return len(filas)
