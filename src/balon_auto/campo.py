"""Geometría: dónde puede estar el balón, a partir de la calibración de `homografia_auto`."""

import cv2
import numpy as np

from src.balon_auto.parametros import ANCHO_REF, Parametros
from src.homografia_auto import camara


def proyectar_3d(cal, xyz: np.ndarray) -> np.ndarray:
    """Puntos (metros, z hacia arriba) → píxeles. Un punto a altura z se ve como uno del suelo
    desde una cámara z metros más baja."""
    w, h = cal.tamano
    sal = np.empty((len(xyz), 2))
    for z in np.unique(xyz[:, 2]):
        q = np.array(cal.camara, float)
        q[2] -= z
        n = xyz[:, 2] == z
        sal[n] = camara.proyectar(q, xyz[n, :2], cal.optica, w, h)
    return sal


def zona_de_juego(cal, p: Parametros) -> np.ndarray:
    """Máscara donde puede haber balón: el césped + margen, levantado hasta la altura máxima.

    Se levanta solo hacia arriba y sin engordar los bordes: justo debajo de la banda cercana
    está el público, y sus cabezas se mueven como un balón.
    """
    w, h = cal.tamano
    m, n = p.margen_campo, 200
    u = np.linspace(0, 1, n)
    x0, x1, y0, y1 = -m, cal.largo + m, -m, cal.ancho + m
    esquinas = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]])
    suelo = np.vstack(
        [a + (b - a) * u[:, None] for a, b in zip(esquinas[:-1], esquinas[1:])]
    )
    zona = np.zeros((h, w), np.uint8)
    antes = None
    for z in np.arange(0, p.altura_max + 0.01, 0.25):
        px = proyectar_3d(cal, np.column_stack([suelo, np.full(len(suelo), z)]))
        bien = np.isfinite(px).all(1)
        px = np.where(bien[:, None], np.clip(px, -4 * w, 4 * w), 0).astype(np.int32)
        if antes is None:
            if bien.all():
                cv2.fillPoly(zona, [px], 1)
        else:  # paredes del prisma entre la altura anterior y esta
            abajo, ok = antes
            for i in range(len(px)):
                j = (i + 1) % len(px)
                if bien[i] and bien[j] and ok[i] and ok[j]:
                    cara = np.array([px[i], px[j], abajo[j], abajo[i]])
                    cv2.fillConvexPoly(zona, cv2.convexHull(cara), 1)
        antes = px, bien
    return zona


def en_zona(zona: np.ndarray | None, x: float, y: float) -> bool:
    """¿La posición cae dentro de la máscara? Sin calibración no hay máscara: todo vale."""
    if zona is None:
        return True
    i, j = int(round(y)), int(round(x))
    return 0 <= i < zona.shape[0] and 0 <= j < zona.shape[1] and bool(zona[i, j])


def fuera_del_campo(cal, px: np.ndarray, margen: float = 2.0) -> np.ndarray:
    """¿La vertical del píxel pisa fuera del campo? (También si está sobre el horizonte.)"""
    g = cal.pixel_a_metros(px)
    with np.errstate(invalid="ignore"):
        den = (g > -margen).all(1) & (g < [cal.largo + margen, cal.ancho + margen]).all(
            1
        )
    return ~den


def sobre_persona(px: np.ndarray, cajas: np.ndarray) -> np.ndarray:
    """¿Cae en la cabeza o el torso de alguien? Los pies no cuentan: ahí puede estar el balón."""
    if not len(cajas):
        return np.zeros(len(px), bool)
    x, y = px[:, :1], px[:, 1:2]
    x1, y1, x2, y2 = np.asarray(cajas, float)[:, :4].T
    an, al = x2 - x1, y2 - y1
    return (
        (x > x1 - 0.15 * an)
        & (x < x2 + 0.15 * an)
        & (y > y1 - 0.12 * al)
        & (y < y1 + 0.7 * al)
    ).any(1)


def en_persona(px: np.ndarray, cajas: np.ndarray) -> np.ndarray:
    """¿Cae dentro de la caja de alguien (incluidos piernas y pies)?"""
    if not len(cajas) or not len(px):
        return np.zeros(len(px), bool)
    x, y = px[:, :1], px[:, 1:2]
    x1, y1, x2, y2 = np.asarray(cajas, float)[:, :4].T
    return ((x >= x1) & (x <= x2) & (y >= y1) & (y <= y2)).any(1)


def junto_a_persona(
    px: np.ndarray, cajas: np.ndarray, holgura: float = 0.5
) -> np.ndarray:
    """¿Cae dentro de la caja de alguien ampliada `holgura` veces su anchura a cada lado?"""
    if not len(cajas) or not len(px):
        return np.zeros(len(px), bool)
    x, y = px[:, :1], px[:, 1:2]
    x1, y1, x2, y2 = np.asarray(cajas, float)[:, :4].T
    an, al = x2 - x1, y2 - y1
    return (
        (x > x1 - holgura * an)
        & (x < x2 + holgura * an)
        & (y > y1 - 0.15 * al)
        & (y < y2 + 0.3 * al)
    ).any(1)


def mapa_escala(
    cal, p: Parametros, paso: int = 8
) -> tuple[np.ndarray, int, float] | None:
    """Mapa grueso de escala local relativa a `escala_ref`, más escala en el centro."""
    if cal is None or cal.camara is None:
        return None
    w, h = cal.tamano
    q = np.asarray(cal.camara, float)
    f_ref = float(q[6]) * ANCHO_REF / w
    gx, gy = np.meshgrid(np.linspace(0, cal.largo, 7), np.linspace(0, cal.ancho, 7))
    d_campo = np.linalg.norm(
        np.column_stack([gx.ravel(), gy.ravel(), np.zeros(gx.size)]) - q[:3], axis=1
    )
    s_min, s_max = float(f_ref / d_campo.max()), float(f_ref / d_campo.min())
    s_centro = float(
        f_ref / np.linalg.norm([cal.largo / 2 - q[0], cal.ancho / 2 - q[1], -q[2]])
    )
    yy, xx = np.mgrid[0:h:paso, 0:w:paso]
    g = cal.pixel_a_metros(
        np.column_stack([xx.ravel() + paso / 2, yy.ravel() + paso / 2])
    )
    with np.errstate(invalid="ignore"):
        s = f_ref / np.sqrt((g[:, 0] - q[0]) ** 2 + (g[:, 1] - q[1]) ** 2 + q[2] ** 2)
    s = np.where(np.isfinite(s), np.clip(s, s_min, s_max), s_min)
    return (
        (s / p.escala_ref).reshape(yy.shape).astype(np.float32),
        paso,
        s_centro / p.escala_ref,
    )


def factores_escala(
    mapa_info, px: np.ndarray, fuera: np.ndarray, p: Parametros
) -> np.ndarray:
    """N×3: factores (f_vel, f_acel, f_sup) en cada candidato con suelo físico 1.0."""
    if mapa_info is None or not len(px):
        return np.ones((len(px), 3), float)
    mapa, paso, f_centro = mapa_info
    iy = np.clip((px[:, 1] / paso).astype(int), 0, mapa.shape[0] - 1)
    ix = np.clip((px[:, 0] / paso).astype(int), 0, mapa.shape[1] - 1)
    f_loc = np.clip(mapa[iy, ix].astype(float), p.escala_min, p.escala_max)
    # Los umbrales en px de referencia equivalen a metros a `escala_ref`: con la escala local
    # sin acotar, el fondo se vuelve más estricto y la banda cercana más holgada.
    # En el aire o fuera del césped la escala del suelo no vale (el balón está más alto y más
    # cerca de la cámara): ahí se mantienen los factores de antes, con suelo 1.
    f_aereo = np.where(fuera, np.clip(np.maximum(f_loc, f_centro), 1.0, 2.5), f_loc)
    f_vel = np.where(fuera, np.clip(f_loc, 1.0, 2.0), f_loc)
    f_acel = np.hypot(f_aereo, p.escala_piso) / np.hypot(1.0, p.escala_piso)
    f_sup = np.where(fuera, np.clip(np.maximum(f_loc, f_centro), 1.0, 2.0), f_loc)
    return np.column_stack([f_vel, f_acel, f_sup])


def escala_local(mapa_info, px: np.ndarray) -> np.ndarray:
    """Escala local SIN acotar (px por metro / `escala_ref`) en cada píxel; 1 sin calibración."""
    if mapa_info is None or not len(px):
        return np.ones(len(px), float)
    mapa, paso, _ = mapa_info
    iy = np.clip((px[:, 1] / paso).astype(int), 0, mapa.shape[0] - 1)
    ix = np.clip((px[:, 0] / paso).astype(int), 0, mapa.shape[1] - 1)
    return mapa[iy, ix].astype(float)


def metros(cal, px: np.ndarray) -> np.ndarray:
    """N×2: posición en el suelo (metros); NaN si no cae en el suelo o no hay calibración."""
    px = np.asarray(px, float).reshape(-1, 2)
    if cal is None or cal.camara is None or not len(px):
        return np.full((len(px), 2), np.nan)
    return np.asarray(cal.pixel_a_metros(px), float).reshape(-1, 2)


def columnas_fisicas(cal, mapa_info, px: np.ndarray, fuera: np.ndarray) -> np.ndarray:
    """N×4 que se añaden a cada candidato: x, y en metros del suelo, si cae fuera del césped
    (aéreo o fuera del campo: ahí los metros del suelo no valen) y la escala local sin acotar.
    """
    if not len(px):
        return np.zeros((0, 4))
    m = metros(cal, px)
    fuera_m = np.asarray(fuera, bool) | ~np.isfinite(m).all(1)
    return np.column_stack([m, fuera_m.astype(float), escala_local(mapa_info, px)])
