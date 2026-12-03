#!/usr/bin/env python
"""Hojas para revisar A OJO las fichas de un equipo en frames en que la pizarra pinta más de N.

Complemento de `autopsia_exceso.py` en una pata SIN GT de posiciones (el alevín B, 3-dic-2026).
Una hoja por (frame, equipo) elegido:

- arriba, el fotograma entero (reducido) con TODAS las fichas de ese equipo numeradas;
- abajo, un recorte ampliado por ficha:
  * ficha con detección (`real`): la caja es LA DETECCIÓN DE LA FILA (su identidad en su frame,
    `hoja_otro_v3.deteccion_de_la_fila`), nunca «la más cercana a la posición del CSV»
    (docs/auditoria_hojas.md);
  * ficha sin detección (`interp` / `puente`): no hay caja; se marca con una cruz el píxel al que
    cae su posición, estimado con una afinidad local metros → píxel ajustada sobre las 6
    detecciones del frame más cercanas en metros (el pie). Es una ESTIMACIÓN: sirve para ver si
    allí hay alguien, no para medir.

La selección es estratificada en el tiempo (`--bloques` tramos iguales, un frame por tramo y
equipo, al azar con semilla fija) entre los frames en que ESE equipo pasa de N en la pizarra.
Escribe `lista.json` con lo que se pinta en cada hoja (para cruzar las marcas).

Necesita la captura de identidades (`banco_mision.correr_capturando`) en un pickle con `csv`,
`identidades` y `cache`.
"""

import argparse
import json
import pickle
import sys
from pathlib import Path

import numpy as np

R = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(R))
sys.path.insert(0, str(R / "scripts"))

import linea_base_mision as lb  # noqa: E402
from autopsia_exceso import fichas_en  # noqa: E402
from hoja_otro_v3 import deteccion_de_la_fila  # noqa: E402

LADO = 56  # px del recorte en el vídeo
ESCALA = 3  # ampliación del recorte


def pixel_estimado(x: float, y: float, dets: list) -> tuple[float, float] | None:
    """Píxel del pie para (x, y) en metros (afinidad local sobre las detecciones cercanas)."""
    if len(dets) < 3:
        return None
    m = np.array([d[:2] for d in dets], float)
    pie = np.array([((d[2] + d[4]) / 2, d[5]) for d in dets], float)
    cerca = np.argsort(np.hypot(*(m - [x, y]).T))[:6]
    A = np.c_[m[cerca], np.ones(len(cerca))]
    sol, *_ = np.linalg.lstsq(A, pie[cerca], rcond=None)
    return tuple(np.array([x, y, 1.0]) @ sol)


def elegir(df, fps: float, por_equipo: int, bloques: int, semilla: int) -> list:
    """[(frame, equipo)] estratificado en el tiempo entre los frames con exceso de ese equipo."""
    frames = np.array(sorted(df.frame.unique()))
    por_instante = fichas_en(df, frames / fps)
    rng = np.random.default_rng(semilla)
    elegidos = []
    tramos = np.array_split(np.arange(len(frames)), bloques)
    for e in ("A", "B"):
        exceso = np.array(
            [sum(f["eq"] == e for f in fs) > por_equipo for fs in por_instante]
        )
        for tramo in tramos:
            candidatos = tramo[exceso[tramo]]
            if len(candidatos):
                i = int(rng.choice(candidatos))
                elegidos.append((int(frames[i]), e, por_instante[i]))
    return elegidos


def main() -> None:
    import cv2
    import pandas as pd

    from src.utils.video_ffmpeg import leer_frames_ffmpeg

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--captura", type=Path, required=True)
    ap.add_argument("--cache-crudo", type=Path, required=True)
    ap.add_argument("--video", type=Path, required=True)
    ap.add_argument("--campo", type=float, nargs=2, required=True)
    ap.add_argument("--por-equipo", type=int, required=True)
    ap.add_argument("--bloques", type=int, default=8)
    ap.add_argument("--semilla", type=int, default=0)
    ap.add_argument("--salida", type=Path, required=True)
    a = ap.parse_args()

    cap = pickle.loads(a.captura.read_bytes())
    crudo_d = pickle.loads(a.cache_crudo.read_bytes())
    crudo = {e["frame_idx"]: e["dets"] for e in crudo_d["cache"]}
    fps = float(crudo_d["fps"])
    df = lb.lo_que_pinta(Path(cap["csv"]), *a.campo, None, None)
    elegidos = elegir(df, fps, a.por_equipo, a.bloques, a.semilla)

    filas = df[df.frame.isin([f for f, _, _ in elegidos])]
    filas = filas.assign(
        k=deteccion_de_la_fila(filas, cap["identidades"], cap["cache"], crudo)
    )
    k_de = {(int(r.frame), int(r.id_jugador)): r.k for r in filas.itertuples()}
    etq_de = {(int(r.frame), int(r.id_jugador)): r.etiqueta for r in filas.itertuples()}

    a.salida.mkdir(parents=True, exist_ok=True)
    lista = []
    por_frame = {}
    for f, e, fs in elegidos:
        por_frame.setdefault(f, []).append((e, fs))
    for f, img in leer_frames_ffmpeg(a.video, por_frame):
        alto, ancho = img.shape[:2]
        for e, fs in por_frame[f]:
            mias = [x for x in fs if x["eq"] == e]
            recortes, vista = [], img.copy()
            for n, x in enumerate(mias, start=1):
                k = k_de.get((f, x["id"]))
                tiene_caja = x["tipo"] == "real" and k is not None and not pd.isna(k)
                if tiene_caja:
                    x1, y1, x2, y2 = (float(v) for v in crudo[f][int(k)][2:6])
                    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
                else:
                    p = pixel_estimado(x["x"], x["y"], crudo[f])
                    cx, cy = p if p else (ancho / 2, alto / 2)
                    cy -= 12  # la cruz marca el pie; centrar el recorte en el cuerpo
                ox = int(np.clip(cx - LADO / 2, 0, ancho - LADO))
                oy = int(np.clip(cy - LADO / 2, 0, alto - LADO))
                rec = cv2.resize(img[oy : oy + LADO, ox : ox + LADO], None, fx=ESCALA,  # noqa: E203
                                 fy=ESCALA, interpolation=cv2.INTER_CUBIC)  # fmt: skip
                color = (0, 255, 255) if tiene_caja else (255, 0, 255)
                if tiene_caja:
                    cv2.rectangle(
                        rec,
                        (int((x1 - ox) * ESCALA), int((y1 - oy) * ESCALA)),
                        (int((x2 - ox) * ESCALA), int((y2 - oy) * ESCALA)),
                        color,
                        1,
                    )
                    cv2.rectangle(
                        vista, (int(x1), int(y1)), (int(x2), int(y2)), color, 2
                    )
                else:
                    px, py = int((cx - ox) * ESCALA), int((cy + 12 - oy) * ESCALA)
                    cv2.drawMarker(rec, (px, py), color, cv2.MARKER_CROSS, 14, 1)
                    cv2.drawMarker(
                        vista, (int(cx), int(cy + 12)), color, cv2.MARKER_CROSS, 18, 2
                    )
                cv2.putText(vista, str(n), (int(cx) + 8, int(cy) - 14), cv2.FONT_HERSHEY_SIMPLEX,
                            0.8, color, 2)  # fmt: skip
                txt = f"{n} {x['tipo'][:4]} {etq_de.get((f, x['id']), '?')}"
                cv2.rectangle(rec, (0, 0), (rec.shape[1], 16), (0, 0, 0), -1)
                cv2.putText(rec, txt, (2, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.42, color, 1)
                recortes.append(rec)
                lista.append({"frame": f, "equipo": e, "n": n, "id": x["id"], "tipo": x["tipo"],
                              "etiqueta": etq_de.get((f, x["id"])), "x_m": round(x["x"], 1),
                              "y_m": round(x["y"], 1), "caja": bool(tiene_caja)})  # fmt: skip
            lado = LADO * ESCALA
            cols = 8
            filas_r = int(np.ceil(len(recortes) / cols))
            rejilla = np.zeros((filas_r * lado, cols * lado, 3), np.uint8)
            for i, rec in enumerate(recortes):
                r, c = divmod(i, cols)
                fila_px, col_px = slice(r * lado, (r + 1) * lado), slice(
                    c * lado, (c + 1) * lado
                )
                rejilla[fila_px, col_px] = rec
            arriba = cv2.resize(vista, (cols * lado, int(alto * cols * lado / ancho)))
            titulo = np.zeros((28, cols * lado, 3), np.uint8)
            cv2.putText(titulo, f"frame {f} ({f / fps:.1f} s) equipo {e}: {len(mias)} fichas",
                        (6, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)  # fmt: skip
            cv2.imwrite(str(a.salida / f"hoja_{f}_{e}.jpg"), np.vstack([titulo, arriba, rejilla]),
                        [cv2.IMWRITE_JPEG_QUALITY, 88])  # fmt: skip
    (a.salida / "lista.json").write_text(
        json.dumps(lista, indent=1, ensure_ascii=False)
    )
    print(f"✓ {len(elegidos)} hojas y {len(lista)} fichas en {a.salida}")


if __name__ == "__main__":
    main()
