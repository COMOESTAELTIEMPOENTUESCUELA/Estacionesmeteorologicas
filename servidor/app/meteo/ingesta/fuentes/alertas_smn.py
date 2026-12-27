"""
Recolector de las alertas del SMN (CAP). Ver meteo/alertas_smn.py.

Cada vuelta lee la lista de avisos vigentes y el RSS de los de corto plazo,
y baja SOLO los XML que todavía no están guardados (de a uno, con una pausa
corta: son pocos y chicos). Cada mensaje se guarda una vez, por su identifier.
"""
import logging
import time

from psycopg.types.json import Jsonb

from ...alertas_smn import ESQUEMA, LISTA, RSS_CORTO_PLAZO, enlaces, leer_cap

log = logging.getLogger(__name__)
PAUSA_S = 0.3
FUENTES = ((LISTA, "alerta"), (RSS_CORTO_PLAZO, "corto_plazo"))


def guardar(conn, a, url, tipo, xml):
    return conn.execute("""
        INSERT INTO alerta_smn (identifier, url, tipo, sent, msg_type, referencias, evento, severidad, urgencia, certeza,
                                nivel, onset, expires, titulo, descripcion, instruccion, areas, caja, xml)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (identifier) DO NOTHING""",
        (a["identifier"], url, tipo, a["sent"], a["msg_type"], Jsonb(a["referencias"]), a["evento"], a["severidad"],
         a["urgencia"], a["certeza"], a["nivel"], a["onset"], a["expires"], a["titulo"], a["descripcion"],
         a["instruccion"], Jsonb(a["areas"]), Jsonb(a["caja"]) if a["caja"] else None, xml)).rowcount


def correr(conn, sesion, pausa=PAUSA_S):
    """Devuelve {"listadas", "nuevas", "errores"}."""
    conn.execute(ESQUEMA)
    conn.commit()
    urls = {}
    for fuente, tipo in FUENTES:
        try:
            r = sesion.get(fuente, timeout=30)
            r.raise_for_status()
        except Exception as ex:
            log.warning("alertas SMN: no se pudo leer %s: %s", fuente, str(ex)[:200])
            continue
        for u in enlaces(r.text):
            urls.setdefault(u, tipo)
    ya = {f[0] for f in conn.execute("SELECT url FROM alerta_smn WHERE url = ANY(%s)", (list(urls),))}
    nuevas, errores = 0, 0
    for url, tipo in urls.items():
        if url in ya:
            continue
        try:
            r = sesion.get(url, timeout=30)
            r.raise_for_status()
            a = leer_cap(r.content)
            nuevas += guardar(conn, a, url, tipo, r.content.decode("utf-8", "replace"))
            conn.commit()
        except Exception as ex:
            conn.rollback()
            errores += 1
            log.warning("alertas SMN: %s: %s", url.rsplit("/", 1)[-1], str(ex)[:200])
        time.sleep(pausa)
    return {"listadas": len(urls), "nuevas": nuevas, "errores": errores}
