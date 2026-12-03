#!/usr/bin/env python
"""Hoja RÁPIDA de candidatos a árbitro para marcar con clics (bloque 2b, 3-dic-2026).

Para estimar la banda de color y el modelo de emisión de la pista Viterbi del árbitro en F11 hace
falta una verdad de ~60 árbitros y de no-árbitros parecidos. Muestrear al azar daría 1 árbitro de
cada ~23 personas, así que se PREFILTRA con la banda «lima» provisional (H 28-55, S ≥ 120,
V ≥ 150; `docs/autopsia_f11.md`, sección 5) sobre el torso SIN máscara (`chaleco.fraccion_chaleco`,
la misma puntuación que usa la pista):

- `probables`: las de puntuación más alta (de frames distintos y repartidas por el tiempo);
- `frontera`: puntuación baja pero no nula (donde se decide la banda);
- `controles`: puntuación 0 al azar (para que la hoja no enseñe solo amarillos y el ojo no se
  acostumbre).

Misma página que `hoja_equipos_clic.py` (teclas 1-5 y 0; la 4 es árbitro). La verdad queda indexada
por frame y caja del caché, no por identidad. Fotogramas con el ffmpeg CLI.

Uso:
    python scripts/hoja_arbitro_candidatos.py --cache data/tracking_alevinb/cache_alevinb_p1.pkl \\
        --video data/raw/alevinb_p1.mp4 --largo 100 --ancho 64 \\
        --salida outputs/hoja_arbitro_alevinb
"""

import argparse
import json
import pickle
import sys
from pathlib import Path

import cv2
import numpy as np

R = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(R))
sys.path.insert(0, str(R / "scripts"))

from hoja_equipos_clic import PAGINA, recorte  # noqa: E402

from src.team_classification.chaleco import fraccion_chaleco  # noqa: E402
from src.utils.video_ffmpeg import leer_frames_ffmpeg  # noqa: E402

BANDA_LIMA = (28.0, 55.0, 120.0, 150.0)  # provisional: la estima esta misma hoja


def puntuar(
    cache: list, video: Path, largo: float, ancho: float, cada: int, conf: float
):
    """[(puntuación, frame, t, det)] de las detecciones del campo, 1 de cada `cada` frames."""
    frames = {e["frame_idx"]: e for e in cache[::cada]}
    salida = []
    for f, img in leer_frames_ffmpeg(video, frames):
        e = frames[f]
        for d in e["dets"]:
            if d[6] >= conf and 0 <= d[0] <= largo and 0 <= d[1] <= ancho:
                salida.append((fraccion_chaleco(img, d, BANDA_LIMA), f, e["t"], d))
    return salida


def elegir(puntuadas: list, n_prob: int, n_front: int, n_ctrl: int, rng) -> list:
    """(grupo, puntuación, frame, t, det): probables sin repetir frame, frontera y controles."""
    orden = sorted(puntuadas, key=lambda p: -p[0])
    probables, usados = [], set()
    for p in orden:
        if p[0] <= 0.05 or len(probables) >= n_prob:
            break
        if p[1] not in usados:
            probables.append(("probable",) + p)
            usados.add(p[1])
    frontera = [p for p in puntuadas if 0.0 < p[0] <= 0.05 and p[1] not in usados]
    ceros = [p for p in puntuadas if p[0] == 0.0]

    def elegir_de(xs, n):
        return [xs[i] for i in rng.choice(len(xs), min(n, len(xs)), False)]

    return (
        probables
        + [("frontera",) + p for p in elegir_de(frontera, n_front)]
        + [("control",) + p for p in elegir_de(ceros, n_ctrl)]
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--video", type=Path, required=True)
    ap.add_argument("--largo", type=float, required=True)
    ap.add_argument("--ancho", type=float, required=True)
    ap.add_argument(
        "--cada", type=int, default=30, help="1 de cada N frames procesados"
    )
    ap.add_argument("--conf", type=float, default=0.3)
    ap.add_argument("--probables", type=int, default=50)
    ap.add_argument("--frontera", type=int, default=30)
    ap.add_argument("--controles", type=int, default=15)
    ap.add_argument("--semilla", type=int, default=0)
    ap.add_argument("--salida", type=Path, required=True)
    a = ap.parse_args()
    rng = np.random.default_rng(a.semilla)
    cache = pickle.loads(a.cache.read_bytes())["cache"]
    puntuadas = puntuar(cache, a.video, a.largo, a.ancho, a.cada, a.conf)
    elegidas = elegir(puntuadas, a.probables, a.frontera, a.controles, rng)
    a.salida.mkdir(parents=True, exist_ok=True)
    (a.salida / "img").mkdir(exist_ok=True)
    por_frame: dict = {}
    for n, (grupo, punt, f, t, d) in enumerate(elegidas):
        por_frame.setdefault(f, []).append((n, grupo, punt, t, d))
    items = []
    for f, img in leer_frames_ffmpeg(a.video, por_frame):
        for n, grupo, punt, t, d in por_frame[f]:
            ruta = f"img/{n:04d}.jpg"
            cv2.imwrite(
                str(a.salida / ruta),
                recorte(img, d[2:6]),
                [cv2.IMWRITE_JPEG_QUALITY, 90],
            )
            s = int(t)
            items.append({"n": n, "frame": int(f), "x1": round(float(d[2]), 2),
                          "y1": round(float(d[3]), 2), "x2": round(float(d[4]), 2),
                          "y2": round(float(d[5]), 2), "franja": grupo,
                          "puntuacion": round(float(punt), 3),
                          "reloj": f"{s // 60}:{s % 60:02d}", "img": ruta})  # fmt: skip
    items = [
        items[k] for k in rng.permutation(len(items))
    ]  # barajado: el grupo no se ve
    html = (
        PAGINA.replace("__ITEMS__", json.dumps(items))
        .replace("__TITULO__", "candidatos a árbitro (alevín B, parte 1)")
        .replace("__E1__", "blanco")
        .replace("__E2__", "verde oscuro")
        .replace("__ID__", a.salida.name)
        .replace('franja " + it.franja', 'grupo oculto"')
    )
    (a.salida / "index.html").write_text(html)
    (a.salida / "muestra.json").write_text(json.dumps(items, indent=1))
    print(
        f"✓ {a.salida / 'index.html'}: {len(items)} recortes de {len(puntuadas)} puntuados"
    )


if __name__ == "__main__":
    main()
