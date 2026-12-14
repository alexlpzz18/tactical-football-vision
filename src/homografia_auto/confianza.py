"""¿Es buena la solución? Mide apoyo real en la imagen y lo pasa a una probabilidad [0, 1]."""

import numpy as np

from src.homografia_auto import ajuste, camara, modelo

# Logística: término independiente, apoyo, raya explicada, marcas de escala, ventaja sobre la
# 2.ª solución. Las condiciones necesarias de abajo ya hunden las soluciones malas (logit < -4);
# el término independiente solo decide cuánto se fía de una que las cumple todas.
PESOS = np.array([-8.0, 6.0, 4.0, 3.0, 3.0])
# Cámara rasante: por debajo de esta altura (m) el campo se ve casi de canto y un píxel del fondo
# abarca metros, así que no se puede prometer < 1 m. Es también la firma de la búsqueda que aplasta
# el campo contra el horizonte (cámara a 1-2 m). Cada metro por debajo resta H_PESO al logit.
H_MINIMA = 3.5
H_PESO = 4.0
# Condiciones necesarias de calibración fiable (< 1 m): apoyo suficiente, rayas explicadas,
# al menos 2 marcas de escala apoyadas, campo sobre el césped y apoyo repartido en ambos ejes.
APOYO_MINIMO = 0.45
APOYO_PESO = 15.0
EXPLICADA_MINIMA = 0.45
EXPLICADA_PESO = 10.0
ESCALA_MINIMA = 2 / 3
# Una marca de escala cuenta como apoyada con el 40 % de su contorno visto: las del fondo se ven
# finas y a trozos, y 2/5 de un área o un círculo ya fijan su tamaño.
ESCALA_APOYO = 0.4
ESCALA_PESO = 6.0
HIERBA_MINIMA = 0.75
HIERBA_PESO = 8.0
REPARTO_MINIMO = 0.50
REPARTO_PESO = 8.0


def medir(sols: list[ajuste.Solucion], e: ajuste.Escena) -> dict:
    s = sols[0]
    pols_dict = modelo.marcas(s.regla, s.largo, s.ancho, incluir_opcionales=False)
    dims = np.array([s.largo, s.ancho])
    marcas = {}
    vis_xy, sup_xy = [], []
    for k, (t, p, _c, _n, hay) in ajuste.enganchar(s, e, 4).items():
        marcas[k] = (float(hay.mean()), len(p))
        xy = ajuste._por_parametro(pols_dict[k], t) / dims
        vis_xy.append(xy)
        if hay.any():
            sup_xy.append(xy[hay])
    n = sum(v[1] for v in marcas.values())
    apoyo = sum(a * m for a, m in marcas.values()) / max(n, 1)
    explicada = 1 - ajuste.coste_inverso_regla(
        s.q, s.regla, s.largo, s.ancho, e, s.optica, 0.004 * e.w
    )
    escala = sum(
        a > ESCALA_APOYO
        for k, (a, m) in marcas.items()
        if m > 20 and modelo.tipo_marca(k) in ("circulo", "area", "arco")
    )
    # Una rival con la cámara rasante es la firma de la búsqueda aplastada (ver H_MINIMA): no es
    # una alternativa creíble y no debe restar ventaja a una solución con la cámara plausible.
    otras = [
        o
        for o in sols[1:]
        if _distinta(s, o) and (o.q[2] >= H_MINIMA or s.q[2] < H_MINIMA)
    ]
    ventaja = min((otras[0].coste - s.coste) / 0.3, 1.0) if otras else 1.0
    v_all = np.vstack(vis_xy) if vis_xy else np.empty((0, 2))
    s_all = np.vstack(sup_xy) if sup_xy else np.empty((0, 2))
    if len(v_all) >= 10 and len(s_all) >= 10:
        v_span = np.percentile(v_all, 90, axis=0) - np.percentile(v_all, 10, axis=0)
        s_span = np.percentile(s_all, 90, axis=0) - np.percentile(s_all, 10, axis=0)
        reparto = float(np.minimum(s_span / np.maximum(v_span, 0.15), 1.0).min())
    else:
        reparto = 0.0
    p_h = camara.proyectar(s.q, ajuste._U * dims, s.optica, e.w, e.h)
    dm, m_px = ajuste._dentro(p_h, e)
    hierba = float(
        ((e.cesped[m_px[:, 1], m_px[:, 0]] > 0) & dm).sum() / max(int(dm.sum()), 1)
    )
    return dict(
        apoyo=apoyo,
        explicada=explicada,
        escala=min(escala, 3) / 3,
        ventaja=ventaja,
        altura=float(s.q[2]),
        hierba=hierba,
        reparto=reparto,
        marcas=marcas,
    )


def _distinta(a, b) -> bool:
    return bool(np.abs(a.q[:2] - b.q[:2]).max() > 5 or abs(a.largo - b.largo) > 5)


def probabilidad(m: dict) -> float:
    x = PESOS @ [1.0, m["apoyo"], m["explicada"], m["escala"], m["ventaja"]]
    x += H_PESO * min(m.get("altura", H_MINIMA) - H_MINIMA, 0.0)
    x += APOYO_PESO * min(m.get("apoyo", APOYO_MINIMO) - APOYO_MINIMO, 0.0)
    x += EXPLICADA_PESO * min(
        m.get("explicada", EXPLICADA_MINIMA) - EXPLICADA_MINIMA, 0.0
    )
    x += ESCALA_PESO * min(m.get("escala", ESCALA_MINIMA) - ESCALA_MINIMA, 0.0)
    x += HIERBA_PESO * min(m.get("hierba", HIERBA_MINIMA) - HIERBA_MINIMA, 0.0)
    x += REPARTO_PESO * min(m.get("reparto", REPARTO_MINIMO) - REPARTO_MINIMO, 0.0)
    return float(1 / (1 + np.exp(-np.clip(x, -40.0, 40.0))))
