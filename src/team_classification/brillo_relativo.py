"""BRILLO RELATIVO al fondo: equipo claro contra equipo oscuro, con selector automático por partido.

docs/autopsia_f11.md (3-dic-2026). En el alevín B (blancos contra NEGROS) el color falla en el
fondo: a 4-7 px de ancho cada píxel mezcla camiseta y valla azul, y un negro delante de la valla
sale azulado como un blanco. Lo que sí separa, sin aprender nada del campo, es si el jugador es
más CLARO o más OSCURO que el fondo que tapa (cámara fija: fondo mediano de la parte). En la hoja
de 300 de Alex: AUC 0,975 (1,0 delante de la valla) con el umbral natural 0; en la franja lejana
88 % contra el 77 % de SigLIP.

Solo vale cuando los dos equipos difieren en BRILLO (en el alevín A, blanco contra amarillo, los
dos son más claros que el césped). Por eso un SELECTOR decide por partido, sin GT, con las
detecciones LIMPIAS (caja por encima de la altura mediana del partido, sin solaparse con otra) y
la etiqueta que ya da el clasificador (que en esa zona acierta ~98 %):
- las medianas de los dos equipos caen a LADOS OPUESTOS de 0 (uno más claro y otro más oscuro que
  su fondo);
- su distancia es ≥ `min_separacion` desviaciones robustas (MAD × 1,4826, conjunta);
- al menos `min_por_equipo` detecciones por equipo.
Criterio fijado ANTES de medir (Alex: nada de umbrales ajustados al alevín B).

Integración: con el selector encendido, en las cajas PEQUEÑAS (alto por debajo de la mediana del
partido, donde SigLIP flojea) vota el brillo relativo; en las grandes, la etiqueta de siempre
(SigLIP si el partido lo usa, si no, el color del recorte).
"""

from __future__ import annotations

import logging

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# Región del torso: la de SigLIP (scripts/colab_embeddings_equipos.py)
TORSO_ALTO, TORSO_ANCHO = (0.15, 0.60), (0.20, 0.80)
UMBRAL_FONDO = 30  # |Δ BGR| por debajo: el píxel es fondo


def v_rel(img: np.ndarray, fondo: np.ndarray, caja) -> float:
    """V mediana del torso que NO es fondo menos la del fondo en esos píxeles (nan si no hay)."""
    h_img, w_img = img.shape[:2]
    x1, y1, x2, y2 = (float(v) for v in caja)
    w, h = x2 - x1, y2 - y1
    a, b = max(0, int(x1 + TORSO_ANCHO[0] * w)), max(0, int(y1 + TORSO_ALTO[0] * h))
    c = min(w_img, int(np.ceil(x1 + TORSO_ANCHO[1] * w)))
    d = min(h_img, int(np.ceil(y1 + TORSO_ALTO[1] * h)))
    if c - a < 1 or d - b < 1:
        return float("nan")
    rec, fon = img[b:d, a:c], fondo[b:d, a:c]
    pp = (
        np.abs(rec.astype(int) - fon.astype(int)).max(axis=2) >= UMBRAL_FONDO
    ).reshape(-1)
    if not pp.any():
        return float("nan")
    v = cv2.cvtColor(rec, cv2.COLOR_BGR2HSV)[..., 2].reshape(-1).astype(float)
    vf = cv2.cvtColor(fon, cv2.COLOR_BGR2HSV)[..., 2].reshape(-1).astype(float)
    return float(np.median(v[pp]) - np.median(vf[pp]))


def alinear(valores_crudos: dict, cache_crudo: list, cache: list) -> dict:
    """{(frame, j del caché del tracking): valor} desde el caché crudo, por igualdad de caja."""
    crudo = {e["frame_idx"]: e["dets"] for e in cache_crudo}
    salida = {}
    for e in cache:
        f = e["frame_idx"]
        cajas = np.array([d[2:6] for d in crudo.get(f, [])], dtype=float).reshape(-1, 4)
        if not len(cajas):
            continue
        for j, det in enumerate(e["dets"]):
            dif = np.abs(cajas - np.asarray(det[2:6], dtype=float)).sum(axis=1)
            k = int(np.argmin(dif))
            if dif[k] < 1e-3 and (f, k) in valores_crudos:
                salida[(f, j)] = float(valores_crudos[(f, k)])
    return salida


def detecciones_limpias(cache: list, alto_min: float) -> set:
    """{(frame, j)}: caja de alto ≥ alto_min que no se solapa con ninguna otra del frame."""
    limpias = set()
    for e in cache:
        cajas = np.array([d[2:6] for d in e["dets"]], float).reshape(-1, 4)
        for j, c in enumerate(cajas):
            if c[3] - c[1] < alto_min:
                continue
            otras = np.delete(cajas, j, axis=0)
            iw = np.clip(
                np.minimum(otras[:, 2], c[2]) - np.maximum(otras[:, 0], c[0]), 0, None
            )
            ih = np.clip(
                np.minimum(otras[:, 3], c[3]) - np.maximum(otras[:, 1], c[1]), 0, None
            )
            if not (iw * ih > 0).any():
                limpias.add((e["frame_idx"], j))
    return limpias


def seleccionar(
    vrel: dict,
    etiqueta_de: dict,
    limpias: set,
    min_separacion: float,
    min_por_equipo: int,
) -> dict:
    """Informe del selector: ¿separan los equipos en brillo relativo? y cuál es el claro."""
    por = {"A": [], "B": []}
    for k in limpias:
        e = etiqueta_de.get(k)
        v = vrel.get(k)
        if e in por and v is not None and not np.isnan(v):
            por[e].append(v)
    a, b = np.array(por["A"]), np.array(por["B"])
    informe = {"n": [len(a), len(b)], "activo": False}
    if min(len(a), len(b)) < min_por_equipo:
        return informe
    ma, mb = float(np.median(a)), float(np.median(b))

    def mad(x):
        return float(np.median(np.abs(x - np.median(x)))) * 1.4826

    s = float(np.sqrt((mad(a) ** 2 + mad(b) ** 2) / 2)) or 1.0
    sep = abs(ma - mb) / s
    informe.update(
        mediana_A=round(ma, 1), mediana_B=round(mb, 1), separacion=round(sep, 2)
    )
    informe["activo"] = bool(ma * mb < 0 and sep >= min_separacion)
    informe["claro"] = "A" if ma > mb else "B"
    return informe


def etiquetas_combinadas(
    vrel: dict, etiqueta_de: dict, alturas: dict, alto_corte: float, claro: str
) -> dict:
    """{(frame, j): 'A'/'B'}: brillo en las cajas pequeñas, la etiqueta de siempre en el resto."""
    oscuro = "B" if claro == "A" else "A"
    salida = {}
    for k, e in etiqueta_de.items():
        v = vrel.get(k)
        if (
            alturas.get(k, alto_corte) < alto_corte
            and v is not None
            and not np.isnan(v)
        ):
            salida[k] = claro if v > 0 else oscuro
        elif e in ("A", "B"):
            salida[k] = e
    return salida


def detecciones_proximas(cache: list, dist_m: float) -> set:
    """{(frame, j)}: detección a menos de `dist_m` m de otra en el mismo frame."""
    out, r2 = set(), float(dist_m) ** 2
    for e in cache:
        if r2 <= 0 or len(e["dets"]) < 2:
            continue
        p = np.array([d[:2] for d in e["dets"]], dtype=float)
        d2 = ((p[:, None, :] - p[None, :, :]) ** 2).sum(axis=2)
        np.fill_diagonal(d2, np.inf)
        out.update(
            (e["frame_idx"], int(j)) for j in np.flatnonzero(d2.min(axis=1) < r2)
        )
    return out


def votos_combinados(
    vrel: dict,
    etiqueta_de: dict,
    alturas: dict,
    alto_corte: float,
    claro: str,
    escala: float,
    contaminadas: set | None = None,
    factor_solape: float = 1.0,
) -> dict[tuple, float]:
    """{(frame, j): voto continuo (>0 = 'A', <0 = 'B')} combinando base y brillo relativo.

    El área del torso escala como h^2: cerca de cámara manda la etiqueta base (SigLIP/color) y
    lejos pesa cada vez más el brillo relativo cuando su señal es clara, sin salto brusco en
    `alto_corte`.
    """
    signo_claro = 1.0 if claro == "A" else -1.0
    esc = max(float(escala), 1.0)
    salida: dict[tuple, float] = {}
    for k, e in etiqueta_de.items():
        if e not in ("A", "B"):
            continue
        base = 1.0 if e == "A" else -1.0
        v = vrel.get(k)
        if v is not None and not np.isnan(v) and alto_corte > 0:
            h = max(float(alturas.get(k, alto_corte)), 1.0)
            peso = max(0.0, min(1.5, (alto_corte / h) ** 2 - 0.5))
            brillo = float(np.clip(float(v) / esc, -1.0, 1.0)) * signo_claro
            voto = base + peso * brillo
        else:
            voto = base
        salida[k] = voto * (
            factor_solape if contaminadas and k in contaminadas else 1.0
        )
    return salida
