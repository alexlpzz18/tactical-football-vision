"""Eval del BUCLE para la homografía automática. PROTEGIDO.

    python scripts/eval_homografia.py            # todo
    # casos cuyo nombre contiene el texto (sin score oficial)
    python scripts/eval_homografia.py --solo F7

Última línea: {"score", "summary", "image"}. Un PNG por caso en outputs/homografia_auto/eval/.
"""

import argparse
import json
import time

from banco_homografia import REPO, cargar_reales, casos_de, evaluar, mosaico, tabla

SALIDA = REPO / "outputs/homografia_auto/eval"
PLAN = {
    "deformados": 4,
    "f11": 4,
    "f7": 4,
    "negativos": ["pradera", "pistas", "entorno"],
}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--solo", default="")
    a = ap.parse_args()
    t = time.time()
    casos = casos_de(
        cargar_reales(REPO / "data/homografia_eval"), PLAN, semilla=2026, dureza=1.0
    )
    score, p, filas = evaluar([c for c in casos if a.solo in c["nombre"]], SALIDA)
    print(tabla(filas))
    if not a.solo:
        peores = sorted(filas, key=lambda f: f.get("s_geo", f["s_conf"]))
        (SALIDA / "fallos.json").write_text(
            json.dumps(peores[:8], indent=1, ensure_ascii=False, default=float)
        )
        (SALIDA / "diagnostico.txt").write_text(tabla(filas))
    print(
        "\nPNG por caso (ÁBRELOS para ver qué falla: amarillo=rayas detectadas, "
        "rojo/verde=campo propuesto"
    )
    print(f"sin/con apoyo, gris=rejilla, cian=VERDAD): {SALIDA}/<caso>.png")
    mosaico(filas, SALIDA / "peores.png")
    buenas = sum(f["buena"] for f in filas)
    total = sum("med" in f for f in filas)
    res = f"{buenas}/{total} campos clavados | " + " ".join(
        f"{k} {v:.2f}" for k, v in p.items()
    )
    res += f" | {time.time() - t:.0f} s"  # el score va a una décima: por debajo es ruido numérico
    if a.solo:
        print("PARCIAL (no comparable con el score oficial):", res)
    else:
        print(
            json.dumps(
                {
                    "score": round(score, 1),
                    "summary": res,
                    "image": str(SALIDA / "peores.png"),
                }
            )
        )
