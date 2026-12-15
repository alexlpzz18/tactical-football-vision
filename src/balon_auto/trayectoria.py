"""Elige UNA trayectoria de balón entre los candidatos, o ninguna.

Programación dinámica sobre parejas de candidatos enlazados (posición + velocidad): se premia el
contraste y se penaliza acelerar, con un tope para admitir golpeos y botes. «Sin balón» también es
un estado, y abrir una trayectoria cuesta, así que un destello suelto no compensa.
"""

from dataclasses import replace

import numpy as np

from src.balon_auto.parametros import FPS_REF, Parametros


def _esc(c: np.ndarray) -> np.ndarray:
    """Factores de escala local (f_vel, f_acel, f_sup) o 1 si no hay calibración."""
    if c.shape[1] >= 10:
        return c[:, 7:10]
    return np.ones((len(c), 3), float)


def _esc_punto(P: dict, t: int, x: float, y: float) -> tuple[float, float, float]:
    """Factores de escala del candidato más cercano a (t, x, y)."""
    c = P.get(int(t))
    if c is None or not len(c) or c.shape[1] < 10:
        return 1.0, 1.0, 1.0
    j = int(np.hypot(c[:, 0] - x, c[:, 1] - y).argmin())
    return float(c[j, 7]), float(c[j, 8]), float(c[j, 9])


def _enlaces(P: dict, t: int, p: Parametros) -> np.ndarray:
    """Filas (hueco, índice en t-hueco, índice en t, vx, vy)."""
    sal = [np.zeros((0, 5))]
    if not len(P[t]):
        return sal[0]
    f_t = _esc(P[t])[:, 2]
    for g in range(1, p.hueco_max + 1):
        a = P.get(t - g)
        if a is None or not len(a):
            continue
        d = (P[t][None, :, :2] - a[:, None, :2]) / g
        vmax_par = p.vmax * np.maximum(_esc(a)[:, 2:3], f_t[None, :])
        i, j = np.nonzero(np.hypot(d[..., 0], d[..., 1]) <= vmax_par)
        sal.append(np.column_stack([np.full(len(i), g), i, j, d[i, j]]))
    return np.vstack(sal)


def _coste_puerta(
    q_fin, t_fin: int, q_ini, t_ini: int, p: Parametros, fps: float
) -> float:
    """Coste de abrir una pista en `q_ini` cuando la anterior acabó en `q_fin` (filas de P).

    Radio alcanzable R = vmax·Δt + margen, en metros del suelo. Fuera de R cuesta en proporción,
    hasta `puerta_coste` a 2R. Sin calibración, en el aire o tras un parón largo no cuesta nada.
    """
    dt = (t_ini - t_fin) / fps
    if len(q_fin) < 14 or len(q_ini) < 14 or dt <= 0 or dt > p.puerta_dt_max_s:
        return 0.0
    if q_fin[12] or q_ini[12]:
        return 0.0
    d = float(np.hypot(q_ini[10] - q_fin[10], q_ini[11] - q_fin[11]))
    if not np.isfinite(d):
        return 0.0
    r = p.puerta_vmax_ms * dt + p.puerta_margen_m
    return p.puerta_coste * min(1.0, max(0.0, (d - r) / r))


def _alcanzable(
    t0, q0, m0, f0, t1, q1, m1, f1, p: Parametros, fps: float, px_por_m
) -> bool:
    """¿Pudo el balón ir de (t0, q0) a (t1, q1)? q en px del rastreador, m en metros del suelo,
    f = en el aire o fuera del césped. En el suelo se mide en metros; si un extremo va por el
    aire (sus metros del suelo no valen) se mide en la imagen, con la escala local mayor de los
    dos extremos y holgura `puerta_aereo` para no cortar balones bombeados."""
    dt = (t1 - t0) / fps
    if dt <= 0 or dt > p.puerta_dt_max_s:
        return True
    r = p.puerta_vmax_ms * dt + p.puerta_margen_m
    if not (f0 or f1) and np.isfinite(m0).all() and np.isfinite(m1).all():
        return float(np.hypot(*(m1 - m0))) <= r
    esc = float(np.nanmax(px_por_m(np.array([q0, q1], float))))
    if not np.isfinite(esc) or esc <= 0:
        return True
    return float(np.hypot(*(q1 - q0))) <= p.puerta_aereo * r * esc


def puerta_fisica(
    tramos: list, p: Parametros, fps: float, a_metros, es_fuera, px_por_m
) -> list:
    """Chequeo final: dos tramos seguidos entre los que el balón no pudo viajar (más de
    `puerta_vmax_ms` en el suelo, o en la imagen si va por el aire) no pueden ser los dos el
    balón. Pierde el más corto: el nuevo pierde su arranque hasta el primer punto alcanzable, o
    el anterior su final; si el perdedor no era una cadena confirmada, se borra entero.
    """
    sal = []
    for tr in sorted(tramos, key=lambda tr: tr[0][0]):
        tr = list(tr)
        if sal:
            pr = sal[-1]
            a, b = np.asarray(pr, float), np.asarray(tr, float)
            ma, fa = a_metros(a[:, 1:3]), es_fuera(a[:, 1:3])
            mb, fb = a_metros(b[:, 1:3]), es_fuera(b[:, 1:3])

            def ok(i, j):
                return _alcanzable(
                    a[i, 0],
                    a[i, 1:3],
                    ma[i],
                    fa[i],
                    b[j, 0],
                    b[j, 1:3],
                    mb[j],
                    fb[j],
                    p,
                    fps,
                    px_por_m,
                )

            if not ok(-1, 0):
                if len(pr) >= len(tr):
                    k = 0
                    while k < len(tr) and not ok(-1, k):
                        k += 1
                    if len(tr) < p.cadena_confirmada or len(tr) - k < p.min_puntos:
                        continue
                    tr = tr[k:]
                else:
                    k = len(pr) - 1
                    while k >= 0 and not ok(k, 0):
                        k -= 1
                    if len(pr) < p.cadena_confirmada or k + 1 < p.min_puntos:
                        sal.pop()
                    else:
                        sal[-1] = pr[: k + 1]
        sal.append(tr)
    return sal


def _fila(P: dict, t: int, x: float, y: float, radio: float = 1.5):
    """Fila de P en (t, x, y), o None si ahí no hay un candidato."""
    c = P.get(int(t))
    if c is None or not len(c):
        return None
    d = np.hypot(c[:, 0] - x, c[:, 1] - y)
    j = int(d.argmin())
    return c[j] if d[j] <= radio else None


def nace_tras_confirmada(
    tr: list, previos: list, P: dict, p: Parametros, fps: float
) -> bool:
    """¿El tramo nace dentro del radio alcanzable desde el final de una pista confirmada?"""
    q0 = _fila(P, tr[0][0], tr[0][1], tr[0][2])
    if q0 is None or len(q0) < 14 or q0[12]:
        return False
    for pr in previos:
        if len(pr) < p.cadena_confirmada:
            continue
        dt = (tr[0][0] - pr[-1][0]) / fps
        if not 0 < dt <= p.puerta_dt_max_s:
            continue
        qf = _fila(P, pr[-1][0], pr[-1][1], pr[-1][2])
        if qf is None or len(qf) < 14 or qf[12]:
            continue
        d = float(np.hypot(q0[10] - qf[10], q0[11] - qf[11]))
        if np.isfinite(d) and d <= p.puerta_vmax_ms * dt + p.puerta_margen_m:
            return True
    return False


def seguir(
    P: dict,
    castigo: dict,
    p: Parametros,
    fps: float = FPS_REF,
) -> list[list[tuple]]:
    """P: frame → N×4+ (x, y, pico, aislamiento...). castigo: frame → N. Tramos (t, x, y)."""
    T = sorted(P)
    if not T:
        return []
    valor = {
        t: np.clip(p.peso * np.log(c[:, 3] / p.aislamiento_neutro), -2, 2) - castigo[t]
        for t, c in P.items()
    }
    E = {t: _esc(c) for t, c in P.items()}
    A, S, previo, por_nodo, L = {}, {}, {}, {}, {}
    fin = {T[0] - 1: (0.0, None)}  # mejor solución CERRADA hasta cada frame
    for t in range(T[0], T[-1] + 1):
        fin[t] = fin[t - 1]
        if t not in P:
            continue
        A[t] = a = _enlaces(P, t, p)
        S[t], previo[t] = np.full(len(a), -np.inf), [None] * len(a)
        L[t] = np.zeros(len(a), int)  # nodos de la cadena que acaba en cada enlace
        por_nodo[t] = [np.flatnonzero(a[:, 2] == j) for j in range(len(P[t]))]
        for e, (g, i, j) in enumerate(a[:, :3].astype(int)):
            t0, v = t - g, a[e, 3:]
            f_vel = 0.5 * (float(E[t0][i, 0]) + float(E[t][j, 0]))
            f_acel = float(E[t0][i, 1])
            propio = valor[t][j] - p.hueco * (g - 1)
            propio -= p.lento * max(0.0, 1 - np.hypot(*v) / (p.v_lento * f_vel))
            base, ult = fin.get(t0 - 1, (0.0, None))
            abrir = base - p.inicio + valor[t0][i]
            # La puerta solo mira el final de una cadena confirmada: una pista corta que la
            # criba va a tirar no es una posición fiable del balón.
            if ult is not None and L[ult[0]][ult[1]] >= p.cadena_confirmada:
                t_u = ult[0]
                q_u = P[t_u][int(A[t_u][ult[1], 2])]
                abrir -= _coste_puerta(q_u, t_u, P[t0][i], t0, p, fps)
            mejor, de, largo = abrir, (t0, None, i), 2
            K = por_nodo[t0][i]
            if len(K):
                dv2 = ((A[t0][K, 3:] - v) ** 2).sum(1) / (f_acel * f_acel)
                tot = S[t0][K] - np.minimum(p.aceleracion * dv2, p.golpe)
                k = tot.argmax()
                if tot[k] > mejor:
                    mejor, de, largo = tot[k], (t0, K[k], i), int(L[t0][K[k]]) + 1
            S[t][e], previo[t][e], L[t][e] = mejor + propio, de, largo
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


def cribar(tramos: list, p: Parametros, P: dict | None = None) -> list:
    """Fuera los tramos cortos y lo que tiembla sin ir a ningún sitio."""
    sal = []
    for tr in tramos:
        x = np.array(tr)
        if len(x) < p.min_puntos:
            continue
        f_vel = (
            float(np.median([_esc_punto(P, int(t), tx, ty)[0] for t, tx, ty in tr]))
            if P is not None
            else 1.0
        )
        lejos = np.hypot(*(x[:, 1:] - x[0, 1:]).T).max()
        if lejos / (x[-1, 0] - x[0, 0]) >= p.v_neta * f_vel:
            sal.append(tr)
    return sal


def confiable(
    tr: list,
    P: dict,
    en_caja: dict,
    fuera: dict,
    tam_balon: float,
    p: Parametros,
    corredor: bool = False,
    continua: bool = False,
) -> bool:
    """Criba de confianza para pistas abiertas en segunda pasada o en corredor."""
    min_pts = p.cor_min_puntos if corredor else p.p2_corto_min_puntos
    if len(tr) < min_pts:
        return False
    pts = np.asarray(tr, float)
    ts, xy = pts[:, 0].astype(int), pts[:, 1:3]
    dur = int(ts[-1] - ts[0])
    if dur <= 0 or len(tr) / (dur + 1) < p.p2_densidad_min:
        return False
    esc = np.array(
        [_esc_punto(P, int(ti), x, y) for ti, x, y in zip(ts, xy[:, 0], xy[:, 1])]
    )
    f_v = float(np.median(esc[:, 0]))
    lejos = float(np.hypot(*(xy - xy[0]).T).max())
    if lejos < p.p2_recorrido_min * f_v or lejos / dur < p.p2_v_neta * f_v:
        return False
    dts = np.diff(ts)
    dxy = np.diff(xy, axis=0)
    pasos = np.hypot(dxy[:, 0], dxy[:, 1])
    if lejos / max(float(pasos.sum()), 1e-6) < p.p2_rectitud_min:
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
    iso_med, p50_med = float(np.median(isos)), float(np.median(p50s))
    iso_min = p.cor_iso_min if corredor else p.p2_iso_min
    p50_min = p.cor_p50_min if corredor else p.p2_p50_min
    if iso_med < iso_min or p50_med < p50_min:
        return False
    if (
        not corredor
        and not continua
        and len(tr) < p.p2_min_puntos
        and (
            lejos < p.p2_corto_recorrido * f_v
            or lejos / dur < p.p2_corto_v_neta * f_v
            or iso_med < p.p2_corto_iso
            or p50_med < p.p2_corto_p50
        )
    ):
        return False
    v = dxy / dts[:, None]
    if len(v) > 1:
        dv = np.hypot(*np.diff(v, axis=0).T)
        if float(np.median(dv)) > p.p2_acel_max:
            return False
        lento_cuerda = corredor or (
            len(tr) >= p.p2_lento_min_puntos and p50_med >= p.p2_lento_p50_min
        )
        if lento_cuerda and float(np.median(pasos)) < 1.0 and len(xy) >= 5:
            vc = xy[3:] - xy[:-3]
            vnc = np.hypot(vc[:, 0], vc[:, 1])
            cos_t = (vc[:-1, 0] * vc[1:, 0] + vc[:-1, 1] * vc[1:, 1]) / (
                vnc[:-1] * vnc[1:] + 1e-9
            )
        else:
            vn = np.hypot(v[:, 0], v[:, 1])
            cos_t = (v[:-1, 0] * v[1:, 0] + v[:-1, 1] * v[1:, 1]) / (
                vn[:-1] * vn[1:] + 1e-9
            )
        if float(np.median(np.clip(cos_t, -1.0, 1.0))) < p.p2_cos_min:
            return False
    tam_med = float(np.median(tams))
    tam_cv = float(np.std(tams) / max(float(np.mean(tams)), 1e-6))
    return (
        p.tam_rel_min * tam_balon <= tam_med <= p.p2_tam_rel_max * tam_balon
        and (corredor or tam_cv <= p.p2_tam_cv_max)
        and float(np.median(ars)) <= p.p2_aspecto_max
    )


def _vel_extremo(tr: list, paso: int) -> tuple[float, float] | None:
    """Velocidad media en los extremos de un tramo (`paso=-1` inicio o `+1` fin)."""
    m = min(len(tr), 5)
    ventana = tr[:m] if paso < 0 else tr[-m:]
    dt = ventana[-1][0] - ventana[0][0]
    if dt <= 0:
        return None
    return (ventana[-1][1] - ventana[0][1]) / dt, (ventana[-1][2] - ventana[0][2]) / dt


def _buscar_nucleo_ext(
    t_sig: int,
    x_cur: float,
    y_cur: float,
    vx: float,
    vy: float,
    paso: int,
    umbral: float,
    larga: bool,
    f_v: float,
    f_a: float,
    f_s: float,
    P_junto: dict | None,
    sobre_j: dict | None,
    p: Parametros,
    g: int = 1,
) -> tuple[float, float, float, float] | None:
    """Busca un núcleo compacto junto a un jugador consistente en dirección."""
    if P_junto is None:
        return None
    cj = P_junto.get(t_sig)
    if cj is None or not len(cj):
        return None
    px, py = x_cur + paso * g * vx, y_cur + paso * g * vy
    d = np.hypot(cj[:, 0] - px, cj[:, 1] - py)
    vn = float(np.hypot(vx, vy))
    p50_min = p.ext_salto_aislamiento if g > 1 else umbral
    ok = (cj[:, 4] >= p50_min) & (d <= p.ext_radio * f_a)
    sb = sobre_j.get(t_sig) if sobre_j is not None else None
    if sb is not None:
        if g > 1:
            ok &= ~sb
        else:
            ok_sb = (
                larga
                & (d <= p.ext_sobre_radio * f_a)
                & (cj[:, 4] >= p.ext_sobre_aislamiento)
            )
            ok &= (~sb) | ok_sb
    if not ok.any():
        return None
    cos_min = p.ext_salto_cos if g > 1 else p.ext_junto_cos
    for idx in np.flatnonzero(ok)[np.argsort(d[ok])]:
        qx, qy = float(cj[idx, 0]), float(cj[idx, 1])
        vsx, vsy = paso * (qx - x_cur) / g, paso * (qy - y_cur) / g
        sp = float(np.hypot(vsx, vsy))
        if not (p.v_neta * f_v <= sp <= p.vmax * f_s):
            continue
        cos_v = (vsx * vx + vsy * vy) / (sp * vn + 1e-9)
        if g == 1 and sb is not None and bool(sb[idx]):
            if cos_v < p.ext_sobre_cos or not (0.5 * vn <= sp <= 1.5 * vn):
                continue
        elif cos_v < cos_min or (g > 1 and not (0.5 * vn <= sp <= 1.5 * vn)):
            continue
        return qx, qy, vsx, vsy
    return None


def _extender_extremo(
    tr: list,
    P: dict,
    p: Parametros,
    paso: int,
    ocupados: set[int],
    P_junto: dict | None = None,
    sobre_j: dict | None = None,
) -> list[tuple]:
    """Extiende un extremo (`paso=-1` atrás o `+1` adelante) dentro del cono predictivo."""
    vel = _vel_extremo(tr, paso)
    if vel is None:
        return []
    vx, vy = vel
    t_cur, x_cur, y_cur = tr[0] if paso < 0 else tr[-1]
    t_cur = int(t_cur)
    f_v, f_a, f_s = _esc_punto(P, t_cur, x_cur, y_cur)
    if np.hypot(vx, vy) < p.v_neta * f_v:
        return []
    # Una pista larga ya es de fiar: su cono admite candidatos menos aislados y saltos breves.
    larga = len(tr) >= p.ext_largo_min
    umbral = p.ext_aislamiento_largo if larga else p.ext_aislamiento
    hueco_max = p.ext_hueco_largo if larga else p.ext_hueco_max
    extra = []
    while True:
        hallado = False
        for g in range(1, hueco_max + 1):
            t_sig = t_cur + paso * g
            if t_sig in ocupados:
                break
            c = P.get(t_sig)
            elegido = None
            vn = float(np.hypot(vx, vy))
            if c is not None and len(c):
                umbral_g = p.ext_salto_aislamiento if g > 1 else umbral
                cand = c[c[:, 4] >= umbral_g]
                if len(cand):
                    px, py = x_cur + paso * g * vx, y_cur + paso * g * vy
                    d = np.hypot(cand[:, 0] - px, cand[:, 1] - py)
                    j = int(d.argmin())
                    radio_g = (
                        p.ext_radio * f_a * (1.0 if g > 1 else 1.0 + 0.5 * (g - 1))
                    )
                    if d[j] <= radio_g:
                        qx, qy = float(cand[j, 0]), float(cand[j, 1])
                        vsx, vsy = paso * (qx - x_cur) / g, paso * (qy - y_cur) / g
                        sp = float(np.hypot(vsx, vsy))
                        if p.v_neta * f_v <= sp <= p.vmax * f_s:
                            cos_v = (vsx * vx + vsy * vy) / (sp * vn + 1e-9)
                            if g == 1 or (
                                cos_v >= p.ext_salto_cos and 0.5 * vn <= sp <= 1.5 * vn
                            ):
                                elegido = (qx, qy, vsx, vsy)
            if elegido is None:
                elegido = _buscar_nucleo_ext(
                    t_sig,
                    x_cur,
                    y_cur,
                    vx,
                    vy,
                    paso,
                    umbral,
                    larga,
                    f_v,
                    f_a,
                    f_s,
                    P_junto,
                    sobre_j,
                    p,
                    g,
                )
            if elegido is None:
                continue
            qx, qy, vsx, vsy = elegido
            extra.append((t_sig, qx, qy))
            t0, t1 = min(t_cur, t_sig), max(t_cur, t_sig)
            ocupados.update(range(t0, t1 + 1))
            vx = 0.6 * vx + 0.4 * vsx
            vy = 0.6 * vy + 0.4 * vsy
            t_cur, x_cur, y_cur = t_sig, qx, qy
            f_v, f_a, f_s = _esc_punto(P, t_cur, x_cur, y_cur)
            hallado = True
            break
        if not hallado:
            break
    return extra


def extender(
    tramos: list,
    P: dict,
    p: Parametros,
    P_junto: dict | None = None,
    sobre_j: dict | None = None,
) -> list:
    """Segunda pasada: rescata candidatos poco contrastados en el cono de tramos confirmados."""
    ocupados: set[int] = set()
    for tr in tramos:
        ocupados.update(range(int(tr[0][0]), int(tr[-1][0]) + 1))
    sal = []
    for tr in tramos:
        atras = _extender_extremo(tr, P, p, -1, ocupados, P_junto, sobre_j)
        adelante = _extender_extremo(tr, P, p, 1, ocupados, P_junto, sobre_j)
        sal.append(atras[::-1] + tr + adelante)
    return sal


def sostener(tramos: list, n_frames: int, p: Parametros) -> list:
    """Alarga cada pista larga `sost_frames` por cada lado con su posición extrema.

    La diferencia con los frames vecinos no ve el balón el frame en que se para, se tapa o
    reaparece; una pista larga ya es de fiar y el balón no se va lejos en un frame.
    """
    ocupados = {int(t) for tr in tramos for t, _, _ in tr}
    sal = []
    for tr in tramos:
        tr = list(tr)
        if len(tr) >= p.sost_min_puntos:
            v0 = np.hypot(tr[1][1] - tr[0][1], tr[1][2] - tr[0][2]) / max(
                tr[1][0] - tr[0][0], 1
            )
            if v0 <= p.sost_v_max:
                for _ in range(p.sost_frames):
                    t = int(tr[0][0]) - 1
                    if t < 0 or t in ocupados:
                        break
                    tr.insert(0, (t, tr[0][1], tr[0][2]))
                    ocupados.add(t)
            v1 = np.hypot(tr[-1][1] - tr[-2][1], tr[-1][2] - tr[-2][2]) / max(
                tr[-1][0] - tr[-2][0], 1
            )
            if v1 <= p.sost_v_max:
                for _ in range(p.sost_frames):
                    t = int(tr[-1][0]) + 1
                    if t >= n_frames or t in ocupados:
                        break
                    tr.append((t, tr[-1][1], tr[-1][2]))
                    ocupados.add(t)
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


def _extender_en_hueco(
    tr_src: list,
    tr_dst: list,
    P: dict,
    p: Parametros,
    paso: int,
    tam_balon: float,
    sobre: dict | None = None,
) -> list[tuple]:
    """Extiende un extremo de `tr_src` hacia `tr_dst` dentro del hueco que los separa."""
    t_cur, x_cur, y_cur = tr_src[-1] if paso > 0 else tr_src[0]
    t_dst, x_dst, y_dst = tr_dst[0] if paso > 0 else tr_dst[-1]
    t_cur, t_dst = int(t_cur), int(t_dst)
    f_v, f_a, f_s = _esc_punto(P, t_cur, x_cur, y_cur)
    _, _, f_s_dst = _esc_punto(P, t_dst, x_dst, y_dst)
    g_tot = abs(t_dst - t_cur)
    if (
        g_tot <= 1
        or g_tot > p.emp_parcial_hueco_max
        or np.hypot(x_dst - x_cur, y_dst - y_cur) / g_tot > p.vmax * max(f_s, f_s_dst)
    ):
        return []
    vel = _vel_extremo(tr_src, paso)
    if vel is None:
        return []
    vx, vy = vel
    t0_orig, x0_orig, y0_orig = t_cur, x_cur, y_cur
    salto_max = p.emp_salto_max if g_tot <= p.emp_hueco_max else 1
    extra = []
    while True:
        rem = abs(t_dst - t_cur)
        if rem <= 1:
            break
        v_rem_x = (x_dst - x_cur) / (t_dst - t_cur)
        v_rem_y = (y_dst - y_cur) / (t_dst - t_cur)
        hallado = False
        for dt in range(1, min(salto_max, rem - 1) + 1):
            t_sig = t_cur + paso * dt
            c = P.get(t_sig)
            if c is None or not len(c):
                continue
            p50_min = p.emp_p50_min if dt == 1 else p.emp_salto_p50
            mask = c[:, 4] >= p50_min
            if dt == 1 and sobre is not None and t_sig in sobre:
                mask &= (~sobre[t_sig]) | (c[:, 4] >= p.emp_sobre_p50)
            if dt > 1:
                mask &= c[:, 5] <= p.emp_tam_rel * tam_balon
            cand = c[mask]
            if not len(cand):
                continue
            f = abs(t_sig - t0_orig) / g_tot
            lox = x0_orig + f * (x_dst - x0_orig)
            loy = y0_orig + f * (y_dst - y0_orig)
            dl = np.hypot(cand[:, 0] - lox, cand[:, 1] - loy)
            radio_lin = (p.emp_radio + p.emp_crece * abs(t_sig - t0_orig)) * f_a
            if dt == 1:
                pvx, pvy = x_cur + paso * vx, y_cur + paso * vy
                pcx, pcy = x_cur + paso * v_rem_x, y_cur + paso * v_rem_y
                dv = np.hypot(cand[:, 0] - pvx, cand[:, 1] - pvy)
                dc = np.hypot(cand[:, 0] - pcx, cand[:, 1] - pcy)
                dmin = np.minimum(dv, dc)
                j = int(dmin.argmin())
                if (
                    dmin[j] > p.emp_paso_radio * f_a
                    or dv[j] > p.emp_paso_vel_max * f_a
                    or dl[j] > radio_lin
                ):
                    continue
                qx, qy = float(cand[j, 0]), float(cand[j, 1])
                vsx, vsy = paso * (qx - x_cur), paso * (qy - y_cur)
                if np.hypot(vsx, vsy) > p.vmax * f_s:
                    continue
            else:
                vsx_all = paso * (cand[:, 0] - x_cur) / dt
                vsy_all = paso * (cand[:, 1] - y_cur) / dt
                sp_all = np.hypot(vsx_all, vsy_all)
                err_v = np.hypot(vsx_all - vx, vsy_all - vy)
                err_c = np.hypot(vsx_all - v_rem_x, vsy_all - v_rem_y)
                dot_v = vsx_all * vx + vsy_all * vy
                dot_c = vsx_all * v_rem_x + vsy_all * v_rem_y
                ok = (
                    (sp_all >= p.v_neta * f_v)
                    & (sp_all <= p.vmax * f_s)
                    & (err_v <= p.emp_salto_dv * f_a)
                    & (err_c <= p.emp_salto_dv * f_a)
                    & (dot_v > 0)
                    & (dot_c > 0)
                    & (dl <= radio_lin)
                )
                if not ok.any():
                    continue
                idxs = np.flatnonzero(ok)
                j = int(idxs[np.argmin(err_v[idxs] + err_c[idxs])])
                qx, qy = float(cand[j, 0]), float(cand[j, 1])
                vsx, vsy = float(vsx_all[j]), float(vsy_all[j])
            extra.append((t_sig, qx, qy))
            vx = 0.6 * vx + 0.4 * vsx
            vy = 0.6 * vy + 0.4 * vsy
            t_cur, x_cur, y_cur = t_sig, qx, qy
            f_v, f_a, f_s = _esc_punto(P, t_cur, x_cur, y_cur)
            hallado = True
            break
        if not hallado:
            break
    return extra if paso > 0 else extra[::-1]


def _reposo_en_hueco(
    tr_src: list,
    tr_dst: list,
    P: dict,
    p: Parametros,
    paso: int,
    tam_balon: float,
    P_junto: dict | None = None,
) -> list[tuple]:
    """Sostiene un extremo PARADO dentro del hueco mientras haya un candidato pegado a él.

    Un balón quieto apenas deja señal en la diferencia de frames: sus candidatos son débiles
    (poco aislados), pero caen siempre en el mismo sitio. Solo se aceptan esos, a ≤ `rep_radio`
    del reposo, con saltos de ≤ `rep_salto_max` frames; sin candidato, no se inventa nada.
    """
    vel = _vel_extremo(tr_src, paso)
    t_cur, x_rep, y_rep = tr_src[-1] if paso > 0 else tr_src[0]
    t_dst = int(tr_dst[0][0] if paso > 0 else tr_dst[-1][0])
    t_cur = int(t_cur)
    _, f_a, _ = _esc_punto(P, t_cur, x_rep, y_rep)
    if vel is None or len(tr_src) < 5 or np.hypot(*vel) > p.rep_v_max * f_a:
        return []
    x_cur, y_cur = x_rep, y_rep
    extra = []
    while True:
        hallado = False
        for dt in range(1, p.rep_salto_max + 1):
            t_sig = t_cur + paso * dt
            if abs(t_dst - t_sig) <= 1:
                break
            c = P.get(t_sig)
            if c is not None and len(c):
                c = c[c[:, 5] <= p.emp_tam_rel * tam_balon]
                d = np.hypot(c[:, 0] - x_rep, c[:, 1] - y_rep)
                if len(d) and d.min() <= p.rep_radio * f_a:
                    j = int(d.argmin())
                    x_cur, y_cur = float(c[j, 0]), float(c[j, 1])
                    extra.append((t_sig, x_cur, y_cur))
                    t_cur, hallado = t_sig, True
                    break
            if dt == 1 and P_junto is not None:
                cj = P_junto.get(t_sig)
                if cj is not None and len(cj):
                    cj = cj[cj[:, 5] <= p.emp_tam_rel * tam_balon]
                    if len(cj):
                        d_cur = np.hypot(cj[:, 0] - x_cur, cj[:, 1] - y_cur)
                        d_rep = np.hypot(cj[:, 0] - x_rep, cj[:, 1] - y_rep)
                        ok = (d_cur <= min(p.rep_radio, p.rep_nucleo_radio) * f_a) & (
                            d_rep <= p.rep_radio * f_a
                        )
                        if ok.any():
                            idxs = np.flatnonzero(ok)
                            j = int(idxs[np.argmin(d_cur[idxs])])
                            x_cur, y_cur = float(cj[j, 0]), float(cj[j, 1])
                            extra.append((t_sig, x_cur, y_cur))
                            t_cur, hallado = t_sig, True
                            break
        if not hallado:
            break
    return extra if paso > 0 else extra[::-1]


def empalmar(
    tramos: list,
    P: dict,
    p: Parametros,
    tam_balon: float | None = None,
    sobre: dict | None = None,
    P_junto: dict | None = None,
) -> list:
    """Une dos tramos seguidos si el hueco entre ellos tiene evidencia a lo largo de la recta.

    Si el hueco completo no alcanza la evidencia mínima (por una oclusión parcial), extiende
    ambos extremos hacia el tramo opuesto solo por donde hay candidatos consistentes.
    """
    if not tramos:
        return []
    tam = p.p2_tam_ref if tam_balon is None else tam_balon
    sal = [list(tramos[0])]
    for tr in tramos[1:]:
        tr_b = list(tr)
        t0, x0, y0 = sal[-1][-1]
        t1, x1, y1 = tr_b[0]
        _, f_a0, f_s0 = _esc_punto(P, int(t0), x0, y0)
        _, f_a1, f_s1 = _esc_punto(P, int(t1), x1, y1)
        f_a, f_s = 0.5 * (f_a0 + f_a1), max(f_s0, f_s1)
        g = int(t1 - t0)
        puntos = []
        if 1 < g <= p.emp_hueco_max and np.hypot(x1 - x0, y1 - y0) / g <= p.vmax * f_s:
            for t in range(int(t0) + 1, int(t1)):
                c = P.get(t)
                if c is None or not len(c):
                    continue
                c = c[c[:, 4] >= p.emp_p50_min]
                f = (t - t0) / g
                px, py = x0 + f * (x1 - x0), y0 + f * (y1 - y0)
                d = np.hypot(c[:, 0] - px, c[:, 1] - py)
                lejos = min(t - t0, t1 - t)
                if len(d) and d.min() <= (p.emp_radio + p.emp_crece * lejos) * f_a:
                    j = int(d.argmin())
                    puntos.append((t, float(c[j, 0]), float(c[j, 1])))
        if g > 1 and len(puntos) >= p.emp_evidencia * (g - 1):
            sal[-1] = sal[-1] + puntos + tr_b
            continue
        fwd = _extender_en_hueco(sal[-1], tr_b, P, p, 1, tam, sobre)
        if fwd:
            sal[-1] = sal[-1] + fwd
        bwd = _extender_en_hueco(tr_b, sal[-1], P, p, -1, tam, sobre)
        if bwd:
            tr_b = bwd + tr_b
        if g > 1:
            sal[-1] = sal[-1] + _reposo_en_hueco(sal[-1], tr_b, P, p, 1, tam, P_junto)
        _, _, f_sa = _esc_punto(P, int(sal[-1][-1][0]), sal[-1][-1][1], sal[-1][-1][2])
        _, _, f_sb = _esc_punto(P, int(tr_b[0][0]), tr_b[0][1], tr_b[0][2])
        if int(tr_b[0][0]) - int(sal[-1][-1][0]) == 1 and np.hypot(
            tr_b[0][1] - sal[-1][-1][1], tr_b[0][2] - sal[-1][-1][2]
        ) <= p.vmax * max(f_sa, f_sb):
            sal[-1] = sal[-1] + tr_b
        else:
            sal.append(tr_b)
    return sal


def _borde_ok(
    px: float,
    py: float,
    dif: np.ndarray,
    zona: np.ndarray | None,
    vuelta: float,
    rb: int,
    umbral: float,
) -> bool:
    """Comprueba que el punto extrapolado cae en la zona y supera `umbral` en `dif`."""
    h, w = dif.shape
    ix, iy = int(round(px / vuelta)), int(round(py / vuelta))
    if not (0 <= ix < w and 0 <= iy < h) or (zona is not None and zona[iy, ix] == 0):
        return False
    parche = dif[
        max(0, iy - rb) : min(h, iy + rb + 1),  # noqa: E203
        max(0, ix - rb) : min(w, ix + rb + 1),  # noqa: E203
    ]
    return bool(parche.size and float(parche.max()) >= umbral)


def extender_bordes(
    tramos: list,
    n_frames: int,
    dif_ini: np.ndarray | None,
    dif_fin: np.ndarray | None,
    zona: np.ndarray | None,
    vuelta: float,
    escala: float,
    P: dict,
    p: Parametros,
) -> list:
    """Extiende pistas confirmadas a los frames 0 y n-1 donde no hay diferencia de 3 frames."""
    sal = []
    for tr in tramos:
        cur = list(tr)
        if len(cur) >= p.min_puntos:
            for paso, t_ref, t_borde, dif in (
                (-1, 1, 0, dif_ini),
                (1, n_frames - 2, n_frames - 1, dif_fin),
            ):
                t_ext, x_ext, y_ext = cur[0] if paso < 0 else cur[-1]
                if dif is None:
                    continue
                dos = len(cur) >= p.sost_min_puntos and int(t_ext) == t_ref - paso
                if int(t_ext) != t_ref and not dos:
                    continue
                vel = _vel_extremo(cur, paso)
                if vel is None:
                    continue
                vx, vy = vel
                f_v, f_a, f_s = _esc_punto(P, int(t_ext), x_ext, y_ext)
                vn = float(np.hypot(vx, vy))
                if vn > p.vmax * f_s or (dos and vn < p.v_neta * f_v):
                    continue
                rb = max(3, int(round(p.ext_radio * f_a / escala)))
                px1, py1 = x_ext + paso * vx, y_ext + paso * vy
                if dos:
                    px0, py0 = x_ext + 2 * paso * vx, y_ext + 2 * paso * vy
                    if _borde_ok(
                        px1, py1, dif, zona, vuelta, rb, 2.0 * p.umbral
                    ) and _borde_ok(px0, py0, dif, zona, vuelta, rb, 2.0 * p.umbral):
                        pts = [
                            (t_borde, float(px0), float(py0)),
                            (t_ref, float(px1), float(py1)),
                        ]
                        cur = pts + cur if paso < 0 else cur + pts[::-1]
                elif _borde_ok(px1, py1, dif, zona, vuelta, rb, p.umbral):
                    pt = (t_borde, float(px1), float(py1))
                    cur = [pt] + cur if paso < 0 else cur + [pt]
        sal.append(cur)
    return sal


def separar_giros(tramos: list, p: Parametros) -> list:
    """Parte un tramo en giros bruscos (~180 grados) antes de comprobar si va pegado a un cuerpo."""
    sal = []
    for tr in tramos:
        if len(tr) < 3:
            sal.append(tr)
            continue
        cur = []
        for pt in tr:
            if len(cur) >= 2:
                dt0 = cur[-1][0] - cur[-2][0]
                dt1 = pt[0] - cur[-1][0]
                if dt0 > 0 and dt1 > 0:
                    vx0 = (cur[-1][1] - cur[-2][1]) / dt0
                    vy0 = (cur[-1][2] - cur[-2][2]) / dt0
                    vx1 = (pt[1] - cur[-1][1]) / dt1
                    vy1 = (pt[2] - cur[-1][2]) / dt1
                    n0, n1 = float(np.hypot(vx0, vy0)), float(np.hypot(vx1, vy1))
                    if n0 >= p.giro_v_min and n1 >= p.giro_v_min:
                        cos_v = (vx0 * vx1 + vy0 * vy1) / (n0 * n1)
                        if cos_v < p.giro_cos_max:
                            sal.append(cur)
                            cur = [pt]
                            continue
            cur.append(pt)
        if cur:
            sal.append(cur)
    return sal


def rescatar_huecos(
    tramos: list,
    P: dict,
    en_caja: dict,
    fuera: dict,
    encima: dict,
    tam_balon: float,
    p: Parametros,
    es_pegado,
) -> list:
    """Rescata subpistas dentro del corredor entre dos pistas confirmadas tras la criba final."""
    ordenados = sorted(tramos, key=lambda tr: tr[0][0])
    if len(ordenados) < 2:
        return ordenados
    p2 = replace(
        p,
        inicio=p.p2_inicio,
        aislamiento_neutro=p.p2_aislamiento,
        lento=p.p2_lento,
        v_neta=p.p2_v_neta,
    )
    rescatados = []
    for tr_a, tr_b in zip(ordenados[:-1], ordenados[1:]):
        t0, x0, y0 = tr_a[-1]
        t1, x1, y1 = tr_b[0]
        t0, t1 = int(t0), int(t1)
        g = t1 - t0
        if g <= p.cor_min_puntos:
            continue
        _, f_a0, f_s0 = _esc_punto(P, t0, x0, y0)
        _, f_a1, f_s1 = _esc_punto(P, t1, x1, y1)
        if np.hypot(x1 - x0, y1 - y0) / g > p.vmax * max(f_s0, f_s1):
            continue
        f_a = 0.5 * (f_a0 + f_a1)
        abx, aby = x1 - x0, y1 - y0
        ab2 = abx * abx + aby * aby + 1e-9
        P_cor, cast_cor, caja_cor, fuera_cor = {}, {}, {}, {}
        for t in range(t0 + 1, t1):
            k = P.get(t)
            if k is None or not len(k):
                continue
            u = np.clip(((k[:, 0] - x0) * abx + (k[:, 1] - y0) * aby) / ab2, -0.1, 1.1)
            dseg = np.hypot(k[:, 0] - (x0 + u * abx), k[:, 1] - (y0 + u * aby))
            m = (
                (dseg <= p.cor_radio * f_a)
                & (k[:, 5] <= p.cor_tam_rel * tam_balon)
                & (k[:, 6] <= 2.0)
            )
            if m.any():
                P_cor[t] = k[m]
                cast_cor[t] = p.persona * en_caja[t][m] + (3.0 * p.fuera) * fuera[t][m]
                caja_cor[t] = en_caja[t][m]
                fuera_cor[t] = fuera[t][m]
        subs = [
            sub
            for sub in seguir(P_cor, cast_cor, p2)
            if len(sub) >= p.cor_min_puntos
            and not es_pegado(sub)
            and confiable(sub, P_cor, caja_cor, fuera_cor, tam_balon, p, corredor=True)
        ]
        for idx, sub in enumerate(subs):
            lim_a = int(rescatados[-1][-1][0]) if idx > 0 else t0
            lim_b = int(subs[idx + 1][0][0]) if idx + 1 < len(subs) else t1
            bwd = [
                pt
                for pt in _extender_en_hueco(sub, tr_a, P, p, -1, tam_balon, encima)
                if int(pt[0]) > lim_a
            ]
            fwd = [
                pt
                for pt in _extender_en_hueco(sub, tr_b, P, p, 1, tam_balon, encima)
                if int(pt[0]) < lim_b
            ]
            sub_ext = bwd + list(sub) + fwd
            rescatados.append(list(sub) if es_pegado(sub_ext) else sub_ext)
    return sorted(ordenados + rescatados, key=lambda tr: tr[0][0])
