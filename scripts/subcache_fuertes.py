#!/usr/bin/env python
"""Caché de PRODUCCIÓN a partir de un caché de la opción 1 (`_conf010`), sin GPU.

Por qué existe (1-dic-2026): de la parte 2 del alevín B solo se detectó la versión de la opción 1
(fuertes + débiles). La celda de dos etapas fusiona las de conf ≥ 0,30 EXACTAMENTE como producción
y añade aparte las débiles (0,10-0,30, `colab_villa_dos_etapas.py`), así que quedarse con las de
conf ≥ 0,30 da el caché de producción.

Control medido en la parte 1, donde hay los dos: 493.253 cajas fuertes contra 493.311 de
producción, y el 99,92 % de las de producción tiene su gemela con IoU ≥ 0,9 (mediana 0,9998). No
es idéntico byte a byte (la GPU no es determinista: centésimas de píxel y algún cambio de orden),
así que la huella de SigLIP de este caché NO es la del de producción de la parte 1, y no tiene por
qué: cada caché lleva sus etiquetas.

El caché de color va indexado por (frame, j): se renumera j y cada feature viaja con su caja.

    python scripts/subcache_fuertes.py \\
        --cache data/tracking_alevinb/cache_alevinb_p2_conf010.pkl \\
        --colores data/tracking_alevinb/colores_v2_alevinb_p2_conf010.pkl \\
        --salida-cache data/tracking_alevinb/cache_alevinb_p2.pkl \\
        --salida-colores data/tracking_alevinb/colores_v2_alevinb_p2.pkl
"""

import argparse
import logging
import pickle
from pathlib import Path

logger = logging.getLogger("subcache_fuertes")
CONF_FUERTE = 0.30  # el mismo corte que la celda de dos etapas


def solo_fuertes(datos: dict, colores: dict, conf_min: float = CONF_FUERTE):
    """(caché, colores) con solo las detecciones de conf ≥ conf_min, renumeradas."""
    cache_nuevo, colores_nuevos = [], {}
    for e in datos["cache"]:
        f = e["frame_idx"]
        dets = []
        for j, d in enumerate(e["dets"]):
            if d[6] < conf_min:
                continue
            if (f, j) in colores:
                colores_nuevos[(f, len(dets))] = colores[(f, j)]
            dets.append(d)
        cache_nuevo.append({**e, "dets": dets})
    firma = dict(datos.get("firma") or {})
    firma["confianza"] = conf_min
    firma["derivado_de"] = "subcache_fuertes (conf >= %.2f)" % conf_min
    return {**datos, "cache": cache_nuevo, "firma": firma}, colores_nuevos


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--colores", type=Path, required=True)
    ap.add_argument("--salida-cache", type=Path, required=True)
    ap.add_argument("--salida-colores", type=Path, required=True)
    ap.add_argument("--conf-min", type=float, default=CONF_FUERTE)
    a = ap.parse_args()
    for salida in (a.salida_cache, a.salida_colores):
        if salida.exists():
            raise SystemExit(f"{salida} ya existe: no se pisa un caché")
    datos = pickle.loads(a.cache.read_bytes())
    colores = pickle.loads(a.colores.read_bytes())
    nuevo, col = solo_fuertes(datos, colores, a.conf_min)
    antes = sum(len(e["dets"]) for e in datos["cache"])
    despues = sum(len(e["dets"]) for e in nuevo["cache"])
    logger.info("detecciones: %d → %d fuertes; colores: %d → %d", antes, despues,
                len(colores), len(col))  # fmt: skip
    a.salida_cache.write_bytes(pickle.dumps(nuevo))
    a.salida_colores.write_bytes(pickle.dumps(col))
    logger.info("escritos %s y %s", a.salida_cache, a.salida_colores)


if __name__ == "__main__":
    main()
