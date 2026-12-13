import argparse

from src.homografia_auto import calibrar

ap = argparse.ArgumentParser(description="Homografía automática de un campo")
ap.add_argument("entrada")
ap.add_argument("modalidad", choices=["F11", "F7"])
ap.add_argument("--png", default="outputs/homografia_auto/depuracion.png")
a = ap.parse_args()
r = calibrar(a.entrada, a.modalidad, a.png)
print(f"confianza {r.confianza:.2f}{'  → PEDIR 4 CLICS' if r.necesita_clics else ''}")
print(f"campo {r.largo} × {r.ancho} m · óptica {r.optica}\nH =\n{r.H}\nPNG: {a.png}")
