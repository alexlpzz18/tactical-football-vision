"""Césped y rayas pintadas, sin colores fijos: el tono del césped se aprende de cada imagen."""

import cv2
import numpy as np


def mascara_cesped(img: np.ndarray) -> np.ndarray:
    """Región de césped: el tono verde dominante de la mitad baja de la imagen, rellenada."""
    h, w = img.shape[:2]
    hsv = cv2.cvtColor(cv2.GaussianBlur(img, (0, 0), 3), cv2.COLOR_BGR2HSV)
    H, S, V = cv2.split(hsv)
    # El tono se busca con una saturación mínima muy baja; el umbral de saturación del césped
    # sale después de la propia imagen: un césped apagado (niebla, contraluz, cámara barata)
    # puede tener S ≈ 20-25 y con un 30 fijo la máscara se queda en un trozo del campo.
    tenue = (H > 28) & (H < 95) & (S > 10) & (V > 25)
    zona = tenue.copy()
    zona[: int(0.35 * h)] = False
    if zona.sum() < 0.03 * h * w:
        return np.zeros((h, w), np.uint8)
    # el tono, con los píxeles bien saturados si bastan (los apagados lo desplazan)
    fuerte = zona & (S > 30)
    base = fuerte if fuerte.sum() >= 0.03 * h * w else zona
    hist = np.convolve(np.bincount(H[base], minlength=180), np.ones(7), "same")
    tono = int(np.argmax(hist))
    s_med = float(np.median(S[zona & (np.abs(H.astype(int) - tono) <= 16)]))
    verde = tenue & (S > min(30.0, 0.55 * s_med))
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
    m_filt = buena[et].astype(np.uint8)
    esq = adelgazar(m_filt) * 255
    return _quitar_postes(m_filt, esq, resp, cesped)


def _ancho_en_fila(m: np.ndarray, yi: int, xi: int, r_max: int) -> int:
    w = m.shape[1]
    row = m[yi]
    if row[xi] == 0:
        cand = [xi + d for d in range(-3, 4) if 0 <= xi + d < w and row[xi + d] > 0]
        if not cand:
            return 0
        xi = min(cand, key=lambda c: abs(c - xi))
    izq = der = xi
    while izq > 0 and xi - izq < r_max and row[izq - 1] > 0:
        izq -= 1
    while der + 1 < w and der - xi < r_max and row[der + 1] > 0:
        der += 1
    return der - izq + 1


def _trazar_extremo(
    resp: np.ndarray,
    cesped: np.ndarray,
    x0: float,
    y0: float,
    dx_dy: float,
    dy_sign: int,
    max_steps: int,
    max_gap: int,
) -> tuple[float, int]:
    """Sigue una cresta vertical más allá de un extremo del segmento Hough."""
    h, w = resp.shape
    y_fin, fuera, gap = y0, 0, 0
    for k in range(1, max_steps + 1):
        yy = int(round(y0 + dy_sign * k))
        xx = int(round(x0 + dy_sign * dx_dy * k))
        if not (0 <= yy < h and 0 <= xx < w):
            break
        if resp[yy, max(0, xx - 1) : min(w, xx + 2)].max() > 4.0:  # noqa: E203
            gap, y_fin = 0, float(yy)
            if cesped[yy, xx] == 0:
                fuera += 1
        else:
            gap += 1
            if gap > max_gap:
                break
    return y_fin, fuera


def _quitar_postes(
    m: np.ndarray, esq: np.ndarray, resp: np.ndarray, cesped: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Elimina postes verticales 3D sin tocar líneas del suelo (p. ej. medio campo)."""
    h, w = esq.shape
    segs = cv2.HoughLinesP(
        esq,
        1,
        np.pi / 180,
        threshold=max(25, int(0.06 * h)),
        minLineLength=int(0.10 * h),
        maxLineGap=max(8, int(0.02 * h)),
    )
    if segs is None:
        return esq, resp
    vert = []
    for x1, y1, x2, y2 in segs[:, 0]:
        if y1 > y2:
            x1, y1, x2, y2 = x2, y2, x1, y1
        if y2 > y1 and abs(x2 - x1) <= 0.06 * (y2 - y1):
            vert.append((0.5 * (x1 + x2), float(x1), float(y1), float(x2), float(y2)))
    if not vert:
        return esq, resp
    vert.sort()
    x_tol, y_tol = max(8, int(0.006 * w)), 0.06 * h
    runs = []
    for xm, x1, y1, x2, y2 in vert:
        if runs and abs(xm - runs[-1][0]) <= x_tol and y1 <= runs[-1][4] + y_tol:
            _, rx1, ry1, rx2, ry2 = runs[-1]
            if y1 < ry1:
                rx1, ry1 = x1, y1
            if y2 > ry2:
                rx2, ry2 = x2, y2
            runs[-1] = (0.5 * (rx1 + rx2), rx1, ry1, rx2, ry2)
        else:
            runs.append((xm, x1, y1, x2, y2))
    sal, resp_sal = esq.copy(), resp.copy()
    r_max = max(20, int(0.02 * w))
    for _, x1, y1, x2, y2 in runs:
        dy = y2 - y1
        if dy < 0.12 * h:
            continue
        dx_dy = (x2 - x1) / max(dy, 1.0)
        y_bot, abajo_fuera = _trazar_extremo(
            resp, cesped, x2, y2, dx_dy, 1, int(0.30 * h), 3
        )
        if not (y_bot >= 0.94 * h or abajo_fuera >= max(12, int(0.05 * h))):
            continue
        _, arriba_fuera = _trazar_extremo(
            resp, cesped, x1, y1, dx_dy, -1, int(0.18 * h), 2
        )
        ys = np.linspace(y1 + 0.05 * dy, y2 - 0.05 * dy, max(12, min(60, int(dy))))
        anchos = [
            aw
            for yf in ys
            if 0 <= (yi := int(round(yf))) < h
            and 0 <= (xi := int(round(x1 + dx_dy * (yi - y1)))) < w
            and 0 < (aw := _ancho_en_fila(m, yi, xi, r_max)) <= 35
        ]
        n_top = max(1, (3 * len(anchos)) // 10)
        w_top = float(np.median(anchos[:n_top])) if anchos else 0.0
        w_bot = float(np.median(anchos[-n_top:])) if anchos else 0.0
        xc = int(np.clip(round(x1), 0, w - 1))
        col = np.flatnonzero(cesped[:, xc] > 0)
        y_ctop = int(col[0]) if len(col) else h
        es_poste = (
            arriba_fuera >= max(10, int(0.03 * h))
            or (
                abajo_fuera >= max(12, int(0.05 * h))
                and len(anchos) >= 10
                and w_top >= 0.72 * w_bot
            )
            or (
                y_bot >= 0.94 * h
                and len(anchos) >= 10
                and w_bot >= 3.0
                and w_top >= 0.78 * w_bot
                and (y1 > y_ctop + 0.04 * h or dy >= 0.30 * h)
            )
        )
        if es_poste:
            thick = max(5, int(round(w_bot)) + 4) if anchos else 7
            ya = max(0, int(y1) - 4)
            yb = min(h - 1, int(round(max(y2, y_bot))) + 4)
            xa = int(round(x1 + dx_dy * (ya - y1)))
            xb = int(round(x1 + dx_dy * (yb - y1)))
            cv2.line(sal, (xa, ya), (xb, yb), 0, thickness=thick)
            cv2.line(resp_sal, (xa, ya), (xb, yb), 0.0, thickness=thick)
    return sal, resp_sal


def _limpiar_grupo(m: np.ndarray, w: int) -> np.ndarray:
    n, et, st, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    if n <= 1:
        return m
    diag = np.hypot(st[:, 2], st[:, 3])
    buena = (diag >= 0.01 * w) | (st[:, 4] >= 12)
    buena[0] = False
    return (buena[et] * 255).astype(np.uint8)


def _kmeans_unidad(
    uf: np.ndarray, init: list[np.ndarray], min_n: int, min_sep: float = 0.25
) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """Agrupa vectores unitarios y valida separación entre todos los pares de centroides."""
    centros = []
    for c in init:
        n = float(np.linalg.norm(c))
        if n < 1e-6:
            return None
        centros.append(c / n)
    C = np.stack(centros, 0)
    k_n = len(C)
    for _ in range(15):
        d = np.linalg.norm(uf[:, None] - C[None], axis=2)
        lbl = d.argmin(1)
        nuevos = []
        for k in range(k_n):
            m = lbl == k
            if int(m.sum()) < min_n:
                return None
            ck = uf[m].mean(0)
            nk = float(np.linalg.norm(ck))
            if nk < 1e-6:
                return None
            nuevos.append(ck / nk)
        C = np.stack(nuevos, 0)
    d = np.linalg.norm(uf[:, None] - C[None], axis=2)
    lbl = d.argmin(1)
    meds = [float(np.median(d[lbl == k, k])) for k in range(k_n)]
    for i in range(k_n):
        if int((lbl == i).sum()) < min_n:
            return None
        for j in range(i + 1, k_n):
            sep = float(np.linalg.norm(C[i] - C[j]))
            if sep < min_sep or sep < 1.8 * (meds[i] + meds[j] + 1e-6):
                return None
    return C, d, lbl


def agrupar_rayas(
    img: np.ndarray, mask: np.ndarray, resp: np.ndarray, cesped: np.ndarray
) -> list[np.ndarray]:
    """Agrupa las rayas en hasta 3 colores aprendidos de la imagen (contraste vs césped)."""
    ys, xs = np.nonzero(mask)
    if len(xs) < 200:
        return [mask]
    h, w = mask.shape
    solo = ((cesped > 0) & (cv2.dilate(mask, np.ones((15, 15), np.uint8)) == 0)).astype(
        np.float32
    )
    w_g = cv2.blur(solo, (31, 31))
    fondo = cv2.blur(img.astype(np.float32) * solo[..., None], (31, 31)) / np.maximum(
        w_g[..., None], 1e-3
    )
    med = (
        np.median(img[solo > 0], axis=0).astype(np.float32)
        if solo.any()
        else np.zeros(3, np.float32)
    )
    fondo = np.where(w_g[..., None] > 0.05, fondo, med)
    offs = [(dy, dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1)]
    r_cand = np.stack(
        [
            resp[np.clip(ys + dy, 0, h - 1), np.clip(xs + dx, 0, w - 1)]
            for dy, dx in offs
        ],
        1,
    )
    best = r_cand.argmax(1)
    dys = np.array([o[0] for o in offs])[best]
    dxs = np.array([o[1] for o in offs])[best]
    py, px = np.clip(ys + dys, 0, h - 1), np.clip(xs + dxs, 0, w - 1)
    delta = img[py, px].astype(np.float32) - fondo[py, px]
    norma = np.linalg.norm(delta, axis=1)
    u = delta / np.maximum(norma[:, None], 1e-3)
    fiable = norma >= max(12.0, float(np.percentile(norma, 25)))
    if fiable.sum() < 200:
        return [mask]
    uf = u[fiable]
    uc = uf - uf.mean(0)
    _, _, vt = np.linalg.svd(uc, full_matrices=False)
    proj = uc @ vt[0]
    p25, p75 = np.percentile(proj, [25, 75])
    res2 = _kmeans_unidad(
        uf,
        [uf[proj <= p25].mean(0), uf[proj >= p75].mean(0)],
        max(150, int(0.05 * len(uf))),
    )
    if res2 is None:
        return [mask]
    C, d2, _ = res2
    residuo = d2.min(1) > 0.35
    if int(residuo.sum()) >= max(120, int(0.05 * len(uf))):
        res3 = _kmeans_unidad(
            uf,
            [C[0], C[1], uf[residuo].mean(0)],
            max(120, int(0.04 * len(uf))),
        )
        if res3 is not None:
            C = res3[0]
    da = np.linalg.norm(u[:, None] - C[None], axis=2)
    g_all = da.argmin(1)
    valido = (da.min(1) <= 0.45) | (norma < 15.0)
    grupos = []
    for k in range(len(C)):
        cond = (g_all == k) & valido
        gm = np.zeros((h, w), np.uint8)
        gm[ys[cond], xs[cond]] = 255
        gm = _limpiar_grupo(gm, w)
        if (gm > 0).sum() >= 120:
            grupos.append(gm)
    if len(grupos) < 2:
        return [mask]
    grupos.sort(key=lambda g: int((g > 0).sum()), reverse=True)
    return grupos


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
