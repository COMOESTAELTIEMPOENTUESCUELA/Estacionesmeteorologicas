"""
Arma app/meteo/web/static/placa/mapa_provincia.json: el contorno de la
provincia de Buenos Aires (con CABA) y de lo que la rodea, para el mapa de la
reunión sinóptica (pronóstico publicado de todas las ciudades a la vez).

Sale de Natural Earth (dominio público, escala 1:10 millones), simplificado a
~1,5 km y con 3 decimales: pesa unos pocos KB. Se corre UNA vez en una compu
con cartopy (no hace falta en el servidor):

    python scripts/mapa_provincia.py
"""
import json
from pathlib import Path

import cartopy.io.shapereader as shp
from shapely.geometry import box

EXTENSION = (-71.0, -49.0, -44.0, -30.0)          # lon mín, lon máx, lat mín, lat máx (una pantalla 16:10 ve mucho a los costados)
SALIDA = Path(__file__).resolve().parent.parent / "app/meteo/web/static/placa/mapa_provincia.json"


def anillos(g):
    g = g.intersection(box(EXTENSION[0], EXTENSION[2], EXTENSION[1], EXTENSION[3])).simplify(0.015)
    polis = [g] if g.geom_type == "Polygon" else [p for p in getattr(g, "geoms", []) if p.geom_type == "Polygon"]
    return [[[round(x, 3), round(y, 3)] for x, y in a.coords] for p in polis for a in [p.exterior, *p.interiors] if len(a.coords) > 3]


prov = shp.Reader(shp.natural_earth(resolution="10m", category="cultural", name="admin_1_states_provinces"))
# (nombre, país): hay un "Río Negro" en Argentina y otro en Uruguay
geo = {(r.attributes["name"], r.attributes["adm0_a3"]): r.geometry for r in prov.records()
       if r.attributes.get("adm0_a3") in ("ARG", "URY")}
pba = geo["Buenos Aires", "ARG"].union(geo["Ciudad de Buenos Aires", "ARG"])
vecinas = [a for k, g in geo.items() if k[0] not in ("Buenos Aires", "Ciudad de Buenos Aires") for a in anillos(g)]
SALIDA.write_text(json.dumps({"fuente": "Natural Earth 1:10m (dominio público)", "extension": EXTENSION,
                              "provincia": anillos(pba), "vecinas": vecinas}, separators=(",", ":")), encoding="utf-8")
print(SALIDA, SALIDA.stat().st_size // 1024, "KB")
