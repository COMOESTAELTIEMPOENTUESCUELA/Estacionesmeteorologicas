"""
Latido: para que el perro guardián de la ingesta (tareas.iniciar_guardian)
sepa que una tarea LARGA sigue avanzando.

El guardián reinicia el proceso si pasan 30 min sin que termine ninguna tarea
(algo quedó colgado). Pero hay tareas que tardan más que eso sin estar
colgadas: dibujar las cartas de una corrida del GFS (33 plazos x 5 cartas,
~30-35 min). Esas llaman a latir() cada vez que terminan un paso (un plazo):
mientras sigan latiendo, el guardián no las corta; si un paso se cuelga de
verdad, deja de latir y a los 30 min se reinicia como siempre.
"""
import time

_ultimo = time.time()


def latir():
    """Avisar que se terminó un paso de una tarea larga."""
    global _ultimo
    _ultimo = time.time()


def ultimo():
    """Cuándo fue el último latido (segundos, como time.time())."""
    return _ultimo
