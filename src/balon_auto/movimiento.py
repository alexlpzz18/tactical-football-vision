"""Candidatos a balón por movimiento: manchas pequeñas que cambian respecto a los dos vecinos."""

import cv2
import numpy as np

from src.balon_auto.parametros import ANCHO_REF, Parametros


def diferencia(antes: np.ndarray, ahora: np.ndarray, despues: np.ndarray) -> np.ndarray:
    """Lo que distingue a `ahora` de sus DOS vecinos (máximo de canales, suavizado 3×3)."""
    d = cv2.min(cv2.absdiff(ahora, antes), cv2.absdiff(despues, ahora))
    return cv2.blur(d.max(axis=2).astype(np.float32), (3, 3))


def diferencia_par(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Diferencia entre dos frames contiguos (para verificar extremos del clip)."""
    d = cv2.absdiff(b, a)
    return cv2.blur(d.max(axis=2).astype(np.float32), (3, 3))


def _fila_mancha(
    x: int,
    y: int,
    v: np.ndarray,
    mascara: np.ndarray,
    bw: int,
    bh: int,
    ba: int,
    xx: np.ndarray,
    yy: np.ndarray,
    anillo: np.ndarray,
    e: float,
) -> tuple[float, ...]:
    """Calcula la fila de 7 atributos de una mancha a partir de su máscara booleana."""
    r = v.shape[0] // 2
    m = np.where(mascara, v, 0)
    s = m.sum()
    return (
        x + (m * xx).sum() / s,
        y + (m * yy).sum() / s,
        v[r, r],
        v[r, r] / (np.percentile(v[anillo], 90) + 1.0),
        v[r, r] / (np.percentile(v[anillo], 50) + 1.0),
        float(np.sqrt(ba)) / e,
        max(bw, bh) / max(min(bw, bh), 1),
    )


def _nucleo_en(
    x: int,
    y: int,
    dif: np.ndarray,
    r: int,
    xx: np.ndarray,
    yy: np.ndarray,
    anillo: np.ndarray,
    e: float,
    lado_nuc: float,
    p: Parametros,
    v: np.ndarray | None = None,
) -> tuple[float, ...] | None:
    """Extrae un núcleo compacto 4-conexo por encima de `nucleo_frac` del pico."""
    if v is None:
        v = dif[y - r : y + r + 1, x - r : x + r + 1]  # noqa: E203
    nuc = (v > v[r, r] * p.nucleo_frac).astype(np.uint8)
    _, et2, st2, _ = cv2.connectedComponentsWithStats(nuc, connectivity=4)
    k2 = et2[r, r]
    cw, ch = st2[k2, cv2.CC_STAT_WIDTH], st2[k2, cv2.CC_STAT_HEIGHT]
    if max(cw, ch) <= lado_nuc:
        ca = st2[k2, cv2.CC_STAT_AREA]
        return _fila_mancha(x, y, v, et2 == k2, cw, ch, ca, xx, yy, anillo, e)
    return None


def candidatos(
    dif: np.ndarray,
    zona: np.ndarray | None,
    p: Parametros,
    con_nucleos: bool = False,
    cajas: np.ndarray | None = None,
) -> np.ndarray | tuple[np.ndarray, np.ndarray]:
    """N×7: x, y, pico, aislamiento (pico/p90 anillo), aislamiento frente a la mediana del anillo,
    tamaño equivalente y relación de aspecto de la mancha (en px de referencia).
    Si `con_nucleos=True`, devuelve `(normales, nucleos)` con los picos fusionados a cuerpos
    cuyo núcleo alto (`nucleo_frac`) sí es compacto (`<= nucleo_lado_max`).
    """
    h, w = dif.shape
    e = w / ANCHO_REF
    r = max(6, round(12 * e))  # media ventana
    yy, xx = np.mgrid[-r : r + 1, -r : r + 1]  # noqa: E203
    anillo = (np.hypot(xx, yy) >= 7 / 12 * r) & (np.hypot(xx, yy) <= r)
    lado = max(3.0, p.lado_max * e)
    lado_nuc = max(2.0, p.nucleo_lado_max * e)
    # Umbral según el ruido del propio frame: el códec del .mp4 deja un suelo de diferencias que
    # cambia de un clip a otro (p99 de 2,5 a 10 niveles). Se mide en una rejilla 1/4 dentro del
    # campo para que los cuerpos que se mueven fuera no lo inflen.
    umbral = p.umbral
    if p.ruido_p99 > 0:
        sub = dif[::4, ::4] if zona is None else dif[::4, ::4][zona[::4, ::4] > 0]
        if sub.size:
            umbral = max(umbral, p.ruido_p99 * float(np.percentile(sub, 99)))
    pico = (dif >= cv2.dilate(dif, np.ones((5, 5)))) & (dif >= umbral)
    if zona is not None:
        pico &= zona > 0
    pico[:r], pico[h - r :], pico[:, :r], pico[:, w - r :] = 0, 0, 0, 0  # noqa: E203
    sal, nucleos = [], []
    for y, x in zip(*np.nonzero(pico)):
        v = dif[y - r : y + r + 1, x - r : x + r + 1]  # noqa: E203
        alto = (v > v[r, r] * 0.5).astype(np.uint8)
        _, et, st, _ = cv2.connectedComponentsWithStats(alto, connectivity=8)
        k = et[r, r]
        bw, bh = st[k, cv2.CC_STAT_WIDTH], st[k, cv2.CC_STAT_HEIGHT]
        if max(bw, bh) <= lado:
            ba = st[k, cv2.CC_STAT_AREA]
            sal.append(_fila_mancha(x, y, v, et == k, bw, bh, ba, xx, yy, anillo, e))
        elif con_nucleos:
            fila = _nucleo_en(x, y, dif, r, xx, yy, anillo, e, lado_nuc, p, v)
            if fila is not None:
                nucleos.append(fila)
    if con_nucleos and cajas is not None and len(cajas):
        vistos: set[tuple[int, int]] = set()
        k3 = np.ones((3, 3))
        for x1, y1, x2, y2 in np.asarray(cajas, float)[:, :4]:
            an, al = x2 - x1, y2 - y1
            rx0 = max(r, int(np.floor(x1 - 0.5 * an)))
            rx1 = min(w - r, int(np.ceil(x2 + 0.5 * an)))
            ry0 = max(r, int(np.floor(y1 - 0.15 * al)))
            ry1 = min(h - r, int(np.ceil(y2 + 0.3 * al)))
            if rx0 >= rx1 or ry0 >= ry1:
                continue
            sub = dif[ry0 - 1 : ry1 + 1, rx0 - 1 : rx1 + 1]  # noqa: E203
            d3 = cv2.dilate(sub, k3)[1:-1, 1:-1]
            roi = dif[ry0:ry1, rx0:rx1]
            m3 = (roi >= d3) & (roi >= p.umbral) & ~pico[ry0:ry1, rx0:rx1]
            if zona is not None:
                m3 &= zona[ry0:ry1, rx0:rx1] > 0
            for dy, dx in zip(*np.nonzero(m3)):
                pt = (ry0 + int(dy), rx0 + int(dx))
                if pt in vistos:
                    continue
                vistos.add(pt)
                fila = _nucleo_en(pt[1], pt[0], dif, r, xx, yy, anillo, e, lado_nuc, p)
                if fila is not None:
                    nucleos.append(fila)
    norm = np.array(sal, float).reshape(-1, 7)
    if con_nucleos:
        return norm, np.array(nucleos, float).reshape(-1, 7)
    return norm
