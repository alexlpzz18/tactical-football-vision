#!/usr/bin/env python
"""Prueba del BRILLO RELATIVO al fondo: blancos contra negros en el alevín B (3-dic-2026).

Por qué: el equipo rival del alevín B viste de NEGRO (corrección de Alex). Una camiseta negra no
tiene tono ni saturación propios, solo brillo bajo, y a 4-7 px de ancho cada píxel mezcla camiseta y
fondo: delante de la valla azul el torso de un negro sale azulado (H ≈ 102) y SigLIP lo junta con
los blancos, cuya camiseta es blanca y azul (docs/autopsia_f11.md, sección 6). Lo que sí separa
físicamente, sin aprender nada del campo, es si el jugador es MÁS CLARO o MÁS OSCURO que el fondo
que tapa: la cámara es fija y el fondo mediano de la parte da ese fondo píxel a píxel.

Medidas por recorte (los 300 de la hoja de equipo de Alex, marcas E1 = blanco y E2 = negro):
- `v_rel`: mediana de V de los píxeles del torso que NO son fondo (|Δ BGR| ≥ 30 respecto al fondo
  mediano) menos la mediana de V del fondo en esos mismos píxeles;
- `v_torso`: mediana de V del torso entero (control: el brillo absoluto);
- delante de la valla: el fondo de ese torso tiene ≥ 30 % de píxeles en la banda azul.

Criterio ESCRITO ANTES de medir:
1. `v_rel` separa blanco de negro con AUC ≥ 0,95 en total y ≥ 0,90 delante de la valla;
2. con el umbral NATURAL 0 (más claro que el fondo = blanco), sin ajustar nada al partido, acierta
   más que SigLIP en los recortes de la franja lejana y delante de la valla;
3. no depende de la franja: el acierto con umbral 0 en cerca, media y lejos no baja de 85 %.

Uso:
    python scripts/prueba_brillo_relativo.py --pixeles outputs/hoja_equipos_alevinb/pixeles_gt.pkl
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

SIGLIP = R / "data/embeddings_equipos/etiquetas_siglip_alevinb_p1.npz"
CACHE = R / "data/tracking_alevinb/cache_alevinb_p1.pkl"
UMBRAL_FONDO = 30  # |Δ BGR| por debajo: el píxel es fondo


def medidas(torso_bgr: np.ndarray, fondo_bgr: np.ndarray) -> dict:
    """v_rel, v_torso y si el fondo es valla azul, de UN recorte de torso."""
    if torso_bgr.size == 0:
        return {"v_rel": np.nan, "v_torso": np.nan, "valla": False, "primer_plano": 0.0}
    dif = np.abs(torso_bgr.astype(int) - fondo_bgr.astype(int)).max(axis=2).reshape(-1)
    hsv = cv2.cvtColor(torso_bgr, cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(float)
    hsv_f = cv2.cvtColor(fondo_bgr, cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(float)
    pp = dif >= UMBRAL_FONDO
    azul = (hsv_f[:, 0] >= 95) & (hsv_f[:, 0] <= 130) & (hsv_f[:, 1] >= 70)
    return {
        "v_rel": (
            float(np.median(hsv[pp, 2]) - np.median(hsv_f[pp, 2]))
            if pp.any()
            else np.nan
        ),
        "v_torso": float(np.median(hsv[:, 2])),
        "valla": bool(azul.mean() >= 0.3),
        "primer_plano": float(pp.mean()),
    }


def etiquetas_siglip(items: list) -> list:
    """Etiqueta SigLIP ('E1'/'E2' por mayoría de acuerdo con las marcas) de cada recorte, o None."""
    z = np.load(SIGLIP, allow_pickle=True)
    lab = {(int(f), int(k)): int(e) for (f, k), e in zip(z["claves"], z["etiqueta"])}
    crudo = {
        e["frame_idx"]: e["dets"] for e in pickle.loads(CACHE.read_bytes())["cache"]
    }
    crudas = []
    for it in items:
        cajas = np.array(
            [d[2:6] for d in crudo.get(int(it["frame"]), [])], float
        ).reshape(-1, 4)
        k = (
            int(np.argmin(np.abs(cajas - np.array(it["caja"], float)).sum(1)))
            if len(cajas)
            else None
        )
        crudas.append(lab.get((int(it["frame"]), k)) if k is not None else None)
    marcas = [it["marca"] for it in items]
    acuerdo = np.mean([(c == 1) == (m == "E1") for c, m in zip(crudas, marcas)
                       if c is not None and m in ("E1", "E2")])  # fmt: skip
    uno = "E1" if acuerdo >= 0.5 else "E2"
    otro = "E2" if uno == "E1" else "E1"
    return [None if c is None else (uno if c == 1 else otro) for c in crudas]


def auc(pos: np.ndarray, neg: np.ndarray) -> float:
    from sklearn.metrics import roc_auc_score

    y = np.r_[np.ones(len(pos)), np.zeros(len(neg))]
    return (
        float(roc_auc_score(y, np.r_[pos, neg]))
        if len(pos) and len(neg)
        else float("nan")
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pixeles", type=Path, required=True)
    a = ap.parse_args()
    items = [it for it in pickle.loads(a.pixeles.read_bytes())["items"]
             if it["marca"] in ("E1", "E2")]  # fmt: skip
    filas = [{**medidas(it["torso_bgr"], it["fondo_bgr"]), "marca": it["marca"],
              "franja": it["franja"]} for it in items]  # fmt: skip
    for f, s in zip(filas, etiquetas_siglip(items)):
        f["siglip"] = s

    def resumen(sub: list) -> dict:
        sub = [f for f in sub if not np.isnan(f["v_rel"])]
        bl = np.array([f["v_rel"] for f in sub if f["marca"] == "E1"])
        ne = np.array([f["v_rel"] for f in sub if f["marca"] == "E2"])
        vb = np.array([f["v_torso"] for f in sub if f["marca"] == "E1"])
        vn = np.array([f["v_torso"] for f in sub if f["marca"] == "E2"])
        con_sig = [f for f in sub if f["siglip"] is not None]
        acierto_vrel = np.mean([(f["v_rel"] > 0) == (f["marca"] == "E1") for f in sub])
        acierto_sig = (
            round(float(np.mean([f["siglip"] == f["marca"] for f in con_sig])), 3)
            if con_sig
            else None
        )
        return {
            "n_blancos_negros": [len(bl), len(ne)],
            "auc_v_rel": round(auc(bl, ne), 3),
            "auc_v_torso_absoluto": round(auc(vb, vn), 3),
            "acierto_v_rel_umbral_0": round(float(acierto_vrel), 3),
            "acierto_siglip": acierto_sig,
            "mediana_v_rel_blancos_negros": [
                round(float(np.median(bl)), 1),
                round(float(np.median(ne)), 1),
            ],
        }

    res = {"total": resumen(filas),
           "delante_de_la_valla": resumen([f for f in filas if f["valla"]]),
           **{f"franja_{fr}": resumen([f for f in filas if f["franja"] == fr])
              for fr in ("cerca", "media", "lejos")}}  # fmt: skip
    t, v = res["total"], res["delante_de_la_valla"]
    lejos = res["franja_lejos"]
    res["criterio"] = {
        "1_auc": t["auc_v_rel"] >= 0.95 and v["auc_v_rel"] >= 0.90,
        "2_gana_a_siglip": (lejos["acierto_v_rel_umbral_0"] > (lejos["acierto_siglip"] or 0))
        and (v["acierto_v_rel_umbral_0"] > (v["acierto_siglip"] or 0)),
        "3_no_depende_de_franja": all(res[f"franja_{fr}"]["acierto_v_rel_umbral_0"] >= 0.85
                                      for fr in ("cerca", "media", "lejos")),  # fmt: skip
    }
    salida = a.pixeles.with_name("prueba_brillo_relativo.json")
    salida.write_text(json.dumps(res, indent=1, ensure_ascii=False))
    print(json.dumps(res, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
