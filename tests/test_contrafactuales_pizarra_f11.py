"""Bloque 1: quitar solo interpoladas de huecos largos, portero por fotograma, saltos."""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from autopsia_saltos import clase_en  # noqa: E402
from contrafactuales_pizarra_f11 import (  # noqa: E402
    portero_por_frame,
    quitar_interpoladas_largas,
)


def _fila(ident, t, real, x=10.0, y=32.0, etiqueta="A"):
    return {"frame": int(round(t * 10)), "tiempo_s": t, "id_jugador": ident,
            "etiqueta": etiqueta, "x_m": x, "y_m": y, "es_real": real}  # fmt: skip


def test_quita_solo_las_interpoladas_de_huecos_largos():
    # hueco corto (0,3 s: 1 interpolada) y hueco largo (1,0 s: 4 interpoladas)
    ts_real = [0.0, 0.1, 0.4, 0.5, 1.5]
    filas = [_fila(1, t, 1) for t in ts_real]
    filas += [_fila(1, t, 0) for t in (0.2, 0.3)] + [
        _fila(1, t, 0) for t in (0.6, 0.8, 1.0, 1.3)
    ]
    df = pd.DataFrame(filas)
    quedan = quitar_interpoladas_largas(df, 0.5)
    assert set(quedan[quedan.es_real == 0].tiempo_s) == {0.2, 0.3}
    assert len(quedan[quedan.es_real == 1]) == 5  # ninguna real se toca
    assert len(quitar_interpoladas_largas(df, None)) == len(df)


def test_portero_por_frame_corona_al_mas_profundo_del_area_si_no_hay_portero():
    df = pd.DataFrame([
        _fila(1, 0.1, 1, x=96.0, etiqueta="B"),  # el más profundo del área alta: portero de A
        _fila(2, 0.1, 1, x=90.0, etiqueta="B"),
        _fila(3, 0.2, 1, x=97.0, etiqueta="portero_A"),  # este frame ya tiene portero
        _fila(4, 0.2, 1, x=99.0, etiqueta="B"),
        _fila(5, 0.3, 1, x=103.0, etiqueta="B"),  # fuera del campo: no cuenta
        _fila(6, 0.4, 0, x=97.0, etiqueta="B"),  # interpolada: no cuenta
    ])  # fmt: skip
    nuevo, n = portero_por_frame(df, 100, 64, "A", "B")
    assert n == 1
    assert nuevo.loc[0, "etiqueta"] == "portero_A"
    assert list(nuevo.etiqueta[1:]) == ["B", "portero_A", "B", "B", "B"]


def test_clase_en_distingue_reenganche_lejano_de_hueco_plausible():
    fps = 10.0
    # caja (mx, my, x1, y1, x2, y2, conf): pie en ((x1 + x2) / 2, y2)
    cache = {
        0: [(10.0, 10.0, 100, 100, 110, 130, 0.9)],
        1: [(10.1, 10.0, 101, 100, 111, 130, 0.9)],
        11: [
            (30.0, 10.0, 400, 100, 410, 130, 0.9)
        ],  # 1 s después, 20 m y 300 px más allá
        12: [(10.5, 10.0, 104, 100, 114, 130, 0.9)],
    }
    lejos = [(0, 0), (1, 0), (11, 0)]
    cerca = [(0, 0), (1, 0), (12, 0)]
    assert clase_en(lejos, cache, fps, 0.6) == "hueco_reengancha_lejos"
    assert clase_en(cerca, cache, fps, 0.6) == "hueco_plausible"
    assert (
        clase_en(cerca, cache, fps, 3.5) == "borde_identidad"
    )  # hueco a 2,85 s, fin a 2,3 s
    assert clase_en(cerca, cache, fps, 10.0) == "sin_hueco"
