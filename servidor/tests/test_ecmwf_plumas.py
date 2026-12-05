"""Las plumas del ensamble del ECMWF (app/meteo/cartas/ecmwf_plumas.py)."""
import json
from datetime import datetime, timezone

UTC = timezone.utc


def test_que_campos_se_piden():
    """Máxima de 15 a 21 hs y mínima de 03 a 09 hs (con los de 3 h hasta +144 h, después los de 6 h),
    y la lluvia acumulada a las 12 UTC de cada día (de 9 a 9 hs)."""
    from meteo.cartas import ecmwf_plumas as ep
    p = ep.pedidos()
    assert ("mx2t3", ("max", 0)) in p[18] and ("mx2t3", ("max", 0)) in p[21]
    assert ("mn2t3", ("min", 0)) in p[9] and ("mn2t3", ("min", 0)) in p[12]
    assert ("mx2t3", ("max", 5)) in p[141] and ("mx2t6", ("max", 6)) in p[168]        # el día 6 ya va cada 6 h
    assert ("mn2t6", ("min", 6)) in p[156]
    assert [k for k in sorted(p) if any(q == "tp" for q, _ in p[k])] == [12, 36, 60, 84, 108, 132, 156, 180]


def test_corrida_entera(tmp_path, monkeypatch, cliente):
    from meteo.cartas import ecmwf_plumas as ep
    from meteo.web import app as web
    monkeypatch.setattr(ep, "ultima_corrida", lambda sesion, ahora=None: datetime(2026, 12, 5, 0, tzinfo=UTC))

    def bajar_paso(inicio, paso, que, sesion, ciudades, region=ep.REGION):
        salida = {}
        for parametro, _ in que:
            for m in range(1, 51):
                if parametro == "tp":
                    v = paso / 12 * 2.0                      # 2 mm cada 12 h, acumulado
                elif parametro.startswith("mx"):
                    v = 30.0 + (paso % 24 == 21) + m / 100   # la de +21 es 1° más alta que la de +18
                else:
                    v = 15.0 - (paso % 24 == 9)              # la de +9 es 1° más baja que la de +12
                salida[(parametro, m)] = {c: v for c in ciudades}
        return salida
    monkeypatch.setattr(ep, "bajar_paso", bajar_paso)
    latidos = []
    assert ep.correr({"activo": True, "hilos": 2}, tmp_path, None, latir=lambda: latidos.append(1)) == len(ep.pedidos())
    d = json.loads((ep.carpeta(tmp_path) / "2026120500.json").read_text())
    lp = d["ciudades"]["La Plata"]
    assert d["fechas"][0] == "2026-12-05" and len(lp["tmax"]) == 50 and len(lp["tmax"][0]) == 7
    assert lp["tmax"][0][0] == 31.0 and lp["tmin"][0][0] == 14.0 and lp["lluvia"][0][0] == 4.0     # máx/mín de los dos, 9 a 9 hs
    assert lp["tmax"][0][6] == 30.0                                       # el día 6, con el campo de 6 h (+168)
    assert len(latidos) == len(ep.pedidos()) and ep.correr({"activo": True}, tmp_path, None) == 0
    monkeypatch.setattr(web, "ARCHIVO_DIR", str(tmp_path))
    r = cliente.get("/api/cartas/gefs").json()
    assert r["corridas"] == [] and r["ecmwf"][0]["url"] == "/cartas-img/_ecmwf_plumas/2026120500.json"
