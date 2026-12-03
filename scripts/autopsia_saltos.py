#!/usr/bin/env python
"""¿De dónde sale cada SALTO de la pizarra (> 3 m en 0,2 s)? (3-dic-2026, petición de Alex)

Mismo salto que cuenta `linea_base_mision.medir` (dos pasos de la rejilla de 10 Hz, la ficha visible
en los tres instantes, episodios seguidos contados una vez). Cada salto se clasifica por lo que hay
en las DETECCIONES de su identidad alrededor (`clase_en`), y la misma clasificación se aplica a
instantes al azar como CONTROL: una clase solo explica los saltos si sale en ellos más que al azar.

Por qué mirar las detecciones y no las dos filas del salto: la fila está suavizada (~2 s reales,
cruzando huecos), así que una identidad que reaparece en otro sitio tras un hueco arrastra sus
últimas filas reales hacia allí y el salto aparece entre filas cuya detección está quieta.

Con GT (alevín A) se añade si la ficha casa con una persona antes del salto y con otra después.

Necesita la captura de identidades (`banco_mision.correr_capturando`): pickle con `csv`,
`identidades` (posición = id − 1) y `cache` (el filtrado que vio el tracker).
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
sys.path.insert(0, str(R / "scripts"))

import linea_base_mision as lb  # noqa: E402


def eventos_de_salto(sim: dict) -> list[tuple[int, int]]:
    """[(id, k)]: k = índice de la rejilla donde empieza cada salto (como `lb.medir`)."""
    salida = []
    for ident, (vis, x, y, _et, _hueco) in sim["fichas"].items():
        d2 = np.hypot(x[2:] - x[:-2], y[2:] - y[:-2])
        es = (d2 > 3.0) & vis[2:] & vis[1:-1] & vis[:-2]
        inicio = es & ~np.r_[False, es[:-1]]
        salida += [(int(ident), int(k)) for k in np.flatnonzero(inicio)]
    return salida


def _detecciones(cap: dict) -> dict:
    """{id: [(frame, j), ...]} ordenado: las detecciones de cada identidad (id = posición + 1)."""
    return {i: sorted((int(f), int(j)) for f, j in ident)
            for i, ident in enumerate(cap["identidades"], start=1)}  # fmt: skip


def clase_en(dets: list, cache: dict, fps: float, t: float, salto_px: float = 25.0,
             ventana_s: float = 2.5, v_max: float = 8.0) -> str:  # fmt: skip
    """Qué hay en las DETECCIONES de la identidad alrededor del instante t.

    - `hueco_reengancha_lejos`: el hueco (> 0,3 s sin detección) más cercano a t, a ≤ `ventana_s`,
      implica ir a > `v_max` m/s Y el pie salta en la imagen > max(`salto_px`, 0,75 × alto): la
      identidad reaparece en otra persona;
    - `hueco_salto_metros`: ese hueco implica > `v_max` m/s pero con poco salto en píxeles (en el
      fondo, unos píxeles son metros: otra persona cercana o temblor; no se separan);
    - `hueco_plausible`: hay hueco cerca, pero lo de después es alcanzable;
    - `borde_identidad`: sin hueco, pero la identidad nace o muere a ≤ `ventana_s`;
    - `sin_hueco`.
    """
    if len(dets) < 2:
        return "sin_hueco"
    ts = np.array([f for f, _ in dets]) / fps
    d = [cache[f][j] for f, j in dets]
    mejor = None
    for g in np.flatnonzero(np.diff(ts) > 0.3):
        lejos = abs((ts[g] + ts[g + 1]) / 2 - t)
        if lejos <= ventana_s and (mejor is None or lejos < mejor[0]):
            a, b = d[g], d[g + 1]
            v = float(np.hypot(b[0] - a[0], b[1] - a[1])) / (ts[g + 1] - ts[g])
            px = float(np.hypot((b[2] + b[4] - a[2] - a[4]) / 2, b[5] - a[5]))
            mejor = (lejos, v, px, max(a[5] - a[3], b[5] - b[3]))
    if mejor is None:
        borde = min(abs(ts[0] - t), abs(ts[-1] - t))
        return "borde_identidad" if borde <= ventana_s else "sin_hueco"
    _, v, px, alto = mejor
    if v > v_max and px > max(salto_px, 0.75 * alto):
        return "hueco_reengancha_lejos"
    return "hueco_salto_metros" if v > v_max else "hueco_plausible"


def clasificar(df, sim, cap, n_control: int | None = None, semilla: int = 0) -> tuple:
    """(saltos, control): la clase de cada salto y la de instantes AL AZAR de fichas visibles.

    El control es obligatorio: una clase que sale igual de a menudo al azar no explica nada (la
    primera versión de este script, que miraba la velocidad de las detecciones en ± 2,5 s, daba
    «geometría» al 93 % de los saltos porque en el fondo casi toda identidad pasa de 10 m/s por
    temblor en algún momento de 5 s).
    """
    rej = sim["rejilla"]
    con_t = df[df.tiempo_s > 0]
    fps = float(np.median(con_t.frame / con_t.tiempo_s))
    dets = _detecciones(cap)
    saltos = []
    for ident, k in eventos_de_salto(sim):
        _vis, x, y, et, hueco = sim["fichas"][ident]
        clase = ("puente" if hueco[k + 1] > 0.25
                 else clase_en(dets.get(ident, []), cap["cache"], fps, rej[k] + 0.1))  # fmt: skip
        saltos.append({"id": ident, "t": round(float(rej[k]), 2), "x": round(float(x[k + 1]), 1),
                       "y": round(float(y[k + 1]), 1), "origen": clase,
                       "cambia_etiqueta": bool(et[k] != et[k + 2])})  # fmt: skip
    rng = np.random.default_rng(semilla)
    ids = list(sim["fichas"])
    control = []
    while len(control) < (n_control or len(saltos)):
        ident = ids[rng.integers(len(ids))]
        k = int(rng.integers(len(rej)))
        if sim["fichas"][ident][0][k]:
            control.append(clase_en(dets.get(ident, []), cap["cache"], fps, rej[k]))
    return saltos, control


def con_gt(saltos: list[dict], df, gt_m: dict, fps: float) -> None:
    """Añade `persona_antes/despues` (GT) a los saltos que caen en la ventana del GT."""
    from autopsia_exceso import _casar, fichas_en

    frames = np.array(sorted(gt_m))
    por_id = {}
    for s in saltos:
        f_ant = frames[frames <= s["t"] * fps]
        f_des = frames[frames >= (s["t"] + 0.2) * fps]
        if not len(f_ant) or not len(f_des):
            continue
        fa, fd = int(f_ant[-1]), int(f_des[0])
        if (s["t"] * fps - fa) > 0.6 * fps or (fd - (s["t"] + 0.2) * fps) > 0.6 * fps:
            continue
        personas = []
        for f in (fa, fd):
            if f not in por_id:
                por_id[f] = fichas_en(df, np.array([f / fps]))[0]
            fs = por_id[f]
            casado = _casar(fs, gt_m[f])
            i = next((i for i, x in enumerate(fs) if x["id"] == s["id"]), None)
            personas.append(
                gt_m[f][casado[i]].obj_id if i is not None and i in casado else None
            )
        s["persona_antes"], s["persona_despues"] = personas
        s["cambio_de_persona_gt"] = (
            None if None in personas else bool(personas[0] != personas[1])
        )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--captura", type=Path, required=True)
    ap.add_argument("--campo", type=float, nargs=2, required=True)
    ap.add_argument("--salto-px", type=float, default=25.0)
    ap.add_argument("--gt", type=Path, default=None)
    ap.add_argument("--homografia", type=Path, default=None)
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--fps", type=float, default=25.0)
    ap.add_argument("--k-px", type=float, default=3.5)
    ap.add_argument("--salida", type=Path, required=True)
    a = ap.parse_args()
    cap = pickle.loads(a.captura.read_bytes())
    largo, ancho = a.campo
    df = lb.lo_que_pinta(Path(cap["csv"]), largo, ancho, None, None)
    desde, hasta = float(df.tiempo_s.min()), float(df.tiempo_s.max())
    sim = lb.simular(df, desde, hasta)
    minutos = (hasta - desde) / 60.0
    saltos, control = clasificar(df, sim, cap)
    if a.gt is not None:
        from autopsia_exceso import gt_con_radio

        gt_m = gt_con_radio(a.gt, np.load(a.homografia), a.offset, 15, 2.0, a.k_px)
        _ids_gt(a.gt, a.homografia, a.offset, gt_m)  # mismo orden que gt_con_radio
        con_gt(saltos, df, gt_m, a.fps)

    def tercio(y):
        return "cerca" if y < ancho / 3 else ("medio" if y < 2 * ancho / 3 else "fondo")

    origen = Counter(s["origen"] for s in saltos)
    res = {
        "csv": cap["csv"],
        "saltos": len(saltos),
        "saltos_por_min": round(len(saltos) / minutos, 1),
        "por_origen_por_min": {
            k: round(v / minutos, 1) for k, v in origen.most_common()
        },
        "por_origen_pct": {
            k: round(100 * v / len(saltos), 1) for k, v in origen.most_common()
        },
        "control_al_azar_pct": {
            k: round(100 * v / len(control), 1)
            for k, v in Counter(control).most_common()
        },
        "por_tercio_pct": {
            k: round(100 * v / len(saltos), 1)
            for k, v in Counter(tercio(s["y"]) for s in saltos).most_common()
        },
        "con_cambio_de_etiqueta_pct": round(
            100 * np.mean([s["cambia_etiqueta"] for s in saltos]), 1
        ),
        "por_origen_y_tercio": {
            o: dict(Counter(tercio(s["y"]) for s in saltos if s["origen"] == o))
            for o in origen
        },
    }
    if a.gt is not None:
        con = [s for s in saltos if s.get("cambio_de_persona_gt") is not None]
        res["gt"] = {
            "saltos_con_gt": len(con),
            "cambian_de_persona_segun_gt": sum(s["cambio_de_persona_gt"] for s in con),
            "por_origen": {
                o: [sum(s["cambio_de_persona_gt"] for s in con if s["origen"] == o),
                    sum(1 for s in con if s["origen"] == o)]
                for o in origen
            },  # fmt: skip
        }
    a.salida.mkdir(parents=True, exist_ok=True)
    (a.salida / "saltos.json").write_text(json.dumps(saltos, ensure_ascii=False))
    (a.salida / "resumen.json").write_text(
        json.dumps(res, indent=1, ensure_ascii=False)
    )
    print(json.dumps(res, indent=1, ensure_ascii=False))


def _ids_gt(ruta_gt, homografia, offset, gt_m) -> None:
    """Pone el id de track del GT a cada persona (gt_con_radio no lo guarda)."""
    from src.evaluation.gt_parser import parsear_cvat

    por_frame = {}
    for tr in parsear_cvat(ruta_gt):
        for c in tr.cajas:
            por_frame.setdefault(offset + 15 * c.frame_local, []).append(tr.track_id)
    for f, personas in gt_m.items():
        for o, tid in zip(personas, por_frame.get(f, [])):
            o.obj_id = tid


if __name__ == "__main__":
    main()
