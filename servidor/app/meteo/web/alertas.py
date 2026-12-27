"""
🚨 Alertas del SMN guardadas (ver meteo/alertas_smn.py): lista, mapa y qué
pasó en cada una. Con sesión (también en la copia pública: van bajo /api/yo),
porque el análisis usa datos de las estaciones, que no son públicos.
"""
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from .. import alertas_smn as al
from ..ingesta.base import HORA_ARG
from . import cuentas as c

router = APIRouter()
CAMPOS = """id, identifier, url, tipo, sent, msg_type, referencias, evento, severidad, urgencia, certeza, nivel,
            onset, expires, titulo, descripcion, instruccion, areas, caja, capturado"""


def _existe():
    return bool(c._leer("SELECT to_regclass('alerta_smn') IS NOT NULL AS hay")[0]["hay"])


@router.get("/api/yo/alertas-smn")
def listar(request: Request, desde: date | None = None, hasta: date | None = None):
    """Las alertas que regían en algún momento entre desde y hasta (días argentinos)."""
    c.requiere_usuario(request)
    hoy = datetime.now(HORA_ARG).date()
    hasta = hasta or hoy + timedelta(days=3)
    desde = desde or hoy - timedelta(days=7)
    if desde > hasta or (hasta - desde).days > 400:
        raise HTTPException(400, "Rango de fechas inválido (hasta 400 días)")
    if not _existe():
        return {"alertas": [], "desde": desde, "hasta": hasta, "aviso": "Todavía no se guardó ninguna alerta."}
    t0 = datetime.combine(desde, time(0), HORA_ARG)
    t1 = datetime.combine(hasta + timedelta(days=1), time(0), HORA_ARG)
    filas = c._leer(f"""SELECT {CAMPOS} FROM alerta_smn
                        WHERE COALESCE(onset, sent) < %s AND COALESCE(expires, sent + interval '1 day') >= %s
                           OR sent BETWEEN %s AND %s
                        ORDER BY sent DESC, identifier""", (t1, t0, t0, t1))
    # Para saber si una fue reemplazada o cancelada hay que ver también las posteriores.
    refs = c._leer("""SELECT identifier, msg_type, referencias, sent, onset, expires FROM alerta_smn
                      WHERE sent >= %s AND referencias <> '[]'::jsonb""", (t0 - timedelta(days=3),))
    al.estados(filas + [{**r, "_solo_ref": True} for r in refs])
    ult = c._leer("SELECT max(capturado) AS u, count(*) AS n FROM alerta_smn")[0]
    return {"alertas": filas, "desde": desde, "hasta": hasta, "ultima_captura": ult["u"], "total_guardadas": ult["n"]}


def _una(id):
    if not _existe():
        raise HTTPException(404, "No existe")
    filas = c._leer(f"SELECT {CAMPOS} FROM alerta_smn WHERE id = %s", (id,))
    if not filas:
        raise HTTPException(404, "No existe")
    return filas[0]


@router.get("/api/yo/alertas-smn/{id}/analisis")
def analisis(request: Request, id: int):
    from .app import ARCHIVO_DIR
    c.requiere_usuario(request)
    a = _una(id)
    with c._pools["l"].connection() as conn:
        r = al.analizar(conn, a, ARCHIVO_DIR)
    return {"alerta": a, "analisis": r}


@router.get("/api/yo/alertas-smn/{id}/xml")
def xml(request: Request, id: int):
    c.requiere_usuario(request)
    _una(id)
    x = c._leer("SELECT xml, identifier FROM alerta_smn WHERE id = %s", (id,))[0]
    nombre = x["identifier"].replace(":", "_")
    return Response(x["xml"], media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="{nombre}.xml"'})
