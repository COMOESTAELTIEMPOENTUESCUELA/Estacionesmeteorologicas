"""Comparador multimodelo (Open-Meteo): se lee bien lo que devuelve la API."""
from datetime import datetime, timezone

from meteo import multimodelo as mm

CIUDADES = {"La Plata": (-34.92, -57.95), "Tandil": (-37.32, -59.13)}
HORAS = [1798588800 + 3600 * i for i in range(3)]


class R:
    def __init__(self, codigo, datos):
        self.status_code, self._d, self.text = codigo, datos, str(datos)

    def json(self):
        return self._d


class Sesion:
    """Imita a Open-Meteo: columnas <variable>_<modelo> con varios modelos,
    <variable> sola con uno; ukmo "no existe" en la API de previos."""
    def __init__(self):
        self.pedidos = []

    def get(self, url, params, timeout):
        self.pedidos.append((url, params["models"]))
        modelos = params["models"].split(",")
        if "previous" in url and "ukmo_seamless" in modelos:
            return R(400, {"error": True, "reason": "Invalid model ukmo_seamless"})
        puntos = []
        for k, _ in enumerate(params["latitude"].split(",")):
            h = {"time": HORAS}
            for v in params["hourly"].split(","):
                for i, m in enumerate(modelos):
                    col = [20 + k + i + j if "temperature" in v else 0.5 * j for j in range(3)]
                    if m == "jma_seamless":
                        col[0] = None
                    h[v if len(modelos) == 1 else f"{v}_{m}"] = col
            puntos.append({"latitude": 0, "longitude": 0, "hourly": h})
        return R(200, puntos)


def test_baja_compara_y_guarda(tmp_path):
    s = Sesion()
    r = mm.bajar(str(tmp_path), s, CIUDADES, ahora=datetime(2026, 12, 30, tzinfo=timezone.utc), esperas=())
    assert r["modelos"] == 7 and r["previos"]
    assert any("ukmo_seamless" in a for a in r["avisos"])                 # en previos, se pidió de a uno
    d = mm.leer(str(tmp_path))
    lp = d["ciudades"]["La Plata"]
    assert lp["horas"] == HORAS
    assert lp["pronostico"]["temperature_2m"]["ecmwf_ifs025"] == [20, 21, 22]
    assert lp["pronostico"]["temperature_2m"]["jma_seamless"][0] is None
    assert d["ciudades"]["Tandil"]["pronostico"]["temperature_2m"]["ecmwf_ifs025"][0] == 21   # cada ciudad la suya
    prev = lp["previos"]["temperature_2m"]
    assert set(prev) == {m for m, _, _ in mm.MODELOS} - {"ukmo_seamless"}
    assert set(prev["gfs_seamless"]) == {"0", "1", "2", "3", "4"} and prev["gfs_seamless"]["0"] == [20, 21, 22]
    # Una sola consulta para todo el pronóstico (todas las ciudades y modelos juntos)
    assert sum(1 for u, _ in s.pedidos if "previous" not in u) == 1


def test_si_open_meteo_no_contesta_no_rompe_lo_anterior(tmp_path):
    class Caida:
        def get(self, *a, **k):
            return R(503, {})
    mm.bajar(str(tmp_path), Sesion(), CIUDADES, esperas=())
    try:
        mm.bajar(str(tmp_path), Caida(), CIUDADES, esperas=())
        raise AssertionError("tenía que fallar")
    except RuntimeError as ex:
        assert "503" in str(ex)
    assert mm.leer(str(tmp_path))["ciudades"]["La Plata"]["horas"] == HORAS   # queda el último bueno
