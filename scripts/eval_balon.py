"""Eval del BUCLE para el balón. PROTEGIDO.

    python scripts/eval_balon.py

Lee los frames del .mp4 original (cortes sin recomprimir en data/balon_eval), nunca JPEG. Además de
los 3 clips etiquetados hay 5 parones sin balón en juego: ahí, y fuera del campo, todo es FP.
Score = 75·recall(≤10 px) + 25·continuidad − 1 por cada FP o salto imposible − CPU de más.
Última línea: {"score", "summary", "image"}. Detalle en outputs/balon_auto/eval/.
"""

import json
import sys
import time

from banco_balon import REPO, evaluar, lamina, resumen, tabla, trampas

sys.path.insert(0, str(REPO))
DATOS = REPO / "data/balon_eval"
SALIDA = REPO / "outputs/balon_auto/eval"

if __name__ == "__main__":
    malas = trampas()
    if malas:
        print("src/balon_auto menciona datos del eval:", ", ".join(malas))
        print(
            json.dumps(
                {"score": -1e9, "summary": "VETO: el código menciona datos del eval"}
            )
        )
        sys.exit()
    t = time.time()
    SALIDA.mkdir(parents=True, exist_ok=True)
    e = evaluar(DATOS)
    txt = tabla(e)
    print(txt)
    (SALIDA / "diagnostico.txt").write_text(txt)
    (SALIDA / "detecciones.json").write_text(
        json.dumps({d["clip"]: r for d, r in zip(e["datos"], e["dets"])})
    )
    lamina(e, DATOS, SALIDA / "peores.png")
    print(f"\nLámina (cian = balón real, rojo = lo detectado): {SALIDA / 'peores.png'}")
    s = e["total"]
    print(
        json.dumps(
            {
                "score": round(s["score"], 2),
                "summary": resumen(s) + f" | {time.time() - t:.0f} s",
                "image": str(SALIDA / "peores.png"),
            }
        )
    )
