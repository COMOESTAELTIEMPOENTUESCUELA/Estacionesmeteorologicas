"""Cuentas de los pronosticadores: ingreso con Google, sesiones, permisos,
libreta y "Mis pronósticos". Contra una base real (sin TEST_DATABASE_URL se
saltean). Google se reemplaza por respuestas de prueba."""
import json
import os
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest

DSN = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="sin TEST_DATABASE_URL")
X = {"X-Pedido": "libreta"}


@pytest.fixture
def cuentas(monkeypatch, cliente):
    from meteo.web import cuentas as m
    monkeypatch.setattr(m, "GOOGLE_CLIENT_ID", "id-prueba")
    monkeypatch.setattr(m, "GOOGLE_CLIENT_SECRET", "secreto")
    monkeypatch.setattr(m, "URL_PUBLICA", "https://prueba.ts.net")
    m.main(["agregar", "--email", "Ana@Gmail.com", "--nombre", "Ana", "--firma", "AnaP"])
    m.main(["agregar", "--email", "beto@gmail.com", "--nombre", "Beto"])
    m.main(["agregar", "--email", "coord@gmail.com", "--nombre", "Coord", "--rol", "coordinador"])
    yield m
    cliente.cookies.clear()
    with m._pools["e"].connection() as conn:
        conn.execute("DELETE FROM usuario WHERE email IN ('ana@gmail.com', 'beto@gmail.com', 'coord@gmail.com')")
        conn.commit()


def ingresar(cliente, cuentas, monkeypatch, email):
    """El flujo completo, con Google simulado: devuelve el cliente con la cookie."""
    r = cliente.get("/auth/google", follow_redirects=False)
    assert r.status_code == 302
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert q["code_challenge_method"] == ["S256"] and q["redirect_uri"] == ["https://prueba.ts.net/auth/google/volver"]

    class R:
        def __init__(self, datos):
            self.datos = datos
        def raise_for_status(self):
            pass
        def json(self):
            return self.datos

    pedidos = {}
    monkeypatch.setattr(cuentas.requests, "post", lambda url, data, timeout: pedidos.setdefault("post", data) and R({"access_token": "tok"}))
    monkeypatch.setattr(cuentas.requests, "get", lambda url, headers, timeout: R({"email": email, "email_verified": True}))
    r = cliente.get(f"/auth/google/volver?code=abc&state={q['state'][0]}", follow_redirects=False)
    if r.status_code == 302:
        assert pedidos["post"]["code_verifier"]          # PKCE: se manda el verificador
    return r


def test_sin_configurar_no_hay_ingreso(cliente):
    d = cliente.get("/api/yo").json()
    assert d["login"] is False and d["usuario"] is None
    assert cliente.get("/api/yo/notas").status_code == 401


def test_ingreso_solo_mails_permitidos(cliente, cuentas, monkeypatch):
    cliente.cookies.clear()
    r = ingresar(cliente, cuentas, monkeypatch, "intruso@gmail.com")
    assert r.status_code == 403 and "no está en la lista" in r.text
    r = ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
    assert r.status_code == 302 and r.headers["location"] == "/#perfil"
    c = r.headers["set-cookie"]
    assert "meteo_sesion=" in c and "HttpOnly" in c and "Secure" in c and "samesite=lax" in c.lower()
    yo = cliente.get("/api/yo").json()["usuario"]
    assert yo["nombre"] == "Ana" and yo["firmas"] == ["AnaP"]
    # En la base, solo la huella del token.
    token = cliente.cookies.get("meteo_sesion")
    with cuentas._pools["l"].connection() as conn:
        assert not conn.execute("SELECT 1 FROM sesion WHERE huella = %s", (token,)).fetchall()
    assert cliente.post("/auth/salir").status_code == 204
    assert cliente.get("/api/yo").json()["usuario"] is None


def test_state_falso_no_entra(cliente, cuentas):
    cliente.cookies.clear()
    cliente.get("/auth/google", follow_redirects=False)
    assert cliente.get("/auth/google/volver?code=abc&state=otro", follow_redirects=False).status_code == 400


def test_libreta_privada_compartida_y_reunion(cliente, cuentas, monkeypatch):
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
    nota = {"tipo": "pregunta", "texto": "¿Por qué el GFS profundiza tanto la baja?", "etiquetas": ["Ciclogénesis"],
            "compartida": True, "fecha_evento": "2026-10-28",
            "contexto": {"ts": "2026-10-28T00:00Z", "producto": "gfs_ana_mslp_jet", "<script>": "x", "ciudad": "La Plata"}}
    assert cliente.post("/api/yo/notas", json=nota).status_code == 403            # sin X-Pedido: rechazado
    n1 = cliente.post("/api/yo/notas", json=nota, headers=X).json()["id"]
    n2 = cliente.post("/api/yo/notas", json={"texto": "solo para mí", "tipo": "vi"}, headers=X).json()["id"]
    assert cliente.post("/api/yo/notas", json={"texto": "", "tipo": "vi"}, headers=X).status_code == 400
    mias = {n["id"]: n for n in cliente.get("/api/yo/notas").json()}
    assert mias[n1]["etiquetas"] == ["ciclogénesis"] and "<script>" not in mias[n1]["contexto"]
    # Beto ve la compartida pero no la privada, y no la puede editar ni borrar.
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
    vistas = {n["id"]: n for n in cliente.get("/api/yo/notas").json()}
    assert n1 in vistas and n2 not in vistas and vistas[n1]["autor"] == "Ana" and not vistas[n1]["mia"]
    assert cliente.put(f"/api/yo/notas/{n1}", json={"texto": "x"}, headers=X).status_code == 404
    assert cliente.delete(f"/api/yo/notas/{n1}", headers=X).status_code == 404
    assert cliente.put(f"/api/yo/notas/{n1}/reunion", json={"tratada": True}, headers=X).status_code == 404
    # Un coordinador la marca tratada en la reunión.
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "coord@gmail.com")
    assert [n["id"] for n in cliente.get("/api/yo/notas?tipo=pregunta&pendientes=true").json() if n["id"] == n1] == [n1]
    assert cliente.put(f"/api/yo/notas/{n1}/reunion", json={"tratada": True, "respuesta": "Falta de datos en el Pacífico"},
                       headers=X).status_code == 200
    n = [x for x in cliente.get("/api/yo/notas").json() if x["id"] == n1][0]
    assert n["tratada"] and n["tratada_por"] == "Coord" and n["respuesta"].startswith("Falta")


def test_mis_pronosticos_y_permisos(cliente, cuentas, monkeypatch):
    """Las métricas salen de la versión VIGENTE de cada pronóstico: si otro
    corrigió el de Ana, ese día no cuenta para Ana."""
    from meteo.web import cuentas as m
    with m._pools["e"].connection() as conn:
        for ciudad, por, cap, tmin in (("Ciudad Test", "AnaP", "2026-10-10 08:00Z", 10),
                                       ("Ciudad Test", "AnaP", "2026-10-11 08:00Z", 12),
                                       ("Ciudad Test", "Otro", "2026-10-11 10:00Z", 13)):   # corrige el del 11
            fecha = cap[:10]
            eid = conn.execute("""INSERT INTO pronostico_emision (ciudad, fecha_pronostico, publicado_por, contenido, huella, capturado)
                                  VALUES (%s, %s, %s, '{}', %s, %s) RETURNING id""",
                               (ciudad, fecha, por, f"test-{por}-{cap}", cap)).fetchone()["id"]
            conn.execute("""INSERT INTO pronostico_dia (emision_id, fecha, plazo_dias, temp_min, temp_max, periodos)
                            VALUES (%s, %s, 0, %s, 20, '[]')""", (eid, fecha, tmin))
            conn.execute("""INSERT INTO verif_observado (ciudad, fecha, elemento, valor, categoria, estacion_id, detalle)
                            VALUES (%s, %s, 'tmin_urbana', 9, 'madrugada', 'omm_87593', '{}') ON CONFLICT DO NOTHING""", (ciudad, fecha))
        conn.commit()
    try:
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        d = cliente.get("/api/yo/pronosticos?desde=2026-10-01&hasta=2026-10-31").json()
        assert [(f["fecha"], f["tmin_urbana"]["pron"]) for f in d["dias"]] == [("2026-10-10", 10)]
        assert d["resumen"]["0"]["tmin_urbana"]["mae"] == 1.0
        beto = [u for u in m._leer("SELECT id FROM usuario WHERE email = 'beto@gmail.com'")][0]["id"]
        assert cliente.get(f"/api/yo/pronosticos?usuario_id={beto}").status_code == 403    # no es coordinador
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "coord@gmail.com")
        ana = m._leer("SELECT id FROM usuario WHERE email = 'ana@gmail.com'")[0]["id"]
        assert len(cliente.get(f"/api/yo/pronosticos?usuario_id={ana}&desde=2026-10-01&hasta=2026-10-31").json()["dias"]) == 1
        # Por firma, aunque no tenga usuario ("Otro"), y el resumen de todo el grupo.
        assert [f["tmin_urbana"]["pron"] for f in cliente.get(
            "/api/yo/pronosticos?firma=Otro&desde=2026-10-01&hasta=2026-10-31").json()["dias"]] == [13]
        g = {x["firma"]: x for x in cliente.get("/api/yo/pronosticos/grupo?desde=2026-10-01&hasta=2026-10-31").json()["pronosticadores"]}
        assert g["AnaP"]["usuario"]["nombre"] == "Ana" and g["AnaP"]["dias"] == 1 and g["Otro"]["usuario"] is None
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        assert cliente.get("/api/yo/pronosticos/grupo").status_code == 403
        assert cliente.get("/api/yo/pronosticos?firma=AnaP").status_code == 403
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM pronostico_emision WHERE ciudad = 'Ciudad Test'")
            conn.execute("DELETE FROM verif_observado WHERE ciudad = 'Ciudad Test'")
            conn.commit()


def test_copia_publica_solo_abre_las_cuentas(cliente, cuentas, monkeypatch):
    from meteo.web import app as web
    monkeypatch.setattr(web, "WEB_MODO", "cartas")
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
    assert cliente.post("/api/yo/notas", json={"texto": "desde la copia pública", "tipo": "vi"}, headers=X).status_code == 200
    assert cliente.post("/api/dibujos", json={}).status_code in (404, 405)          # lo demás sigue cerrado
    assert cliente.get("/api/estaciones").status_code == 404


def test_usuario_desactivado_pierde_la_sesion(cliente, cuentas, monkeypatch):
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
    assert cliente.get("/api/yo").json()["usuario"]["nombre"] == "Beto"
    cuentas.main(["desactivar", "--email", "beto@gmail.com"])
    assert cliente.get("/api/yo").json()["usuario"] is None


def test_admin_ve_las_notas_privadas_de_todos(cliente, cuentas, monkeypatch):
    cuentas.main(["agregar", "--email", "admin@gmail.com", "--nombre", "Admin", "--rol", "admin"])
    try:
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        privada = cliente.post("/api/yo/notas", json={"texto": "privada de Beto", "tipo": "duda"}, headers=X).json()["id"]
        assert cliente.get("/api/yo/notas?todas=true").status_code == 403          # Beto no es admin
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "coord@gmail.com")
        assert privada not in [n["id"] for n in cliente.get("/api/yo/notas").json()]
        assert cliente.get("/api/yo/notas?todas=true").status_code == 403          # coordinador tampoco
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "admin@gmail.com")
        assert privada not in [n["id"] for n in cliente.get("/api/yo/notas").json()]
        beto = cuentas._leer("SELECT id FROM usuario WHERE email = 'beto@gmail.com'")[0]["id"]
        vistas = cliente.get(f"/api/yo/notas?todas=true&autor_id={beto}").json()
        assert [(n["id"], n["autor"], n["compartida"]) for n in vistas] == [(privada, "Beto", False)]
    finally:
        with cuentas._pools["e"].connection() as conn:
            conn.execute("DELETE FROM usuario WHERE email = 'admin@gmail.com'")
            conn.commit()


def test_muro_comentarios_y_miniatura(cliente, cuentas, monkeypatch, tmp_path):
    """El muro del grupo: comentarios en las notas compartidas (no en las
    privadas de otros) y la imagen de la carta donde se escribió la nota."""
    from datetime import datetime, timezone

    from meteo.cartas import archivo
    monkeypatch.setattr(cuentas, "ARCHIVO_DIR", str(tmp_path))
    archivo.guardar(tmp_path, "gfs_ana_mslp_jet", datetime(2026, 10, 28, 0, tzinfo=timezone.utc), bytes([0x89]) + b"PNG\r\n\x1a\n" + b"0" * 50)
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
    comp = cliente.post("/api/yo/notas", json={"texto": "frente frío entrando", "tipo": "vi", "compartida": True,
                                               "contexto": {"seccion": "analisis", "ts": "2026-10-28T00:00:00Z"}}, headers=X).json()["id"]
    priv = cliente.post("/api/yo/notas", json={"texto": "privada", "tipo": "vi"}, headers=X).json()["id"]
    n = [x for x in cliente.get("/api/yo/notas").json() if x["id"] == comp][0]
    assert n["imagen"] == "/cartas-img/gfs_ana_mslp_jet/2026/10/gfs_ana_mslp_jet_2026102800.png" and n["comentarios"] == []
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
    assert cliente.post(f"/api/yo/notas/{comp}/comentarios", json={"texto": "coincido, ver el chorro"}, headers=X).status_code == 200
    assert cliente.post(f"/api/yo/notas/{priv}/comentarios", json={"texto": "x"}, headers=X).status_code == 404
    assert cliente.post(f"/api/yo/notas/{comp}/comentarios", json={"texto": ""}, headers=X).status_code == 400
    c = [x for x in cliente.get("/api/yo/notas").json() if x["id"] == comp][0]["comentarios"]
    assert [(x["autor"], x["texto"], x["mio"]) for x in c] == [("Beto", "coincido, ver el chorro", True)]
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
    assert cliente.delete(f"/api/yo/comentarios/{c[0]['id']}", headers=X).status_code == 404     # no es de Ana


def test_imagen_pegada_a_la_nota(cliente, cuentas, monkeypatch):
    """La "pizarra": la nota lleva una imagen (carta dibujada, meteograma
    marcado); se recodifica en WebP y solo la ve quien puede ver la nota."""
    import base64
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (3000, 600), (200, 30, 30)).save(buf, "PNG")
    dato = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
    assert cliente.post("/api/yo/notas", json={"texto": "x", "imagen": "data:image/png;base64,AAAA"}, headers=X).status_code == 400
    assert cliente.post("/api/yo/notas", json={"texto": "x", "imagen": "data:text/html;base64,PGI+"}, headers=X).status_code == 400
    priv = cliente.post("/api/yo/notas", json={"texto": "mi pizarra", "imagen": dato}, headers=X).json()["id"]
    comp = cliente.post("/api/yo/notas", json={"texto": "para todos", "compartida": True, "imagen": dato}, headers=X).json()["id"]
    n = {x["id"]: x for x in cliente.get("/api/yo/notas").json()}
    assert n[priv]["captura"].startswith(f"/api/yo/notas/{priv}/imagen?v=")
    r = cliente.get(f"/api/yo/notas/{priv}/imagen")
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
    assert Image.open(io.BytesIO(r.content)).size == (1600, 320)          # achicada
    # Editar sin "imagen" la deja; con null la saca.
    assert cliente.put(f"/api/yo/notas/{comp}", json={"texto": "para todos!", "compartida": True}, headers=X).status_code == 200
    assert cliente.get(f"/api/yo/notas/{comp}/imagen").status_code == 200
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
    assert cliente.get(f"/api/yo/notas/{priv}/imagen").status_code == 404       # privada de Ana
    assert cliente.get(f"/api/yo/notas/{comp}/imagen").status_code == 200
    cliente.cookies.clear()
    assert cliente.get(f"/api/yo/notas/{comp}/imagen").status_code == 401       # sin sesión
    ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
    cliente.put(f"/api/yo/notas/{comp}", json={"texto": "sin imagen", "compartida": True, "imagen": None}, headers=X)
    assert cliente.get(f"/api/yo/notas/{comp}/imagen").status_code == 404


def test_panorama_de_un_dia(cliente, cuentas, monkeypatch):
    """Al tocar un día en el gráfico de un pronóstico: todos los pronósticos
    para ESA fecha (de quien sea y con cualquier anticipación), lo observado y
    las notas de ese día."""
    m = cuentas
    with m._pools["e"].connection() as conn:
        # Para el 12/10: Ana con 2 días de anticipación (el 10) y Beto el mismo día (el 12).
        for fecha, firma, plazo, tmax in (("2026-10-10", "AnaP", 2, 25), ("2026-10-12", "BetoP", 0, 21)):
            eid = conn.execute("""INSERT INTO pronostico_emision (ciudad, fecha_pronostico, publicado_por, contenido, huella, capturado)
                                  VALUES ('Ciudad Dia', %s, %s, '{}', %s, %s) RETURNING id""",
                               (fecha, firma, f"dia-{fecha}", fecha + " 08:00Z")).fetchone()["id"]
            conn.execute("""INSERT INTO pronostico_dia (emision_id, fecha, plazo_dias, temp_min, temp_max, periodos)
                            VALUES (%s, '2026-10-12', %s, 11, %s, '[]')""", (eid, plazo, tmax))
        conn.execute("""INSERT INTO verif_observado (ciudad, fecha, elemento, valor, categoria, estacion_id, detalle)
                        VALUES ('Ciudad Dia', '2026-10-12', 'tmax_urbana', 20.6, NULL, 'omm_87593', '{}')""")
        conn.commit()
    try:
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        cliente.post("/api/yo/notas", json={"texto": "pasó el frente a la tarde", "compartida": True, "fecha_evento": "2026-10-12"}, headers=X)
        cliente.post("/api/yo/notas", json={"texto": "otro día", "compartida": True, "fecha_evento": "2026-10-13"}, headers=X)
        d = cliente.get("/api/yo/dia?ciudad=Ciudad%20Dia&fecha=2026-10-12").json()
        assert d["observado"]["tmax_urbana"] == 20.6
        assert [(p["plazo"], p["firma"], p["tmax"], p["fecha_emision"]) for p in d["pronosticos"]] == \
            [(0, "BetoP", 21, "2026-10-12"), (2, "AnaP", 25, "2026-10-10")]
        assert d["pronosticos"][1]["usuario"]["nombre"] == "Ana"
        assert [n["texto"] for n in d["notas"]] == ["pasó el frente a la tarde"]
        assert cliente.get("/api/yo/dia?ciudad=Ciudad%20Dia&fecha=2026-10-20").json()["pronosticos"] == []
        cliente.cookies.clear()
        assert cliente.get("/api/yo/dia?ciudad=Ciudad%20Dia&fecha=2026-10-12").status_code == 401
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM pronostico_emision WHERE ciudad = 'Ciudad Dia'")
            conn.execute("DELETE FROM verif_observado WHERE ciudad = 'Ciudad Dia'")
            conn.execute("DELETE FROM nota WHERE fecha_evento IN ('2026-10-12', '2026-10-13')")
            conn.commit()


def test_red_muro_reacciones_y_metricas(cliente, cuentas, monkeypatch):
    """La parte "red social": el inicio mezcla notas y pronósticos con lo
    observado; reacciones y comentarios; métricas visibles solo si se elige."""
    m = cuentas
    with m._pools["e"].connection() as conn:
        for fecha, tmin, obs in (("2026-10-10", 10, 9), ("2026-10-11", 12, 12.5)):
            eid = conn.execute("""INSERT INTO pronostico_emision (ciudad, fecha_pronostico, publicado_por, contenido, huella, capturado)
                                  VALUES ('Ciudad Test', %s, 'AnaP', '{}', %s, %s) RETURNING id""",
                               (fecha, f"red-{fecha}", fecha + " 08:00Z")).fetchone()["id"]
            for k in (0, 1):
                conn.execute("""INSERT INTO pronostico_dia (emision_id, fecha, plazo_dias, temp_min, temp_max, periodos)
                                VALUES (%s, %s::date + %s, %s, %s, 20, '[]')""", (eid, fecha, k, k, tmin + k))
            conn.execute("""INSERT INTO verif_observado (ciudad, fecha, elemento, valor, categoria, estacion_id, detalle)
                            VALUES ('Ciudad Test', %s, 'tmin_urbana', %s, 'madrugada', 'omm_87593', '{}') ON CONFLICT DO NOTHING""", (fecha, obs))
        conn.commit()
    try:
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        nota = cliente.post("/api/yo/notas", json={"texto": "se viene frío", "compartida": True}, headers=X).json()["id"]
        d = cliente.get("/api/yo/muro?hasta=2026-10-11&dias=2").json()
        pron = [i for i in d["items"] if i["tipo"] == "pronostico" and i["ciudad"] == "Ciudad Test"]
        assert [(p["fecha_emision"], p["usuario"]["nombre"]) for p in pron] == [("2026-10-11", "Ana"), ("2026-10-10", "Ana")]
        assert pron[1]["dias"][0]["tmin"]["pron"] == 10 and pron[1]["dias"][0]["tmin"]["obs"] == 9
        assert pron[0]["dias"][1]["tmin"]["obs"] is None                      # el día 2 todavía sin observar
        hoy = cliente.get("/api/yo/muro").json()
        assert [i["nota"]["id"] for i in hoy["items"] if i["tipo"] == "nota"] == [nota]
        # Reacciones (interruptor) y comentario en un pronóstico, de otro usuario.
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        obj = pron[0]["objeto"]
        assert cliente.post("/api/yo/reacciones", json={"objeto": obj, "tipo": "aplauso"}, headers=X).json()["conteo"] == {"aplauso": 1}
        assert cliente.post("/api/yo/reacciones", json={"objeto": f"nota:{nota}", "tipo": "util"}, headers=X).json()["mias"] == ["util"]
        assert cliente.post("/api/yo/reacciones", json={"objeto": f"nota:{nota}", "tipo": "util"}, headers=X).json()["conteo"] == {}
        assert cliente.post("/api/yo/reacciones", json={"objeto": "pron|X|2026-01-01|Nadie", "tipo": "util"}, headers=X).status_code == 404
        assert cliente.post("/api/yo/reacciones", json={"objeto": obj, "tipo": "odio"}, headers=X).status_code == 400
        assert cliente.post("/api/yo/pronostico/comentarios", json={"objeto": obj, "texto": "¡buena!"}, headers=X).status_code == 200
        p0 = [i for i in cliente.get("/api/yo/muro?hasta=2026-10-11&dias=2").json()["items"] if i.get("objeto") == obj][0]
        assert p0["reacciones"]["quienes"]["aplauso"] == ["Beto"] and p0["comentarios"][0]["texto"] == "¡buena!"
        # Métricas de Ana: privadas hasta que ella elige mostrarlas.
        ana = m._leer("SELECT id FROM usuario WHERE email = 'ana@gmail.com'")[0]["id"]
        assert cliente.get(f"/api/yo/pronosticos?usuario_id={ana}").status_code == 403
        assert cliente.get(f"/api/yo/muro?autor_id={ana}&hasta=2026-10-11&dias=2").status_code == 200   # lo publicado sí se ve
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        assert cliente.put("/api/yo/perfil", json={"bio": "Me gustan los frentes", "metricas_publicas": True}, headers=X).status_code == 200
        assert cliente.get("/api/yo").json()["usuario"]["bio"] == "Me gustan los frentes"
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        assert cliente.get(f"/api/yo/pronosticos?usuario_id={ana}&desde=2026-10-01&hasta=2026-10-31").status_code == 200
        gente = {p["nombre"]: p for p in cliente.get("/api/yo/personas").json()["personas"] if p["id"]}
        assert gente["Ana"]["metricas_visibles"] and gente["Ana"]["bio"] == "Me gustan los frentes"
        assert not gente["Beto"]["metricas_visibles"] or gente["Beto"]["yo"]
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM pronostico_emision WHERE ciudad = 'Ciudad Test'")
            conn.execute("DELETE FROM verif_observado WHERE ciudad = 'Ciudad Test'")
            conn.execute("DELETE FROM reaccion WHERE objeto LIKE 'pron|Ciudad Test|%'")
            conn.execute("DELETE FROM comentario_pronostico WHERE objeto LIKE 'pron|Ciudad Test|%'")
            conn.commit()


def test_hilos_e_insignias(cliente, cuentas, monkeypatch):
    m = cuentas
    with m._pools["e"].connection() as conn:
        eid = conn.execute("""INSERT INTO pronostico_emision (ciudad, fecha_pronostico, publicado_por, contenido, huella, capturado)
                              VALUES ('Ciudad Test', '2026-10-10', 'AnaP', '{}', 'ins-1', '2026-10-10 11:00Z') RETURNING id""").fetchone()["id"]
        for k, (tmin, tmax, omin, omax) in enumerate(((10, 20, 10.5, 19.4), (12, 25, 12.8, 25.0))):
            conn.execute("""INSERT INTO pronostico_dia (emision_id, fecha, plazo_dias, temp_min, temp_max, periodos)
                            VALUES (%s, %s::date + %s, %s, %s, %s, '[]')""", (eid, "2026-10-10", k, k, tmin, tmax))
            for el, v in (("tmin_urbana", omin), ("tmax_urbana", omax)):
                conn.execute("""INSERT INTO verif_observado (ciudad, fecha, elemento, valor, categoria, estacion_id, detalle)
                                VALUES ('Ciudad Test', %s::date + %s, %s, %s, NULL, 'omm_87593', '{}') ON CONFLICT DO NOTHING""", ("2026-10-10", k, el, v))
        conn.commit()
    try:
        # El GFS decía 5 °C menos de máxima el día 2: Ana se apartó y acertó.
        monkeypatch.setattr(m, "_gfs_diario", lambda ciudad, cap: ({date(2026, 10, 11): {"tmin": 12, "tmax": 20}}, "2026101006"))
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        p = [i for i in cliente.get("/api/yo/muro?hasta=2026-10-10&dias=1").json()["items"] if i.get("ciudad") == "Ciudad Test"][0]
        assert set(p["insignias"]) == {"clavadas", "kamikaze"} and p["dias"][1]["gfs"]["tmax"] == 20
        nota = cliente.post("/api/yo/notas", json={"texto": "se ve la vaguada", "tipo": "vi", "compartida": True}, headers=X).json()["id"]
        otra = cliente.post("/api/yo/notas", json={"texto": "otra", "compartida": True}, headers=X).json()["id"]
        c1 = cliente.post(f"/api/yo/notas/{nota}/comentarios", json={"texto": "¿dónde?"}, headers=X).json()["id"]
        # Hilo: responder a un comentario; no se puede colgar de otra nota.
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        assert cliente.post(f"/api/yo/notas/{nota}/comentarios", json={"texto": "al oeste", "responde_a": c1}, headers=X).status_code == 200
        assert cliente.post(f"/api/yo/notas/{otra}/comentarios", json={"texto": "x", "responde_a": c1}, headers=X).status_code == 400
        cp = cliente.post("/api/yo/pronostico/comentarios", json={"objeto": p["objeto"], "texto": "¡bien!"}, headers=X).json()["id"]
        assert cliente.post("/api/yo/pronostico/comentarios", json={"objeto": p["objeto"], "texto": "sí", "responde_a": cp}, headers=X).status_code == 200
        cs = [n for n in cliente.get("/api/yo/notas").json() if n["id"] == nota][0]["comentarios"]
        assert [(c["texto"], c["responde_a"]) for c in cs] == [("¿dónde?", None), ("al oeste", c1)]
        # Ojo de halcón: la nota con "útil" de otros (2 en la prueba).
        monkeypatch.setattr(m, "MIN_UTIL_HALCON", 2)
        cliente.post("/api/yo/reacciones", json={"objeto": f"nota:{nota}", "tipo": "util"}, headers=X)
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "coord@gmail.com")
        cliente.post("/api/yo/reacciones", json={"objeto": f"nota:{nota}", "tipo": "util"}, headers=X)
        assert [n for n in cliente.get("/api/yo/notas").json() if n["id"] == nota][0]["insignias"] == ["halcon"]
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM pronostico_emision WHERE ciudad = 'Ciudad Test'")
            conn.execute("DELETE FROM verif_observado WHERE ciudad = 'Ciudad Test'")
            conn.execute("DELETE FROM reaccion WHERE objeto LIKE 'pron|Ciudad Test|%'")
            conn.execute("DELETE FROM comentario_pronostico WHERE objeto LIKE 'pron|Ciudad Test|%'")
            conn.commit()


def test_capa_no_destructiva(cliente, cuentas, monkeypatch):
    """La pizarra guarda la imagen de base y el dibujo aparte (elementos)."""
    import base64
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (200, 150), (255, 255, 255)).save(buf, "PNG")
    dato = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    capa = {"ancho": 1000, "alto": 750, "elementos": [{"tipo": "simbolo", "simbolo": "tormenta", "x": 500, "y": 300, "tam": 40},
                                                       {"tipo": "trazo", "color": "#dc2626", "ancho": 5, "puntos": [[1, 2], [30, 40]]}]}
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
    nid = cliente.post("/api/yo/notas", json={"texto": "con capa", "imagen": dato, "capa": capa}, headers=X).json()["id"]
    n = [x for x in cliente.get("/api/yo/notas").json() if x["id"] == nid][0]
    assert n["capa"]["elementos"][0]["simbolo"] == "tormenta" and n["captura"]
    malo = {**capa, "elementos": [{"tipo": "script", "x": 1}]}
    assert cliente.post("/api/yo/notas", json={"texto": "x", "imagen": dato, "capa": malo}, headers=X).status_code == 400


def test_tablero_de_la_reunion(cliente, cuentas, monkeypatch):
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
    q = cliente.post("/api/yo/notas", json={"texto": "¿por qué falló la mínima?", "tipo": "pregunta"}, headers=X).json()["id"]
    estado = lambda: [n for n in cliente.get("/api/yo/notas?tipo=pregunta").json() if n["id"] == q][0]
    assert estado()["estado"] == "propuesta"
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")              # ni autor ni coordinador
    assert cliente.put(f"/api/yo/notas/{q}/reunion", json={"estado": "discusion"}, headers=X).status_code == 404
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "coord@gmail.com")
    assert cliente.put(f"/api/yo/notas/{q}/reunion", json={"estado": "discusion"}, headers=X).status_code == 200
    assert (estado()["estado"], estado()["tratada"]) == ("discusion", False)
    cliente.put(f"/api/yo/notas/{q}/reunion", json={"estado": "tratada", "respuesta": "nubes altas, no bajas"}, headers=X)
    e = estado()
    assert (e["estado"], e["tratada"], e["respuesta"], e["tratada_por"]) == ("tratada", True, "nubes altas, no bajas", "Coord")
    assert cliente.put(f"/api/yo/notas/{q}/reunion", json={"estado": "x"}, headers=X).status_code == 400


def test_isla_de_calor_y_observado(cliente, cuentas, monkeypatch):
    m = cuentas
    ahora = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    datos = [("observatorio_campbell", -2, 0, 22.0), ("observatorio_campbell", -2, 5, 22.4), ("observatorio_davis", -2, 55, 21.8),
             ("omm_87593", -2, 0, 19.0), ("omm_87593", -1, 0, 18.0), ("observatorio_davis", -1, 2, 21.0), ("omm_87593", -2, 0, None)]
    with m._pools["e"].connection() as conn:
        for e in ("observatorio_campbell", "observatorio_davis", "omm_87593"):
            conn.execute("INSERT INTO estacion (id, nombre, tipo, fuente) VALUES (%s, %s, 'ema', 'manual') ON CONFLICT (id) DO NOTHING", (e, e))
        conn.execute("DELETE FROM observacion WHERE estacion_id IN ('observatorio_campbell', 'observatorio_davis', 'omm_87593') AND ts > now() - interval '5 hours'")
        for e, hh, mm, v in datos:
            if v is not None:
                conn.execute("INSERT INTO observacion (ts, estacion_id, variable, valor) VALUES (%s, %s, 'temp', %s) ON CONFLICT DO NOTHING",
                             (ahora + timedelta(hours=hh, minutes=mm) - (timedelta(hours=1) if mm >= 45 else timedelta()), e, v))
        conn.commit()
    try:
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        d = cliente.get("/api/yo/icu?horas=6").json()
        f = {x["ts"][:13]: x for x in d["filas"]}
        h2 = (ahora - timedelta(hours=2)).isoformat()[:13]
        # Hora -2: Campbell 22,2 (promedio de 22,0 y 22,4) y Davis 21,8 (a las :55 de la hora anterior) -> 22,0; Aero 19 -> ΔT +3
        assert f[h2]["urbana"] == 22.0 and f[h2]["suburbana"] == 19.0 and f[h2]["delta"] == 3.0
        assert d["ultimo"]["delta"] == 3.0                  # la hora -1: urbana 21,0 y Aero 18,0
        o = cliente.get(f"/api/yo/observado?ciudad=La Plata&desde={(ahora - timedelta(hours=5)).isoformat().replace('+00:00', 'Z')}&hasta={ahora.isoformat().replace('+00:00', 'Z')}").json()
        assert len(o["smn"]) == 2 and len(o["ema"]) == 2
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM observacion WHERE estacion_id IN ('observatorio_campbell', 'observatorio_davis', 'omm_87593') AND ts > now() - interval '5 hours'")
            conn.commit()


def test_ingreso_con_contrasena(cliente, cuentas, capsys):
    """Ingreso con mail y contraseña: la temporal la genera un administrador,
    se guarda solo su huella, se pide cambiarla y se frena a quien prueba al azar."""
    m = cuentas
    cliente.cookies.clear()
    assert m.main(["clave", "--email", "nadie@gmail.com"]) == 1          # primero hay que agregarlo
    m.main(["clave", "--email", "beto@gmail.com"])
    temporal = capsys.readouterr().out.split("beto@gmail.com:")[1].split()[0]
    assert len(temporal) == 19 and temporal.count("-") == 3
    guardada = m._leer("SELECT clave, clave_temporal FROM usuario WHERE email = 'beto@gmail.com'")[0]
    assert guardada["clave"].startswith("scrypt$") and temporal not in guardada["clave"] and guardada["clave_temporal"]
    try:
        # Sin el encabezado anti-falsificación, no.
        assert cliente.post("/auth/clave", json={"email": "beto@gmail.com", "clave": temporal}).status_code == 403
        # Mal y bien (el mismo mensaje si el mail no existe).
        r1 = cliente.post("/auth/clave", json={"email": "beto@gmail.com", "clave": "otra"}, headers=X)
        r2 = cliente.post("/auth/clave", json={"email": "noexiste@gmail.com", "clave": "otra"}, headers=X)
        assert r1.status_code == r2.status_code == 401 and r1.json() == r2.json()
        r = cliente.post("/auth/clave", json={"email": " Beto@Gmail.com", "clave": temporal}, headers=X)
        assert r.status_code == 200 and r.json() == {"ok": True, "temporal": True}
        yo = cliente.get("/api/yo").json()["usuario"]
        assert yo["nombre"] == "Beto" and yo["clave_temporal"] and yo["tiene_clave"]
        # Cambiarla: pide la actual, mínimo 10 caracteres.
        assert cliente.put("/api/yo/clave", json={"actual": "mal", "nueva": "una frase larga"}, headers=X).status_code == 403
        assert cliente.put("/api/yo/clave", json={"actual": temporal, "nueva": "corta"}, headers=X).status_code == 400
        assert cliente.put("/api/yo/clave", json={"actual": temporal, "nueva": "nubes de tormenta"}, headers=X).status_code == 200
        assert not cliente.get("/api/yo").json()["usuario"]["clave_temporal"]
        cliente.cookies.clear()
        assert cliente.post("/auth/clave", json={"email": "beto@gmail.com", "clave": temporal}, headers=X).status_code == 401
        assert cliente.post("/auth/clave", json={"email": "beto@gmail.com", "clave": "nubes de tormenta"}, headers=X).status_code == 200
        # Desactivado no entra aunque sepa la contraseña.
        cliente.cookies.clear()
        m.main(["desactivar", "--email", "beto@gmail.com"])
        assert cliente.post("/auth/clave", json={"email": "beto@gmail.com", "clave": "nubes de tormenta"}, headers=X).status_code == 401
        m.main(["activar", "--email", "beto@gmail.com"])
        # Muchos intentos fallidos: se frena (aunque después acierte).
        for _ in range(5):
            cliente.post("/auth/clave", json={"email": "beto@gmail.com", "clave": "adivinando"}, headers=X)
        r = cliente.post("/auth/clave", json={"email": "beto@gmail.com", "clave": "nubes de tormenta"}, headers=X)
        assert r.status_code == 429
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM ingreso_fallido")
            conn.execute("UPDATE usuario SET clave = NULL, clave_temporal = false")
            conn.commit()


def test_ingreso_con_nombre_de_usuario(cliente, cuentas, monkeypatch, capsys):
    """Un nombre de usuario (ej. meteodylan) sirve igual que el mail; la
    contraseña la puede elegir el administrador (se pide sin mostrarla)."""
    import getpass
    m = cuentas
    cliente.cookies.clear()
    try:
        m.main(["agregar", "--email", "dylan@hotmail.com", "--nombre", "Dylan", "--firma", "Dylan", "--usuario", "MeteoDylan"])
        assert m.main(["agregar", "--email", "otro@gmail.com", "--nombre", "Otro", "--usuario", "meteodylan"]) == 1   # ya está tomado
        respuestas = iter(["nubes y sol", "otra cosa"])
        monkeypatch.setattr(getpass, "getpass", lambda _: next(respuestas))
        assert m.main(["clave", "--email", "dylan@hotmail.com", "--elegir"]) == 1                          # no coinciden
        monkeypatch.setattr(getpass, "getpass", lambda _: "nubes y sol")
        m.main(["clave", "--email", "dylan@hotmail.com", "--elegir"])
        assert "nubes y sol" not in capsys.readouterr().out
        r = cliente.post("/auth/clave", json={"email": "meteodylan", "clave": "nubes y sol"}, headers=X)
        assert r.status_code == 200 and r.json()["temporal"]
        assert cliente.get("/api/yo").json()["usuario"]["nombre"] == "Dylan"
        # Volver a "agregar" (cambiarle el rol) no le borra el nombre de usuario.
        m.main(["agregar", "--email", "dylan@hotmail.com", "--nombre", "Dylan", "--firma", "Dylan", "--rol", "coordinador"])
        assert m._leer("SELECT nombre_usuario FROM usuario WHERE email = 'dylan@hotmail.com'")[0]["nombre_usuario"] == "meteodylan"
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM usuario WHERE email IN ('dylan@hotmail.com', 'otro@gmail.com')")
            conn.execute("DELETE FROM ingreso_fallido")
            conn.commit()


def test_ver_como_pronosticador(cliente, cuentas, monkeypatch):
    """Un coordinador puede ver la página como un pronosticador: el servidor
    le baja los permisos de verdad. La cookie nunca sube permisos."""
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "coord@gmail.com")
    assert cliente.get("/api/yo/pronosticos/grupo").status_code == 200
    cliente.cookies.set("meteo_ver_como", "pronosticador")
    yo = cliente.get("/api/yo").json()["usuario"]
    assert (yo["rol"], yo["rol_real"]) == ("pronosticador", "coordinador")
    assert cliente.get("/api/yo/pronosticos/grupo").status_code == 403          # como un pronosticador
    cliente.cookies.delete("meteo_ver_como")
    assert cliente.get("/api/yo/pronosticos/grupo").status_code == 200
    # A un pronosticador la cookie no le cambia nada (ni le "sube" nada otro valor).
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
    for valor in ("pronosticador", "admin"):
        cliente.cookies.set("meteo_ver_como", valor)
        yo = cliente.get("/api/yo").json()["usuario"]
        assert yo["rol"] == "pronosticador" and "rol_real" not in yo
    assert cliente.get("/api/yo/pronosticos/grupo").status_code == 403


def test_foto_de_perfil(cliente, cuentas, monkeypatch):
    """Cada uno sube su foto: queda cuadrada, chica, en WebP, y solo la ven
    los que ingresaron."""
    import base64
    import io

    from PIL import Image
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
    yo = cliente.get("/api/yo").json()
    beto = yo["usuario"]["id"]
    assert str(beto) not in yo["fotos"]
    b = io.BytesIO()
    Image.new("RGB", (900, 600), (200, 30, 30)).save(b, "JPEG")
    dato = "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()
    assert cliente.put("/api/yo/foto", json={"imagen": "data:text/html;base64,PGI+"}, headers=X).status_code == 400
    v = cliente.put("/api/yo/foto", json={"imagen": dato}, headers=X).json()["v"]
    assert cliente.get("/api/yo").json()["fotos"][str(beto)] == v
    r = cliente.get(f"/api/yo/foto/{beto}?v={v}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
    assert Image.open(io.BytesIO(r.content)).size == (320, 320)
    cliente.cookies.clear()
    assert cliente.get(f"/api/yo/foto/{beto}").status_code == 401          # no es pública
    ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
    assert cliente.delete("/api/yo/foto", headers=X).status_code == 200
    assert cliente.get(f"/api/yo/foto/{beto}").status_code == 404


def test_nota_para_un_dia_que_viene(cliente, cuentas, monkeypatch):
    """Una nota sobre un día que viene: guarda la fecha ("para") y la corrida
    y el plazo del GFS, para abrir esas cartas; aparece en el panorama de ese día."""
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
    ctx = {"seccion": "gfs", "para": "2026-10-14", "ts": "2026-10-14T18:00:00Z", "corrida": "2026101206", "plazo": 60}
    nid = cliente.post("/api/yo/notas", json={"texto": "el jueves entra el frente", "compartida": True,
                                              "fecha_evento": "2026-10-14", "contexto": ctx}, headers=X).json()["id"]
    try:
        n = [i["nota"] for i in cliente.get("/api/yo/muro").json()["items"] if i["tipo"] == "nota" and i["nota"]["id"] == nid][0]
        assert n["contexto"] == ctx and str(n["fecha_evento"]) == "2026-10-14"
        d = cliente.get("/api/yo/dia?ciudad=La%20Plata&fecha=2026-10-14").json()
        assert [x["id"] for x in d["notas"]] == [nid]
    finally:
        cliente.delete(f"/api/yo/notas/{nid}", headers=X)


def test_administracion_verificacion_y_base(cliente, cuentas, monkeypatch):
    """Solo los administradores: ven y cambian los parámetros de la
    verificación (solo números con límites; el código, solo para leer) y
    miran la base (solo lectura, sin las huellas de contraseñas)."""
    from pathlib import Path

    from meteo.verificacion import ajustes, observado
    m = cuentas
    monkeypatch.setenv("ESTACIONES_CONFIG", str(Path(__file__).parents[1] / "config/estaciones.yaml"))
    m.main(["agregar", "--email", "jefa@gmail.com", "--nombre", "Jefa", "--rol", "admin"])
    try:
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "coord@gmail.com")
        assert cliente.get("/api/yo/admin/verificacion").status_code == 403          # coordinador: no
        assert cliente.get("/api/yo/admin/tablas").status_code == 403
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "jefa@gmail.com")
        d = cliente.get("/api/yo/admin/verificacion").json()
        p = {x["clave"]: x for x in d["parametros"]}
        assert p["umbral_pp_mm"]["valor"] == 0.1 and p["umbral_pp_mm"]["cambiado"] is None
        assert "La Plata" in d["ciudades"] and "def lluvia_ema" in d["codigo"]["observado.py"]
        # Fuera de rango, texto o desordenado: no.
        for malo in ({"umbral_pp_mm": 99}, {"umbral_pp_mm": "import os"}, {"viento_leves": 40},
                     {"otra_cosa": 1}):
            assert cliente.put("/api/yo/admin/verificacion", json={"valores": malo}, headers=X).status_code == 400, malo
        assert cliente.put("/api/yo/admin/verificacion", json={"valores": {"umbral_pp_mm": 0.5}}, headers=X).status_code == 200
        p = {x["clave"]: x for x in cliente.get("/api/yo/admin/verificacion").json()["parametros"]}
        assert p["umbral_pp_mm"]["valor"] == 0.5 and p["umbral_pp_mm"]["cambiado"]["quien"] == "Jefa"
        # El cálculo los usa.
        with m._pools["e"].connection() as conn:
            ajustes.aplicar(ajustes.leer(conn))
        assert observado.UMBRAL_PP_MM == 0.5
        r = cliente.post("/api/yo/admin/verificacion/recalcular", json={"dias": 2}, headers=X)
        assert r.status_code == 200 and "filas" in r.json()
        assert cliente.post("/api/yo/admin/verificacion/recalcular", json={"dias": 400}, headers=X).status_code == 400
        # Volver al de siempre borra el cambio.
        cliente.put("/api/yo/admin/verificacion", json={"valores": {"umbral_pp_mm": 0.1}}, headers=X)
        assert m._leer("SELECT count(*) AS n FROM ajuste")[0]["n"] == 0
        # La base: tablas, filas, búsqueda; la huella de la contraseña no se ve.
        m.main(["clave", "--email", "jefa@gmail.com"])           # (cierra sus sesiones: vuelve a ingresar)
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "jefa@gmail.com")
        tablas = {t["tabla"]: t for t in cliente.get("/api/yo/admin/tablas").json()}
        assert {"usuario", "observacion", "nota"} <= set(tablas)
        u = cliente.get("/api/yo/admin/tabla/usuario?columna=email&buscar=jefa").json()
        cols = [c["nombre"] for c in u["columnas"]]
        fila = dict(zip(cols, u["filas"][0]))
        assert fila["email"] == "jefa@gmail.com" and fila["clave"] == "•••• (oculto)"
        assert cliente.get("/api/yo/admin/tabla/pg_shadow").status_code == 404
        assert cliente.get("/api/yo/admin/tabla/usuario?orden=email;DROP TABLE usuario").status_code == 400
        assert cliente.get("/api/yo/admin/tabla/usuario?columna=x').status_code").status_code == 400
    finally:
        ajustes.aplicar({})
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM ajuste")
            conn.execute("DELETE FROM usuario WHERE email = 'jefa@gmail.com'")
            conn.commit()


def test_mensajes_privados_grupales_y_dudas(cliente, cuentas, monkeypatch):
    """Chats privados y grupales; mandar un pronóstico publicado; pasar un
    mensaje propio al Inicio; y las dudas y sugerencias a los administradores."""
    m = cuentas
    m.main(["agregar", "--email", "jefa@gmail.com", "--nombre", "Jefa", "--rol", "admin"])
    with m._pools["e"].connection() as conn:
        eid = conn.execute("""INSERT INTO pronostico_emision (ciudad, fecha_pronostico, publicado_por, contenido, huella, capturado)
                              VALUES ('Ciudad Chat', '2026-10-20', 'AnaP', '{}', 'chat-1', '2026-10-20 11:00Z') RETURNING id""").fetchone()["id"]
        conn.execute("INSERT INTO pronostico_dia (emision_id, fecha, plazo_dias, temp_min, temp_max, periodos) VALUES (%s, '2026-10-20', 0, 9, 21, '[]')", (eid,))
        conn.commit()
    ids = {r["email"]: r["id"] for r in m._leer("SELECT id, email FROM usuario")}
    try:
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        priv = cliente.post("/api/yo/chats", json={"miembros": [ids["beto@gmail.com"]]}, headers=X).json()["id"]
        assert cliente.post("/api/yo/chats", json={"miembros": [ids["beto@gmail.com"]]}, headers=X).json()["id"] == priv   # la misma
        grupo = cliente.post("/api/yo/chats", json={"miembros": [ids["beto@gmail.com"], ids["coord@gmail.com"]], "nombre": "Turno noche"},
                             headers=X).json()["id"]
        obj = "pron|Ciudad Chat|2026-10-20|AnaP"
        assert cliente.post(f"/api/yo/chats/{priv}/mensajes", json={"texto": "mirá este", "adjunto": obj}, headers=X).status_code == 200
        assert cliente.post(f"/api/yo/chats/{priv}/mensajes", json={"adjunto": "pron|X|2026-01-01|Nadie"}, headers=X).status_code == 400
        assert cliente.post(f"/api/yo/chats/{priv}/mensajes", json={"texto": "  "}, headers=X).status_code == 400
        assert cliente.get(f"/api/yo/pronostico?objeto={obj}").json()["dias"][0]["tmax"]["pron"] == 21
        # Beto lo ve (con 1 sin leer); Coord no ve el privado.
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        mis = {c["id"]: c for c in cliente.get("/api/yo/chats").json()}
        assert mis[priv]["no_leidos"] == 1 and mis[grupo]["nombre"] == "Turno noche" and mis[grupo]["tipo"] == "grupo"
        msjs = cliente.get(f"/api/yo/chats/{priv}/mensajes").json()
        assert msjs[0]["adjunto"] == obj and not msjs[0]["mio"]
        assert {c["id"]: c for c in cliente.get("/api/yo/chats").json()}[priv]["no_leidos"] == 0
        # Beto no puede pasar al Inicio un mensaje de Ana.
        assert cliente.post(f"/api/yo/chats/mensajes/{msjs[0]['id']}/compartir", headers=X).status_code == 404
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "coord@gmail.com")
        assert cliente.get(f"/api/yo/chats/{priv}/mensajes").status_code == 404
        assert cliente.post(f"/api/yo/chats/{priv}/mensajes", json={"texto": "hola"}, headers=X).status_code == 404
        # Ana sí: queda como nota compartida con el pronóstico adjunto.
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        nid = cliente.post(f"/api/yo/chats/mensajes/{msjs[0]['id']}/compartir", headers=X).json()["nota"]
        nota = m._leer("SELECT texto, compartida, contexto FROM nota WHERE id = %s", (nid,))[0]
        assert nota["compartida"] and nota["texto"] == "mirá este" and nota["contexto"] == {"pron": obj}
        assert cliente.post(f"/api/yo/chats/mensajes/{msjs[0]['id']}/compartir", headers=X).json()["nota"] == nid   # una sola vez
        # Dudas y sugerencias: llega a la administradora.
        sop = cliente.post("/api/yo/chats/soporte", headers=X).json()["id"]
        assert cliente.post("/api/yo/chats/soporte", headers=X).json()["id"] == sop
        cliente.post(f"/api/yo/chats/{sop}/mensajes", json={"texto": "¿se puede agregar Bolívar?"}, headers=X)
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "jefa@gmail.com")
        s = {c["id"]: c for c in cliente.get("/api/yo/chats").json()}[sop]
        assert s["tipo"] == "soporte" and s["no_leidos"] == 1 and "Ana" in s["nombre"]
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM conversacion")
            conn.execute("DELETE FROM nota WHERE contexto ? 'pron'")
            conn.execute("DELETE FROM pronostico_emision WHERE ciudad = 'Ciudad Chat'")
            conn.execute("DELETE FROM usuario WHERE email = 'jefa@gmail.com'")
            conn.commit()


def test_placa_del_pronostico(cliente, cuentas, monkeypatch):
    """La placa se redibuja con el JSON publicado (la última versión), sin la
    clave del equipo, y solo para quien entró."""
    m = cuentas
    publicado = {"city": "Ciudad Placa", "forecast_date": "2026-10-21", "emission_time": "07:50:00",
                 "team_password": "no-debe-salir", "daily_forecasts": [{"date": "2026-10-21", "temp_max": 20}]}
    with m._pools["e"].connection() as conn:
        for i, (cont, cuando) in enumerate([({**publicado, "emission_time": "07:10:00"}, "10:00Z"), (publicado, "11:00Z")]):
            conn.execute("""INSERT INTO pronostico_emision (ciudad, fecha_pronostico, publicado_por, contenido, huella, capturado)
                            VALUES ('Ciudad Placa', '2026-10-21', 'AnaP', %s, %s, %s)""",
                         (json.dumps(cont), f"placa-{i}", f"2026-10-21 {cuando}"))
        conn.commit()
    obj = "pron|Ciudad Placa|2026-10-21|AnaP"
    cliente.cookies.clear()
    assert cliente.get(f"/api/yo/pronostico/placa?objeto={obj}").status_code == 401
    ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
    p = cliente.get(f"/api/yo/pronostico/placa?objeto={obj}").json()
    assert p["emission_time"] == "07:50:00" and "team_password" not in p      # la corrección, sin la clave
    assert cliente.get("/api/yo/pronostico/placa?objeto=pron|X|2026-01-01|Nadie").status_code == 404
    assert cliente.get("/api/yo/pronostico/placa?objeto=nota:1").status_code == 400
    # La página de la placa: el diseño copiado del formulario, sin nada editable.
    html = cliente.get("/placa.html").text
    assert 'id="placa-1"' in html and 'id="placa-2"' in html and "contenteditable" not in html
    assert "/api/yo/pronostico/placa" in html


def test_pronostico_de_la_provincia_para_la_reunion(cliente, cuentas, monkeypatch):
    """El mapa de la reunión: la ÚLTIMA publicación de cada ciudad (la última
    versión del día más nuevo), resumida a hoy y mañana, con su ubicación.
    Las ciudades que no son del grupo y lo de hace más de 10 días no salen."""
    m = cuentas
    hoy = datetime.now(timezone(timedelta(hours=-3))).date()
    tramo = {"period": "mañana", "sky_condition": "despejado", "temperature": 20, "wind_gusts": "50", "team_password": "x"}
    def pub(ciudad, fecha, quien, cuando, tmax, huella):
        cont = {"city": ciudad, "forecast_date": str(fecha), "emission_time": "07:45:00", "team_password": "no-sale",
                "daily_forecasts": [{"date": str(fecha + timedelta(days=i)), "temp_max": tmax + i, "temp_min": 10,
                                     "period_forecasts": [tramo]} for i in range(4)]}
        return (ciudad, fecha, quien, json.dumps(cont), huella, cuando)
    filas = [pub("La Plata", hoy - timedelta(days=1), "Vieja", f"{hoy - timedelta(days=1)} 10:00Z", 20, "prov-1"),
             pub("La Plata", hoy, "Primera", f"{hoy} 10:00Z", 25, "prov-2"),
             pub("La Plata", hoy, "Corregida", f"{hoy} 11:00Z", 26, "prov-3"),
             pub("Ciudad Inventada", hoy, "X", f"{hoy} 10:00Z", 30, "prov-4"),
             pub("Junín", hoy - timedelta(days=20), "Muy vieja", f"{hoy - timedelta(days=20)} 10:00Z", 30, "prov-5")]
    with m._pools["e"].connection() as conn:
        for f in filas:
            conn.execute("""INSERT INTO pronostico_emision (ciudad, fecha_pronostico, publicado_por, contenido, huella, capturado)
                            VALUES (%s, %s, %s, %s, %s, %s)""", f)
        conn.commit()
    try:
        cliente.cookies.clear()
        assert cliente.get("/api/yo/pronostico/provincia").status_code == 401
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        d = cliente.get("/api/yo/pronostico/provincia").json()
        por = {c["ciudad"]: c for c in d["ciudades"]}
        assert "Ciudad Inventada" not in por and por.get("Junín", {}).get("firma") != "Muy vieja"      # la de hace 20 días no
        lp = por["La Plata"]
        assert lp["firma"] == "Corregida" and lp["fecha"] == str(hoy) and (lp["lat"], lp["lon"]) == (-34.92, -57.95)
        assert len(lp["dias"]) == 4 and lp["dias"][0]["temp_max"] == 26 and lp["dias"][3]["fecha"] == str(hoy + timedelta(days=3))
        assert lp["dias"][0]["tramos"][0]["wind_gusts"] == "50" and "team_password" not in str(d)
        # La portada de Pronóstico usa la versión pública (lo mismo, sin entrar).
        cliente.cookies.clear()
        pub = cliente.get("/api/pronostico/provincia").json()
        assert {c["ciudad"]: c["firma"] for c in pub["ciudades"]}["La Plata"] == "Corregida"
        # La página: el botón en la reunión, la portada y el mapa (servido también en la copia pública, en /placa/).
        assert 'id="portada-lienzo"' in cliente.get("/").text
        assert 'id="rs-provincia"' in cliente.get("/").text
        mapa = cliente.get("/placa/mapa_provincia.json").json()
        assert mapa["provincia"] and mapa["vecinas"]
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM pronostico_emision WHERE huella LIKE 'prov-%'")
            conn.commit()


def test_claves_iniciales_para_el_lanzamiento(cliente, cuentas, capsys):
    """Una clave temporal DISTINTA a cada uno que no tiene; los que ya tienen
    no se tocan (salvo --todos); y cada uno entra con la suya."""
    m = cuentas
    try:
        m.main(["clave", "--email", "beto@gmail.com"])            # Beto ya tiene clave: no se la cambia
        capsys.readouterr()
        assert m.main(["claves-iniciales"]) == 0
        sal = capsys.readouterr().out
        filas = {l.split()[-2]: l.split()[-1] for l in sal.splitlines() if "@" in l}   # mail -> clave
        assert "beto@gmail.com" not in filas and "ana@gmail.com" in filas
        assert len(set(filas.values())) == len(filas)                # todas distintas
        temp = m._leer("SELECT email, clave_temporal FROM usuario WHERE activo AND email = ANY(%s)", (list(filas),))
        assert all(u["clave_temporal"] for u in temp)
        cliente.cookies.clear()
        r = cliente.post("/auth/clave", json={"email": "ana@gmail.com", "clave": filas["ana@gmail.com"]}, headers=X)
        assert r.status_code == 200 and r.json()["temporal"] is True
        # Repetir: ya no queda nadie sin clave.
        m.main(["claves-iniciales"])
        assert "No hay usuarios activos sin clave" in capsys.readouterr().out
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("UPDATE usuario SET clave = NULL, clave_temporal = false")
            conn.commit()
        cliente.cookies.clear()


def test_capas_de_dibujo_por_persona(cliente, cuentas, monkeypatch, tmp_path):
    """Cada uno dibuja en su capa: privada (los demás no la ven), compartida
    (la ven con su nombre, sin poder tocarla), vacía = borrada. Anda también
    en la copia pública, y sin sesión no."""
    from meteo.web import app as web
    cfg = tmp_path / "cartas.yaml"
    cfg.write_text("productos:\n  - {id: b_rv, nombre: V, fuente: bentley, dominio: southamer, variable: rel_vort}\n")
    monkeypatch.setattr(web, "CARTAS_CONFIG", str(cfg))
    m = cuentas
    q = {"producto": "b_rv", "ts": "2026-10-12T12:00:00Z"}
    frente = {"ancho": 1000, "alto": 750, "elementos": [{"tipo": "frente", "clase": "frio", "lado": 1, "puntos": [[100, 100], [300, 250]]}]}
    centro = {"ancho": 1000, "alto": 750, "elementos": [{"tipo": "centro", "letra": "A", "x": 500, "y": 400}]}
    try:
        cliente.cookies.clear()
        assert cliente.put("/api/yo/capa", params=q, json={"dibujo": frente}, headers=X).status_code == 401
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        assert cliente.put("/api/yo/capa", params=q, json={"dibujo": frente}).status_code == 403          # sin X-Pedido
        assert cliente.put("/api/yo/capa", params=q, json={"dibujo": frente}, headers=X).json()["elementos"] == 1
        assert cliente.put("/api/yo/capa", params={**q, "producto": "otra"}, json={"dibujo": frente}, headers=X).status_code == 404
        assert cliente.put("/api/yo/capa", params=q, json={"dibujo": {**frente, "elementos": [{"tipo": "<script>"}]}},
                           headers=X).status_code == 400
        [mia] = cliente.get("/api/yo/capas", params={"ts": q["ts"]}).json()["capas"]
        assert mia["mia"] and not mia["compartida"] and mia["autor"] == "Ana"
        # Beto no la ve (privada); dibuja la suya en la misma carta: no pisa la de Ana.
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        assert cliente.get("/api/yo/capas", params={"ts": q["ts"]}).json()["capas"] == []
        cliente.put("/api/yo/capa", params=q, json={"dibujo": centro}, headers=X)
        # Ana la comparte: Beto la ve, con su nombre, y no es "mía".
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        assert cliente.get("/api/yo/capas", params={"ts": q["ts"]}).json()["capas"][0]["dibujo"]["elementos"][0]["tipo"] == "frente"
        cliente.put("/api/yo/capa", params=q, json={"dibujo": frente, "compartida": True}, headers=X)
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        capas = {(c["autor"], c["mia"]): c for c in cliente.get("/api/yo/capas", params={"ts": q["ts"]}).json()["capas"]}
        assert set(capas) == {("Ana", False), ("Beto", True)}
        assert capas[("Beto", True)]["dibujo"]["elementos"][0]["tipo"] == "centro"          # la suya, intacta
        # En la copia pública también se guarda (es de cada cuenta); vacía = se borra.
        monkeypatch.setattr(web, "WEB_MODO", "cartas")
        assert cliente.put("/api/yo/capa", params=q, json={"dibujo": {**centro, "elementos": []}}, headers=X).json()["elementos"] == 0
        assert [c["autor"] for c in cliente.get("/api/yo/capas", params={"ts": q["ts"]}).json()["capas"]] == ["Ana"]
    finally:
        monkeypatch.setattr(web, "WEB_MODO", "completo")
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM carta_capa")
            conn.commit()
        cliente.cookies.clear()


def test_agenda_del_mes_y_del_dia(cliente, cuentas, monkeypatch, tmp_path):
    """El calendario cuenta, por día, las notas (propias y compartidas, no las
    privadas ajenas), los dibujos, los pronósticos y lo observado; la ficha
    del día trae todo junto."""
    from meteo.web import app as web
    cfg = tmp_path / "cartas.yaml"
    cfg.write_text("productos:\n  - {id: b_rv, nombre: Vorticidad, nivel: 500 hPa, fuente: bentley, dominio: southamer, variable: rel_vort}\n")
    monkeypatch.setattr(web, "CARTAS_CONFIG", str(cfg))
    m = cuentas
    dibujo = {"ancho": 1000, "alto": 750, "elementos": [{"tipo": "centro", "letra": "B", "x": 1, "y": 1}]}
    with m._pools["e"].connection() as conn:
        conn.execute("""INSERT INTO pronostico_emision (ciudad, fecha_pronostico, publicado_por, contenido, huella, hora_emision)
                        VALUES ('Ciudad Agenda', '2026-03-17', 'AnaP', '{}', 'agenda-1', '07:40')""")
        conn.execute("""INSERT INTO verif_observado (ciudad, fecha, elemento, valor, categoria) VALUES
                        ('Ciudad Agenda', '2026-03-17', 'pp', 1, 'SI'), ('Ciudad Agenda', '2026-03-17', 'tmax_urbana', 24.5, NULL),
                        ('Ciudad Agenda', '2026-03-17', 'etiquetas', 2, 'tormenta,frente_frio')""")
        conn.commit()
    try:
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        cliente.post("/api/yo/notas", json={"tipo": "vi", "texto": "privada de Beto", "fecha_evento": "2026-03-17"}, headers=X)
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        cliente.post("/api/yo/notas", json={"tipo": "vi", "texto": "la mía", "fecha_evento": "2026-03-17"}, headers=X)
        cliente.post("/api/yo/notas", json={"tipo": "vi", "texto": "compartida", "fecha_evento": "2026-03-17", "compartida": True}, headers=X)
        # 17/3 a las 00 UTC = 16/3 21 hs en Argentina: va al 16 (día local).
        cliente.put("/api/yo/capa", params={"producto": "b_rv", "ts": "2026-03-17T00:00:00Z"}, json={"dibujo": dibujo}, headers=X)
        cliente.put("/api/yo/capa", params={"producto": "b_rv", "ts": "2026-03-17T12:00:00Z"}, json={"dibujo": dibujo}, headers=X)
        assert cliente.get("/api/yo/agenda", params={"mes": "2026-1"}).status_code == 400
        dias = cliente.get("/api/yo/agenda", params={"mes": "2026-03"}).json()["dias"]
        d = dias["2026-03-17"]
        assert (d["notas_mias"], d["notas_grupo"], d["capas_mias"], d["pronosticos"]) == (2, 0, 1, 1)
        assert d["lluvia"] == ["Ciudad Agenda"] and d["etiquetas"] == ["tormenta", "frente_frio"]
        assert dias["2026-03-16"]["capas_mias"] == 1
        f = cliente.get("/api/yo/agenda/dia", params={"fecha": "2026-03-17"}).json()
        assert sorted(n["texto"] for n in f["notas"]) == ["compartida", "la mía"]          # no la privada de Beto
        assert f["capas"][0]["nombre"] == "Vorticidad" and f["capas"][0]["mia"]
        assert f["pronosticos"][0]["firma"] == "AnaP" and f["pronosticos"][0]["usuario"]["nombre"] == "Ana"
        o = f["observado"]["Ciudad Agenda"]
        assert {k: o[k] for k in ("pp", "tmax_urbana", "etiquetas")} == {"pp": "SI", "tmax_urbana": 24.5, "etiquetas": "tormenta,frente_frio"}
        assert [x["nombre"] for x in o["situacion"]] == ["Tormenta", "Paso de frente frío"]
        # Beto ve la compartida de Ana como "del grupo".
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        d = cliente.get("/api/yo/agenda", params={"mes": "2026-03"}).json()["dias"]["2026-03-17"]
        assert (d["notas_mias"], d["notas_grupo"], d["capas_mias"], d["capas_grupo"]) == (1, 1, 0, 0)
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM pronostico_emision WHERE huella = 'agenda-1'")
            conn.execute("DELETE FROM verif_observado WHERE ciudad = 'Ciudad Agenda'")
            conn.execute("DELETE FROM carta_capa")
            conn.execute("DELETE FROM nota WHERE fecha_evento = '2026-03-17'")
            conn.commit()
        cliente.cookies.clear()


def test_marcas_sobre_las_series(cliente, cuentas, monkeypatch):
    """Un momento o un período con texto, de una ciudad o una estación:
    privada salvo que se comparta, solo la edita/borra quien la hizo, y aparece
    en la agenda del día."""
    m = cuentas
    q = {"ambito": "ciudad:La Plata", "desde": "2026-03-20T00:00:00Z", "hasta": "2026-03-21T00:00:00Z"}
    try:
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        r = cliente.post("/api/yo/marcas", json={"ambito": "ciudad:La Plata", "desde": "2026-03-20T18:00:00Z",
                                                  "texto": "entra el frente: rota al SO"}, headers=X)
        momento = r.json()["id"]
        periodo = cliente.post("/api/yo/marcas", json={"ambito": "ciudad:La Plata", "desde": "2026-03-20T22:00:00Z",
                                                       "hasta": "2026-03-20T20:00:00Z", "texto": "tormenta", "compartida": True},
                               headers=X).json()["id"]
        assert cliente.post("/api/yo/marcas", json={"ambito": "ciudad:Narnia", "desde": "2026-03-20T18:00:00Z", "texto": "x"},
                            headers=X).status_code == 400
        assert cliente.post("/api/yo/marcas", json={"ambito": "estacion:no_existe", "desde": "2026-03-20T18:00:00Z", "texto": "x"},
                            headers=X).status_code == 400
        assert cliente.post("/api/yo/marcas", json={"ambito": "estacion:omm_87593", "desde": "2026-03-20T18:00:00Z", "texto": ""},
                            headers=X).status_code == 400
        assert cliente.post("/api/yo/marcas", json={"ambito": "estacion:omm_87593", "desde": "2026-03-01T00:00:00Z",
                                                    "hasta": "2026-05-01T00:00:00Z", "texto": "largo"}, headers=X).status_code == 400
        l = cliente.get("/api/yo/marcas", params=q).json()
        assert [(x["texto"], x["mia"], x["compartida"]) for x in l] == [("entra el frente: rota al SO", True, False), ("tormenta", True, True)]
        assert l[1]["desde"].startswith("2026-03-20T20") and l[1]["hasta"].startswith("2026-03-20T22")    # se ordenó
        assert cliente.get("/api/yo/marcas", params={**q, "ambito": "estacion:omm_87593"}).json() == []
        # Agenda: el 20/3 (hora argentina) tiene 2 marcas.
        assert cliente.get("/api/yo/agenda", params={"mes": "2026-03"}).json()["dias"]["2026-03-20"]["marcas"] == 2
        assert len(cliente.get("/api/yo/agenda/dia", params={"fecha": "2026-03-20"}).json()["marcas"]) == 2
        # Beto: ve solo la compartida y no puede tocar las de Ana.
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        l = cliente.get("/api/yo/marcas", params=q).json()
        assert [(x["texto"], x["autor"], x["mia"]) for x in l] == [("tormenta", "Ana", False)]
        assert cliente.put(f"/api/yo/marcas/{periodo}", json={"texto": "mía", "desde": "2026-03-20T20:00:00Z"}, headers=X).status_code == 404
        assert cliente.delete(f"/api/yo/marcas/{periodo}", headers=X).status_code == 404
        # Ana la edita (la vuelve privada) y borra la otra.
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        assert cliente.put(f"/api/yo/marcas/{periodo}", json={"texto": "tormenta fuerte", "desde": "2026-03-20T20:00:00Z",
                                                              "hasta": "2026-03-20T22:00:00Z"}, headers=X).status_code == 200
        assert cliente.delete(f"/api/yo/marcas/{momento}", headers=X).status_code == 200
        assert [(x["texto"], x["compartida"]) for x in cliente.get("/api/yo/marcas", params=q).json()] == [("tormenta fuerte", False)]
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM serie_marca")
            conn.commit()
        cliente.cookies.clear()


def test_buscar_en_lo_anotado(cliente, cuentas, monkeypatch):
    """Sin tildes ni mayúsculas, todas las palabras, en notas (texto y
    etiquetas) y marcas; filtros por tipo, ciudad, fechas y solo mías; nunca
    las privadas de los demás."""
    m = cuentas
    try:
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        cliente.post("/api/yo/notas", json={"tipo": "vi", "texto": "Frente FRÍO privado de Beto", "fecha_evento": "2026-04-02"}, headers=X)
        cliente.post("/api/yo/notas", json={"tipo": "duda", "texto": "¿Por qué el frente frío se frenó?", "fecha_evento": "2026-04-03",
                                            "compartida": True, "contexto": {"ciudad": "Tandil"}}, headers=X)
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        cliente.post("/api/yo/notas", json={"tipo": "vi", "texto": "Pasó el frente", "etiquetas": ["frio"], "fecha_evento": "2026-04-01"}, headers=X)
        cliente.post("/api/yo/marcas", json={"ambito": "ciudad:La Plata", "desde": "2026-04-01T18:00:00Z",
                                             "texto": "Entra el frente frío"}, headers=X)
        assert cliente.get("/api/yo/buscar").status_code == 400
        r = cliente.get("/api/yo/buscar", params={"q": "FRENTE frio"}).json()
        textos = [(x["tipo"], x["texto"]) for x in r["resultados"]]
        assert ("nota", "Frente FRÍO privado de Beto") not in textos                       # privada ajena: no
        assert set(textos) == {("nota", "¿Por qué el frente frío se frenó?"), ("nota", "Pasó el frente"), ("marca", "Entra el frente frío")}
        assert r["resultados"][0]["fecha"] == "2026-04-03" and r["resultados"][0]["tipo_nota"] == "duda"
        assert [x["tipo"] for x in cliente.get("/api/yo/buscar", params={"q": "frente", "tipo": "marcas"}).json()["resultados"]] == ["marca"]
        assert {x["texto"] for x in cliente.get("/api/yo/buscar", params={"q": "frente", "mias": "true"}).json()["resultados"]} == \
            {"Pasó el frente", "Entra el frente frío"}
        assert [x["texto"] for x in cliente.get("/api/yo/buscar", params={"q": "frente", "ciudad": "Tandil"}).json()["resultados"]] == \
            ["¿Por qué el frente frío se frenó?"]
        assert {x["fecha"] for x in cliente.get("/api/yo/buscar", params={"q": "frente", "desde": "2026-04-02"}).json()["resultados"]} == {"2026-04-03"}
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM nota WHERE fecha_evento BETWEEN '2026-04-01' AND '2026-04-03'")
            conn.execute("DELETE FROM serie_marca")
            conn.commit()
        cliente.cookies.clear()


def test_corridas_gfs_fijar_pedir_y_dibujar(cliente, cuentas, monkeypatch, tmp_path):
    """C y D: una corrida vieja se guarda si se fija (📌), si la usa una nota o
    un pronóstico; y se puede pedir que se vuelva a dibujar (la ingesta la
    dibuja de a poco y avisa el estado)."""
    from pathlib import Path
    from meteo.cartas import pronostico
    from meteo.ingesta import db as idb, tareas
    from meteo.web import app as webapp
    m = cuentas
    UTC = timezone.utc
    config = Path(__file__).parent.parent / "config" / "cartas.yaml"
    monkeypatch.setattr(webapp, "CARTAS_CONFIG", str(config))
    monkeypatch.setenv("CARTAS_CONFIG", str(config))
    monkeypatch.setattr(m, "ARCHIVO_DIR", str(tmp_path))
    monkeypatch.setenv("ARCHIVO_DIR", str(tmp_path))
    actual = datetime(2026, 2, 20, 6, tzinfo=UTC)               # la "corrida actual" del archivo de prueba
    tmp = pronostico.empezar(tmp_path, "gfs_pro_mslp_jet")
    pronostico.publicar(tmp_path, "gfs_pro_mslp_jet", tmp, actual, [])
    ing = tareas.Ingesta({"estaciones": []}, idb.conectar(DSN))
    with m._pools["e"].connection() as conn:
        conn.execute("DELETE FROM gfs_corrida")              # la cola arranca vacía
        conn.commit()
    try:
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        e = cliente.get("/api/yo/gfs/corrida", params={"corrida": "2026020100"}).json()
        assert (e["guardados"], e["total"], e["vieja"], e["motivos"], e["estado"]) == (0, 33, True, [], None)
        assert cliente.get("/api/yo/gfs/corrida", params={"corrida": "2026020103"}).status_code == 400
        # C: 📌 fijar (y soltar).
        e = cliente.post("/api/yo/gfs/corrida", json={"corrida": "2026020100", "accion": "fijar"}, headers=X).json()
        assert e["fijada"] and e["motivos"] == ["📌 fijada por Ana"]
        # C: la usa una nota (abierta desde el pronóstico GFS).
        cliente.post("/api/yo/notas", json={"tipo": "vi", "texto": "el GFS adelantó el frente",
                                            "contexto": {"seccion": "gfs", "corrida": "2026020200", "plazo": 48}}, headers=X)
        assert cliente.get("/api/yo/gfs/corrida", params={"corrida": "2026020200"}).json()["motivos"] == ["la usa 1 nota"]
        # D: pedir que se dibuje. La actual y las de antes de 2021, no.
        assert cliente.post("/api/yo/gfs/corrida", json={"corrida": "2026022006", "accion": "dibujar"}, headers=X).status_code == 400
        assert cliente.post("/api/yo/gfs/corrida", json={"corrida": "2020050100", "accion": "dibujar"}, headers=X).status_code == 400
        e = cliente.post("/api/yo/gfs/corrida", json={"corrida": "2026020112", "accion": "dibujar", "plazo": 50}, headers=X).json()
        assert e["estado"] == "pendiente" and e["pedida_por"] == "Ana" and e["en_cola_antes"] == 0
        # Beto: hasta 3 a la vez.
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        for c in ("2026020200", "2026020206", "2026020212"):
            assert cliente.post("/api/yo/gfs/corrida", json={"corrida": c, "accion": "dibujar"}, headers=X).json()["estado"] == "pendiente"
        assert cliente.post("/api/yo/gfs/corrida", json={"corrida": "2026020218", "accion": "dibujar"}, headers=X).status_code == 429
        assert cliente.get("/api/yo/gfs/corrida", params={"corrida": "2026020206"}).json()["en_cola_antes"] == 2
        # La ingesta: qué no se borra.
        with m._pools["e"].connection() as conn:
            eid = conn.execute("""INSERT INTO pronostico_emision (ciudad, fecha_pronostico, publicado_por, contenido, huella, capturado)
                                  VALUES ('Ciudad Corrida', '2026-02-03', 'AnaP', '{}', 'corrida-test', '2026-02-03T10:40:00Z')
                                  RETURNING id""").fetchone()
            conn.commit()
        fijas = ing.corridas_fijas({}, str(tmp_path))
        for c in ("2026020100", "2026020200", "2026020112", "2026020300"):
            assert datetime.strptime(c, "%Y%m%d%H").replace(tzinfo=UTC) in fijas, c
        assert datetime(2026, 2, 3, tzinfo=UTC) not in ing.corridas_fijas({"gfs_fijar_pronosticos": False}, str(tmp_path))
        # Si la corrida de 5 h antes no se dibujó, la tarjeta compara con la anterior: se fija ESA.
        from meteo.cartas import puntos
        puntos.guardar_pronostico(tmp_path, datetime(2026, 2, 2, 18, tzinfo=UTC), {6: {"La Plata": {"sup": {"t": 20}}}})
        fijas = ing.corridas_fijas({}, str(tmp_path))
        assert datetime(2026, 2, 2, 18, tzinfo=UTC) in fijas and datetime(2026, 2, 3, tzinfo=UTC) not in fijas
        assert cliente.get("/api/yo/gfs/corrida", params={"corrida": "2026020218"}).json()["motivos"] == ["había al publicar 1 pronóstico"]
        assert "había" not in " ".join(cliente.get("/api/yo/gfs/corrida", params={"corrida": "2026020300"}).json()["motivos"])
        # Beto no puede soltar lo que fijó Ana (un coordinador sí).
        assert cliente.post("/api/yo/gfs/corrida", json={"corrida": "2026020100", "accion": "soltar"}, headers=X).status_code == 403
        assert cliente.get("/api/yo/gfs/corrida", params={"corrida": "2026020100"}).json()["fijada"]
        # Ni ve cuántas notas privadas ajenas la usan.
        assert cliente.get("/api/yo/gfs/corrida", params={"corrida": "2026020200"}).json()["motivos"] == ["se pidió volver a dibujarla"]
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "coord@gmail.com")
        assert not cliente.post("/api/yo/gfs/corrida", json={"corrida": "2026020100", "accion": "soltar"}, headers=X).json()["fijada"]
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        # La ingesta: dibuja de a poco la más vieja pedida (la de Ana, el plazo pedido primero).
        llamadas, resp = [], iter([(6, 33), (33, 33)])
        from meteo.cartas import descarga
        monkeypatch.setattr(descarga, "dibujar_pedida", lambda cfg, raiz, sesion, t, plazo: (llamadas.append((t, plazo)) or next(resp)))
        assert ing.correr_gfs_pedidos() == 6
        assert llamadas == [(datetime(2026, 2, 1, 12, tzinfo=UTC), 48)]
        e = cliente.get("/api/yo/gfs/corrida", params={"corrida": "2026020112"}).json()
        assert (e["estado"], e["hechos"]) == ("dibujando", 6)
        # Si la descarga normal tiene el lock, vuelve a «pendiente» (no queda «dibujando» sin avance).
        monkeypatch.setattr(descarga, "dibujar_pedida", lambda *a: (_ for _ in ()).throw(descarga.EnCurso("ocupado")))
        assert ing.correr_gfs_pedidos() == 0
        assert cliente.get("/api/yo/gfs/corrida", params={"corrida": "2026020112"}).json()["estado"] == "pendiente"
        monkeypatch.setattr(descarga, "dibujar_pedida", lambda cfg, raiz, sesion, t, plazo: (llamadas.append((t, plazo)) or next(resp)))
        assert ing.correr_gfs_pedidos() == 33
        assert cliente.get("/api/yo/gfs/corrida", params={"corrida": "2026020112"}).json()["estado"] == "lista"
        # NOAA no la tiene -> error, a la vista.
        monkeypatch.setattr(descarga, "dibujar_pedida", lambda *a: (_ for _ in ()).throw(FileNotFoundError("x")))
        ing.correr_gfs_pedidos()
        e = cliente.get("/api/yo/gfs/corrida", params={"corrida": "2026020200"}).json()
        assert e["estado"] == "error" and "NOAA" in e["error"]
    finally:
        ing.conn.close()
        cliente.cookies.clear()
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM gfs_corrida WHERE corrida < '2026-03-01'")
            conn.execute("DELETE FROM pronostico_emision WHERE ciudad = 'Ciudad Corrida'")
            conn.commit()


def test_agenda_situaciones_por_ciudad(cliente, cuentas, monkeypatch):
    """Las etiquetas de lo que pasó son de cada ciudad (de su estación sinóptica):
    el mes las da separadas y la ficha del día con su evidencia y la estación."""
    m = cuentas
    with m._pools["e"].connection() as conn:
        conn.execute("DELETE FROM verif_observado WHERE fecha = '2026-01-14'")
        conn.execute("""INSERT INTO verif_observado (ciudad, fecha, elemento, valor, categoria, estacion_id, detalle) VALUES
            ('La Plata', '2026-01-14', 'etiquetas', 1, 'sudestada', 'omm_87593',
             '{"evidencias": {"sudestada": "7 horas con viento del E o SE"}, "no_evaluadas": ["noche_radiativa"]}'),
            ('Mar del Plata', '2026-01-14', 'etiquetas', 1, 'tormenta', 'omm_87692', '{"evidencias": {"tormenta": "ww 95"}}')""")
        conn.commit()
    try:
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        d = cliente.get("/api/yo/agenda", params={"mes": "2026-01"}).json()["dias"]["2026-01-14"]
        assert d["situacion"] == {"La Plata": ["sudestada"], "Mar del Plata": ["tormenta"]}
        o = cliente.get("/api/yo/agenda/dia", params={"fecha": "2026-01-14"}).json()["observado"]
        assert o["La Plata"]["situacion"] == [{"clave": "sudestada", "nombre": "Sudestada", "evidencia": "7 horas con viento del E o SE"}]
        assert o["La Plata"]["estacion"] == {"id": "omm_87593", "nombre": "La Plata Aero", "omm": "87593"}
        assert o["La Plata"]["no_evaluadas"] == ["Noche radiativa (despejada y en calma)"]
        assert o["Mar del Plata"]["situacion"][0]["nombre"] == "Tormenta"
        s = cliente.get("/api/verificacion/situaciones").json()
        assert {"clave": "sudestada", "nombre": "Sudestada",
                "criterio": "6 horas o más de viento del E o SE de 30 km/h o más"} in s["etiquetas"]
        assert {"ciudad": "La Plata", "estacion": "La Plata Aero", "omm": "87593"} in s["ciudades"]
    finally:
        cliente.cookies.clear()
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM verif_observado WHERE fecha = '2026-01-14'")
            conn.commit()


def test_admin_actividad_y_ultimo_uso(cliente, cuentas, monkeypatch):
    """Administración → Actividad: quién usa la página. El último uso de cada
    sesión se anota solo (como mucho cada 10 min) al usarla."""
    m = cuentas
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
    cliente.get("/api/yo")
    with m._pools["l"].connection() as conn:
        uso = conn.execute("SELECT s.ultimo_uso FROM sesion s JOIN usuario u ON u.id = s.usuario_id WHERE u.email = 'ana@gmail.com'").fetchone()["ultimo_uso"]
    assert uso is not None
    assert cliente.get("/api/yo/admin/actividad").status_code == 403          # Ana no es admin
    with m._pools["e"].connection() as conn:
        conn.execute("UPDATE usuario SET rol = 'admin' WHERE email = 'ana@gmail.com'")
        conn.commit()
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
    d = cliente.get("/api/yo/admin/actividad").json()
    ana = next(p for p in d["personas"] if p["nombre"] == "Ana")
    assert ana["sesiones"] >= 1 and ana["ultimo_uso"] and ana["ultimo_ingreso"]
    assert isinstance(ana["dispositivos"], list) and {"id", "rol", "notas_30d", "pronosticos_30d", "mensajes_30d"} <= set(ana)
    assert "fallidos" in d and ana["copias"] == ["completo"]
    # Visitas: cada carga de la página (/api/modo) cuenta una persona por día y copia; sin cuenta también.
    with m._pools["e"].connection() as conn:
        conn.execute("DELETE FROM visita")
        conn.commit()
    cliente.get("/api/modo", headers={"user-agent": "Mozilla/5.0 (Linux; Android 13) Chrome/120"})
    cliente.get("/api/modo", headers={"user-agent": "Mozilla/5.0 (Linux; Android 13) Chrome/120"})     # la misma persona: no suma
    cliente.cookies.clear()
    cliente.get("/api/modo", headers={"user-agent": "Mozilla/5.0 (iPhone) Safari/604"})                # otra, sin cuenta
    with m._pools["l"].connection() as conn:
        filas = conn.execute("SELECT usuario_id IS NOT NULL AS cuenta, aparato, huella FROM visita ORDER BY cuenta").fetchall()
    assert [(f["cuenta"], f["aparato"]) for f in filas] == [(False, "iPhone · Safari"), (True, "Android · Chrome")]
    assert all(len(f["huella"]) == 24 and "." not in f["huella"] for f in filas)          # nunca la IP
    ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
    v = cliente.get("/api/yo/admin/actividad").json()["visitas"]
    assert v[0]["total"] >= 2 and v[0]["sin_cuenta"] >= 1 and "Ana" in v[0]["quienes"]


def test_capas_sobre_el_pronostico_gfs(cliente, cuentas, monkeypatch, tmp_path):
    """Dibujar sobre una carta del pronóstico GFS: capa "carta@corrida" a la
    hora válida (que tiene que ser un plazo de esa corrida), privada o
    compartida como las de análisis; la corrida queda guardada (fija) y el
    dibujo aparece en la agenda del día válido."""
    from pathlib import Path
    from meteo.ingesta import db as idb, tareas
    from meteo.web import app as webapp
    UTC = timezone.utc
    monkeypatch.setattr(webapp, "CARTAS_CONFIG", str(Path(__file__).parent.parent / "config" / "cartas.yaml"))
    monkeypatch.setattr(cuentas, "ARCHIVO_DIR", str(tmp_path))
    d = {"ancho": 1000, "alto": 750, "elementos": [{"tipo": "frente", "clase": "frio", "lado": 1, "puntos": [[100, 100], [300, 300]]}]}
    url = lambda prod, ts: f"/api/yo/capa?producto={prod}&ts={ts}"
    try:
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        # La corrida del 01/02 00 UTC, +48 h -> válida el 03/02 00 UTC (el 02/02 a las 21 hs).
        assert cliente.put(url("gfs_pro_mslp_jet@2026020100", "2026-02-03T00:00:00Z"), json={"dibujo": d, "compartida": True}, headers=X).json()["elementos"] == 1
        assert cliente.put(url("gfs_pro_mslp_jet@2026020100", "2026-02-03T03:00:00Z"), json={"dibujo": d}, headers=X).status_code == 400   # no es un plazo
        assert cliente.put(url("gfs_pro_mslp_jet@2026020100", "2026-01-31T00:00:00Z"), json={"dibujo": d}, headers=X).status_code == 400   # antes de la corrida
        assert cliente.put(url("gfs_pro_nada@2026020100", "2026-02-03T00:00:00Z"), json={"dibujo": d}, headers=X).status_code == 404
        assert cliente.put(url("gfs_pro_mslp_jet@2026020103", "2026-02-03T00:00:00Z"), json={"dibujo": d}, headers=X).status_code == 400
        assert cliente.put(url("gfs_pro_ivt@2026020100", "2026-02-03T00:00:00Z"), json={"dibujo": d}, headers=X).json()["elementos"] == 1   # privada
        # La capa común a las 4 cartas (también vale; las demás cartas inventadas, no).
        assert cliente.put(url("gfs_pro_las4@2026020100", "2026-02-03T00:00:00Z"), json={"dibujo": d, "compartida": True}, headers=X).json()["elementos"] == 1
        # Beto ve la compartida, no la privada.
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        capas = cliente.get("/api/yo/capas", params={"ts": "2026-02-03T00:00:00Z"}).json()["capas"]
        assert sorted((c["producto"], c["autor"], c["mia"]) for c in capas) == [("gfs_pro_las4@2026020100", "Ana", False),
                                                                                ("gfs_pro_mslp_jet@2026020100", "Ana", False)]
        # La agenda del día válido (02/02, hora argentina) la muestra como del pronóstico, con su corrida y plazo.
        a = cliente.get("/api/yo/agenda/dia", params={"fecha": "2026-02-02"}).json()["capas"]
        assert sorted((c["corrida"], c["plazo"], c["base"], c["autor"]) for c in a) == [("2026020100", 48, "gfs_pro_las4", "Ana"),
                                                                                        ("2026020100", 48, "gfs_pro_mslp_jet", "Ana")]
        assert next(c for c in a if c["base"] == "gfs_pro_las4")["nombre"] == "Las 4 cartas del pronóstico"
        # El estado de la corrida lo dice, y la ingesta no la borra.
        assert "tiene 2 dibujos" in cliente.get("/api/yo/gfs/corrida", params={"corrida": "2026020100"}).json()["motivos"]
        ing = tareas.Ingesta({"estaciones": []}, idb.conectar(DSN))
        try:
            assert datetime(2026, 2, 1, tzinfo=UTC) in ing.corridas_fijas({"gfs_fijar_pronosticos": False}, str(tmp_path))
        finally:
            ing.conn.close()
    finally:
        cliente.cookies.clear()
        with cuentas._pools["e"].connection() as conn:
            conn.execute("DELETE FROM carta_capa WHERE producto LIKE '%%@2026020100'")
            conn.commit()


def test_alta_de_firmas_juntando_las_de_la_misma_persona(cliente, cuentas, monkeypatch, capsys):
    """Una cuenta por persona para las firmas sin cuenta: «Zoe» y «zoé » se
    juntan solas, «Teodoro» y «Teo» porque se lo pedimos, «Equipo Test» no es
    una persona. Cada una con usuario y contraseña temporal distinta; la tabla
    del grupo muestra una fila por persona."""
    m = cuentas
    firmas = (("Zoe", "2026-10-10"), ("zoé ", "2026-10-11"), ("Teodoro", "2026-10-10"), ("Teo", "2026-10-11"),
              ("Equipo Test", "2026-10-10"), ("AnaP2", "2026-10-12"))
    with m._pools["e"].connection() as conn:
        for por, fecha in firmas:
            eid = conn.execute("""INSERT INTO pronostico_emision (ciudad, fecha_pronostico, publicado_por, contenido, huella, capturado)
                                  VALUES ('Ciudad Alta', %s, %s, '{}', %s, %s) RETURNING id""",
                               (fecha, por, f"alta-{por}", fecha + " 08:00Z")).fetchone()["id"]
            conn.execute("""INSERT INTO pronostico_dia (emision_id, fecha, plazo_dias, temp_min, temp_max, periodos)
                            VALUES (%s, %s, 0, 10, 20, '[]')""", (eid, fecha))
            conn.execute("""INSERT INTO verif_observado (ciudad, fecha, elemento, valor, categoria, estacion_id, detalle)
                            VALUES ('Ciudad Alta', %s, 'tmin_urbana', 9, 'madrugada', 'omm_87593', '{}') ON CONFLICT DO NOTHING""", (fecha,))
        conn.commit()
    try:
        opciones = ["--juntar", "Teodoro,Teo", "--juntar", "AnaP,AnaP2", "--excluir", "Equipo Test"]
        m.main(["alta-firmas", "--probar"] + opciones)
        assert "PRUEBA" in capsys.readouterr().out
        assert not m._leer("SELECT 1 FROM usuario WHERE nombre_usuario IN ('zoe', 'teodoro')")
        m.main(["alta-firmas"] + opciones)
        salida = capsys.readouterr().out
        assert "a la cuenta de Ana se le suman las firmas: AnaP2" in salida
        cuentas_nuevas = {u["nombre_usuario"]: u for u in m._leer(
            "SELECT nombre, nombre_usuario, firmas, email, clave_temporal FROM usuario WHERE email LIKE '%%@sin-mail.invalid'")}
        assert sorted(cuentas_nuevas["zoe"]["firmas"]) == ["Zoe", "zoé "]
        assert cuentas_nuevas["teodoro"]["nombre"] == "Teodoro" and sorted(cuentas_nuevas["teodoro"]["firmas"]) == ["Teo", "Teodoro"]
        assert not any("Equipo Test" in u["firmas"] for u in cuentas_nuevas.values())
        assert all(u["clave_temporal"] for u in cuentas_nuevas.values())
        clave = next(l for l in salida.splitlines() if l.startswith("Teodoro")).split()[-1]
        r = cliente.post("/auth/clave", json={"email": "teodoro", "clave": clave}, headers=X)
        assert r.status_code == 200 and r.json()["temporal"]
        # Correrlo de nuevo no duplica nada.
        m.main(["alta-firmas"] + opciones)
        assert "No hay firmas sin cuenta" in capsys.readouterr().out
        # El mail real se pone después.
        assert m.main(["mail", "--email", "teodoro@sin-mail.invalid", "--nuevo", "Teo@Gmail.com"]) == 0
        # Una fila por persona en la tabla del grupo.
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "coord@gmail.com")
        g = cliente.get("/api/yo/pronosticos/grupo?desde=2026-10-01&hasta=2026-10-31").json()["pronosticadores"]
        teo = [x for x in g if x["usuario"] and x["usuario"]["nombre"] == "Teodoro"]
        assert len(teo) == 1 and sorted(teo[0]["firmas"]) == ["Teo", "Teodoro"] and teo[0]["dias"] == 2
        assert [x for x in g if x["firma"] == "Equipo Test"][0]["usuario"] is None
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM usuario WHERE email LIKE '%@sin-mail.invalid' OR email = 'teo@gmail.com'")
            conn.execute("DELETE FROM pronostico_emision WHERE huella LIKE 'alta-%'")
            conn.execute("DELETE FROM verif_observado WHERE ciudad = 'Ciudad Alta'")
            conn.commit()


def test_avisos_campanita_y_celular(cliente, cuentas, monkeypatch):
    """La 🔔: comentarios y reacciones a lo mío (juntados), respuestas a mis
    comentarios, mensajes y preguntas tratadas; nunca por lo que hice yo. Los
    avisos al celular solo a servicios de avisos reales, y se borra la
    suscripción que el celular dio de baja."""
    from meteo.web import avisos
    m = cuentas

    class Ahora:                     # mandar al celular en el momento (en la página va en otro hilo)
        def submit(self, f, *a):
            f(*a)
    monkeypatch.setattr(avisos, "_envios", Ahora())
    enviados = []
    import pywebpush

    class Respuesta:
        status_code = 410

    def webpush_falso(sub, datos, **k):
        enviados.append((sub["endpoint"], json.loads(datos)))
        if "viejo" in sub["endpoint"]:
            raise pywebpush.WebPushException("se fue", response=Respuesta())
    monkeypatch.setattr(pywebpush, "webpush", webpush_falso)
    ids = {r["email"]: r["id"] for r in m._leer("SELECT id, email FROM usuario WHERE email IN ('ana@gmail.com','beto@gmail.com','coord@gmail.com')")}
    with m._pools["e"].connection() as conn:
        eid = conn.execute("""INSERT INTO pronostico_emision (ciudad, fecha_pronostico, publicado_por, contenido, huella, capturado)
                              VALUES ('Ciudad Aviso', '2026-10-10', 'AnaP', '{}', 'aviso-pron', '2026-10-10 08:00Z') RETURNING id""").fetchone()["id"]
        conn.execute("INSERT INTO pronostico_dia (emision_id, fecha, plazo_dias, temp_min, temp_max, periodos) VALUES (%s, '2026-10-10', 0, 10, 20, '[]')", (eid,))
        conn.commit()
    try:
        # Ana: una pregunta compartida y su celular.
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        nid = cliente.post("/api/yo/notas", json={"tipo": "pregunta", "texto": "¿Por qué falló el GFS?", "compartida": True},
                           headers=X).json()["id"]
        assert cliente.post("/api/yo/avisos/celular", json={"endpoint": "https://10.0.0.5/x", "keys": {"p256dh": "a", "auth": "b"}},
                            headers=X).status_code == 400                       # no es un servicio de avisos: no
        for ep in ("https://fcm.googleapis.com/fcm/send/nuevo", "https://web.push.apple.com/viejo"):
            assert cliente.post("/api/yo/avisos/celular", json={"endpoint": ep, "keys": {"p256dh": "a", "auth": "b"}},
                                headers=X).status_code == 200
        cliente.post(f"/api/yo/notas/{nid}/comentarios", json={"texto": "yo misma"}, headers=X)
        d = cliente.get("/api/yo/avisos").json()
        assert d["no_leidas"] == 0 and d["clave_push"]                         # lo propio no avisa
        # Beto y el coordinador comentan; Beto reacciona al pronóstico y le escribe.
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        cb = cliente.post(f"/api/yo/notas/{nid}/comentarios", json={"texto": "Por la convección"}, headers=X).json()["id"]
        cliente.post("/api/yo/reacciones", json={"objeto": "pron|Ciudad Aviso|2026-10-10|AnaP", "tipo": "aplauso"}, headers=X)
        chat = cliente.post("/api/yo/chats", json={"miembros": [ids["ana@gmail.com"]]}, headers=X).json()["id"]
        cliente.post(f"/api/yo/chats/{chat}/mensajes", json={"texto": "¿Viste la vaguada?"}, headers=X)
        cliente.post(f"/api/yo/chats/{chat}/mensajes", json={"texto": "¿Y el frente?"}, headers=X)
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "coord@gmail.com")
        cliente.post(f"/api/yo/notas/{nid}/comentarios", json={"texto": "Lo vemos el jueves", "responde_a": cb}, headers=X)
        cliente.put(f"/api/yo/notas/{nid}/reunion", json={"estado": "tratada", "respuesta": "Faltaban datos"}, headers=X)
        # Lo que ve Ana.
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
        d = cliente.get("/api/yo/avisos").json()
        textos = {a["tipo"]: a["texto"] for a in d["items"]}
        assert d["no_leidas"] == 4                                              # 2 comentarios juntos, reacción, chat, reunión
        assert textos["comentario"].startswith("Coord y Beto comentaron tu nota")
        assert textos["reaccion"] == "Beto reaccionó a tu pronóstico de Ciudad Aviso del 10/10"
        assert textos["mensaje"] == "Beto: «¿Y el frente?»"
        assert textos["reunion"] == "Coord trató tu pregunta en la reunión: «Faltaban datos»"
        # Al celular: cada aviso, y la suscripción vieja (410) se borró.
        assert {e for e, _ in enviados} == {"https://fcm.googleapis.com/fcm/send/nuevo", "https://web.push.apple.com/viejo"}
        assert [x["endpoint"] for x in m._leer("SELECT endpoint FROM push_suscripcion WHERE usuario_id = %s", (ids["ana@gmail.com"],))] \
            == ["https://fcm.googleapis.com/fcm/send/nuevo"]
        assert enviados[-1][1]["url"].startswith("/#aviso-") and enviados[-1][1]["texto"].startswith("Coord trató")
        # Tocar un aviso lleva a esa publicación sola.
        uno = cliente.get(f"/api/yo/muro?objeto=nota:{nid}").json()["items"]
        assert [i["nota"]["id"] for i in uno] == [nid]
        pron = cliente.get("/api/yo/muro", params={"objeto": "pron|Ciudad Aviso|2026-10-10|AnaP"}).json()["items"]
        assert [i["firma"] for i in pron] == ["AnaP"]
        # Leer el chat marca su aviso; "marcar todo" el resto.
        cliente.get(f"/api/yo/chats/{chat}/mensajes")
        assert cliente.get("/api/yo/avisos").json()["no_leidas"] == 3
        cliente.post("/api/yo/avisos/leidas", json={}, headers=X)
        assert cliente.get("/api/yo/avisos").json()["no_leidas"] == 0
        # Beto recibió la respuesta del coordinador a su comentario.
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        assert [a["texto"] for a in cliente.get("/api/yo/avisos").json()["items"]] == ["Coord respondió tu comentario: «Lo vemos el jueves»"]
        # Nadie ve la clave privada en la pestaña Tablas.
        assert ("push_clave", "privada") in m.COLUMNAS_OCULTAS
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM pronostico_emision WHERE huella = 'aviso-pron'")
            conn.execute("DELETE FROM conversacion WHERE id IN (SELECT conversacion_id FROM conversacion_miembro WHERE usuario_id = %s)",
                         (ids["ana@gmail.com"],))
            conn.commit()


def test_notas_con_ubicacion_sobre_las_cartas(cliente, cuentas, monkeypatch):
    """Una nota puede llevar dónde (lat/lon) y cuándo (visto) se vio; se
    valida y se devuelve para dibujarla sobre las cartas de esa hora. Las
    privadas de otros no aparecen."""
    m = cuentas
    cliente.cookies.clear()
    ingresar(cliente, cuentas, monkeypatch, "ana@gmail.com")
    ahora = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    visto = (ahora - timedelta(hours=1)).isoformat()
    n1 = cliente.post("/api/yo/notas", headers=X, json={"tipo": "vi", "texto": "Tormenta con granizo en Ensenada", "compartida": True,
                      "contexto": {"lat": -34.86123456, "lon": -57.9, "visto": visto}}).json()["id"]
    n2 = cliente.post("/api/yo/notas", headers=X, json={"tipo": "vi", "texto": "Solo mía", "compartida": False,
                      "contexto": {"lat": -35.0, "lon": -58.0}}).json()["id"]
    # Basura: fuera de rango, sin lon, hora inválida -> se descarta sin romper la nota
    n3 = cliente.post("/api/yo/notas", headers=X, json={"tipo": "vi", "texto": "Mal cargada", "compartida": True,
                      "contexto": {"lat": 123, "lon": -58, "visto": "ayer"}}).json()["id"]
    n4 = cliente.post("/api/yo/notas", headers=X, json={"tipo": "vi", "texto": "Hora local", "compartida": True,
                      "contexto": {"lat": -34.9, "lon": -57.95, "visto": "2026-11-21T14:30"}}).json()["id"]
    try:
        ctx = {r["id"]: r["contexto"] for r in m._leer("SELECT id, contexto FROM nota WHERE id = ANY(%s)", ([n1, n3, n4],))}
        assert ctx[n1]["lat"] == -34.8612 and ctx[n1]["lon"] == -57.9                   # 4 decimales (~10 m)
        assert "lat" not in ctx[n3] and "lon" not in ctx[n3] and "visto" not in ctx[n3]
        assert ctx[n4]["visto"] == "2026-11-21T17:30+00:00"                               # sin zona = hora argentina
        rango = {"desde": (ahora - timedelta(hours=3)).isoformat(), "hasta": (ahora + timedelta(hours=3)).isoformat()}
        mias = {r["id"]: r for r in cliente.get("/api/yo/notas/mapa", params=rango).json()}
        assert {n1, n2} <= set(mias) and n3 not in mias
        assert mias[n1]["cuando"].startswith(visto[:16]) and mias[n1]["autor"] == "Ana"
        # Fuera de la ventana (visto hace 1 h; la ventana termina 2 h antes)
        lejos = {"desde": (ahora - timedelta(hours=6)).isoformat(), "hasta": (ahora - timedelta(hours=2)).isoformat()}
        assert n1 not in {r["id"] for r in cliente.get("/api/yo/notas/mapa", params=lejos).json()}
        # Otro usuario: ve la compartida, no la privada de Ana
        cliente.cookies.clear()
        ingresar(cliente, cuentas, monkeypatch, "beto@gmail.com")
        de_beto = {r["id"] for r in cliente.get("/api/yo/notas/mapa", params=rango).json()}
        assert n1 in de_beto and n2 not in de_beto
        # Contada DESPUÉS de verla (n4: escrita hoy, vista el 21/11 14:30): aparece en esa hora, no en la de hoy
        de_entonces = {r["id"] for r in cliente.get("/api/yo/notas/mapa", params={"desde": "2026-11-21T15:00:00Z", "hasta": "2026-11-21T20:00:00Z"}).json()}
        assert n4 in de_entonces and n1 not in de_entonces
        # Rango absurdo
        assert cliente.get("/api/yo/notas/mapa", params={"desde": rango["desde"], "hasta": (ahora + timedelta(days=9)).isoformat()}).status_code == 400
    finally:
        with m._pools["e"].connection() as conn:
            conn.execute("DELETE FROM nota WHERE id = ANY(%s)", ([n1, n2, n3, n4],))
            conn.commit()
