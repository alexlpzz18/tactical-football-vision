"""La banda de color del árbitro, ESTIMADA SOLA en cada partido (docs/autopsia_f11.md, 3-dic-2026).

La pista Viterbi del árbitro (`arbitro_viterbi.py`) puntúa cada detección por la fracción de su
torso en una banda HSV. Hasta hoy la banda se medía a mano por partido (benjamín 38-48 / 112 /
173; alevín B 32-70 / 60 / 150 con las marcas de Alex). Para que no dependa de config manual:

1. En `n_frames` fotogramas repartidos por el tramo, el torso SIN máscara (`chaleco.torso_hsv`) de
   cada detección dentro del campo; sus píxeles VIVOS (S ≥ 60 y V ≥ 150: un color saturado y
   luminoso; el blanco, el negro y el césped quedan fuera).
2. El tono dominante de cada detección con al menos `min_vivos` de píxeles vivos, en bins de 6 de H.
3. El bin del árbitro: el de MÁS PRESENCIA (fracción de fotogramas con alguna detección de ese tono)
   entre los que (a) lleva como mucho UNA persona a la vez (p95 de detecciones por fotograma ≤ 1;
   un equipo de color son varias) y (b) recorren el campo (rango intercuartílico de x ≥
   `min_rango_x` × largo: un portero de color vive en su área).
4. La banda, con las mismas estadísticas que se usaron a mano en el benjamín: H del p5 al p95 y S, V
   del p5, sobre los píxeles vivos de las detecciones de ese bin (± 1 bin).

Devuelve None si ningún tono cumple (no hay árbitro de color vivo, o no se distingue): entonces la
pista no puede correr y hay que decirlo, no inventar una banda.
"""

from __future__ import annotations

import logging

import numpy as np

logger = logging.getLogger(__name__)

ANCHO_BIN_H = 6
S_VIVO, V_VIVO = 60, 150


def tono_dominante(px: np.ndarray, min_vivos: float) -> tuple[int | None, np.ndarray]:
    """(bin del tono dominante de los píxeles vivos o None, píxeles vivos)."""
    if not len(px):
        return None, px
    vivos = px[(px[:, 1] >= S_VIVO) & (px[:, 2] >= V_VIVO)]
    if len(vivos) < max(1, min_vivos * len(px)):
        return None, vivos
    bins = (vivos[:, 0] // ANCHO_BIN_H).astype(int)
    return int(np.bincount(bins).argmax()), vivos


def estimar_banda(
    muestras: list[tuple[int, float, np.ndarray]],
    n_frames: int,
    largo: float,
    min_vivos: float = 0.10,
    min_presencia: float = 0.20,
    min_rango_x: float = 0.20,
    max_p95_por_frame: float = 1.0,
) -> dict:
    """Banda (H0, H1, S0, V0) desde [(frame, x en metros, píxeles HSV del torso)], con diagnóstico.

    Returns:
        {"banda": [h0, h1, s0, v0] o None, "bin": ..., "candidatos": [...]}.
    """
    por_bin: dict[int, list] = {}
    for f, x, px in muestras:
        b, vivos = tono_dominante(px, min_vivos)
        if b is not None:
            por_bin.setdefault(b, []).append((f, x, vivos))
    candidatos = []
    for b, filas in por_bin.items():
        frames = np.array([f for f, _, _ in filas])
        _, cuentas = np.unique(frames, return_counts=True)
        xs = np.array([x for _, x, _ in filas])
        candidatos.append(
            {
                "bin": b,
                "h": [b * ANCHO_BIN_H, (b + 1) * ANCHO_BIN_H],
                "presencia": round(len(cuentas) / n_frames, 3),
                "p95_por_frame": float(np.percentile(cuentas, 95)),
                "rango_x": round(float(np.subtract(*np.percentile(xs, [75, 25]))), 1),
                "detecciones": len(filas),
            }
        )
    candidatos.sort(key=lambda c: -c["presencia"])
    validos = [
        c
        for c in candidatos
        if c["p95_por_frame"] <= max_p95_por_frame
        and c["rango_x"] >= min_rango_x * largo
        and c["presencia"] >= min_presencia
    ]
    informe = {"banda": None, "bin": None, "candidatos": candidatos[:8]}
    if not validos:
        logger.warning(
            "Banda del árbitro: ningún tono vivo cumple (una persona, todo el campo)"
        )
        return informe
    b = validos[0]["bin"]
    px = np.concatenate(
        [v for bb in (b - 1, b, b + 1) for _, _, v in por_bin.get(bb, [])], axis=0
    )
    h0, h1 = np.percentile(px[:, 0], [5, 95])
    s0, v0 = np.percentile(px[:, 1], 5), np.percentile(px[:, 2], 5)
    informe["banda"] = [
        round(float(h0)),
        round(float(h1)),
        round(float(s0)),
        round(float(v0)),
    ]
    informe["bin"] = b
    logger.info("Banda del árbitro estimada: %s (bin %d)", informe["banda"], b)
    return informe
