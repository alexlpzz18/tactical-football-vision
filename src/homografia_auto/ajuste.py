"""Búsqueda de la cámara: miles de cámaras plausibles → las mejores y distintas → ajuste a las
rayas.
"""

from dataclasses import dataclass, field, replace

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
    """Puntos de las marcas como función lineal de (largo, ancho[, area_w, area_d]): evalúa
    miles de cámaras de golpe.
    """

    def __init__(self, regla: modelo.Reglamento, paso: float):
        self.regla = regla
        l0, a0 = regla.tipico
        aw0, ad0 = regla.area
        base = modelo.marcas(regla, l0, a0, incluir_opcionales=False)
        masl = modelo.marcas(regla, l0 + 1, a0, incluir_opcionales=False)
        masa = modelo.marcas(regla, l0, a0 + 1, incluir_opcionales=False)
        tiene_area = regla.rango_area is not None
        if tiene_area:
            masaw = modelo.marcas(
                replace(regla, area=(aw0 + 1, ad0)), l0, a0, incluir_opcionales=False
            )
            masad = modelo.marcas(
                replace(regla, area=(aw0, ad0 + 1)), l0, a0, incluir_opcionales=False
            )
        P, DL, DA, DAW, DAD, W = [], [], [], [], [], []
        for k, pol in base.items():
            if tiene_area and len(pol) <= 5:
                segs = _segmentos_lineales(pol, paso)
                p = _evaluar_segmentos(pol, segs)
                dl = _evaluar_segmentos(masl[k], segs) - p
                da = _evaluar_segmentos(masa[k], segs) - p
                if tiene_area:
                    daw = _evaluar_segmentos(masaw[k], segs) - p
                    dad = _evaluar_segmentos(masad[k], segs) - p
            else:
                t = np.linspace(0, 1, len(modelo.muestrear(pol, paso)))
                p = _por_parametro(pol, t)
                dl = _por_parametro(masl[k], t) - p
                da = _por_parametro(masa[k], t) - p
                if tiene_area:
                    daw = _por_parametro(masaw[k], t) - p
                    dad = _por_parametro(masad[k], t) - p
            P.append(p)
            DL.append(dl)
            DA.append(da)
            if tiene_area:
                DAW.append(daw)
                DAD.append(dad)
            W.append(
                np.full(len(p), PESO.get(modelo.tipo_marca(k), 0.8) / np.sqrt(len(p)))
            )
        self.p, self.dl, self.da = np.vstack(P), np.vstack(DL), np.vstack(DA)
        self.daw = np.vstack(DAW) if tiene_area else None
        self.dad = np.vstack(DAD) if tiene_area else None
        self.w, self.l0, self.a0 = np.concatenate(W), l0, a0
        self.aw0, self.ad0 = aw0, ad0
        self.n_dims = 4 if tiene_area else 2

    def puntos(self, dims: np.ndarray) -> np.ndarray:
        sal = (
            self.p
            + (dims[:, 0] - self.l0)[:, None, None] * self.dl
            + (dims[:, 1] - self.a0)[:, None, None] * self.da
        )
        if self.n_dims == 4 and dims.shape[1] >= 4:
            sal = (
                sal
                + (dims[:, 2] - self.aw0)[:, None, None] * self.daw
                + (dims[:, 3] - self.ad0)[:, None, None] * self.dad
            )
        return sal


def _segmentos_lineales(pol: np.ndarray, paso: float) -> list[tuple[int, np.ndarray]]:
    segs = []
    for i in range(len(pol) - 1):
        seg_len = float(np.hypot(*(pol[i + 1] - pol[i])))
        u = np.linspace(0.0, 1.0, max(2, int(round(seg_len / paso)) + 1))
        segs.append((i, u[1:] if i > 0 else u))
    return segs


def _evaluar_segmentos(
    pol: np.ndarray, segs: list[tuple[int, np.ndarray]]
) -> np.ndarray:
    return np.vstack(
        [(1.0 - u)[:, None] * pol[i] + u[:, None] * pol[i + 1] for i, u in segs]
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
    n_d = 4 if (pl.n_dims == 4 and Z.shape[1] >= 12) else 2
    sal = [np.empty(len(Z)) for _ in escenas]
    for a in range(0, len(Z), 3000):
        z = Z[a : a + 3000]  # noqa: E203
        q = z[:, :-n_d]
        dims = z[:, -n_d:]
        la = dims[:, :2]
        den, p = _dentro(camara.proyectar(q, pl.puntos(dims), optica, e0.w, e0.h), e0)
        vis = (den * pl.w).sum(1)
        dm, m = _dentro(
            camara.proyectar(q, _U * la[:, None, :], optica, e0.w, e0.h), e0
        )
        hierba = ((e0.cesped[m[..., 1], m[..., 0]] > 0) & dm).sum(1) / np.maximum(
            dm.sum(1), 1
        )
        g = camara.a_suelo_lote(q, e0.hierba, optica, e0.w, e0.h)
        with np.errstate(invalid="ignore"):
            en = (
                (g[..., 0] > -4)
                & (g[..., 0] < la[:, 0:1] + 4)
                & (g[..., 1] > -4)
                & (g[..., 1] < la[:, 1:2] + 4)
            )
        falta = np.clip(0.4 - vis / pl.w.sum(), 0, 1) / 0.4
        fuera = (
            np.clip(0.55 - en.mean(1), 0.0, 1.0) / 0.55
            if pl.regla.rango_area is not None
            else 1.0 - en.mean(1)
        )
        rasante = (
            0.4 * np.clip((3.0 - q[:, 2]) / 2.0, 0.0, 1.0)
            if pl.regla.rango_area is not None
            else 0.0
        )
        base = 0.8 * (1 - hierba) + 0.8 * fuera + 0.5 * falta + rasante
        for idx, ek in enumerate(escenas):
            d = np.minimum(ek.dt[p[..., 1], p[..., 0]], tau) / tau
            c = np.where(
                vis > 1e-6,
                (np.where(den, d, 0) * pl.w).sum(1) / np.maximum(vis, 1e-6),
                1.0,
            )
            sal[idx][a : a + 3000] = c + base  # noqa: E203
    return sal


def coste_directo(
    Z: np.ndarray, pl: Plantilla, e: Escena, optica: str, tau: float
) -> np.ndarray:
    """Z = N×(8+n_dims) (cámara + largo + ancho [+ area_w + area_d])."""
    return coste_directo_lote(Z, pl, [e], optica, tau)[0]


def _distancia_a_marcas(p: np.ndarray, pols) -> np.ndarray:
    """Distancia (m) de cada punto del suelo a la marca más cercana."""
    A = np.vstack([x[:-1] for x in pols])
    B = np.vstack([x[1:] for x in pols])
    d = B - A
    t = np.clip(((p[:, None] - A) * d).sum(2) / (d**2).sum(1), 0, 1)
    return np.linalg.norm(p[:, None] - (A + t[..., None] * d), axis=2).min(1)


def _proyectar_puntos_suelo(q, e: Escena, optica: str, salto: int):
    px = e.puntos[::salto]
    g = camara.a_suelo(q, px, optica, e.w, e.h)
    g2 = camara.a_suelo(q, px + [0, 1.0], optica, e.w, e.h)
    g3 = camara.a_suelo(q, px + [1.0, 0], optica, e.w, e.h)
    ok = np.isfinite(g).all(1) & np.isfinite(g2).all(1) & np.isfinite(g3).all(1)
    mpp = np.maximum(np.linalg.norm(g2 - g, axis=1), np.linalg.norm(g3 - g, axis=1))
    return g, ok, mpp


def _pols_opcionales(
    g_ok: np.ndarray,
    mpp_ok: np.ndarray,
    dist_core: np.ndarray,
    regla: modelo.Reglamento,
    largo: float,
    ancho: float,
    tau: float,
) -> list[np.ndarray]:
    """Infiere marcas opcionales simétricas presentes entre los píxeles no explicados."""
    tol = np.maximum(mpp_ok, 0.02) * tau
    en_campo = (
        (g_ok[:, 0] > 0.5)
        & (g_ok[:, 0] < largo - 0.5)
        & (g_ok[:, 1] > 0.5)
        & (g_ok[:, 1] < ancho - 0.5)
    )
    u = (dist_core > tol) & en_campo
    if not u.any():
        return []
    xs = np.minimum(g_ok[:, 0], largo - g_ok[:, 0])
    yd = np.abs(g_ok[:, 1] - ancho / 2.0)
    aw, ad = regla.area
    m_half = ancho / 2.0
    extra: list[np.ndarray] = []
    if "fuera_juego" in regla.opcionales:
        hi_fj = min(ad + 5.5, largo / 2.0 - regla.radio - 0.5)
        m_fj = u & (xs >= ad + 0.3) & (xs <= hi_fj) & (yd > regla.radio - 0.5)
        if int(m_fj.sum()) >= 3:
            x_fj = float(np.median(xs[m_fj]))
            if int((m_fj & (np.abs(xs - x_fj) <= tol)).sum()) >= 3:
                extra.append(np.array([[x_fj, 0.0], [x_fj, ancho]]))
                extra.append(np.array([[largo - x_fj, 0.0], [largo - x_fj, ancho]]))
                u = u & (np.abs(xs - x_fj) > tol)
    if "chica" in regla.opcionales:
        hi_ch = min(6.5, ad - 2.0)
        m_ch_f = u & (xs >= 2.0) & (xs <= hi_ch) & (yd <= 4.0)
        if int(m_ch_f.sum()) >= 2:
            cd = float(np.median(xs[m_ch_f]))
            hi_hw = min(9.0, aw / 2.0 - 1.5)
            m_ch_s = u & (xs >= 0.5) & (xs <= cd + 0.5) & (yd >= 3.5) & (yd <= hi_hw)
            hw = (
                float(np.median(yd[m_ch_s]))
                if int(m_ch_s.sum()) >= 2
                else min(regla.area_chica[0] / 2.0, aw / 2.0 - 2.0)
            )
            for x0, sgn in ((0.0, 1.0), (largo, -1.0)):
                extra.append(
                    np.array(
                        [
                            [x0, m_half - hw],
                            [x0 + sgn * cd, m_half - hw],
                            [x0 + sgn * cd, m_half + hw],
                            [x0, m_half + hw],
                        ]
                    )
                )
    if "arco" in regla.opcionales:
        r = regla.radio
        m_ar = u & (xs >= ad + 0.2) & (xs <= ad + r) & (yd <= r - 0.3)
        if int(m_ar.sum()) >= 3:
            x_cands = xs[m_ar] - np.sqrt(np.maximum(r * r - yd[m_ar] ** 2, 0.0))
            ok_ar = (x_cands >= max(5.0, ad - 5.0)) & (x_cands <= ad - 0.5)
            if int(ok_ar.sum()) >= 3:
                x_pen = float(np.median(x_cands[ok_ar]))
                cae = np.arccos(np.clip((ad - x_pen) / r, -1.0, 1.0))
                b = np.linspace(-cae, cae, 25)
                for x0, sgn in ((0.0, 1.0), (largo, -1.0)):
                    extra.append(
                        np.c_[
                            x0 + sgn * (x_pen + r * np.cos(b)), m_half + r * np.sin(b)
                        ]
                    )
    return extra


def coste_inverso(q, pols, e: Escena, optica: str, tau: float, salto: int = 1) -> float:
    """Fracción de la raya detectada que el modelo no explica."""
    g, ok, mpp = _proyectar_puntos_suelo(q, e, optica, salto)
    if ok.sum() < 30:
        return 1.0
    d = np.full(len(g), 1.0)
    d[ok] = np.minimum(
        _distancia_a_marcas(g[ok], pols) / np.maximum(mpp[ok], 0.02) / tau, 1.0
    )
    return float(d.mean())


def coste_inverso_regla(
    q,
    regla: modelo.Reglamento,
    largo: float,
    ancho: float,
    e: Escena,
    optica: str,
    tau: float,
    salto: int = 1,
) -> float:
    """Fracción no explicada teniendo en cuenta marcas opcionales presentes en la imagen."""
    g, ok, mpp = _proyectar_puntos_suelo(q, e, optica, salto)
    if ok.sum() < 30:
        return 1.0
    pols_core = list(
        modelo.marcas(regla, largo, ancho, incluir_opcionales=False).values()
    )
    dist = _distancia_a_marcas(g[ok], pols_core)
    if regla.opcionales:
        extra = _pols_opcionales(g[ok], mpp[ok], dist, regla, largo, ancho, tau)
        if extra:
            dist = np.minimum(dist, _distancia_a_marcas(g[ok], extra))
    d = np.full(len(g), 1.0)
    d[ok] = np.minimum(dist / np.maximum(mpp[ok], 0.02) / tau, 1.0)
    return float(d.mean())


def coste_total(s: Solucion, e: Escena, tau: float) -> float:
    z = (
        np.r_[s.q, s.largo, s.ancho, s.regla.area[0], s.regla.area[1]]
        if s.regla.rango_area is not None
        else np.r_[s.q, s.largo, s.ancho]
    )
    c = coste_directo(z[None], Plantilla(s.regla, 1.5), e, s.optica, tau)[0]
    return float(
        c + coste_inverso_regla(s.q, s.regla, s.largo, s.ancho, e, s.optica, tau)
    )


ESCALA = np.array([2, 2, 0.6, 0.03, 0.03, 0.02, 0, 0.03, 0.02, 2.0, 1.5, 1.5, 1.0])


def _limites(q, regla, optica, w: int | None = None):
    aw_lo, aw_hi = (
        regla.rango_area[0]
        if regla.rango_area
        else (regla.area[0] - 1, regla.area[0] + 1)
    )
    ad_lo, ad_hi = (
        regla.rango_area[1]
        if regla.rango_area
        else (regla.area[1] - 1, regla.area[1] + 1)
    )
    f_hi = (
        min(q[6] * 2.5, 0.70 * w)
        if optica == "cilindrica" and w is not None
        else q[6] * 2.5
    )
    f_lo = min(q[6] * 0.4, 0.5 * f_hi)
    lo = np.array(
        [
            -80,
            -80,
            1.0,
            -9,
            -0.5,
            -0.3,
            f_lo,
            -0.35,
            -0.35,
            regla.largo[0],
            regla.ancho[0],
            aw_lo,
            ad_lo,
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
            f_hi,
            0.35,
            0.35,
            regla.largo[1],
            regla.ancho[1],
            aw_hi,
            ad_hi,
        ]
    )
    return lo, hi


def _minimizar(
    res, s: Solucion, nfev: int, w: int | None = None, loss: str = "soft_l1"
) -> Solucion:
    q9 = np.r_[s.q, 0.0] if len(s.q) == 8 else s.q.copy()
    z = np.r_[q9, s.largo, s.ancho, s.regla.area[0], s.regla.area[1]]
    esc = ESCALA.copy()
    esc[6] = 0.04 * s.q[6]
    lo, hi = _limites(s.q, s.regla, s.optica, w)
    z = np.clip(z, lo + 1e-6, hi - 1e-6)
    idx_list = [0, 1, 2, 3, 4, 5, 6, 7]
    if s.optica == "cilindrica":
        idx_list.append(8)
    else:
        z[8] = 0.0
    idx_list.extend([9, 10])
    if s.regla.rango_area is not None:
        idx_list.extend([11, 12])
    idx = np.array(idx_list)

    def f(d):
        zz = z.copy()
        zz[idx] = zz[idx] + d * esc[idx]
        return res(zz)

    r = least_squares(
        f,
        np.zeros(len(idx)),
        bounds=((lo[idx] - z[idx]) / esc[idx], (hi[idx] - z[idx]) / esc[idx]),
        loss=loss,
        f_scale=1.0,
        max_nfev=nfev,
    )
    z[idx] = z[idx] + r.x * esc[idx]
    q_out = z[:9] if s.optica == "cilindrica" else z[:8]
    r_out = (
        replace(s.regla, area=(float(z[11]), float(z[12])))
        if s.regla.rango_area is not None
        else s.regla
    )
    return Solucion(
        q_out, s.optica, r_out, float(z[9]), float(z[10]), s.coste, grupo=s.grupo
    )


def _previa(z, regla, optica: str = "plana") -> np.ndarray:
    """Tirón suave hacia lo normal: poca distorsión, poco giro y medidas típicas."""
    p = [
        z[7] / 0.1,
        z[5] / 0.08,
        (z[9] - regla.tipico[0]) / 8,
        (z[10] - regla.tipico[1]) / 6,
    ]
    if optica == "cilindrica":
        p.append(z[8] / 0.25)
    if regla.rango_area is not None:
        (aw0, aw1), (ad0, ad1) = regla.rango_area
        p.append((z[11] - 0.5 * (aw0 + aw1)) / 6.0)
        p.append((z[12] - 0.5 * (ad0 + ad1)) / 3.0)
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
    q_len = 9 if s.optica == "cilindrica" else 8

    def res(z):
        dims = np.r_[z[9:11], z[11:13]] if pl.n_dims == 4 else z[9:11]
        pts = pl.puntos(dims[None])[0]
        p = camara.proyectar(z[:q_len], pts, s.optica, e.w, e.h)
        v = _interpolar(dt, p[:, 0], p[:, 1], float(tau))
        return np.r_[v * pesos, _previa(z, s.regla, s.optica)]

    return _minimizar(res, s, nfev, w=e.w)


def _por_parametro(pol: np.ndarray, t: np.ndarray) -> np.ndarray:
    d = np.r_[0, np.cumsum(np.hypot(*np.diff(pol, axis=0).T))]
    d /= d[-1]
    return np.c_[np.interp(t, d, pol[:, 0]), np.interp(t, d, pol[:, 1])]


def enganchar(s: Solucion, e: Escena, radio: float, n: int = 80, alinear: bool = False):
    """Por marca: (parámetro, píxel del modelo, cresta más fuerte en la normal, normal, ¿hay
    raya?).
    """
    sal = {}
    s_ = np.arange(-radio, radio + 0.01, 0.5)
    w_s = np.exp(-0.5 * (s_ / (0.45 * max(radio, 1.0))) ** 2)
    for k, pol in modelo.marcas(
        s.regla, s.largo, s.ancho, incluir_opcionales=False
    ).items():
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
        cand = np.where(pico & (dq < 2.5), np.log1p(np.maximum(v, 0.0)) * w_s, -1.0)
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
        if alinear and hay.any():
            tg = np.c_[nn[:, 1], -nn[:, 0]]
            cp = (c + 3.0 * tg).astype(np.float32)
            cm = (c - 3.0 * tg).astype(np.float32)
            dp = cv2.remap(
                e.dt,
                cp[:, 0:1],
                cp[:, 1:2],
                cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_CONSTANT,
                borderValue=99.0,
            )[:, 0]
            dm = cv2.remap(
                e.dt,
                cm[:, 0:1],
                cm[:, 1:2],
                cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_CONSTANT,
                borderValue=99.0,
            )[:, 0]
            hay &= np.minimum(dp, dm) < 2.0
        sal[k] = (t, p, c, nn, hay)
    return sal


def _base_crestas(obs_cruda: dict, s: Solucion):
    """Base lineal exacta de los puntos enganchados respecto a (L, W[, aw, ad])."""
    l0, a0 = s.regla.tipico
    aw0, ad0 = s.regla.area
    tiene_area = s.regla.rango_area is not None
    cur = modelo.marcas(s.regla, s.largo, s.ancho, incluir_opcionales=False)
    base = modelo.marcas(s.regla, l0, a0, incluir_opcionales=False)
    masl = modelo.marcas(s.regla, l0 + 1, a0, incluir_opcionales=False)
    masa = modelo.marcas(s.regla, l0, a0 + 1, incluir_opcionales=False)
    if tiene_area:
        masaw = modelo.marcas(
            replace(s.regla, area=(aw0 + 1, ad0)), l0, a0, incluir_opcionales=False
        )
        masad = modelo.marcas(
            replace(s.regla, area=(aw0, ad0 + 1)), l0, a0, incluir_opcionales=False
        )
    P0, DL, DA, DAW, DAD, C, N, W = [], [], [], [], [], [], [], []
    for k, (t, _p, c, n, h) in obs_cruda.items():
        if h.sum() < 5:
            continue
        th, ch, nh = t[h], c[h], n[h]
        pol_s = cur[k]
        if len(pol_s) <= 5:
            d = np.r_[0.0, np.cumsum(np.hypot(*np.diff(pol_s, axis=0).T))]
            dn = d / d[-1]
            if len(dn) > 2:
                keep = np.abs(th[:, None] - dn[1:-1][None]).min(1) >= 0.04
                th, ch, nh = th[keep], ch[keep], nh[keep]
            if len(th) < 5:
                continue
            seg = np.clip(np.searchsorted(dn, th, side="right") - 1, 0, len(pol_s) - 2)
            u = np.clip((th - dn[seg]) / np.maximum(dn[seg + 1] - dn[seg], 1e-9), 0, 1)[
                :, None
            ]
            ev = lambda m: (1.0 - u) * m[seg] + u * m[seg + 1]  # noqa: E731
            p0 = ev(base[k])
            dl = ev(masl[k]) - p0
            da = ev(masa[k]) - p0
            if tiene_area:
                daw = ev(masaw[k]) - p0
                dad = ev(masad[k]) - p0
        else:
            p0 = _por_parametro(base[k], th)
            dl = _por_parametro(masl[k], th) - p0
            da = _por_parametro(masa[k], th) - p0
            if tiene_area:
                daw = np.zeros_like(p0)
                dad = np.zeros_like(p0)
        P0.append(p0)
        DL.append(dl)
        DA.append(da)
        if tiene_area:
            DAW.append(daw)
            DAD.append(dad)
        C.append(ch)
        N.append(nh)
        peso = PESO.get(modelo.tipo_marca(k), 0.8) / np.sqrt(len(th) / 15)
        W.append(np.full(len(th), peso))
    if not P0:
        return None
    n_obs = sum(len(x) for x in W)
    if n_obs < 40:
        return None
    return (
        np.vstack(P0),
        np.vstack(DL),
        np.vstack(DA),
        np.vstack(DAW) if tiene_area else None,
        np.vstack(DAD) if tiene_area else None,
        np.vstack(C),
        np.vstack(N),
        np.concatenate(W),
        l0,
        a0,
        aw0,
        ad0,
        tiene_area,
    )


def refinar_crestas(s: Solucion, e: Escena, radios=(12, 8, 5, 4, 3, 2)) -> Solucion:
    """Ajuste fino: cada marca a su cresta más cercana, medido en la normal.

    Cada etapa parte de la mejor solución hasta ahora (incluida la previa al ajuste fino),
    para no heredar desvíos si un radio grande engancha una marca a una paralela.
    """
    tau = 0.005 * e.w
    mejor, c_mejor = s, coste_total(s, e, tau)
    q_len = 9 if s.optica == "cilindrica" else 8
    for r in radios:
        s = mejor
        b = _base_crestas(enganchar(s, e, r, alinear=True), s)
        if b is None:
            break
        P0, DL, DA, DAW, DAD, C, N, W_obs, l0, a0, aw0, ad0, tiene_area = b

        def res(z):
            pts = P0 + (z[9] - l0) * DL + (z[10] - a0) * DA
            if tiene_area:
                pts = pts + (z[11] - aw0) * DAW + (z[12] - ad0) * DAD
            p = camara.proyectar(z[:q_len], pts, s.optica, e.w, e.h)
            r_obs = np.nan_to_num(((p - C) * N).sum(1), nan=50.0) * W_obs
            return np.r_[r_obs, 0.5 * _previa(z, s.regla, s.optica)]

        cand = _minimizar(res, s, 35, w=e.w, loss="cauchy")
        c = coste_total(cand, e, tau)
        if c < c_mejor:
            mejor, c_mejor = cand, c
    return mejor


def _con_inverso(Z, c, n, regla, e, optica, tau):
    """Los n mejores por coste directo, reordenados con el coste inverso (más caro)."""
    i = np.argsort(c, kind="stable")[:n]
    salto = max(1, len(e.puntos) // 250)
    c2 = np.array(
        [
            c[k]
            + coste_inverso_regla(
                Z[k, :8],
                _regla_de(Z[k], regla),
                float(Z[k, 8]),
                float(Z[k, 9]),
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


def _regla_de(z, regla):
    """Reglamento con el área que lleva la cámara z (columnas 10-11), si la estima."""
    if len(z) >= 12 and regla.rango_area is not None:
        return replace(regla, area=(float(z[10]), float(z[11])))
    return regla


def _inicial(rng, regla, optica: str, w: int):
    """Cámaras al azar + medidas del campo; en F7 también las del área, dentro de su rango:
    el área real de un campo nuevo no es la del campo de referencia.
    """
    cols = [
        _muestra_camaras(rng, N_CAMARAS, optica, *regla.tipico, w),
        rng.uniform(*regla.largo, N_CAMARAS),
        rng.uniform(*regla.ancho, N_CAMARAS),
    ]
    sigma = [4, 4, 1.5, 0.08, 0.05, 0.025, 0.12, 0.03, 4, 3]
    lo = [-60, -60, 1.2, -9, -0.3, -0.2, 0, -0.3, regla.largo[0], regla.ancho[0]]
    f_hi = 0.70 * w if optica == "cilindrica" else 1e9
    hi = [180, 130, 30, 9, 1.2, 0.2, f_hi, 0.3, regla.largo[1], regla.ancho[1]]
    if regla.rango_area is not None:
        for r in regla.rango_area:
            # Centradas en el rango: un área en el borde es rara y diluye la búsqueda.
            m, d = 0.5 * (r[0] + r[1]), 0.5 * (r[1] - r[0])
            cols.append(np.clip(m + 0.5 * d * rng.standard_normal(N_CAMARAS), *r))
            sigma.append(0.08 * (r[1] - r[0]))
            lo.append(r[0])
            hi.append(r[1])
    return np.column_stack(cols), np.array(sigma), np.array(lo), np.array(hi)


def _evolucionar(e: Escena, regla, optica: str, rng) -> tuple[np.ndarray, np.ndarray]:
    """Muestreo global y cuatro generaciones alrededor de las mejores, cada vez más cerca y más
    exigentes.
    """
    pl = Plantilla(regla, 5.0)
    Z, sigma, lo, hi = _inicial(rng, regla, optica, e.w)
    nc = Z.shape[1]
    tau = 0.03 * e.w
    Z, c = _con_inverso(
        Z, coste_directo(Z, pl, e, optica, tau), 400, regla, e, optica, tau
    )
    for g, tau in enumerate((0.025 * e.w, 0.018 * e.w, 0.012 * e.w, 0.008 * e.w)):
        P, _ = _diversas(Z, c, 40 if g < 2 else 24, 0.8 if g < 2 else 0.5)
        r = rng.standard_normal((len(P), 100, nc)) * sigma * 0.6**g
        r6 = r[..., 6].copy()
        r[..., 6] = 0
        H = P[:, None] + r
        H[..., 6] = P[:, None, 6] * np.exp(r6)
        Z = np.clip(np.vstack([P, H.reshape(-1, nc)]), lo, hi)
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
    Z0, sigma, lo, hi = _inicial(rng, regla, optica, w)
    nc = Z0.shape[1]
    tau = 0.03 * w
    c_list = coste_directo_lote(Z0, pl, escenas, optica, tau)
    sal = []
    for ek, ck in zip(escenas, c_list):
        Zk, ck = _con_inverso(Z0, ck, 250, regla, ek, optica, tau)
        for g, tau_g in enumerate((0.025 * w, 0.018 * w, 0.012 * w, 0.008 * w)):
            P, _ = _diversas(Zk, ck, 24 if g < 2 else 14, 0.8 if g < 2 else 0.5)
            r = rng.standard_normal((len(P), 80, nc)) * sigma * 0.6**g
            r6 = r[..., 6].copy()
            r[..., 6] = 0
            H = P[:, None] + r
            H[..., 6] = P[:, None, 6] * np.exp(r6)
            Zk = np.clip(np.vstack([P, H.reshape(-1, nc)]), lo, hi)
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
                            _regla_de(z, regla),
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
