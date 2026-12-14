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


def confiable(
    tr: list,
    P: dict,
    en_caja: dict,
    fuera: dict,
    tam_balon: float,
    p: Parametros,
) -> bool:
    """Criba de confianza para pistas abiertas en segunda pasada con menor umbral."""
    if len(tr) < p.min_puntos:
        return False
    pts = np.asarray(tr, float)
    ts, xy = pts[:, 0].astype(int), pts[:, 1:3]
    dur = int(ts[-1] - ts[0])
    if dur <= 0 or len(tr) / (dur + 1) < p.p2_densidad_min:
        return False
    lejos = float(np.hypot(*(xy - xy[0]).T).max())
    if lejos < p.p2_recorrido_min or lejos / dur < p.p2_v_neta:
        return False
    dts = np.diff(ts)
    dxy = np.diff(xy, axis=0)
    pasos = np.hypot(dxy[:, 0], dxy[:, 1])
    if lejos / max(float(pasos.sum()), 1e-6) < p.p2_rectitud_min:
        return False
    v = dxy / dts[:, None]
    if len(v) > 1:
        dv = np.hypot(*np.diff(v, axis=0).T)
        if float(np.median(dv)) > p.p2_acel_max:
            return False
        vn = np.hypot(v[:, 0], v[:, 1])
        cos_t = (v[:-1, 0] * v[1:, 0] + v[:-1, 1] * v[1:, 1]) / (
            vn[:-1] * vn[1:] + 1e-9
        )
        if float(np.median(np.clip(cos_t, -1.0, 1.0))) < p.p2_cos_min:
            return False
    isos, p50s, tams, ars = [], [], [], []
    n_caja = n_fuera = 0
    for ti, x, y in zip(ts, xy[:, 0], xy[:, 1]):
        k = P[int(ti)]
        j = int(np.hypot(k[:, 0] - x, k[:, 1] - y).argmin())
        isos.append(k[j, 3])
        p50s.append(k[j, 4])
        tams.append(k[j, 5])
        ars.append(k[j, 6])
        n_caja += int(en_caja[int(ti)][j])
        n_fuera += int(fuera[int(ti)][j])
    if n_caja / len(tr) >= p.encima_min or n_fuera / len(tr) >= 0.5:
        return False
    if float(np.median(isos)) < p.p2_iso_min or float(np.median(p50s)) < p.p2_p50_min:
        return False
    tam_med = float(np.median(tams))
    tam_cv = float(np.std(tams) / max(float(np.mean(tams)), 1e-6))
    return (
        tam_med <= p.p2_tam_rel_max * tam_balon
        and tam_cv <= p.p2_tam_cv_max
        and float(np.median(ars)) <= p.p2_aspecto_max
    )


def _extender_extremo(
    tr: list, P: dict, p: Parametros, paso: int, ocupados: set[int]
) -> list[tuple]:
    """Extiende un extremo (`paso=-1` atrás o `+1` adelante) dentro del cono predictivo."""
    m = min(len(tr), 5)
    ventana = tr[:m] if paso < 0 else tr[-m:]
    dt = ventana[-1][0] - ventana[0][0]
    if dt <= 0:
        return []
    vx = (ventana[-1][1] - ventana[0][1]) / dt
    vy = (ventana[-1][2] - ventana[0][2]) / dt
    if np.hypot(vx, vy) < p.v_neta:
        return []
    t_cur, x_cur, y_cur = tr[0] if paso < 0 else tr[-1]
    t_cur = int(t_cur)
    # Una pista larga ya es de fiar: su cono admite candidatos menos aislados.
    umbral = (
        p.ext_aislamiento_largo if len(tr) >= p.ext_largo_min else p.ext_aislamiento
    )
    extra = []
    while True:
        hallado = False
        for g in range(1, p.ext_hueco_max + 1):
            t_sig = t_cur + paso * g
            if t_sig in ocupados:
                break
            c = P.get(t_sig)
            if c is None or not len(c):
                continue
            cand = c[c[:, 4] >= umbral]
            if not len(cand):
                continue
            px, py = x_cur + paso * g * vx, y_cur + paso * g * vy
            d = np.hypot(cand[:, 0] - px, cand[:, 1] - py)
            j = int(d.argmin())
            if d[j] > p.ext_radio * (1.0 + 0.5 * (g - 1)):
                continue
            qx, qy = float(cand[j, 0]), float(cand[j, 1])
            vsx, vsy = paso * (qx - x_cur) / g, paso * (qy - y_cur) / g
            if not (p.v_neta <= np.hypot(vsx, vsy) <= p.vmax):
                continue
            extra.append((t_sig, qx, qy))
            t0, t1 = min(t_cur, t_sig), max(t_cur, t_sig)
            ocupados.update(range(t0, t1 + 1))
            vx = 0.6 * vx + 0.4 * vsx
            vy = 0.6 * vy + 0.4 * vsy
            t_cur, x_cur, y_cur = t_sig, qx, qy
            hallado = True
            break
        if not hallado:
            break
    return extra


def extender(tramos: list, P: dict, p: Parametros) -> list:
    """Segunda pasada: rescata candidatos poco contrastados en el cono de tramos confirmados."""
    ocupados: set[int] = set()
    for tr in tramos:
        ocupados.update(range(int(tr[0][0]), int(tr[-1][0]) + 1))
    sal = []
    for tr in tramos:
        atras = _extender_extremo(tr, P, p, -1, ocupados)
        adelante = _extender_extremo(tr, P, p, 1, ocupados)
        sal.append(atras[::-1] + tr + adelante)
    return sal


def rellenar(tramos: list) -> dict[int, tuple[float, float]]:
    """Frame → (x, y), con los huecos internos en línea recta."""
    sal = {}
    for tr in tramos:
        f, x, y = np.array(tr).T
        for t in range(int(f[0]), int(f[-1]) + 1):
            sal[t] = (float(np.interp(t, f, x)), float(np.interp(t, f, y)))
    return sal


def empalmar(tramos: list, P: dict, p: Parametros) -> list:
    """Une dos tramos seguidos si el hueco entre ellos tiene evidencia a lo largo de la recta.

    El balón se pierde junto a un jugador o en un golpeo y reaparece más adelante. Si el hueco
    es corto, la velocidad para cruzarlo es física y en la mayoría de sus frames hay un candidato
    (aunque débil) cerca de la recta que une los dos extremos, el balón siguió por ahí: se añaden
    esos candidatos y los dos tramos pasan a ser uno. Sin evidencia, no se inventa nada.
    """
    if not tramos:
        return []
    sal = [list(tramos[0])]
    for tr in tramos[1:]:
        t0, x0, y0 = sal[-1][-1]
        t1, x1, y1 = tr[0]
        g = int(t1 - t0)
        puntos = []
        if 1 < g <= p.emp_hueco_max and np.hypot(x1 - x0, y1 - y0) / g <= p.vmax:
            for t in range(int(t0) + 1, int(t1)):
                c = P.get(t)
                if c is None or not len(c):
                    continue
                c = c[c[:, 4] >= p.emp_p50_min]
                f = (t - t0) / g
                px, py = x0 + f * (x1 - x0), y0 + f * (y1 - y0)
                d = np.hypot(c[:, 0] - px, c[:, 1] - py)
                lejos = min(t - t0, t1 - t)
                if len(d) and d.min() <= p.emp_radio + p.emp_crece * lejos:
                    j = int(d.argmin())
                    puntos.append((t, float(c[j, 0]), float(c[j, 1])))
        if g > 1 and len(puntos) >= p.emp_evidencia * (g - 1):
            sal[-1] = sal[-1] + puntos + list(tr)
        else:
            sal.append(list(tr))
    return sal
