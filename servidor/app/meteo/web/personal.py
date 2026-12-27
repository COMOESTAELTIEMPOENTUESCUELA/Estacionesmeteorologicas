"""
Pronósticos personales: cada uno carga los suyos (para practicar) y ve su
propia verificación, con el mismo motor que la del grupo, contra lo observado
y contra la persistencia ("mañana igual que hoy").

- PRIVADOS: solo los ve quien los hizo. No hay ruta para ver los de otro.
- No se mezclan con los del grupo (tabla aparte: pron_personal).
- Para que la verificación sea honesta:
  * solo se pronostica para hoy o para mañana (nada para atrás);
  * se puede corregir hasta las 12 del Día 1; la hora de la última versión
    cuenta como hora de publicación: la mínima o la lluvia que ya habían
    pasado al guardar no cuentan (igual que en el grupo);
  * borrar, también solo hasta esa hora (si no, se podrían borrar los malos).
- Se verifica también el CIELO (el grupo no lo hace): contra la nubosidad del
  SYNOP de la ciudad, en octas, promediada en cada período (ver
  observado.cielo).
"""
import re
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, HTTPException, Request
from psycopg.types.json import Jsonb

from ..ingesta.base import HORA_ARG
from . import cuentas as c

router = APIRouter()

ESTRUCTURA = [["mañana", "tarde", "noche"], ["madrugada", "mañana", "tarde", "noche"], ["mañana", "tarde"], ["mañana", "tarde"]]
CIELOS = ["despejado", "ligeramente nublado", "algo nublado", "parcialmente nublado", "cubierto", "neblinas", "nieblas"]
LLUVIAS = ["lloviznas", "lluvias aisladas", "lluvias", "lluvias y tormentas aisladas", "lluvias y tormentas", "tormentas aisladas"]
PROBS = ["0 a 10 %", "10 a 40 %", "40 a 70 %", "70 a 100 %"]
DIRS = ["norte", "noreste", "este", "sudeste", "sur", "sudoeste", "oeste", "noroeste"]
INTS = ["leves", "moderados", "regulares", "fuertes"]
DIAS_SEMANA = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
# Orden de nubosidad, para decir "le erraste por una categoría".
ORDEN_CIELO = ["despejado", "ligeramente nublado", "algo nublado", "parcialmente nublado", "cubierto"]
HORA_LIMITE = time(12, 0)


def _ahora():
    return datetime.now(HORA_ARG)


def limite(fecha):
    """Hasta cuándo se puede corregir o borrar: las 12 del Día 1."""
    return datetime.combine(fecha, HORA_LIMITE, tzinfo=HORA_ARG)


def _ciudades():
    from ..ciudades import CIUDADES_COORD
    return sorted(CIUDADES_COORD, key=lambda x: (x != "La Plata", x))


def _num(v, campo):
    if v in (None, ""):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise HTTPException(400, f"{campo}: tiene que ser un número")
    if not -30 <= x <= 50:
        raise HTTPException(400, f"{campo}: fuera de rango")
    return int(x) if x == int(x) else x


def _elegir(v, opciones, campo):
    if v in (None, ""):
        return None
    if v not in opciones:
        raise HTTPException(400, f"{campo}: «{v}» no es una opción")
    return v


def armar(fecha, dias):
    """Lo que manda el formulario -> el formato del grupo, validado."""
    if not isinstance(dias, list) or len(dias) != 4:
        raise HTTPException(400, "Tienen que ser los 4 días")
    salida = []
    for i, (d, periodos) in enumerate(zip(dias, ESTRUCTURA)):
        dia = fecha + timedelta(days=i)
        q = f"Día {i + 1}"
        t = {k: _num(d.get(k), f"{q}, {k}") for k in ("temp_min", "temp_max", "temp_min_suburban", "temp_max_suburban")}
        for a, b in (("temp_min", "temp_max"), ("temp_min_suburban", "temp_max_suburban")):
            if t[a] is not None and t[b] is not None and t[a] > t[b]:
                raise HTTPException(400, f"{q}: la mínima es mayor que la máxima")
        recibidos = {p.get("period"): p for p in d.get("period_forecasts") or [] if isinstance(p, dict)}
        pers = []
        for nombre in periodos:
            p = recibidos.get(nombre) or {}
            qp = f"{q}, {nombre}"
            lluvia = _elegir(p.get("precipitation_description"), LLUVIAS, f"{qp}, lluvia")
            prob = _elegir(p.get("probability_of_precipitation"), PROBS, f"{qp}, probabilidad")
            if lluvia and not prob:
                raise HTTPException(400, f"{qp}: falta la probabilidad de la lluvia")
            rafagas = (str(p.get("wind_gusts") or "").replace("km/h", "").strip()) or None
            if rafagas and not re.fullmatch(r"\d{1,3}(-\d{1,3})?", rafagas):
                raise HTTPException(400, f"{qp}: ráfagas como «40» o «40-60»")
            pers.append({"period": nombre, "sky_condition": _elegir(p.get("sky_condition"), CIELOS, f"{qp}, cielo"),
                         "precipitation_description": lluvia, "probability_of_precipitation": prob if lluvia else None,
                         "wind_direction": _elegir(p.get("wind_direction"), DIRS, f"{qp}, dirección"),
                         "wind_intensity": _elegir(p.get("wind_intensity"), INTS, f"{qp}, intensidad"),
                         "wind_gusts": rafagas,
                         "temperature": _num(p.get("temperature"), f"{qp}, temperatura") if i < 2 else None})
        salida.append({"date": dia.isoformat(), "day_name": DIAS_SEMANA[dia.weekday()], **t,
                       "custom_description": (str(d.get("custom_description") or "").strip()[:500] or None),
                       "period_forecasts": pers})
    return salida


@router.get("/api/yo/personal/opciones")
def opciones(request: Request):
    c.requiere_usuario(request)
    hoy = _ahora().date()
    return {"ciudades": _ciudades(), "estructura": ESTRUCTURA, "cielos": CIELOS, "lluvias": LLUVIAS,
            "probabilidades": PROBS, "direcciones": DIRS, "intensidades": INTS,
            "fechas": [hoy, hoy + timedelta(days=1)], "hora_limite": HORA_LIMITE.strftime("%H:%M")}


@router.get("/api/yo/personal")
def listar(request: Request, desde: date | None = None, hasta: date | None = None):
    u = c.requiere_usuario(request)
    hasta = hasta or _ahora().date() + timedelta(days=1)
    desde = desde or hasta - timedelta(days=60)
    filas = c._leer("""SELECT id, ciudad, fecha_pronostico, contenido, creado, guardado, versiones
                       FROM pron_personal WHERE usuario_id = %s AND fecha_pronostico BETWEEN %s AND %s
                       ORDER BY fecha_pronostico DESC, ciudad""", (u["id"], desde, hasta))
    ahora = _ahora()
    for f in filas:
        f["editable"] = ahora < limite(f["fecha_pronostico"])
    return {"pronosticos": filas}


@router.put("/api/yo/personal")
def guardar(request: Request, cuerpo: dict):
    u = c.requiere_usuario(request)
    ciudad = cuerpo.get("ciudad")
    if ciudad not in _ciudades():
        raise HTTPException(400, "Ciudad desconocida")
    try:
        fecha = date.fromisoformat(str(cuerpo.get("fecha_pronostico")))
    except ValueError:
        raise HTTPException(400, "Fecha inválida")
    ahora = _ahora()
    if fecha not in (ahora.date(), ahora.date() + timedelta(days=1)):
        raise HTTPException(400, "Solo se pronostica para hoy o para mañana")
    if ahora >= limite(fecha):
        raise HTTPException(409, f"Ya pasaron las {HORA_LIMITE:%H:%M} del Día 1: ese pronóstico no se puede cargar ni corregir")
    dias = armar(fecha, cuerpo.get("daily_forecasts"))
    cont = {"city": ciudad, "forecast_date": fecha.isoformat(), "emission_time": ahora.strftime("%H:%M:00"),
            "daily_forecasts": dias}
    fila = c._escribir("""
        INSERT INTO pron_personal (usuario_id, ciudad, fecha_pronostico, contenido, original)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (usuario_id, ciudad, fecha_pronostico) DO UPDATE
           SET contenido = EXCLUDED.contenido, guardado = now(), versiones = pron_personal.versiones + 1
        RETURNING id, versiones, guardado""", (u["id"], ciudad, fecha, Jsonb(cont), Jsonb(cont)))
    return fila[0]


@router.delete("/api/yo/personal/{id}")
def borrar(request: Request, id: int):
    u = c.requiere_usuario(request)
    filas = c._leer("SELECT fecha_pronostico FROM pron_personal WHERE id = %s AND usuario_id = %s", (id, u["id"]))
    if not filas:
        raise HTTPException(404, "No existe")
    if _ahora() >= limite(filas[0]["fecha_pronostico"]):
        raise HTTPException(409, "Ya no se puede borrar: cuenta para tu verificación")
    c._escribir("DELETE FROM pron_personal WHERE id = %s AND usuario_id = %s", (id, u["id"]))
    return {"ok": True}


# ---------------------------------------------------------------------------
def _cielo(pron_periodos, obs_cielo, plazo):
    """Cielo pronosticado vs observado, por período. En los días 3 y 4 el
    formulario tiene dos mitades (madrugada-mañana y tarde-noche)."""
    if not obs_cielo:
        return []
    tramos = (obs_cielo.get("detalle") or {}).get("mitades" if plazo >= 2 else "periodos") or {}
    salida = []
    for p in pron_periodos or []:
        pron, o = p.get("sky_condition"), tramos.get(p.get("period"))
        if pron not in ORDEN_CIELO or not o:
            continue                           # lluvia o niebla en vez de cielo, o sin observación
        dif = ORDEN_CIELO.index(o["categoria"]) - ORDEN_CIELO.index(pron)
        salida.append({"periodo": p["period"], "pron": pron, "obs": o["categoria"], "octas": o["octas"], "dif": dif})
    return salida


@router.get("/api/yo/personal/verificacion")
def verificacion(request: Request, ciudad: str = "La Plata", desde: date | None = None, hasta: date | None = None):
    from ..verificacion import puntajes
    u = c.requiere_usuario(request)
    hasta = hasta or _ahora().date() - timedelta(days=1)
    desde = desde or hasta - timedelta(days=90)
    if desde > hasta or (hasta - desde).days > 3 * 366:
        raise HTTPException(400, "Rango de fechas inválido")
    ems = c._leer("""SELECT id, ciudad, fecha_pronostico, contenido, guardado, versiones FROM pron_personal
                     WHERE usuario_id = %s AND ciudad = %s AND fecha_pronostico BETWEEN %s AND %s""",
                  (u["id"], ciudad, desde - timedelta(days=3), hasta))
    dias = []
    for e in ems:
        g = e["guardado"]
        for d in e["contenido"].get("daily_forecasts") or []:
            f = date.fromisoformat(d["date"])
            if not desde <= f <= hasta:
                continue
            dias.append({"emision_id": e["id"], "ciudad": e["ciudad"], "fecha_pronostico": e["fecha_pronostico"],
                         "capturado": g, "hora_emision": g.astimezone(HORA_ARG).strftime("%H:%M:%S"),
                         "publicado_el": g.astimezone(HORA_ARG).date(), "publicado_por": None,
                         "es_correccion": e["versiones"] > 1, "fecha": f, "plazo_dias": (f - e["fecha_pronostico"]).days,
                         "temp_min": d.get("temp_min"), "temp_max": d.get("temp_max"),
                         "temp_min_suburbana": d.get("temp_min_suburban"), "temp_max_suburbana": d.get("temp_max_suburban"),
                         "periodos": d.get("period_forecasts") or []})
    observado = {(r["ciudad"], r["fecha"], r["elemento"]): r for r in c._leer("""
        SELECT ciudad, fecha, elemento, valor, categoria, estacion_id, detalle FROM verif_observado
        WHERE ciudad = %s AND fecha BETWEEN %s AND %s""", (ciudad, desde - timedelta(days=5), hasta))}
    filas = puntajes.armar_pares(dias, observado)
    periodos = {(d["fecha"], d["plazo_dias"]): d["periodos"] for d in dias}
    for f in filas:
        f["cielo"] = _cielo(periodos.get((f["fecha"], f["plazo"])), observado.get((ciudad, f["fecha"], "cielo")), f["plazo"])
    filas.sort(key=lambda f: (f["fecha"], f["plazo"]), reverse=True)
    resumen = puntajes.resumen(filas)
    for p, r in resumen.items():
        cs = [x for f in filas if f["plazo"] == int(p) for x in f["cielo"]]
        r["cielo"] = {"n": len(cs), "aciertos": sum(x["dif"] == 0 for x in cs),
                      "cerca": sum(abs(x["dif"]) <= 1 for x in cs),
                      "sesgo": round(sum(x["dif"] for x in cs) / len(cs), 2) if cs else None,
                      "nivel": puntajes.nivel(len(cs))}
    return {"ciudad": ciudad, "desde": desde, "hasta": hasta, "resumen": resumen, "dias": filas}
