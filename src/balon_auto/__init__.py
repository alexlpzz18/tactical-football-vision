"""Balón automático en un vídeo de cámara fija, sin entrenar nada: movimiento + física.

    from src.balon_auto import rastrear
    balon = rastrear(frames, calibracion, personas, fps)   # {frame: (x, y)}; sin balón, no está

- `frames`: iterable de imágenes BGR CONSECUTIVAS (solo se guardan tres a la vez).
- `calibracion`: la de `src.homografia_auto.calibrar`; limita la búsqueda al volumen de juego.
- `personas`: {frame: cajas N×4 (x1, y1, x2, y2)}; vale con que haya cajas cada pocos frames.
"""

from collections.abc import Iterable
from dataclasses import replace

import numpy as np

from src.balon_auto import campo, movimiento, trayectoria
from src.balon_auto.parametros import ANCHO_REF, FPS_REF, Parametros

DESFASE_PERSONAS = 3  # frames a los que se sigue usando una caja


def _cajas(personas: dict, t: int) -> np.ndarray:
    cerca = [k for k in range(t - DESFASE_PERSONAS, t + DESFASE_PERSONAS + 1)]
    cerca = [k for k in cerca if k in personas]
    if not cerca:
        return np.zeros((0, 4))
    return np.asarray(personas[min(cerca, key=lambda k: abs(k - t))], float).reshape(
        -1, 4
    )


def _pegado(tr: list, todas: dict, vuelta: float, p: Parametros, fps: float) -> bool:
    """¿El tramo se mueve CON una persona? Un pie, un brazo o una cabeza guardan una posición
    casi fija respecto a la caja de su dueño; el balón, aunque vaya pegado al pie, no.
    """
    rel, d_max, en_caja = [], 0.0, 0
    for t, x, y in tr:
        c = todas.get(int(t), np.zeros((0, 4)))
        if not len(c):
            # Un frame suelto sin cajas (el detector parpadea) no dice nada del tramo.
            continue
        q = np.array([x, y]) / vuelta
        en_caja += int(campo.en_persona(q.reshape(1, 2), c)[0])
        cx, al = (c[:, 0] + c[:, 2]) / 2, c[:, 3] - c[:, 1]
        d = np.hypot(q[0] - cx, q[1] - c[:, 3]) / al
        j = d.argmin()
        if d[j] > p.pegado_sombra_dist:
            return False
        d_max = max(d_max, float(d[j]))
        rel.append([(q[0] - cx[j]) / al[j], (q[1] - c[j, 3]) / al[j]])
    if len(rel) < p.pegado_cobertura * len(tr):
        return False
    if len(rel) < 2:
        return d_max <= 1.0
    if en_caja < p.pegado_en_caja_min * len(rel):
        lim = p.pegado_exterior_max
    else:
        lim = p.pegado_max if d_max <= 1.0 else p.pegado_sombra_max
    rel = np.asarray(rel)
    sd = np.std(rel, 0)
    # Movimiento RESPECTO a la caja: la pierna va y viene en horizontal; el balón que el
    # jugador empuja se separa también en profundidad (vertical) y a más velocidad.
    paso = np.median(np.hypot(*np.diff(rel, axis=0).T)) * fps / FPS_REF
    libre = sd[1] >= p.pegado_libre_sd_y and paso >= p.pegado_libre_v
    return bool(np.hypot(*sd) < lim) and not libre


def _sobre_cuerpo(tr: list, P: dict, encima: dict) -> float:
    """Fracción de puntos del tramo que caen en la cabeza o el torso de alguien."""
    n = 0
    for t, x, y in tr:
        k = P[int(t)]
        n += bool(encima[int(t)][np.hypot(k[:, 0] - x, k[:, 1] - y).argmin()])
    return n / len(tr)


def rastrear(
    frames: Iterable[np.ndarray],
    calibracion=None,
    personas: dict | None = None,
    fps: float = FPS_REF,
    p: Parametros = Parametros(),
) -> dict[int, tuple[float, float]]:
    """Posición del balón por frame, en píxeles de la imagen. Donde no lo ve claro, calla."""
    zona = campo.zona_de_juego(calibracion, p) if calibracion is not None else None
    mapa_esc = campo.mapa_escala(calibracion, p)
    P, castigo, todas, encima, en_caja, fuera = {}, {}, {}, {}, {}, {}
    P_junto, sobre_j = {}, {}
    escala, a, b, n_frames, dif_ini, dif_fin = 1.0, None, None, 0, None, None
    for t, c in enumerate(frames):
        n_frames = t + 1
        if t == 1:
            dif_ini = movimiento.diferencia_par(b, c)
        if a is not None:
            escala = ANCHO_REF / c.shape[1]
            esc_v = escala * fps / FPS_REF  # a velocidades de referencia
            cajas = todas[t - 1] = _cajas(personas or {}, t - 1)
            k, kj = movimiento.candidatos(
                movimiento.diferencia(a, b, c), zona, p, con_nucleos=True, cajas=cajas
            )
            sobre = campo.sobre_persona(k[:, :2], cajas)
            mal = p.persona * sobre
            # Junto a un cuerpo, el anillo se llena de piernas que se mueven: el percentil 90
            # mide la pierna, no el fondo. Ahí el aislamiento se mide contra la mediana; la
            # trayectoria (velocidad, alejamiento) es la que separa el balón del pie.
            cerca = campo.junto_a_persona(k[:, :2], cajas)
            k[cerca, 3] = np.maximum(k[cerca, 3], p.junto_mediana * k[cerca, 4])
            fuera_t = (
                campo.fuera_del_campo(calibracion, k[:, :2])
                if calibracion is not None and len(k)
                else np.zeros(len(k), bool)
            )
            if len(k):
                mal = mal + p.fuera * fuera_t
            en_caja[t - 1] = campo.en_persona(k[:, :2], cajas)
            fuera[t - 1] = fuera_t
            esc_k = campo.factores_escala(mapa_esc, k[:, :2], fuera_t, p)
            fis_k = campo.columnas_fisicas(calibracion, mapa_esc, k[:, :2], fuera_t)
            k = np.column_stack([k, esc_k, fis_k]) if len(k) else np.zeros((0, 14))
            k[:, :2] *= esc_v
            P[t - 1], castigo[t - 1], encima[t - 1] = k, mal, sobre
            kj = kj[campo.junto_a_persona(kj[:, :2], cajas)] if len(kj) else kj
            if len(kj):
                sobre_jt = campo.sobre_persona(kj[:, :2], cajas)
                fuera_j = (
                    campo.fuera_del_campo(calibracion, kj[:, :2])
                    if calibracion is not None
                    else np.zeros(len(kj), bool)
                )
                esc_j = campo.factores_escala(mapa_esc, kj[:, :2], fuera_j, p)
                fis_j = campo.columnas_fisicas(
                    calibracion, mapa_esc, kj[:, :2], fuera_j
                )
                kj = np.column_stack([kj, esc_j, fis_j])
                kj[:, :2] *= esc_v
            else:
                sobre_jt = np.zeros(0, bool)
            P_junto[t - 1], sobre_j[t - 1] = kj, sobre_jt
        a, b = b, c
    if a is not None and b is not None:
        dif_fin = movimiento.diferencia_par(a, b)
    tramos = trayectoria.cribar(trayectoria.seguir(P, castigo, p, fps), p, P)
    # Una pista que la criba tira ha ocupado sus frames en la programación dinámica y ha podido
    # tapar al balón: se repite la búsqueda en los frames que quedan libres.
    ocup = {ti for tr in tramos for ti in range(int(tr[0][0]), int(tr[-1][0]) + 1)}
    libres = {t: v for t, v in P.items() if t not in ocup}
    if len(libres) < len(P):
        nuevos = trayectoria.cribar(trayectoria.seguir(libres, castigo, p, fps), p, P)
        tramos = sorted(tramos + nuevos, key=lambda tr: tr[0][0])
    vuelta = escala * fps / FPS_REF
    # Solo se sospecha de un tramo que vive sobre cabezas o torsos: el balón conducido va
    # pegado a la caja de su dueño, pero a sus pies, no encima.
    tramos = [
        tr
        for tr in tramos
        if _sobre_cuerpo(tr, P, encima) < p.encima_min
        or not _pegado(tr, todas, vuelta, p, fps)
    ]
    ext1 = trayectoria.extender(tramos, P, p)
    if calibracion is not None:
        vivas = [
            not campo.fuera_del_campo(calibracion, np.array(tr)[:, 1:] / vuelta).all()
            for tr in ext1
        ]
        tramos = [tr for tr, ok in zip(tramos, vivas) if ok]
        ext1 = [tr for tr, ok in zip(ext1, vivas) if ok]
    ocupados = {ti for tr in ext1 for ti in range(int(tr[0][0]), int(tr[-1][0]) + 1)}
    tams = [
        P[int(t)][int(np.hypot(P[int(t)][:, 0] - x, P[int(t)][:, 1] - y).argmin()), 5]
        for tr in tramos
        for t, x, y in tr
    ]
    tam_balon = float(np.median(tams)) if tams else p.p2_tam_ref
    P2, cast2, caja2, fuera2 = {}, {}, {}, {}
    for t, k in P.items():
        if t in ocupados or not len(k):
            continue
        m = (
            (k[:, 5] <= 1.35 * tam_balon)
            & (k[:, 5] >= p.tam_rel_min * tam_balon)
            & (k[:, 6] <= 1.7)
        )
        if m.any():
            P2[t] = k[m]
            cast2[t] = p.persona * en_caja[t][m] + (3.0 * p.fuera) * fuera[t][m]
            caja2[t] = en_caja[t][m]
            fuera2[t] = fuera[t][m]
    p2 = replace(
        p,
        inicio=p.p2_inicio,
        aislamiento_neutro=p.p2_aislamiento,
        lento=p.p2_lento,
        v_neta=p.p2_v_neta,
    )
    extra = [
        tr
        for tr in trayectoria.seguir(P2, cast2, p2, fps)
        if trayectoria.confiable(
            tr,
            P2,
            caja2,
            fuera2,
            tam_balon,
            p,
            continua=trayectoria.nace_tras_confirmada(tr, ext1, P, p, fps),
        )
    ]
    tramos = trayectoria.extender(
        sorted(tramos + extra, key=lambda tr: tr[0][0]),
        P,
        p,
        P_junto,
        sobre_j,
    )
    tramos = trayectoria.empalmar(tramos, P, p, tam_balon, encima, P_junto)
    tramos = trayectoria.extender_bordes(
        tramos, n_frames, dif_ini, dif_fin, zona, vuelta, escala, P, p
    )
    tramos = trayectoria.sostener(tramos, n_frames, p)
    # Con el juego parado, lo que se mueve suele ser el pie o la sombra de alguien: una pista
    # que conserva su posición respecto a la caja de una persona durante TODO su recorrido es
    # parte de esa persona, esté donde esté de su cuerpo.
    tramos = trayectoria.separar_giros(tramos, p)
    tramos = [tr for tr in tramos if not _pegado(tr, todas, vuelta, p, fps)]
    tramos = trayectoria.rescatar_huecos(
        tramos,
        P,
        en_caja,
        fuera,
        encima,
        tam_balon,
        p,
        lambda tr: _pegado(tr, todas, vuelta, p, fps),
    )
    if calibracion is not None:
        tramos = trayectoria.puerta_fisica(
            tramos,
            p,
            fps,
            lambda xy: campo.metros(calibracion, np.asarray(xy, float) / vuelta),
            lambda xy: campo.fuera_del_campo(
                calibracion, np.asarray(xy, float) / vuelta
            ),
            lambda xy: campo.escala_local(mapa_esc, np.asarray(xy, float) / vuelta)
            * p.escala_ref
            * fps
            / FPS_REF,
        )
    return {
        t: (x / vuelta, y / vuelta)
        for t, (x, y) in trayectoria.rellenar(tramos).items()
        if campo.en_zona(zona, x / vuelta, y / vuelta)
    }
