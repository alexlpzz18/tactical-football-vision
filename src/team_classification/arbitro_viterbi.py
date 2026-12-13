"""El ÁRBITRO como seguimiento de UN único objeto (flag `arbitro.viterbi`, apagado por defecto).

docs/diagnostico_23oct_c.md. Por qué así y no por identidad: el árbitro se parte en ~10 identidades
y se mezcla con jugadores en los cruces (22-oct f), y toda regla que decide sobre la IDENTIDAD lo
reparte. Pero hay exactamente UN árbitro en el campo y su chaleco SÍ se ve por fila cuando se mira
sin la máscara anti-césped (AUC 0,85-0,90, 23-oct a). Así que se le busca como lo que es: un objeto
que se mueve de forma continua y viste de verde flúor.

- **Emisión** de cada detección: log de la razón de verosimilitud de su puntuación de chaleco
  (fracción del torso en la banda), con un modelo por bins estimado en la ventana del GT.
- **Transición**: continuidad de movimiento en metros (predicción a velocidad constante, ≤ 8 m/s),
  saltando frames si hace falta (hueco ≤ 2,5 s), más un estado «no visible».
- **Una sola pista** por partido: la de máxima verosimilitud (Viterbi).

Las filas de la pista pasan a `otro` (no cuentan para los equipos). En la variante «sustituye»,
además, las identidades del tercer grupo que NO están en la pista vuelven al voto de color por
observación.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class ParametrosArbitroViterbi:
    activo: bool = False
    variante: str = "sustituye"  # o «anade»
    modelo_emision: str = ""  # JSON con los bins y el log LR de cada bin
    v_max_m_s: float = 8.0
    holgura_m: float = 0.5
    sigma0_m: float = 0.5
    sigma_m_s: float = 1.0
    hueco_max_s: float = 2.5
    coste_frame_saltado: float = 1.0
    coste_no_visible: float = 1.0
    coste_readquirir: float = 8.0
    margen_campo_m: float = 2.0
    ventana_voto_s: float = 1.5
    # Con cuántos pasos se estima la velocidad que predice el siguiente frame. 1 = la del último
    # paso (el comportamiento original). Con 3, la MEDIANA de los últimos 3, componente a
    # componente: un salto de un frame por temblor del pie ya no arrastra la predicción
    # (docs/diagnostico_23oct_d.md, bloque 6).
    velocidad_pasos: int = 1
    # Las filas de la pista salen de sus identidades a UNA identidad propia del árbitro al exportar
    # (docs/autopsia_f11.md, 2b): sin esto la quimera que lo llevaba dentro alterna en la pizarra
    # entre su equipo y «otro» (cambios de color 59 → 143/min en el alevín B).
    partir_identidad: bool = False
    # Radio máximo (m) para rellenar huecos cortos (≤ hueco_max_s) saltados por Viterbi con la
    # detección más cercana a la interpolación lineal entre los dos extremos de la pista (0 = off).
    puente_max_m: float = 0.0
    # Abstención automática por partido: si el árbitro no viste el color de la banda, casi ningún
    # frame tiene una detección dentro del campo con puntuación ≥ `min_chaleco_presencia` (alevín A:
    # 11,3 % frente a 92,8 % alevín B p1, 97,2 % p2 y 100 % benjamín). Por debajo de
    # `min_presencia_chaleco`, la pista se abstiene en vez de alucinar una pista sobre ruido.
    min_chaleco_presencia: float = 0.05
    min_presencia_chaleco: float = 0.30
    control_permutar_semilla: int | None = None  # SOLO control del diagnóstico

    @classmethod
    def desde_dict(cls, d: dict | None) -> "ParametrosArbitroViterbi":
        if not d:
            return cls()
        return cls(**{c: d[c] for c in cls.__dataclass_fields__ if c in d})


def cargar_modelo_emision(ruta: str | Path) -> tuple[np.ndarray, np.ndarray]:
    m = json.loads(Path(ruta).read_text())
    return np.asarray(m["bins"], float), np.asarray(m["log_lr"], float)


def log_lr(puntuaciones: np.ndarray, modelo) -> np.ndarray:
    """log LR del bin de cada puntuación (bins = bordes; el último incluye el 1)."""
    bins, valores = modelo
    k = np.clip(
        np.searchsorted(bins, puntuaciones, side="right") - 1, 0, len(valores) - 1
    )
    return valores[k]


def estimar_modelo(arbitro: np.ndarray, jugador: np.ndarray, bins) -> dict:
    """Modelo por bins con suavizado de Laplace; log LR recortado a ±5."""
    bins = np.asarray(bins, float)
    na = np.histogram(arbitro, bins)[0] + 1.0
    nj = np.histogram(jugador, bins)[0] + 1.0
    llr = np.clip(np.log((na / na.sum()) / (nj / nj.sum())), -5, 5)
    return {
        "bins": bins.tolist(),
        "log_lr": llr.tolist(),
        "n_arbitro": int(len(arbitro)),
        "n_jugador": int(len(jugador)),
    }


def reindexar_chaleco(
    chaleco: dict, cache_crudo: list[dict], cache_filtrado: list[dict]
) -> dict:
    """La caché de chaleco está indexada sobre el caché CRUDO; el tracker ve el FILTRADO.

    Los filtros de confianza y de plausibilidad quitan cajas y renumeran las demás. Se casa cada
    caja filtrada con la cruda IDÉNTICA del mismo frame (la caja no cambia, solo su índice).
    """
    crudo = {e["frame_idx"]: e["dets"] for e in cache_crudo}
    out = {}
    for e in cache_filtrado:
        f = e["frame_idx"]
        indice = {tuple(d[2:6]): i for i, d in enumerate(crudo.get(f, []))}
        for j, d in enumerate(e["dets"]):
            i = indice.get(tuple(d[2:6]))
            if i is not None and (f, i) in chaleco:
                out[(f, j)] = chaleco[(f, i)]
    return out


def pista_del_arbitro(
    cache: list[dict],
    chaleco: dict,
    modelo,
    params: ParametrosArbitroViterbi,
    dimensiones: tuple[float, float],
) -> dict[int, int]:
    """{frame: índice de la detección} de la pista del árbitro (frames «no visible» fuera)."""
    largo, ancho = dimensiones
    m = params.margen_campo_m
    rng = (
        np.random.default_rng(int(params.control_permutar_semilla))
        if params.control_permutar_semilla is not None
        else None
    )
    frames, P, E, J, T = [], [], [], [], []
    frames_con_chaleco = 0
    for e in sorted(cache, key=lambda x: x["frame_idx"]):
        dets = e["dets"]
        idx = [
            j
            for j, d in enumerate(dets)
            if -m <= d[0] <= largo + m and -m <= d[1] <= ancho + m
        ]
        pos = np.array([dets[j][:2] for j in idx], float).reshape(-1, 2)
        s = np.array([chaleco.get((e["frame_idx"], j), 0.0) for j in idx], float)
        if len(s) and float(s.max()) >= params.min_chaleco_presencia:
            frames_con_chaleco += 1
        em = log_lr(s, modelo) if len(s) else np.zeros(0)
        if rng is not None and len(em) > 1:
            em = em[rng.permutation(len(em))]
        frames.append(e["frame_idx"])
        P.append(pos)
        E.append(em)
        J.append(idx)
        T.append(float(e["t"]))
    n = len(frames)
    if (
        n > 0
        and params.min_presencia_chaleco > 0
        and frames_con_chaleco / n < params.min_presencia_chaleco
    ):
        logger.info(
            "Árbitro (Viterbi): sin señal de chaleco (%.1f %% de frames >= %.2f, mínimo %.0f %%): "
            "se abstiene",
            100 * frames_con_chaleco / n,
            params.min_chaleco_presencia,
            100 * params.min_presencia_chaleco,
        )
        return {}
    pasos_vel = max(1, int(params.velocidad_pasos))
    V = [None] * n  # puntuación de cada detección
    vel = [None] * n  # velocidad con la que cada estado predice el siguiente frame
    historia = [None] * n  # las últimas `pasos_vel` velocidades de paso de cada estado
    atras = [None] * n  # (t_prev, i_prev) o ("nv", t_prev)
    v_nv = np.zeros(n)
    atras_nv = [None] * n
    for t in range(n):
        nj = len(J[t])
        mejor = np.full(nj, -np.inf)
        bp = [None] * nj
        vv = np.zeros((nj, 2))
        hh = np.full((nj, pasos_vel, 2), np.nan)
        # desde «no visible» en t−1 (o arranque): readquirir en cualquier sitio
        base = (v_nv[t - 1] if t > 0 else 0.0) - params.coste_readquirir
        mejor[:] = base
        bp = [("nv", t - 1)] * nj
        # desde una detección en t−k (k frames atrás, Δt ≤ hueco_max_s)
        k = 1
        while t - k >= 0 and T[t] - T[t - k] <= params.hueco_max_s + 1e-9:
            tp = t - k
            if len(J[tp]) and nj:
                dt = T[t] - T[tp]
                pred = P[tp] + vel[tp] * dt
                d = np.hypot(
                    pred[:, None, 0] - P[t][None, :, 0],
                    pred[:, None, 1] - P[t][None, :, 1],
                )
                sigma = params.sigma0_m + params.sigma_m_s * dt
                val = (
                    V[tp][:, None]
                    - (k - 1) * params.coste_frame_saltado
                    - d**2 / (2 * sigma**2)
                )
                val = np.where(
                    d <= params.v_max_m_s * dt + params.holgura_m, val, -np.inf
                )
                i = np.argmax(val, axis=0)
                cand = val[i, np.arange(nj)]
                mejora = cand > mejor
                for j in np.flatnonzero(mejora):
                    mejor[j] = cand[j]
                    bp[j] = (tp, int(i[j]))
                    v = (P[t][j] - P[tp][int(i[j])]) / dt
                    rap = float(np.linalg.norm(v))
                    paso = v * (params.v_max_m_s / rap) if rap > params.v_max_m_s else v
                    if pasos_vel == 1:
                        vv[j] = paso
                    else:
                        h = np.vstack([historia[tp][int(i[j])][1:], paso[None]])
                        hh[j] = h
                        vv[j] = np.nanmedian(h, axis=0)
            k += 1
        for j in range(nj):
            if bp[j][0] == "nv":
                vv[j] = 0.0
                hh[j] = np.nan
        V[t] = mejor + E[t]
        vel[t] = vv
        historia[t] = hh
        atras[t] = bp
        # «no visible» en t
        desde_nv = (v_nv[t - 1] if t > 0 else 0.0) - params.coste_no_visible
        desde_det = (
            float(V[t - 1].max()) - params.coste_no_visible
            if t > 0 and len(V[t - 1])
            else -np.inf
        )
        if desde_det > desde_nv:
            v_nv[t], atras_nv[t] = desde_det, (t - 1, int(np.argmax(V[t - 1])))
        else:
            v_nv[t], atras_nv[t] = desde_nv, ("nv", t - 1)
    # reconstrucción hacia atrás desde el mejor estado del último frame
    pista: dict[int, int] = {}
    t = n - 1
    if n == 0:
        return pista
    if len(V[t]) and float(V[t].max()) > v_nv[t]:
        estado = ("det", int(np.argmax(V[t])))
    else:
        estado = ("nv", None)
    while t >= 0:
        if estado[0] == "det":
            pista[frames[t]] = J[t][estado[1]]
            prev = atras[t][estado[1]]
        else:
            prev = atras_nv[t]
        if prev is None:
            break
        if prev[0] == "nv":  # ("nv", t_prev): t_prev = −1 es el arranque
            if prev[1] < 0:
                break
            t, estado = prev[1], ("nv", None)
        else:
            t, estado = prev[0], ("det", prev[1])
    if params.puente_max_m > 0 and len(pista) >= 2:
        con = [
            (i, P[i][J[i].index(pista[f])]) for i, f in enumerate(frames) if f in pista
        ]
        for (a, pa), (b, pb) in zip(con, con[1:]):
            dt = T[b] - T[a]
            if (
                b == a + 1
                or dt <= 0
                or dt > params.hueco_max_s + 1e-9
                or float(np.hypot(*(pb - pa)))
                > params.v_max_m_s * dt + params.holgura_m
            ):
                continue
            for m in range(a + 1, b):
                if not len(P[m]):
                    continue
                pm = pa + ((T[m] - T[a]) / dt) * (pb - pa)
                d = np.hypot(P[m][:, 0] - pm[0], P[m][:, 1] - pm[1])
                k_min = int(np.argmin(d))
                if float(d[k_min]) <= params.puente_max_m:
                    pista[frames[m]] = J[m][k_min]
    logger.info(
        "Árbitro (Viterbi): pista en %d de %d frames (%.0f %%)",
        len(pista),
        n,
        100 * len(pista) / max(n, 1),
    )
    return pista


def pista_por_tono_hs(
    cache: list[dict],
    colores: dict,
    identidades,
    equipos: dict[int, str],
    params: ParametrosArbitroViterbi,
    dimensiones: tuple[float, float],
) -> dict[int, int]:
    """Respaldo Viterbi cuando el chaleco lima se abstiene: descubre un tono vivo único en HS."""
    from src.team_classification.feature_v2 import parte_camiseta_hs

    if not cache or not colores:
        return {}
    largo, ancho = dimensiones
    excluir = {
        (int(f), int(j))
        for i, ident in enumerate(identidades, start=1)
        if str(equipos.get(i, "")).startswith("portero")
        for tr in ident
        for f, j in tr.det_idxs
    }
    muestra = cache[:: max(1, len(cache) // 1000)]
    por_bin: dict[int, list[tuple[int, float]]] = {}
    for e in muestra:
        f = e["frame_idx"]
        for j, d in enumerate(e["dets"]):
            if (f, j) in excluir or not (0 <= d[0] <= largo and 0 <= d[1] <= ancho):
                continue
            feat = colores.get((f, j))
            if feat is None:
                continue
            hs = parte_camiseta_hs(np.asarray(feat, float)).reshape(16, 16)
            st = float(hs.sum())
            if st <= 0:
                continue
            vivos = hs[:, 5:].sum(axis=1) / st  # S >= 80 en escala 0-255
            if float(vivos.sum()) >= 0.25:
                por_bin.setdefault(int(np.argmax(vivos)), []).append((f, float(d[0])))
    validos = []
    for b, filas in por_bin.items():
        _, cuentas = np.unique([f for f, _ in filas], return_counts=True)
        pres = len(cuentas) / len(muestra)
        iqr_x = float(np.subtract(*np.percentile([x for _, x in filas], [75, 25])))
        if (
            pres >= params.min_presencia_chaleco
            and float(np.median(cuentas)) <= 1.0
            and float(np.percentile(cuentas, 95)) <= 2.0
            and iqr_x >= 0.20 * largo
        ):
            validos.append((pres, b))
    if not validos:
        return {}
    pres_star, b_star = max(validos)
    banda, m = [(b_star - 1) % 16, b_star, (b_star + 1) % 16], params.margen_campo_m
    scores, arb_s, jug_s = {}, [], []
    for e in cache:
        f, f_scores = e["frame_idx"], []
        for j, d in enumerate(e["dets"]):
            if (f, j) in excluir or not (
                -m <= d[0] <= largo + m and -m <= d[1] <= ancho + m
            ):
                continue
            feat = colores.get((f, j))
            if feat is None:
                continue
            hs = parte_camiseta_hs(np.asarray(feat, float)).reshape(16, 16)
            st = float(hs.sum())
            s = float(hs[banda, 5:].sum() / st) if st > 0 else 0.0
            scores[(f, j)] = s
            f_scores.append(s)
        if len(f_scores) >= 2:
            arr = np.asarray(f_scores, float)
            imax = int(np.argmax(arr))
            if arr[imax] >= 0.25:
                arb_s.append(float(arr[imax]))
                jug_s.extend(np.delete(arr, imax).tolist())
            else:
                jug_s.extend(arr.tolist())
    if not arb_s or not jug_s:
        return {}
    logger.info(
        "Árbitro (Viterbi, tono HS): bin %d (presencia %.1f %%)",
        b_star,
        100 * pres_star,
    )
    # 2 pasadas (EM): la muestra de arriba está truncada en 0,25 (todo < 0,2 valía −5 como un 0 y
    # la pista se soltaba al apagarse el tono); la 2.ª re-estima con la propia pista y el resto.
    bins_hs = [0, 0.02, 0.05, 0.1, 0.2, 0.35, 0.5, 1.0001]
    for _ in range(2):
        mod = estimar_modelo(np.asarray(arb_s), np.asarray(jug_s), bins_hs)
        modelo = (np.asarray(mod["bins"], float), np.asarray(mod["log_lr"], float))
        pista = pista_del_arbitro(cache, scores, modelo, params, dimensiones)
        arb_s = [scores[(f, j)] for f, j in pista.items() if (f, j) in scores]
        jug_s = [s for (f, j), s in scores.items() if pista.get(f) != j]
    return pista


def filas_de_la_pista(identidades, pista: dict[int, int]) -> set[tuple[int, int]]:
    """{(id de identidad, frame)} de las observaciones que son la pista del árbitro."""
    filas = set()
    for i, ident in enumerate(identidades, start=1):
        for tr in ident:
            for f, j in tr.det_idxs:
                if pista.get(int(f)) == int(j):
                    filas.add((i, int(f)))
    return filas


def partir_pista(df, filas: set[tuple[int, int]]):
    """(CSV con la pista del árbitro en una identidad PROPIA, filas movidas).

    Se mueven las filas reales de la pista y las interpoladas que caen ENTRE dos filas de la pista
    de la misma identidad (el hueco es del árbitro, no de quien la quimera lleve antes o después).
    Todas a un id nuevo con etiqueta `otro`.
    """
    if not filas or df.empty:
        return df, 0
    df = df.sort_values(["id_jugador", "tiempo_s"]).copy()
    clave = list(zip(df.id_jugador.astype(int), df.frame.astype(int)))
    es_pista = np.array([k in filas for k in clave]) & (df.es_real.to_numpy() == 1)
    mover = es_pista.copy()
    quitar = np.zeros(len(df), dtype=bool)
    ident = df.id_jugador.to_numpy()
    real = df.es_real.to_numpy() == 1
    i = 0
    while i < len(df):
        if real[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(df) and not real[j + 1] and ident[j + 1] == ident[i]:
            j += 1
        antes = i > 0 and ident[i - 1] == ident[i] and es_pista[i - 1]
        despues = j + 1 < len(df) and ident[j + 1] == ident[i] and es_pista[j + 1]
        if antes and despues:
            mover[i : j + 1] = True  # noqa: E203
        elif antes or despues:
            quitar[i : j + 1] = True  # noqa: E203
        i = j + 1
    nuevo = int(df.id_jugador.max()) + 1
    df.loc[mover, "id_jugador"] = nuevo
    df.loc[mover, "etiqueta"] = "otro"
    if "equipo" in df.columns:
        df.loc[mover, "equipo"] = 2
    if quitar.any():
        df = df.loc[~quitar].reset_index(drop=True)
    return df, int(mover.sum())


def aplicar_pista(
    identidades,
    equipos: dict[int, str],
    etiquetas_por_obs: dict,
    pista: dict[int, int],
    colores: dict,
    clasificador,
    params: ParametrosArbitroViterbi,
) -> dict:
    """Las filas de la pista a `otro`; con «sustituye», el tercer grupo fuera de la pista, a A/B."""
    from src.team_classification.pipeline_equipos import color_medio_limpio

    salida = dict(etiquetas_por_obs)
    if not pista:
        return salida
    n_pista = n_devueltas = 0
    for i, ident in enumerate(identidades, start=1):
        etiqueta = str(equipos.get(i, "otro"))
        obs = sorted(
            (t, tuple(par)) for tr in ident for t, par in zip(tr.ts, tr.det_idxs)
        )
        devolver = params.variante == "sustituye" and etiqueta == "otro"
        for t_a, par in obs:
            if pista.get(par[0]) == par[1]:
                salida[(i, par[0])] = "otro"
                n_pista += 1
                continue
            if not devolver:
                continue
            cerca = [
                (p, colores[p])
                for t2, p in obs
                if abs(t2 - t_a) <= params.ventana_voto_s / 2 and p in colores
            ]
            media = color_medio_limpio(cerca, None) if cerca else None
            if media is None:
                continue
            salida[(i, par[0])] = clasificador.predict_color(media, solo_equipos=True)
            n_devueltas += 1
    logger.info(
        "Árbitro (Viterbi, %s): %d observaciones de la pista a 'otro'; %d del tercer grupo "
        "vuelven al voto por observación",
        params.variante,
        n_pista,
        n_devueltas,
    )
    return salida
