"""Marcas pintadas de un campo, por modalidad. El reglamento fija las marcas; largo y ancho se
estiman.
"""

from dataclasses import dataclass, replace

import numpy as np


@dataclass(frozen=True)
class Reglamento:
    area: tuple[float, float]  # ancho total, profundidad
    area_chica: tuple[float, float]
    radio: float  # círculo central
    arco: tuple[
        float, float
    ]  # distancia del centro del arco a la línea de fondo, radio
    fuera_juego: (
        float | None
    )  # línea de banda a banda (solo F7): distancia a la línea de fondo
    largo: tuple[float, float]  # rango plausible
    ancho: tuple[float, float]
    tipico: tuple[float, float]


# Variantes que se pintan de verdad; la pipeline prueba todas y se queda con la que explica la
# imagen.
_F11 = Reglamento(
    (40.32, 16.5),
    (18.32, 5.5),
    9.15,
    (11.0, 9.15),
    None,
    (90, 112),
    (50, 75),
    (101, 65),
)
_F7 = Reglamento(
    (26.0, 12.0), (12.0, 3.0), 6.0, (9.0, 6.0), 13.0, (48, 68), (30, 46), (60, 40)
)
REGLAMENTO = {
    "F11": (_F11,),
    "F7": (_F7, replace(_F7, area=(24.0, 11.0), area_chica=(12.0, 4.0))),
}


def marcas(r: Reglamento, largo: float, ancho: float) -> dict[str, np.ndarray]:
    """Nombre → polilínea (N×2, metros)."""
    m = ancho / 2
    sal = {
        "banda_0": [(0, 0), (largo, 0)],
        "banda_1": [(0, ancho), (largo, ancho)],
        "medio": [(largo / 2, 0), (largo / 2, ancho)],
    }
    a = np.linspace(0, 2 * np.pi, 73)
    sal["circulo"] = np.c_[largo / 2 + r.radio * np.cos(a), m + r.radio * np.sin(a)]
    cae = np.arccos(np.clip((r.area[1] - r.arco[0]) / r.arco[1], -1, 1))
    b = np.linspace(-cae, cae, 25)
    for lado, x0, s in (("i", 0.0, 1.0), ("d", largo, -1.0)):
        sal[f"fondo_{lado}"] = [(x0, 0), (x0, ancho)]
        for nom, (an, pr) in (("area", r.area), ("chica", r.area_chica)):
            sal[f"{nom}_{lado}"] = [
                (x0, m - an / 2),
                (x0 + s * pr, m - an / 2),
                (x0 + s * pr, m + an / 2),
                (x0, m + an / 2),
            ]
        sal[f"arco_{lado}"] = np.c_[
            x0 + s * (r.arco[0] + r.arco[1] * np.cos(b)), m + r.arco[1] * np.sin(b)
        ]
        if r.fuera_juego:
            sal[f"fuera_juego_{lado}"] = [
                (x0 + s * r.fuera_juego, 0),
                (x0 + s * r.fuera_juego, ancho),
            ]
    return {k: np.asarray(v, float) for k, v in sal.items()}


def muestrear(pol: np.ndarray, paso: float) -> np.ndarray:
    """Puntos equiespaciados sobre una polilínea."""
    d = np.r_[0, np.cumsum(np.hypot(*np.diff(pol, axis=0).T))]
    t = np.linspace(0, d[-1], max(2, int(round(d[-1] / paso)) + 1))
    return np.c_[np.interp(t, d, pol[:, 0]), np.interp(t, d, pol[:, 1])]
