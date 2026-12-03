"""Autopsia del exceso: se cuenta lo que la pizarra pinta, y cada ficha va a SU causa."""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import linea_base_mision as lb  # noqa: E402
from autopsia_exceso import causas, fichas_en  # noqa: E402
from autopsia_hoja_exceso import pixel_estimado  # noqa: E402


def _filas(ident, ts, x, etiqueta="A", real=1):
    return [
        {"frame": int(round(t * 10)), "tiempo_s": t, "id_jugador": ident, "etiqueta": etiqueta,
         "x_m": x, "y_m": 10.0, "es_real": real}
        for t in ts
    ]  # fmt: skip


def test_fichas_en_ve_lo_mismo_que_la_pizarra_y_separa_los_puentes(monkeypatch):
    # con el puente de 3 s de antes del 3-dic (hoy la pizarra no cruza huecos > 0,25 s): lo que se
    # prueba es que fichas_en sigue la regla de la pizarra y que distingue los tres tipos
    monkeypatch.setattr(lb, "MAX_HUECO_S", 3.0)
    # id 1 continuo; id 2 con un HUECO de 2 s (la pizarra lo puentea: < 3 s); id 3 interpolado
    df = pd.DataFrame(
        _filas(1, np.arange(0, 5, 0.1), 10.0)
        + _filas(2, list(np.arange(0, 1.05, 0.1)) + list(np.arange(3.0, 5, 0.1)), 20.0)
        + _filas(3, np.arange(0, 5, 0.1), 30.0, real=0)
    ).sort_values(["id_jugador", "tiempo_s"])
    tiempos = np.arange(0.0, 4.9, 0.1)
    sim = lb.simular(df, 0.0, 4.9)
    por_instante = fichas_en(df, tiempos)
    # mismo nº de fichas visibles que la simulación de la pizarra, instante a instante
    visibles = sum(v for v, *_ in sim["fichas"].values())
    assert [len(fs) for fs in por_instante] == list(visibles)
    t2 = [
        f["tipo"] for f in por_instante[20] if f["id"] == 2
    ]  # t = 2,0 s: dentro del hueco
    assert t2 == ["puente"]
    assert {f["tipo"] for f in por_instante[20] if f["id"] == 3} == {"interp"}
    assert {f["tipo"] for f in por_instante[20] if f["id"] == 1} == {"real"}


def test_causas_distingue_equipo_duplicado_y_nadie():
    # GT: dos jugadores de A y uno de B. Sistema, por_equipo = 1: en A pinta 5 fichas.
    gt = {
        10: [
            SimpleNamespace(pos=(10.0, 10.0), team="A", label="player", radio=2.0),
            SimpleNamespace(pos=(30.0, 10.0), team="A", label="player", radio=2.0),
            SimpleNamespace(pos=(50.0, 10.0), team="B", label="player", radio=2.0),
        ]
    }
    df = pd.DataFrame(
        _filas(1, [0.9, 1.0, 1.1], 10.0)  # bien
        + _filas(6, [0.9, 1.0, 1.1], 31.0)  # bien (decide el cruce de nombres: A es A)
        + _filas(2, [0.9, 1.0, 1.1], 11.0)  # duplicado del de x=10
        + _filas(3, [0.9, 1.0, 1.1], 50.0)  # el jugador de B, pintado como A
        + _filas(4, [0.9, 1.0, 1.1], 90.0)  # no hay nadie allí
    ).sort_values(["id_jugador", "tiempo_s"])
    r = causas(df, gt, fps=10.0, por_equipo=1)
    assert r["fichas_por_causa"]["b_duplicado"] == 1
    assert r["fichas_por_causa"]["c_nadie"] == 1
    # con el cruce de nombres que más casa (A es A), la de x=50 es del rival
    assert r["fichas_por_causa"]["a_equipo"] == 1
    assert r["fichas_por_causa"]["bien"] == 2


def test_pixel_estimado_reproduce_una_afinidad_exacta():
    # pie (u, v) = (10 x + 5, 3 y + 100): la afinidad local tiene que recuperarlo
    dets = []
    for x, y in [(0, 0), (10, 0), (0, 10), (10, 10), (5, 5), (20, 3)]:
        u, v = 10 * x + 5, 3 * y + 100
        dets.append((x, y, u - 4, v - 30, u + 4, v, 0.9))
    u, v = pixel_estimado(7.0, 4.0, dets)
    assert abs(u - 75.0) < 1e-6 and abs(v - 112.0) < 1e-6
