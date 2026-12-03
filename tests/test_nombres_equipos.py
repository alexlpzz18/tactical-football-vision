"""A/B salen arbitrarios en cada pasada: los nombres se ponen por el color del meta (1-dic-2026)."""

import pandas as pd

from src.report.nombres_equipos import hay_que_intercambiar, intercambiar_etiquetas

REF = [
    "#ffffff",
    "#1f6b3a",
]  # Blancos, Negros (alevín B; el tono verdoso de su prototipo)


def test_produccion_del_alevin_b_no_se_toca():
    # meta de la pasada con los cachés de producción: A es el prototipo azulado (blancos)
    assert not hay_que_intercambiar({"A": "#b7e2eb", "B": "#c6ebd6"}, REF)


def test_la_pasada_conf010_con_el_negro_en_A_se_intercambia():
    assert hay_que_intercambiar({"A": "#c6ebd6", "B": "#b7e2eb"}, REF)
    assert hay_que_intercambiar({"A": "#d5ebd6", "B": "#a9c8eb"}, REF)  # parte 2


def test_sin_meta_o_sin_tono_no_se_toca():
    assert not hay_que_intercambiar(None, REF)
    assert not hay_que_intercambiar({"A": "#808080", "B": "#808080"}, REF)


def test_intercambiar_lleva_tambien_a_los_porteros():
    df = pd.DataFrame({"etiqueta": ["A", "portero_B", "staff", "B"]})
    assert intercambiar_etiquetas(df).etiqueta.tolist() == [
        "B",
        "portero_A",
        "staff",
        "A",
    ]
