"""Verificación para coordinadores y admin: todos los pronósticos del grupo
celda por celda (tabla y CSV), una emisión completa, y la pestaña entera
también en la copia pública (con sesión de coordinador)."""
import json

import pytest

from test_cuentas import DSN, cuentas, ingresar  # noqa: F401  (fixture)

pytestmark = pytest.mark.skipif(not DSN, reason="sin TEST_DATABASE_URL")


def _emision(conn, huella, quien, cuando, tmax, correccion=False):
    cont = {"city": "Tandil", "forecast_date": "2026-11-02", "emission_time": "08:00", "publicado_por": quien,
            "team_password": "NO-SALE", "comentario": "ojo con el frente",
            "daily_forecasts": [{"date": "2026-11-03", "temp_min": 9, "temp_max": tmax, "period_forecasts": [
                {"period": "mañana", "sky_condition": "despejado", "wind_direction": "norte", "clave_secreta": "NO-SALE"},
                {"period": "tarde", "sky_condition": "tormentas", "precipitation_probability": 70}]}]}
    r = conn.execute("""INSERT INTO pronostico_emision (ciudad, fecha_pronostico, hora_emision, publicado_por, es_correccion, contenido, huella, capturado)
                        VALUES ('Tandil', '2026-11-02', '08:00', %s, %s, %s, %s, %s) RETURNING id""",
                     (quien, correccion, json.dumps(cont), huella, cuando)).fetchone()
    conn.execute("""INSERT INTO pronostico_dia (emision_id, fecha, plazo_dias, temp_min, temp_max, periodos)
                    VALUES (%s, '2026-11-03', 1, 9, %s, %s)""", (r["id"], tmax, json.dumps(cont["daily_forecasts"][0]["period_forecasts"])))
    return r["id"]


def test_todos_los_pronosticos(cliente, cuentas, monkeypatch):  # noqa: F811
    from meteo.web import app as web
    m = cuentas
    with m._pools["e"].connection() as conn:
        conn.execute("DELETE FROM pronostico_emision WHERE huella LIKE 'todos-%'")
        e1 = _emision(conn, "todos-1", "Ana", "2026-11-02 11:00Z", 20)
        _emision(conn, "todos-2", "Ana", "2026-11-02 12:00Z", 22, correccion=True)
        conn.commit()
    try:
        q = {"desde": "2026-11-01", "hasta": "2026-11-05", "ciudad": "Tandil"}
        cliente.cookies.clear()
        assert cliente.get("/api/yo/pronosticos/todos", params=q).status_code == 401
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")                     # pronosticador: no
        assert cliente.get("/api/yo/pronosticos/todos", params=q).status_code == 403
        assert cliente.get(f"/api/yo/pronosticos/emision/{e1}").status_code == 403
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "coord@gmail.com")
        d = cliente.get("/api/yo/pronosticos/todos", params=q).json()
        # Final: solo la corrección (22), una fila por período, con todos sus campos.
        assert [(f["tmax_urbana"], f["periodo"]) for f in d["filas"]] == [(22, "mañana"), (22, "tarde")]
        assert {"sky_condition", "wind_direction", "precipitation_probability", "emision_comentario"} <= set(d["columnas"])
        assert d["filas"][1]["precipitation_probability"] == 70 and d["filas"][0]["emision_comentario"] == "ojo con el frente"
        assert "NO-SALE" not in json.dumps(d) and not any("clave" in c or "pass" in c for c in d["columnas"])
        assert [f["tmax_urbana"] for f in cliente.get("/api/yo/pronosticos/todos", params={**q, "version": "original"}).json()["filas"]] == [20, 20]
        assert len(cliente.get("/api/yo/pronosticos/todos", params={**q, "version": "todas"}).json()["filas"]) == 4
        assert cliente.get("/api/yo/pronosticos/todos", params={**q, "version": "x"}).status_code == 400
        csv = cliente.get("/api/yo/pronosticos/todos", params={**q, "formato": "csv"})
        assert csv.text.startswith("emision_id,ciudad,emitido") and "tormentas" in csv.text and "NO-SALE" not in csv.text
        em = cliente.get(f"/api/yo/pronosticos/emision/{e1}").json()
        assert em["contenido"]["comentario"] == "ojo con el frente" and "NO-SALE" not in json.dumps(em)
        # Copia pública: la verificación se abre para coordinadores, no para los demás.
        monkeypatch.setattr(web, "WEB_MODO", "cartas")
        assert cliente.get("/api/verificacion/ciudades").status_code == 200
        cliente.cookies.clear()
        assert cliente.get("/api/verificacion/ciudades").status_code == 404                # sin cuenta
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        assert cliente.get("/api/verificacion/ciudades").status_code == 404                # pronosticador
        assert cliente.get("/api/estaciones").status_code == 404                           # lo demás sigue cerrado
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM pronostico_emision WHERE huella LIKE 'todos-%'")
            conn.commit()
