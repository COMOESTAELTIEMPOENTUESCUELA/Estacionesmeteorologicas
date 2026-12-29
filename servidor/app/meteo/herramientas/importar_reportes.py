"""
Importación ÚNICA de la pestaña "Pendientes" de la planilla de reportes.

Lo publicado (pestaña gid=0: Histórico + aprobados) ya lo copia la ingesta
cada 30 min. Lo que falta para que el servidor tenga TODO es lo que nunca se
publicó: lo pendiente, lo dudoso y lo rechazado. Cada uno entra con su estado,
así que nada que no se aprobó aparece en la página.

Se corre en el servidor (primero para ver qué haría, después de verdad):

    docker compose exec ingesta python -m meteo.herramientas.importar_reportes --probar
    docker compose exec ingesta python -m meteo.herramientas.importar_reportes

Se puede correr más de una vez: un reporte que ya está (misma huella) no se
duplica; solo se le actualiza el estado si nadie lo revisó en la plataforma.
"""
import argparse
import collections
import os

from ..ingesta import db
from ..ingesta.base import sesion_http
from ..ingesta.fuentes import comunidad
from ..ingesta.tareas import cargar_config


def main(argv=None):
    p = argparse.ArgumentParser(description="Importa la pestaña Pendientes de la planilla de reportes.")
    p.add_argument("--pestana", default="Pendientes")
    p.add_argument("--probar", action="store_true", help="solo contar, sin guardar")
    p.add_argument("--config", default=os.environ.get("ESTACIONES_CONFIG", "/config/estaciones.yaml"))
    a = p.parse_args(argv)
    cfg = cargar_config(a.config)["comunidad"]
    reportes = comunidad.traer(cfg, sesion_http(), pestana=a.pestana)
    por_estado = collections.Counter(r["estado"] for r in reportes)
    print(f"Pestaña «{a.pestana}»: {len(reportes)} reportes · "
          + ", ".join(f"{e}: {n}" for e, n in sorted(por_estado.items())))
    if a.probar:
        print("(--probar: no se guardó nada)")
        return
    conn = db.conectar()
    n = comunidad.guardar(conn, reportes, comunidad.SQL_PENDIENTES)
    print(f"Listo: {n} filas nuevas o actualizadas.")


if __name__ == "__main__":
    main()
