"""Bloque 2a: el portero por TRAMO sostenido, con los lados deducidos del propio CSV."""

import numpy as np
import pandas as pd

from src.team_classification.portero_por_tramo import (
    ParametrosPorteroTramo,
    aplicar_portero_por_tramo,
    lados_desde_csv,
)


def _filas(ident, ts, x, etiqueta, y=32.0, real=1):
    return [{"frame": int(round(t * 25)), "tiempo_s": round(float(t), 2), "id_jugador": ident,
             "equipo": 0 if etiqueta.endswith("A") else 1, "etiqueta": etiqueta,
             "x_m": float(x), "y_m": y, "es_real": real} for t in ts]  # fmt: skip


def _partido(t_portero: float) -> pd.DataFrame:
    """Blancos (A) defienden x=100 y viven a la derecha; negros (B) a la izquierda. El portero de A
    sale con el color de B y está etiquetado «B»; en su identidad hay también un negro de campo.
    """
    ts = np.arange(0, 6, 0.12)
    filas = []
    for k in range(4):
        filas += _filas(10 + k, ts, 70 + 3 * k, "A", y=10 + 10 * k)
        filas += _filas(20 + k, ts, 30 - 3 * k, "B", y=10 + 10 * k)
    filas += _filas(30, ts, 5, "portero_B")  # el portero de B, ya coronado
    # la quimera: 0-t s es el portero de A (x=97), luego un negro de campo en el medio
    tp = ts[ts < t_portero]
    filas += _filas(1, tp, 97, "B")
    filas += _filas(1, ts[ts >= t_portero], 45, "B", y=20)
    return pd.DataFrame(filas)


def test_los_lados_salen_de_donde_viven_los_jugadores_de_campo():
    p = ParametrosPorteroTramo(activo=True)
    assert lados_desde_csv(_partido(3.0), 100, 64, p) == ("B", "A")
    espejo = _partido(3.0).assign(
        x_m=lambda d: 100 - d.x_m
    )  # cambio de campo en el descanso
    assert lados_desde_csv(espejo, 100, 64, p) == ("A", "B")


def test_un_tramo_sostenido_se_parte_y_se_corona_sin_tocar_el_resto():
    df = _partido(3.0)
    nuevo, inf = aplicar_portero_por_tramo(
        df, 100, 64, ParametrosPorteroTramo(activo=True)
    )
    assert inf["tramos"] == 1 and inf["lados"] == ["B", "A"]
    portero = nuevo[nuevo.etiqueta == "portero_A"]
    assert set(portero.x_m) == {97.0}
    assert (
        portero.id_jugador.nunique() == 1 and portero.id_jugador.iloc[0] != 1
    )  # identidad nueva
    assert (portero.equipo == 0).all()
    resto = nuevo[nuevo.id_jugador == 1]
    assert set(resto.etiqueta) == {"B"} and set(resto.x_m) == {
        45.0
    }  # el negro sigue negro
    assert len(nuevo) == len(df)


def test_un_momento_de_ultimo_hombre_no_corona_y_apagado_no_hace_nada():
    corto = _partido(0.6)  # 0,6 s de último hombre: un defensa en un córner
    _, inf = aplicar_portero_por_tramo(
        corto, 100, 64, ParametrosPorteroTramo(activo=True)
    )
    assert inf["tramos"] == 0
    df = _partido(3.0)
    mismo, inf = aplicar_portero_por_tramo(
        df, 100, 64, ParametrosPorteroTramo(activo=False)
    )
    assert inf["tramos"] == 0 and mismo is df


def test_lejos_de_la_linea_no_corona_aunque_dure():
    df = _partido(3.0)
    p = ParametrosPorteroTramo(
        activo=True, max_dist_linea_m=2.0
    )  # el portero está a 3 m
    _, inf = aplicar_portero_por_tramo(df, 100, 64, p)
    assert inf["tramos"] == 0
