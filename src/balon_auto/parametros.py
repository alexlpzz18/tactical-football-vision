"""Parámetros del rastreador.

Distancias en píxeles de una imagen de 2560 de ancho y velocidades por frame a 25 fps: `escalar`
convierte la imagen y el vídeo reales a esa referencia.
"""

from dataclasses import dataclass

ANCHO_REF = 2560
FPS_REF = 25.0


@dataclass(frozen=True)
class Parametros:
    # candidatos
    umbral: float = 5.0  # diferencia mínima entre frames (niveles de gris)
    lado_max: float = 9.0  # lado máximo de la mancha a media altura
    # volumen de juego
    margen_campo: float = 3.0  # metros alrededor del campo
    altura_max: float = 12.0  # metros de altura del balón
    # trayectoria
    vmax: float = 15.0  # velocidad máxima entre candidatos enlazados
    hueco_max: int = 3  # frames entre candidatos enlazados
    peso: float = 1.0  # valor del contraste del candidato
    aislamiento_neutro: float = 3.0  # contraste que ni suma ni resta
    inicio: float = 7.0  # coste de abrir una trayectoria
    aceleracion: float = 0.05
    golpe: float = 4.0  # coste tope de un cambio brusco (chut, bote)
    hueco: float = 0.3  # coste por frame saltado
    lento: float = 1.5  # penalización de lo casi parado
    v_lento: float = 1.5
    persona: float = 1.0  # penalización sobre cabeza o torso
    pegado_max: float = (
        0.25  # dispersión (en alturas de caja) por debajo de la cual es un cuerpo
    )
    junto_mediana: float = (
        0.4  # peso del aislamiento frente a la mediana junto a un cuerpo
    )
    fuera: float = 0.5  # penalización si su vertical cae fuera del campo
    # criba de trayectorias
    v_neta: float = 0.5  # alejamiento mínimo del origen por frame
    min_puntos: int = 5
    encima_min: float = 0.5  # fracción sobre cuerpos desde la que se mira si va pegado
    # extensión predictiva
    ext_radio: float = 2.5  # radio del cono predictivo por frame (px de referencia)
    ext_aislamiento: float = 10.0  # aislamiento mínimo frente a la mediana del anillo
    ext_hueco_max: int = 1  # salto máximo en frames al extender un extremo
