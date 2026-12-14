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
    """Máscara de los píxeles donde cae el prisma campo + margen × altura máxima."""
    w, h = cal.tamano
    m = p.margen_campo
    g = np.meshgrid(
        np.arange(-m, cal.largo + m, 0.5),
        np.arange(-m, cal.ancho + m, 0.5),
        np.linspace(0, p.altura_max, 13),
    )
    px = proyectar_3d(cal, np.column_stack([a.ravel() for a in g]))
    radio = max(2, round(w / 80))
    px = px[np.isfinite(px).all(1)]
    dentro = (np.abs(px - [w / 2, h / 2]) < [w / 2 + radio, h / 2 + radio]).all(1)
    zona = np.zeros((h, w), np.uint8)
    for x, y in np.unique((px[dentro] / 4).astype(int), axis=0) * 4:
        cv2.circle(zona, (int(x), int(y)), radio, 1, -1)
    return zona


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
    f_loc = mapa[iy, ix].astype(float)
    f_aereo = np.clip(np.where(fuera, np.maximum(f_loc, f_centro), f_loc), 1.0, 2.5)
    f_vel = np.clip(f_loc, 1.0, 2.0)
    f_acel = np.hypot(f_aereo, p.escala_piso) / np.hypot(1.0, p.escala_piso)
    f_sup = np.clip(np.where(fuera, np.maximum(f_loc, f_centro), f_loc), 1.0, 2.0)
    return np.column_stack([f_vel, f_acel, f_sup])
