"""Filtro de detecciones DÉBILES QUIETAS sobre el caché, con remapeo del caché de colores.

Opción 1 del embudo del tercio lejano (`docs/plan_opcion1_dos_etapas.md`, adoptada en la rama
`alevinb-preparacion` el 27-nov-2026): el caché lleva, además de las detecciones de producción
(conf ≥ 0,30), las débiles de 0,10-0,30, que el tracker solo usa para ALARGAR pistas. Entre las
débiles hay basura que no se mueve (marcas, conos, postes, un balón parado): la cámara tiembla
0,22 px (`docs/segunda_opinion_26nov.md`), así que algo que repite píxel durante segundos no es un
jugador.

Regla (fijada antes de medir): una detección con conf < `conf_max` se quita si, en al menos
`fraccion` de los fotogramas muestreados a ± `ventana_s`, hay otra caja con el centro a ≤
`radio_px`. Las detecciones de producción (conf ≥ `conf_max`) no se tocan nunca: con un caché de
producción el filtro no hace nada.

Igual que `filtro_confianza`: el caché de colores va indexado por (frame_idx, posición), así que
al quitar entradas hay que renumerar, o cada caja quedaría con el color de otra persona sin
avisar."""

import logging

import numpy as np

logger = logging.getLogger(__name__)


def detecciones_fijas_partido(
    cache: list[dict],
    radio_px: float = 2.5,
    frac_partido: float = 0.20,
    min_duracion_s: float = 180.0,
) -> set[tuple[int, int]]:
    """{(frame_idx, j)} de objetos fijos persistentes (p. ej. postes en cámara fija)."""
    if len(cache) < 2 or frac_partido <= 0:
        return set()
    ts = [float(e["t"]) for e in cache]
    if max(ts) - min(ts) < min_duracion_s:
        return set()
    min_hits = frac_partido * len(cache)
    r = int(np.ceil(radio_px))
    offsets = [
        (dx, dy)
        for dx in range(-r, r + 1)
        for dy in range(-r, r + 1)
        if dx * dx + dy * dy <= radio_px * radio_px
    ]
    pix_frames: dict[tuple[int, int], set[int]] = {}
    pix_heights: dict[tuple[int, int], list[float]] = {}
    for e in cache:
        f = e["frame_idx"]
        for d in e["dets"]:
            k = (int(round((d[2] + d[4]) / 2.0)), int(round((d[3] + d[5]) / 2.0)))
            pix_frames.setdefault(k, set()).add(f)
            pix_heights.setdefault(k, []).append(float(d[5] - d[3]))
    fijas_h: dict[tuple[int, int], float] = {}
    for px, py in pix_frames:
        vec = [
            (px + dx, py + dy) for dx, dy in offsets if (px + dx, py + dy) in pix_frames
        ]
        if sum(len(pix_frames[k]) for k in vec) < min_hits:
            continue
        union: set[int] = set()
        hs: list[float] = []
        for k in vec:
            union |= pix_frames[k]
            hs.extend(pix_heights[k])
        if len(union) >= min_hits:
            fijas_h[(px, py)] = float(np.median(hs))
    if not fijas_h:
        return set()
    fuera = set()
    for e in cache:
        f = e["frame_idx"]
        for j, d in enumerate(e["dets"]):
            k = (int(round((d[2] + d[4]) / 2.0)), int(round((d[3] + d[5]) / 2.0)))
            h_med = fijas_h.get(k)
            if h_med is not None and abs((d[5] - d[3]) - h_med) <= max(
                4.0, 0.35 * h_med
            ):
                fuera.add((f, j))
    return fuera


def detecciones_quietas(
    cache: list[dict],
    conf_max: float = 0.30,
    ventana_s: float = 2.0,
    radio_px: float = 2.0,
    fraccion: float = 0.5,
    frac_partido: float = 0.0,
    radio_fijas_px: float = 2.5,
    min_duracion_fijas_s: float = 180.0,
) -> set[tuple[int, int]]:
    """{(frame_idx, j)} de las detecciones débiles quietas (y fijas persistentes)."""
    centros = [
        (
            np.array(
                [((d[2] + d[4]) / 2, (d[3] + d[5]) / 2) for d in e["dets"]], float
            ).reshape(-1, 2)
        )
        for e in cache
    ]
    tiempos = np.array([e["t"] for e in cache], float)
    salida = set()
    for k, e in enumerate(cache):
        debiles = [j for j, d in enumerate(e["dets"]) if d[6] < conf_max]
        if not debiles:
            continue
        a = int(np.searchsorted(tiempos, tiempos[k] - ventana_s, side="left"))
        b = int(np.searchsorted(tiempos, tiempos[k] + ventana_s, side="right"))
        vecinos = [i for i in range(a, b) if i != k]
        if not vecinos:
            continue
        for j in debiles:
            c = centros[k][j]
            hits = sum(
                1
                for i in vecinos
                if len(centros[i])
                and np.min(np.linalg.norm(centros[i] - c, axis=1)) <= radio_px
            )
            if hits >= fraccion * len(vecinos):
                salida.add((e["frame_idx"], j))
    if frac_partido > 0:
        salida |= detecciones_fijas_partido(
            cache, radio_fijas_px, frac_partido, min_duracion_fijas_s
        )
    return salida


def filtrar_quietas(
    cache: list[dict], colores: dict | None, **parametros
) -> tuple[list[dict], dict | None, int]:
    """(caché, colores renumerados, nº quitadas) sin las detecciones débiles quietas."""
    fuera = detecciones_quietas(cache, **parametros)
    if not fuera:
        return cache, colores, 0
    nuevo, nuevos_colores = [], ({} if colores is not None else None)
    for e in cache:
        f, dets = e["frame_idx"], []
        for j, d in enumerate(e["dets"]):
            if (f, j) in fuera:
                continue
            if colores is not None and (f, j) in colores:
                nuevos_colores[(f, len(dets))] = colores[(f, j)]
            dets.append(d)
        nuevo.append({**e, "dets": dets})
    logger.info("Filtro de quietas: %d detecciones débiles quietas fuera", len(fuera))
    return nuevo, nuevos_colores, len(fuera)
