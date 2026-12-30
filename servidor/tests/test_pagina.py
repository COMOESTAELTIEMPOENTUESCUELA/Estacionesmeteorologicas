"""🏫 Administración de la página de las escuelas: permisos, noticias, galería
(lo publicado es lo único que se ve afuera) y la descarga de datos de las EMAs."""
import base64
import io
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import pytest

from test_cuentas import DSN, X, cuentas, ingresar  # noqa: F401  (fixture)

pytestmark = pytest.mark.skipif(not DSN, reason="sin TEST_DATABASE_URL")
CONFIG = Path(__file__).resolve().parents[1] / "config" / "estaciones.yaml"


def _img():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (800, 500), (200, 120, 40)).save(b, "PNG")
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


@pytest.fixture
def pagina(cliente, tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHIVO_DIR", str(tmp_path))
    monkeypatch.setenv("ESTACIONES_CONFIG", str(CONFIG))
    with psycopg.connect(DSN) as conn:
        conn.execute("DELETE FROM pagina_noticia"); conn.execute("DELETE FROM pagina_galeria")
        conn.commit()
    yield cliente
    with psycopg.connect(DSN) as conn:
        conn.execute("DELETE FROM pagina_noticia"); conn.execute("DELETE FROM pagina_galeria")
        conn.execute("UPDATE usuario SET escuelas = false")
        conn.commit()


def test_permisos_noticias_y_galeria(pagina, cuentas, monkeypatch):  # noqa: F811
    c = pagina
    c.cookies.clear()
    ingresar(c, cuentas, monkeypatch, "beto@gmail.com")
    assert c.get("/api/yo/escuelas/yo").json()["puede"] is False
    assert c.get("/api/yo/escuelas/noticias").status_code == 403
    assert c.get("/api/yo/escuelas/permisos").status_code == 403           # solo administradores
    with psycopg.connect(DSN) as conn:
        conn.execute("UPDATE usuario SET escuelas = true WHERE email = 'beto@gmail.com'")
        conn.commit()
    assert c.get("/api/yo/escuelas/yo").json()["puede"] is True
    # Una noticia en borrador, con imagen: afuera no se ve, ni su imagen.
    assert c.post("/api/yo/escuelas/noticias", json={"titulo": "x"}).status_code == 403      # sin X-Pedido
    assert c.post("/api/yo/escuelas/noticias", json={"cuerpo": "sin título"}, headers=X).status_code == 400
    n = c.post("/api/yo/escuelas/noticias", json={"titulo": "Llegó la EMA", "cuerpo": "Párrafo uno.\n\nDos.",
                                                   "imagen": _img()}, headers=X).json()
    assert n["publicada"] is False and n["imagen_url"]
    assert c.get(n["imagen_url"]).status_code == 200                        # quien edita la ve
    c.cookies.clear()
    assert c.get("/api/pagina/noticias").json() == [] and c.get(n["imagen_url"]).status_code == 404
    ingresar(c, cuentas, monkeypatch, "beto@gmail.com")
    n = c.put(f"/api/yo/escuelas/noticias/{n['id']}", json={**n, "publicada": True}, headers=X).json()
    c.cookies.clear()
    pub = c.get("/api/pagina/noticias").json()
    assert [p["titulo"] for p in pub] == ["Llegó la EMA"] and "autor_id" not in pub[0]
    assert c.get(pub[0]["imagen_url"]).headers["content-type"] == "image/jpeg"
    # Galería: un video de YouTube (solo el enlace) y una imagen.
    ingresar(c, cuentas, monkeypatch, "beto@gmail.com")
    assert c.post("/api/yo/escuelas/galeria", json={"tipo": "video", "titulo": "v", "video_url": "https://vimeo.com/1"},
                  headers=X).status_code == 400
    v = c.post("/api/yo/escuelas/galeria", json={"tipo": "video", "titulo": "Armando la EMA", "escuela": "ep23_bavio",
                                                  "video_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=3",
                                                  "publicada": True}, headers=X).json()
    assert v["video_url"] == "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ" and v["escuela_nombre"] == "EP N°23 (Bavío)"
    assert c.post("/api/yo/escuelas/galeria", json={"tipo": "imagen", "titulo": "sin imagen"}, headers=X).status_code == 400
    i = c.post("/api/yo/escuelas/galeria", json={"tipo": "imagen", "titulo": "El pluviómetro", "imagen": _img()}, headers=X).json()
    c.cookies.clear()
    assert [g["titulo"] for g in c.get("/api/pagina/galeria").json()] == ["Armando la EMA"]   # la imagen es borrador
    ingresar(c, cuentas, monkeypatch, "beto@gmail.com")
    assert c.delete(f"/api/yo/escuelas/galeria/{i['id']}", headers=X).json() == {"ok": True}
    assert len(list((Path(__import__("os").environ["ARCHIVO_DIR"]) / "privado/comunidad/pagina").glob("*.jpg"))) == 1   # quedó solo la de la noticia


def test_admin_da_permiso_y_descarga_ema(pagina, cuentas, monkeypatch):  # noqa: F811
    c = pagina
    with psycopg.connect(DSN) as conn:
        conn.execute("UPDATE usuario SET rol = 'admin' WHERE email = 'coord@gmail.com'")
        conn.execute("""INSERT INTO estacion (id, nombre, tipo, red, fuente) VALUES ('ema_prueba_pag', 'EMA de prueba', 'ema',
                        'escuelas', 'thingspeak') ON CONFLICT (id) DO NOTHING""")
        conn.execute("""INSERT INTO observacion (ts, estacion_id, variable, valor) VALUES
                        ('2026-12-20 15:00Z', 'ema_prueba_pag', 'temp', 28.5), ('2026-12-20 15:00Z', 'ema_prueba_pag', 'hum', 40)
                        ON CONFLICT DO NOTHING""")
        conn.commit()
    try:
        c.cookies.clear()
        ingresar(c, cuentas, monkeypatch, "coord@gmail.com")
        assert c.get("/api/yo/escuelas/yo").json()["admin"] is True
        beto = next(u for u in c.get("/api/yo/escuelas/permisos").json() if u["email"] == "beto@gmail.com")
        assert c.post(f"/api/yo/escuelas/permisos/{beto['id']}", json={"escuelas": True}, headers=X).json()["escuelas"] is True
        assert any(e["id"] == "ema_prueba_pag" for e in c.get("/api/yo/escuelas/emas").json())
        r = c.get("/api/yo/escuelas/emas/ema_prueba_pag.csv?desde=2026-12-20&hasta=2026-12-20")
        lineas = r.content.decode("utf-8-sig").splitlines()
        assert lineas[0] == "fecha_hora_argentina,temp,hum" and lineas[1] == "2026-12-20 12:00,28.5,40.0"
        assert c.get("/api/yo/escuelas/emas/ema_prueba_pag.csv?desde=2025-01-01&hasta=2026-12-20").status_code == 400
        c.cookies.clear()
        assert c.get("/api/yo/escuelas/emas/ema_prueba_pag.csv?desde=2026-12-20&hasta=2026-12-20").status_code == 401
    finally:
        with psycopg.connect(DSN) as conn:
            conn.execute("UPDATE usuario SET rol = 'coordinador' WHERE email = 'coord@gmail.com'")
            conn.execute("DELETE FROM observacion WHERE estacion_id = 'ema_prueba_pag'")
            conn.execute("DELETE FROM estacion WHERE id = 'ema_prueba_pag'")
            conn.commit()


def test_cuenta_solo_de_las_escuelas(pagina, cuentas, monkeypatch):  # noqa: F811
    """Dos proyectos, una lista de cuentas: quien es solo de las escuelas usa
    /escuelas y el servidor le niega todo lo del grupo de pronóstico."""
    c = pagina
    with psycopg.connect(DSN) as conn:
        conn.execute("UPDATE usuario SET rol = 'admin' WHERE email = 'coord@gmail.com'")
        conn.execute("DELETE FROM usuario WHERE email = 'docente@escuela.edu.ar'")
        conn.commit()
    try:
        c.cookies.clear()
        ingresar(c, cuentas, monkeypatch, "beto@gmail.com")
        assert c.post("/api/yo/escuelas/cuentas", json={"nombre": "Ana", "email": "docente@escuela.edu.ar"},
                      headers=X).status_code == 403                       # solo administradores
        c.cookies.clear()
        ingresar(c, cuentas, monkeypatch, "coord@gmail.com")
        assert c.post("/api/yo/escuelas/cuentas", json={"nombre": "Ana", "email": "no-es-mail"}, headers=X).status_code == 400
        n = c.post("/api/yo/escuelas/cuentas", json={"nombre": "Ana", "email": "Docente@Escuela.edu.ar"}, headers=X).json()
        assert n["grupo"] is False and n["escuelas"] is True and n["email"] == "docente@escuela.edu.ar"
        # Sumar a alguien que ya está en el grupo: le da el permiso, sigue en el grupo.
        b = c.post("/api/yo/escuelas/cuentas", json={"nombre": "Beto", "email": "beto@gmail.com"}, headers=X).json()
        assert b["grupo"] is True and b["escuelas"] is True
        assert all(p["id"] != n["id"] for p in c.get("/api/yo/usuarios").json())   # no aparece en el grupo
        c.cookies.clear()
        ingresar(c, cuentas, monkeypatch, "docente@escuela.edu.ar")
        assert c.get("/api/yo").json()["usuario"]["nombre"] == "Ana"
        assert c.get("/api/yo/escuelas/yo").json() == {"puede": True, "admin": False, "grupo": False, "nombre": "Ana"}
        assert c.get("/api/yo/escuelas/noticias").status_code == 200
        assert c.get("/api/yo/comunidad/reportes").status_code == 200
        for ruta in ("/api/yo/personas", "/api/yo/usuarios", "/api/yo/avisos"):
            assert c.get(ruta).status_code == 403, ruta                    # nada del grupo
        r = c.get("/", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "/escuelas"
        assert "Panel" in c.get("/escuelas").text
    finally:
        with psycopg.connect(DSN) as conn:
            conn.execute("UPDATE usuario SET rol = 'coordinador' WHERE email = 'coord@gmail.com'")
            conn.execute("DELETE FROM usuario WHERE email = 'docente@escuela.edu.ar'")
            conn.commit()


def test_secciones_editables(pagina, cuentas, monkeypatch):  # noqa: F811
    """🧩 Secciones de la página: esquema, validación, versiones y lo público."""
    c = pagina
    with psycopg.connect(DSN) as conn:
        conn.execute("DELETE FROM pagina_seccion"); conn.execute("DELETE FROM pagina_seccion_version")
        conn.execute("UPDATE usuario SET escuelas = true WHERE email = 'beto@gmail.com'")
        conn.commit()
    c.cookies.clear()
    assert c.get("/api/pagina/secciones").json() == {}                      # nada editado: la página usa su texto
    assert c.get("/api/yo/escuelas/secciones").status_code == 401
    ingresar(c, cuentas, monkeypatch, "beto@gmail.com")
    lista = c.get("/api/yo/escuelas/secciones").json()
    portada = next(s for s in lista if s["clave"] == "portada")
    assert portada["valor"]["resaltado"] == "meteorología" and portada["editada"] is None
    nuevo = {**portada["valor"], "subtitulo": "Hola  escuelas\n\nSegundo párrafo", "titulo": "  Todos   somos  "}
    assert c.put("/api/yo/escuelas/secciones/portada", json=nuevo).status_code == 403          # sin X-Pedido
    r = c.put("/api/yo/escuelas/secciones/portada", json=nuevo, headers=X).json()
    assert r["valor"]["titulo"] == "Todos somos" and r["valor"]["subtitulo"] == "Hola  escuelas\n\nSegundo párrafo"
    assert c.put("/api/yo/escuelas/secciones/portada", json={**nuevo, "titulo": "x" * 200}, headers=X).status_code == 400
    assert c.put("/api/yo/escuelas/secciones/aviso", json={"activo": True, "texto": "Hoy", "enlace": "javascript:alert(1)"},
                 headers=X).status_code == 400
    assert c.put("/api/yo/escuelas/secciones/contadores", json={"items": [{"numero": "1", "texto": "a"}]},
                 headers=X).status_code == 400                               # tienen que ser 4
    assert c.put("/api/yo/escuelas/secciones/nada", json={}, headers=X).status_code == 404
    c.put("/api/yo/escuelas/secciones/portada", json={**nuevo, "titulo": "Segunda"}, headers=X)
    v = c.get("/api/yo/escuelas/secciones/portada/versiones").json()
    assert [x["contenido"]["titulo"] for x in v] == ["Todos somos"]         # la anterior, para deshacer
    c.cookies.clear()
    pub = c.get("/api/pagina/secciones").json()
    assert list(pub) == ["portada"] and pub["portada"]["titulo"] == "Segunda" and "autor" not in pub["portada"]
    with psycopg.connect(DSN) as conn:
        conn.execute("DELETE FROM pagina_seccion"); conn.execute("DELETE FROM pagina_seccion_version")
        conn.commit()
