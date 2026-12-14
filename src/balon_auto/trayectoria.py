"""Elige UNA trayectoria de balón entre los candidatos, o ninguna.

Programación dinámica sobre parejas de candidatos enlazados (posición + velocidad): se premia el
contraste y se penaliza acelerar, con un tope para admitir golpeos y botes. «Sin balón» también es
un estado, y abrir una trayectoria cuesta, así que un destello suelto no compensa.
"""

import numpy as np

from src.balon_auto.parametros import Parametros


def _enlaces(P: dict, t: int, p: Parametros) -> np.ndarray:
    """Filas (hueco, índice en t-hueco, índice en t, vx, vy)."""
    sal = [np.zeros((0, 5))]
    for g in range(1, p.hueco_max + 1):
        a = P.get(t - g)
        if a is None or not len(a) or not len(P[t]):
            continue
        d = (P[t][None, :, :2] - a[:, None, :2]) / g
        i, j = np.nonzero(np.hypot(d[..., 0], d[..., 1]) <= p.vmax)
        sal.append(np.column_stack([np.full(len(i), g), i, j, d[i, j]]))
    return np.vstack(sal)


def seguir(P: dict, castigo: dict, p: Parametros) -> list[list[tuple]]:
    """P: frame → N×4 (x, y, pico, aislamiento). castigo: frame → N. Tramos de (frame, x, y)."""
    T = sorted(P)
    if not T:
        return []
    valor = {
        t: np.clip(p.peso * np.log(c[:, 3] / p.aislamiento_neutro), -2, 2) - castigo[t]
        for t, c in P.items()
    }
    A, S, previo, por_nodo = {}, {}, {}, {}
    fin = {T[0] - 1: (0.0, None)}  # mejor solución CERRADA hasta cada frame
    for t in range(T[0], T[-1] + 1):
        fin[t] = fin[t - 1]
        if t not in P:
            continue
        A[t] = a = _enlaces(P, t, p)
        S[t], previo[t] = np.full(len(a), -np.inf), [None] * len(a)
        por_nodo[t] = [np.flatnonzero(a[:, 2] == j) for j in range(len(P[t]))]
        for e, (g, i, j) in enumerate(a[:, :3].astype(int)):
            t0, v = t - g, a[e, 3:]
            propio = valor[t][j] - p.hueco * (g - 1)
            propio -= p.lento * max(0.0, 1 - np.hypot(*v) / p.v_lento)
            base = fin.get(t0 - 1, (0.0, None))[0]
            mejor, de = base - p.inicio + valor[t0][i], (t0, None, i)
            K = por_nodo[t0][i]
            if len(K):
                dv2 = ((A[t0][K, 3:] - v) ** 2).sum(1)
                tot = S[t0][K] - np.minimum(p.aceleracion * dv2, p.golpe)
                k = tot.argmax()
                if tot[k] > mejor:
                    mejor, de = tot[k], (t0, K[k], i)
            S[t][e], previo[t][e] = mejor + propio, de
        if len(a) and S[t].max() > fin[t][0]:
            fin[t] = (S[t].max(), (t, int(S[t].argmax())))
    tramos, t = [], T[-1]
    while fin.get(t, (0, None))[1] is not None:
        t1, e = fin[t][1]
        tr = []
        while e is not None:
            tr.append((t1, *P[t1][int(A[t1][e, 2]), :2]))
            t1, e, i = previo[t1][e]
        tr.append((t1, *P[t1][i, :2]))
        tramos.append(tr[::-1])
        t = t1 - 1
    return tramos[::-1]


def cribar(tramos: list, p: Parametros) -> list:
    """Fuera los tramos cortos y lo que tiembla sin ir a ningún sitio."""
    sal = []
    for tr in tramos:
        x = np.array(tr)
        if len(x) < p.min_puntos:
            continue
        lejos = np.hypot(*(x[:, 1:] - x[0, 1:]).T).max()
        if lejos / (x[-1, 0] - x[0, 0]) >= p.v_neta:
            sal.append(tr)
    return sal


def rellenar(tramos: list) -> dict[int, tuple[float, float]]:
    """Frame → (x, y), con los huecos internos en línea recta."""
    sal = {}
    for tr in tramos:
        f, x, y = np.array(tr).T
        for t in range(int(f[0]), int(f[-1]) + 1):
            sal[t] = (float(np.interp(t, f, x)), float(np.interp(t, f, y)))
    return sal
