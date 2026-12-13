"""Motor común del eval y del holdout de la homografía automática. PROTEGIDO: no lo toca el bucle.

Lleva su PROPIA copia de la geometría y de las marcas: si la pipeline cambia las suyas, la
verdad no se mueve.
De la pipeline solo usa `calibrar(imagen, modalidad, png=…)` y, del resultado,
`pixel_a_metros`, `largo`, `ancho` y `confianza`. Le pasa arrays, nunca nombres de archivo.
"""

import json
import os
import signal
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

for _v in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
):
    os.environ.setdefault(
        _v, "1"
    )  # un hilo por caso: reproducible y sin peleas entre procesos

import cv2  # noqa: E402
import numpy as np  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

INCERTIDUMBRE_MAX = (
    0.75  # m: donde las variantes de la verdad discrepan más, no se puntúa
)
CPU_GRATIS_S = (
    180.0  # s de CPU por imagen sin penalizar (holgado: el reloj depende de la carga)
)
LIMITE_S = 420  # corte duro por imagen


# ---------------------------------------------------------------- geometría de la verdad
def _ejes(q):
    g, c, r = q[3:6]
    fr = np.array([np.cos(g) * np.cos(c), np.sin(g) * np.cos(c), -np.sin(c)])
    der = np.array([np.sin(g), -np.cos(g), 0.0])
    aba = np.cross(fr, der)
    return np.stack(
        [np.cos(r) * der + np.sin(r) * aba, -np.sin(r) * der + np.cos(r) * aba, fr]
    )


def proyectar(cam, pts):
    """Suelo (m) → píxel. cam = {q, ex, optica, w, h}; q = [X, Y, altura, guiñada, cabeceo,
    giro, f, k].
    """
    q, (w, h) = cam["q"], (cam["w"], cam["h"])
    P = np.c_[pts, np.zeros(len(pts))] - q[:3]
    x, y, z = (P @ _ejes(q).T).T
    with np.errstate(all="ignore"):
        if cam["optica"] == "cilindrica":
            t = np.arctan2(x, z)
            u, v = t * (1 + q[7] * t * t), y / np.hypot(x, z)
            malo = np.zeros(len(u), bool)
        else:
            a, b = x / z, y / z
            s = 1 + q[7] * (a * a + b * b)
            u, v = a * s, b * s
            malo = (z < 0.05) | (1 + 3 * q[7] * (a * a + b * b) < 0.2)
    if cam.get("ex") is not None:
        malo = (
            malo | (np.abs(u) > 2) | (np.abs(v) > 2)
        )  # `ex` solo vale dentro de la imagen
        e = cam["ex"]
        u, v = (
            u + e[0] + e[2] * u * u + e[3] * u**3 + e[4] * u * v,
            v + e[1] + e[5] * u * u * v + e[6] * u * u + e[7] * v * v + e[8] * u * v,
        )
    sal = np.c_[w / 2 + q[6] * u, h / 2 + q[6] * v]
    sal[malo] = np.nan
    return sal


def a_suelo(cam, px):
    """Píxel → suelo (m), solo para cámaras sintéticas (sin `ex`)."""
    q = cam["q"]
    u, v = (px[:, 0] - cam["w"] / 2) / q[6], (px[:, 1] - cam["h"] / 2) / q[6]
    a, b = u, v
    with np.errstate(all="ignore"):
        if cam["optica"] == "cilindrica":
            for _ in range(10):
                a = u / (1 + q[7] * a * a)
            ray = np.c_[np.sin(a), v, np.cos(a)]
        else:
            for _ in range(10):
                s = 1 + q[7] * (a * a + b * b)
                a, b = u / s, v / s
            ray = np.c_[a, b, np.ones_like(a)]
        d = ray @ _ejes(q)
        t = -q[2] / d[:, 2]
        g = q[:2] + t[:, None] * d[:, :2]
    g[~(t > 0)] = np.nan
    return g


def marcas(mod, largo, ancho, m=None):
    """Polilíneas de las marcas. `m` permite las variantes reales del F7."""
    base = dict(
        area=(40.32, 16.5), chica=(18.32, 5.5), radio=9.15, arco=(11.0, 9.15), fj=None
    )
    if mod == "F7":
        base = dict(
            area=(26.0, 12.0), chica=(12.0, 3.0), radio=6.0, arco=(9.0, 6.0), fj=13.0
        )
    r = {**base, **(m or {})}
    c, a = ancho / 2, np.linspace(0, 2 * np.pi, 73)
    sal = [
        [(0, 0), (largo, 0)],
        [(0, ancho), (largo, ancho)],
        [(largo / 2, 0), (largo / 2, ancho)],
    ]
    sal.append(np.c_[largo / 2 + r["radio"] * np.cos(a), c + r["radio"] * np.sin(a)])
    for x0, s in ((0.0, 1.0), (largo, -1.0)):
        sal.append([(x0, 0), (x0, ancho)])
        for an, pr in (r["area"], r["chica"]):
            x1 = x0 + s * pr
            sal.append(
                [(x0, c - an / 2), (x1, c - an / 2), (x1, c + an / 2), (x0, c + an / 2)]
            )
        if r["arco"]:
            t = np.arccos(np.clip((r["area"][1] - r["arco"][0]) / r["arco"][1], -1, 1))
            b = np.linspace(-t, t, 25)
            sal.append(
                np.c_[
                    x0 + s * (r["arco"][0] + r["arco"][1] * np.cos(b)),
                    c + r["arco"][1] * np.sin(b),
                ]
            )
        if r["fj"]:
            sal.append([(x0 + s * r["fj"], 0), (x0 + s * r["fj"], ancho)])
    return [np.asarray(p, float) for p in sal]


def malla(largo, ancho, nx=17, ny=11):
    return np.stack(
        np.meshgrid(np.linspace(0, largo, nx), np.linspace(0, ancho, ny)), -1
    ).reshape(-1, 2)


def _invertir(cam, px, g0):
    """Suelo de unos píxeles con una cámara con `ex` (Newton desde g0)."""
    g = g0.copy()
    for _ in range(20):
        f = proyectar(cam, g) - px
        a = (proyectar(cam, g + [0.01, 0]) - px - f) / 0.01
        b = (proyectar(cam, g + [0, 0.01]) - px - f) / 0.01
        with np.errstate(all="ignore"):
            det = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
            paso = (
                np.c_[
                    f[:, 0] * b[:, 1] - f[:, 1] * b[:, 0],
                    a[:, 0] * f[:, 1] - a[:, 1] * f[:, 0],
                ]
                / det[:, None]
            )
        g = g - np.clip(paso, -5, 5)
    return g


# ---------------------------------------------------------------- fondos reales y su verdad
def cargar_reales(carpeta: Path) -> list[dict]:
    """verdad.json: [{imagen, modalidad, campo, optica, variantes: [[q(8), ex(9), largo, ancho],
    …]}].
    """
    sal = []
    for d in json.loads((carpeta / "verdad.json").read_text()):
        img = cv2.imread(str(carpeta / d["imagen"]))
        h, w = img.shape[:2]
        vs = [np.array(v, float) for v in d["variantes"]]
        cams = [dict(q=v[:8], ex=v[8:17], optica=d["optica"], w=w, h=h) for v in vs]
        L, W = vs[0][17:19]
        g = malla(L, W)
        px = proyectar(cams[0], g)
        dis = np.zeros(len(g))
        for c, v in zip(cams[1:], vs[1:]):  # desacuerdo en coordenadas centradas
            otro = _invertir(c, px, g * (v[17:19] / [L, W]))
            dis = np.fmax(
                dis,
                np.nan_to_num(
                    np.linalg.norm(otro - v[17:19] / 2 - (g - [L / 2, W / 2]), axis=1),
                    nan=99,
                ),
            )
        ok = (
            np.isfinite(px).all(1)
            & (px >= 0).all(1)
            & (px[:, 0] < w)
            & (px[:, 1] < h)
            & (dis < INCERTIDUMBRE_MAX)
        )
        tol = np.ptp([v[17:19] for v in vs], axis=0) / 2 + 0.5
        medio = np.mean(
            [np.min([v[17:19] for v in vs], 0), np.max([v[17:19] for v in vs], 0)], 0
        )
        sal.append(
            dict(
                d,
                img=img,
                cam=cams[0],
                L=L,
                W=W,
                px=px[ok],
                m=g[ok],
                dims=medio,
                tol=tol,
            )
        )
    return sal


# ---------------------------------------------------------------- generador sintético
def _camara_al_azar(rng, L, W, dureza, w, h, optica):
    """Trípode, grada o mástil junto a la banda o tras una portería, mirando al campo."""
    banda = optica == "cilindrica" or rng.random() < 0.65
    sep = rng.uniform(1.5, 12)
    if banda:
        X, Y = L * rng.uniform(0.5 - 0.15 * dureza, 0.5 + 0.15 * dureza), -sep
    else:
        X, Y = -sep, W * rng.uniform(0.5 - 0.15 * dureza, 0.5 + 0.15 * dureza)
    alt = rng.uniform(*((4.0, 11.0) if dureza < 1.5 else (2.6, 14.0)))
    if optica == "cilindrica":
        f, tx, ty = w / rng.uniform(2.3, 3.0), L / 2, W / 2
    else:
        f = w * rng.uniform(0.5, 0.95)
        tx, ty = L * rng.uniform(0.4, 0.6), W * rng.uniform(0.45, 0.6)
    cab = np.arctan2(alt, np.hypot(tx - X, ty - Y)) + rng.uniform(-0.02, 0.1)
    k = rng.uniform(-0.04, 0.04) * dureza
    return np.array(
        [
            X,
            Y,
            alt,
            np.arctan2(ty - Y, tx - X),
            cab,
            rng.normal(0, 0.015 * dureza),
            f,
            k,
        ]
    )


def _visible(cam, L, W):
    """¿Se ve bastante campo como para que una persona pudiera calibrarlo?"""
    p = proyectar(cam, malla(L, W))
    with np.errstate(invalid="ignore"):
        d = (
            (p[:, 0] > 5)
            & (p[:, 0] < cam["w"] - 5)
            & (p[:, 1] > 5)
            & (p[:, 1] < cam["h"] - 5)
        )
        c = proyectar(
            cam, np.array([[L / 2, W / 2], [L / 2 - 6, W / 2], [L / 2 + 6, W / 2]])
        )
        ci = ((c > 0) & (c < [cam["w"], cam["h"]])).all()
    return d.mean() > 0.5 and bool(ci)


def _sortear(rng, L, W, dureza, optica):
    w, h = (
        ((2560, 1064) if rng.random() < 0.5 else (1920, 800))
        if optica == "cilindrica"
        else (1920, 1080)
    )
    for _ in range(3000):
        cam = dict(
            q=_camara_al_azar(rng, L, W, dureza, w, h, optica), optica=optica, w=w, h=h
        )
        if _visible(cam, L, W):
            return cam
    raise RuntimeError("no sale una cámara válida")


def _ruido_suave(rng, h, w, escala):
    n = rng.standard_normal((max(2, int(h / escala)), max(2, int(w / escala)))).astype(
        np.float32
    )
    return cv2.resize(n, (w, h), interpolation=cv2.INTER_CUBIC)


def _suelo_imagen(cam):
    u, v = np.meshgrid(np.arange(cam["w"]), np.arange(cam["h"]))
    return a_suelo(cam, np.c_[u.ravel(), v.ravel()].astype(float)).reshape(
        cam["h"], cam["w"], 2
    )


def _fondo_cielo(rng, cam, g):
    """Todo lo que no es suelo cercano: cielo, arbolado y edificios con aristas."""
    h, w = cam["h"], cam["w"]
    o = np.full((h, w, 3), rng.uniform(150, 235, 3), np.float32)
    with np.errstate(invalid="ignore"):
        lejos = ~(np.nan_to_num(np.linalg.norm(g, axis=2), nan=1e9) < 220)
    base = int(np.where(lejos.any(1))[0].max()) if lejos.any() else 0
    for _ in range(14):
        x, an, al = rng.integers(0, w), rng.integers(40, 260), rng.integers(20, 140)
        col = (
            rng.uniform(40, 200, 3)
            if rng.random() < 0.5
            else np.array([40, rng.uniform(60, 110), 50])
        )
        cv2.rectangle(
            o, (int(x), base - int(al)), (int(x + an), base + 2), col.tolist(), -1
        )
    return o, lejos


def pintar_campo(rng, cam, mod, L, W, m, dureza, con_marcas=True):
    """Campo inventado visto desde `cam`: césped a franjas, desgaste, líneas de otra modalidad,
    sombras.
    """
    ppm, mar = 20, 14
    tw, th = int((L + 2 * mar) * ppm), int((W + 2 * mar) * ppm)
    verde = np.array(
        [rng.uniform(0.4, 0.75), 1.0, rng.uniform(0.45, 0.82)]
    ) * rng.uniform(95, 150)
    tex = np.full(
        (th, tw, 3),
        rng.uniform(70, 170, 3) if rng.random() < 0.5 else verde * 0.85,
        np.float32,
    )
    bor = rng.uniform(1, 5)
    a, b = int((mar - bor) * ppm), int((mar + bor) * ppm)
    tex[a : b + int(W * ppm), a : b + int(L * ppm)] = verde  # noqa: E203
    if rng.random() < 0.6:
        paso = int(rng.uniform(4, 9) * ppm)
        for i in range(0, tw, 2 * paso):
            tex[a : b + int(W * ppm), i : i + paso] *= 1 + rng.uniform(  # noqa: E203
                0.04, 0.1
            )  # noqa: E203
    tex *= 1 + 0.05 * _ruido_suave(rng, th, tw, 60)[..., None]

    def linea(pols, color, grosor, alfa):
        cap = np.zeros((th, tw), np.uint8)
        for p in pols:
            q = np.round((p + mar) * ppm * 16).astype(np.int32)
            cv2.polylines(
                cap, [q], False, 255, max(1, round(grosor * ppm)), cv2.LINE_AA, 4
            )
        al = (
            cap[..., None]
            / 255.0
            * np.clip(alfa + 0.18 * dureza * _ruido_suave(rng, th, tw, 25), 0.1, 1)[
                ..., None
            ]
        )
        tex[:] = tex * (1 - al) + np.array(color) * al

    if con_marcas:
        otras = rng.random() < 0.5
        blanco = [rng.uniform(205, 245)] * 3
        if otras:  # líneas de la otra modalidad, de otro color
            col = [(60, 190, 215), (200, 120, 60), (60, 120, 220)][rng.integers(3)]
            if mod == "F11":
                for x0 in (0.0, L / 2):
                    r = marcas("F7", W, L / 2 - 4, dict(arco=None))
                    linea(
                        [np.c_[p[:, 1] + x0 + 2, p[:, 0]] for p in r], col, 0.08, 0.75
                    )
            else:
                linea(
                    [p - [20, 12] for p in marcas("F11", L + 40, W + 24)],
                    col,
                    0.1,
                    0.75,
                )
        linea(
            marcas(mod, L, W, m),
            blanco,
            rng.uniform(0.09, 0.12),
            rng.uniform(0.7, 0.95),
        )
    tex += rng.standard_normal(tex.shape).astype(np.float32) * 5
    g = _suelo_imagen(cam)
    o, lejos = _fondo_cielo(rng, cam, g)
    # pirámide: cada píxel lee el nivel que corresponde a los metros que abarca
    mpp = np.linalg.norm(np.gradient(g, axis=0), axis=2) + np.linalg.norm(
        np.gradient(g, axis=1), axis=2
    )
    niv = np.clip(np.log2(np.maximum(np.nan_to_num(mpp, nan=99) * ppm / 2, 1)), 0, 4)
    xy = np.nan_to_num((g + mar) * ppm, nan=-1e6, posinf=-1e6, neginf=-1e6).astype(
        np.float32
    )
    cerca, pir = np.zeros_like(o), tex
    for n in range(5):
        v = cv2.remap(
            pir,
            xy[..., 0] / 2**n,
            xy[..., 1] / 2**n,
            cv2.INTER_LINEAR,
            borderValue=(95, 120, 130),
        )
        cerca += v * np.clip(1 - np.abs(niv - n), 0, 1)[..., None]
        pir = cv2.pyrDown(pir)
    return np.where(lejos[..., None], o, cerca)


def ensuciar(rng, img, dureza):
    """Luz, tono, sombras, objetos delante, desenfoque, ruido y compresión."""
    h, w = img.shape[:2]
    o = np.clip(img, 0, 255).astype(np.float32) / 255
    o = o ** rng.uniform(1 - 0.25 * dureza, 1 + 0.3 * dureza) * rng.uniform(
        1 - 0.08 * dureza, 1 + 0.08 * dureza, 3
    )
    for _ in range(
        rng.integers(0, 2 + int(dureza))
    ):  # sombras rectas de torres o gradas
        x, d = rng.integers(0, w), rng.integers(80, 500)
        s = np.zeros((h, w), np.float32)
        y = rng.integers(-300, 300)
        cv2.fillPoly(
            s,
            [np.array([(x, 0), (x + d, 0), (x + d + y, h), (x + y, h)], np.int32)],
            1.0,
        )
        o *= 1 - rng.uniform(0.2, 0.4) * cv2.GaussianBlur(s, (0, 0), 6)[..., None]
    if rng.random() < 0.4 * dureza:  # reflejo
        yy, xx = np.mgrid[0:h, 0:w]
        r2 = ((xx - rng.uniform(0, w)) / (0.35 * w)) ** 2 + (
            (yy - rng.uniform(0, 0.5) * h) / (0.4 * h)
        ) ** 2
        o += rng.uniform(0.08, 0.2) * np.exp(-r2)[..., None]
    o = np.ascontiguousarray(np.clip(o * 255, 0, 255), np.float32)
    for _ in range(rng.integers(0, 2 + int(dureza))):  # postes o barandillas delante
        x, c = int(rng.integers(0, w)), rng.uniform(30, 220, 3).tolist()
        cv2.line(
            o,
            (x, h),
            (x + int(rng.integers(-30, 30)), int(h * rng.uniform(0.3, 0.8))),
            c,
            int(rng.integers(5, 16)),
        )
    o = cv2.GaussianBlur(o, (0, 0), rng.uniform(0.4, 0.6 + 0.4 * dureza))
    o += rng.standard_normal(o.shape).astype(np.float32) * rng.uniform(
        0.5, 2.0 * dureza
    )
    ok, b = cv2.imencode(
        ".jpg", np.clip(o, 0, 255).astype(np.uint8), [1, int(rng.integers(70, 93))]
    )
    return cv2.imdecode(b, 1)


def deformar_real(rng, real, dureza):
    """El mismo campo real visto desde OTRA cámara cercana (el suelo es plano: el cambio es
    exacto).
    """
    L, W, c0 = real["L"], real["W"], real["cam"]
    q0 = c0["q"]
    for _ in range(4000):
        q = q0.copy()
        q[:2] += rng.normal(0, 2.5 * dureza, 2)
        q[2] *= np.exp(rng.uniform(-0.2, 0.5) * dureza)
        optica = c0["optica"] if rng.random() < 0.5 else "plana"
        w, h = (c0["w"], c0["h"]) if optica == "cilindrica" else (1920, 1080)
        q[3] += rng.normal(0, 0.08 * dureza)
        q[4] = (
            np.arctan2(q[2], W * 0.55) + rng.uniform(0, 0.1)
            if optica == "plana"
            else q[4] + rng.normal(0, 0.02)
        )
        q[5] += rng.normal(0, 0.015 * dureza)
        q[6] = (
            q[6] * np.exp(rng.normal(0, 0.07))
            if optica == c0["optica"]
            else w * rng.uniform(0.5, 0.8)
        )
        q[7] = q[7] if optica == c0["optica"] else rng.uniform(-0.03, 0.03) * dureza
        cam = dict(q=q, optica=optica, w=w, h=h)
        if not _visible(cam, L, W):
            continue
        u, v = np.meshgrid(
            np.linspace(0, w, 24), np.linspace(h / 2, h, 10)
        )  # ¿hay foto debajo de casi todo?
        s = proyectar(
            c0, np.nan_to_num(a_suelo(cam, np.c_[u.ravel(), v.ravel()]), nan=1e5)
        )
        with np.errstate(invalid="ignore"):
            if ((s >= 0) & (s < [c0["w"], c0["h"]])).all(1).mean() < 0.6:
                continue
        g = _suelo_imagen(cam)
        p = proyectar(c0, np.nan_to_num(g.reshape(-1, 2), nan=1e5)).reshape(h, w, 2)
        fuera = ~np.isfinite(g).all(2) | (
            np.abs(np.nan_to_num(g, nan=1e5) - [L / 2, W / 2]) > [L, W]
        ).any(2)
        o = cv2.remap(
            real["img"],
            np.nan_to_num(p[..., 0], nan=-9).astype(np.float32),
            np.nan_to_num(p[..., 1], nan=-9).astype(np.float32),
            cv2.INTER_AREA,
            borderValue=(90, 110, 100),
        ).astype(np.float32)
        cielo, _ = _fondo_cielo(rng, cam, g)
        # solo los puntos con verdad fiable que además existían en la foto original
        px = proyectar(cam, real["m"])
        ok = np.isfinite(px).all(1) & (px >= 0).all(1) & (px < [w, h]).all(1)
        if ok.sum() < 50:
            continue
        return dict(
            img=np.where(fuera[..., None], cielo, o),
            cam=cam,
            L=L,
            W=W,
            px=px[ok],
            m=real["m"][ok],
            dims=real["dims"],
            tol=real["tol"],
            modalidad=real["modalidad"],
            marcas=real.get("marcas"),
        )
    raise RuntimeError("no sale una deformación válida")


def inventar_campo(rng, mod, dureza, optica):
    L, W = (
        (rng.uniform(92, 108), rng.uniform(56, 70))
        if mod == "F11"
        else (rng.uniform(52, 65), rng.uniform(33, 44))
    )
    m = {}
    if mod == "F7":
        m = [
            {},
            dict(area=(24.0, 11.0), chica=(12.0, 4.0)),
            dict(fj=None),
            dict(fj=None, arco=None),
        ][rng.integers(4)]
    cam = _sortear(rng, L, W, dureza, optica)
    g = malla(L, W)
    px = proyectar(cam, g)
    ok = np.isfinite(px).all(1) & (px >= 0).all(1) & (px < [cam["w"], cam["h"]]).all(1)
    img = pintar_campo(rng, cam, mod, L, W, m, dureza)
    return dict(
        img=img,
        cam=cam,
        L=L,
        W=W,
        px=px[ok],
        m=g[ok],
        dims=np.array([L, W]),
        tol=np.array([0.5, 0.5]),
        modalidad=mod,
        marcas=m,
    )


def negativo(rng, tipo, reales):
    """Imágenes sin un campo calibrable: aquí lo correcto es decir «no lo sé»."""
    mod = ["F11", "F7"][rng.integers(2)]
    if tipo == "pradera":  # césped sin una sola marca
        cam = _sortear(rng, 100, 64, 1.0, "plana")
        img = pintar_campo(rng, cam, mod, 100, 64, None, 1.0, con_marcas=False)
    elif tipo == "pistas":  # suelo verde con pistas que no son de fútbol
        cam = _sortear(rng, 60, 40, 1.0, "plana")
        img = pintar_campo(rng, cam, mod, 60, 40, None, 1.0, con_marcas=False)
        for x0 in (4, 22, 40):
            pista = (
                [(0, 0), (11, 0), (11, 24), (0, 24), (0, 0)],
                [(0, 12), (11, 12)],
                [(1.4, 0), (1.4, 24)],
                [(9.6, 0), (9.6, 24)],
                [(1.4, 5.5), (9.6, 5.5)],
                [(1.4, 18.5), (9.6, 18.5)],
            )
            for p in pista:
                a = np.array(p, float)
                d = np.vstack(
                    [
                        a[i] + np.linspace(0, 1, 40)[:, None] * (a[i + 1] - a[i])
                        for i in range(len(a) - 1)
                    ]
                )
                q = proyectar(cam, d + [x0, 8])
                if np.isfinite(q).all() and np.abs(q).max() < 3e4:
                    cv2.polylines(
                        img,
                        [np.round(q).astype(np.int32)],
                        False,
                        (235, 235, 235),
                        2,
                        cv2.LINE_AA,
                    )
    else:  # grada, árboles y edificios de una foto real
        r = reales[rng.integers(len(reales))]
        alto = np.nanmin(proyectar(r["cam"], malla(r["L"], r["W"]))[:, 1])
        img = cv2.resize(r["img"][: max(120, int(alto) - 6)], (1920, 800)).astype(
            np.float32
        )
    return dict(img=img, modalidad=mod, negativo=True)


# ---------------------------------------------------------------- puntuación
def _cae(x, *escalas):
    """1 en 0 y baja suave; varias escalas para que siga habiendo señal lejos de la solución."""
    return (
        float(np.mean([1 / (1 + (x / e) ** 2) for e in escalas]))
        if np.isfinite(x)
        else 0.0
    )


def medir(caso, r):
    """Errores en metros sobre la malla visible, con la mejor de las orientaciones (el campo es
    simétrico).
    """
    if r is None or r.largo is None:
        return dict(med=np.inf, p90=np.inf, dim=np.inf)
    g = np.asarray(r.pixel_a_metros(caso["px"]), float)
    c = np.array([caso["L"], caso["W"]]) / 2
    d = g - np.array([r.largo, r.ancho]) / 2
    e = []
    for s in (1, -1):
        v = np.linalg.norm(s * d - (caso["m"] - c), axis=1)
        v = np.where(np.isfinite(v), v, 99.0)
        e.append((float(np.median(v)), float(np.percentile(v, 90))))
    med, p90 = min(e)
    dim = np.maximum(
        np.abs(np.array([r.largo, r.ancho]) - caso["dims"]) - caso["tol"], 0
    )
    return dict(med=med, p90=p90, dim=float(dim.mean()))


def _rejilla_verdad(png, caso, destino):
    """Añade al PNG de la pipeline las marcas VERDADERAS en cian y los números del caso."""
    o = cv2.imread(str(png)) if Path(png).exists() else caso["img"].copy()
    if "cam" in caso:
        e = o.shape[1] / caso["cam"]["w"]
        for p in marcas(caso["modalidad"], caso["L"], caso["W"], caso.get("marcas")):
            d = np.vstack(
                [
                    a + np.linspace(0, 1, 60)[:, None] * (b - a)
                    for a, b in zip(p[:-1], p[1:])
                ]
            )
            for x, y in proyectar(caso["cam"], d) * e:
                if np.isfinite(x + y) and 0 <= x < o.shape[1] and 0 <= y < o.shape[0]:
                    cv2.circle(o, (int(x), int(y)), 1, (255, 255, 0), -1)
    cv2.putText(o, caso["pie"], (8, o.shape[0] - 12), 0, 0.8, (0, 0, 0), 5, cv2.LINE_AA)
    cv2.putText(
        o, caso["pie"], (8, o.shape[0] - 12), 0, 0.8, (255, 255, 0), 2, cv2.LINE_AA
    )
    cv2.imwrite(str(destino), o)


def _fin(*_):
    raise TimeoutError(f"más de {LIMITE_S} s")


def correr(caso):
    """Un caso en su proceso. Devuelve la fila de resultados."""
    cv2.setNumThreads(1)
    from src.homografia_auto import calibrar

    png = Path(caso["png"])
    png.unlink(missing_ok=True)
    r, error, t = None, "", time.process_time()
    signal.signal(signal.SIGALRM, _fin)
    signal.alarm(LIMITE_S)
    try:
        r = calibrar(caso["img"].copy(), caso["modalidad"], png=png)
    except Exception as e:  # la pipeline no puede tumbar el banco
        error = f"{type(e).__name__}: {e} @ {traceback.format_exc().splitlines()[-2].strip()[:120]}"
    finally:
        signal.alarm(0)
    cpu = time.process_time() - t
    conf = float(np.clip(np.nan_to_num(r.confianza), 0, 1)) if r is not None else 0.0
    f = dict(
        caso=caso["nombre"],
        grupo=caso["grupo"],
        modalidad=caso["modalidad"],
        conf=conf,
        cpu=cpu,
        error=error,
    )
    if caso.get("negativo"):
        f.update(buena=False, s_conf=(1 - conf) ** 2 if not error else 0.0)
        caso["pie"] = f"NEGATIVO: lo correcto es confianza baja. conf={conf:.2f}"
    else:
        m = medir(caso, r)
        buena = m["med"] < 1.0 and m["p90"] < 3.0
        f.update(
            m,
            buena=bool(buena),
            s_geo=0.6 * _cae(m["med"], 0.5, 3) + 0.4 * _cae(m["p90"], 1.5, 8),
            s_dim=_cae(m["dim"], 1.5, 5),
            s_conf=1 - (conf - buena) ** 2,
        )
        f.update(largo=getattr(r, "largo", None), ancho=getattr(r, "ancho", None))
        f.update(largo_real=float(caso["dims"][0]), ancho_real=float(caso["dims"][1]))
        caso["pie"] = (
            f"{caso['nombre']} {caso['modalidad']}: error {m['med']:.2f} m (P90 {m['p90']:.2f}) "
            f"conf={conf:.2f}  cian=VERDAD {caso['dims'][0]:.1f}x{caso['dims'][1]:.1f}"
        )
    f["png"] = str(png)
    _rejilla_verdad(png, caso, png)
    return f


def puntuar(filas) -> tuple[float, dict]:
    """0-100: 40 campos reales, 35 sintéticos, 10 dimensiones, 15 confianza; menos el exceso de
    tiempo.
    """

    def media(v):
        return float(np.mean(v)) if len(v) else 0.0

    pos = [f for f in filas if "s_geo" in f]
    grupos = sorted({f["grupo"] for f in pos if f["grupo"].startswith("real")})
    real = media(
        [media([f["s_geo"] for f in pos if f["grupo"] == g]) for g in grupos]
    )  # cada CAMPO pesa igual
    sint = media([f["s_geo"] for f in pos if not f["grupo"].startswith("real")])
    neg = media([f["s_conf"] for f in filas if "s_geo" not in f])
    conf = 0.5 * media([f["s_conf"] for f in pos]) + 0.5 * neg
    lento = media([min(max(f["cpu"] - CPU_GRATIS_S, 0) / 60, 1) for f in filas])
    p = dict(
        real=40 * real,
        sint=35 * sint,
        dim=10 * media([f["s_dim"] for f in pos]),
        conf=15 * conf,
    )
    p["tiempo"] = -5 * lento
    return sum(p.values()), p


def evaluar(casos, salida: Path, procesos: int = 10) -> tuple[float, dict, list[dict]]:
    salida.mkdir(parents=True, exist_ok=True)
    for c in casos:
        c["png"] = str(salida / f"{c['nombre']}.png")
    with ProcessPoolExecutor(min(procesos, max(1, (os.cpu_count() or 4) - 2))) as ex:
        filas = list(ex.map(correr, casos))
    score, partes = puntuar(filas)
    return score, partes, filas


def _crear(a):
    """Un caso sintético a partir de su receta (tipo, dato, nombre, n.º, semilla, dureza,
    reales).
    """
    cv2.setNumThreads(1)
    tipo, dato, nombre, n, semilla, dureza, reales = a
    rng = np.random.default_rng([semilla, n])
    if tipo == "deformado":
        c = deformar_real(rng, reales[rng.integers(len(reales))], dureza)
    elif tipo == "inventado":
        c = inventar_campo(rng, dato[0], dureza, dato[1])
    else:
        c = negativo(rng, dato, reales)
    c["img"] = ensuciar(np.random.default_rng([semilla, n, 7]), c["img"], dureza)
    return dict(c, nombre=nombre, grupo="negativo" if tipo == "negativo" else "sint")


def casos_de(reales, plan, semilla, dureza) -> list[dict]:
    """plan: {deformados: n, f11: n, f7: n, negativos: [tipos]}."""
    casos = [
        dict(r, nombre="real_" + Path(r["imagen"]).stem, grupo=f"real_{r['campo']}")
        for r in reales
    ]
    campos = sorted({r["campo"] for r in reales})
    rec = []
    for i in range(plan["deformados"]):
        c = campos[i % len(campos)]
        rec.append(
            (
                "deformado",
                None,
                f"deformado_{i}",
                [r for r in reales if r["campo"] == c],
            )
        )
    for mod in ("F11", "F7"):
        for i in range(plan[mod.lower()]):
            rec.append(
                (
                    "inventado",
                    (mod, "cilindrica" if i % 3 == 2 else "plana"),
                    f"inventado_{mod}_{i}",
                    [],
                )
            )
    for i, t in enumerate(plan["negativos"]):
        rec.append(
            ("negativo", t, f"negativo_{i}_{t}", reales if t == "entorno" else [])
        )
    with ProcessPoolExecutor(max(1, (os.cpu_count() or 4) - 2)) as ex:
        tareas = [
            (t, d, nom, n, semilla, dureza, rs) for n, (t, d, nom, rs) in enumerate(rec)
        ]
        return casos + list(ex.map(_crear, tareas))


def tabla(filas) -> str:
    sal = [
        f"{'caso':24s}{'mod':5s}{'med m':>7s}{'P90 m':>7s}{'L×W':>13s}"
        f"{'real':>13s}{'conf':>6s}{'CPU s':>7s}"
    ]
    for f in filas:
        a = f"{f['caso']:24s}{f['modalidad']:5s}"
        if "med" in f:
            dim = f"{f['largo']:.1f}×{f['ancho']:.1f}" if f["largo"] else "-"
            a += f"{f['med']:7.2f}{f['p90']:7.2f}{dim:>13s}"
            a += f"{f['largo_real']:8.1f}×{f['ancho_real']:.1f}"
        else:
            a += f"{'(sin campo: confianza baja)':>40s}"
        sal.append(
            a
            + f"{f['conf']:6.2f}{f['cpu']:7.0f}"
            + ("" if not f["error"] else f"  ERROR {f['error']}")
        )
    return "\n".join(sal)


def mosaico(filas, destino: Path, n: int = 6):
    """Los n peores en una sola imagen."""
    peores = sorted(filas, key=lambda f: f.get("s_geo", f["s_conf"]))[:n]
    ims = [
        cv2.resize(cv2.imread(f["png"]), (960, 480), interpolation=cv2.INTER_AREA)
        for f in peores
    ]
    while len(ims) % 2:
        ims.append(np.zeros_like(ims[0]))
    cv2.imwrite(
        str(destino),
        np.vstack(
            [np.hstack(ims[i : i + 2]) for i in range(0, len(ims), 2)]  # noqa: E203
        ),  # noqa: E203
    )
