"""El PORTERO por TRAMO sostenido, no por identidad entera (bloque 2a, docs/autopsia_f11.md).

Problema (alevín B, 3-dic-2026): el portero de los blancos viste de verde y el color lo junta con
los NEGROS (el rival). La regla de siempre (`aplicar_regla_portero_ultimo_hombre`) corona
IDENTIDADES enteras, y la suya es una quimera: la 885 dura 414 s, mezcla 1.829 filas A con 1.600
B y es último hombre solo el 17 % del tiempo. No se corona, se queda con su color y cuenta como un
negro de campo: `portero_A` existe en el 64 % de los frames y `portero_B` en el 99,8 %.

Qué hace esto, sobre el CSV ya etiquetado (antes de quitar fantasmas):

1. Qué equipo defiende cada portería se DEDUCE del propio CSV de la pasada (cada parte es una
   pasada, así que se deduce por mitad y el cambio de campo del descanso no lo rompe), por el
   SEGUNDO más profundo de cada lado (`porteros.lados_por_ultimo_defensa`).
2. En cada frame sin portero coronado en ese lado, el CANDIDATO es la fila real más profunda (más
   cerca de la línea de gol) dentro del campo y del área.
3. Un TRAMO es una racha de frames en los que la misma identidad es el candidato (huecos ≤
   `hueco_max_s`). Si dura ≥ `min_s` y su mediana está a ≤ `max_dist_linea_m` de la línea de gol,
   ese tramo es el portero: sus filas (reales e interpoladas) pasan a una identidad NUEVA con
   etiqueta `portero_X`. Partir (y no reetiquetar filas sueltas) es lo que evita que la ficha
   parpadee de color: el contrafactual fila a fila subía los cambios A↔B de 87 a 144/min.

Las dos puertas contra el balón parado (córner, falta): la duración (`min_s`) y la cercanía a la
línea (`max_dist_linea_m`); un defensa o un atacante es el más profundo un momento, el portero se
queda.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

_EQUIPOS = {"A": "A", "B": "B", "portero_A": "A", "portero_B": "B"}


@dataclass
class ParametrosPorteroTramo:
    activo: bool = False
    min_s: float = 1.0
    hueco_max_s: float = 0.5
    max_dist_linea_m: float = 16.5
    fondo_area_m: float = 16.5
    ancho_area_m: float = 40.32
    # Solo se corona un tramo etiquetado como del RIVAL (el fallo que esto arregla: el portero que
    # viste como el rival cuenta para él). Un tramo de un defensa propio ya cuenta para su equipo;
    # coronarlo solo cambiaría su papel, y en la hoja de 40 tramos con 1 s eran 15 de 15 defensas,
    # no el portero.
    solo_si_rival: bool = True

    @classmethod
    def desde_dict(cls, d: dict | None) -> "ParametrosPorteroTramo":
        d = d or {}
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


def lados_desde_csv(
    df: pd.DataFrame, largo: float, ancho: float, p: ParametrosPorteroTramo
):
    """(equipo que defiende x = 0, equipo que defiende x = largo), o None si no se decide.

    Por el SEGUNDO más profundo de cada lado (`porteros.lados_por_ultimo_defensa`): la x media de
    los jugadores de campo no decide en la 1.ª parte del alevín B (66,0 contra 64,3 m).
    """
    from src.team_classification.porteros import lados_por_ultimo_defensa

    r = df[(df.es_real == 1) & df.etiqueta.isin(list(_EQUIPOS))]
    return lados_por_ultimo_defensa(
        r.tiempo_s.to_numpy(), r.etiqueta.map(_EQUIPOS).to_numpy(), r.x_m.to_numpy(),
        r.y_m.to_numpy(), largo, ancho,
    )  # fmt: skip


def tramos_de_portero(
    df: pd.DataFrame, largo: float, ancho: float, lados, p: ParametrosPorteroTramo
) -> list[tuple[int, str, float, float]]:
    """[(id, equipo, t_inicio, t_fin)] de los tramos sostenidos de último hombre en el área."""
    y0, y1 = ancho / 2 - p.ancho_area_m / 2, ancho / 2 + p.ancho_area_m / 2
    r = df[
        (df.es_real == 1)
        & df.etiqueta.isin(list(_EQUIPOS))
        & df.x_m.between(0, largo)
        & df.y_m.between(y0, y1)
    ]
    tramos = []
    for equipo, alto in ((lados[0], False), (lados[1], True)):
        dist = (largo - r.x_m) if alto else r.x_m
        sub = r[dist <= p.fondo_area_m].assign(dist=dist)
        coronado = set(sub[sub.etiqueta == f"portero_{equipo}"].frame)
        cand = sub.sort_values("dist").groupby("frame").head(1)
        cand = cand[~cand.frame.isin(coronado)]
        if p.solo_si_rival:
            cand = cand[cand.etiqueta.map(_EQUIPOS) != equipo]
        cand = cand.sort_values(["id_jugador", "tiempo_s"])
        for ident, g in cand.groupby("id_jugador"):
            t, d = g.tiempo_s.to_numpy(), g.dist.to_numpy()
            cortes = np.flatnonzero(np.diff(t) > p.hueco_max_s) + 1
            for a, b in zip(np.r_[0, cortes], np.r_[cortes, len(t)]):
                if (
                    t[b - 1] - t[a] >= p.min_s
                    and np.median(d[a:b]) <= p.max_dist_linea_m
                ):
                    tramos.append((int(ident), equipo, float(t[a]), float(t[b - 1])))
    return tramos


def aplicar_portero_por_tramo(
    df: pd.DataFrame, largo: float, ancho: float, p: ParametrosPorteroTramo
) -> tuple[pd.DataFrame, dict]:
    """(CSV con los tramos de portero partidos en identidades nuevas, informe)."""
    informe = {"tramos": 0, "filas": 0, "lados": None}
    if not p.activo or df.empty:
        return df, informe
    lados = lados_desde_csv(df, largo, ancho, p)
    informe["lados"] = list(lados) if lados else None
    if lados is None:
        logger.warning("Portero por tramo: lados no concluyentes, no se aplica")
        return df, informe
    tramos = tramos_de_portero(df, largo, ancho, lados, p)
    df = df.copy()
    siguiente = int(df.id_jugador.max()) + 1
    for ident, equipo, t0, t1 in tramos:
        m = (df.id_jugador == ident) & df.tiempo_s.between(t0, t1)
        if (df.loc[m, "etiqueta"] == f"portero_{equipo}").all():
            continue
        df.loc[m, "id_jugador"] = siguiente
        df.loc[m, "etiqueta"] = f"portero_{equipo}"
        if "equipo" in df.columns:
            df.loc[m, "equipo"] = 0 if equipo == "A" else 1
        siguiente += 1
        informe["tramos"] += 1
        informe["filas"] += int(m.sum())
    logger.info(
        "Portero por tramo: %d tramos (%d filas) partidos y coronados; %s defiende x=0",
        informe["tramos"],
        informe["filas"],
        lados[0],
    )
    return df, informe
