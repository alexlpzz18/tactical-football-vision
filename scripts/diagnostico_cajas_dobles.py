#!/usr/bin/env python
"""¿Cuántas cajas del detector engloban a DOS jugadores, y de dónde salen? (3-dic-2026, Alex)

Dos pasos, 0 GPU:

1. `censo` (entorno normal, solo el caché): una persona de pie mide de ancho ~0,4 veces su alto en
   este vídeo (la mediana de todas las cajas). Una caja «ancha» es la que tiene ancho/alto ≥
   `--aspecto-min` y un alto normal para su fila de la imagen (≥ 0,75 × la mediana del alto de las
   cajas con el pie en la misma franja de 20 px): dos personas de pie una al lado de la otra. Se
   cuentan por tercio y se escribe una muestra al azar para mirar a ojo y para el paso 2.

2. `origen` (entorno `~/.venvs/detector-cpu`, CPU): para cada caja de la muestra se repite SAHI como
   producción (cortes 4 × 2 con solape 0,2 + imagen entera, umbral 0,05) y se guardan las
   predicciones ANTES de la fusión. Cada caja ancha es:
   - `prediccion_directa`: el modelo ya predice una caja ≈ la ancha (IoU ≥ 0,85, conf ≥ 0,3). Si
     además hay dentro cajas de una persona con conf ≥ 0,3 que la fusión se tragó, se anota
     `absorbe_individuales`;
   - `creada_por_fusion`: ninguna predicción es la ancha, pero la UNIÓN de dos o más predicciones
     sí lo es (GREEDYNMM con IOS 0,5 fusiona cajas cuyo solape cubre la mitad de la más pequeña,
     y la caja fusionada es la unión);
   - `otro`.
   Control: cuántas de las cajas del caché reproduce esta pasada después de fusionar (en CPU no es
   idéntico a la GPU de Colab: dirección, no número exacto).

Uso:
    python scripts/diagnostico_cajas_dobles.py censo --salida outputs/cajas_dobles
    ~/.venvs/detector-cpu/bin/python scripts/diagnostico_cajas_dobles.py origen \\
        --salida outputs/cajas_dobles
"""

import argparse
import json
import pickle
import sys
from collections import Counter
from pathlib import Path

import numpy as np

R = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(R))

CACHE = R / "data/tracking_alevinb/cache_alevinb_p1.pkl"
VIDEO = R / "data/raw/alevinb_p1.mp4"
MODELO = R / "models/weights/best_v4pre.pt"


def iou(a, b) -> float:
    iw = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    ih = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = iw * ih
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def anchas(cache: list, largo: float, ancho: float, aspecto_min: float) -> tuple:
    """(lista de (frame, j, caja, aspecto, y_m), total de cajas en el campo, aspecto mediano)."""
    filas = [(e["frame_idx"], j, d) for e in cache for j, d in enumerate(e["dets"])
             if d[6] >= 0.3 and 0 <= d[0] <= largo and 0 <= d[1] <= ancho]  # fmt: skip
    alto = np.array([d[5] - d[3] for _, _, d in filas])
    anch = np.array([d[4] - d[2] for _, _, d in filas])
    pie = np.array([d[5] for _, _, d in filas])
    franja = (pie // 20).astype(int)
    mediana_alto = {f: np.median(alto[franja == f]) for f in np.unique(franja)}
    alto_tipico = np.array([mediana_alto[f] for f in franja])
    aspecto = anch / np.maximum(alto, 1)
    es = (aspecto >= aspecto_min) & (alto >= 0.75 * alto_tipico)
    salida = [(int(filas[i][0]), int(filas[i][1]), [float(v) for v in filas[i][2][2:6]],
               round(float(aspecto[i]), 2), round(float(filas[i][2][1]), 1))
              for i in np.flatnonzero(es)]  # fmt: skip
    return salida, len(filas), float(np.median(aspecto))


def censo(a) -> None:
    import cv2

    from src.utils.video_ffmpeg import leer_frames_ffmpeg

    cache = pickle.loads(CACHE.read_bytes())["cache"]
    lista, total, asp_med = anchas(cache, 100.0, 64.0, a.aspecto_min)
    tercio = Counter("cerca" if y < 64 / 3 else "medio" if y < 128 / 3 else "fondo"
                     for *_, y in lista)  # fmt: skip
    rng = np.random.default_rng(0)
    por_frame = {}
    for i in rng.permutation(len(lista)):
        f = lista[i][0]
        if f not in por_frame and len(por_frame) < a.muestra:
            por_frame[f] = lista[i]
    res = {
        "cajas_en_campo": total,
        "aspecto_mediano": round(asp_med, 2),
        "anchas": len(lista),
        "anchas_pct": round(100 * len(lista) / total, 2),
        "anchas_por_frame": round(len(lista) / len(cache), 2),
        "por_tercio": dict(tercio),
    }
    a.salida.mkdir(parents=True, exist_ok=True)
    (a.salida / "muestra.json").write_text(json.dumps(list(por_frame.values())))
    recs = []
    for f, img in leer_frames_ffmpeg(VIDEO, por_frame):
        _, j, (x1, y1, x2, y2), asp, ym = por_frame[f]
        cx, cy, lado = (x1 + x2) / 2, (y1 + y2) / 2, 64
        ox = int(np.clip(cx - lado / 2, 0, img.shape[1] - lado))
        oy = int(np.clip(cy - lado / 2, 0, img.shape[0] - lado))
        recorte = img[slice(oy, oy + lado), slice(ox, ox + lado)]
        q = cv2.resize(recorte, None, fx=3, fy=3)
        cv2.rectangle(q, (int((x1 - ox) * 3), int((y1 - oy) * 3)),
                      (int((x2 - ox) * 3), int((y2 - oy) * 3)), (0, 255, 255), 1)  # fmt: skip
        cv2.putText(q, f"{len(recs) + 1} f{f} asp {asp}", (2, 12), cv2.FONT_HERSHEY_SIMPLEX,
                    0.4, (0, 255, 255), 1)  # fmt: skip
        recs.append(q)
    cols, s = 8, 192
    filas = int(np.ceil(len(recs) / cols))
    rejilla = np.zeros((filas * s, cols * s, 3), np.uint8)
    for i, q in enumerate(recs):
        r, c = divmod(i, cols)
        rejilla[slice(r * s, (r + 1) * s), slice(c * s, (c + 1) * s)] = q
    cv2.imwrite(
        str(a.salida / "hoja_anchas.jpg"), rejilla, [cv2.IMWRITE_JPEG_QUALITY, 88]
    )
    (a.salida / "censo.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
    print(json.dumps(res, indent=1, ensure_ascii=False))


def clasificar(ancha, crudas: list) -> dict:
    """Origen de UNA caja ancha frente a las predicciones crudas (x1, y1, x2, y2, conf)."""
    fuertes = [p for p in crudas if p[4] >= 0.3]
    directa = max((iou(ancha, p) for p in fuertes), default=0.0)
    alto = ancha[3] - ancha[1]
    # cajas de UNA persona dentro de la ancha: casi tan altas y bastante más estrechas
    dentro = [p for p in fuertes
              if p[0] >= ancha[0] - 3 and p[2] <= ancha[2] + 3 and p[1] >= ancha[1] - 3
              and p[3] <= ancha[3] + 3 and (p[3] - p[1]) >= 0.6 * alto
              and (p[2] - p[0]) <= 0.7 * (ancha[2] - ancha[0])]  # fmt: skip
    union = None
    if len(dentro) >= 2:
        union = (min(p[0] for p in dentro), min(p[1] for p in dentro),
                 max(p[2] for p in dentro), max(p[3] for p in dentro))  # fmt: skip
    if directa >= 0.85:
        origen = "prediccion_directa"
    elif union is not None and iou(ancha, union) >= 0.85:
        origen = "creada_por_fusion"
    else:
        origen = "otro"
    return {"origen": origen, "iou_directa": round(float(directa), 2), "individuales": len(dentro),
            "absorbe_individuales": origen == "prediccion_directa"
            and len(dentro) >= 2}  # fmt: skip


def origen(a) -> None:
    from sahi import AutoDetectionModel
    from sahi.postprocess.combine import GreedyNMMPostprocess
    from sahi.predict import get_sliced_prediction

    from src.utils.video_ffmpeg import leer_frames_ffmpeg

    muestra = {m[0]: m for m in json.loads((a.salida / "muestra.json").read_text())}
    modelo = AutoDetectionModel.from_pretrained(
        model_type="ultralytics", model_path=str(MODELO), confidence_threshold=0.05,
        device="cpu",
    )  # fmt: skip
    fusion = GreedyNMMPostprocess(
        match_threshold=0.5, match_metric="IOS", class_agnostic=True
    )
    resultados, reproducidas = [], 0
    for f, img in leer_frames_ffmpeg(VIDEO, muestra):
        h, w = img.shape[:2]
        res = get_sliced_prediction(img, modelo, slice_height=h // 2, slice_width=w // 4,
                                    overlap_height_ratio=0.2, overlap_width_ratio=0.2,
                                    postprocess_type="NMM", postprocess_match_threshold=1.01,
                                    verbose=0)  # fmt: skip
        crudas_obj = list(res.object_prediction_list)
        tupla = lambda ps: [(p.bbox.minx, p.bbox.miny, p.bbox.maxx, p.bbox.maxy,  # noqa: E731
                             p.score.value) for p in ps]  # fmt: skip
        crudas = tupla(crudas_obj)
        fusionadas = [
            p for p in tupla(fusion([p for p in crudas_obj if p.score.value >= 0.3]))
        ]
        ancha = muestra[f][2]
        reproducidas += int(max((iou(ancha, p) for p in fusionadas), default=0) >= 0.85)
        resultados.append({"frame": int(f), "caja": ancha, **clasificar(ancha, crudas)})
        print(f, resultados[-1]["origen"], flush=True)
    resumen = {
        "cajas": len(resultados),
        "reproducidas_en_cpu_tras_fusion": reproducidas,
        "por_origen": dict(Counter(r["origen"] for r in resultados)),
        "directas_que_ademas_absorben_individuales": sum(
            r["absorbe_individuales"] for r in resultados
        ),
    }
    (a.salida / "origen.json").write_text(json.dumps({"resumen": resumen, "cajas": resultados},
                                                     indent=1))  # fmt: skip
    print(json.dumps(resumen, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("censo")
    c.add_argument("--aspecto-min", type=float, default=0.75)
    c.add_argument("--muestra", type=int, default=40)
    c.add_argument("--salida", type=Path, required=True)
    o = sub.add_parser("origen")
    o.add_argument("--salida", type=Path, required=True)
    a = ap.parse_args()
    censo(a) if a.cmd == "censo" else origen(a)


if __name__ == "__main__":
    main()
