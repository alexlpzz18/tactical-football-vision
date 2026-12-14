"""PNG de depuración: rayas detectadas (amarillo), campo proyectado (rojo = sin apoyo, verde =
con apoyo).
"""

import cv2
import numpy as np

from src.homografia_auto import ajuste, camara


def dibujar(
    img, rayas, cesped, s, medidas, confianza, e, rayas_todas=None
) -> np.ndarray:
    o = (img * 0.55).astype(np.uint8)
    cont, _ = cv2.findContours(cesped, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(o, cont, -1, (255, 120, 0), 1)
    if rayas_todas is not None:
        o[cv2.dilate(rayas_todas, np.ones((2, 2), np.uint8)) > 0] = (160, 80, 180)
    o[cv2.dilate(rayas, np.ones((2, 2), np.uint8)) > 0] = (0, 255, 255)
    txt = "SIN SOLUCION"
    if s is not None:
        for x in np.arange(0, s.largo + 0.1, s.largo / 10):
            _linea(o, s, [(x, 0), (x, s.ancho)], e, (160, 160, 160))
        for y in np.arange(0, s.ancho + 0.1, s.ancho / 6):
            _linea(o, s, [(0, y), (s.largo, y)], e, (160, 160, 160))
        for k, (_t, p, _c, _n, hay) in ajuste.enganchar(s, e, 4, 200).items():
            for (x, y), h in zip(p.astype(int), hay):
                cv2.circle(
                    o, (int(x), int(y)), 2, (0, 220, 0) if h else (0, 0, 255), -1
                )
            x, y = p[len(p) // 2].astype(int)
            cv2.putText(
                o, k, (int(x), int(y) - 4), 0, 0.4, (255, 255, 255), 1, cv2.LINE_AA
            )
        txt = f"{s.optica} {s.largo:.1f}x{s.ancho:.1f} m"
        aw, ad = s.regla.area
        txt += (
            f"  area ({aw:.1f}, {ad:.1f})  h={s.q[2]:.1f} f={s.q[6]:.0f} k={s.q[7]:.2f}"
        )
        txt += "  " + " ".join(
            f"{k}={v:.2f}" for k, v in medidas.items() if not isinstance(v, dict)
        )
    cv2.rectangle(o, (0, 0), (o.shape[1], 24), (0, 0, 0), -1)
    cv2.putText(
        o,
        f"conf={confianza:.2f}  {txt}",
        (6, 17),
        0,
        0.5,
        (255, 255, 255),
        1,
        cv2.LINE_AA,
    )
    return o


def _linea(o, s, extremos, e, color):
    a, b = np.array(extremos, float)
    p = camara.proyectar(
        s.q, a + np.linspace(0, 1, 60)[:, None] * (b - a), s.optica, e.w, e.h
    )
    for u, v in zip(p[:-1], p[1:]):
        if (
            np.isfinite([u, v]).all()
            and np.abs([u, v]).max() < 1e4
            and np.linalg.norm(u - v) < e.w / 3
        ):
            cv2.line(
                o,
                tuple(int(i) for i in u),
                tuple(int(i) for i in v),
                color,
                1,
                cv2.LINE_AA,
            )
