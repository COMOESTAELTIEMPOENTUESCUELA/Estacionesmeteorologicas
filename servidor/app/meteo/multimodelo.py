"""
Comparador multimodelo y dprog/dt, con los datos de Open-Meteo (open-meteo.com).

Open-Meteo junta los modelos globales de varios centros y los da como series de
tiempo en un punto (JSON), sin GRIB. De ahí sacamos dos cosas por ciudad:

  pronostico  los próximos 10 días, hora por hora, de 7 modelos (ECMWF, GFS,
              ICON, GEM, UKMO, ARPEGE, JMA): si van juntos hay consenso; si se
              abren, la situación es dudosa.
  previos     dprog/dt (API "Previous Runs"): para cada hora, qué decía cada
              modelo 1, 2, 3 y 4 días antes. Si la lluvia del sábado viene
              bajando corrida a corrida, es una tendencia; si salta, es ruido.

Se baja cada pocas horas (ingesta, tarea "multimodelo") y queda en
    ARCHIVO_DIR/multimodelo/ultimo.json
que sirve /api/pronostico/multimodelo (solo para el grupo, no en la copia pública).

Licencia: la API gratis de Open-Meteo es para uso NO comercial y pide citar
"Weather data by Open-Meteo.com" (CC BY 4.0) y a cada centro. No mezclar con lo
que se vende de las estaciones.
"""
import json
import logging
import os
import time
from datetime import datetime, timezone

log = logging.getLogger(__name__)

URL = "https://api.open-meteo.com/v1/forecast"
URL_PREVIOS = "https://previous-runs-api.open-meteo.com/v1/forecast"

# (id en Open-Meteo, nombre corto, centro). "seamless": Open-Meteo usa la
# versión de más resolución que cubra el punto y sigue con la global.
MODELOS = [
    ("ecmwf_ifs025", "ECMWF", "ECMWF (Europa)"),
    ("gfs_seamless", "GFS", "NOAA (EE. UU.)"),
    ("icon_seamless", "ICON", "DWD (Alemania)"),
    ("gem_seamless", "GEM", "Environnement Canada"),
    ("ukmo_seamless", "UKMO", "Met Office (Reino Unido)"),
    ("meteofrance_seamless", "ARPEGE", "Météo-France"),
    ("jma_seamless", "JMA", "JMA (Japón)"),
]
VARIABLES = ["temperature_2m", "precipitation", "wind_speed_10m", "wind_gusts_10m", "cloud_cover", "pressure_msl"]
VARIABLES_PREVIOS = ["temperature_2m", "precipitation"]     # lo que más se mira en dprog/dt (y pesa menos)
DIAS_PREVIOS = (1, 2, 3, 4)
DIAS = 10
ESPERAS = (5, 20)          # reintentos ante un 5xx o un corte


def carpeta(raiz):
    return os.path.join(raiz, "multimodelo")


def _pedir(sesion, url, params, esperas=ESPERAS):
    """GET con reintentos ante 5xx/corte. Un 4xx (p. ej. un modelo que no
    existe) no se arregla reintentando: ValueError con el motivo."""
    for espera in (*esperas, None):
        try:
            r = sesion.get(url, params=params, timeout=60)
            if r.status_code < 400:
                return r.json()
            if r.status_code < 500:
                try:
                    motivo = r.json().get("reason", "")
                except Exception:
                    motivo = r.text[:200]
                raise ValueError(f"HTTP {r.status_code}: {motivo}")
            error = f"HTTP {r.status_code}"
        except ValueError:
            raise
        except Exception as ex:
            error = str(ex)[:100]
        if espera is None:
            raise RuntimeError(f"Open-Meteo: {error}")
        log.info("Open-Meteo: %s, reintento en %d s", error, espera)
        time.sleep(espera)


def _separar(horario, variables, modelos):
    """Las columnas de Open-Meteo -> {variable: {modelo: [valores]}}.
    Con varios modelos la columna es "<variable>_<modelo>"; con uno solo, "<variable>"."""
    salida = {v: {} for v in variables}
    for v in variables:
        for m in modelos:
            col = horario.get(f"{v}_{m}") if len(modelos) > 1 else horario.get(v)
            if col is not None:
                salida[v][m] = [None if x is None else round(float(x), 1) for x in col]
    return salida


def _consultar(sesion, url, ciudades, variables, extra, esperas):
    """Una consulta por todas las ciudades juntas, con todos los modelos. Si
    Open-Meteo rechaza la lista (un modelo que no tiene esa API), se pide de a
    un modelo y se saltean los que fallan. -> ([por ciudad: {"horas", "datos"}], avisos)"""
    nombres = list(ciudades)
    base = {"latitude": ",".join(f"{ciudades[n][0]:.2f}" for n in nombres),
            "longitude": ",".join(f"{ciudades[n][1]:.2f}" for n in nombres),
            "hourly": ",".join(variables), "timezone": "GMT", "timeformat": "unixtime", **extra}
    todos = [m for m, _, _ in MODELOS]
    avisos = []
    try:
        tandas = [(todos, _pedir(sesion, url, {**base, "models": ",".join(todos)}, esperas))]
    except ValueError as ex:
        avisos.append(f"todos juntos: {ex}; se piden de a uno")
        tandas = []
        for m in todos:
            try:
                tandas.append(([m], _pedir(sesion, url, {**base, "models": m}, esperas)))
            except (ValueError, RuntimeError) as ex2:
                avisos.append(f"{m}: {ex2}")
        if not tandas:
            raise RuntimeError("; ".join(avisos))
    salida = {n: {"horas": None, "datos": {v: {} for v in variables}} for n in nombres}
    for modelos, resp in tandas:
        lista = resp if isinstance(resp, list) else [resp]
        for n, punto in zip(nombres, lista):
            h = punto.get("hourly") or {}
            horas = h.get("time") or []
            if salida[n]["horas"] is None:
                salida[n]["horas"] = horas
            elif horas != salida[n]["horas"]:          # de a un modelo: alinear a la primera grilla
                idx = {t: i for i, t in enumerate(horas)}
                for v, porm in _separar(h, variables, modelos).items():
                    for m, col in porm.items():
                        salida[n]["datos"][v][m] = [col[idx[t]] if t in idx else None for t in salida[n]["horas"]]
                continue
            for v, porm in _separar(h, variables, modelos).items():
                salida[n]["datos"][v].update(porm)
    return salida, avisos


def bajar(raiz, sesion, ciudades=None, ahora=None, esperas=ESPERAS):
    """Baja el pronóstico y los previos de todas las ciudades y los guarda.
    -> dict con un resumen (cuántos modelos llegaron, avisos)."""
    from .ciudades import PUNTOS_GFS
    ciudades = ciudades or PUNTOS_GFS
    ahora = ahora or datetime.now(timezone.utc)
    pron, avisos = _consultar(sesion, URL, ciudades, VARIABLES, {"forecast_days": DIAS}, esperas)
    previas = [f"{v}_previous_day{d}" for v in VARIABLES_PREVIOS for d in DIAS_PREVIOS]
    try:
        prev, av2 = _consultar(sesion, URL_PREVIOS, ciudades, VARIABLES_PREVIOS + previas,
                               {"forecast_days": 7, "past_days": 1}, esperas)
        avisos += [f"previos: {a}" for a in av2]
    except (RuntimeError, ValueError) as ex:          # sin dprog/dt igual sirve el comparador
        prev, avisos = None, avisos + [f"previos: {ex}"]
    salida = {"bajado": ahora.isoformat(), "fuente": "Open-Meteo.com (CC BY 4.0)",
              "modelos": [{"id": m, "nombre": n, "centro": c} for m, n, c in MODELOS],
              "variables": VARIABLES, "dias_previos": list(DIAS_PREVIOS), "ciudades": {}}
    for n in ciudades:
        c = {"horas": pron[n]["horas"] or [], "pronostico": pron[n]["datos"]}
        if prev and prev[n]["horas"]:
            # previos[variable][modelo] = {"0": hoy, "1": hace un día, ...}
            p = {}
            for v in VARIABLES_PREVIOS:
                p[v] = {}
                for m, _, _ in MODELOS:
                    serie = {"0": prev[n]["datos"][v].get(m)}
                    for d in DIAS_PREVIOS:
                        serie[str(d)] = prev[n]["datos"][f"{v}_previous_day{d}"].get(m)
                    if any(serie.values()):
                        p[v][m] = serie
            c["previos_horas"], c["previos"] = prev[n]["horas"], p
        salida["ciudades"][n] = c
    os.makedirs(carpeta(raiz), exist_ok=True)
    destino = os.path.join(carpeta(raiz), "ultimo.json")
    with open(destino + ".tmp", "w", encoding="utf-8") as f:
        json.dump(salida, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(destino + ".tmp", destino)               # quien lo lee nunca ve un archivo a medias
    llegaron = sorted({m for c in pron.values() for porm in c["datos"].values() for m in porm})
    return {"modelos": len(llegaron), "previos": prev is not None, "avisos": avisos}


def leer(raiz):
    try:
        with open(os.path.join(carpeta(raiz), "ultimo.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
