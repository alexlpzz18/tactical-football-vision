"""Cámara física: suelo del campo (metros) ↔ píxeles, con dos tipos de óptica.

Parámetros (vector de 8 o 9): X, Y, altura (m), guiñada, cabeceo, giro (rad), f (px), k y
(opcional en cilíndrica) cy (desplazamiento vertical del centro óptico en unidades focales).
- «plana»: cámara normal con distorsión radial ligera (k = k1).
- «cilindrica»: panorama cosido de las cámaras automáticas de banda (hasta 180°); una recta del
campo
  sale curva en la imagen. k = no linealidad horizontal (u = θ·(1 + k·θ²)).

Ejes: x de portería a portería, y de banda a banda, z hacia arriba.
"""

import numpy as np

OPTICAS = ("plana", "cilindrica")


def ejes(q: np.ndarray) -> np.ndarray:
    """Matrices mundo→cámara (N×3×3): filas derecha, abajo y adelante. q es N×8."""
    g, c, r = q[:, 3], q[:, 4], q[:, 5]
    ad = np.stack([np.cos(c) * np.cos(g), np.cos(c) * np.sin(g), -np.sin(c)], 1)
    de = np.stack([np.sin(g), -np.cos(g), np.zeros_like(g)], 1)
    ab = np.cross(ad, de)
    cr, sr = np.cos(r)[:, None], np.sin(r)[:, None]
    return np.stack([cr * de + sr * ab, -sr * de + cr * ab, ad], 1)


def proyectar(q, pts: np.ndarray, optica: str, w: int, h: int) -> np.ndarray:
    """Suelo (…M×2 metros) → píxeles. q de 8 → M×2; q de N×8 → N×M×2. NaN si queda detrás."""
    q = np.asarray(q, float)
    uno = q.ndim == 1
    q = np.atleast_2d(q)
    p = np.broadcast_to(np.asarray(pts, float), (len(q),) + np.shape(pts)[-2:])
    d = np.concatenate(
        [p - q[:, None, :2], np.broadcast_to(-q[:, None, 2:3], p.shape[:2] + (1,))], 2
    )
    x, y, z = np.moveaxis(np.einsum("nij,nmj->nmi", ejes(q), d), 2, 0)
    f, k = q[:, 6:7], q[:, 7:8]
    cy = q[:, 8:9] if q.shape[1] > 8 else 0.0
    with np.errstate(all="ignore"):
        if optica == "cilindrica":
            t = np.arctan2(x, z)
            u, v = t * (1 + k * t * t), y / np.hypot(x, z) + cy
            malo = np.abs(t) > 1.75
        else:
            a, b = x / z, y / z
            r2 = a * a + b * b
            s = 1 + k * r2
            u, v = a * s, b * s
            malo = (z < 0.05) | (
                1 + 3 * k * r2 < 0.2
            )  # detrás, o donde la lente se dobla
    sal = np.stack([w / 2 + f * u, h / 2 + f * v], 2)
    sal[malo] = np.nan
    return sal[0] if uno else sal


def a_suelo_lote(
    Q: np.ndarray, px: np.ndarray, optica: str, w: int, h: int
) -> np.ndarray:
    """Píxeles (M×2) → suelo con cada una de las N cámaras (N×M×2). NaN por encima del horizonte."""
    f, k = Q[:, 6:7], Q[:, 7:8]
    cy = Q[:, 8:9] if Q.shape[1] > 8 else 0.0
    u, v = (px[:, 0] - w / 2) / f, (px[:, 1] - h / 2) / f
    with np.errstate(all="ignore"):
        if optica == "cilindrica":
            t = u
            for _ in range(8):
                t = u / (1 + k * t * t)
            ray = np.stack([np.sin(t), v - cy, np.cos(t)], 2)
        else:
            a, b = u, v
            for _ in range(8 if np.any(k) else 0):
                s = 1 + k * (a * a + b * b)
                a, b = u / s, v / s
            ray = np.stack([a, b, np.ones_like(a)], 2)
        d = np.einsum("nmi,nij->nmj", ray, ejes(Q))
        t = -Q[:, 2:3] / d[..., 2]
        sal = Q[:, None, :2] + t[..., None] * d[..., :2]
    sal[~(t > 0)] = np.nan
    return sal


def a_suelo(q: np.ndarray, px: np.ndarray, optica: str, w: int, h: int) -> np.ndarray:
    """Píxeles (M×2) → suelo (M×2 metros) con una cámara."""
    return a_suelo_lote(np.asarray(q, float)[None], px, optica, w, h)[0]


def homografia(q: np.ndarray, w: int, h: int) -> np.ndarray:
    """H 3×3 píxel RECTIFICADO (sin lente) → metros."""
    q = np.asarray(q, float)
    A = ejes(q[None])[0]
    K = np.array([[q[6], 0, w / 2], [0, q[6], h / 2], [0, 0, 1.0]])
    H = np.linalg.inv(K @ np.c_[A[:, 0], A[:, 1], -A @ q[:3]])
    return H / H[2, 2]
