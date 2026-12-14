"""Búsqueda de la cámara: miles de cámaras plausibles → las mejores y distintas → ajuste a las
rayas.
"""

from dataclasses import dataclass, field

import cv2
import numpy as np
from scipy.optimize import least_squares

from src.homografia_auto import camara, modelo

# Cuánto pesa cada marca al buscar: el círculo y las áreas fijan la escala; banda y fondo, no.
PESO = {
    "circulo": 1.5,
    "area": 1.3,
    "arco": 1.0,
    "chica": 0.7,
    "medio": 1.2,
    "banda": 1.0,
    "fondo": 1.0,
}
N_CAMARAS = 40_000  # por óptica y variante de reglamento
N_SEMILLAS = 8


@dataclass
class Escena:
    """Lo que hace falta de la imagen, calculado una vez."""

    resp: np.ndarray  # respuesta de raya suavizada
    dt: np.ndarray  # distancia (px) a la raya detectada más cercana
    cesped: np.ndarray
    puntos: np.ndarray  # M×2 píxeles de raya (submuestreados)
    hierba: np.ndarray  # K×2 píxeles de césped repartidos
    w: int
    h: int


@dataclass
class Solucion:
    q: np.ndarray
    optica: str
    regla: modelo.Reglamento
    largo: float
    ancho: float
    coste: float
    detalle: dict = field(default_factory=dict)
    grupo: int = 0


def escena(resp: np.ndarray, rayas: np.ndarray, cesped: np.ndarray) -> Escena:
    ys, xs = np.nonzero(rayas)
    paso = max(1, len(xs) // 1500)
    h, w = rayas.shape
    dt = cv2.distanceTransform((rayas == 0).astype(np.uint8), cv2.DIST_L2, 5)
    g = np.stack(
        np.meshgrid(np.linspace(0.02, 0.98, 24) * w, np.linspace(0.02, 0.98, 20) * h),
        -1,
    ).reshape(-1, 2)
    g = g[cesped[g[:, 1].astype(int), g[:, 0].astype(int)] > 0]
    return Escena(
        cv2.GaussianBlur(resp, (0, 0), 0.8),
        dt,
        cesped,
        np.c_[xs, ys][::paso].astype(float),
        g,
        w,
        h,
    )


def _muestra_camaras(
    rng, n: int, optica: str, largo: float, ancho: float, w: int
) -> np.ndarray:
    """Cámaras fuera del campo, en media vuelta (la otra media es la misma imagen por simetría)."""
    u = rng.random((n, 8))
    dist = 0.5 + 24 * u[:, 0] ** 1.5
    banda = u[:, 1] < (0.65 if optica == "plana" else 0.95)
    s = (u[:, 1] / 0.65) % 1.0
    X = np.where(banda, (-0.1 + 1.2 * s) * largo, -dist)
    Y = np.where(banda, -dist, (-0.1 + 1.2 * s) * ancho)
    alt = 1.6 * (16.0 / 1.6) ** u[:, 2]
    tx, ty = u[:, 3] * largo, u[:, 4] * ancho
    if optica == "cilindrica":  # el panorama encuadra el campo entero
        tx, ty = largo / 2 + (u[:, 3] - 0.5) * 0.3 * largo, ancho / 2 + 0 * ty
        f = w / (1.7 + 1.5 * u[:, 5])
    else:
        f = w * 0.45 * (2.2 / 0.45) ** u[:, 5]
    cab = -0.05 + 0.5 * u[:, 6] ** 1.5
    giro = 0.05 * rng.standard_normal(n)
    return np.c_[X, Y, alt, np.arctan2(ty - Y, tx - X), cab, giro, f, np.zeros(n)]


class Plantilla:
    """Puntos de las marcas como función lineal de (largo, ancho): evalúa miles de cámaras de
    golpe.
    """

    def __init__(self, regla: modelo.Reglamento, paso: float):
        l0, a0 = regla.tipico
        base = modelo.marcas(regla, l0, a0)
        masl, masa = modelo.marcas(regla, l0 + 1, a0), modelo.marcas(regla, l0, a0 + 1)
        P, DL, DA, W = [], [], [], []
        for k, pol in base.items():
            t = np.linspace(0, 1, len(modelo.muestrear(pol, paso)))
            p = _por_parametro(pol, t)
            P.append(p)
            DL.append(_por_parametro(masl[k], t) - p)
            DA.append(_por_parametro(masa[k], t) - p)
            W.append(np.full(len(t), PESO.get(k.split("_")[0], 0.8) / np.sqrt(len(t))))
        self.p, self.dl, self.da = np.vstack(P), np.vstack(DL), np.vstack(DA)
        self.w, self.l0, self.a0 = np.concatenate(W), l0, a0

    def puntos(self, dims: np.ndarray) -> np.ndarray:
        return (
            self.p
            + (dims[:, 0] - self.l0)[:, None, None] * self.dl
            + (dims[:, 1] - self.a0)[:, None, None] * self.da
        )


def _dentro(p, e: Escena):
    with np.errstate(invalid="ignore"):
        d = (
            (p[..., 0] >= 0)
            & (p[..., 0] < e.w - 1)
            & (p[..., 1] >= 0)
            & (p[..., 1] < e.h - 1)
        )
    return d, np.where(d[..., None], p, 0).astype(np.int32)


_U = np.stack(
    np.meshgrid(np.linspace(0.03, 0.97, 9), np.linspace(0.04, 0.96, 6)), -1
).reshape(-1, 2)


def coste_directo_lote(
    Z: np.ndarray, pl: Plantilla, escenas: list[Escena], optica: str, tau: float
) -> list[np.ndarray]:
    """Evalúa N cámaras contra varias máscaras de rayas compartiendo las proyecciones."""
    e0 = escenas[0]
    sal = [np.empty(len(Z)) for _ in escenas]
    for a in range(0, len(Z), 3000):
        z = Z[a : a + 3000]  # noqa: E203
        den, p = _dentro(
            camara.proyectar(z[:, :-2], pl.puntos(z[:, -2:]), optica, e0.w, e0.h), e0
        )
        vis = (den * pl.w).sum(1)
        dm, m = _dentro(
            camara.proyectar(z[:, :-2], _U * z[:, None, -2:], optica, e0.w, e0.h), e0
        )
        hierba = ((e0.cesped[m[..., 1], m[..., 0]] > 0) & dm).sum(1) / np.maximum(
            dm.sum(1), 1
        )
        g = camara.a_suelo_lote(z[:, :-2], e0.hierba, optica, e0.w, e0.h)
        with np.errstate(invalid="ignore"):
            en = (
                (g[..., 0] > -4)
                & (g[..., 0] < z[:, -2:-1] + 4)
                & (g[..., 1] > -4)
                & (g[..., 1] < z[:, -1:] + 4)
            )
        falta = np.clip(0.4 - vis / pl.w.sum(), 0, 1) / 0.4
        base = 0.8 * (1 - hierba) + 0.8 * (1 - en.mean(1)) + 0.5 * falta
        for idx, ek in enumerate(escenas):
            d = np.minimum(ek.dt[p[..., 1], p[..., 0]], tau) / tau
            c = (np.where(den, d, 0) * pl.w).sum(1) / np.maximum(vis, 1e-6)
            sal[idx][a : a + 3000] = c + base  # noqa: E203
    return sal


def coste_directo(
    Z: np.ndarray, pl: Plantilla, e: Escena, optica: str, tau: float
) -> np.ndarray:
    """Z = N×10 (cámara + largo + ancho)."""
    return coste_directo_lote(Z, pl, [e], optica, tau)[0]


def _distancia_a_marcas(p: np.ndarray, pols) -> np.ndarray:
    """Distancia (m) de cada punto del suelo a la marca más cercana."""
    A = np.vstack([x[:-1] for x in pols])
    B = np.vstack([x[1:] for x in pols])
    d = B - A
    t = np.clip(((p[:, None] - A) * d).sum(2) / (d**2).sum(1), 0, 1)
    return np.linalg.norm(p[:, None] - (A + t[..., None] * d), axis=2).min(1)


def coste_inverso(q, pols, e: Escena, optica: str, tau: float, salto: int = 1) -> float:
    """Fracción de la raya detectada que el modelo no explica."""
    px = e.puntos[::salto]
    g = camara.a_suelo(q, px, optica, e.w, e.h)
    g2 = camara.a_suelo(q, px + [0, 1.0], optica, e.w, e.h)
    g3 = camara.a_suelo(q, px + [1.0, 0], optica, e.w, e.h)
    ok = np.isfinite(g).all(1) & np.isfinite(g2).all(1) & np.isfinite(g3).all(1)
    if ok.sum() < 30:
        return 1.0
    mpp = np.maximum(np.linalg.norm(g2 - g, axis=1), np.linalg.norm(g3 - g, axis=1))
    d = np.full(len(g), 1.0)
    d[ok] = np.minimum(
        _distancia_a_marcas(g[ok], pols) / np.maximum(mpp[ok], 0.02) / tau, 1.0
    )
    return float(d.mean())


def coste_total(s: Solucion, e: Escena, tau: float) -> float:
    z = np.r_[s.q, s.largo, s.ancho]
    c = coste_directo(z[None], Plantilla(s.regla, 1.5), e, s.optica, tau)[0]
    pols = list(modelo.marcas(s.regla, s.largo, s.ancho).values())
    return float(c + coste_inverso(s.q, pols, e, s.optica, tau))


ESCALA = np.array([2, 2, 0.6, 0.03, 0.03, 0.02, 0, 0.03, 0.02, 2.0, 1.5])


def _limites(q, regla, optica):
    lo = np.array(
        [
            -80,
            -80,
            1.0,
            -9,
            -0.5,
            -0.3,
            q[6] * 0.4,
            -0.35,
            -0.35,
            regla.largo[0],
            regla.ancho[0],
        ]
    )
    hi = np.array(
        [
            200,
            160,
            40.0,
            9,
            1.3,
            0.3,
            q[6] * 2.5,
            0.35,
            0.35,
            regla.largo[1],
            regla.ancho[1],
        ]
    )
    return lo, hi


def _minimizar(res, s: Solucion, nfev: int) -> Solucion:
    q9 = np.r_[s.q, 0.0] if len(s.q) == 8 else s.q.copy()
    z = np.r_[q9, s.largo, s.ancho]
    esc = ESCALA.copy()
    esc[6] = 0.04 * s.q[6]
    lo, hi = _limites(s.q, s.regla, s.optica)
    z = np.clip(z, lo + 1e-6, hi - 1e-6)
    idx = (
        np.arange(11)
        if s.optica == "cilindrica"
        else np.array([0, 1, 2, 3, 4, 5, 6, 7, 9, 10])
    )
    if s.optica != "cilindrica":
        z[8] = 0.0

    def f(d):
        zz = z.copy()
        zz[idx] = zz[idx] + d * esc[idx]
        return res(zz)

    r = least_squares(
        f,
        np.zeros(len(idx)),
        bounds=((lo[idx] - z[idx]) / esc[idx], (hi[idx] - z[idx]) / esc[idx]),
        loss="soft_l1",
        f_scale=1.0,
        max_nfev=nfev,
    )
    z[idx] = z[idx] + r.x * esc[idx]
    q_out = z[:9] if s.optica == "cilindrica" else z[:8]
    return Solucion(
        q_out, s.optica, s.regla, float(z[9]), float(z[10]), s.coste, grupo=s.grupo
    )


def _previa(z, regla, optica: str = "plana") -> np.ndarray:
    """Tirón suave hacia lo normal: poca distorsión, poco giro y medidas típicas."""
    p = [
        z[7] / 0.1,
        z[5] / 0.08,
        (z[-2] - regla.tipico[0]) / 8,
        (z[-1] - regla.tipico[1]) / 6,
    ]
    if optica == "cilindrica":
        p.append(z[8] / 0.25)
    return np.array(p)


def _interpolar(
    img: np.ndarray, x: np.ndarray, y: np.ndarray, borde: float
) -> np.ndarray:
    """Interpolación bilineal exacta en float64 (diferenciable para least_squares)."""
    h, w = img.shape
    fin = np.isfinite(x) & np.isfinite(y)
    xc = np.clip(np.where(fin, x, 0.0), 0.0, w - 1.0001)
    yc = np.clip(np.where(fin, y, 0.0), 0.0, h - 1.0001)
    x0 = np.floor(xc).astype(np.int32)
    y0 = np.floor(yc).astype(np.int32)
    dx = xc - x0
    dy = yc - y0
    v = (
        (1.0 - dx) * (1.0 - dy) * img[y0, x0]
        + dx * (1.0 - dy) * img[y0, x0 + 1]
        + (1.0 - dx) * dy * img[y0 + 1, x0]
        + dx * dy * img[y0 + 1, x0 + 1]
    )
    return np.where(fin, v, borde)


def refinar_dt(s: Solucion, e: Escena, tau: float, nfev: int = 25) -> Solucion:
    """Ajuste grueso contra el mapa de distancias."""
    dt = cv2.GaussianBlur(np.minimum(e.dt, tau).astype(np.float32), (0, 0), 1.0).astype(
        np.float64
    )
    pl = Plantilla(s.regla, 3.0)
    pesos = pl.w * np.sqrt(8.0)

    def res(z):
        pts = pl.puntos(z[-2:][None])[0]
        p = camara.proyectar(z[:-2], pts, s.optica, e.w, e.h)
        v = _interpolar(dt, p[:, 0], p[:, 1], float(tau))
        return np.r_[v * pesos, _previa(z, s.regla, s.optica)]

    return _minimizar(res, s, nfev)


def _por_parametro(pol: np.ndarray, t: np.ndarray) -> np.ndarray:
    d = np.r_[0, np.cumsum(np.hypot(*np.diff(pol, axis=0).T))]
    d /= d[-1]
    return np.c_[np.interp(t, d, pol[:, 0]), np.interp(t, d, pol[:, 1])]


def enganchar(s: Solucion, e: Escena, radio: float, n: int = 80):
    """Por marca: (parámetro, píxel del modelo, cresta más fuerte en la normal, normal, ¿hay
    raya?).
    """
    sal = {}
    s_ = np.arange(-radio, radio + 0.01, 0.5)
    w_s = np.exp(-0.5 * (s_ / (0.65 * max(radio, 1.0))) ** 2)
    for k, pol in modelo.marcas(s.regla, s.largo, s.ancho).items():
        t = np.linspace(0, 1, n)
        p = camara.proyectar(s.q, _por_parametro(pol, t), s.optica, e.w, e.h)
        with np.errstate(invalid="ignore"):
            den = (
                np.isfinite(p).all(1)
                & (p[:, 0] > 3)
                & (p[:, 0] < e.w - 4)
                & (p[:, 1] > 3)
                & (p[:, 1] < e.h - 4)
            )
        if den.sum() < 4:
            continue
        t, p = t[den], p[den]
        g = np.gradient(p, axis=0)
        nn = np.c_[-g[:, 1], g[:, 0]] / (np.linalg.norm(g, axis=1)[:, None] + 1e-9)
        q = (p[:, None] + s_[None, :, None] * nn[:, None]).astype(np.float32)
        v = cv2.remap(e.resp, q[..., 0], q[..., 1], cv2.INTER_LINEAR)
        dq = cv2.remap(e.dt, q[..., 0], q[..., 1], cv2.INTER_LINEAR)
        pico = np.zeros_like(v, dtype=bool)
        pico[:, 1:-1] = (v[:, 1:-1] >= v[:, :-2]) & (v[:, 1:-1] >= v[:, 2:])
        cand = np.where(pico & (dq < 2.5), v * w_s, -1.0)
        j = cand.argmax(1)
        rows = np.arange(len(j))
        v0 = v[rows, j]
        jm = np.clip(j - 1, 0, len(s_) - 1)
        jp = np.clip(j + 1, 0, len(s_) - 1)
        vm, vp = v[rows, jm], v[rows, jp]
        hay = (cand[rows, j] > 0) & (v0 > 5) & (j > 0) & (j < len(s_) - 1)
        denom = vm - 2.0 * v0 + vp
        ok_sub = hay & (denom < -1e-6)
        sub = np.where(ok_sub, 0.5 * (vm - vp) / np.where(ok_sub, denom, -1.0), 0.0)
        desp = s_[j] + np.clip(sub, -0.5, 0.5) * 0.5
        c = p + desp[:, None] * nn
        ci = np.clip(np.round(c).astype(int), 0, [e.w - 1, e.h - 1])
        hay &= e.dt[ci[:, 1], ci[:, 0]] < 3
        sal[k] = (t, p, c, nn, hay)
    return sal


def refinar_crestas(s: Solucion, e: Escena, radios=(12, 8, 5, 4, 3)) -> Solucion:
    """Ajuste fino: cada marca a su cresta más cercana, medido en la normal.

    Un radio grande puede enganchar una marca a la raya paralela de al lado y arrastrar
    el campo entero. Por eso cada etapa se juzga con el coste global (todas las rayas,
    en las dos direcciones) y se devuelve la mejor etapa refinada, no la última.
    """
    tau = 0.005 * e.w
    # Sin etapa previa: toda solución pasa al menos por un radio, para que una cámara mala
    # no conserve un coste sin refinar que la ponga por delante de las refinadas.
    mejor, c_mejor = s, np.inf
    for r in radios:
        obs = [
            (k, t[h], c[h], n[h])
            for k, (t, _p, c, n, h) in enganchar(s, e, r).items()
            if h.sum() >= 5
        ]
        if sum(len(o[1]) for o in obs) < 40:
            break

        def res(z):
            m = modelo.marcas(s.regla, z[-2], z[-1])
            sal = []
            for k, t, c, n in obs:
                p = camara.proyectar(
                    z[:-2], _por_parametro(m[k], t), s.optica, e.w, e.h
                )
                peso = PESO.get(k.split("_")[0], 0.8) / np.sqrt(len(t) / 15)
                sal.append(np.nan_to_num(((p - c) * n).sum(1), nan=50.0) * peso)
            return np.r_[np.concatenate(sal), 0.5 * _previa(z, s.regla, s.optica)]

        s = _minimizar(res, s, 25)
        c = coste_total(s, e, tau)
        if c < c_mejor:
            mejor, c_mejor = s, c
    return mejor


def _con_inverso(Z, c, n, regla, e, optica, tau):
    """Los n mejores por coste directo, reordenados con el coste inverso (más caro)."""
    i = np.argsort(c, kind="stable")[:n]
    salto = max(1, len(e.puntos) // 250)
    c2 = np.array(
        [
            c[k]
            + coste_inverso(
                Z[k, :8],
                list(modelo.marcas(regla, *Z[k, 8:]).values()),
                e,
                optica,
                tau,
                salto,
            )
            for k in i
        ]
    )
    o = np.argsort(c2, kind="stable")
    return Z[i][o], c2[o]


def _firma(z):
    return np.r_[z[:2] / 8, z[2] / 3, z[3:5] / 0.12, np.log(z[6]) / 0.2]


def _diversas(Z, c, n, sep=1.0):
    """Las n mejores que no sean copias del mismo valle."""
    sal, firmas = [], []
    for k in range(len(Z)):
        f = _firma(Z[k])
        if all(np.abs(f - g).max() > sep for g in firmas):
            sal.append(k)
            firmas.append(f)
            if len(sal) == n:
                break
    return Z[sal], c[sal]


def _evolucionar(e: Escena, regla, optica: str, rng) -> tuple[np.ndarray, np.ndarray]:
    """Muestreo global y cuatro generaciones alrededor de las mejores, cada vez más cerca y más
    exigentes.
    """
    pl = Plantilla(regla, 5.0)
    Z = np.c_[
        _muestra_camaras(rng, N_CAMARAS, optica, *regla.tipico, e.w),
        rng.uniform(*regla.largo, N_CAMARAS),
        rng.uniform(*regla.ancho, N_CAMARAS),
    ]
    tau = 0.03 * e.w
    Z, c = _con_inverso(
        Z, coste_directo(Z, pl, e, optica, tau), 400, regla, e, optica, tau
    )
    sigma = np.array([4, 4, 1.5, 0.08, 0.05, 0.025, 0.12, 0.03, 4, 3])
    lo = np.array(
        [-60, -60, 1.2, -9, -0.3, -0.2, 0, -0.3, regla.largo[0], regla.ancho[0]]
    )
    hi = np.array([180, 130, 30, 9, 1.2, 0.2, 1e9, 0.3, regla.largo[1], regla.ancho[1]])
    for g, tau in enumerate((0.025 * e.w, 0.018 * e.w, 0.012 * e.w, 0.008 * e.w)):
        P, _ = _diversas(Z, c, 40 if g < 2 else 24, 0.8 if g < 2 else 0.5)
        r = rng.standard_normal((len(P), 100, 10)) * sigma * 0.6**g
        H = P[:, None] + r * np.array([1, 1, 1, 1, 1, 1, 0, 1, 1, 1])
        H[..., 6] = P[:, None, 6] * np.exp(r[..., 6])
        Z = np.clip(np.vstack([P, H.reshape(-1, 10)]), lo, hi)
        Z, c = _con_inverso(
            Z, coste_directo(Z, pl, e, optica, tau), 400, regla, e, optica, tau
        )
    return _diversas(Z, c, N_SEMILLAS, 0.35)


def _evolucionar_grupos(
    escenas: list[Escena], regla, optica: str, rng
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Comparte el muestreo global entre grupos de color y evoluciona cada uno."""
    pl = Plantilla(regla, 5.0)
    w = escenas[0].w
    Z0 = np.c_[
        _muestra_camaras(rng, N_CAMARAS, optica, *regla.tipico, w),
        rng.uniform(*regla.largo, N_CAMARAS),
        rng.uniform(*regla.ancho, N_CAMARAS),
    ]
    tau = 0.03 * w
    c_list = coste_directo_lote(Z0, pl, escenas, optica, tau)
    sigma = np.array([4, 4, 1.5, 0.08, 0.05, 0.025, 0.12, 0.03, 4, 3])
    lo = np.array(
        [-60, -60, 1.2, -9, -0.3, -0.2, 0, -0.3, regla.largo[0], regla.ancho[0]]
    )
    hi = np.array([180, 130, 30, 9, 1.2, 0.2, 1e9, 0.3, regla.largo[1], regla.ancho[1]])
    sal = []
    for ek, ck in zip(escenas, c_list):
        Zk, ck = _con_inverso(Z0, ck, 250, regla, ek, optica, tau)
        for g, tau_g in enumerate((0.025 * w, 0.018 * w, 0.012 * w, 0.008 * w)):
            P, _ = _diversas(Zk, ck, 24 if g < 2 else 14, 0.8 if g < 2 else 0.5)
            r = rng.standard_normal((len(P), 80, 10)) * sigma * 0.6**g
            H = P[:, None] + r * np.array([1, 1, 1, 1, 1, 1, 0, 1, 1, 1])
            H[..., 6] = P[:, None, 6] * np.exp(r[..., 6])
            Zk = np.clip(np.vstack([P, H.reshape(-1, 10)]), lo, hi)
            Zk, ck = _con_inverso(
                Zk,
                coste_directo(Zk, pl, ek, optica, tau_g),
                200,
                regla,
                ek,
                optica,
                tau_g,
            )
        sal.append(_diversas(Zk, ck, N_SEMILLAS, 0.35))
    return sal


def _diversas_sol(sols: list[Solucion], sep: float = 0.35) -> list[Solucion]:
    """Conserva la mejor solución por cada valle distinto (grupo + firma de cámara)."""
    sal, vistos = [], []
    for s in sols:
        f = _firma(s.q)
        if all(s.grupo != g or np.abs(f - fv).max() > sep for g, fv in vistos):
            sal.append(s)
            vistos.append((s.grupo, f))
    return sal


def _seleccionar_con_cuota(
    sols: list[Solucion], grupos: list[int], total: int, cuota: int
) -> list[Solucion]:
    if len(grupos) <= 1:
        return sols[:total]
    elegidos, usados = [], set()
    for gid in grupos:
        cnt = 0
        for idx, s in enumerate(sols):
            if s.grupo == gid and idx not in usados:
                elegidos.append(s)
                usados.add(idx)
                cnt += 1
                if cnt >= cuota:
                    break
    for idx, s in enumerate(sols):
        if len(elegidos) >= total:
            break
        if idx not in usados:
            elegidos.append(s)
            usados.add(idx)
    return elegidos


def buscar(
    e: Escena | list[Escena], modalidad: str, semilla: int = 0
) -> list[Solucion]:
    """Soluciones refinadas, de mejor a peor."""
    escenas = [e] if isinstance(e, Escena) else list(e)
    valid = [
        (idx, ek)
        for idx, ek in enumerate(escenas)
        if len(ek.puntos) >= 60 and len(ek.hierba) >= 10
    ]
    if not valid:
        return []
    v_idx = [p[0] for p in valid]
    v_esc = [p[1] for p in valid]
    sol = []
    for i, regla in enumerate(modelo.REGLAMENTO[modalidad]):
        for j, optica in enumerate(camara.OPTICAS):
            rng = np.random.default_rng(1000 * semilla + 10 * i + j)
            if len(v_esc) == 1:
                Z, c = _evolucionar(v_esc[0], regla, optica, rng)
                pares = [(v_idx[0], Z, c)]
            else:
                res = _evolucionar_grupos(v_esc, regla, optica, rng)
                pares = [(v_idx[k], Z, c) for k, (Z, c) in enumerate(res)]
            for gid, Z, c in pares:
                for z, v in zip(Z, c):
                    sol.append(
                        Solucion(
                            z[:8],
                            optica,
                            regla,
                            float(z[8]),
                            float(z[9]),
                            float(v),
                            grupo=gid,
                        )
                    )
    sol.sort(key=lambda s: s.coste)
    cand = _seleccionar_con_cuota(sol, v_idx, 2 * N_SEMILLAS, N_SEMILLAS // 2)
    ref = []
    for s in cand:
        ek = escenas[s.grupo]
        s = refinar_dt(s, ek, 0.025 * ek.w, nfev=20)
        s = refinar_dt(s, ek, 0.008 * ek.w, nfev=25)
        s.coste = coste_total(s, ek, 0.005 * ek.w)
        ref.append(s)
    ref.sort(key=lambda s: s.coste)
    ref_div = _diversas_sol(ref, 0.35)
    fin = []
    for s in _seleccionar_con_cuota(ref_div, v_idx, 5, 1):
        ek = escenas[s.grupo]
        s = refinar_crestas(s, ek)
        s.coste = coste_total(s, ek, 0.005 * ek.w)
        fin.append(s)
    return sorted(fin, key=lambda s: s.coste)
