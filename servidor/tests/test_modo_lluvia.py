"""Modo lluvia (app/meteo/ingesta/modo_lluvia.py): con lluvia en La Plata,
las EMAs se piden más seguido; y el loop rápido no espera al lento."""
from datetime import datetime, timedelta, timezone

import pytest

from meteo.ingesta import tareas
from meteo.ingesta.modo_lluvia import ModoLluvia

T0 = datetime(2026, 12, 10, 15, tzinfo=timezone.utc)
ESTACIONES = [
    {"id": "prueba_facultad", "lat": -34.907, "lon": -57.932},
    {"id": "prueba_city_bell", "lat": -34.878, "lon": -58.051},
    {"id": "prueba_bavio", "lat": -35.025, "lon": -57.753},    # ~21 km: entra
    {"id": "prueba_junin", "lat": -34.55, "lon": -60.92},      # lejos: no cuenta
    {"id": "prueba_sin_lugar"},
]


def test_zona_de_la_plata():
    assert ModoLluvia({}, ESTACIONES).ids == ["prueba_bavio", "prueba_city_bell", "prueba_facultad"]


def test_empieza_con_tres_sigue_con_una_y_termina_sin_lluvia():
    m = ModoLluvia({"sostener_min": 60}, ESTACIONES)
    assert m.frecuencia("thingspeak", 15) == 15
    assert not m.decidir(2, T0)                     # dos solas no alcanzan
    assert m.decidir(3, T0 + timedelta(minutes=2))
    assert m.frecuencia("thingspeak", 15) == 5 and m.frecuencia("municipio_lp", 60) == 10
    assert m.frecuencia("ogimet", 60) == 60         # lo que no es de EMAs no cambia
    assert m.frecuencia("davis", 3) == 3            # nunca más lento que lo normal
    assert m.decidir(1, T0 + timedelta(minutes=30))  # con una alcanza para seguir
    assert m.decidir(0, T0 + timedelta(minutes=89))  # todavía no pasó 1 h sin lluvia
    assert not m.decidir(0, T0 + timedelta(minutes=90))
    assert m.frecuencia("thingspeak", 15) == 15
    assert not m.decidir(1, T0 + timedelta(minutes=95))   # para volver hacen falta 3 otra vez


class _Conn:
    """Lo mínimo de psycopg que usa contar()."""
    def __init__(self, n):
        self.n, self.consultas = n, []

    def cursor(self):
        conn = self

        class C:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def execute(self, sql, params): conn.consultas.append(params)
            def fetchone(self): return (conn.n,)
        return C()

    def commit(self): pass
    def rollback(self): pass


def test_actualizar_consulta_cada_dos_minutos():
    m = ModoLluvia({}, ESTACIONES)
    c = _Conn(3)
    assert m.actualizar(c, T0)
    ids, desde, hasta = c.consultas[0]
    assert ids == m.ids and hasta - desde == timedelta(minutes=30)
    m.actualizar(c, T0 + timedelta(minutes=1))
    assert len(c.consultas) == 1                    # todavía no
    m.actualizar(c, T0 + timedelta(minutes=2))
    assert len(c.consultas) == 2


@pytest.fixture
def conn():
    import os

    from meteo.ingesta import db
    dsn = os.environ.get("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("sin TEST_DATABASE_URL")
    c = db.conectar(dsn)
    ids = [e["id"] for e in ESTACIONES]
    borrar = lambda: (c.execute("DELETE FROM observacion WHERE estacion_id = ANY(%s)", (ids,)),
                      c.execute("DELETE FROM estacion WHERE id = ANY(%s)", (ids,)), c.commit())
    borrar()
    yield c
    c.rollback()
    borrar()
    c.close()


def test_cuenta_en_la_base(conn):
    """La consulta de verdad: lluvia > 0, en la ventana, sin datos malos."""
    with conn.cursor() as cur:
        for e in ESTACIONES[:4]:
            cur.execute("""INSERT INTO estacion (id, nombre, tipo, red, fuente, lat, lon) VALUES (%s, %s, 'ema', 'prueba', 'manual', %s, %s)
                           ON CONFLICT (id) DO NOTHING""", (e["id"], e["id"], e["lat"], e["lon"]))
        filas = [("prueba_facultad", "precip", 0.2, 1, 10), ("prueba_city_bell", "intens_precip", 3.0, 1, 5),
                 ("prueba_bavio", "precip", 0.0, 1, 5),          # cero: no llueve
                 ("prueba_junin", "precip", 5.0, 1, 5),          # fuera de la zona
                 ("prueba_bavio", "precip", 1.0, 4, 6),          # dato malo (qc 4)
                 ("prueba_city_bell", "precip", 1.0, 1, 50)]     # fuera de la ventana de 30 min
        for est, var, valor, qc, hace in filas:
            cur.execute("INSERT INTO observacion (ts, estacion_id, variable, valor, qc) VALUES (%s, %s, %s, %s, %s) "
                        "ON CONFLICT DO NOTHING", (T0 - timedelta(minutes=hace), est, var, valor, qc))
    conn.commit()
    assert ModoLluvia({}, ESTACIONES).contar(conn, T0) == 2


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")  # el hilo termina con el StopIteration del test
def test_el_loop_rapido_no_espera_al_lento(monkeypatch):
    """Las EMAs se piden desde otro hilo: una tarea lenta no las frena."""
    import threading
    corridas, listo = [], threading.Event()

    def correr(self, tarea, *a, **k):
        corridas.append((threading.current_thread().name, tarea))
        if tarea == "ogimet":
            listo.wait(5)                           # "tarda" hasta que corrió thingspeak
        if tarea == "thingspeak":
            listo.set()

    monkeypatch.setattr(tareas.Ingesta, "correr", correr)
    monkeypatch.setattr(tareas.Ingesta, "asegurar_conexion", lambda self: None)
    monkeypatch.setattr(tareas, "iniciar_guardian", lambda *a: None)
    monkeypatch.setattr(tareas.ModoLluvia, "actualizar", lambda self, conn: False)
    monkeypatch.setattr(tareas.time, "sleep", lambda s: (_ for _ in ()).throw(StopIteration))
    ing = tareas.Ingesta({"frecuencias_min": {"ogimet": 60, "thingspeak": 15}, "estaciones": []}, None)
    with pytest.raises(StopIteration):
        ing.para_siempre()
    assert listo.is_set()
    assert ("rapidas", "thingspeak") in corridas and ("MainThread", "ogimet") in corridas
    assert ("MainThread", "thingspeak") not in corridas
