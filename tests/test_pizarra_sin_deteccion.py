"""Bloque 1a (docs/autopsia_f11.md): lo que no se ve no se pinta; la medida ve lo que el dibujo."""

import json
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import linea_base_mision as lb  # noqa: E402

from src.report import replay_tactico as rt  # noqa: E402


def _fila(ident, t, real, etiqueta="A", x=30.0):
    return {"frame": int(round(t * 25)), "tiempo_s": round(t, 2), "id_jugador": ident,
            "etiqueta": etiqueta, "x_m": x, "y_m": 30.0, "es_real": real}  # fmt: skip


def _csv(tmp_path) -> Path:
    filas = []
    # identidad 1: reales 0-3 s, hueco CORTO (0,36 s) con interpoladas, reales, hueco LARGO (2 s)
    t = [round(0.12 * k, 2) for k in range(26)]  # 0 … 3,0
    filas += [_fila(1, v, 1) for v in t]
    filas += [_fila(1, v, 0) for v in (3.12, 3.24)]  # hueco 3,0 → 3,36: corto
    filas += [_fila(1, round(3.36 + 0.12 * k, 2), 1) for k in range(10)]  # 3,36 … 4,44
    filas += [
        _fila(1, round(4.56 + 0.12 * k, 2), 0) for k in range(16)
    ]  # hueco 4,44 → 6,48
    filas += [_fila(1, round(6.48 + 0.12 * k, 2), 1) for k in range(20)]
    # el balón, sin filas reales en un tramo (su relleno es otro)
    filas += [_fila(-1, round(0.5 * k, 2), 1, etiqueta="balon") for k in range(10)]
    ruta = tmp_path / "pos.csv"
    pd.DataFrame(filas).to_csv(ruta, index=False)
    return ruta


def test_la_medida_usa_los_mismos_umbrales_que_el_dibujo():
    assert lb.MAX_HUECO_S is rt.MAX_HUECO_S
    assert rt.MAX_HUECO_S <= 0.25 and rt.MAX_HUECO_INTERP_S == 0.5


def test_quita_las_interpoladas_del_hueco_largo_y_deja_las_del_corto(tmp_path):
    df = pd.read_csv(_csv(tmp_path))
    quedan = rt.filtrar_huecos_largos(df, 0.5)
    interp = set(quedan[(quedan.es_real == 0) & (quedan.id_jugador == 1)].tiempo_s)
    assert interp == {3.12, 3.24}
    assert len(quedan[quedan.es_real == 1]) == len(df[df.es_real == 1])  # ninguna real
    assert rt.filtrar_huecos_largos(df, None) is df


def test_el_html_y_la_medida_pintan_las_mismas_muestras(tmp_path):
    ruta = _csv(tmp_path)
    html = rt.generar_replay(
        ruta, tmp_path / "r.html", largo=62, ancho=40, min_vida_s=0
    ).read_text()
    datos = json.loads(re.search(r"const DATOS = (\[.*?\]);\n", html).group(1))
    ficha = next(d for d in datos if d["id"] == 1)
    medida = lb.lo_que_pinta(ruta, 62, 40, None, None)
    assert ficha["t"] == list(medida[medida.id_jugador == 1].tiempo_s)
    assert not any(4.5 < v < 6.4 for v in ficha["t"])  # el hueco largo no se rellena
    assert "h" not in ficha  # una ficha de jugador usa MAX_HUECO_S
    # las interpoladas del hueco corto se pintan, y más tenues que las reales
    assert min(a for t, a in zip(ficha["t"], ficha["a"]) if t in (3.12, 3.24)) < 1.0
    assert re.search(r"const MAX_HUECO = 0\.25;", html)
    balon = next(d for d in datos if str(d["et"]).startswith("balon"))
    assert balon["h"] == rt.MAX_HUECO_BALON_S  # el balón conserva su hueco visual
