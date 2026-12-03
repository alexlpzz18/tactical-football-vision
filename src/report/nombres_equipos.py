"""Qué etiqueta (A o B) es cada equipo con NOMBRE, por el color que guarda el meta.

Problema (1-dic-2026): A y B salen del orden de los grupos del clasificador, que es arbitrario en
cada pasada. Con los cachés de la opción 1 del alevín B, el equipo negro salió como A (en
producción era B), y el informe y la demo, que daban por hecho «A = Blancos», habrían puesto los
nombres al revés sin avisar.

Solución: el meta de cada pasada guarda el color prototipo de cada etiqueta (`colores_equipo`), y
quien hace el informe sabe de qué color viste cada equipo. Se elige la asignación (A→primer nombre
o A→segundo nombre) que mejor casa el TONO de los prototipos con el de las referencias. Cada
referencia pesa por su saturación: un blanco no tiene tono y no vota; decide el equipo de color.

Medido en las tres pasadas del alevín B que hay hoy: los prototipos son pasteles (#b7e2eb tono
192° y #c6ebd6 tono 146° en producción), pero el verde de referencia (tono ~123°) cae siempre
claramente más cerca del prototipo verdoso.

⚠️ (3-dic-2026, corrección de Alex) el rival del alevín B viste de NEGRO, no de verde oscuro. Un
negro no tiene tono ni saturación y no votaría: la referencia #1f6b3a es el tono VERDOSO que toma
su prototipo en la feature (el césped se cuela en un recorte oscuro de 15-40 px), no el de su
camiseta.
"""

import colorsys
import logging

import pandas as pd

logger = logging.getLogger(__name__)

_INTERCAMBIO = {"A": "B", "B": "A", "portero_A": "portero_B", "portero_B": "portero_A"}


def _hsv(hex_color: str) -> tuple[float, float, float]:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) / 255 for i in (0, 2, 4))  # noqa: E203
    return colorsys.rgb_to_hsv(r, g, b)


def _distancia_tono(a: float, b: float) -> float:
    """Distancia circular entre dos tonos en [0, 1), normalizada a [0, 1]."""
    d = abs(a - b) % 1.0
    return min(d, 1.0 - d) * 2.0


def hay_que_intercambiar(colores_equipo: dict | None, referencias: list[str]) -> bool:
    """True si la etiqueta A corresponde a la SEGUNDA referencia (y B a la primera).

    `colores_equipo`: {"A": "#rrggbb", "B": "#rrggbb"} del meta (o None: no se toca nada).
    `referencias`: [color del equipo que debe ser A, color del que debe ser B].
    """
    if not colores_equipo or "A" not in colores_equipo or "B" not in colores_equipo:
        return False
    proto = {e: _hsv(colores_equipo[e]) for e in ("A", "B")}
    refs = [_hsv(c) for c in referencias]

    def coste(orden: tuple[str, str]) -> float:
        # cada referencia, contra el prototipo que le tocaría; pesa por su saturación
        return sum(
            ref[1] * proto[e][1] * _distancia_tono(ref[0], proto[e][0])
            for ref, e in zip(refs, orden)
        )

    directo, cruzado = coste(("A", "B")), coste(("B", "A"))
    if abs(directo - cruzado) < 1e-6:
        logger.warning(
            "Los colores no deciden qué equipo es cada etiqueta (%s): se deja A/B como sale",
            colores_equipo,
        )
        return False
    return cruzado < directo


def intercambiar_etiquetas(df: pd.DataFrame) -> pd.DataFrame:
    """Copia del CSV de posiciones con A↔B (y sus porteros) intercambiados."""
    return df.assign(etiqueta=df.etiqueta.map(lambda e: _INTERCAMBIO.get(e, e)))


def colores_del_meta(csv) -> dict | None:
    """`colores_equipo` del meta que acompaña a un CSV de posiciones, o None si no lo hay.

    Prueba las dos convenciones del repo: `posiciones_X.csv` → `meta_X.json` (banco) y
    `posiciones_X.csv` → `posiciones_X_meta.json` (processor).
    """
    import json
    from pathlib import Path

    csv = Path(csv)
    for meta in (
        csv.with_name(
            csv.name.replace("posiciones_", "meta_").replace(".csv", ".json")
        ),
        csv.with_name(csv.stem + "_meta.json"),
    ):
        if meta.exists():
            return json.loads(meta.read_text()).get("colores_equipo")
    return None
