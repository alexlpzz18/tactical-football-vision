"""El subcaché de fuertes: quita las débiles y cada feature de color sigue a SU caja."""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from subcache_fuertes import solo_fuertes  # noqa: E402


def _det(x, conf):
    return (0.0, 0.0, x, 0.0, x + 10.0, 20.0, conf)


def test_quita_las_debiles_y_renumera_los_colores():
    datos = {
        "cache": [
            {
                "frame_idx": 3,
                "t": 0.1,
                "dets": [_det(0, 0.9), _det(50, 0.2), _det(90, 0.5)],
            }
        ],
        "firma": {"confianza": 0.1},
    }
    colores = {
        (3, 0): np.array([1.0]),
        (3, 1): np.array([2.0]),
        (3, 2): np.array([3.0]),
    }
    nuevo, col = solo_fuertes(datos, colores)
    assert [d[2] for d in nuevo["cache"][0]["dets"]] == [0, 90]
    # la caja de x=90 pasa a j=1 y se lleva SU feature (3), no la de la débil (2)
    assert col[(3, 1)][0] == 3.0 and len(col) == 2
    assert nuevo["firma"]["confianza"] == 0.30
    assert datos["firma"]["confianza"] == 0.1  # el original no se toca
