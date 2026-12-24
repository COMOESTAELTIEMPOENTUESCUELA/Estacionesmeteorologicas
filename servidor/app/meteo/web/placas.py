"""
Archivo de placas del pronóstico: buscar por ciudad y fecha y ver, de cada
pronóstico guardado,
- la placa REDIBUJADA (placa.html, con el JSON de la emisión: no ocupa lugar,
  sale para todo lo que está en la base, también lo recuperado de imagen), y
- la imagen ORIGINAL, si se subió (tabla placa_imagen): la que se mandó al
  grupo, tal cual, para comparar o como constancia de lo publicado.

Lo ve cualquiera del grupo con sesión. Las originales se suben con:

    docker compose exec -T web python -m meteo.web.placas importar - < placas.zip

El .zip trae imágenes con nombre  Ciudad_AAAA-MM-DD_pN.jpg  (N = página:
1 para los días 1 y 2, 2 para los días 3 y 4; en la ciudad, "_" = espacio,
ej. La_Plata_2026-07-19_p1.jpg). Repetir la carga no duplica nada.
"""
import argparse
import hashlib
import io
import re
import sys
import zipfile
from datetime import date, timedelta
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from . import cuentas as c

router = APIRouter()
SQL = Path(__file__).parent / "placas.sql"
NOMBRE = re.compile(r"^(?P<ciudad>.+)_(?P<fecha>\d{4}-\d{2}-\d{2})_p(?P<pagina>[1-9])\.(?P<ext>jpe?g|png|webp)$", re.I)
TIPOS = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
MAX_IMAGEN = 8_000_000
MAX_DIAS = 400


@router.get("/api/yo/placas")
def listar(request: Request, ciudad: str = "", desde: date | None = None, hasta: date | None = None):
    """Un renglón por (ciudad, fecha de emisión): la última versión de la
    emisión (para redibujar) y las páginas originales que haya."""
    c.requiere_usuario(request)
    hasta = hasta or date.today() + timedelta(days=1)
    desde = desde or hasta - timedelta(days=60)
    if desde > hasta or (hasta - desde).days > MAX_DIAS:
        raise HTTPException(400, f"Rango de fechas inválido (máximo {MAX_DIAS} días)")
    emisiones = c._leer("""
        SELECT DISTINCT ON (ciudad, fecha_pronostico) id, ciudad, fecha_pronostico, hora_emision,
               publicado_por, contenido ->> 'origen' AS origen,
               count(*) OVER (PARTITION BY ciudad, fecha_pronostico) AS versiones
        FROM pronostico_emision
        WHERE fecha_pronostico BETWEEN %s AND %s AND (%s = '' OR ciudad = %s)
        ORDER BY ciudad, fecha_pronostico, capturado DESC""", (desde, hasta, ciudad, ciudad))
    try:
        imagenes = c._leer("""
            SELECT id, ciudad, fecha_pronostico, pagina, origen FROM placa_imagen
            WHERE fecha_pronostico BETWEEN %s AND %s AND (%s = '' OR ciudad = %s)
            ORDER BY pagina, id""", (desde, hasta, ciudad, ciudad))
    except Exception:            # todavía sin la tabla: solo las redibujadas
        imagenes = []
    filas = {(e["ciudad"], e["fecha_pronostico"]): {
        "ciudad": e["ciudad"], "fecha": e["fecha_pronostico"], "hora": str(e["hora_emision"] or "")[:5] or None,
        "firma": e["publicado_por"], "origen": e["origen"], "versiones": e["versiones"],
        "objeto": f"emision|{e['id']}", "originales": []} for e in emisiones}
    for i in imagenes:
        f = filas.setdefault((i["ciudad"], i["fecha_pronostico"]), {
            "ciudad": i["ciudad"], "fecha": i["fecha_pronostico"], "hora": None, "firma": None,
            "origen": None, "versiones": 0, "objeto": None, "originales": []})
        f["originales"].append({"id": i["id"], "pagina": i["pagina"], "origen": i["origen"]})
    ciudades = [r["ciudad"] for r in c._leer("SELECT DISTINCT ciudad FROM pronostico_emision ORDER BY ciudad")]
    return {"desde": desde, "hasta": hasta, "ciudades": ciudades,
            "placas": sorted(filas.values(), key=lambda f: (f["fecha"], f["ciudad"] != "La Plata", f["ciudad"]), reverse=True)}


@router.get("/api/yo/placas/original/{id}")
def original(request: Request, id: int):
    c.requiere_usuario(request)
    filas = c._leer("SELECT tipo, datos FROM placa_imagen WHERE id = %s", (id,))
    if not filas:
        raise HTTPException(404, "No existe esa imagen")
    return Response(bytes(filas[0]["datos"]), media_type=filas[0]["tipo"],
                    headers={"Cache-Control": "private, max-age=86400"})


def emision_por_id(objeto):
    """'emision|123' -> el JSON de esa emisión (lo usa la placa redibujada)."""
    try:
        id_ = int(objeto.split("|", 1)[1])
    except (IndexError, ValueError):
        raise HTTPException(400, "objeto inválido")
    filas = c._leer("SELECT contenido FROM pronostico_emision WHERE id = %s", (id_,))
    if not filas:
        raise HTTPException(404, "No existe ese pronóstico")
    return dict(filas[0]["contenido"])


# ---------------------------------------------------------------------------
def leer_zip(contenido):
    """Bytes de un .zip -> ([(ciudad, fecha, página, tipo, bytes, nombre)], [nombres que no se entendieron])."""
    buenas, malas = [], []
    with zipfile.ZipFile(io.BytesIO(contenido)) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            nombre = Path(info.filename).name
            m = NOMBRE.match(nombre)
            if not m or info.file_size > MAX_IMAGEN:
                malas.append(nombre)
                continue
            try:
                fecha = date.fromisoformat(m["fecha"])
            except ValueError:
                malas.append(nombre)
                continue
            datos = z.read(info)
            if not es_imagen(datos):
                malas.append(nombre)
                continue
            buenas.append((m["ciudad"].replace("_", " ").strip(), fecha, int(m["pagina"]),
                           TIPOS[m["ext"].lower()], datos, nombre))
    return buenas, malas


def es_imagen(datos):
    from PIL import Image, UnidentifiedImageError
    try:
        Image.open(io.BytesIO(datos)).verify()
        return True
    except (UnidentifiedImageError, OSError, SyntaxError):
        return False


def importar(conn, contenido, origen):
    buenas, malas = leer_zip(contenido)
    conn.execute(SQL.read_text(encoding="utf-8"))
    nuevas = 0
    for ciudad, fecha, pagina, tipo, datos, nombre in buenas:
        r = conn.execute("""INSERT INTO placa_imagen (ciudad, fecha_pronostico, pagina, tipo, datos, huella, origen, archivo)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (huella) DO NOTHING RETURNING id""",
                         (ciudad, fecha, pagina, tipo, datos, hashlib.sha256(datos).hexdigest(), origen, nombre)).fetchone()
        nuevas += bool(r)
    sin_pronostico = sorted({f"{ci} {f}" for ci, f, *_ in buenas if not conn.execute(
        "SELECT 1 FROM pronostico_emision WHERE ciudad = %s AND fecha_pronostico = %s", (ci, f)).fetchone()})
    conn.commit()
    return {"leidas": len(buenas), "nuevas": nuevas, "malas": malas, "sin_pronostico": sin_pronostico}


def main(argv=None):
    """docker compose exec -T web python -m meteo.web.placas importar - < placas.zip [--origen "imagen WhatsApp"]"""
    import os

    import psycopg
    ap = argparse.ArgumentParser(prog="python -m meteo.web.placas", description=main.__doc__)
    ap.add_argument("comando", choices=["importar"])
    ap.add_argument("archivo", help="el .zip, o - para leerlo de la entrada")
    ap.add_argument("--origen", default="imagen WhatsApp")
    a = ap.parse_args(argv)
    contenido = sys.stdin.buffer.read() if a.archivo == "-" else Path(a.archivo).read_bytes()
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        r = importar(conn, contenido, a.origen)
    print(f"{r['leidas']} imágenes leídas: {r['nuevas']} nuevas, {r['leidas'] - r['nuevas']} ya estaban.")
    if r["malas"]:
        print("No se cargaron (el nombre no es Ciudad_AAAA-MM-DD_pN.jpg, o no es una imagen):")
        print("\n".join("  " + n for n in r["malas"]))
    if r["sin_pronostico"]:
        print("Ojo: estas no tienen pronóstico en la base (se guardan igual; ¿la fecha o la ciudad están bien escritas?):")
        print("\n".join("  " + n for n in r["sin_pronostico"]))


if __name__ == "__main__":
    main()
