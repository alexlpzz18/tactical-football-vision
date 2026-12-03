#!/usr/bin/env python
"""Estima SOLA la banda de color del árbitro de un partido (lógica: banda_arbitro.py).

Lee `--frames` fotogramas repartidos por el tramo del caché (ffmpeg CLI y la lente del modo full),
toma el torso SIN máscara de cada detección dentro del campo (conf ≥ 0,3) y estima la banda. Con
`--comparar H0 H1 S0 V0` mide además cuánto se parece a una banda de referencia (la manual): la
fracción de los píxeles de árbitro de cada banda que caen en la otra.

Uso:
    python scripts/estimar_banda_arbitro.py --config data/tracking_alevinb/config_alevinb_p1.yaml \\
        --comparar 32 70 60 150 --salida outputs/banda_arbitro/alevinb.json
"""

import argparse
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import yaml

R = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(R))


def main() -> None:
    from src.team_classification.banda_arbitro import estimar_banda
    from src.team_classification.chaleco import torso_hsv
    from src.tracking.cache_io import cargar_cache

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", required=True)
    ap.add_argument("--frames", type=int, default=300)
    ap.add_argument("--comparar", type=float, nargs=4, default=None)
    ap.add_argument("--max-p95-por-frame", type=float, default=1.0)
    ap.add_argument("--min-rango-x", type=float, default=0.20)
    ap.add_argument("--salida", type=Path, required=True)
    a = ap.parse_args()
    spec = importlib.util.spec_from_file_location(
        "d23a", R / "scripts/diag23a_chaleco.py"
    )
    d23a = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(d23a)
    cfg = yaml.safe_load(open(a.config))
    largo, ancho = cfg["campo_m"]["largo"], cfg["campo_m"]["ancho"]
    ruta = Path(cfg["rutas"]["cache"])
    cache = cargar_cache(ruta if ruta.is_absolute() else R / ruta)["cache"]
    dets = {e["frame_idx"]: e["dets"] for e in cache if e["dets"]}
    todos = sorted(dets)
    elegidos = sorted({todos[int(i)] for i in np.linspace(0, len(todos) - 1, a.frames)})
    video = Path(cfg["rutas"]["video"])
    muestras = []
    for f, img in d23a.leer(video if video.is_absolute() else R / video, elegidos, cfg):
        for d in dets[f]:
            if d[6] >= 0.3 and 0 <= d[0] <= largo and 0 <= d[1] <= ancho:
                caja = tuple(int(round(v)) for v in d[2:6])
                muestras.append((f, float(d[0]), torso_hsv(img, caja)))
    res = estimar_banda(muestras, len(elegidos), largo, min_rango_x=a.min_rango_x,
                        max_p95_por_frame=a.max_p95_por_frame)  # fmt: skip
    if a.comparar and res["banda"]:
        todos_px = np.concatenate([m[2] for m in muestras if len(m[2])], axis=0)

        def dentro(px, b):
            h0, h1, s0, v0 = b
            return (
                (px[:, 0] >= h0)
                & (px[:, 0] <= h1)
                & (px[:, 1] >= s0)
                & (px[:, 2] >= v0)
            )

        en_auto, en_manual = dentro(todos_px, res["banda"]), dentro(
            todos_px, a.comparar
        )
        res["comparacion"] = {
            "manual": list(a.comparar),
            "pixeles_manual_que_caen_en_auto": round(
                float(en_auto[en_manual].mean()) if en_manual.any() else 0.0, 3
            ),
            "pixeles_auto_que_caen_en_manual": round(
                float(en_manual[en_auto].mean()) if en_auto.any() else 0.0, 3
            ),
        }
    a.salida.parent.mkdir(parents=True, exist_ok=True)
    a.salida.write_text(json.dumps(res, indent=1, ensure_ascii=False))
    print(json.dumps(res, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
