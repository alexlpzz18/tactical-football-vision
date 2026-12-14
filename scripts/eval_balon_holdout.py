"""Holdout ciego del balón. Lo lanza el PROPIETARIO a mano; el bucle no lo evalúa ni lo lee.
PROTEGIDO. Los datos y los resultados viven fuera del repo (BALON_HOLDOUT), con permisos cerrados.

    chmod 700 ~/ai-harness/holdout_balon
    python scripts/eval_balon_holdout.py
    chmod 000 ~/ai-harness/holdout_balon
"""

import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

from banco_balon import REPO, evaluar, lamina, resumen, tabla

sys.path.insert(0, str(REPO))
CARPETA = Path(
    os.environ.get("BALON_HOLDOUT", "~/ai-harness/holdout_balon")
).expanduser()

if __name__ == "__main__":
    sha = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=REPO,
        capture_output=True,
        text=True,
    ).stdout.strip()
    e = evaluar(CARPETA)
    salida = CARPETA / f"resultado_{datetime.datetime.now():%Y%m%d_%H%M}_{sha}"
    salida.mkdir()
    print(tabla(e))
    lamina(e, CARPETA, salida / "peores.png")
    (salida / "resultado.json").write_text(
        json.dumps(dict(total=e["total"], filas=e["filas"]), indent=1)
    )
    print(f"\nHOLDOUT {e['total']['score']:.2f} | {resumen(e['total'])}")
