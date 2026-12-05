"""
CONSENSO DE LOS MODELOS: la síntesis que antes había que hacer a ojo mirando
curvas. Para cada ciudad y día (argentino) junta lo que ya guarda la ingesta y
calcula estadísticos, posiciones relativas y etiquetas sugeridas.

Fuentes (la corrida más nueva de cada una, de ARCHIVO_DIR/cartas):
    _gefs/<c>.json              plumas del GEFS (31 miembros; ventanas de 6 h -> día argentino)
    _ecmwf_plumas/<c>.json      plumas del ECMWF (50 miembros, ya por día; lluvia de 9 a 9 hs)
    _ecmwf/_puntos/<c>.json     probabilidades del ECMWF (ventanas de 9 a 9 hs)
    _pronostico/_puntos/gfs_<c>.json   el GFS determinista en cada ciudad (cada 6 h)
    _wrf/_diarias/<c>.json      máxima y mínima calibradas del WRF y su entorno de 20 km

Qué calcula (por ciudad y fecha):
    gefs / ecmwf   percentiles 10, 25, 50, 75 y 90 de la máxima, la mínima y la lluvia del
                   día, y la fracción de miembros con lluvia >= 1 mm
    prob           las probabilidades del ECMWF (lluvia > 1, 5, 10, 20, 25, 50 mm; ráfagas > 36, 54, 90 km/h)
    gfs / wrf      su valor, en qué percentil del ensamble cae y su desvío (z = (x - P50) / (IQR / 1,349))
    dispersion     el ancho P10-P90 de las temperaturas -> previsibilidad alta / media / baja
    acuerdo        GEFS contra ECMWF: diferencia de medianas y de probabilidad de lluvia
    bifurcacion    miembros partidos en dos grupos (un "hueco" grande en el medio) o lluvia sí / no dividida
    etiquetas      sugerencias para quien pronostica (señal robusta, determinista fuera del ensamble,
                   máximo local sin soporte, ensambles en desacuerdo, ...), cada una con su acción

Los umbrales están en UMBRALES (y cartas.yaml, sección consenso): son un punto de
partida razonable; se calibran con la verificación (etapa 2).
"""
import json
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

UMBRALES = {
    "dispersion_alta": 3.0,          # ancho P10-P90 (°C) hasta el que la previsibilidad es ALTA
    "dispersion_media": 6.0,         # ... MEDIA; más que esto, BAJA
    "acuerdo_temp": 1.5,             # diferencia de medianas GEFS-ECMWF (°C) para "coinciden"
    "desacuerdo_temp": 3.0,          # ... para "difieren"
    "acuerdo_lluvia": 20,            # diferencia de probabilidad de lluvia (puntos) para "coinciden"
    "desacuerdo_lluvia": 40,         # ... para "difieren"
    "robusta_lluvia": 70,            # % de los dos ensambles para "señal robusta de lluvia"
    "robusta_seco": 15,              # % de los dos para "señal robusta de tiempo seco"
    "margen_outlier": 0.5,           # °C de tolerancia fuera de P10-P90 para "fuera del ensamble"
    "margen_outlier_gfs": 1.5,       # ... para el GFS determinista: su máxima y mínima salen de 4 horarios
                                     # (cada 6 h), así que la máxima queda algo baja y la mínima algo alta
    "local_mm": 20.0,                # lluvia máxima del WRF en 20 km para "máximo local"
    "local_prob": 20,                # ... si el ECMWF da menos que esto de > 20 mm: "sin soporte"
    "rafagas_prob": 40,              # % de ráfagas > 54 km/h del ECMWF
    "rafagas_wrf": 60.0,             # km/h de viento máximo del WRF en 20 km
    "hueco_temp": 2.0,               # °C mínimos del hueco entre dos grupos de miembros
    "hueco_frac": 0.35,              # ... y fracción mínima del ancho P10-P90
    "grupo_min": 0.2,                # cada grupo con al menos esta fracción de los miembros
    "antiguedad_h": 48,              # una corrida más vieja que esto (horas desde su inicio) no se usa
}


def cuantil(xs, q):
    v = sorted(x for x in xs if x is not None)
    if not v:
        return None
    i = (len(v) - 1) * q
    a = int(math.floor(i))
    b = min(a + 1, len(v) - 1)
    return v[a] + (v[b] - v[a]) * (i - a)


def resumen(xs):
    """Percentiles de una lista de miembros (None si no hay datos)."""
    v = [x for x in xs if x is not None]
    if not v:
        return None
    r = {f"p{int(q * 100)}": round(cuantil(v, q), 1) for q in (0.1, 0.25, 0.5, 0.75, 0.9)}
    r["n"] = len(v)
    return r


def posicion(x, xs):
    """(percentil 0-100 de x entre los miembros, desvío robusto z) o (None, None)."""
    v = [y for y in xs if y is not None]
    if x is None or len(v) < 5:
        return None, None
    menores, iguales = sum(1 for y in v if y < x), sum(1 for y in v if y == x)
    pct = round(100 * (menores + 0.5 * iguales) / len(v))
    iqr = cuantil(v, 0.75) - cuantil(v, 0.25)
    z = round((x - cuantil(v, 0.5)) / (iqr / 1.349), 1) if iqr > 0 else None
    return pct, z


def bifurcado(xs, u=UMBRALES):
    """Si los miembros se parten en dos grupos con un hueco grande en el medio:
    -> (valor bajo del hueco, valor alto) o None."""
    v = sorted(x for x in xs if x is not None)
    n = len(v)
    if n < 10:
        return None
    ancho = cuantil(v, 0.9) - cuantil(v, 0.1)
    huecos = [(v[i + 1] - v[i], i) for i in range(n - 1)]
    g, i = max(huecos)
    izq, der = i + 1, n - (i + 1)
    if min(izq, der) >= u["grupo_min"] * n and g >= max(u["hueco_temp"], u["hueco_frac"] * ancho):
        return round(v[i], 1), round(v[i + 1], 1)
    return None


def num(x, dec=1):
    """Un número para leer: con coma decimal y sin ",0" de más (26,8 · 27 · 1,5)."""
    return f"{x:.{dec}f}".rstrip("0").rstrip(".").replace(".", ",") if dec else f"{x:.0f}"


def frac_lluvia(xs, umbral=1.0):
    v = [x for x in xs if x is not None]
    return round(100 * sum(1 for x in v if x >= umbral) / len(v)) if v else None


# ---------------------------------------------------------------------------
# Lectura de cada fuente -> {ciudad: {fecha: ...}}
# ---------------------------------------------------------------------------
def _mas_nuevo(carpeta, patron):
    fs = sorted(Path(carpeta).glob(patron), reverse=True)
    for f in fs:
        try:
            return f, json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return None, None


def gefs_diario(d):
    """De las ventanas de 6 h a lo diario: la máxima y la mínima por día argentino (el de la hora
    media de cada ventana), la lluvia por día de 9 a 9 hs (como el ECMWF y el pluviómetro); solo los
    días con sus 4 ventanas. -> {ciudad: {fecha: {"tmax": [...], "tmin": [...], "lluvia": [...]}}}"""
    temp, lluvia = {}, {}
    for p, fin in enumerate(d["fin_6h"]):
        medio = datetime.fromisoformat(fin) - timedelta(hours=3)
        temp.setdefault((medio - timedelta(hours=3)).date().isoformat(), []).append(p)
        lluvia.setdefault((medio - timedelta(hours=12)).date().isoformat(), []).append(p)
    temp = {f: ps for f, ps in temp.items() if len(ps) == 4}
    lluvia = {f: ps for f, ps in lluvia.items() if len(ps) == 4}
    salida = {}
    for ciudad, c in d["ciudades"].items():
        def por_miembro(k, ps, red):
            out = []
            for serie in c[k]:
                xs = [serie[p] for p in ps if serie[p] is not None]
                out.append(round(red(xs), 1) if len(xs) == len(ps) else None)
            return out
        dias = salida[ciudad] = {}
        for f in sorted(set(temp) | set(lluvia)):
            x = {}
            if f in temp:
                x["tmax"], x["tmin"] = por_miembro("tmax", temp[f], max), por_miembro("tmin", temp[f], min)
            if f in lluvia:
                x["lluvia"] = por_miembro("lluvia", lluvia[f], sum)
            dias[f] = x
    return salida


def ecmwf_diario(d):
    salida = {}
    for ciudad, c in d["ciudades"].items():
        salida[ciudad] = {f: {k: [m[i] for m in c[k]] for k in ("tmax", "tmin", "lluvia")}
                          for i, f in enumerate(d["fechas"])}
    return salida


def prob_diario(d):
    fechas = [(datetime.fromisoformat(v["desde"]) - timedelta(hours=3)).date().isoformat() for v in d["ventanas"]]
    return {ciudad: dict(zip(fechas, valores)) for ciudad, valores in d["ciudades"].items()}


def gfs_diario(d):
    """El GFS determinista: máxima y mínima de la temperatura de los 4 horarios del día argentino
    (03, 09, 15 y 21 hs) y la lluvia de 9 a 9 hs (4 ventanas de 6 h); solo los días completos."""
    inicio = datetime.fromisoformat(d["inicio"])
    temps, lluvias = {}, {}
    for plazo, ciudades in d["plazos"].items():
        valida = inicio + timedelta(hours=int(plazo))
        for ciudad, v in ciudades.items():
            t = (v.get("sup") or {}).get("t")
            if t is not None:
                temps.setdefault(ciudad, {}).setdefault((valida - timedelta(hours=3)).date().isoformat(), []).append(t)
            pp = v.get("pp6")
            if pp is not None and int(plazo) > 0:      # las 6 h anteriores: su hora media, de 9 a 9 hs
                lluvias.setdefault(ciudad, {}).setdefault((valida - timedelta(hours=15)).date().isoformat(), []).append(pp)
    salida = {}
    for ciudad in set(temps) | set(lluvias):
        dias = salida[ciudad] = {}
        for f, ts in (temps.get(ciudad) or {}).items():
            if len(ts) == 4:
                dias.setdefault(f, {}).update(tmax=max(ts), tmin=min(ts))
        for f, ps in (lluvias.get(ciudad) or {}).items():
            if len(ps) == 4:
                dias.setdefault(f, {})["lluvia"] = round(sum(ps), 1)
    return salida


def wrf_diario(d):
    salida = {}
    for ciudad, dias in (d.get("ciudades") or {}).items():
        for f, v in dias.items():
            salida.setdefault(ciudad, {})[f] = dict(v)
    for ciudad, dias in (d.get("vecindad") or {}).items():
        for f, v in dias.items():
            salida.setdefault(ciudad, {}).setdefault(f, {}).update(v)
    return salida


def leer_fuentes(raiz, ahora=None, antiguedad_h=UMBRALES["antiguedad_h"]):
    """La corrida más nueva de cada fuente, ya llevada a {ciudad: {fecha: ...}}, y sus claves.
    Una fuente cuya última corrida es más vieja que `antiguedad_h` horas no se usa (si el WRF o
    el GFS dejaron de bajarse, mejor no mostrarlos que comparar un pronóstico de hace días)."""
    ahora = ahora or datetime.now(timezone.utc)
    c = Path(raiz) / "cartas"
    fuentes, claves = {}, {}
    for nombre, carpeta, patron, conv in (
            ("gefs", c / "_gefs", "[0-9]" * 10 + ".json", gefs_diario),
            ("ecmwf", c / "_ecmwf_plumas", "[0-9]" * 10 + ".json", ecmwf_diario),
            ("prob", c / "_ecmwf" / "_puntos", "[0-9]" * 10 + ".json", prob_diario),
            ("gfs", c / "_pronostico" / "_puntos", "gfs_" + "[0-9]" * 10 + ".json", gfs_diario),
            ("wrf", c / "_wrf" / "_diarias", "[0-9]" * 10 + ".json", wrf_diario)):
        f, d = _mas_nuevo(carpeta, patron)
        if d is None:
            continue
        clave = f.stem.removeprefix("gfs_")
        try:
            if ahora - datetime.strptime(clave, "%Y%m%d%H").replace(tzinfo=timezone.utc) > timedelta(hours=antiguedad_h):
                continue
            fuentes[nombre] = conv(d)
            claves[nombre] = clave
        except (KeyError, TypeError, ValueError):
            continue
    return fuentes, claves


# ---------------------------------------------------------------------------
# La síntesis de un día en una ciudad
# ---------------------------------------------------------------------------
def sintesis(dia, u=UMBRALES):
    """dia: {"gefs": {tmax:[..], tmin, lluvia}, "ecmwf": {...}, "prob": {...}, "gfs": {...}, "wrf": {...}}
    (lo que haya). -> el resumen con etiquetas."""
    s = {}
    for ens in ("gefs", "ecmwf"):
        m = dia.get(ens)
        if m:
            s[ens] = {k: resumen(m[k]) for k in ("tmax", "tmin", "lluvia") if m.get(k)}
            if m.get("lluvia"):
                s[ens]["p_lluvia1"] = frac_lluvia(m["lluvia"])
    if dia.get("prob"):
        s["prob"] = dia["prob"]
    # El determinista y el WRF dentro del ensamble (el GEFS; si no está, el ECMWF).
    base = dia.get("gefs") or dia.get("ecmwf")
    for det in ("gfs", "wrf"):
        x = dia.get(det)
        if not x:
            continue
        s[det] = {k: x.get(k) for k in ("tmax", "tmin", "lluvia", "lluvia_max", "viento", "viento_max") if k in x}
        if base:
            for k in ("tmax", "tmin"):
                pct, z = posicion(x.get(k), base.get(k) or [])
                s[det][f"pct_{k}"], s[det][f"z_{k}"] = pct, z
    # Dispersión (previsibilidad): el ancho P10-P90 de la máxima y la mínima (promedio de los dos ensambles).
    anchos = [r[k]["p90"] - r[k]["p10"] for e in ("gefs", "ecmwf") if (r := s.get(e)) for k in ("tmax", "tmin") if r.get(k)]
    if anchos:
        w = round(max(anchos), 1)
        s["dispersion"] = {"ancho": w, "nivel": "alta" if w <= u["dispersion_alta"] else "media" if w <= u["dispersion_media"] else "baja"}
    # Acuerdo GEFS-ECMWF.
    g, e = s.get("gefs"), s.get("ecmwf")
    if g and e:
        dt = max([abs(g[k]["p50"] - e[k]["p50"]) for k in ("tmax", "tmin") if g.get(k) and e.get(k)] or [0])
        pe = (s.get("prob") or {}).get("lluvia1", e.get("p_lluvia1"))
        dl = abs((g.get("p_lluvia1") or 0) - (pe or 0)) if g.get("p_lluvia1") is not None and pe is not None else 0
        nivel = ("difieren" if dt > u["desacuerdo_temp"] or dl > u["desacuerdo_lluvia"]
                 else "coinciden" if dt <= u["acuerdo_temp"] and dl <= u["acuerdo_lluvia"] else "en parte")
        s["acuerdo"] = {"temp_dif": round(dt, 1), "lluvia_dif": dl, "nivel": nivel}
    # Bifurcación.
    bif = []
    for ens in ("gefs", "ecmwf"):
        m = dia.get(ens)
        if not m:
            continue
        for k, nombre in (("tmax", "máxima"), ("tmin", "mínima")):
            b = bifurcado(m.get(k) or [], u)
            if b:
                bif.append({"ensamble": ens, "variable": k, "texto": f"{ens.upper()}: la {nombre} se parte en dos grupos (≤ {num(b[0])}° y ≥ {num(b[1])}°)"})
        p = frac_lluvia(m.get("lluvia") or [])
        llueven = [x for x in m.get("lluvia") or [] if x is not None and x >= 1]
        if p is not None and 35 <= p <= 65 and llueven and cuantil(llueven, 0.5) >= 5:
            bif.append({"ensamble": ens, "variable": "lluvia", "texto": f"{ens.upper()}: lluvia sí o no, dividido ({p} % de los miembros, y los que llueven dan {cuantil(llueven, 0.5):.0f} mm)"})
    if bif:
        s["bifurcacion"] = bif
    s["etiquetas"] = etiquetas(s, u)
    return s


def etiquetas(s, u=UMBRALES):
    """Las sugerencias para quien pronostica: [{id, tipo, texto, accion}]."""
    et = []
    pg = (s.get("gefs") or {}).get("p_lluvia1")
    pe = (s.get("prob") or {}).get("lluvia1", (s.get("ecmwf") or {}).get("p_lluvia1"))
    if pg is not None and pe is not None:
        if pg >= u["robusta_lluvia"] and pe >= u["robusta_lluvia"]:
            et.append({"id": "robusta_lluvia", "tipo": "bien", "texto": f"Señal robusta de lluvia (GEFS {pg} %, ECMWF {pe} %)",
                       "accion": "Afinar el horario y la intensidad con el WRF 4 km"})
        elif pg <= u["robusta_seco"] and pe <= u["robusta_seco"]:
            et.append({"id": "robusta_seco", "tipo": "bien", "texto": f"Señal robusta de tiempo seco (GEFS {pg} %, ECMWF {pe} %)",
                       "accion": "Poca chance de lluvia: el foco está en la temperatura y el viento"})
    g = s.get("gefs") or s.get("ecmwf")
    for det, nombre in (("gfs", "El GFS determinista"), ("wrf", "El WRF")):
        x = s.get(det)
        if not (x and g):
            continue
        fuera, margen = [], u["margen_outlier_gfs" if det == "gfs" else "margen_outlier"]
        for k, txt in (("tmax", "máx"), ("tmin", "mín")):
            v, r = x.get(k), g.get(k)
            if v is not None and r and (v < r["p10"] - margen or v > r["p90"] + margen):
                fuera.append(f"{txt} {num(v)}° (ensamble {num(r['p10'])}–{num(r['p90'])}°)")
        if fuera:
            et.append({"id": f"{det}_outlier", "tipo": "ojo", "texto": f"{nombre} queda fuera del ensamble: {', '.join(fuera)}",
                       "accion": f"No basar el pronóstico solo en {'el GFS determinista' if det == 'gfs' else 'el WRF'}"})
    w = s.get("wrf") or {}
    p20 = (s.get("prob") or {}).get("lluvia20")
    if w.get("lluvia_max") is not None and w["lluvia_max"] >= u["local_mm"] and p20 is not None and p20 < u["local_prob"]:
        et.append({"id": "local_sin_soporte", "tipo": "ojo",
                   "texto": f"El WRF da hasta {num(w['lluvia_max'], 0)} mm cerca, pero el ECMWF solo {p20} % de más de 20 mm",
                   "accion": "Mencionar la posibilidad aislada; evitar la certeza"})
    if (s.get("acuerdo") or {}).get("nivel") == "difieren":
        a = s["acuerdo"]
        et.append({"id": "desacuerdo", "tipo": "ojo", "texto": f"GEFS y ECMWF difieren ({num(a['temp_dif'])}° en la mediana, {a['lluvia_dif']} puntos en la lluvia)",
                   "accion": "Discutir los dos escenarios; comunicar con más incertidumbre"})
    if (s.get("dispersion") or {}).get("nivel") == "baja":
        et.append({"id": "baja_previsibilidad", "tipo": "ojo", "texto": f"Alta dispersión de la temperatura (P10–P90 de {num(s['dispersion']['ancho'])}°)",
                   "accion": "Comunicar un rango amplio en vez de un valor"})
    if s.get("bifurcacion"):
        et.append({"id": "bifurcacion", "tipo": "ojo", "texto": "Posible escenario bifurcado: " + "; ".join(b["texto"] for b in s["bifurcacion"]),
                   "accion": "Pensar en dos escenarios y en qué los separa (¿llega el frente o no?)"})
    r54 = (s.get("prob") or {}).get("rafagas54")
    if (r54 is not None and r54 >= u["rafagas_prob"]) or (w.get("viento_max") or 0) >= u["rafagas_wrf"]:
        et.append({"id": "rafagas", "tipo": "aviso",
                   "texto": "Ráfagas: " + ", ".join(t for t in [f"ECMWF {r54} % de más de 54 km/h" if r54 is not None else "",
                                                                 f"WRF hasta {num(w['viento_max'], 0)} km/h cerca" if w.get("viento_max") else ""] if t),
                   "accion": "Considerar mencionar ráfagas fuertes"})
    return et


def consenso(raiz, umbrales=None, hoy=None, dias=7):
    """La síntesis de todas las ciudades para los próximos `dias` días."""
    u = {**UMBRALES, **(umbrales or {})}
    ahora = datetime.now(timezone.utc)
    if hoy is not None:
        ahora = datetime(hoy.year, hoy.month, hoy.day, 15, tzinfo=timezone.utc)
    fuentes, claves = leer_fuentes(raiz, ahora, u["antiguedad_h"])
    hoy = (ahora - timedelta(hours=3)).date()
    fechas = [(hoy + timedelta(days=k)).isoformat() for k in range(dias)]
    ciudades = sorted({c for f in fuentes.values() for c in f}, key=lambda c: (c != "La Plata", c))
    salida = {}
    for ciudad in ciudades:
        por_fecha = {}
        for f in fechas:
            dia = {n: fuentes[n][ciudad][f] for n in fuentes if ciudad in fuentes[n] and f in fuentes[n][ciudad]}
            if dia:
                por_fecha[f] = sintesis(dia, u)
        if por_fecha:
            salida[ciudad] = por_fecha
    return {"fechas": fechas, "fuentes": claves, "umbrales": u, "ciudades": salida}
