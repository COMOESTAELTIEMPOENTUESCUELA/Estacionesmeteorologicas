#!/usr/bin/env python3
"""Convierte el archivo de descarga de WeatherLink (Davis), ej. downld08.txt,
en JSON y CSV limpios para compartir con otros organismos.

Qué arregla respecto del .txt original:
  - hora local (Argentina, UTC-3 sin horario de verano) -> hora UTC en ISO 8601;
  - fecha d/m/aa y hora de 24 h o de 12 h (3:30p) -> una sola forma;
  - "---" (sin dato) -> vacío (null en JSON), nunca 0;
  - nombres de variables fijos, en snake_case, con sus unidades declaradas;
  - si el archivo cambia de columnas (alguien tocó la configuración del
    WeatherLink), se detiene con un error en vez de mezclar variables.

Uso (lo normal: las dos combinadas en una sola estación):
  python3 davis_a_json.py --torre https://.../davis/torre/downld08.txt --campo https://.../davis/campo/downld08.txt --json fcag.json --csv fcag.csv
Una sola (para revisar un equipo):
  python3 davis_a_json.py --estacion torre https://.../davis/torre/downld08.txt --json torre.json --csv torre.csv
  python3 davis_a_json.py --estacion campo https://.../davis/campo/downld08.txt --json campo.json --csv campo.csv

Solo usa la biblioteca estándar de Python 3 (no hay que instalar nada).
"""
import argparse
import csv
import json
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

HORA_LOCAL = timezone(timedelta(hours=-3))   # Argentina: UTC-3 todo el año (sin horario de verano desde 2009)

# Columnas de cada estación, en orden: (nombre, unidad, tipo).
# Tipo: "num" número, "dir" dirección en texto (SW, WSW...).
# Cada estación tiene su propia configuración del WeatherLink y por eso columnas
# distintas (la de campo no tiene sensores de radiación ni UV).
# Las unidades salen de la configuración del WeatherLink: CONFIRMARLAS con quien
# maneja la estación (Setup -> Units) antes de compartir.
_T = [("temp_out", "°C", "num"), ("temp_max", "°C", "num"), ("temp_min", "°C", "num"),
      ("hum_out", "%", "num"), ("punto_rocio", "°C", "num")]
_V = [("viento_vel", "km/h", "num"), ("viento_dir", "punto cardinal", "dir"),
      ("viento_recorrido", "km", "num"), ("rafaga_vel", "km/h", "num"), ("rafaga_dir", "punto cardinal", "dir")]
_P = [("presion", "hPa", "num"), ("lluvia", "mm", "num"), ("lluvia_intensidad", "mm/h", "num")]
_GD = [("grados_dia_calor", "°C·día", "num"), ("grados_dia_frio", "°C·día", "num")]
_IN = [("temp_in", "°C", "num"), ("hum_in", "%", "num"), ("punto_rocio_in", "°C", "num"), ("indice_calor_in", "°C", "num")]
_DIAG = [("viento_muestras", "cantidad", "num"), ("viento_tx", "canal", "num"),
         ("recepcion_iss", "%", "num"), ("intervalo", "min", "num")]

ESTACIONES = {
    "torre": {
        "nombre": "Torre meteorológica FCAG-UNLP (Davis)",
        "tiene_en_encabezado": "Solar",
        "columnas": _T + _V + [("sensacion_viento", "°C", "num"), ("indice_calor", "°C", "num"),
                               ("indice_thw", "°C", "num"), ("indice_thsw", "°C", "num")] + _P
                    + [("rad_solar", "W/m²", "num"), ("energia_solar", "Ly", "num"), ("rad_solar_max", "W/m²", "num"),
                       ("uv_indice", "índice", "num"), ("uv_dosis", "MED", "num"), ("uv_max", "índice", "num")]
                    + _GD + _IN + [("emc_in", "%", "num"), ("densidad_aire_in", "lb/ft³", "num"),
                                   ("evapotranspiracion", "mm", "num")] + _DIAG,
    },
    "campo": {
        "nombre": "Estación de campo FCAG-UNLP (Davis)",
        "no_tiene_en_encabezado": "Solar",
        "columnas": _T + _V + [("sensacion_viento", "°C", "num"), ("indice_calor", "°C", "num"),
                               ("indice_thw", "°C", "num")] + _P + _GD + _IN + _DIAG,
    },
}
# La estación de la FCAG son DOS equipos Davis que se complementan:
#   torre: anemómetro a 40 m (por encima de los árboles), radiación solar y UV;
#   campo: temperatura, humedad, lluvia y presión (el abrigo a altura normal).
# Cada consola igual escribe todas sus columnas: lo que no mide sale "---" o 0
# (el anemómetro de campo no está: 0 km/h fijo). Eso NO es una falla.
# Además, los índices que combinan temperatura con viento o sol los calcula cada
# consola con SUS sensores (en campo, con viento 0; en la torre, sin temperatura):
# son incorrectos en las dos, así que no se publican.
NO_MIDE = {
    "torre": {"temp_out", "temp_max", "temp_min", "hum_out", "punto_rocio", "sensacion_viento", "indice_calor",
              "indice_thw", "indice_thsw", "grados_dia_calor", "grados_dia_frio", "evapotranspiracion"},
    "campo": {"viento_vel", "viento_dir", "viento_recorrido", "rafaga_vel", "rafaga_dir",
              "sensacion_viento", "indice_thw"},
}
# Al combinar: de la torre, solo esto; el resto de campo.
DE_TORRE = ["viento_vel", "viento_dir", "viento_recorrido", "rafaga_vel", "rafaga_dir",
            "rad_solar", "energia_solar", "rad_solar_max", "uv_indice", "uv_dosis", "uv_max"]
DE_CAMPO = ["temp_out", "temp_max", "temp_min", "hum_out", "punto_rocio", "indice_calor",
            "presion", "lluvia", "lluvia_intensidad", "grados_dia_calor", "grados_dia_frio"]

# Variables internas de la consola (sala, no aire exterior) o de diagnóstico:
# no se comparten salvo que el organismo las pida.
INTERNAS = {"temp_in", "hum_in", "punto_rocio_in", "indice_calor_in", "emc_in", "densidad_aire_in",
            "viento_muestras", "viento_tx"}


def metadatos(est):
    nombre = "Estación meteorológica FCAG-UNLP (torre + campo)" if est == "combinada" else ESTACIONES[est]["nombre"]
    return {
        "estacion": nombre,
        "institucion": "Facultad de Ciencias Astronómicas y Geofísicas, Universidad Nacional de La Plata",
        "cita": "Datos: Estación meteorológica de la FCAG-UNLP",
        "latitud": None, "longitud": None, "altura_m": None,          # COMPLETAR con el director
        # El viento es a 40 m, NO a los 10 m estándar de la OMM: a 40 m sopla más fuerte.
        # Quien lo use tiene que saberlo (no se "baja" a 10 m: eso depende de la rugosidad
        # del lugar y de la estabilidad, y es una estimación).
        "alturas_sensores_m": {"viento": 40, "radiacion_uv": None, "temperatura_humedad": None, "lluvia": None},
        "hora": "UTC, fin del intervalo de registro",
        "fuente": "WeatherLink, archivos de descarga (downld08.txt) de la torre y de campo",
    }


def leer(origen):
    if origen.startswith(("http://", "https://")):
        pedido = urllib.request.Request(origen, headers={"User-Agent": "conversor-davis/1.0"})
        with urllib.request.urlopen(pedido, timeout=30) as r:
            return r.read().decode("latin-1")
    with open(origen, encoding="latin-1") as f:      # WeatherLink escribe en Latin-1 (Windows)
        return f.read()


def fecha_hora(fecha, hora):
    """'2/12/26' + '0:05' o '12:05a' -> datetime en UTC."""
    d, m, a = (int(x) for x in fecha.split("/"))
    sufijo = hora[-1].lower() if hora[-1].lower() in "ap" else ""
    h, mi = (int(x) for x in hora.rstrip("apAP").split(":"))
    if sufijo == "a" and h == 12:
        h = 0
    elif sufijo == "p" and h != 12:
        h += 12
    return datetime(2000 + a, m, d, h, mi, tzinfo=HORA_LOCAL).astimezone(timezone.utc)


def valor(texto, tipo):
    if texto.startswith("---"):
        return None
    if tipo == "dir":
        return texto
    return float(texto)


def convertir(texto, est):
    conf = ESTACIONES[est]
    columnas = conf["columnas"]
    registros, esperadas = [], 2 + len(columnas)
    encabezado = []                                   # las líneas antes del primer dato
    for l in texto.splitlines():
        if l.split() and "/" in l.split()[0]:
            break
        encabezado.append(l)
    encabezado = "\n".join(encabezado)
    if conf.get("tiene_en_encabezado") and conf["tiene_en_encabezado"] not in encabezado \
            or conf.get("no_tiene_en_encabezado") and conf["no_tiene_en_encabezado"] in encabezado:
        sys.exit(f"El encabezado no parece de la estación «{est}». ¿Elegiste bien --estacion?")
    lineas = texto.splitlines()
    ultima = max((i for i, l in enumerate(lineas, 1) if l.strip()), default=0)
    for n, linea in enumerate(lineas, 1):
        partes = linea.split()
        if not partes or "/" not in partes[0]:          # encabezados, guiones, líneas vacías
            continue
        if len(partes) != esperadas and n == ultima:
            # Leímos el archivo justo mientras la PC de la facultad lo subía: la
            # última línea quedó cortada. Se saltea; entra completa en la próxima vuelta.
            print(f"(última línea incompleta, se saltea: {linea.strip()[:40]}…)", file=sys.stderr)
            continue
        if len(partes) != esperadas:
            sys.exit(f"Línea {n}: tiene {len(partes)} columnas y se esperaban {esperadas}. "
                     "¿Cambió la configuración del WeatherLink? Revisar ESTACIONES antes de seguir.\n" + linea)
        reg = {"fecha_utc": fecha_hora(partes[0], partes[1]).strftime("%Y-%m-%dT%H:%M:%SZ")}
        for (nombre, _, tipo), t in zip(columnas, partes[2:]):
            if nombre not in INTERNAS and nombre not in NO_MIDE[est]:
                reg[nombre] = valor(t, tipo)
        registros.append(reg)
    # Por si el archivo trae repetidos o desordenados.
    unicos = {r["fecha_utc"]: r for r in registros}
    return [unicos[k] for k in sorted(unicos)]


def combinar(torre, campo):
    """Una fila por hora: el viento, la radiación y el UV de la torre; lo demás de campo.
    Si a una hora le falta una de las dos, esas variables quedan vacías."""
    t = {r["fecha_utc"]: r for r in torre}
    c = {r["fecha_utc"]: r for r in campo}
    salida = []
    for f in sorted(set(t) | set(c)):
        reg = {"fecha_utc": f}
        for v in DE_CAMPO:
            reg[v] = c.get(f, {}).get(v)
        for v in DE_TORRE:
            reg[v] = t.get(f, {}).get(v)
        reg["recepcion_iss_torre"] = t.get(f, {}).get("recepcion_iss")
        reg["recepcion_iss_campo"] = c.get(f, {}).get("recepcion_iss")
        salida.append(reg)
    return salida


def avisos(registros):
    """Controles simples de calidad: sensores que no miden o que parecen trabados.
    No borran nada: avisan, para que alguien revise la estación."""
    salida = []
    if not registros:
        return salida
    horas = len(registros) * 5 / 60                     # registros cada 5 min
    for var in registros[0]:
        if var == "fecha_utc":
            continue
        valores = [r[var] for r in registros]
        if all(v is None for v in valores):
            salida.append(f"{var}: sin dato en todo el período ({horas:.0f} h): ¿sensor desconectado?")
    vel = [r.get("viento_vel") for r in registros if r.get("viento_vel") is not None]
    if horas >= 6 and vel and max(vel) == 0:
        salida.append(f"viento_vel: 0 en todo el período ({horas:.0f} h): ¿anemómetro trabado o roto? "
                      "(una calma de tantas horas es muy rara)")
    return salida


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("origen", nargs="?", help="downld08.txt de UNA estación (archivo o URL), con --estacion")
    ap.add_argument("--estacion", choices=sorted(ESTACIONES), help="qué estación es (cambia las columnas)")
    ap.add_argument("--torre", help="downld08.txt de la torre, para combinar (con --campo)")
    ap.add_argument("--campo", help="downld08.txt de campo, para combinar (con --torre)")
    ap.add_argument("--json", help="archivo JSON de salida")
    ap.add_argument("--csv", help="archivo CSV de salida")
    a = ap.parse_args()
    todas = {n: u for e in ESTACIONES.values() for n, u, _ in e["columnas"]}
    if a.torre and a.campo:
        est = "combinada"
        registros = combinar(convertir(leer(a.torre), "torre"), convertir(leer(a.campo), "campo"))
    elif a.origen and a.estacion:
        est = a.estacion
        registros = convertir(leer(a.origen), est)
    else:
        ap.error("usar --torre URL --campo URL (combinada), o --estacion torre|campo URL (una sola)")
    unidades = {n: todas.get(n.replace("_torre", "").replace("_campo", ""), "") for n in (registros[0] if registros else {})
                if n != "fecha_utc"}
    problemas = avisos(registros)
    if a.json:
        salida = {"metadatos": metadatos(est), "unidades": unidades, "avisos_calidad": problemas,
                  "generado_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "registros": registros}
        tmp = a.json + ".tmp"                              # escribir y renombrar: quien lee nunca ve un archivo a medias
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(salida, f, ensure_ascii=False, indent=1)
        import os
        os.replace(tmp, a.json)
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(registros[0]) if registros else ["fecha_utc"])
            w.writeheader()
            w.writerows(registros)
    print(f"{len(registros)} registros: {registros[0]['fecha_utc'] if registros else '-'} a "
          f"{registros[-1]['fecha_utc'] if registros else '-'} (UTC)")
    for p in problemas:
        print("⚠️ ", p)


if __name__ == "__main__":
    main()
