"""Césped y rayas pintadas, sin colores fijos: el tono del césped se aprende de cada imagen."""

import cv2
import numpy as np


def mascara_cesped(img: np.ndarray) -> np.ndarray:
    """Región de césped: el tono verde dominante de la mitad baja de la imagen, rellenada."""
    h, w = img.shape[:2]
    hsv = cv2.cvtColor(cv2.GaussianBlur(img, (0, 0), 3), cv2.COLOR_BGR2HSV)
    H, S, V = cv2.split(hsv)
    verde = (H > 28) & (H < 95) & (S > 30) & (V > 25)
    zona = verde.copy()
    zona[: int(0.35 * h)] = False
    if zona.sum() < 0.03 * h * w:
        return np.zeros((h, w), np.uint8)
    hist = np.convolve(np.bincount(H[zona], minlength=180), np.ones(7), "same")
    tono = int(np.argmax(hist))
    m = (verde & (np.abs(H.astype(int) - tono) <= 16)).astype(np.uint8)
    k = max(3, w // 640) | 1
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2 * k + 1, 2 * k + 1), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((6 * k + 1, 6 * k + 1), np.uint8))
    cont, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    sal = np.zeros((h, w), np.uint8)
    if cont:
        cv2.drawContours(sal, [max(cont, key=cv2.contourArea)], -1, 255, -1)
    return sal


def respuesta_raya(img: np.ndarray) -> np.ndarray:
    """Cuánto sobresale cada píxel de lo que hay a AMBOS lados (cresta clara), en 4 direcciones
    y 3 grosores.
    """
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)
    # L: la raya blanca es más clara; a: la amarilla (y la blanca) es menos verde que el césped
    g = cv2.GaussianBlur(lab[..., 0] + 1.0 * lab[..., 1], (0, 0), 0.8)
    h, w = g.shape
    mejor = np.zeros_like(g)
    for d in (3, 6, 11):
        for dx, dy in ((1, 0), (0, 1), (0.7, 0.7), (0.7, -0.7)):
            a, b = int(round(dx * d)), int(round(dy * d))
            lados = []
            for s in (1, -1):
                M = np.float32([[1, 0, s * a], [0, 1, s * b]])
                lados.append(
                    g - cv2.warpAffine(g, M, (w, h), borderMode=cv2.BORDER_REPLICATE)
                )
            np.maximum(mejor, np.minimum(*lados), out=mejor)
    return mejor


def rayas(
    img: np.ndarray, cesped: np.ndarray, largo_min: float = 0.018
) -> tuple[np.ndarray, np.ndarray]:
    """(máscara del esqueleto de las rayas, respuesta). El umbral sale del ruido del propio
    césped.
    """
    resp = respuesta_raya(img)
    w = img.shape[1]
    k = max(3, w // 320) | 1
    dentro = cv2.dilate(cesped, np.ones((k, k), np.uint8)) > 0
    if not dentro.any():
        return np.zeros(cesped.shape, np.uint8), resp
    ruido = cv2.blur(np.where(dentro, resp, 0), (61, 61)) / np.maximum(
        cv2.blur(dentro.astype(np.float32), (61, 61)), 1e-3
    )
    m = ((resp > np.maximum(3.0 * ruido, 4.0)) & dentro).astype(np.uint8)
    n, et, st, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    diag = np.hypot(st[:, 2], st[:, 3])
    fina = st[:, 4] / np.maximum(diag, 1) < np.maximum(9.0, 0.06 * diag)  # grosor medio
    buena = (diag >= largo_min * w) & fina
    buena[0] = False
    return adelgazar(buena[et].astype(np.uint8)) * 255, resp


def adelgazar(img: np.ndarray, iteraciones: int = 12) -> np.ndarray:
    """Esqueleto de Zhang-Suen (numpy)."""
    img = img.copy()
    for _ in range(iteraciones):
        antes = img.sum()
        for paso in (0, 1):
            p = np.pad(img, 1)
            n = [
                p[:-2, 1:-1],
                p[:-2, 2:],
                p[1:-1, 2:],
                p[2:, 2:],
                p[2:, 1:-1],
                p[2:, :-2],
                p[1:-1, :-2],
                p[:-2, :-2],
            ]
            b = sum(n)
            a = sum((n[i] == 0) & (n[(i + 1) % 8] == 1) for i in range(8))
            c = (
                (n[0] * n[2] * n[4], n[2] * n[4] * n[6])
                if paso == 0
                else (n[0] * n[2] * n[6], n[0] * n[4] * n[6])
            )
            img[
                (img == 1) & (b >= 2) & (b <= 6) & (a == 1) & (c[0] == 0) & (c[1] == 0)
            ] = 0
        if img.sum() == antes:
            break
    return img
