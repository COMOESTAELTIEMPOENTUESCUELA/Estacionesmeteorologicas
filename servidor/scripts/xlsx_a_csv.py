#!/usr/bin/env python3
"""Una pestaña de un .xlsx -> CSV (por la salida estándar), sin instalar nada.

Para importar el historial de pronósticos desde la planilla bajada entera
(Archivo → Descargar → Microsoft Excel):

    python3 scripts/xlsx_a_csv.py "Datos pagina.xlsx" Pronosticos > Pronosticos.csv

Un .xlsx es un ZIP con XML adentro: el libro (qué pestañas hay y en qué
archivo está cada una), los textos compartidos (cada texto se guarda una sola
vez y las celdas lo referencian por número) y una hoja por pestaña.

Fechas: Excel las guarda como NÚMERO de días desde el 30/12/1899 (la parte
decimal es la hora), en la hora de la planilla. Las columnas que terminan en
_guardado, timestamp o fecha_hora se pasan a texto ISO con la zona de la
planilla (--zona, por defecto -03:00, Argentina), que es lo que espera
`importar-pronosticos`.
"""
import argparse
import csv
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
      "rel": "http://schemas.openxmlformats.org/package/2006/relationships"}
COLUMNAS_FECHA_HORA = re.compile(r"(timestamp|_guardado$|fecha_hora)", re.I)
EPOCA = datetime(1899, 12, 30)


def _col(ref):
    """'AB12' -> 27 (columna desde 0)."""
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group():
        n = n * 26 + ord(ch) - 64
    return n - 1


def _texto(nodo):
    """Texto de un <si> o <is>: puede venir partido en varios <t> (formato)."""
    return "".join(t.text or "" for t in nodo.iter(f"{{{NS['m']}}}t"))


def hojas(z):
    """{nombre de pestaña: ruta del XML dentro del ZIP}."""
    libro = ET.fromstring(z.read("xl/workbook.xml"))
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    destino = {r.get("Id"): r.get("Target") for r in rels.findall("rel:Relationship", NS)}
    salida = {}
    for h in libro.find("m:sheets", NS):
        t = destino[h.get(f"{{{NS['r']}}}id")].lstrip("/")
        salida[h.get("name")] = t if t.startswith("xl/") else "xl/" + t
    return salida


def filas(z, ruta):
    compartidos = []
    if "xl/sharedStrings.xml" in z.namelist():
        compartidos = [_texto(si) for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS)]
    hoja = ET.fromstring(z.read(ruta))
    for fila in hoja.iter(f"{{{NS['m']}}}row"):
        valores = {}
        for c in fila.findall("m:c", NS):
            tipo, v = c.get("t"), c.find("m:v", NS)
            if tipo == "s":
                x = compartidos[int(v.text)] if v is not None else ""
            elif tipo == "inlineStr":
                x = _texto(c.find("m:is", NS))
            elif v is None:
                x = ""
            elif tipo in ("str", "e"):
                x = v.text or ""
            elif tipo == "b":
                x = "TRUE" if v.text == "1" else "FALSE"
            else:
                x = float(v.text)                  # número (o fecha: se decide por la columna)
            valores[_col(c.get("r"))] = x
        if valores:
            yield [valores.get(i, "") for i in range(max(valores) + 1)]


def a_texto(x, es_fecha, zona):
    if isinstance(x, float):
        if es_fecha:
            return (EPOCA + timedelta(days=x)).replace(microsecond=0, tzinfo=zona).isoformat()
        return str(int(x)) if x.is_integer() else repr(x)
    return x


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("xlsx")
    ap.add_argument("pestana", nargs="?", help="nombre de la pestaña (sin esto: lista las que hay)")
    ap.add_argument("--zona", default="-03:00", help="zona horaria de la planilla (por defecto -03:00)")
    a = ap.parse_args(argv)
    hh, mm = (int(x) for x in a.zona.replace("+", "").split(":"))
    signo = -1 if a.zona.startswith("-") else 1
    zona = timezone(signo * timedelta(hours=abs(hh), minutes=mm))
    with zipfile.ZipFile(a.xlsx) as z:
        disponibles = hojas(z)
        if not a.pestana or a.pestana not in disponibles:
            if a.pestana:
                print(f"No hay una pestaña «{a.pestana}».", file=sys.stderr)
            print("Pestañas: " + ", ".join(disponibles), file=sys.stderr)
            return 1
        datos = filas(z, disponibles[a.pestana])
        encabezado = [str(a_texto(x, False, zona)) for x in next(datos, [])]
        fechas = [bool(COLUMNAS_FECHA_HORA.search(h)) for h in encabezado]
        w = csv.writer(sys.stdout)
        w.writerow(encabezado)
        n = 0
        for f in datos:
            w.writerow([a_texto(x, i < len(fechas) and fechas[i], zona) for i, x in enumerate(f)])
            n += 1
    print(f"{n} filas de «{a.pestana}».", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
