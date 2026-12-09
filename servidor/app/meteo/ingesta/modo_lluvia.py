"""
Modo lluvia: cuando llueve en La Plata, las estaciones con pluviómetro se
consultan más seguido (cada 5-10 min en vez de cada 15-60).

Cómo decide (configuración `modo_lluvia` en estaciones.yaml):

- EMPIEZA cuando al menos `estaciones_para_empezar` estaciones distintas
  (3 por omisión) a menos de `radio_km` del centro registraron lluvia
  (precip > 0 o intensidad > 0) en los últimos `ventana_min` minutos. Con
  una sola, puede ser un pluviómetro que falla o alguien que lo regó: con
  tres, es lluvia de verdad.
- SIGUE mientras al menos UNA estación de la zona siga marcando lluvia
  (histéresis: no prende y apaga en cada chaparrón).
- TERMINA cuando pasan `sostener_min` minutos sin ninguna.

Cada cuánto se consulta en modo lluvia lo dice `frecuencias_min`: solo baja
las frecuencias normales, nunca las sube. El límite real lo pone cada
fuente: no tiene sentido pedir más seguido de lo que la estación manda datos,
y Wunderground tiene un tope diario de pedidos.
"""
import logging
import math
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

POR_OMISION = {
    "centro": [-34.921, -57.954],          # Plaza Moreno
    "radio_km": 25,
    "estaciones_para_empezar": 3,
    "ventana_min": 30,
    "sostener_min": 60,
    "revisar_min": 2,
    "frecuencias_min": {"thingspeak": 5, "davis": 5, "wunderground": 10, "municipio_lp": 10},
}


def distancia_km(lat1, lon1, lat2, lon2):
    f1, f2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((f2 - f1) / 2) ** 2 + math.cos(f1) * math.cos(f2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


class ModoLluvia:
    def __init__(self, cfg, estaciones):
        c = {**POR_OMISION, **(cfg or {})}
        self.cfg = c
        self.frecuencias = dict(c["frecuencias_min"])
        lat0, lon0 = c["centro"]
        # Todas las estaciones de la zona, de cualquier red (también las inactivas:
        # no molestan y si se reactivan ya cuentan).
        self.ids = sorted(e["id"] for e in estaciones
                          if e.get("lat") is not None and e.get("lon") is not None
                          and distancia_km(lat0, lon0, e["lat"], e["lon"]) <= c["radio_km"])
        self.activo = False
        self.ultima_lluvia = None
        self.proxima_revision = None

    def frecuencia(self, tarea, minutos):
        """Los minutos entre consultas de una tarea, según el modo."""
        if self.activo and tarea in self.frecuencias:
            return min(minutos, self.frecuencias[tarea])
        return minutos

    def decidir(self, con_lluvia, ahora):
        """con_lluvia: cuántas estaciones de la zona registraron lluvia en la
        ventana. Cambia el estado y devuelve si hay modo lluvia."""
        if con_lluvia >= (1 if self.activo else self.cfg["estaciones_para_empezar"]):
            self.ultima_lluvia = ahora
            if not self.activo:
                self.activo = True
                log.info("Modo lluvia: %d estaciones de La Plata con lluvia; se consulta más seguido (%s)",
                         con_lluvia, ", ".join(f"{t} cada {m} min" for t, m in self.frecuencias.items()))
        elif self.activo and ahora - self.ultima_lluvia >= timedelta(minutes=self.cfg["sostener_min"]):
            self.activo = False
            log.info("Fin del modo lluvia: %d min sin lluvia en La Plata; frecuencias normales",
                     self.cfg["sostener_min"])
        return self.activo

    def contar(self, conn, ahora):
        """Estaciones de la zona con lluvia en los últimos `ventana_min` minutos."""
        if not self.ids:
            return 0
        with conn.cursor() as cur:
            cur.execute("""
                SELECT count(DISTINCT estacion_id) FROM observacion
                WHERE estacion_id = ANY(%s) AND variable IN ('precip', 'intens_precip')
                  AND valor > 0 AND qc <> 4 AND ts > %s AND ts <= %s""",
                        (self.ids, ahora - timedelta(minutes=self.cfg["ventana_min"]), ahora))
            n = cur.fetchone()[0]
        conn.commit()               # no dejar la transacción abierta
        return n

    def actualizar(self, conn, ahora=None):
        """Se llama en cada vuelta del loop; consulta la base cada `revisar_min`."""
        ahora = ahora or datetime.now(timezone.utc)
        if self.proxima_revision is None or ahora >= self.proxima_revision:
            self.proxima_revision = ahora + timedelta(minutes=self.cfg["revisar_min"])
            try:
                self.decidir(self.contar(conn, ahora), ahora)
            except Exception as ex:
                log.warning("Modo lluvia: no se pudo revisar (%s)", str(ex)[:200])
                try:
                    conn.rollback()
                except Exception:
                    pass
        return self.activo
