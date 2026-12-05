"""El WRF del SMN (app/meteo/cartas/wrf.py): lectura parcial por HTTP, la
corrida completa más nueva, la lluvia de 3 h y lo que se guarda."""
import io
import json
from datetime import datetime, timedelta, timezone

import numpy as np

UTC = timezone.utc


class Respuesta:
    def __init__(self, codigo, contenido=b"", encabezados=None):
        self.status_code, self.content, self.headers = codigo, contenido, encabezados or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class SesionArchivo:
    """Sirve un archivo en memoria respetando el encabezado Range (como S3)."""

    def __init__(self, datos):
        self.datos, self.pedidos = datos, []

    def get(self, url, headers=None, timeout=None):
        a, b = headers["Range"].removeprefix("bytes=").split("-")
        a, b = int(a), min(int(b), len(self.datos) - 1)
        self.pedidos.append((a, b))
        return Respuesta(206, self.datos[a:b + 1], {"Content-Range": f"bytes {a}-{b}/{len(self.datos)}"})


def _archivo_h5(variables):
    import h5py
    buf = io.BytesIO()
    with h5py.File(buf, "w") as h:
        for k, v in variables.items():
            h.create_dataset(k, data=v, chunks=v.shape, compression="gzip")
    return buf.getvalue()


def test_lee_solo_lo_pedido_y_recorta():
    from meteo.cartas import wrf
    t2 = np.arange(1 * 40 * 30, dtype="float32").reshape(1, 40, 30)
    otra = np.random.default_rng(0).random((1, 400, 300)).astype("float32")      # una variable grande que no se pide
    datos = _archivo_h5({"T2": t2, "OTRA": otra})
    s = SesionArchivo(datos)
    x = wrf.leer("http://x/f.nc", ("T2",), s, recorte=(5, 10, 2, 6))
    assert np.array_equal(x["T2"], t2[0, 5:10, 2:6])
    bajado = sum(b - a + 1 for a, b in s.pedidos[1:])
    assert bajado < len(datos) * 0.6                     # no bajó la variable grande entera


def test_archivo_que_no_existe():
    import pytest
    from meteo.cartas import wrf

    class Sesion:
        def get(self, url, headers=None, timeout=None):
            return Respuesta(403)
    with pytest.raises(FileNotFoundError):
        wrf.ArchivoRemoto("http://x/no.nc", Sesion())


def test_ultima_corrida_completa():
    from meteo.cartas import wrf
    publicadas = {"2026/12/04/12/WRFDETAR_01H_20261204_12_072"}

    class Sesion:
        def get(self, url, headers=None, timeout=None):
            return Respuesta(206 if any(p in url for p in publicadas) else 403)
    # A las 19 UTC: la de las 18 todavía no está completa; la de las 12 sí.
    assert wrf.ultima_corrida(Sesion(), ahora=datetime(2026, 12, 4, 19, 30, tzinfo=UTC)) == datetime(2026, 12, 4, 12, tzinfo=UTC)
    # Con solo 00 y 12 UTC en la configuración, se saltea la de las 18 y las 06.
    assert wrf.ultima_corrida(Sesion(), (0, 12), ahora=datetime(2026, 12, 5, 1, tzinfo=UTC)) == datetime(2026, 12, 4, 12, tzinfo=UTC)


def test_corrida_entera(tmp_path, monkeypatch):
    """25 plazos (cada 3 h), la lluvia de 3 h = suma de las 3 horas, los valores
    en cada ciudad, un latido por plazo, y no se repite si ya está."""
    from meteo.cartas import wrf
    lat, lon = np.meshgrid(np.linspace(-41, -33, 20), np.linspace(-64, -56, 18), indexing="ij")
    monkeypatch.setattr(wrf, "grilla", lambda raiz, sesion, inicio: (lat, lon))
    monkeypatch.setattr(wrf, "ultima_corrida", lambda sesion, corridas, ahora=None: datetime(2026, 12, 4, 12, tzinfo=UTC))
    pedidos = []

    def leer(url, variables, sesion, recorte=None):
        h = int(url[-6:-3])
        pedidos.append((h, tuple(variables)))
        campos = {v: np.full(lat.shape, 20.0 + h / 10, dtype="float32") for v in variables}
        if "PP" in campos:
            campos["PP"][:] = 1.0 if h % 2 else 0.5          # lluvia de cada hora: 1 mm las impares, 0,5 las pares
        return campos
    monkeypatch.setattr(wrf, "leer", leer)
    zonas_dibujadas = []

    def dibujar(campos, lluvia3, lat_, lon_, inicio, plazo, ciudades, region):
        zonas_dibujadas.append((region, lat_.shape, tuple(ciudades)[:2]))
        return {"lluvia": b"PNG-L", "temp": b"PNG-T"}
    monkeypatch.setattr(wrf, "dibujar", dibujar)
    latidos = []
    assert wrf.correr({"activo": True}, tmp_path, None, ahora=datetime(2026, 12, 4, 16, tzinfo=UTC), latir=lambda: latidos.append(1)) == 100
    d = wrf.carpeta(tmp_path) / "2026120412"
    # Dos zonas (Buenos Aires y todo el dominio), cada una en su carpeta, de los MISMOS datos.
    assert sorted(p.name for p in (d / "bsas").glob("*.png"))[:2] == ["lluvia_f000.png", "lluvia_f003.png"]
    assert len(list((d / "bsas").glob("*.png"))) == 50 and len(list((d / "dominio").glob("*.png"))) == 50
    assert zonas_dibujadas[1][0] == "dominio" and zonas_dibujadas[1][1] == (10, 9)      # todo, de a 2 puntos
    assert "La Plata" in zonas_dibujadas[0][2] or "Junín" in zonas_dibujadas[0][2]
    assert len(latidos) == 25
    # Cada hora se pidió una sola vez; las intermedias, solo la lluvia.
    horas = [h for h, _ in pedidos]
    assert sorted(horas) == list(range(0, 73)) and dict(pedidos)[1] == ("PP",) and len(dict(pedidos)[3]) == 5
    p = json.loads((d / "puntos.json").read_text())
    lp = p["ciudades"]["La Plata"]
    assert lp["3"]["lluvia3"] == 2.5 and lp["6"]["lluvia3"] == 2.0 and lp["0"]["lluvia3"] is None    # 1+0,5+1 y 0,5+1+0,5
    assert lp["12"]["t"] == 21.2 and lp["12"]["lluvia_h"] == [0.5, 1.0, 0.5]
    meta = wrf.corridas(tmp_path)[0]
    assert meta["clave"] == "2026120412" and meta["plazos"][-1] == 72 and [z["id"] for z in meta["zonas"]] == ["bsas", "dominio"]
    pedidos.clear()
    assert wrf.correr({"activo": True}, tmp_path, None) == 0 and not pedidos             # ya estaba
    # Las de hace más de 2 días se borran (siempre queda la más nueva).
    viejo = wrf.carpeta(tmp_path) / "2026113012"; viejo.mkdir()
    wrf.limpiar(tmp_path, datetime(2026, 12, 4, 12, tzinfo=UTC) - timedelta(days=2))
    assert not viejo.exists() and d.exists()


def test_api_del_wrf(cliente, tmp_path, monkeypatch):
    from meteo.cartas import wrf
    from meteo.web import app as web
    monkeypatch.setattr(web, "ARCHIVO_DIR", str(tmp_path))
    assert cliente.get("/api/cartas/wrf").json() == {"corridas": []}
    d = wrf.carpeta(tmp_path) / "2026120412"; d.mkdir(parents=True)
    (d / "corrida.json").write_text(json.dumps({"inicio": "2026-12-04T12:00:00+00:00", "clave": "2026120412",
                                                "plazos": [0, 3], "productos": {"lluvia": "L", "temp": "T"}}))
    c = cliente.get("/api/cartas/wrf").json()["corridas"][0]
    assert c["plantilla"] == "/cartas-img/_wrf/2026120412/{producto}_f{plazo}.png" and c["puntos"].endswith("/puntos.json")
    # Con zonas: cada una en su carpeta.
    (d / "corrida.json").write_text(json.dumps({"inicio": "2026-12-04T12:00:00+00:00", "clave": "2026120412", "plazos": [0],
                                                "zonas": [{"id": "bsas", "nombre": "B"}], "productos": {"lluvia": "L"}}))
    assert cliente.get("/api/cartas/wrf").json()["corridas"][0]["plantilla"] == "/cartas-img/_wrf/2026120412/{zona}/{producto}_f{plazo}.png"
