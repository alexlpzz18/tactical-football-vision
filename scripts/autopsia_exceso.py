#!/usr/bin/env python
"""Autopsia del EXCESO de la pizarra: ¿de dónde sale cada ficha de más en un equipo? (3-dic-2026)

Petición de Alex: en F11 la pizarra pinta más de 11 en un equipo más de la mitad del tiempo. Aquí
se descompone ese exceso con lo que la pizarra pinta DE VERDAD (`linea_base_mision`: sus filtros,
su interpolación entre filas y su puente de huecos de hasta 3 s), no con las filas del CSV.

Dos capas:

1. ESTRUCTURA, en todo el tramo (sin GT): cada ficha visible en cada instante es
   - `real`: su fila más cercana en el tiempo es una detección (`es_real` 1);
   - `interp`: su fila más cercana es una fila interpolada del CSV (`es_real` 0);
   - `puente`: la pizarra la está pintando a través de un HUECO del CSV (> 0,25 s sin filas).
   Se da el % de instantes con más de N con todas, sin los puentes y solo con las reales.

2. CAUSAS, en los frames del GT de posiciones (alevín A, benjamín): las fichas de cada equipo se
   casan 1-a-1 (Hungarian, radio `radio_m`) con TODAS las personas del GT, árbitro incluido. En los
   frames con más de N en un equipo (radio fijo, o por profundidad con `--k-px`), cada ficha
   de ese equipo es:
   - `bien`: casada con un jugador de SU equipo;
   - `a_equipo`: casada con un jugador del rival (error de clasificación);
   - `d_arbitro`: casada con el árbitro (si el GT lo anota);
   - `b_duplicado`: sin casar, pero dentro del radio de una persona del GT que ya tiene ficha;
   - `mal_puesta`: sin casar, a ≤ max(5 m, 2 × radio) de alguna persona (la fila de alguien);
   - `c_nadie`: sin casar y sin ninguna persona del GT a esa distancia (falso positivo
     dentro del campo, o la ficha muerta de alguien que ya no está ahí).
   Los nombres A/B del sistema son arbitrarios: se elige el cruce que más casa.

Solo lee CSVs y el GT.

Uso:
    python scripts/autopsia_exceso.py --csv <posiciones.csv> --campo 105 68 --por-equipo 11 \\
        --gt data/annotations/ground_truth_tracking/annotations.xml \\
        --homografia data/calibracion/homografia.npy --offset 7500 --fps 25
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment

R = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(R))
sys.path.insert(0, str(R / "scripts"))

import linea_base_mision as lb  # noqa: E402

TIPOS = ("real", "interp", "puente")
CAUSAS = ("bien", "a_equipo", "d_arbitro", "b_duplicado", "mal_puesta", "c_nadie")
GT_EQUIPO = {"A": "A", "B": "B", "portero_A": "A", "portero_B": "B"}


def fichas_en(df: pd.DataFrame, tiempos: np.ndarray) -> list[dict]:
    """Lo que la pizarra pinta en cada instante de `tiempos` (misma regla que `lb.simular`).

    Devuelve, por instante, {"id", "x", "y", "eq" ('A'/'B'), "tipo"} de cada ficha visible.
    """
    salida = [[] for _ in tiempos]
    for ident, g in df.groupby("id_jugador"):
        t = g.tiempo_s.to_numpy()
        x, y = g.x_m.to_numpy(), g.y_m.to_numpy()
        et, real = g.etiqueta.to_numpy(), g.es_real.to_numpy()
        i = np.searchsorted(t, tiempos, side="right") - 1
        con = i >= 0
        i0 = np.clip(i, 0, len(t) - 1)
        i1 = np.clip(i0 + 1, 0, len(t) - 1)
        ultimo = i0 == len(t) - 1
        dt = t[i1] - t[i0]
        visible = con & np.where(
            ultimo, tiempos - t[i0] <= lb.COLA_S, dt <= lb.MAX_HUECO_S
        )
        f = np.where(
            ultimo | (dt <= 0), 0.0, (tiempos - t[i0]) / np.where(dt > 0, dt, 1)
        )
        cerca = np.where(np.abs(t[i1] - tiempos) < np.abs(t[i0] - tiempos), i1, i0)
        hueco = np.where(ultimo, 0.0, dt)
        for k in np.flatnonzero(visible):
            eq = lb.EQUIPO.get(et[i0[k]], "")
            if not eq:
                continue
            tipo = (
                "puente"
                if hueco[k] > 0.25
                else ("real" if real[cerca[k]] == 1 else "interp")
            )
            salida[k].append(
                {
                    "id": int(ident),
                    "x": float(x[i0[k]] + f[k] * (x[i1[k]] - x[i0[k]])),
                    "y": float(y[i0[k]] + f[k] * (y[i1[k]] - y[i0[k]])),
                    "eq": eq,
                    "tipo": tipo,
                }
            )
    return salida


def estructura(df: pd.DataFrame, por_equipo: int) -> dict:
    """% de instantes (10 Hz) con más de `por_equipo`, con y sin las fichas sin detección."""
    desde, hasta = float(df.tiempo_s.min()), float(df.tiempo_s.max())
    tiempos = np.arange(desde, hasta, lb.PASO_S)
    por_instante = fichas_en(df, tiempos)
    salida = {}
    for e in ("A", "B"):
        n = {k: np.array([sum(f["eq"] == e and f["tipo"] == k for f in fs)
                          for fs in por_instante]) for k in TIPOS}  # fmt: skip
        todas = n["real"] + n["interp"] + n["puente"]
        sobre = todas > por_equipo
        salida[e] = {
            "pct_mas_todas": round(100 * float(sobre.mean()), 1),
            "pct_mas_sin_puentes": round(
                100 * float((n["real"] + n["interp"] > por_equipo).mean()), 1
            ),
            "pct_mas_solo_reales": round(
                100 * float((n["real"] > por_equipo).mean()), 1
            ),
            "mediana_todas_reales": [int(np.median(todas)), int(np.median(n["real"]))],
            "en_instantes_con_exceso": {
                k: round(float(n[k][sobre].mean()), 2) for k in TIPOS
            },
            "exceso_medio": round(float((todas - por_equipo)[sobre].mean()), 2),
        }
    return salida


def gt_con_radio(ruta_gt: Path, H: np.ndarray, offset: int, paso: int, radio_m: float,
                 k_px: float) -> dict:  # fmt: skip
    """{frame: [persona]} con TODAS las personas del GT (árbitro incluido) y su radio de casado.

    radio = max(radio_m, k_px × metros por píxel vertical en su pie): el radio por profundidad de
    `oraculo_f11_radio_profundidad.py` (k_px = 3,5 en el alevín A, medido como el p90 de la
    diferencia vertical entre el pie de la detección y el del GT en el tercio lejano). Con
    k_px = 0, radio fijo.
    """
    from types import SimpleNamespace

    from src.evaluation.gt_parser import parsear_cvat

    def metros(u, v):
        q = H @ np.array([u, v, 1.0])
        return q[:2] / q[2]

    gt = {}
    for tr in parsear_cvat(ruta_gt):
        for c in tr.cajas:
            u, v = (c.xtl + c.xbr) / 2, c.ybr
            p = metros(u, v)
            mpp = float(np.hypot(*(metros(u, v + 1) - p)))
            gt.setdefault(offset + paso * c.frame_local, []).append(
                SimpleNamespace(
                    pos=(float(p[0]), float(p[1])),
                    team=c.team if c.team is not None else tr.team,
                    label=tr.label,
                    radio=max(radio_m, k_px * mpp),
                )
            )
    return gt


def _casar(fs: list[dict], gt: list) -> dict:
    """{índice de ficha: índice de persona del GT} 1-a-1, cada persona con SU radio."""
    if not fs or not gt:
        return {}
    a = np.array([[f["x"], f["y"]] for f in fs])
    b = np.array([o.pos for o in gt], float)
    r = np.array([o.radio for o in gt], float)
    d = np.linalg.norm(a[:, None] - b[None], axis=2)
    filas, cols = linear_sum_assignment(np.where(d <= r[None], d, 1e6))
    return {int(i): int(j) for i, j in zip(filas, cols) if d[i, j] <= r[j]}


def causas(
    df: pd.DataFrame,
    gt_m: dict,
    fps: float,
    por_equipo: int,
    radio_lejos_m: float = 5.0,
) -> dict:
    """Causa de cada ficha de un equipo en los frames del GT en que ese equipo pasa de N."""
    frames = sorted(f for f in gt_m if df.frame.min() <= f <= df.frame.max())
    tiempos = np.array(frames, float) / fps
    por_instante = fichas_en(df, tiempos)

    def contar(cruce: dict) -> tuple[dict, int, int]:
        cuenta = {(t, c): 0 for t in TIPOS for c in CAUSAS}
        n_frames = n_exceso = 0
        for fs, f in zip(por_instante, frames):
            gt = gt_m[f]
            casado = _casar(fs, gt)
            ocupada = set(casado.values())
            for e in ("A", "B"):
                mias = [i for i, x in enumerate(fs) if x["eq"] == e]
                if len(mias) <= por_equipo:
                    continue
                n_frames += 1
                n_exceso += len(mias) - por_equipo
                for i in mias:
                    cuenta[(fs[i]["tipo"], _causa(fs[i], i, casado, ocupada, gt, cruce,
                                                  radio_lejos_m))] += 1  # fmt: skip
        return cuenta, n_frames, n_exceso

    # nombres arbitrarios: el cruce que más fichas casa con su equipo
    mejor = max(
        ({"A": "A", "B": "B"}, {"A": "B", "B": "A"}),
        key=lambda c: sum(v for (t, k), v in contar(c)[0].items() if k == "bien"),
    )
    cuenta, n_frames, n_exceso = contar(mejor)
    total = {c: sum(cuenta[(t, c)] for t in TIPOS) for c in CAUSAS}
    malas = sum(v for c, v in total.items() if c != "bien")
    return {
        "frames_gt": len(frames),
        "frames_equipo_con_exceso": n_frames,
        "exceso_total_fichas": n_exceso,
        "fichas_por_causa": total,
        "pct_de_las_que_sobran": {
            c: round(100 * total[c] / max(malas, 1), 1) for c in CAUSAS if c != "bien"
        },
        "por_tipo_y_causa": {t: {c: cuenta[(t, c)] for c in CAUSAS} for t in TIPOS},
        "cruce_de_nombres": mejor,
    }


def _causa(ficha, i, casado, ocupada, gt, cruce, radio_lejos_m) -> str:
    if i in casado:
        o = gt[casado[i]]
        if o.label == "referee":
            return "d_arbitro"
        return "bien" if GT_EQUIPO.get(o.team) == cruce[ficha["eq"]] else "a_equipo"
    if not gt:
        return "c_nadie"
    d = np.linalg.norm(
        np.array([o.pos for o in gt], float) - [ficha["x"], ficha["y"]], axis=1
    )
    if any(d[j] <= gt[j].radio for j in ocupada):
        return "b_duplicado"
    lejos = np.maximum(radio_lejos_m, 2 * np.array([o.radio for o in gt]))
    return "mal_puesta" if (d <= lejos).any() else "c_nadie"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--csv", type=Path, required=True)
    ap.add_argument("--campo", type=float, nargs=2, required=True)
    ap.add_argument("--por-equipo", type=int, required=True)
    ap.add_argument("--gt", type=Path, default=None)
    ap.add_argument("--homografia", type=Path, default=None)
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--paso-gt", type=int, default=15)
    ap.add_argument("--fps", type=float, default=25.0)
    ap.add_argument(
        "--radio", type=float, default=2.0, help="radio mínimo de casado (m)"
    )
    ap.add_argument(
        "--k-px",
        type=float,
        default=0.0,
        help="radio por profundidad (px de pie); 0 = fijo",
    )
    ap.add_argument("--salida", type=Path, default=None)
    a = ap.parse_args()
    largo, ancho = a.campo
    df = lb.lo_que_pinta(a.csv, largo, ancho, None, None)
    res = {"csv": str(a.csv), "estructura": estructura(df, a.por_equipo)}
    if a.gt is not None:
        gt_m = gt_con_radio(
            a.gt, np.load(a.homografia), a.offset, a.paso_gt, a.radio, a.k_px
        )
        res["causas"] = causas(df, gt_m, a.fps, a.por_equipo)
        res["causas"]["radio_m_min"], res["causas"]["k_px"] = a.radio, a.k_px
    texto = json.dumps(res, indent=1, ensure_ascii=False)
    print(texto)
    if a.salida:
        a.salida.parent.mkdir(parents=True, exist_ok=True)
        a.salida.write_text(texto)


if __name__ == "__main__":
    main()
