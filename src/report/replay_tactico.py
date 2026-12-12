"""Replay táctico 2D: HTML autocontenido con el partido animado sobre el campo.

Genera, a partir del CSV de posiciones del pipeline, una página HTML sin
dependencias externas (canvas + JS inline) con un círculo por identidad
moviéndose en el tiempo. Es a la vez producto (visualización para el
entrenador) y herramienta de DIAGNÓSTICO: puesta al lado del vídeo real
permite ver qué detectamos y qué no.

Decisiones de diseño:
- Los datos van embebidos como JSON compacto por identidad (arrays de
  t/x/y): un partido completo (~90 min, ~1M filas) produce un HTML grande
  pero manejable; un tramo corto, uno ligero. Funciona con cualquier tramo
  porque el reloj usa el tiempo ABSOLUTO del vídeo (tiempo_s del CSV).
- Interpolación visual lineal entre observaciones consecutivas de la misma
  identidad, PERO nunca a través de huecos mayores que `max_hueco_s`: un
  hueco largo se muestra como desaparición (honesto para el diagnóstico:
  si no lo detectamos, no se pinta).
- Colores por etiqueta: A azul, B rojo, porteros en tono oscuro de su
  equipo, 'otro' gris translúcido.
"""

import json
import logging
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from src.campo import ANCHO_M, LARGO_M
from src.campo_modelo import MODELO_F11, ModeloCampo

logger = logging.getLogger(__name__)

COLUMNAS_REQUERIDAS = ["frame", "tiempo_s", "id_jugador", "etiqueta", "x_m", "y_m"]

# LO QUE NO SE VE NO SE PINTA (docs/autopsia_f11.md, bloque 1a, adoptado por Alex el 3-dic-2026).
# Medido contra el GT, una ficha sin detección acierta un tercio de las veces en los dos formatos, y
# en el F11 son el 12 % de la pizarra (el triple que en el F7):
# - MAX_HUECO_S: hueco máximo entre dos muestras de una ficha que la animación cruza interpolando.
#   Era 3 s: la ficha se pintaba a través de cualquier hueco de hasta 3 s, y así volvían también los
#   fantasmas que `quitar_fantasmas` había sacado del CSV. 0,25 s = dos muestras a 1/3 de 25 fps.
# - MAX_HUECO_INTERP_S: las filas INTERPOLADAS del CSV solo se pintan si el hueco que rellenan
#   (de detección a detección) dura como mucho esto. Es el codo del barrido: el último paso que
#   quita más fichas malas (4,1) que buenas (1) en el alevín A; pierde el 3,7 % de las buenas allí
#   y el 0,6 % en el benjamín.
# Los dos los usa también quien MIDE la pizarra (`scripts/linea_base_mision.py`): si el dibujo y la
# medida se separan, la medida miente sobre lo que se ve.
MAX_HUECO_S = 0.25
MAX_HUECO_INTERP_S = 0.5
# El balón tiene sus propias reglas de credibilidad (`preparar_para_replay`) y su hueco visual no
# cambia con lo anterior.
MAX_HUECO_BALON_S = 3.0

# Colores por etiqueta (relleno, borde)
COLORES = {
    "A": ("#2563eb", "#1d4ed8"),
    "B": ("#dc2626", "#b91c1c"),
    "portero_A": ("#1e3a8a", "#172554"),
    "portero_B": ("#7f1d1d", "#450a0a"),
    "otro": ("rgba(128,128,128,0.45)", "rgba(90,90,90,0.6)"),
    # Staff (línier / cuerpo técnico, detectado fuera del campo por la
    # regla posicional): gris translúcido, no compite visualmente con los
    # jugadores pero se ve que el sistema lo detectó y lo descartó.
    "staff": ("rgba(120,120,120,0.30)", "rgba(80,80,80,0.45)"),
    # El balón: blanco y pequeño, para que se distinga de cualquier ficha
    # de jugador sin competir con ellas.
    "balon": ("#ffffff", "#1a1a1a"),
    # En fase aérea la posición proyectada NO es fiable (la homografía
    # supone suelo), así que se pinta translúcido: se ve dónde está el
    # juego sin afirmar unos metros que no tenemos.
    "balon_aereo": ("rgba(255,255,255,0.35)", "rgba(120,120,120,0.5)"),
}


def _oscurecer(hex_color: str, factor: float = 0.55) -> str:
    """Versión más oscura de un color, para los porteros de ese equipo."""
    hex_color = hex_color.lstrip("#")
    r, g, b = (int(hex_color[i : (i + 2)], 16) for i in (0, 2, 4))  # noqa: E203
    return "#%02x%02x%02x" % tuple(int(c * factor) for c in (r, g, b))


def _borde(hex_color: str) -> str:
    """Borde del círculo: el mismo color un poco más oscuro."""
    return _oscurecer(hex_color, 0.75)


def colores_con_equipos(colores_equipo: dict | None) -> dict:
    """Paleta del replay usando los colores REALES de cada equipo.

    `colores_equipo` viene del meta del processor ({'A': '#e8721c', ...}),
    derivado del prototipo de color del clasificador. Es producto puro: si
    un equipo juega de naranja, su ficha es naranja y el entrenador no
    necesita leyenda. Sin ese dato, se usan los colores por convenio de
    siempre (azul/rojo), que es lo que ocurre con los CSV antiguos.
    """
    paleta = dict(COLORES)
    for equipo in ("A", "B"):
        color = (colores_equipo or {}).get(equipo)
        if not color:
            continue
        paleta[equipo] = (color, _borde(color))
        # El portero viste distinto, pero interesa que se lea de qué
        # equipo es: su color es el del equipo, oscurecido.
        paleta[f"portero_{equipo}"] = (_oscurecer(color), _oscurecer(color, 0.4))
    return paleta


_ETIQUETAS_LEYENDA = {
    "balon": "Balón",
    "balon_aereo": "Balón (aéreo, posición no fiable)",
}


def buscar_meta(ruta_csv) -> "Path | None":
    """El meta que acompaña a un CSV, aunque el nombre no siga el convenio.

    El convenio es `<csv>_meta.json`, pero el processor de Colab escribió
    `posiciones_benja_meta_piloto5min.json` — con el sufijo DESPUÉS de
    "meta". Buscarlo solo por el convenio devolvía None, se perdían los
    colores de equipo y el vídeo salía con todos los jugadores en verde,
    que es un fallo que parece del tracking y no lo es.
    """
    from pathlib import Path as _P

    ruta_csv = _P(ruta_csv)
    convenio = _P(str(ruta_csv.with_suffix("")) + "_meta.json")
    if convenio.exists():
        return convenio
    # Si no, el meta del mismo directorio cuyo nombre más se parezca
    candidatos = [m for m in ruta_csv.parent.glob("*meta*.json") if m.suffix == ".json"]
    if not candidatos:
        return None

    def parecido(m):
        a, b = ruta_csv.stem, m.stem.replace("_meta", "")
        return sum(1 for x, y in zip(a, b) if x == y)

    return max(candidatos, key=parecido)


def _leyenda(paleta: dict, presentes: set | None = None) -> str:
    """Leyenda del replay con los colores REALMENTE usados.

    Iba con los colores por convenio escritos a mano en la plantilla: al
    pintar los equipos de su color de camiseta, la leyenda decía azul
    mientras las fichas eran naranjas.
    """
    filas = [
        ("A", "Equipo A"),
        ("B", "Equipo B"),
        ("portero_A", "Portero A"),
        ("portero_B", "Portero B"),
        ("otro", "Sin equipo"),
        ("staff", "No jugador"),
        ("balon", "Balón"),
        ("balon_aereo", "Balón por el aire (posición no fiable)"),
    ]
    # Solo se listan las etiquetas que aparecen de verdad: una leyenda
    # con entradas que no están en el campo confunde más que ayuda.
    if presentes is not None:
        filas = [f for f in filas if f[0] in presentes]
    return "\n      ".join(
        f'<span><i class="punto" style="background:{paleta[clave][0]}"></i>'
        f"{texto}</span>"
        for clave, texto in filas
        if clave in paleta
    )


def _recortar_balon(df, largo, ancho):
    """Las filas de balón fuera del campo, al punto más cercano del rectángulo (solo el dibujo)."""
    es_balon = df["etiqueta"].astype(str).str.startswith("balon")
    fuera = es_balon & ~(df.x_m.between(0, largo) & df.y_m.between(0, ancho))
    if fuera.any():
        from src.balon.tracking_balon import recortar_al_campo

        df = df.copy()
        x, y = recortar_al_campo(
            df.loc[es_balon, "x_m"].to_numpy(),
            df.loc[es_balon, "y_m"].to_numpy(),
            (largo, ancho),
        )
        df.loc[es_balon, "x_m"], df.loc[es_balon, "y_m"] = x, y
        logger.info(
            "Replay: %d posiciones de balón fuera del campo se dibujan en la línea",
            int(fuera.sum()),
        )
    return df


def _filtrar_fuera_del_campo(df, largo, ancho, margen=0.0):
    """Fuera del rectángulo del campo, fuera del replay.

    Los banquillos y el público quedan a uno o dos metros de la línea, y
    la regla de staff ya los saca de las métricas. En el replay no deben
    existir siquiera en gris: un entrenador pintado junto a la banda se
    lee como un jugador mal colocado.
    """
    dentro = df.x_m.between(-margen, largo + margen) & df.y_m.between(
        -margen, ancho + margen
    )
    fuera = int((~dentro).sum())
    if fuera:
        logger.info(
            "Replay: %d posiciones fuera del campo (%.0f×%.0f m) no se pintan",
            fuera,
            largo,
            ancho,
        )
    return df[dentro]


def filtrar_huecos_largos(
    df: pd.DataFrame, max_hueco_interp_s: float | None
) -> pd.DataFrame:
    """Quita las filas INTERPOLADAS de los huecos que duran más de `max_hueco_interp_s`.

    El hueco se mide de la detección real anterior a la siguiente de la misma identidad. El balón
    no pasa por aquí. Sin columna `es_real` (o con `max_hueco_interp_s` None), no toca nada.
    """
    if max_hueco_interp_s is None or "es_real" not in df.columns or len(df) == 0:
        return df
    es_balon = df["etiqueta"].astype(str).str.startswith("balon")
    jug = df[~es_balon].sort_values(["id_jugador", "tiempo_s"])
    real = jug["es_real"].to_numpy() == 1
    ident = jug["id_jugador"].to_numpy()
    t = jug["tiempo_s"].to_numpy()
    et = jug["etiqueta"].to_numpy()
    mantener = np.ones(len(jug), bool)
    i = 0
    while i < len(jug):
        if real[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(jug) and not real[j + 1] and ident[j + 1] == ident[i]:
            j += 1
        mismo_ant = i > 0 and ident[i - 1] == ident[i]
        mismo_sig = j + 1 < len(jug) and ident[j + 1] == ident[i]
        t0 = t[i - 1] if mismo_ant else t[i]
        t1 = t[j + 1] if mismo_sig else t[j]
        if t1 - t0 > max_hueco_interp_s or (
            mismo_ant and mismo_sig and et[i - 1] != et[j + 1]
        ):
            mantener[slice(i, j + 1)] = False
        i = j + 1
    quitadas = int((~mantener).sum())
    if quitadas:
        logger.info(
            "Pizarra: %d filas interpoladas de huecos > %.2f s no se pintan",
            quitadas,
            max_hueco_interp_s,
        )
    return pd.concat([jug[mantener], df[es_balon]])


_EQUIPO_NUM = {"A": 0, "portero_A": 0, "B": 1, "portero_B": 1}


def _limitar_tope_continuo(
    df: pd.DataFrame, n_obs: dict[int, int], tope: int = 11
) -> pd.DataFrame:
    """Limita a `tope` fichas visibles por equipo en continuo (puentes MAX_HUECO_S y colas)."""
    df = df.sort_values(["id_jugador", "tiempo_s"])
    eq_s = df["etiqueta"].map(_EQUIPO_NUM)
    jug = df[eq_s.notna()]
    if jug.empty:
        return df
    step = 0.05
    t_min = float(jug["tiempo_s"].min())
    t_fin = float(jug["tiempo_s"].max()) + MAX_HUECO_S + 0.1
    n_grid = int(np.ceil((t_fin - t_min) / step)) + 2
    occ = np.zeros((2, n_grid), np.int16)
    is_gk = (
        jug["etiqueta"]
        .astype(str)
        .str.startswith("portero")
        .groupby(jug["id_jugador"])
        .any()
        .to_dict()
    )
    grupos = {
        pid: (
            g["tiempo_s"].to_numpy(),
            eq_s.loc[g.index].fillna(-1).to_numpy(int),
            g.index.to_numpy(),
        )
        for pid, g in df.groupby("id_jugador", sort=False)
    }
    drop: list = []
    orden_ids = sorted(
        jug["id_jugador"].unique(),
        key=lambda i: (int(is_gk.get(i, False)), n_obs.get(i, 0), i),
        reverse=True,
    )
    for pid in orden_ids:
        ts, eqs, idxs = grupos[pid]
        kept = np.ones(len(ts), dtype=bool)
        while True:
            ks = np.flatnonzero(kept)
            if not len(ks):
                break
            t0 = ts[ks]
            a = np.maximum(0, np.floor((t0 - t_min) / step).astype(int))
            dt = np.diff(t0, append=t0[-1] + MAX_HUECO_S)
            t1 = np.where(dt <= MAX_HUECO_S + 1e-6, t0 + dt, t0)
            b = np.minimum(
                n_grid, np.maximum(a + 1, np.ceil((t1 - t_min) / step).astype(int))
            )
            b[-1] = min(n_grid, int(np.ceil((t1[-1] - t_min) / step)) + 1)
            bad = [
                k
                for k, e, ak, bk in zip(ks, eqs[ks], a, b)
                if e >= 0 and occ[e, ak:bk].max() >= tope
            ]
            if not bad:
                a0, b0 = int(a[0]), min(n_grid, int(b[-1]) + 1)
                usado = np.zeros((2, b0 - a0), bool)
                for e, ak, bk in zip(eqs[ks], a, b):
                    if e >= 0:
                        usado[e, slice(ak - a0, bk - a0)] = True
                occ[:, a0:b0] += usado
                break
            kept[bad] = False
        if not kept.all():
            drop.extend(idxs[~kept].tolist())
    return df.drop(index=drop) if drop else df


def _quitar_duplicados_colocados(df: pd.DataFrame) -> pd.DataFrame:
    """Quita fichas duplicadas del mismo equipo co-locadas y limita a 11 simultáneas (F11)."""
    dist_m, dist_interp_m = 1.8, 2.5
    eq = df["etiqueta"].map(_EQUIPO_NUM)
    jug = df[eq.notna()].assign(_eq=eq[eq.notna()])
    reales = jug[jug["es_real"] == 1]
    if reales.empty:
        return df
    n_obs = reales.groupby("id_jugador").size().to_dict()
    cubiertas: dict[int, set[int]] = {}
    for (frame, _eq), g in reales.groupby(["frame", "_eq"], sort=False):
        if len(g) < 2:
            continue
        xy = g[["x_m", "y_m"]].to_numpy(float)
        ids = g["id_jugador"].to_numpy(int)
        dist = np.linalg.norm(xy[:, None, :] - xy[None, :, :], axis=2)
        for a, b in zip(*np.where(np.triu(dist <= dist_m, k=1))):
            ia, ib = int(ids[a]), int(ids[b])
            corta = ia if (n_obs[ia], ia) < (n_obs[ib], ib) else ib
            cubiertas.setdefault(corta, set()).add(int(frame))
    duplicadas = {
        i for i, fs in cubiertas.items() if len(fs) >= 5 and len(fs) / n_obs[i] >= 0.5
    }
    if duplicadas:
        df = df[~df["id_jugador"].isin(duplicadas)]
        jug = jug[~jug["id_jugador"].isin(duplicadas)]
    a_quitar: list = []
    for (_frame, _eq), g in jug.groupby(["frame", "_eq"], sort=False):
        if len(g) < 2:
            continue
        xy = g[["x_m", "y_m"]].to_numpy(float)
        dist = np.linalg.norm(xy[:, None, :] - xy[None, :, :], axis=2)
        gk = g["etiqueta"].astype(str).str.startswith("portero").to_numpy(int)
        if not np.triu(dist <= max(dist_m, dist_interp_m), k=1).any() and gk.sum() <= 1:
            continue
        ids = g["id_jugador"].to_numpy(int)
        re = g["es_real"].to_numpy(int)
        idx = g.index.to_numpy()
        orden = sorted(
            range(len(ids)),
            key=lambda k: (gk[k], re[k], n_obs.get(ids[k], 0), ids[k]),
            reverse=True,
        )
        mantenidas: list[int] = []
        tiene_gk = False
        for k in orden:
            if (gk[k] and tiene_gk) or any(
                dist[k, m] <= (dist_m if re[k] and re[m] else dist_interp_m)
                for m in mantenidas
            ):
                a_quitar.append(idx[k])
            else:
                mantenidas.append(k)
                tiene_gk |= bool(gk[k])
    if a_quitar:
        df = df.drop(index=a_quitar)
    df = _quitar_fragmentos_entre_rivales(df, n_obs)
    return _limitar_tope_continuo(df, n_obs, 11)


def _quitar_fragmentos_entre_rivales(df: pd.DataFrame, n_obs: dict) -> pd.DataFrame:
    """Quita la ficha con menos historia cuando dos fichas REALES de equipos rivales
    caen a menos de `dist_m` en el mismo frame: dos personas no ocupan el mismo punto
    (a ±0,3 m es un fragmento de caja pegado a otro jugador)."""
    dist_m = 0.3
    eq = df["etiqueta"].map(_EQUIPO_NUM)
    reales = df[(eq.notna()) & (df["es_real"] == 1)].assign(_eq=eq)
    a_quitar: list = []
    for _frame, g in reales.groupby("frame", sort=False):
        if g["_eq"].nunique() < 2:
            continue
        xy = g[["x_m", "y_m"]].to_numpy(float)
        e = g["_eq"].to_numpy()
        ids = g["id_jugador"].to_numpy(int)
        idx = g.index.to_numpy()
        dist = np.linalg.norm(xy[:, None, :] - xy[None, :, :], axis=2)
        for a, b in zip(*np.where(np.triu(dist <= dist_m, k=1))):
            if e[a] == e[b]:
                continue
            ia, ib = ids[a], ids[b]
            corta = a if (n_obs.get(ia, 0), ia) < (n_obs.get(ib, 0), ib) else b
            a_quitar.append(idx[corta])
    return df.drop(index=a_quitar) if a_quitar else df


# Alto mínimo de una caja respecto al de una persona de pie en ese punto del campo
# (src/tracking/altura_esperada.py). El ruido de las personas es ±8 %: 0,55 queda a más de 7 sigmas.
ALTO_REL_MIN = 0.55
ALTO_REL_MEDIANA_MIN = 0.70  # identidad entera que mide media persona
MIN_OBS_MEDIANA = 5


def _filtrar_creible(
    df: pd.DataFrame, max_edad_interp_s: float, min_vida_s: float
) -> pd.DataFrame:
    """Deja solo lo que un entrenador puede creerse (ver generar_replay).

    1. Fichas EFÍMERAS fuera: una identidad cuyas detecciones reales
       abarcan menos de `min_vida_s` no es un jugador, es un fragmento.
    2. Interpolado VIEJO fuera: una posición inventada a más de
       `max_edad_interp_s` de la detección real más cercana de esa misma
       identidad es ficción; mejor que la ficha desaparezca a que pasee
       sola por el campo.

    Requiere la columna `es_real`; sin ella devuelve el CSV tal cual (los
    CSV antiguos no la tienen y siguen funcionando).

    ⚠️ EL BALÓN NO PASA POR ESTE FILTRO. Sus reglas de credibilidad ya se
    aplicaron en su propio pipeline (`preparar_para_replay`: recta
    atenuada en vuelo, relleno solo de huecos cortos y lentos), y estas,
    pensadas para jugadores, lo rompían: la ficha de "balón por el aire"
    (id −2) va entera con `es_real=0` a propósito, así que la regla 1 la
    borraba SIEMPRE. La leyenda ofrecía "Balón por el aire" y no aparecía
    nunca — el 30 % de las observaciones de balón de la parte entera
    (`docs/pizarra_parte_entera.md`).
    """
    if "es_real" not in df.columns:
        logger.info("CSV sin columna 'es_real': el replay pinta todo el CSV.")
        return df

    es_balon = df["etiqueta"].astype(str).str.startswith("balon")
    balon, df = df[es_balon], df[~es_balon]
    if "alto_rel" in df.columns:  # media persona no es una persona: trozo, cono, bota
        df = df[~(df["alto_rel"] < ALTO_REL_MIN)]
        # identidad ENTERA baja: la mediana de su alto_rel (solo filas reales) delata el fantasma
        reales = df[df["es_real"] == 1].groupby("id_jugador")["alto_rel"]
        med = reales.median()[reales.count() >= MIN_OBS_MEDIANA]
        bajas = med.index[med < ALTO_REL_MEDIANA_MIN]
        df = df[~df["id_jugador"].isin(bajas)]

    min_obs = 0
    if min_vida_s > 0:
        re = df[df["es_real"] == 1].sort_values(["id_jugador", "tiempo_s"])
        dts = np.diff(re["tiempo_s"].to_numpy())
        mismo = re["id_jugador"].to_numpy()[1:] == re["id_jugador"].to_numpy()[:-1]
        pos_dt = dts[mismo & (dts > 0)]
        dt_muestra = float(np.median(pos_dt)) if len(pos_dt) else 0.12
        min_obs = max(2, int(round(0.75 * min_vida_s / max(dt_muestra, 0.04))))

    conservar = []
    for _id_jugador, grupo in df.groupby("id_jugador"):
        grupo = grupo.sort_values("tiempo_s")
        tiempos_reales = grupo.loc[grupo["es_real"] == 1, "tiempo_s"].to_numpy()
        if len(tiempos_reales) == 0 or (min_obs and len(tiempos_reales) < min_obs):
            continue
        if tiempos_reales[-1] - tiempos_reales[0] < min_vida_s:
            continue
        edades = np.min(
            np.abs(grupo["tiempo_s"].to_numpy()[:, None] - tiempos_reales[None, :]),
            axis=1,
        )
        conservar.append(grupo[(grupo["es_real"] == 1) | (edades <= max_edad_interp_s)])

    if not conservar and not len(balon):
        raise ValueError(
            "Tras el filtro de credibilidad no queda ninguna ficha: revisa "
            "max_edad_interp_s / min_vida_s."
        )
    jugadores = (
        _quitar_duplicados_colocados(pd.concat(conservar, ignore_index=True))
        if conservar
        else df.iloc[:0]
    )
    filtrado = (
        pd.concat([jugadores, balon], ignore_index=True) if len(balon) else jugadores
    )
    logger.info(
        "Filtro de credibilidad (jugadores): %d → %d posiciones, %d → %d "
        "identidades (interpolado ≤ %.1f s de un real, vida ≥ %.1f s). "
        "Balón intacto: %d filas.",
        len(df),
        len(jugadores),
        df["id_jugador"].nunique(),
        jugadores["id_jugador"].nunique(),
        max_edad_interp_s,
        min_vida_s,
        len(balon),
    )
    return filtrado


def _suavizar_parpadeo_visual(etiquetas: list, ventana: int = 3) -> list:
    """Mayoría categórica en una ventana centrada — SOLO para lo que se PINTA.

    28-sep-2026 (Alex, revisando el vídeo): un cambio de UN frame que vuelve
    enseguida al color de antes ("parpadeo") es correcto en el dato —es la
    etiqueta por observación, `docs/pizarra_colapsaba.md`, y ya se midió tres
    veces que SUAVIZAR el dato empeora el sistema (`CLAUDE.md`, "vías
    cerradas": el parpadeo es la señal de que la asociación acaba de fallar,
    taparlo la esconde)— pero es ilegible de ver en el replay.

    Esto no es esa vía: no toca la columna `etiqueta` ni nada que consuman
    las métricas o el informe. Decide únicamente qué color se DIBUJA en cada
    frame del replay, con una mediana categórica: el valor en `i` se
    sustituye por el más frecuente en la ventana `[i-mitad, i+mitad]` SOLO si
    tiene mayoría estricta (más de la mitad de la ventana). Un empate no se
    toca — mejor conservar el dato ambiguo que inventar un ganador.

    Con `ventana=3`, un único frame distinto rodeado del mismo valor a los
    dos lados (`A,A,B,A,A`) se convierte en el valor de alrededor
    (`A,A,A,A,A`); una racha de 2 o más (`A,A,B,B,A,A`) sobrevive intacta,
    porque dos frames seguidos ya no son un parpadeo.
    """
    n = len(etiquetas)
    if ventana < 3 or ventana % 2 == 0 or n < ventana:
        return list(etiquetas)
    mitad = ventana // 2
    salida = list(etiquetas)
    for i in range(n):
        vecinos = etiquetas[max(0, i - mitad) : min(n, i + mitad + 1)]  # noqa: E203
        mayor, votos = Counter(vecinos).most_common(1)[0]
        if votos > len(vecinos) / 2:
            salida[i] = mayor
    return salida


def histeresis_visual(etiquetas: list, tiempos: list, min_s: float) -> list:
    """Color estable ≥ `min_s` segundos — SOLO para lo que se PINTA (docs/diagnostico_28oct_g.md).

    Una racha de una etiqueta nueva que dura MENOS de `min_s` (del primer frame de la racha al
    primero de la siguiente) se pinta con el color que se venía pintando. Una racha que dura
    `min_s` o más se pinta desde su PRIMER frame: el render es offline y ve el futuro, así que el
    cambio no llega con retraso. La primera racha de la identidad se pinta tal cual.

    Como `_suavizar_parpadeo_visual`, no toca la columna `etiqueta` ni nada que consuman las
    métricas o el informe. ⚠️ Esconde a la vista los cruces que fallan (CLAUDE.md: el parpadeo es la
    señal de la asociación fallando): por eso el dibujo lo dice en pantalla. No es la moda: una
    identidad que pasa de A a B y se queda en B se sigue viendo con los dos colores.
    """
    n = len(etiquetas)
    if min_s <= 0 or n < 2:
        return list(etiquetas)
    t = [float(x) for x in tiempos]
    paso = float(np.median(np.diff(t))) if n > 1 else 0.0
    # rachas: (inicio, fin exclusivo)
    rachas, i = [], 0
    while i < n:
        j = i
        while j + 1 < n and etiquetas[j + 1] == etiquetas[i]:
            j += 1
        rachas.append((i, j + 1))
        i = j + 1
    salida = list(etiquetas)
    pintada = etiquetas[0]
    for k, (a, b) in enumerate(rachas):
        if k == 0:
            continue
        fin_t = t[b] if b < n else t[-1] + paso
        if fin_t - t[a] >= min_s - 1e-9:
            pintada = etiquetas[a]
        for m in range(a, b):
            salida[m] = pintada
    return salida


def generar_replay(
    csv_path: str | Path,
    salida_html: str | Path,
    largo: float | None = None,
    ancho: float | None = None,
    max_hueco_s: float = MAX_HUECO_S,
    modelo: "ModeloCampo | None" = None,
    titulo: str = "Replay táctico",
    radio_m: float = 0.8,
    max_edad_interp_s: float = 0.6,
    min_vida_s: float = 2.0,
    espejar: str | None = None,
    colores_equipo: dict | None = None,
    etiqueta_por_identidad: bool = False,
    suavizado_visual_ventana: int = 3,
    recortar_balon_a_campo: bool = False,
    histeresis_visual_s: float = 1.0,
    max_hueco_interp_s: float = MAX_HUECO_INTERP_S,
    max_hueco_balon_s: float = MAX_HUECO_BALON_S,
) -> Path:
    """Genera el HTML del replay desde el CSV de posiciones.

    El replay NO pinta todo el CSV: el informe necesita cobertura (agrega
    posiciones en heatmaps y medias) mientras que el replay necesita
    credibilidad (un entrenador que ve una ficha inventada pasear sola
    deja de creerse el resto). Por eso filtra — el mismo CSV sirve a los
    dos consumidores con criterios distintos.

    Args:
        csv_path: CSV con columnas frame, tiempo_s, id_jugador, etiqueta,
            x_m, y_m (equipo es opcional; el color sale de la etiqueta).
            Si trae `es_real`, se aplica el filtro de credibilidad.
        salida_html: dónde escribir el HTML autocontenido.
        largo, ancho: dimensiones del campo en metros (ejes de la
            homografía: x = portería a portería).
        max_hueco_s: hueco máximo (s) que la animación interpola; huecos
            mayores se muestran como desaparición (ver MAX_HUECO_S).
        max_hueco_interp_s: las filas interpoladas solo se pintan en huecos
            de como mucho esto (ver MAX_HUECO_INTERP_S).
        max_hueco_balon_s: el hueco que la animación cruza para el balón.
        titulo: título de la página.
        max_edad_interp_s: antigüedad máxima de una posición interpolada
            respecto a una detección real de la misma identidad.
        min_vida_s: duración mínima (detecciones reales) para pintar una
            identidad.
        espejar: 'x', 'y' o 'xy' para voltear la vista y que coincida con
            lo que se ve en el vídeo. El replay es cenital y la cámara no:
            según dónde esté, la izquierda de la pantalla puede ser la
            derecha del campo, y comparar replay y vídeo se vuelve un
            ejercicio de gimnasia mental. Solo afecta al DIBUJO; los datos
            y las métricas no se tocan.
        colores_equipo: {'A': '#rrggbb', 'B': '#rrggbb'} del meta del
            processor. Sin ellos, azul y rojo por convenio.
        recortar_balon_a_campo: flag `balon.recortar_a_campo` del config del campo. Con él, las
            filas de BALÓN fuera del rectángulo se dibujan en su punto más cercano en vez de
            borrarse (un balón que sale por la banda se ve sobre la línea, no desaparece). Solo
            el dibujo: el CSV no se toca. Los jugadores no cambian.
        suavizado_visual_ventana: ventana (impar) de la mediana categórica
            que decide qué color se PINTA por frame (ver
            `_suavizar_parpadeo_visual`). No toca el dato ni las métricas.
            1 o un número par la desactiva (se pinta la etiqueta cruda).
        histeresis_visual_s: color estable — un cambio de color que dura menos
            se pinta con el color anterior (ver `histeresis_visual`). Solo el
            dibujo, y la leyenda lo dice. Activada por defecto (1 s,
            docs/desglose_cambios_y_vistas.md); 0 la desactiva.
    """
    if espejar not in (None, "", "x", "y", "xy"):
        raise ValueError(f"espejar debe ser 'x', 'y' o 'xy' (recibido {espejar!r})")
    # El MODELO decide qué campo se pinta. Sin él, el F11 de Villaviciosa
    # con las dimensiones de src/campo.py (comportamiento histórico);
    # largo/ancho sueltos siguen aceptándose y ajustan el modelo.
    modelo = modelo or MODELO_F11.con_dimensiones(LARGO_M, ANCHO_M)
    if largo is not None or ancho is not None:
        modelo = modelo.con_dimensiones(
            largo if largo is not None else modelo.largo,
            ancho if ancho is not None else modelo.ancho,
        )
    largo, ancho = modelo.largo, modelo.ancho

    df = pd.read_csv(csv_path)
    faltan = [c for c in COLUMNAS_REQUERIDAS if c not in df.columns]
    if faltan:
        raise ValueError(
            f"El CSV {csv_path} no tiene las columnas requeridas: {faltan}"
        )
    if len(df) == 0:
        raise ValueError(f"El CSV {csv_path} está vacío.")

    if recortar_balon_a_campo:
        df = _recortar_balon(df, largo, ancho)
    df = _filtrar_fuera_del_campo(df, largo, ancho)
    df = filtrar_huecos_largos(df, max_hueco_interp_s)
    df = _filtrar_creible(df, max_edad_interp_s, min_vida_s)

    # Catálogo de etiquetas para no repetir la cadena en cada muestra: una
    # identidad mixta de 1757 muestras metería 1757 veces "A"/"B" en el
    # HTML. Con índices, el coste es un entero por muestra.
    catalogo = sorted(str(v) for v in df["etiqueta"].unique())
    indice_de = {e: i for i, e in enumerate(catalogo)}

    identidades = []
    for id_jugador, grupo in df.sort_values("tiempo_s").groupby("id_jugador"):
        # moda-justificada: solo para el color de RESPALDO y la leyenda.
        # Lo que se pinta es `ets`, la etiqueta de cada observación (ver
        # abajo y docs/pizarra_colapsaba.md). Colapsar aquí y pintar esto
        # era el bug del 27-ago-2026.
        etiquetas = grupo["etiqueta"].mode()
        # Opacidad por antigüedad: las posiciones interpoladas se
        # desvanecen conforme se alejan de una detección real, para que la
        # ficha no aparezca y desaparezca de golpe.
        tiene_reales = "es_real" in grupo.columns and (grupo["es_real"] == 1).any()
        if "es_real" in grupo.columns and not tiene_reales:
            # Solo la ficha de "balón por el aire" llega aquí sin ninguna
            # fila real (el filtro de credibilidad la deja pasar a
            # propósito): va entera a la opacidad mínima, atenuada.
            alfas = [0.35] * len(grupo)
        elif tiene_reales:
            tiempos_reales = grupo.loc[grupo["es_real"] == 1, "tiempo_s"].to_numpy()
            edades = np.min(
                np.abs(grupo["tiempo_s"].to_numpy()[:, None] - tiempos_reales[None, :]),
                axis=1,
            )
            alfas = [
                round(
                    float(max(0.35, 1.0 - 0.65 * (e / max(max_edad_interp_s, 1e-6)))), 2
                )
                for e in edades
            ]
        else:
            alfas = [1.0] * len(grupo)
        # ⚠️ LA ETIQUETA VA POR OBSERVACIÓN, no por identidad.
        #
        # Antes se pintaba la MODA de toda la vida de la identidad, y eso
        # deshacía en el visor la mejora que el pipeline ya hace
        # (`etiquetar_por_observacion`: 15,5 % → 3,2 % de observaciones con
        # el equipo equivocado). Medido en el saque inicial de la parte
        # entera del benjamín: el sistema acertaba el equipo de los ids 6,
        # 10 y 3 en el frame 0 —con márgenes del 62-85 %— y la pizarra los
        # pintaba del contrario, porque más tarde esas identidades se
        # contaminan (58/42, 53/47 y 75/25 de reparto). Se juzgaba al
        # clasificador por un fallo del renderizador.
        #
        # Solo se emite el array cuando la identidad NO es pura: la mayoría
        # lo son y así el HTML no crece por nada.
        etiquetas_muestra = [str(v) for v in grupo["etiqueta"]]
        # Suavizado SOLO del dibujo (ver docstring de la función): el array
        # `ets` que se embebe es el que decide el color en pantalla, nunca
        # se relee para nada más.
        etiquetas_pintadas = _suavizar_parpadeo_visual(
            etiquetas_muestra, suavizado_visual_ventana
        )
        etiquetas_pintadas = histeresis_visual(
            etiquetas_pintadas, list(grupo["tiempo_s"]), histeresis_visual_s
        )
        por_muestra = (
            [indice_de[e] for e in etiquetas_pintadas]
            if len(set(etiquetas_pintadas)) > 1 and not etiqueta_por_identidad
            else None
        )
        identidades.append(
            {
                "id": int(id_jugador),
                # con la histéresis, una identidad que se pinta de UN solo color se pinta del
                # color que dice la histéresis, que puede no ser la moda (rachas cortas)
                "et": (
                    # solo si la ficha se pinta de UN color (sin `ets`) y no se pidió la
                    # escotilla vieja: entonces su color es el de la histéresis, que puede no
                    # ser la moda. Con `ets`, `et` sigue siendo la moda (respaldo y leyenda).
                    str(etiquetas_pintadas[0])
                    if histeresis_visual_s > 0
                    and etiquetas_pintadas
                    and por_muestra is None
                    and not etiqueta_por_identidad
                    else (str(etiquetas.iloc[0]) if len(etiquetas) else "otro")
                ),
                **({"ets": por_muestra} if por_muestra else {}),
                "t": [round(float(v), 2) for v in grupo["tiempo_s"]],
                "x": [round(float(v), 2) for v in grupo["x_m"]],
                "y": [round(float(v), 2) for v in grupo["y_m"]],
                "a": alfas,
                # el balón cruza sus propios huecos (sus reglas son otras)
                **(
                    {"h": max_hueco_balon_s}
                    if str(etiquetas.iloc[0] if len(etiquetas) else "").startswith(
                        "balon"
                    )
                    else {}
                ),
            }
        )

    # El balón, el ÚLTIMO de la lista: el lienzo pinta en orden, así que lo
    # último queda encima. Se garantiza aquí además de en el dibujo (dos
    # pasadas) para que no dependa de una sola pieza.
    identidades.sort(key=lambda i: str(i["et"]).startswith("balon"))

    t_min = float(df["tiempo_s"].min())
    t_max = float(df["tiempo_s"].max())
    paleta = colores_con_equipos(colores_equipo)

    html = (
        _PLANTILLA.replace("__TITULO__", titulo)
        .replace("__DATOS__", json.dumps(identidades, separators=(",", ":")))
        .replace("__COLORES__", json.dumps(paleta, separators=(",", ":")))
        .replace("__CATALOGO__", json.dumps(catalogo, separators=(",", ":")))
        .replace(
            "__LEYENDA__",
            _leyenda(paleta, set(df["etiqueta"].unique()))
            + (
                f"<div>color estable ≥ {histeresis_visual_s:g} s: solo dibujo, "
                "los datos no cambian</div>"
                if histeresis_visual_s > 0
                else ""
            ),
        )
        .replace("__RADIO_M__", f"{radio_m:.2f}")
        .replace("__ESPEJO_X__", "true" if espejar and "x" in espejar else "false")
        .replace("__ESPEJO_Y__", "true" if espejar and "y" in espejar else "false")
        .replace("__LARGO__", str(largo))
        .replace("__ANCHO__", str(ancho))
        .replace("__TMIN__", str(t_min))
        .replace("__TMAX__", str(t_max))
        .replace("__MAX_HUECO__", str(max_hueco_s))
        .replace(
            "__CAMPO__",
            json.dumps(modelo.geometria_dibujo(), separators=(",", ":")),
        )
    )

    salida_html = Path(salida_html)
    salida_html.parent.mkdir(parents=True, exist_ok=True)
    salida_html.write_text(html, encoding="utf-8")
    logger.info(
        "Replay generado: %s (%d identidades, t=%.1f–%.1f s)",
        salida_html,
        sum(1 for i in identidades if not str(i["et"]).startswith("balon")),
        t_min,
        t_max,
    )
    return salida_html


# Plantilla autocontenida. Tokens __X__ sustituidos en generar_replay
# (sin f-strings: las llaves de JS/CSS quedan intactas).
_PLANTILLA = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>__TITULO__</title>
<style>
  /* Paleta oscura: el campo es lo único luminoso de la página, así que
     todo lo demás se aparta. En claro, el blanco de alrededor competía
     con las líneas del campo y cansaba la vista. */
  :root {
    --fondo:#0e1117; --panel:#161b24; --borde:#232a36;
    --texto:#e9edf3; --tenue:#8b95a5; --acento:#4ade80;
  }
  * { box-sizing: border-box }
  body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto,
         sans-serif; background: var(--fondo); color: var(--texto);
         margin: 0; padding: 28px 20px; -webkit-font-smoothing: antialiased; }
  .wrap { max-width: 1080px; margin: 0 auto; }
  .cabecera { display:flex; align-items:baseline; gap:14px; flex-wrap:wrap;
              margin-bottom:16px }
  h1 { font-size: 20px; margin: 0; font-weight: 650; letter-spacing:-0.01em }
  .sub { color: var(--tenue); font-size: 13px; margin:0 }
  .card { background: var(--panel); border:1px solid var(--borde);
          border-radius: 16px; padding: 16px;
          box-shadow: 0 8px 30px rgba(0,0,0,.35); }
  canvas { width: 100%; height: auto; display: block; border-radius: 10px; }
  .controles { display: flex; align-items: center; gap: 14px; margin-top: 14px;
               flex-wrap: wrap; }
  button { font: 600 14px/1 inherit; padding: 10px 18px; border-radius: 10px;
           border: 0; background: var(--acento); color:#08120b;
           cursor: pointer; transition: filter .15s, transform .05s; }
  button:hover { filter: brightness(1.08) }
  button:active { transform: translateY(1px) }
  select { font: 13px/1 inherit; padding: 8px 10px; border-radius: 9px;
           border: 1px solid var(--borde); background:#0f141c; color:var(--texto) }
  /* La barra de tiempo: fina, con el pulgar bien visible sobre el campo */
  input[type=range] { flex: 1; min-width: 220px; height:4px; -webkit-appearance:none;
                      background: var(--borde); border-radius:2px; outline:none }
  input[type=range]::-webkit-slider-thumb { -webkit-appearance:none;
    width:15px; height:15px; border-radius:50%; background:var(--texto);
    cursor:pointer; box-shadow:0 0 0 4px rgba(233,237,243,.15) }
  /* Cifras tabulares: sin esto el reloj "baila" al pasar de 9 a 10 */
  .reloj { font-variant-numeric: tabular-nums; font-weight: 700; font-size: 15px;
           min-width: 128px; letter-spacing:.01em }
  .leyenda { display: flex; gap: 18px; font-size: 12.5px; color: var(--tenue);
             margin-top: 14px; padding-top:13px; border-top:1px solid var(--borde);
             flex-wrap: wrap; align-items:center }
  .leyenda span { display: inline-flex; align-items: center; gap: 7px; }
  .punto { width: 11px; height: 11px; border-radius: 50%; display: inline-block;
           box-shadow: 0 0 0 1.5px rgba(255,255,255,.35) }
</style>
</head>
<body>
<div class="wrap">
  <h1>__TITULO__</h1>
  <div class="sub" id="meta"></div>
  <div class="card">
    <canvas id="campo"></canvas>
    <div class="controles">
      <button id="play">▶</button>
      <select id="vel">
        <option value="0.25">0.25×</option><option value="0.5">0.5×</option>
        <option value="1" selected>1×</option><option value="2">2×</option>
        <option value="4">4×</option><option value="8">8×</option>
      </select>
      <input type="range" id="barra" min="0" max="1000" value="0">
      <div class="reloj"><span id="reloj">--:--</span> / <span id="fin">--:--</span></div>
    </div>
    <div class="leyenda">
      __LEYENDA__
    </div>
  </div>
</div>
<script>
const DATOS = __DATOS__;
const COLORES = __COLORES__;
const CATALOGO = __CATALOGO__;
const LARGO = __LARGO__, ANCHO = __ANCHO__;
const CAMPO = __CAMPO__;
const TMIN = __TMIN__, TMAX = __TMAX__;
const MAX_HUECO = __MAX_HUECO__;
const PAD = 5;              // metros de margen alrededor del campo
const ESCALA = 10;          // píxeles por metro (canvas interno)
// Radio del círculo del jugador, en METROS. Bajado de 1,1 a 0,8 el
// 11-ago-2026 por feedback perceptual: una ficha grande SOBREVENDE la
// precisión del sistema. La incertidumbre real de una posición va de
// ±0,11 m junto a la cámara a ±1,85 m en el fondo, así que un círculo
// gordo y nítido promete una exactitud que no tenemos.
const RADIO_M = __RADIO_M__;

const canvas = document.getElementById('campo');
const W = (LARGO + 2 * PAD) * ESCALA, H = (ANCHO + 2 * PAD) * ESCALA;
canvas.width = W; canvas.height = H;
const ctx = canvas.getContext('2d');
// Espejado de la VISTA (no de los datos): sirve para que el replay se
// vea con la misma orientación que el vídeo y comparar sea inmediato.
const ESPEJO_X = __ESPEJO_X__, ESPEJO_Y = __ESPEJO_Y__;
const px = (x) => ((ESPEJO_X ? LARGO - x : x) + PAD) * ESCALA;
const py = (y) => ((ESPEJO_Y ? ANCHO - y : y) + PAD) * ESCALA;

// Punteros por identidad para buscar el par de keyframes que envuelve a T
const punteros = DATOS.map(() => 0);

// El campo se dibuja de la GEOMETRÍA del modelo (CAMPO), no de
// constantes: así un partido de F7 sale con su círculo de 6 m y sus
// áreas de 26x12, y no con las medidas de un campo de F11.
// Rectángulo dado en METROS por dos esquinas. NO se puede usar
// fillRect(px(x), py(y), ancho, alto): con el espejado activo px(x) deja
// de ser la esquina izquierda y el rectángulo se dibuja hacia el lado
// contrario (era el bug de las áreas en las variantes espejadas).
// Pasando las DOS esquinas por px/py, el volteo sale coherente solo.
function rectCampo(x, y, ancho, alto, relleno) {
  const x1 = px(x), x2 = px(x + ancho), y1 = py(y), y2 = py(y + alto);
  const izq = Math.min(x1, x2), arr = Math.min(y1, y2);
  if (relleno) ctx.fillRect(izq, arr, Math.abs(x2 - x1), Math.abs(y2 - y1));
  else ctx.strokeRect(izq, arr, Math.abs(x2 - x1), Math.abs(y2 - y1));
}

function dibujarCampo() {
  // Césped con degradado suave: un verde plano se ve a plástico, y el
  // degradado da profundidad sin robar atención a las fichas.
  const cesped = ctx.createLinearGradient(0, 0, 0, H);
  cesped.addColorStop(0, '#2f7d4a');
  cesped.addColorStop(1, '#256b3e');
  ctx.fillStyle = cesped;
  ctx.fillRect(0, 0, W, H);
  // Bandas de siega, más sutiles que antes (0.045 se veía a rayas)
  ctx.fillStyle = 'rgba(255,255,255,0.028)';
  for (let i = 0; i < 12; i += 2)
    rectCampo(i * LARGO / 12, 0, LARGO / 12, ANCHO, true);
  // Viñeta: oscurece las esquinas y centra la mirada en el juego
  const v = ctx.createRadialGradient(W/2, H/2, Math.min(W,H)*0.35,
                                     W/2, H/2, Math.max(W,H)*0.75);
  v.addColorStop(0, 'rgba(0,0,0,0)');
  v.addColorStop(1, 'rgba(0,0,0,0.22)');
  ctx.fillStyle = v; ctx.fillRect(0, 0, W, H);

  // Líneas: blanco algo translúcido y extremos redondeados. El blanco
  // puro a 2 px se ve duro y compite con las fichas.
  ctx.strokeStyle = 'rgba(255,255,255,0.80)';
  ctx.fillStyle = 'rgba(255,255,255,0.80)';
  ctx.lineWidth = Math.max(1.4, ESCALA * 0.11);
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  for (const [[x1, y1], [x2, y2]] of CAMPO.lineas) {
    ctx.beginPath(); ctx.moveTo(px(x1), py(y1)); ctx.lineTo(px(x2), py(y2)); ctx.stroke();
  }
  for (const c of CAMPO.circulos) {
    ctx.beginPath(); ctx.arc(px(c.cx), py(c.cy), c.r * ESCALA, 0, 7); ctx.stroke();
  }
  // El arco se muestrea en METROS y cada punto pasa por px/py: ctx.arc
  // conserva el sentido angular al voltear y el frontal del área salía
  // mirando al revés.
  for (const a of CAMPO.arcos) {
    ctx.beginPath();
    for (let k = 0; k <= 24; k++) {
      const th = a.desde + (a.hasta - a.desde) * k / 24;
      const X = px(a.cx + a.r * Math.cos(th)), Y = py(a.cy + a.r * Math.sin(th));
      k ? ctx.lineTo(X, Y) : ctx.moveTo(X, Y);
    }
    ctx.stroke();
  }
  for (const [x, y] of CAMPO.puntos) {
    ctx.beginPath(); ctx.arc(px(x), py(y), 3, 0, 7); ctx.fill();
  }
  for (const p of CAMPO.porterias) {
    rectCampo(p.x, p.y, p.ancho, p.alto, false);
  }
}

function posicionEn(ident, i, T) {
  // Avanza el puntero hasta el último keyframe con t <= T (con rebobinado)
  const ts = ident.t;
  let p = punteros[i];
  if (p >= ts.length || ts[p] > T) p = 0;
  while (p + 1 < ts.length && ts[p + 1] <= T) p++;
  punteros[i] = p;
  if (ts[p] > T) return null;                       // aún no ha aparecido
  const alfa = ident.a ? ident.a[p] : 1;
  if (p === ts.length - 1)
    return ts[p] >= T - 0.25 ? [ident.x[p], ident.y[p], alfa, p] : null;
  const dt = ts[p + 1] - ts[p];
  if (dt > (ident.h !== undefined ? ident.h : MAX_HUECO)) return null;  // hueco: no se inventa
  const a = dt > 0 ? (T - ts[p]) / dt : 0;
  const alfaSig = ident.a ? ident.a[p + 1] : 1;
  return [ident.x[p] + a * (ident.x[p+1] - ident.x[p]),
          ident.y[p] + a * (ident.y[p+1] - ident.y[p]),
          alfa + a * (alfaSig - alfa), p];
}

function dibujar(T) {
  dibujarCampo();
  ctx.font = 'bold ' + (RADIO_M * ESCALA) + 'px -apple-system, sans-serif';
  ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  // DOS PASADAS: primero las personas y DESPUÉS el balón, para que el balón
  // quede SIEMPRE por encima. En una sola pasada el orden era el de DATOS y
  // el balón se escondía bajo la ficha del jugador que lo llevaba: un
  // problema de dibujo, no de datos (2-oct-2026).
  const visibles = [];
  for (let i = 0; i < DATOS.length; i++) {
    const pos = posicionEn(DATOS[i], i, T);
    if (!pos) continue;
    // La etiqueta del INSTANTE, no la de toda la vida de la identidad.
    const etq = DATOS[i].ets ? CATALOGO[DATOS[i].ets[pos[3]]] : DATOS[i].et;
    visibles.push([i, pos, etq]);
  }
  const esFichaBalon = (etq) => etq === 'balon' || etq === 'balon_aereo';
  const orden = visibles.filter(v => !esFichaBalon(v[2]))
    .concat(visibles.filter(v => esFichaBalon(v[2])));
  for (const [i, pos, etq] of orden) {
    const [relleno, borde] = COLORES[etq] || COLORES['otro'];
    // Transparencia por antigüedad: cuanto más lejos está la posición de
    // una detección real, más se desvanece la ficha (aparecer/desaparecer
    // de golpe se lee como un fallo; el desvanecido se lee como "aquí el
    // sistema ya no lo ve").
    const opacidad = pos.length > 2 ? pos[2] : 1;
    ctx.save();
    ctx.globalAlpha = opacidad;
    ctx.beginPath();
    ctx.shadowColor = 'rgba(0,0,0,0.45)';
    ctx.shadowBlur = 6; ctx.shadowOffsetY = 2;
    // El balón se pinta a la mitad de radio: es un objeto, no una persona
    const esBalon = etq === 'balon' || etq === 'balon_aereo';
    ctx.arc(px(pos[0]), py(pos[1]), RADIO_M * ESCALA * (esBalon ? 0.5 : 1), 0, 7);
    ctx.fillStyle = relleno; ctx.fill();
    // La sombra es solo del disco: sobre el borde y el número la
    // emborronaría y el id dejaría de leerse.
    ctx.shadowColor = 'transparent'; ctx.shadowBlur = 0; ctx.shadowOffsetY = 0;
    ctx.strokeStyle = borde; ctx.lineWidth = 1.5; ctx.stroke();
    if (!esBalon) {
      ctx.fillStyle = 'rgba(255,255,255,0.95)';
      ctx.fillText(DATOS[i].id, px(pos[0]), py(pos[1]) + 0.5);
    }
    ctx.restore();
  }
}

// ── Reproducción ──
// Driver con setInterval + tiempo real transcurrido (performance.now):
// requestAnimationFrame se congela en pestañas de fondo y el replay debe
// seguir avanzando (típico: replay en una pantalla, vídeo real en otra).
let T = TMIN, temporizador = null, ultimo = null;
const btn = document.getElementById('play');
const vel = document.getElementById('vel');
const barra = document.getElementById('barra');
const reloj = document.getElementById('reloj');

function mmss(t) {
  const m = Math.floor(t / 60), s = Math.floor(t % 60);
  return String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
}
function refrescarUI() {
  reloj.textContent = mmss(T);
  barra.value = Math.round(1000 * (T - TMIN) / Math.max(TMAX - TMIN, 1e-9));
}
function paso() {
  const ahora = performance.now();
  T += (ahora - ultimo) / 1000 * parseFloat(vel.value);
  ultimo = ahora;
  if (T >= TMAX) { T = TMAX; alternar(false); }
  dibujar(T); refrescarUI();
}
function alternar(estado) {
  const activar = estado === undefined ? temporizador === null : estado;
  btn.textContent = activar ? '⏸' : '▶';
  if (activar && temporizador === null) {
    if (T >= TMAX) T = TMIN;   // replay desde el principio si estaba al final
    ultimo = performance.now();
    temporizador = setInterval(paso, 33);
  } else if (!activar && temporizador !== null) {
    clearInterval(temporizador);
    temporizador = null;
  }
}
btn.addEventListener('click', () => alternar());
document.addEventListener('keydown', (e) => {
  if (e.code === 'Space') { e.preventDefault(); alternar(); }
});
barra.addEventListener('input', () => {
  T = TMIN + (TMAX - TMIN) * barra.value / 1000;
  dibujar(T); reloj.textContent = mmss(T);
});

document.getElementById('fin').textContent = mmss(TMAX);
document.getElementById('meta').textContent =
  DATOS.filter(d => !String(d.et).startsWith('balon')).length +
  ' identidades · tramo ' + mmss(TMIN) + '–' + mmss(TMAX) +
  ' (reloj del vídeo) · generado por Tactical Lens';
dibujar(T); refrescarUI();
</script>
</body>
</html>
"""
