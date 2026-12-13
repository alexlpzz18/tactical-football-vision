"""Holdout de la homografía automática. Lo lanza el PROPIETARIO a mano; el bucle no lo evalúa ni
lo lee. PROTEGIDO.

Los datos, la semilla y la dureza viven fuera del repo (HOMOGRAFIA_HOLDOUT). Los PNG y
resultados, también.
"""

import datetime
import json
import os
import subprocess
from pathlib import Path

from banco_homografia import REPO, cargar_reales, casos_de, evaluar, mosaico, tabla

CARPETA = Path(
    os.environ.get("HOMOGRAFIA_HOLDOUT", "~/ai-harness/holdout_homografia")
).expanduser()

if __name__ == "__main__":
    c = json.loads((CARPETA / "plan.json").read_text())
    ahora = f"{datetime.datetime.now():%Y%m%d_%H%M}"
    sha = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=REPO,
        capture_output=True,
        text=True,
    ).stdout.strip()
    salida = CARPETA / f"resultado_{ahora}_{sha}"
    casos = casos_de(cargar_reales(CARPETA), c["plan"], c["semilla"], c["dureza"])
    score, p, filas = evaluar(casos, salida)
    print(tabla(filas))
    mosaico(filas, salida / "peores.png")
    (salida / "resultado.json").write_text(
        json.dumps(dict(score=score, partes=p, filas=filas), indent=1, default=float)
    )
    print(
        f"\nHOLDOUT {score:.2f} | "
        + " ".join(f"{k} {v:.2f}" for k, v in p.items())
        + f" | {salida}"
    )
