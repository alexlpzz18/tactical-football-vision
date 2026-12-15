"""Mina recortes RGB 32×32 del balón y de falsos positivos directamente del .mp4 original.

Lee los fotogramas por su pts, en memoria y sin recomprimir. Las muestras llegan de una
«receta» JSON:

    {
      "muestras": [{"frame": 9350, "x": 1101.7, "y": 518.3, "clase": "balon",
                    "origen": "gt_dev"}, ...],
      "excluir": ["nombre_de_secuencia", ...]   # se resuelven con el manifest; opcional
    }

`clase` es `balon`, `no_balon` o `dudoso`. Las secuencias de `excluir` (y `--excluir`) se
buscan en el manifest de secuencias por nombre; ninguna muestra a menos de `--margen` frames de
su rango se recorta (la comprobación se hace antes de leer un solo fotograma y el informe solo
dice cuántas muestras se quitaron, nunca qué frames).

Salida en `--salida`: `balon/`, `no_balon/`, `dudoso/` con un PNG por muestra,
`metadata.csv` (archivo, clase, frame, x, y, escala local, origen) y, con `--zip`, un .zip con
`balon/`, `no_balon/` y `metadata.csv` (sin los dudosos).

Uso:
    python scripts/minar_parches_balon.py --receta receta.json --video data/raw/partido.mp4 \
        --manifest data/gt_balon_secuencias/manifest.json --calibracion data/balon_eval \
        --salida outputs/dataset_parches_balon --zip parches_balon_v1.zip [--pts pts.npy]
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import cv2
import numpy as np

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

LADO = 32
CLASES = ("balon", "no_balon", "dudoso")


def rangos_excluidos(manifest: Path, nombres: list[str]) -> list[tuple[int, int]]:
    """[(frame_inicial, frame_final)] de las secuencias `nombres` según el manifest."""
    if not nombres:
        return []
    secs = {s["seq"]: s for s in json.loads(manifest.read_text())["secuencias"]}
    faltan = [n for n in nombres if n not in secs]
    if faltan:
        raise SystemExit(
            f"{len(faltan)} secuencia(s) a excluir no están en el manifest"
        )
    return [
        (int(secs[n]["frame_inicial"]), int(secs[n]["frame_final"])) for n in nombres
    ]


def filtrar(muestras: list[dict], rangos, margen: int) -> tuple[list[dict], int]:
    """Quita las muestras a menos de `margen` frames de un rango excluido."""
    ok = [
        m
        for m in muestras
        if not any(a - margen <= int(m["frame"]) <= b + margen for a, b in rangos)
    ]
    return ok, len(muestras) - len(ok)


def leer_pts(video: Path, pts: Path | None) -> np.ndarray:
    if pts is not None:
        return np.load(pts)
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "quiet",
            "-select_streams",
            "v:0",
            "-show_entries",
            "frame=pts_time",
            "-of",
            "csv=p=0",
            str(video),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return np.array([float(x) for x in out.split() if x and x != "N/A"])


def tamano(video: Path) -> tuple[int, int]:
    out = (
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "quiet",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "csv=p=0",
                str(video),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        .stdout.strip()
        .split(",")
    )
    return int(out[0]), int(out[1])


def fotogramas(video: Path, pts: np.ndarray, a: int, n: int, w: int, h: int):
    """Fotogramas [a, a+n) del vídeo original por su pts real (BGR, en memoria)."""
    p = subprocess.Popen(
        [
            "ffmpeg",
            "-v",
            "quiet",
            "-ss",
            f"{pts[a] - pts[0] - .02:.4f}",
            "-i",
            str(video),
            "-fps_mode",
            "passthrough",
            "-frames:v",
            str(n),
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-",
        ],
        stdout=subprocess.PIPE,
    )
    try:
        for i in range(n):
            buf = p.stdout.read(w * h * 3)
            if len(buf) < w * h * 3:
                return
            yield a + i, np.frombuffer(buf, np.uint8).reshape(h, w, 3)
    finally:
        p.stdout.close()
        p.wait()


def bloques(frames: list[int], hueco: int = 300) -> list[tuple[int, int]]:
    """Agrupa los frames pedidos en lecturas contiguas [a, b)."""
    fs = sorted(set(frames))
    out, a, prev = [], fs[0], fs[0]
    for f in fs[1:]:
        if f - prev > hueco:
            out.append((a, prev + 1))
            a = f
        prev = f
    out.append((a, prev + 1))
    return out


def recorte(img: np.ndarray, x: float, y: float) -> np.ndarray:
    """Recorte LADO×LADO centrado en (x, y); fuera de la imagen se rellena por reflejo."""
    m = LADO
    pad = cv2.copyMakeBorder(img, m, m, m, m, cv2.BORDER_REFLECT_101)
    cx, cy = int(round(x)) + m, int(round(y)) + m
    y0, x0 = cy - LADO // 2, cx - LADO // 2
    return pad[y0 : y0 + LADO, x0 : x0 + LADO].copy()  # noqa: E203


def escalas(carpeta_cal: Path | None, xy: np.ndarray) -> np.ndarray:
    """Escala local (px por metro / escala_ref) de cada punto; NaN sin calibración."""
    if carpeta_cal is None or not len(xy):
        return np.full(len(xy), np.nan)
    sp = importlib.util.spec_from_file_location(
        "banco_balon", RAIZ / "scripts" / "banco_balon.py"
    )
    bb = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(bb)
    from src.balon_auto import campo
    from src.balon_auto.parametros import Parametros

    mapa = campo.mapa_escala(bb._calibracion(carpeta_cal), Parametros())
    return campo.escala_local(mapa, xy)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--receta", type=Path, required=True)
    ap.add_argument("--video", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--calibracion", type=Path, default=None)
    ap.add_argument("--pts", type=Path, default=None)
    ap.add_argument("--salida", type=Path, required=True)
    ap.add_argument("--zip", default=None, help="nombre del .zip dentro de --salida")
    ap.add_argument(
        "--excluir", nargs="*", default=[], help="secuencias que no pueden entrar"
    )
    ap.add_argument(
        "--margen", type=int, default=50, help="frames de seguridad alrededor"
    )
    a = ap.parse_args(argv)

    receta = json.loads(a.receta.read_text())
    muestras = [m for m in receta["muestras"] if m["clase"] in CLASES]
    rangos = rangos_excluidos(
        a.manifest, sorted(set(a.excluir) | set(receta.get("excluir", [])))
    )
    muestras, quitadas = filtrar(muestras, rangos, a.margen)
    # Higiene: se vuelve a comprobar sobre la lista final, antes de leer el vídeo.
    fuga = sum(
        1
        for m in muestras
        for r0, r1 in rangos
        if r0 - a.margen <= int(m["frame"]) <= r1 + a.margen
    )
    if fuga:
        raise SystemExit("fuga de frames excluidos: no se recorta nada")

    pts = leer_pts(a.video, a.pts)
    w, h = tamano(a.video)
    xy = np.array([[m["x"], m["y"]] for m in muestras], float).reshape(-1, 2)
    esc = escalas(a.calibracion, xy)
    por_frame: dict[int, list[int]] = {}
    for i, m in enumerate(muestras):
        por_frame.setdefault(int(m["frame"]), []).append(i)

    for c in CLASES:
        (a.salida / c).mkdir(parents=True, exist_ok=True)
    filas = []
    hechos = set()
    for b0, b1 in bloques(list(por_frame)):
        for f, img in fotogramas(a.video, pts, b0, b1 - b0, w, h):
            for i in por_frame.get(f, []):
                m = muestras[i]
                xr, yr = int(round(m["x"])), int(round(m["y"]))
                nombre = f"{m['clase']}/{m['origen']}_{f:06d}_{xr}_{yr}.png"
                cv2.imwrite(str(a.salida / nombre), recorte(img, m["x"], m["y"]))
                filas.append(
                    dict(
                        archivo=nombre,
                        clase=m["clase"],
                        frame=f,
                        x=round(m["x"], 1),
                        y=round(m["y"], 1),
                        escala_local=round(float(esc[i]), 3),
                        origen=m["origen"],
                    )
                )
                hechos.add(i)
    filas.sort(key=lambda r: (r["clase"], r["frame"], r["x"]))
    with open(a.salida / "metadata.csv", "w", newline="") as fh:
        wr = csv.DictWriter(fh, fieldnames=list(filas[0]))
        wr.writeheader()
        wr.writerows(filas)
    if a.zip:
        with zipfile.ZipFile(a.salida / a.zip, "w", zipfile.ZIP_DEFLATED) as z:
            meta = [r for r in filas if r["clase"] != "dudoso"]
            for r in meta:
                z.write(a.salida / r["archivo"], r["archivo"])
            with open(a.salida / "metadata_zip.csv", "w", newline="") as fh:
                wr = csv.DictWriter(fh, fieldnames=list(meta[0]))
                wr.writeheader()
                wr.writerows(meta)
            z.write(a.salida / "metadata_zip.csv", "metadata.csv")
    cuenta = {c: sum(r["clase"] == c for r in filas) for c in CLASES}
    print(
        json.dumps(
            dict(
                cuenta=cuenta,
                sin_leer=len(muestras) - len(hechos),
                quitadas_por_exclusion=quitadas,
                fuga=fuga,
            )
        )
    )


if __name__ == "__main__":
    main()
