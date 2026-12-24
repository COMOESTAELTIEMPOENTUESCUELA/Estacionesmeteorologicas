"""
Pronósticos recuperados de las IMÁGENES que se mandaron al grupo de WhatsApp.

Son días en que el pronóstico se publicó como imagen pero no quedó en la
página (y por eso el servidor no lo capturó ni está en la hoja). Alguien
los leyó de las imágenes y los pasó al mismo formato del formulario.

- Una emisión por línea (JSON), en el formato del formulario.
- Se marcan con origen "imagen WhatsApp", para que en Verificación se
  puedan dejar afuera (pueden tener algún error de lectura).
- Si para esa ciudad y fecha YA hay un pronóstico de otro origen, el
  recuperado no se carga: manda el que se publicó en la página.
- La hora de publicación es la "hora de emisión" que dice la imagen.
"""
import json
from datetime import datetime, timedelta, timezone

from . import pronosticos

ORIGEN = "imagen WhatsApp"
HORA_ARG = timezone(timedelta(hours=-3))


def leer(texto):
    return [json.loads(l) for l in texto.splitlines() if l.strip()]


def importar(conn, texto):
    emisiones, extras, salteadas = [], [], []
    with conn.cursor() as cur:
        for p in leer(texto):
            p.pop("team_password", None)
            cur.execute("""SELECT count(*) FROM pronostico_emision
                           WHERE ciudad = %s AND fecha_pronostico = %s
                             AND contenido ->> 'origen' IS DISTINCT FROM %s""",
                        (p["city"], p["forecast_date"], ORIGEN))
            if cur.fetchone()[0]:
                salteadas.append(f"{p['city']} {p['forecast_date']}")
                continue
            hh, mm = (int(x) for x in p["emission_time"].split(":")[:2])
            y, m, d = (int(x) for x in p["forecast_date"].split("-"))
            ts = datetime(y, m, d, hh, mm, tzinfo=HORA_ARG)
            emisiones.append(p)
            extras.append({"origen": ORIGEN, "publicado_el": [p["forecast_date"]],
                           "publicado_ts": ts.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
                           "capturado": ts})
    nuevas = pronosticos.guardar(conn, emisiones, extras)
    return {"leidas": len(emisiones) + len(salteadas), "nuevas": nuevas,
            "ya_estaban": len(emisiones) - nuevas, "salteadas": salteadas}
