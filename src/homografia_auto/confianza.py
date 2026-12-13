"""¿Es buena la solución? Mide apoyo real en la imagen y lo pasa a una probabilidad [0, 1]."""

import numpy as np

from src.homografia_auto import ajuste, modelo

# Logística: término independiente, apoyo, raya explicada, marcas de escala, ventaja sobre la
# 2.ª solución
PESOS = np.array([-9.0, 6.0, 4.0, 3.0, 3.0])


def medir(sols: list[ajuste.Solucion], e: ajuste.Escena) -> dict:
    s = sols[0]
    marcas = {}
    for k, (_t, p, c, _n, hay) in ajuste.enganchar(s, e, 4).items():
        marcas[k] = (float(hay.mean()), len(p))
    n = sum(v[1] for v in marcas.values())
    apoyo = sum(a * m for a, m in marcas.values()) / max(n, 1)
    pols = list(modelo.marcas(s.regla, s.largo, s.ancho).values())
    explicada = 1 - ajuste.coste_inverso(s.q, pols, e, s.optica, 0.004 * e.w)
    escala = sum(
        a > 0.5
        for k, (a, m) in marcas.items()
        if m > 20 and k.split("_")[0] in ("circulo", "area", "arco")
    )
    otras = [o for o in sols[1:] if _distinta(s, o)]
    ventaja = min((otras[0].coste - s.coste) / 0.3, 1.0) if otras else 1.0
    return dict(
        apoyo=apoyo,
        explicada=explicada,
        escala=min(escala, 3) / 3,
        ventaja=ventaja,
        marcas=marcas,
    )


def _distinta(a, b) -> bool:
    return bool(np.abs(a.q[:2] - b.q[:2]).max() > 5 or abs(a.largo - b.largo) > 5)


def probabilidad(m: dict) -> float:
    x = PESOS @ [1.0, m["apoyo"], m["explicada"], m["escala"], m["ventaja"]]
    return float(1 / (1 + np.exp(-x)))
