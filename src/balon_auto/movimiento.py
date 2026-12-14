"""Candidatos a balón por movimiento: manchas pequeñas que cambian respecto a los dos vecinos."""

import cv2
import numpy as np

from src.balon_auto.parametros import ANCHO_REF, Parametros


def diferencia(antes: np.ndarray, ahora: np.ndarray, despues: np.ndarray) -> np.ndarray:
    """Lo que distingue a `ahora` de sus DOS vecinos (máximo de canales, suavizado 3×3)."""
    d = cv2.min(cv2.absdiff(ahora, antes), cv2.absdiff(despues, ahora))
    return cv2.blur(d.max(axis=2).astype(np.float32), (3, 3))


def candidatos(dif: np.ndarray, zona: np.ndarray | None, p: Parametros) -> np.ndarray:
    """N×5: x, y, pico, aislamiento (pico frente al percentil 90 de su anillo) y el mismo frente
    a la mediana del anillo, que aguanta un anillo medio ocupado por piernas en movimiento.
    """
    h, w = dif.shape
    e = w / ANCHO_REF
    r = max(6, round(12 * e))  # media ventana
    yy, xx = np.mgrid[-r : r + 1, -r : r + 1]  # noqa: E203
    anillo = (np.hypot(xx, yy) >= 7 / 12 * r) & (np.hypot(xx, yy) <= r)
    lado = max(3.0, p.lado_max * e)
    pico = (dif >= cv2.dilate(dif, np.ones((5, 5)))) & (dif >= p.umbral)
    if zona is not None:
        pico &= zona > 0
    pico[:r], pico[h - r :], pico[:, :r], pico[:, w - r :] = 0, 0, 0, 0  # noqa: E203
    sal = []
    for y, x in zip(*np.nonzero(pico)):
        v = dif[y - r : y + r + 1, x - r : x + r + 1]  # noqa: E203
        alto = (v > v[r, r] * 0.5).astype(np.uint8)
        _, et, st, _ = cv2.connectedComponentsWithStats(alto, connectivity=8)
        k = et[r, r]
        if max(st[k, cv2.CC_STAT_WIDTH], st[k, cv2.CC_STAT_HEIGHT]) > lado:
            continue
        m = np.where(et == k, v, 0)
        s = m.sum()
        sal.append(
            (
                x + (m * xx).sum() / s,
                y + (m * yy).sum() / s,
                v[r, r],
                v[r, r] / (np.percentile(v[anillo], 90) + 1.0),
                v[r, r] / (np.percentile(v[anillo], 50) + 1.0),
            )
        )
    return np.array(sal, float).reshape(-1, 5)
