"""
Qué significa cada cosa de la carta de ploteo, en castellano (para aprender).

- detalle(m): el modelo de estación decodificado, renglón por renglón, para el
  cartel que aparece al tocar una estación.
- grupos(mensaje): el SYNOP grupo por grupo, con lo que dice cada uno.
- leyenda(): todas las tablas (tiempo presente, nubes, tendencia...) con el
  carácter de la fuente de símbolos de MetPy, para la sección "Símbolos".
- ejemplo_png(): un modelo de estación grande con cada dato señalado, y las
  barbas de viento de ejemplo.

Las tablas son las del Manual de Claves de la OMM (OMM-N.º 306): 4677 (ww),
4561 (W), 0513/0515/0509 (CL/CM/CH), 0200 (a), 1600 (h), 4377 (VV), 2700 (N).
La fuente de símbolos viene con MetPy (wx_symbols.ttf, del grupo OGC
Meteorology & Oceanography: WorldWeatherSymbols).
"""
import io
import math
from functools import cache

# ---------------------------------------------------------------------------
# Tablas de la OMM
# ---------------------------------------------------------------------------
WW = {
    0: "Sin desarrollo de nubes observado", 1: "Nubes disolviéndose o menos desarrolladas",
    2: "Estado del cielo sin cambios", 3: "Nubes formándose o desarrollándose",
    4: "Visibilidad reducida por humo", 5: "Calima (bruma seca)",
    6: "Polvo en suspensión (no levantado por el viento en la estación)",
    7: "Polvo o arena levantados por el viento en la estación", 8: "Remolinos de polvo o arena",
    9: "Tempestad de polvo o arena a la vista o en la hora anterior",
    10: "Neblina", 11: "Niebla baja en bancos", 12: "Niebla baja más o menos continua",
    13: "Relámpagos visibles, sin trueno", 14: "Precipitación a la vista que no llega al suelo (virga)",
    15: "Precipitación a la vista, lejana (a más de 5 km)",
    16: "Precipitación a la vista, cercana, pero no en la estación",
    17: "Tormenta (se oye tronar) sin precipitación en la estación", 18: "Turbonada", 19: "Tromba o tornado",
    20: "Llovizna en la hora anterior (no ahora)", 21: "Lluvia en la hora anterior (no ahora)",
    22: "Nieve en la hora anterior (no ahora)", 23: "Lluvia y nieve en la hora anterior (no ahora)",
    24: "Llovizna o lluvia engelante en la hora anterior", 25: "Chaparrones de lluvia en la hora anterior",
    26: "Chaparrones de nieve en la hora anterior", 27: "Chaparrones de granizo en la hora anterior",
    28: "Niebla en la hora anterior (no ahora)", 29: "Tormenta en la hora anterior (no ahora)",
    30: "Tempestad de polvo o arena leve o moderada, disminuyendo",
    31: "Tempestad de polvo o arena leve o moderada, sin cambios",
    32: "Tempestad de polvo o arena leve o moderada, comenzó o aumentó",
    33: "Tempestad de polvo o arena fuerte, disminuyendo", 34: "Tempestad de polvo o arena fuerte, sin cambios",
    35: "Tempestad de polvo o arena fuerte, comenzó o aumentó",
    36: "Ventisca baja de nieve, leve o moderada", 37: "Ventisca baja de nieve, fuerte",
    38: "Ventisca alta de nieve, leve o moderada", 39: "Ventisca alta de nieve, fuerte",
    40: "Niebla a distancia (no en la estación)", 41: "Niebla en bancos",
    42: "Niebla, cielo visible, se debilitó en la hora anterior",
    43: "Niebla, cielo invisible, se debilitó en la hora anterior",
    44: "Niebla, cielo visible, sin cambios", 45: "Niebla, cielo invisible, sin cambios",
    46: "Niebla, cielo visible, comenzó o se espesó", 47: "Niebla, cielo invisible, comenzó o se espesó",
    48: "Niebla que deposita escarcha, cielo visible", 49: "Niebla que deposita escarcha, cielo invisible",
    50: "Llovizna intermitente débil", 51: "Llovizna continua débil",
    52: "Llovizna intermitente moderada", 53: "Llovizna continua moderada",
    54: "Llovizna intermitente fuerte", 55: "Llovizna continua fuerte",
    56: "Llovizna engelante débil", 57: "Llovizna engelante moderada o fuerte",
    58: "Llovizna y lluvia, débil", 59: "Llovizna y lluvia, moderada o fuerte",
    60: "Lluvia intermitente débil", 61: "Lluvia continua débil",
    62: "Lluvia intermitente moderada", 63: "Lluvia continua moderada",
    64: "Lluvia intermitente fuerte", 65: "Lluvia continua fuerte",
    66: "Lluvia engelante débil", 67: "Lluvia engelante moderada o fuerte",
    68: "Lluvia (o llovizna) y nieve, débil", 69: "Lluvia (o llovizna) y nieve, moderada o fuerte",
    70: "Nieve intermitente débil", 71: "Nieve continua débil", 72: "Nieve intermitente moderada",
    73: "Nieve continua moderada", 74: "Nieve intermitente fuerte", 75: "Nieve continua fuerte",
    76: "Prismas de hielo (polvo de diamante)", 77: "Cinarra (nieve granulada)",
    78: "Cristales de nieve aislados, en forma de estrella", 79: "Hielo granulado",
    80: "Chaparrón de lluvia débil", 81: "Chaparrón de lluvia moderado o fuerte",
    82: "Chaparrón de lluvia violento", 83: "Chaparrón de lluvia y nieve, débil",
    84: "Chaparrón de lluvia y nieve, moderado o fuerte", 85: "Chaparrón de nieve débil",
    86: "Chaparrón de nieve moderado o fuerte", 87: "Chaparrón de granizo menudo o nieve granulada, débil",
    88: "Chaparrón de granizo menudo o nieve granulada, moderado o fuerte",
    89: "Chaparrón de granizo sin trueno, débil", 90: "Chaparrón de granizo sin trueno, moderado o fuerte",
    91: "Lluvia débil ahora; tormenta en la hora anterior",
    92: "Lluvia moderada o fuerte ahora; tormenta en la hora anterior",
    93: "Nieve o granizo débil ahora; tormenta en la hora anterior",
    94: "Nieve o granizo moderado o fuerte ahora; tormenta en la hora anterior",
    95: "Tormenta débil o moderada, con lluvia o nieve", 96: "Tormenta débil o moderada, con granizo",
    97: "Tormenta fuerte, con lluvia o nieve", 98: "Tormenta con tempestad de polvo o arena",
    99: "Tormenta fuerte, con granizo",
}
W_PASADO = {
    0: "Nubes cubriendo la mitad del cielo o menos", 1: "Nubes cubriendo más o menos de la mitad (variable)",
    2: "Nubes cubriendo más de la mitad del cielo", 3: "Tempestad de polvo/arena o ventisca",
    4: "Niebla o neblina espesa", 5: "Llovizna", 6: "Lluvia", 7: "Nieve, o lluvia y nieve",
    8: "Chaparrones", 9: "Tormenta",
}
CL = {
    0: "Sin nubes bajas", 1: "Cúmulos humilis o fractus (de buen tiempo)",
    2: "Cúmulos mediocris o congestus (de desarrollo vertical)", 3: "Cumulonimbos calvus (sin yunque fibroso)",
    4: "Estratocúmulos formados al extenderse cúmulos", 5: "Estratocúmulos (no de cúmulos)",
    6: "Estratos nebulosus o fractus (no de mal tiempo)", 7: "Estratos o cúmulos fractus de mal tiempo (bajo As o Ns)",
    8: "Cúmulos y estratocúmulos a distintos niveles", 9: "Cumulonimbos capillatus (con yunque)",
}
CM = {
    0: "Sin nubes medias", 1: "Altoestratos translucidus", 2: "Altoestratos opacus o nimboestratos",
    3: "Altocúmulos translucidus, en un nivel", 4: "Altocúmulos translucidus en bancos que cambian",
    5: "Altocúmulos en bandas que invaden el cielo", 6: "Altocúmulos formados al extenderse cúmulos o Cb",
    7: "Altocúmulos en dos capas, u opacus, o con As o Ns", 8: "Altocúmulos castellanus o floccus (inestabilidad en altura)",
    9: "Altocúmulos de cielo caótico",
}
CH = {
    0: "Sin nubes altas", 1: "Cirros fibratus o uncinus (en filamentos)", 2: "Cirros densos (spissatus), castellanus o floccus",
    3: "Cirros densos que vienen del yunque de un Cb", 4: "Cirros uncinus o fibratus que invaden el cielo",
    5: "Cirros y cirroestratos en bandas que invaden (bajo 45°)", 6: "Cirros y cirroestratos que invaden (sobre 45°)",
    7: "Cirroestratos que cubren todo el cielo", 8: "Cirroestratos que no cubren todo el cielo ni invaden",
    9: "Cirrocúmulos",
}
TENDENCIA = {
    0: "Subió, luego bajó: igual o más alta que hace 3 h", 1: "Subió, luego se mantuvo (o sube más lento)",
    2: "Subió (constante o irregular)", 3: "Bajó o se mantuvo, luego subió (o sube más rápido)",
    4: "Estacionaria", 5: "Bajó, luego subió: igual o más baja que hace 3 h",
    6: "Bajó, luego se mantuvo (o baja más lento)", 7: "Bajó (constante o irregular)",
    8: "Se mantuvo o subió, luego bajó (o baja más rápido)",
}
NUBOSIDAD = {0: "Despejado (0/8)", 1: "1/8", 2: "2/8", 3: "3/8", 4: "4/8 (la mitad)", 5: "5/8", 6: "6/8",
             7: "7/8", 8: "Cubierto (8/8)", 9: "Cielo invisible (niebla u otro fenómeno)"}
ALTURA_NUBES = {0: "0 a 50 m", 1: "50 a 100 m", 2: "100 a 200 m", 3: "200 a 300 m", 4: "300 a 600 m",
                5: "600 a 1000 m", 6: "1000 a 1500 m", 7: "1500 a 2000 m", 8: "2000 a 2500 m",
                9: "2500 m o más, o sin nubes"}
IX = {"1": "con personal; informa el tiempo (grupo 7)", "2": "con personal; sin tiempo significativo (sin grupo 7)",
      "3": "con personal; tiempo no observado", "4": "automática; informa el tiempo (grupo 7)",
      "5": "automática; sin tiempo significativo", "6": "automática; tiempo no observado",
      "7": "automática; informa el tiempo (grupo 7, clave automática)"}
IW = {"0": "m/s, estimado", "1": "m/s, con anemómetro", "3": "nudos, estimado", "4": "nudos, con anemómetro"}
BLOQUES = {"87": "Argentina", "86": "Uruguay y Paraguay", "85": "Chile y Bolivia", "83": "Brasil",
           "82": "Brasil (norte)", "84": "Perú", "88": "Antártida y Malvinas", "89": "Antártida"}
PUNTOS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSO", "SO", "OSO", "O", "ONO", "NO", "NNO"]


def visibilidad(vv):
    """Código VV (tabla 4377) -> texto."""
    if vv is None:
        return None
    if vv <= 50:
        return f"{vv / 10:g} km".replace(".", ",") if vv else "menos de 100 m"
    if 56 <= vv <= 80:
        return f"{vv - 50} km"
    if 81 <= vv <= 88:
        return f"{(vv - 80) * 5 + 30} km"
    if vv == 89:
        return "más de 70 km"
    return {90: "menos de 50 m", 91: "50 m", 92: "200 m", 93: "500 m", 94: "1 km", 95: "2 km",
            96: "4 km", 97: "10 km", 98: "20 km", 99: "50 km o más"}.get(vv)


def rumbo(dd):
    return PUNTOS[round(dd / 22.5) % 16]


def humedad(t, td):
    """Humedad relativa (%) con la fórmula de Magnus."""
    if t is None or td is None:
        return None
    e = lambda x: math.exp(17.625 * x / (243.04 + x))
    return round(100 * e(td) / e(t))


def _fmt(v, dec=1):
    return f"{v:.{dec}f}".replace(".", ",")


# ---------------------------------------------------------------------------
# El cartel de una estación
# ---------------------------------------------------------------------------
def _sim(tabla, codigo):
    try:
        return _tablas_metpy()[tabla](codigo) or ""
    except Exception:
        return ""


def detalle(m):
    """Modelo decodificado -> [{"dato", "valor", "sim"}] en el orden en que se lee la carta."""
    filas = []

    def fila(dato, valor, sim=""):
        if valor is not None:
            filas.append({"dato": dato, "valor": valor, "sim": sim})

    if m.get("T") is not None:
        fila("Temperatura", f"{_fmt(m['T'])} °C")
    if m.get("Td") is not None:
        hr = humedad(m.get("T"), m["Td"])
        fila("Punto de rocío", f"{_fmt(m['Td'])} °C" + (f" (humedad {hr} %)" if hr is not None else ""))
    if m.get("pnm") is not None:
        ppp = int(round(m["pnm"] * 10)) % 1000
        fila("Presión al nivel del mar", f"{_fmt(m['pnm'])} hPa → en la carta: {ppp:03d}")
    if m.get("tend_a") is not None:
        signo = "+" if m.get("tend", 0) > 0 else "−" if m.get("tend", 0) < 0 else "±"
        fila("Tendencia en 3 h", f"{signo}{_fmt(abs(m.get('tend', 0)))} hPa · {TENDENCIA[m['tend_a']]}",
             _sim("tendencia", m["tend_a"]))
    if m.get("viento"):
        dd, kt = m["viento"]
        if kt == 0:
            fila("Viento", "Calma", "")
        else:
            fila("Viento", f"del {rumbo(dd)} ({dd:.0f}°), {kt:.0f} kt = {kt * 1.852:.0f} km/h")
    if m.get("N") is not None:
        fila("Nubosidad total", NUBOSIDAD.get(m["N"], "sin dato"), _sim("nubosidad", m["N"]))
    if m.get("ww") is not None:
        fila("Tiempo presente", f"{m['ww']:02d} · {WW.get(m['ww'], '?')}", _sim("ww", m["ww"]))
    pasado = [W_PASADO[w] for w in (m.get("W1"), m.get("W2")) if w is not None and w in W_PASADO]
    if pasado:
        fila("Tiempo pasado", " / ".join(dict.fromkeys(pasado)))
    if m.get("Nh") is not None:
        fila("Nubes bajas (o medias)", NUBOSIDAD.get(m["Nh"], "sin dato").split(" (")[0] + " de cielo")
    for clave, tabla, nombre in (("CL", CL, "Nubes bajas"), ("CM", CM, "Nubes medias"), ("CH", CH, "Nubes altas")):
        if m.get(clave):
            fila(nombre, tabla.get(m[clave], "?"), _sim(clave, m[clave]))
    if m.get("h") is not None:
        fila("Base de las nubes más bajas", ALTURA_NUBES.get(m["h"]))
    fila("Visibilidad", visibilidad(m.get("vv")))
    if m.get("lluvia") is not None:
        fila("Precipitación", f"{_fmt(m['lluvia'])} mm" + (f" en las últimas {m['lluvia_h']} h" if m.get("lluvia_h") else ""))
    return filas


def _temp_txt(g):
    if len(g) != 5 or "/" in g[2:] or g[1] not in "01":
        return "sin dato"
    t = int(g[2:]) / 10
    return f"{_fmt(-t if g[1] == '1' else t)} °C"


def grupos(mensaje):
    """El SYNOP grupo por grupo: [[grupo, qué dice]]."""
    texto = mensaje.replace("=", " ").split()
    if "AAXX" not in texto:
        return [[mensaje, "No es un SYNOP de estación terrestre"]]
    salida = [["AAXX", "Mensaje SYNOP de una estación terrestre fija"]]
    g = texto[texto.index("AAXX") + 1:]
    if len(g) < 4:
        return salida + [[" ".join(g), "Mensaje incompleto"]]
    yy, ii, ir, nd = g[0], g[1], g[2], g[3]
    salida.append([yy, f"Día {yy[:2]}, {yy[2:4]} UTC; viento en {IW.get(yy[4], 'unidad desconocida')}"])
    salida.append([ii, f"Estación OMM {ii} (bloque {ii[:2]}: {BLOQUES.get(ii[:2], 'otro país')})"])
    vv = int(ir[3:]) if ir[3:].isdigit() else None
    salida.append([ir, f"iR={ir[0]} (si hay grupo 6) · ix={ir[1]}: estación {IX.get(ir[1], '?')} · "
                       f"h={ir[2]}: nubes más bajas a {ALTURA_NUBES.get(int(ir[2]), '?') if ir[2].isdigit() else 'sin dato'} · "
                       f"VV={ir[3:]}: visibilidad {visibilidad(vv) or 'sin dato'}"])
    n = int(nd[0]) if nd[0].isdigit() else None
    viento = "calma" if nd[1:] == "0000" else "variable" if nd[1:3] == "99" else (
        f"del {rumbo(int(nd[1:3]) * 10)} ({int(nd[1:3]) * 10}°) a {int(nd[3:])} {'kt' if yy[4] in '34' else 'm/s'}"
        if nd[1:].isdigit() else "sin dato")
    salida.append([nd, f"N={nd[0]}: {NUBOSIDAD.get(n, 'sin dato')} · viento {viento}"])
    seccion = 1
    for x in g[4:]:
        if x in ("333", "555", "444") or x.startswith("222"):
            seccion = int(x[0])
            salida.append([x, {3: "Comienza la sección 3: datos climatológicos regionales (máx., mín., nubes por capa...)",
                               5: "Comienza la sección 5: datos de uso nacional",
                               4: "Sección 4: nubes con base debajo de la estación",
                               2: "Sección 2: datos marítimos"}[seccion]])
            continue
        c = x[0]
        if seccion == 1:
            if x.startswith("00") and len(x) == 5:
                q = f"Viento de 99 o más: {int(x[2:])}" if x[2:].isdigit() else "Viento (dato)"
            elif c == "1":
                q = f"Temperatura del aire: {_temp_txt(x)}"
            elif c == "2":
                q = f"Punto de rocío: {_temp_txt(x)}" if x[1] in "01" else f"Humedad relativa: {x[2:]} %"
            elif c == "3":
                q = f"Presión en la estación: {_fmt(int(x[1:]) / 10 + (1000 if int(x[1:]) < 5000 else 0))} hPa" if x[1:].isdigit() else "Presión en la estación (sin dato)"
            elif c == "4" and x[1] in "09":
                q = f"Presión al nivel del mar: {_fmt(int(x[1:]) / 10 + (1000 if int(x[1:]) < 5000 else 0))} hPa" if x[1:].isdigit() else "Presión al nivel del mar (sin dato)"
            elif c == "4":
                niv = {"1": 1000, "2": 925, "5": 500, "7": 700, "8": 850}.get(x[1], "?")
                q = f"Estación de altura: el nivel de {niv} hPa está a {x[2:]} mgp (no reduce al nivel del mar)"
            elif c == "5":
                a = int(x[1]) if x[1].isdigit() else None
                q = (f"Tendencia: {TENDENCIA.get(a, '?')}; cambio de {_fmt(int(x[2:]) / 10)} hPa en 3 h"
                     if a is not None and x[2:].isdigit() else "Tendencia (sin dato)")
            elif c == "6":
                from ..ingesta.synop import PERIODO_LLUVIA
                mm = x[1:4]
                q = ("Precipitación: " + ("inapreciable" if mm == "990" else f"{_fmt((int(mm) - 990) / 10)} mm" if mm.isdigit() and int(mm) > 990
                     else f"{int(mm)} mm" if mm.isdigit() else "sin dato")
                     + (f" en {PERIODO_LLUVIA[x[4]]} h" if x[4] in PERIODO_LLUVIA else ""))
            elif c == "7":
                ww = int(x[1:3]) if x[1:3].isdigit() else None
                w = [W_PASADO.get(int(v)) for v in x[3:5] if v.isdigit()]
                q = f"Tiempo presente {x[1:3]}: {WW.get(ww, 'sin dato')} · pasado: {' / '.join(dict.fromkeys(w)) or 'sin dato'}"
            elif c == "8":
                r = [int(v) if v.isdigit() else None for v in x[1:]]
                q = (f"Nh={x[1]}: {NUBOSIDAD.get(r[0], 'sin dato')} de nubes bajas · CL={x[2]}: {CL.get(r[1], 'sin dato')} · "
                     f"CM={x[3]}: {CM.get(r[2], 'sin dato')} · CH={x[4]}: {CH.get(r[3], 'sin dato')}")
            elif c == "9":
                q = f"Hora exacta de la observación: {x[1:3]}:{x[3:]} UTC"
            else:
                q = "Grupo no reconocido"
        elif seccion == 3:
            q = {"1": f"Temperatura máxima: {_temp_txt(x)}", "2": f"Temperatura mínima: {_temp_txt(x)}",
                 "6": "Precipitación (período regional)", "7": f"Precipitación en 24 h: {_fmt(int(x[1:]) / 10)} mm" if x[1:].isdigit() else "Precipitación en 24 h",
                 "8": f"Capa de nubes: {x[1]}/8 de {x[2]} a altura código {x[3:]}",
                 }.get(c, "Dato complementario regional")
        else:
            q = "Dato de uso nacional" if seccion == 5 else "Dato de otra sección"
        salida.append([x, q])
    return salida


# ---------------------------------------------------------------------------
# La leyenda completa
# ---------------------------------------------------------------------------
@cache
def _tablas_metpy():
    from metpy.plots import (current_weather, high_clouds, low_clouds, mid_clouds, pressure_tendency,
                             sky_cover)
    return {"ww": current_weather, "nubosidad": sky_cover, "tendencia": pressure_tendency,
            "CL": low_clouds, "CM": mid_clouds, "CH": high_clouds}


def ruta_fuente():
    import metpy
    from pathlib import Path
    return Path(metpy.__file__).parent / "plots" / "fonts" / "wx_symbols.ttf"


@cache
def leyenda():
    """Las tablas para la sección "Símbolos": [{titulo, explica, filas: [[código, símbolo, texto]]}]."""
    def tabla(clave, textos):
        return [[str(k) if clave != "ww" else f"{k:02d}", _sim(clave, k), v] for k, v in textos.items()]
    return [
        {"id": "nubosidad", "titulo": "Nubosidad total (N): el círculo de la estación",
         "explica": "Cuántos octavos (octas) del cielo están cubiertos. Va en el centro, donde está la estación.",
         "filas": tabla("nubosidad", NUBOSIDAD)},
        {"id": "ww", "titulo": "Tiempo presente (ww): a la izquierda del círculo",
         "explica": "Lo que pasa en el momento de la observación (o en la hora anterior: códigos 20-29). "
                    "Del 00 al 49 no hay precipitación en la estación; del 50 al 99 sí. Cuanto más alto el "
                    "número, más importante el fenómeno: por eso se informa el más alto.",
         "filas": tabla("ww", WW)},
        {"id": "CL", "titulo": "Nubes bajas (CL): debajo del círculo",
         "explica": "Base por debajo de unos 2000 m. Cúmulos, estratos, estratocúmulos y cumulonimbos.",
         "filas": tabla("CL", CL)},
        {"id": "CM", "titulo": "Nubes medias (CM): arriba del círculo",
         "explica": "Base entre unos 2000 y 6000 m: altocúmulos y altoestratos (el nimboestrato va acá también).",
         "filas": tabla("CM", CM)},
        {"id": "CH", "titulo": "Nubes altas (CH): lo más arriba",
         "explica": "Base sobre unos 6000 m: cirros, cirroestratos y cirrocúmulos (de cristales de hielo).",
         "filas": tabla("CH", CH)},
        {"id": "tendencia", "titulo": "Tendencia barométrica (a): a la derecha, junto al cambio de presión",
         "explica": "Cómo cambió la presión en las últimas 3 horas. El número al lado es el cambio en décimas de "
                    "hPa (12 = 1,2 hPa). Subidas de 0 a 3; bajadas de 5 a 8. Una caída fuerte anuncia un sistema "
                    "de baja presión o un frente que se acerca.",
         "filas": tabla("tendencia", TENDENCIA)},
        {"id": "W", "titulo": "Tiempo pasado (W1 W2)", "explica":
         "Lo que pasó desde la observación anterior (6 h en las sinópticas principales, 3 h en las intermedias). "
         "No se dibuja en esta carta, pero aparece en el detalle de cada estación.",
         "filas": [[str(k), "", v] for k, v in W_PASADO.items()]},
    ]


@cache
def ejemplo_png():
    """Un modelo de estación grande, con cada dato señalado, y barbas de ejemplo."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    from metpy.plots import StationPlot, current_weather, high_clouds, low_clouds, mid_clouds, pressure_tendency, sky_cover

    fig = plt.figure(figsize=(9, 6.4), dpi=100)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 90)
    ax.set_ylim(0, 64)
    ax.axis("off")
    # La estación de ejemplo (viento del noreste a 15 kt, como en el hemisferio sur)
    x0, y0 = 42, 38
    sp = StationPlot(ax, [x0], [y0], fontsize=26, spacing=34)
    sp.plot_parameter("NW", [24], color="#c0392b")
    sp.plot_parameter("SW", [15], color="#1e8449")
    sp.plot_parameter("NE", [132], color="#1f2d3d", formatter=lambda v: f"{int(v):03d}")
    sp.plot_parameter("E", [12], color="#1f2d3d", formatter=lambda v: f"{int(v):02d}")
    sp.plot_symbol((1.9, 0), [2], pressure_tendency, color="#1f2d3d")
    sp.plot_symbol("C", [6], sky_cover)
    sp.plot_symbol("W", [61], current_weather, color="#6c3483")
    sp.plot_symbol("S", [2], low_clouds, color="#1f2d3d")
    sp.plot_symbol("N", [7], mid_clouds, color="#1f2d3d")
    sp.plot_symbol("N2", [1], high_clouds, color="#1f2d3d")
    u, v = -15 * np.sin(np.radians(45)), -15 * np.cos(np.radians(45))
    sp.plot_barb([u], [v], length=12, linewidth=1.6, flip_barb=True)
    gris = {"fontsize": 10.5, "color": "#555", "arrowprops": {"arrowstyle": "-", "color": "#aaa", "lw": 0.8}}
    notas = [  # (texto, punto señalado en unidades de la estación, lugar del texto)
        ("Temperatura: 24 °C", (-2.2, 1), (4, 52)),
        ("Punto de rocío: 15 °C", (-2.2, -1), (4, 24)),
        ("Tiempo presente: lluvia\ncontinua débil (ww 61)", (-2.2, 0), (4, 38)),
        ("Presión: 1013,2 hPa\n(se escriben 132)", (2.2, 1), (68, 52)),
        ("Tendencia: subió 1,2 hPa\nen 3 h (12 y símbolo)", (2.6, 0), (68, 36)),
        ("Nubosidad total: 6/8", (0, 0), (60, 22)),
        ("Nubes bajas: cúmulos\n(CL 2)", (0, -1), (30, 17)),
        ("Nubes medias: altocúmulos\n(CM 7)", (0, 1), (6, 60)),
        ("Nubes altas: cirros (CH 1)", (0, 2), (34, 62)),
        ("Viento del NE a 15 kt: el asta\napunta hacia donde VIENE", (1.6, 2.2), (64, 61)),
    ]
    from matplotlib.transforms import offset_copy
    for texto, (dx, dy), (tx, ty) in notas:
        # Las posiciones de MetPy son múltiplos de "spacing" (en puntos) desde la estación.
        cerca = offset_copy(ax.transData, fig=fig, x=dx * 34 * 0.8, y=dy * 34 * 0.8, units="points")
        ax.annotate(texto, (x0, y0), (tx, ty), xycoords=cerca, textcoords="data", va="center", **gris)
    # Barbas de ejemplo
    ax.text(2, 13, "Barbas (hemisferio sur): media barba = 5 kt · barba = 10 kt · banderín = 50 kt "
            "(en estos ejemplos el viento viene del norte)", fontsize=9.5, color="#1f2d3d", va="center")
    xs = [8, 20, 32, 44, 56, 68, 80]
    kts = [0, 5, 10, 15, 25, 50, 65]
    for x, kt in zip(xs, kts):
        b = StationPlot(ax, [x], [2.5])
        if kt == 0:
            b.plot_symbol("C", [0], sky_cover)
        b.plot_barb([0.0], [-float(kt)] if kt else [0.0], length=8, linewidth=1.2, flip_barb=True,
                    sizes={"emptybarb": 0.25})
        ax.text(x + 2.5, 2.5, "calma" if kt == 0 else f"{kt} kt", ha="left", va="center", fontsize=9.5, color="#555")
    b = io.BytesIO()
    fig.savefig(b, format="png", dpi=100, facecolor="white")
    plt.close(fig)
    return b.getvalue()
