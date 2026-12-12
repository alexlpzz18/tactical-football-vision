"""Alto de cada caja respecto al de una persona de pie EN ESE PUNTO del campo.

El alto esperado se aprende del partido: ajuste robusto de log(alto en px) sobre la posición en
metros (normalizada por las medidas del campo), con todas las detecciones seguras de dentro. No hay
píxeles ni umbrales de un campo concreto. Un trozo de cuerpo, un cono o una bota da ~0,3-0,5.
"""

import numpy as np

CONF_MIN = 0.6  # solo detecciones seguras para aprender el alto
MIN_CAJAS = 500


def _base(x, y, largo: float, ancho: float) -> np.ndarray:
    u = np.clip(np.asarray(x, float) / largo, 0.0, 1.0) - 0.5
    v = np.clip(np.asarray(y, float) / ancho, 0.0, 1.0) - 0.5
    return np.c_[
        np.ones_like(u),
        u,
        v,
        u * u,
        v * v,
        u * v,
        u**3,
        v**3,
        u * u * v,
        u * v * v,
        u**4,
    ]


def altos_relativos(
    cache: list[dict], largo: float, ancho: float
) -> dict[tuple[int, int], float]:
    """{(frame, índice de detección): alto / alto esperado}. Vacío si no hay cajas para aprender."""
    claves = [(int(e["frame_idx"]), j) for e in cache for j in range(len(e["dets"]))]
    if not claves:
        return {}
    d = np.array([[*map(float, det[:7])] for e in cache for det in e["dets"]])
    x, y, conf = d[:, 0], d[:, 1], d[:, 6]
    log_alto = np.log(np.maximum(d[:, 5] - d[:, 3], 1e-3))
    ok = (x >= 0) & (x <= largo) & (y >= 0) & (y <= ancho) & (conf > CONF_MIN)
    if ok.sum() < MIN_CAJAS:
        return {}
    base = _base(x, y, largo, ancho)
    a, b, w = base[ok], log_alto[ok], np.ones(int(ok.sum()))
    for _ in range(8):  # mínimos cuadrados repesados (Cauchy): los trozos no mandan
        raiz = np.sqrt(w)
        coef = np.linalg.lstsq(a * raiz[:, None], b * raiz, rcond=None)[0]
        r = b - a @ coef
        s = max(1.4826 * float(np.median(np.abs(r))), 1e-6)
        w = 1.0 / (1.0 + (r / (2.0 * s)) ** 2)
    return dict(zip(claves, np.exp(log_alto - base @ coef).tolist()))
