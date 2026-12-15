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
    ruido_p99: float = (
        2.5  # umbral mínimo = este factor × p99 de la diferencia del frame
    )
    lado_max: float = 9.0  # lado máximo de la mancha a media altura
    # modelo físico en metros (escala local de la calibración)
    escala_ref: float = (
        16.0  # px de referencia por metro a los que equivalen los umbrales
    )
    escala_piso: float = (
        0.7  # suelo adimensional de localización para aceleración y radios
    )
    # volumen de juego
    margen_campo: float = 1.0  # metros alrededor del campo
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
    persona: float = (
        1.6  # penalización sobre cabeza o torso (pistas paralelas al balón)
    )
    pegado_max: float = (
        0.25  # dispersión (en alturas de caja) por debajo de la cual es un cuerpo
    )
    pegado_cobertura: float = (
        0.8  # fracción mínima del tramo con caja para juzgar si va pegado
    )
    pegado_sombra_dist: float = (
        1.5  # distancia máxima (en alturas de caja) para sombras rígidas de un jugador
    )
    pegado_sombra_max: float = (
        0.12  # dispersión máxima (en alturas de caja) de una sombra junto al jugador
    )
    pegado_exterior_max: float = (
        0.065  # dispersión máxima de sombra rígida fuera de toda caja
    )
    pegado_en_caja_min: float = (
        0.5  # fracción mínima dentro de caja para aplicar la tolerancia interior
    )
    # Un pie oscila casi solo en horizontal respecto a la caja (la zancada); el balón conducido
    # se mueve en las dos direcciones y más deprisa que la pierna. Si cumple las dos, no es pie.
    pegado_libre_sd_y: float = 0.06  # dispersión vertical mínima (alturas de caja)
    pegado_libre_v: float = (
        0.09  # paso relativo mediano mínimo (alturas por frame a 25 fps)
    )
    giro_cos_max: float = (
        -0.75  # coseno por debajo del cual un giro brusco parte la pista antes de _pegado
    )
    giro_v_min: float = (
        0.55  # velocidad mínima (px ref/frame) en ambos pasos para partir un giro
    )
    junto_mediana: float = (
        0.4  # peso del aislamiento frente a la mediana junto a un cuerpo
    )
    nucleo_frac: float = (
        0.80  # fracción del pico para separar un balón pegado a un jugador
    )
    nucleo_lado_max: float = 6.0  # lado máximo (px ref) de ese núcleo compacto
    fuera: float = 0.5  # penalización si su vertical cae fuera del campo
    # criba de trayectorias
    v_neta: float = 0.5  # alejamiento mínimo del origen por frame
    min_puntos: int = 5
    encima_min: float = 0.5  # fracción sobre cuerpos desde la que se mira si va pegado
    # extensión predictiva
    ext_radio: float = 2.5  # radio del cono predictivo por frame (px de referencia)
    ext_aislamiento: float = 10.0  # aislamiento mínimo frente a la mediana del anillo
    ext_aislamiento_largo: float = 6.0  # el mismo umbral para pistas largas
    ext_largo_min: int = 15  # puntos desde los que una pista cuenta como larga
    ext_hueco_max: int = 1  # salto máximo en frames al extender un extremo
    ext_junto_cos: float = (
        0.70  # coseno mínimo al extender sobre un núcleo junto a jugador
    )
    ext_sobre_radio: float = (
        1.5  # radio del cono (px ref) para pistas largas sobre cabeza o torso
    )
    ext_sobre_aislamiento: float = (
        8.0  # aislamiento p50 mínimo para núcleos sobre cabeza o torso
    )
    ext_sobre_cos: float = (
        0.85  # coseno mínimo al extender sobre núcleo en cabeza o torso
    )
    ext_hueco_largo: int = 2  # salto máximo en frames al extender una pista larga
    ext_salto_aislamiento: float = 8.0  # p50 mínimo para salto de >1 frame al extender
    ext_salto_cos: float = 0.85  # coseno direccional mínimo para salto de >1 frame
    # rescate en corredor entre pistas confirmadas tras la criba final
    cor_radio: float = (
        20.0  # radio del tubo (px ref) alrededor del segmento entre dos pistas
    )
    cor_min_puntos: int = 6  # puntos mínimos de una subpista rescatada en corredor
    cor_iso_min: float = 2.5  # aislamiento mediano mínimo en corredor
    cor_p50_min: float = 6.5  # p50 mediano mínimo en corredor
    cor_tam_rel: float = 1.5  # tamaño máximo relativo al balón aprendido en corredor
    # segunda pasada: pistas más baratas con criba de confianza
    p2_min_puntos: int = (
        8  # puntos mínimos en segunda pasada (evita ráfagas breves de manos o sombras)
    )
    p2_corto_min_puntos: int = 4  # mínimo para ráfagas cortas rápidas y muy nítidas
    p2_corto_recorrido: float = (
        12.0  # desplazamiento neto mínimo (px ref) en ráfaga corta
    )
    p2_corto_v_neta: float = 3.0  # velocidad neta mínima (px ref/frame) en ráfaga corta
    p2_corto_iso: float = 8.0  # aislamiento mediano mínimo en ráfaga corta
    p2_corto_p50: float = 15.0  # aislamiento p50 mediano mínimo en ráfaga corta
    p2_lento_min_puntos: int = (
        12  # puntos mínimos para medir coseno con cuerda de 3 frames
    )
    p2_lento_p50_min: float = (
        12.0  # p50 mediano mínimo para cuerda de 3 frames en pista lenta
    )
    p2_inicio: float = 2.0  # coste de abrir una pista en segunda pasada
    p2_aislamiento: float = 2.0  # contraste neutro en segunda pasada
    p2_lento: float = 0.3  # penalización de lo lento en segunda pasada
    p2_v_neta: float = 0.35  # velocidad neta mínima (px ref/frame)
    p2_recorrido_min: float = 4.0  # desplazamiento neto mínimo (px ref)
    p2_densidad_min: float = 0.80  # fracción mínima de frames con detección
    p2_rectitud_min: float = 0.75  # desplazamiento neto / camino recorrido
    p2_acel_max: float = 1.0  # aceleración mediana máxima (px ref/frame²)
    p2_cos_min: float = 0.70  # coseno mediano mínimo entre pasos seguidos
    p2_iso_min: float = 3.0  # aislamiento mediano mínimo
    p2_p50_min: float = 7.0  # aislamiento mediano frente a la mediana del anillo
    p2_tam_rel_max: float = 1.25  # tamaño mediano máximo relativo al balón aprendido
    p2_tam_cv_max: float = 0.20  # coeficiente de variación máximo del tamaño
    p2_aspecto_max: float = 1.40  # relación de aspecto mediana máxima
    p2_tam_ref: float = 3.5  # tamaño de respaldo (px ref) si no hay anclas
    # empalme de tramos separados por un hueco corto
    emp_hueco_max: int = 20  # frames máximos del hueco
    emp_radio: float = 4.0  # radio alrededor de la recta junto a los extremos (px ref)
    emp_crece: float = 0.5  # cuánto crece el radio por frame de distancia al extremo
    emp_p50_min: float = 3.0  # aislamiento mínimo frente a la mediana del anillo
    emp_sobre_p50: float = (
        6.0  # aislamiento mínimo en hueco si cae sobre cabeza o torso
    )
    emp_evidencia: float = 0.5  # fracción mínima de frames del hueco con candidato
    emp_parcial_hueco_max: int = (
        60  # hueco máximo para extender extremos hacia el otro tramo
    )
    emp_paso_radio: float = (
        2.0  # radio por frame para paso continuo dentro del hueco (px ref)
    )
    emp_paso_vel_max: float = (
        3.0  # desviación máxima frente a la velocidad local en paso 1
    )
    emp_salto_max: int = 5  # salto máximo en frames sobre oclusión breve en hueco corto
    emp_salto_p50: float = 8.0  # aislamiento mínimo (mediana) para un salto de >1 frame
    emp_salto_dv: float = (
        1.5  # discrepancia máxima de velocidad en un salto (px ref/frame)
    )
    # sostener: la diferencia de frames pierde el balón el frame en que se para o se tapa
    sost_frames: int = (
        1  # frames que se mantiene la última posición al final de una pista
    )
    sost_min_puntos: int = 15  # solo pistas largas, las que ya merecen confianza
    sost_v_max: float = 4.5  # velocidad máxima en el extremo (px ref/f) para sostenerlo
    emp_tam_rel: float = 1.5  # tamaño máximo de mancha relativo al balón en saltos
    # empalme en reposo: el balón parado apenas deja rastro en la diferencia de frames
    rep_v_max: float = (
        1.0  # velocidad máxima del extremo para considerarlo parado (px ref/f)
    )
    rep_radio: float = (
        4.0  # distancia máxima del candidato a la posición de reposo (px ref)
    )
    rep_salto_max: int = (
        4  # frames máximos sin candidato mientras se sostiene el reposo
    )
    rep_nucleo_radio: float = (
        2.5  # distancia máxima a núcleo compacto en reposo continuo (px ref)
    )
    # puerta física global en metros del suelo: una pista nueva solo nace donde el balón
    # pudo llegar desde el final de la anterior (salvo tras más de `puerta_dt_max_s` o en el aire)
    puerta_vmax_ms: float = 35.0  # velocidad máxima del balón (m/s)
    puerta_margen_m: float = 1.5  # margen fijo (error de la homografía y del extremo)
    puerta_coste: float = (
        7.0  # coste máximo de abrir una pista fuera del radio alcanzable
    )
    puerta_dt_max_s: float = 2.0  # pasado este tiempo sin balón no se exige nada
    puerta_aereo: float = (
        2.0  # holgura del radio en la imagen cuando el balón va por el aire
    )
    # continuidad: una cadena de `cadena_confirmada` nodos o más es la posición fiable del balón;
    # tras ella, la segunda pasada admite tramos cortos que nazcan dentro del radio alcanzable
    cadena_confirmada: int = 15
    # perspectiva: radios y velocidades con la escala local (px por metro / escala_ref) sin el
    # tope [1, 2], es decir, en metros reales; estos límites solo protegen de valores absurdos
    escala_min: float = 0.5
    escala_max: float = 5.0
    tam_rel_min: float = (
        0.4  # tamaño mínimo de la segunda pasada relativo al balón aprendido
    )
