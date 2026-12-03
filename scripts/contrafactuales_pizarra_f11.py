#!/usr/bin/env python
"""Contrafactuales del bloque 1 de la pizarra F11 (3-dic-2026), SIN tocar producción.

Dos preguntas, sobre el CSV de una pasada:

1. `barrido`: ¿qué pasa si la pizarra no puentea huecos del CSV y solo pinta las filas interpoladas
   de huecos cortos? Variantes (puente 3 s / sin puente) × (interpoladas en huecos ≤ g s). Mide el %
   del tiempo con más de N por equipo (lo que pinta la pizarra) y, con GT, cuántas fichas están
   bien y cuántas no (todas las de los frames del GT, radio por profundidad con `--k-px`).
2. `portero`: el portero POR FOTOGRAMA. En cada frame, la fila real más profunda dentro del área de
   cada lado pasa a `portero_X` del equipo que defiende ese lado, si ese frame no tiene ya
   un portero coronado. Escribe el CSV modificado (para hojas y para el banco) y mide la pizarra.

Uso:
    python scripts/contrafactuales_pizarra_f11.py barrido --pata villa
    python scripts/contrafactuales_pizarra_f11.py portero --csv <posiciones.csv> --campo 100 64 \\
        --lado-alto A --lado-bajo B
"""

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

R = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(R))
sys.path.insert(0, str(R / "scripts"))

import autopsia_exceso as ae  # noqa: E402
import linea_base_mision as lb  # noqa: E402

PATAS = {
    "alevinb": ("outputs/autopsia_f11/base/alevinb/posiciones_base.csv", 100, 64, 11, None),
    "villa": ("outputs/autopsia_f11/bancos/villa/posiciones_base.csv", 105, 68, 11,
              ("data/annotations/ground_truth_tracking/annotations.xml",
               "data/calibracion/homografia.npy", 7500, 25.0, 3.5)),
    "benja": ("outputs/autopsia_f11/bancos/benja/posiciones_base.csv", 62, 40, 7,
              ("data/annotations/gt_benja/annotations.xml",
               "data/calibracion_benja/homografia_benja.npy", 9750, 29.97002997, 0.0)),
    "benja_p1": ("outputs/autopsia_f11/bancos/benja_p1/posiciones_base.csv", 62, 40, 7, None),
}  # fmt: skip
VARIANTES = [
    ("hoy (puente 3 s, interpoladas de huecos ≤ 6 s)", 3.0, None),
    ("sin puentes", 0.25, None),
    ("sin puentes, interpoladas ≤ 1,5 s", 0.25, 1.5),
    ("sin puentes, interpoladas ≤ 1 s", 0.25, 1.0),
    ("sin puentes, interpoladas ≤ 0,5 s", 0.25, 0.5),
    ("solo reales", 0.25, 0.0),
]


def quitar_interpoladas_largas(
    df: pd.DataFrame, max_hueco_s: float | None
) -> pd.DataFrame:
    """Quita las rachas interpoladas cuyo hueco (de real a real) dura más de max_hueco_s."""
    if max_hueco_s is None:
        return df
    df = df.sort_values(["id_jugador", "tiempo_s"])
    real, ident, t = (
        df.es_real.to_numpy(),
        df.id_jugador.to_numpy(),
        df.tiempo_s.to_numpy(),
    )
    mantener = np.ones(len(df), bool)
    i = 0
    while i < len(df):
        if real[i] == 1:
            i += 1
            continue
        j = i
        while j + 1 < len(df) and real[j + 1] == 0 and ident[j + 1] == ident[i]:
            j += 1
        t0 = t[i - 1] if i > 0 and ident[i - 1] == ident[i] else t[i]
        t1 = t[j + 1] if j + 1 < len(df) and ident[j + 1] == ident[i] else t[j]
        if t1 - t0 > max_hueco_s:
            mantener[i : j + 1] = False  # noqa: E203
        i = j + 1
    return df[mantener]


def portero_por_frame(df: pd.DataFrame, largo: float, ancho: float, lado_alto: str,
                      lado_bajo: str, fondo_area: float = 16.5,
                      ancho_area: float = 40.32) -> tuple[pd.DataFrame, int]:  # fmt: skip
    """(CSV con el portero por fotograma, filas cambiadas). Solo filas reales dentro del campo."""
    df = df.copy()
    r = df[(df.es_real == 1) & df.etiqueta.isin(["A", "B", "portero_A", "portero_B"])
           & df.x_m.between(0, largo)]  # fmt: skip
    y0, y1 = ancho / 2 - ancho_area / 2, ancho / 2 + ancho_area / 2
    cambios = 0
    for eq, en_area, profundo_primero in (
        (lado_alto, r.x_m >= largo - fondo_area, False),
        (lado_bajo, r.x_m <= fondo_area, True),
    ):
        sub = r[en_area & r.y_m.between(y0, y1)]
        con_portero = set(r[r.etiqueta == f"portero_{eq}"].frame)
        mas_profundo = (
            sub.sort_values("x_m", ascending=profundo_primero).groupby("frame").head(1)
        )
        mas_profundo = mas_profundo[~mas_profundo.frame.isin(con_portero)
                                    & (mas_profundo.etiqueta != f"portero_{eq}")]  # fmt: skip
        df.loc[mas_profundo.index, "etiqueta"] = f"portero_{eq}"
        cambios += len(mas_profundo)
    return df, cambios


def _barrido(pata: str) -> None:
    csv, largo, ancho, n, gt = PATAS[pata]
    # sin el filtro de interpoladas de la pizarra: el barrido lo aplica en cada variante
    base = lb.lo_que_pinta(R / csv, largo, ancho, None, None, max_hueco_interp_s=None)
    gt_m = (ae.gt_con_radio(R / gt[0], np.load(R / gt[1]), gt[2], 15, 2.0, gt[4])
            if gt else None)  # fmt: skip
    original = lb.MAX_HUECO_S
    try:
        for nombre, puente, g in VARIANTES:
            lb.MAX_HUECO_S = puente
            df = quitar_interpoladas_largas(base, g)
            e = ae.estructura(df, n)
            linea = (f"{pata:8s} {nombre:46s} más de {n}: {e['A']['pct_mas_todas']:5.1f} · "
                     f"{e['B']['pct_mas_todas']:5.1f}")  # fmt: skip
            if gt_m:
                c = ae.causas(df, gt_m, gt[3], 0)["fichas_por_causa"]
                malas = sum(v for k, v in c.items() if k != "bien")
                linea += f" | GT bien {c['bien']} · no bien {malas}"
            print(linea, flush=True)
    finally:
        lb.MAX_HUECO_S = original


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("barrido")
    b.add_argument("--pata", choices=sorted(PATAS), required=True)
    p = sub.add_parser("portero")
    p.add_argument("--csv", type=Path, required=True)
    p.add_argument("--campo", type=float, nargs=2, required=True)
    p.add_argument("--lado-alto", required=True, help="equipo que defiende x = largo")
    p.add_argument("--lado-bajo", required=True, help="equipo que defiende x = 0")
    a = ap.parse_args()
    if a.cmd == "barrido":
        _barrido(a.pata)
        return
    largo, ancho = a.campo
    nuevo, n = portero_por_frame(
        pd.read_csv(a.csv), largo, ancho, a.lado_alto, a.lado_bajo
    )
    salida = a.csv.with_name(a.csv.stem + "_portero_por_frame.csv")
    nuevo.to_csv(salida, index=False)
    for nombre, c in (("base", a.csv), ("portero por fotograma", salida)):
        df = lb.lo_que_pinta(c, largo, ancho, None, None)
        m = lb.medir(lb.simular(df, float(df.tiempo_s.min()), float(df.tiempo_s.max())),
                     largo, ancho, 11, 2.0)  # fmt: skip
        print(nombre, {e: v["pct_mas_de_11"] for e, v in m["simultaneas"].items()},
              "cambios A↔B/min", m["cambios_AB_por_min"])  # fmt: skip
    print(f"filas cambiadas: {n} → {salida}")


if __name__ == "__main__":
    main()
