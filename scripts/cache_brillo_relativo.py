#!/usr/bin/env python
"""Caché de BRILLO RELATIVO: por detección, V del torso que no es fondo menos V del fondo.

docs/autopsia_f11.md (3-dic-2026); la lógica está en `src/team_classification/brillo_relativo.py`.
Como la caché de chaleco: una vez por partido, desde el vídeo con el ffmpeg CLI y la corrección de
lente del modo `full`, en CPU. Dos pasadas: la primera saca el FONDO MEDIANO de la cámara fija con
`--frames-fondo` fotogramas repartidos por el tramo; la segunda mide cada detección del caché. Va
indexada sobre el caché CRUDO ({(frame, det): v_rel}); el processor la alinea por caja.

Uso:
    python scripts/cache_brillo_relativo.py --config data/tracking_alevinb/config_alevinb_p1.yaml \\
        --salida data/tracking_alevinb/cache_brillo_alevinb_p1.pkl
"""

import argparse
import importlib.util
import pickle
import sys
from pathlib import Path

import numpy as np
import yaml

R = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(R))


def _leer():
    spec = importlib.util.spec_from_file_location(
        "diag23a", R / "scripts/diag23a_chaleco.py"
    )
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.leer  # frames con ffmpeg CLI y la lente del modo full


def calcular(config: Path, frames_fondo: int = 80) -> dict:
    from src.team_classification.brillo_relativo import v_rel
    from src.tracking.cache_io import cargar_cache

    leer = _leer()
    cfg = yaml.safe_load(open(config))
    ruta = Path(cfg["rutas"]["cache"])
    cache = cargar_cache(ruta if ruta.is_absolute() else R / ruta)["cache"]
    dets = {e["frame_idx"]: e["dets"] for e in cache if e["dets"]}
    video = Path(cfg["rutas"]["video"])
    video = video if video.is_absolute() else R / video
    todos = sorted(dets)
    muestra = sorted(
        {todos[int(i)] for i in np.linspace(0, len(todos) - 1, frames_fondo)}
    )
    fondo = np.median(np.stack([img for _, img in leer(video, muestra, cfg)]), axis=0)
    fondo = fondo.astype(np.uint8)
    out = {}
    for f, img in leer(video, todos, cfg):
        for j, d in enumerate(dets[f]):
            out[(f, j)] = v_rel(img, fondo, d[2:6])
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", required=True)
    ap.add_argument("--salida", required=True)
    ap.add_argument("--frames-fondo", type=int, default=80)
    a = ap.parse_args()
    res = calcular(Path(a.config), a.frames_fondo)
    Path(a.salida).parent.mkdir(parents=True, exist_ok=True)
    pickle.dump(res, open(a.salida, "wb"))
    v = np.array([x for x in res.values() if not np.isnan(x)])
    print(
        f"{len(res)} detecciones; con valor {len(v)}; > 0 en el {100 * (v > 0).mean():.1f} %"
    )


if __name__ == "__main__":
    main()
