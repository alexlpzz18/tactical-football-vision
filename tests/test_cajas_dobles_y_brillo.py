"""Diagnóstico de cajas dobles y prueba del brillo relativo (docs/autopsia_f11.md, 3-dic-2026)."""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from diagnostico_cajas_dobles import clasificar  # noqa: E402
from prueba_brillo_relativo import medidas  # noqa: E402


def test_caja_doble_directa_creada_por_fusion_u_otra():
    ancha = (100.0, 50.0, 140.0, 100.0)  # dos personas de 20 px de ancho, de pie
    p1, p2 = (100.0, 50.0, 119.0, 100.0, 0.8), (121.0, 51.0, 140.0, 100.0, 0.7)
    assert clasificar(ancha, [p1, p2])["origen"] == "creada_por_fusion"
    directa = clasificar(ancha, [(100.0, 50.0, 140.0, 99.0, 0.6), p1, p2])
    assert directa["origen"] == "prediccion_directa" and directa["absorbe_individuales"]
    assert clasificar(ancha, [(300.0, 50.0, 320.0, 100.0, 0.9)])["origen"] == "otro"


def test_brillo_relativo_negro_delante_de_valla_azul_es_negativo():
    fondo = np.zeros((10, 6, 3), np.uint8)
    fondo[:] = (200, 120, 40)  # azul de valla (BGR), brillante
    negro = fondo.copy()
    negro[2:8, 1:5] = (30, 30, 30)
    blanco = fondo.copy()
    blanco[2:8, 1:5] = (250, 250, 250)
    mn, mb = medidas(negro, fondo), medidas(blanco, fondo)
    assert mn["valla"] and mb["valla"]
    assert mn["v_rel"] < 0 < mb["v_rel"]
