"""Brillo relativo con selector, pista del árbitro en su identidad y banda del árbitro sola."""

import numpy as np
import pandas as pd

from src.team_classification.arbitro_viterbi import partir_pista
from src.team_classification.banda_arbitro import estimar_banda
from src.team_classification.brillo_relativo import etiquetas_combinadas, seleccionar


def _normal(rng, centro, n):
    return list(rng.normal(centro, 10, n))


def test_selector_se_enciende_con_claro_contra_oscuro_y_no_con_dos_claros():
    rng = np.random.default_rng(0)
    claves = [(f, j) for f in range(100) for j in range(2)]
    etiqueta = {k: ("A" if k[1] == 0 else "B") for k in claves}
    limpias = set(claves)
    a, b = _normal(rng, 40, 100), _normal(rng, -40, 100)
    vrel = {k: (a[k[0]] if k[1] == 0 else b[k[0]]) for k in claves}
    inf = seleccionar(vrel, etiqueta, limpias, 2.0, 50)
    assert inf["activo"] and inf["claro"] == "A"
    # dos equipos más claros que el fondo (blanco contra amarillo puro): no
    c = _normal(rng, 25, 100)
    vrel2 = {k: (a[k[0]] if k[1] == 0 else c[k[0]]) for k in claves}
    assert not seleccionar(vrel2, etiqueta, limpias, 2.0, 50)["activo"]
    # pocas detecciones limpias: no decide
    assert not seleccionar(vrel, etiqueta, set(claves[:40]), 2.0, 50)["activo"]


def test_combinacion_solo_cambia_las_cajas_pequenas():
    etiqueta = {(1, 0): "A", (1, 1): "A", (1, 2): "B"}
    vrel = {(1, 0): -30.0, (1, 1): -30.0, (1, 2): float("nan")}
    alturas = {(1, 0): 15.0, (1, 1): 40.0, (1, 2): 15.0}
    salida = etiquetas_combinadas(vrel, etiqueta, alturas, alto_corte=25.0, claro="A")
    assert salida[(1, 0)] == "B"  # pequeña y más oscura que el fondo: el oscuro
    assert salida[(1, 1)] == "A"  # grande: la etiqueta de siempre
    assert salida[(1, 2)] == "B"  # sin brillo medible: la de siempre


def test_la_pista_del_arbitro_sale_a_su_identidad_con_sus_huecos():
    filas = []
    for t, f in [(0.0, 0), (0.12, 3), (0.24, 6), (0.36, 9), (0.48, 12)]:
        filas.append({"frame": f, "tiempo_s": t, "id_jugador": 7, "equipo": 1,
                      "etiqueta": "B", "x_m": 50.0, "y_m": 30.0,
                      "es_real": 0 if f == 6 else 1})  # fmt: skip
    df = pd.DataFrame(filas)
    nuevo, n = partir_pista(
        df, {(7, 3), (7, 9)}
    )  # la 6 es interpolada entre dos de la pista
    arbitro = nuevo[nuevo.id_jugador != 7]
    assert n == 3 and set(arbitro.frame) == {3, 6, 9}
    assert set(arbitro.etiqueta) == {"otro"} and (arbitro.equipo == 2).all()
    assert set(nuevo[nuevo.id_jugador == 7].frame) == {0, 12}


def _torso(h, s, v, n=40):
    return np.tile(np.array([[h, s, v]], float), (n, 1))


def test_banda_del_arbitro_estimada_sola():
    muestras = []
    for f in range(100):
        # el árbitro, lima (H 45), una persona, por todo el campo
        muestras.append((f, 10.0 + f * 0.8, _torso(45, 180, 200)))
        # un equipo naranja (H 12): varias personas a la vez
        for k in range(5):
            muestras.append((f, 20.0 + 10 * k, _torso(12, 200, 200)))
        # un portero rojo (H 175): una persona, pero siempre en su área
        muestras.append((f, 3.0 + (f % 3), _torso(175, 200, 200)))
        # blancos y negros: sin píxeles vivos
        muestras.append((f, 50.0, _torso(0, 10, 230)))
    res = estimar_banda(muestras, 100, 100.0)
    h0, h1, s0, v0 = res["banda"]
    assert h0 <= 45 <= h1 and s0 >= 60 and v0 >= 150
    # sin nadie que cumpla (solo el equipo de color): no se inventa una banda
    solo_equipo = [m for m in muestras if m[2][0, 0] == 12]
    assert estimar_banda(solo_equipo, 100, 100.0)["banda"] is None
