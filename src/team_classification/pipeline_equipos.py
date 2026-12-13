"""Pipeline de clasificación de equipos por identidad (compartido banco↔producción).

Compone las piezas validadas y medidas:
1. TeamClassifierColor entrenado con TODAS las features del caché de colores.
2. Agregación por identidad con preferencia por recortes CERCANOS
   (my < umbral): donde el jugador es grande el color es señal; lejos es
   ruido (medido: accuracy 1.000 con ≥20 recortes cercanos vs 0.472 sin
   ninguno).
3. Regla de porteros por posición (sobrescribe al color).
"""

import logging
from pathlib import Path

import numpy as np
import yaml

from src.team_classification.color_classifier import (
    ParametrosClasificadorColor,
    TeamClassifierColor,
)
from src.campo_modelo import MODELO_F11, EjeProfundidad, cargar_modelo
from src.team_classification.arbitro import identificar_arbitros, un_solo_arbitro
from src.team_classification.oclusion import _iou, color_medio_limpio
from src.team_classification.porteros import (
    ReglaPorteros,
    ReglaPorteroUltimoHombre,
    aplicar_regla_porteros,
    aplicar_regla_portero_ultimo_hombre,
    deducir_lados,
    deducir_lados_por_ultimo_defensa,
)
from src.team_classification.staff import ReglaStaff, aplicar_regla_staff
from src.tracking.field_tracker import Tracklet

logger = logging.getLogger(__name__)

RUTA_CONFIG_DEFECTO = Path("configs/team_classification.yaml")


def cargar_config_equipos(ruta: str | Path = RUTA_CONFIG_DEFECTO) -> dict:
    """Carga configs/team_classification.yaml (dict vacío si no existe)."""
    ruta = Path(ruta)
    if not ruta.exists():
        logger.warning("Sin %s: se usan los defaults del clasificador.", ruta)
        return {}
    with open(ruta) as f:
        return yaml.safe_load(f)


def _profundidad_configurada(cfg_equipos: dict):
    """(modelo de campo, eje de profundidad) según el config de equipos.

    Sin sección `campo` ni `profundidad`, devuelve el F11 de Villaviciosa
    con la profundidad en el eje ancho: exactamente el comportamiento
    histórico.
    """
    cfg_campo = cfg_equipos.get("campo", {})
    if "config" in cfg_campo:
        modelo = cargar_modelo(config=cfg_campo["config"])
    elif "tipo" in cfg_campo:
        modelo = cargar_modelo(cfg_campo["tipo"])
        if "largo" in cfg_campo and "ancho" in cfg_campo:
            modelo = modelo.con_dimensiones(cfg_campo["largo"], cfg_campo["ancho"])
    else:
        modelo = MODELO_F11
    return modelo, EjeProfundidad.desde_dict(cfg_equipos.get("profundidad"))


def formato_del_partido(cfg_equipos: dict | None) -> str:
    """'f7' o 'f11', del modelo de campo del config de equipos (la ÚNICA fuente del formato)."""
    modelo, _eje = _profundidad_configurada(cfg_equipos or {})
    return modelo.formato


def medias_por_ventana(
    identidades, colores: dict, ventana_s: float, minimo: int = 3
) -> dict:
    """Feature de cada observación = media de las de SU identidad a ±`ventana_s`/2.

    docs/plan_equipos_medias.md. Un recorte suelto de 21-29 px con neblina es ruido (el alevín B: el
    ajuste sobre recortes sueltos acertaba el 66 % de un mini-GT a ojo; sobre medias de 1,5 s, el
    89 %). Promediar una docena de recortes del MISMO jugador quita lo que cambia entre recortes
    (luz, postura, césped) y deja la equipación. La ventana es corta a propósito: una identidad que
    salta a otra persona en un cruce mezclaría dos equipaciones en una media que no es de nadie.

    Una observación con menos de `minimo` vecinas con feature se queda con la suya (no se pierde).
    """
    salida = dict(colores)
    medio = ventana_s / 2.0
    for identidad in identidades:
        obs = [
            (t, par)
            for tracklet in identidad
            for t, par in zip(tracklet.ts, tracklet.det_idxs)
            if par in colores
        ]
        if len(obs) < minimo:
            continue
        obs.sort(key=lambda o: o[0])
        ts = np.array([o[0] for o in obs])
        vectores = np.array([np.asarray(colores[o[1]], dtype=np.float64) for o in obs])
        acumulado = np.vstack(
            [np.zeros(vectores.shape[1]), np.cumsum(vectores, axis=0)]
        )
        ini = np.searchsorted(ts, ts - medio, side="left")
        fin = np.searchsorted(ts, ts + medio, side="right")
        for n, (_t, par) in enumerate(obs):
            if fin[n] - ini[n] >= minimo:
                salida[par] = (acumulado[fin[n]] - acumulado[ini[n]]) / (
                    fin[n] - ini[n]
                )
    return salida


def entrenar_clasificador(
    colores: dict,
    cfg_equipos: dict | None = None,
    cache: list[dict] | None = None,
) -> TeamClassifierColor:
    """Entrena TeamClassifierColor. ÚNICO camino de entrenamiento del repo.

    FIT CON RECORTES CERCANOS (bug de producción del 12-jul-2026): entrenar
    con TODOS los recortes era estructuralmente frágil — la masa de
    recortes lejanos (jugadores <28 px, histogramas-ruido) emborronaba la
    separación y la fusión automática podía colapsar en un solo equipo
    (visto en Colab: A=10571/B=204). Filtrando el fit a recortes cercanos
    (my < umbral, donde la señal de color existe) los dos equipos separan
    equilibrados (1242/1233 en el tramo de validación) y la cobertura
    colectiva sube de 0.376 a 0.456. Config: sección `entrenamiento` de
    team_classification.yaml. Si tras filtrar quedan menos de
    `min_features`, se usa todo (con aviso): mejor un fit borroso que
    ninguno.

    Args:
        colores: caché de colores {(frame_idx, det_idx): feature}.
        cfg_equipos: contenido de team_classification.yaml.
        cache: lista de frames del caché de detecciones (para conocer la
            profundidad my de cada recorte). OBLIGATORIO si el filtro de
            entrenamiento está activo.
    """
    cfg_equipos = cfg_equipos or {}
    params = None
    if "clasificador_color" in cfg_equipos:
        params = ParametrosClasificadorColor.desde_dict(
            cfg_equipos["clasificador_color"]
        )

    cfg_fit = cfg_equipos.get("entrenamiento", {})
    solo_cercanos = cfg_fit.get("solo_cercanos", True)
    # `umbral_profundidad_m` es el nombre nuevo (metros DESDE LA CÁMARA);
    # `umbral_my` se acepta por compatibilidad con el config del F11.
    umbral = cfg_fit.get("umbral_profundidad_m", cfg_fit.get("umbral_my", 34.0))
    min_features = cfg_fit.get("min_features", 300)
    modelo, profundidad = _profundidad_configurada(cfg_equipos)

    # ── Recortar el fit en el TIEMPO (entrenamiento.desde_s) ─────────
    #
    # Los primeros minutos de un partido son otro régimen: saque inicial,
    # jugadores colocándose, gente entrando al campo. Medido en la parte
    # entera del benjamín, el fit del tramo 0-5 se desvía un 35 % de la
    # distancia A−B contra un nulo de remuestreo del 2,2 % — 16 veces el
    # ruido (docs/verificacion_adversarial_27ago.md).
    #
    # Con `desde_s` el fit ignora esos minutos. Se deja en None (todo) por
    # defecto: activarlo es una decisión de producto que hay que MEDIR,
    # no un ajuste gratis, porque quitar minutos también quita muestra.
    desde_s = cfg_fit.get("desde_s")
    if desde_s is not None:
        if cache is None:
            raise ValueError(
                "entrenar_clasificador: entrenamiento.desde_s necesita el "
                "caché de detecciones para saber el tiempo de cada recorte."
            )
        t_de_frame = {e["frame_idx"]: e["t"] for e in cache}
        antes = len(colores)
        colores = {
            clave: feature
            for clave, feature in colores.items()
            if t_de_frame.get(clave[0], 0.0) >= float(desde_s)
        }
        logger.info(
            "Fit recortado a t >= %.0f s: %d recortes de %d",
            float(desde_s),
            len(colores),
            antes,
        )

    # ── Ajustar SOLO con lo que está DENTRO del campo (entrenamiento.solo_dentro_del_campo) ──
    #
    # docs/plan_equipos_medias.md. «Cercano» es profundidad, y por delante de la banda cercana
    # también es cercano: banquillos, entrenadores y público pegado a la cámara. En el alevín B
    # eran el 23 % de TODAS las detecciones con color (4 % en el benjamín, 5 % en Villaviciosa), y
    # el ajuste aprendía «gente de fuera contra jugadores» en vez de las dos equipaciones. Los
    # jugadores están dentro del campo: es conocimiento del dominio, no un umbral de un partido.
    # Apagado por defecto (hoy).
    if cfg_fit.get("solo_dentro_del_campo", False):
        if cache is None:
            raise ValueError(
                "entrenamiento.solo_dentro_del_campo necesita el caché de detecciones "
                "para saber dónde está cada recorte"
            )
        margen = float(cfg_fit.get("margen_campo_m", 1.0))
        pos_de = {
            (e["frame_idx"], k): (d[0], d[1])
            for e in cache
            for k, d in enumerate(e["dets"])
        }

        def _dentro(clave) -> bool:
            p = pos_de.get(clave)
            return p is not None and (
                -margen <= p[0] <= modelo.largo + margen
                and -margen <= p[1] <= modelo.ancho + margen
            )

        antes = len(colores)
        colores = {c: f for c, f in colores.items() if _dentro(c)}
        logger.info(
            "Fit solo con recortes DENTRO del campo (margen %.1f m): %d de %d",
            margen,
            len(colores),
            antes,
        )

    features = np.array(list(colores.values()))
    if solo_cercanos:
        if cache is None:
            raise ValueError(
                "entrenar_clasificador: el fit con recortes cercanos está "
                "activo (entrenamiento.solo_cercanos) y requiere el caché "
                "de detecciones para conocer la profundidad de cada recorte. "
                "Pásalo (cache=datos['cache']) o desactiva el filtro."
            )
        prof_por_clave = {
            (entrada["frame_idx"], det_idx): profundidad.de((det[0], det[1]), modelo)
            for entrada in cache
            for det_idx, det in enumerate(entrada["dets"])
        }
        cercanas = np.array(
            [
                feature
                for clave, feature in colores.items()
                if prof_por_clave.get(clave, float("inf")) < umbral
            ]
        )
        if len(cercanas) >= min_features:
            features = cercanas
            logger.info(
                "Fit del clasificador con %d recortes a menos de %.0f m "
                "de la cámara (eje %s) de %d totales",
                len(cercanas),
                umbral,
                profundidad.eje,
                len(colores),
            )
        else:
            logger.warning(
                "Solo %d recortes cercanos (<%d): fit con TODAS las "
                "features (posible fusión frágil).",
                len(cercanas),
                min_features,
            )

    clasificador = TeamClassifierColor(params)
    clasificador.fit_features(features)
    return clasificador


def color_de_identidad(
    identidad, colores, modelo, profundidad, umbral, solo_cercanos, ocluidas=None
):
    """(color medio, recortes que lo forman) de una identidad, como la vota el clasificador.

    Con `solo_cercanos`, solo los recortes a menos de `umbral` de profundidad (los lejanos son
    ruido de pocos píxeles), salvo que no haya ninguno. La usan `clasificar_identidades` y el
    tope de cardinalidad (`tope_cardinalidad.py`), para que los dos vean el MISMO color.
    """
    todos, cercanos = [], []
    for tracklet in identidad:
        for pos, par in zip(tracklet.pos, tracklet.det_idxs):
            if par not in colores:
                continue
            todos.append((par, colores[par]))
            if profundidad.de(pos, modelo) < umbral:
                cercanos.append((par, colores[par]))
    feats = cercanos if (solo_cercanos and cercanos) else todos
    return color_medio_limpio(feats, ocluidas), feats


def clasificar_identidades(
    identidades: list[list[Tracklet]],
    colores: dict,
    clasificador: TeamClassifierColor,
    cfg_equipos: dict | None = None,
    ocluidas: set[tuple[int, int]] | None = None,
) -> dict[int, str]:
    """Etiqueta cada identidad: A / B / otro / portero_A / portero_B.

    Ids de identidad = 1..N en el orden de la lista (el mismo criterio que
    el adaptador de evaluación y el export de producción).

    `ocluidas` son los recortes que se pisan con otra detección: su color
    es una mezcla de dos equipaciones, así que no votan (ver
    src/team_classification/oclusion.py).
    """
    cfg_equipos = cfg_equipos or {}
    cfg_agg = cfg_equipos.get("agregacion", {})
    solo_cercanos = cfg_agg.get("solo_cercanos", True)
    umbral = cfg_agg.get("umbral_profundidad_m", cfg_agg.get("umbral_my", 45.0))
    modelo, profundidad = _profundidad_configurada(cfg_equipos)

    equipos: dict[int, str] = {}
    for id_identidad, identidad in enumerate(identidades, start=1):
        media, feats = color_de_identidad(
            identidad, colores, modelo, profundidad, umbral, solo_cercanos, ocluidas
        )
        if media is not None:
            etiqueta = clasificador.predict_color(
                media, dist_max=cfg_agg.get("dist_max_prototipo")
            )
            # El prototipo 'otro' es un imán para las medias ruidosas de
            # identidades cortas. Medido en Villaviciosa: cuatro
            # identidades de 1, 7, 14 y 16 observaciones acababan ahí
            # siendo jugadores reales de campo — y con UNA observación la
            # media de color es ruido puro. Por debajo del mínimo se
            # fuerza la elección entre A y B, que acierta ~50 % por azar
            # en vez del 0 % actual.
            min_otro = cfg_agg.get("min_obs_para_otro", 0)
            if etiqueta == "otro" and 0 < len(feats) < min_otro:
                etiqueta = clasificador.predict_color(media, solo_equipos=True)
            equipos[id_identidad] = etiqueta

    # Catálogo ABSOLUTO de equipaciones arbitrales. Va ANTES de la regla
    # de porteros a propósito: un portero con equipación llamativa cae en
    # un arquetipo (en el benjamín, azul eléctrico), y quien manda sobre
    # él es su POSICIÓN, no su color.
    if cfg_equipos.get("arbitro", {}).get("activo", False):
        arbitros = identificar_arbitros(
            identidades,
            colores,
            [clasificador._prototipos.a, clasificador._prototipos.b],
            min_observaciones=cfg_equipos["arbitro"].get("min_observaciones", 25),
            margen_equipo=cfg_equipos["arbitro"].get("margen_equipo", 0.0),
        )
        for indice in arbitros:
            equipos[indice] = "otro"

    cfg_porteros = cfg_equipos.get("porteros", {})
    if cfg_porteros.get("activo", False):
        lados = None
        opciones = {
            k: v
            for k, v in cfg_porteros.items()
            if k
            not in (
                "activo",
                "desde_modelo",
                "margen_m",
                "deducir_lados",
                # claves del método por ÚLTIMO HOMBRE: no son de ReglaPorteros
                "metodo",
                "min_pisa_area",
                "min_presencia",
                "min_ultimo_hombre",
                "min_frames_nuevos",
                "margen_area_m",
                "dup_dist_m",
                "min_ultimo_hombre_libre",
                "min_frames_libre",
            )
        }
        # Qué equipo defiende cada portería NO se configura a mano: se
        # deduce de las posiciones. Configurarlo era la causa de que en
        # el benjamín los porteros salieran cruzados (nadie puede
        # verificar esas dos claves mirando un replay).
        if cfg_porteros.get("deducir_lados", True):
            # Se construye primero una regla provisional solo para saber
            # QUIÉN vive en un área y excluirlo del voto (un portero vota
            # al revés que su equipo).
            provisional = (
                ReglaPorteros.desde_modelo(
                    modelo, margen=cfg_porteros.get("margen_m", 2.0)
                )
                if cfg_porteros.get("desde_modelo", False)
                else ReglaPorteros.desde_dict(opciones)
            )
            lados = deducir_lados(
                equipos,
                identidades,
                modelo.largo,
                regla=provisional,
                ancho=modelo.ancho,
            )
            if lados is None:
                # RESPALDO antes de caer al config (docs/autopsia_f11.md, 2a): cuando el juego
                # vive en una mitad, la x media no decide y el config acierta solo por suerte
                # (en una 2.ª parte, con los lados cambiados, fallaría).
                lados = deducir_lados_por_ultimo_defensa(
                    equipos, identidades, modelo.largo, modelo.ancho
                )
            if lados is not None:
                opciones["equipo_mx_bajo"], opciones["equipo_mx_alto"] = lados
        if cfg_porteros.get("desde_modelo", False):
            # Áreas DERIVADAS del campo (F7 y cualquier campo no estándar):
            # los rangos a mano del F11 no valen en otras medidas.
            regla = ReglaPorteros.desde_modelo(
                modelo,
                margen=cfg_porteros.get("margen_m", 2.0),
                **{k: v for k, v in opciones.items() if k.startswith("equipo_")},
            )
        else:
            regla = ReglaPorteros.desde_dict(opciones)

        # ── Qué método decide quién es el portero ────────────────────
        #
        # ORDEN, que Alex pidió comprobar y no es indiferente: el
        # catálogo arbitral ya ha corrido y puede haber mandado al
        # portero al cajón 'otro' (en el benjamín lo hace: viste azul
        # eléctrico). Las dos reglas de portero corren DESPUÉS y
        # sobrescriben esa etiqueta, así que **la posición manda sobre el
        # color**, que es lo acordado. Y ninguna de las dos vuelve a
        # mirar el color, así que el catálogo no puede pisarlas luego.
        metodo = cfg_porteros.get("metodo", "area")
        if metodo == "ultimo_hombre":
            lados_eq = None
            if lados is not None:
                lados_eq = {lados[0]: -1, lados[1]: +1}
            elif "equipo_mx_bajo" in opciones:
                lados_eq = {
                    opciones["equipo_mx_bajo"]: -1,
                    opciones["equipo_mx_alto"]: +1,
                }
            equipos = aplicar_regla_portero_ultimo_hombre(
                equipos,
                identidades,
                modelo,
                lados_eq or {},
                ReglaPorteroUltimoHombre.desde_dict(
                    {
                        **{
                            k: v
                            for k, v in cfg_porteros.items()
                            if k
                            in (
                                "min_pisa_area",
                                "min_ultimo_hombre_libre",
                                "min_frames_libre",
                                "min_presencia",
                                "min_ultimo_hombre",
                                "min_frames_nuevos",
                                "margen_area_m",
                                "dup_dist_m",
                            )
                        },
                        "activo": True,
                    }
                ),
            )
        else:
            equipos = aplicar_regla_porteros(equipos, identidades, regla)

    # UN SOLO ÁRBITRO dentro del campo. Va DESPUÉS de porteros y antes de
    # staff, y el orden importa: los porteros están en el tercer grupo
    # hasta que su regla los saca —el color de un portero no es fiable por
    # diseño— así que ponerlo antes hacía que un PORTERO ganase la
    # exclusividad (medido en Villaviciosa: la identidad 19, con 498
    # observaciones, se llevaba el puesto y el árbitro de verdad volvía al
    # equipo A). Lo cazó la guarda `avisar_tercer_grupo` avisando de
    # "TERCER GRUPO VACÍO".
    #
    # Y va antes de staff porque staff mira geometría, no color: quien
    # esté fuera del campo no es árbitro y da igual el orden.
    if cfg_equipos.get("arbitro", {}).get("uno_solo", True):
        equipos = un_solo_arbitro(
            equipos,
            identidades,
            colores,
            [clasificador._prototipos.a, clasificador._prototipos.b],
            modelo,
            min_observaciones=cfg_equipos.get("arbitro", {}).get(
                "min_observaciones", 25
            ),
            # Apagado por defecto y con motivo medido (docs/arbitro.md):
            # devolver por color a los no coronados empeoró Villaviciosa de
            # 3,55 a 3,65 m. La clave existe para poder MEDIRLO, no adoptarlo.
            devolver_por_color=cfg_equipos.get("arbitro", {}).get(
                "devolver_por_color", False
            ),
        )

    # Regla de staff: quien vive FUERA del campo no juega (línier, cuerpo
    # técnico). Va DESPUÉS de porteros: un portero está dentro del campo,
    # así que nunca compiten, pero el orden deja la geometría de "no juega"
    # como la última palabra.
    cfg_staff = cfg_equipos.get("staff", {})
    if cfg_staff.get("activo", False):
        opciones_staff = {k: v for k, v in cfg_staff.items() if k != "activo"}
        # Si el YAML no fija las dimensiones, salen del modelo de campo
        opciones_staff.setdefault("largo", modelo.largo)
        opciones_staff.setdefault("ancho", modelo.ancho)
        regla_staff = ReglaStaff.desde_dict(opciones_staff)
        equipos = aplicar_regla_staff(equipos, identidades, regla_staff)

    logger.info(
        "Equipos por identidad: %d/%d clasificadas", len(equipos), len(identidades)
    )
    avisar_tercer_grupo(
        equipos,
        identidades,
        modelo,
        max_pct_simultaneos=cfg_equipos.get("arbitro", {}).get(
            "guarda_pct_simultaneos", 3.0
        ),
    )
    return equipos


def avisar_tercer_grupo(
    equipos: dict[int, str],
    identidades,
    modelo,
    max_pct_simultaneos: float = 3.0,
) -> int:
    """Comprueba que el TERCER GRUPO sea UNA persona: cuenta SIMULTANEIDAD, no identidades.

    La guarda que pidió Alex, y protege de un umbral frágil. El árbitro no
    se identifica con ninguna señal de comportamiento —los cinco medidos
    fallan (docs/arbitro.md)— sino **por eliminación**: dentro del campo,
    quitando los dos equipos, los dos porteros y el staff, debería quedar
    él y nadie más.

    ⚠️ Antes contaba IDENTIDADES y exigía exactamente una. Pero UNA PERSONA ES
    N IDENTIDADES: el árbitro se parte en ~10 trozos en 20 min, así que «7» o
    «14» identidades puede ser una sola persona en trozos SECUENCIALES (bien) o
    varias personas a la vez (mal), y el recuento no los distingue
    (docs/diagnostico_22oct_d.md, bloque 1c). Una persona no está en dos sitios
    a la vez: lo que delata un robo es que haya ≥ 2 identidades del tercer grupo
    DENTRO del campo en el mismo frame. Se avisa si eso pasa en más del
    `max_pct_simultaneos` % de los frames (config `arbitro.guarda_pct_simultaneos`).

    Los dos síntomas silenciosos siguen saliendo por el log: el árbitro colado en
    un equipo (tercer grupo vacío) y el catálogo o el color robando jugadores
    (simultaneidad).

    No corrige nada a propósito: solo avisa. Corregir a ciegas con una
    señal que no separa es exactamente lo que este proyecto lleva
    aprendiendo a no hacer.

    Returns:
        Cuántas identidades quedan en el tercer grupo (dato; ya no es el criterio).
    """
    quedan = []
    for indice, identidad in enumerate(identidades, start=1):
        etiqueta = str(equipos.get(indice, "otro"))
        if etiqueta in ("A", "B") or etiqueta.startswith("portero"):
            continue
        if etiqueta == "staff":
            continue
        posiciones = np.array([pos for tr in identidad for pos in tr.pos])
        if len(posiciones) < 25:
            continue
        mx = float(np.median(posiciones[:, 0]))
        my = float(np.median(posiciones[:, 1]))
        if not (0.0 <= mx <= modelo.largo and 0.0 <= my <= modelo.ancho):
            continue
        quedan.append((indice, len(posiciones), mx, my))

    if not quedan:
        logger.warning(
            "TERCER GRUPO VACÍO: no queda nadie dentro del campo que no sea "
            "jugador, portero o staff. Si hay árbitro en este partido, está "
            "contando para un equipo. Revisa arbitro.margen_equipo (ventana "
            "medida: 0,62-0,75)."
        )
        return 0

    # Frames del tramo (todos los que tiene alguna identidad) y, en cada uno,
    # cuántas identidades del tercer grupo están DENTRO del campo a la vez.
    todos_los_frames = {
        par[0] for identidad in identidades for tr in identidad for par in tr.det_idxs
    }
    presentes: dict[int, int] = {}
    for indice, *_resto in quedan:
        frames_dentro = {
            par[0]
            for tr in identidades[indice - 1]
            for pos, par in zip(tr.pos, tr.det_idxs)
            if 0.0 <= pos[0] <= modelo.largo and 0.0 <= pos[1] <= modelo.ancho
        }
        for f in frames_dentro:
            presentes[f] = presentes.get(f, 0) + 1
    con_dos = sum(1 for n in presentes.values() if n >= 2)
    pct = 100.0 * con_dos / max(len(todos_los_frames), 1)

    if pct <= max_pct_simultaneos:
        logger.info(
            "Tercer grupo: %d identidades, con ≥ 2 a la vez dentro del campo en el "
            "%.1f %% de los frames (umbral %.1f %%): trozos de una sola persona, el "
            "árbitro sale por eliminación",
            len(quedan),
            pct,
            max_pct_simultaneos,
        )
    else:
        detalle = ", ".join(
            f"{i} ({n} obs en {mx:.0f},{my:.0f})" for i, n, mx, my in quedan
        )
        logger.warning(
            "TERCER GRUPO SIMULTÁNEO: %d identidades y ≥ 2 a la vez dentro del campo "
            "en el %.1f %% de los frames (umbral %.1f %%). Debería ser UNA persona (el "
            "árbitro, aunque esté en varios trozos): el catálogo o el color está "
            "robando jugadores. Candidatas: %s.",
            len(quedan),
            pct,
            max_pct_simultaneos,
            detalle,
        )
    return len(quedan)


def _recortes_para_votar(
    cerca: list,
    obs: list,
    t_actual: float,
    colores: dict,
    ocluidas: set[tuple[int, int]],
    ampliar_s: float,
) -> list:
    """Los recortes de la ventana que pueden votar color, sin los ocluidos.

    1. Si hay recortes limpios en la ventana, solo votan ellos.
    2. Si TODOS están ocluidos y `ampliar_s` > 0, se buscan limpios de la misma
       identidad hasta `ampliar_s / 2` a cada lado.
    3. Si no hay ninguno, votan todos (como antes: mejor un voto contaminado que
       ninguno, o la observación se queda sin etiqueta).
    """
    limpios = [(p, c) for p, c in cerca if p not in ocluidas]
    if limpios:
        return limpios
    if ampliar_s > 0:
        ampliados = [
            (p, colores[p])
            for t2, p in obs
            if abs(t2 - t_actual) <= ampliar_s / 2
            and p in colores
            and p not in ocluidas
        ]
        if ampliados:
            return ampliados
    return cerca


def secuencia_ab(
    margenes: list[float],
    coste_cambio: float,
    dts: list[float] | None = None,
    tau_hueco_s: float = 0.5,
) -> list[str]:
    """La secuencia A/B más creíble para unos márgenes (positivo = A), con un coste por cambio.

    Viterbi de dos estados: maximiza la suma de la evidencia a favor del estado elegido menos
    `coste_cambio` por cada cambio de equipo. Usa pasado y futuro: una racha corta en contra no
    cambia la etiqueta; una sostenida sí, y el cambio cae donde la evidencia se da la vuelta.
    Con `coste_cambio` = 0 es el signo de cada margen (decidir punto a punto). Si se pasan `dts`,
    el coste decae exponencialmente en huecos temporales (`dt > 0.15` s) para facilitar el cambio
    de equipo tras un corte o salto de identidad.
    """
    n = len(margenes)
    if n == 0:
        return []
    m = np.asarray(margenes, dtype=float)
    # puntuación acumulada de acabar en A (0) o en B (1), y de dónde se viene
    punt = np.zeros((n, 2))
    viene = np.zeros((n, 2), dtype=int)
    punt[0] = (m[0], -m[0])
    for k in range(1, n):
        c = coste_cambio
        if dts is not None and tau_hueco_s > 0.0:  # sin hueco (dt ≤ 0,15 s), exp(0) = 1
            c *= float(np.exp(-max(0.0, float(dts[k]) - 0.15) / tau_hueco_s))
        for s, ganancia in ((0, m[k]), (1, -m[k])):
            quedarse, cambiar = punt[k - 1, s], punt[k - 1, 1 - s] - c
            viene[k, s] = s if quedarse >= cambiar else 1 - s
            punt[k, s] = max(quedarse, cambiar) + ganancia
    estado = int(np.argmax(punt[-1]))
    camino = [estado]
    for k in range(n - 1, 0, -1):
        estado = int(viene[k, estado])
        camino.append(estado)
    return ["A" if s == 0 else "B" for s in reversed(camino)]


def etiquetar_por_observacion(
    identidades,
    equipos: dict[int, str],
    colores: dict,
    clasificador,
    cfg_equipos: dict | None = None,
    ocluidas: set[tuple[int, int]] | None = None,
    etiquetas_externas: dict | None = None,
    alturas: dict | None = None,
    confianzas: dict | None = None,
    cajas_crudas: dict | None = None,
) -> dict[tuple[int, int], str]:
    """{(id_identidad, frame_idx): etiqueta} decidida por VENTANA de color.

    `cajas_crudas` ({(frame, det): (mx, my, x1, y1, x2, y2, conf)}, SIN suavizar) alimenta la
    excepción `conf_caida_vecino_m` de la caída de confianza; sin él, esa excepción no hace nada.

    `confianzas` ({(frame, det): confianza del detector}) alimenta la regla
    `portero_conf_min` (ver más abajo); sin él, esa regla no hace nada.

    VOTO PONDERADO POR CERCANÍA (docs/autopsia_f11.md, sección 6; interruptores apagados): con
    `etiquetas_externas` y `alturas` ({(frame, det): alto de la caja en px}), cada voto pesa
    alto**`externas_peso_altura` (un recorte de 30 px vale más que uno de 12 contra la valla), y
    además de la ventana cuentan los votos de la MISMA identidad a ± `externas_contexto_s`,
    multiplicados por `externas_lambda_contexto`. Medido en el alevín B: en 4 de los 9 oscuros
    tomados por blancos, la identidad pasa por la mitad cercana y SigLIP acierta allí el 66-99 %.
    Un contexto finito (no la identidad entera) acota el daño de las quimeras.

    `etiquetas_externas` ({(frame, det): 'A'/'B'}, p. ej. las de SigLIP elegidas por partido,
    `siglip_equipos.py`): si se pasan, el A/B de cada ventana es la MAYORÍA de esas etiquetas en la
    ventana, en vez del color medio. El catálogo arbitral sigue mirando el color medio.

    Por qué existe: hoy la etiqueta de equipo la decide un voto sobre TODA
    la identidad, así que una identidad que mezcla dos personas manda a
    todas sus observaciones al equipo de la dominante. Medido en el
    benjamín: **116 de 747 observaciones tienen el equipo equivocado
    (15,5 %) y 11 identidades mezclan los dos equipos**; decidiendo por
    ventana corta bajan a 3,2 %.

    ⚠️ **NO se activa por defecto, y el motivo es que NO VIAJA.** Medido
    contra las métricas de producto en las dos patas:

    | estrategia | benjamín centroide | Villaviciosa centroide |
    |---|---|---|
    | voto por identidad | 1,30 m | **3,55 m** |
    | ventana 1-2 s | **0,36 m** | 3,94 m |

    En el benjamín divide el error por 3,6 y en Villaviciosa lo empeora.
    La causa está medida: allí el color de cada recorte es MUCHO menos
    fiable —los jugadores están a 0,19-0,80 de su prototipo, contra
    0,27-0,56 en el benjamín— porque media plantilla juega en la mitad
    lejana. Donde el recorte es señal, decidir por recorte gana; donde es
    ruido, lo que salva es promediar.

    Con dos partidos no se puede derivar un selector automático sin
    ajustarlo a dos puntos, así que se deja como decisión POR PARTIDO en
    el config (`agregacion.por_observacion`).

    Las reglas posicionales mandan: un portero es portero en todas sus
    observaciones y el staff no juega en ninguna. Lo que pasa a decidirse
    por ventana es solo el A/B del color.

    `ocluidas` ({(frame, det_idx)} de los recortes que se pisan con otra caja,
    ver `oclusion.py`) solo se usa si `por_observacion.excluir_ocluidas` está
    activo: entonces los recortes ocluidos NO votan en la media de la ventana.
    Con `ampliar_ventana_s` > 0, una ventana en la que TODOS los recortes están
    ocluidos busca recortes limpios de la misma identidad hasta esa distancia
    (y si no hay ninguno, se cae a todos, como antes). Es lo que se ataca del
    baile de colores: el 73 % de los cambios A↔B cae en una caja solapada
    (`docs/arbitro_y_baile_de_colores.md`). ⚠️ El negativo de agosto sobre
    excluir ocluidos (`docs/experimentos_tracking.md`, 3a) era POR IDENTIDAD,
    donde una minoría contaminada se promedia sola; aquí la ventana es de
    ~15 recortes y un solape de un segundo la contamina entera.
    """
    cfg_equipos = cfg_equipos or {}
    cfg = cfg_equipos.get("agregacion", {}).get("por_observacion", {})
    if not cfg.get("activo", False):
        return {}
    ventana = float(cfg.get("ventana_s", 1.5))
    forzar = bool(cfg.get("forzar_ab", True))
    excluir_ocluidas = bool(cfg.get("excluir_ocluidas", False)) and bool(ocluidas)
    ampliar_s = float(cfg.get("ampliar_ventana_s", 0.0)) if excluir_ocluidas else 0.0
    peso_alto = float(cfg.get("externas_peso_altura", 0.0))
    contexto_s = float(cfg.get("externas_contexto_s", 0.0))
    lambda_ctx = float(cfg.get("externas_lambda_contexto", 0.0))
    votos_ext = {
        k: (1.0 if v == "A" else -1.0 if v == "B" else float(v))
        for k, v in (etiquetas_externas or {}).items()
    }
    ponderar = bool(votos_ext) and (
        peso_alto > 0 or (contexto_s > 0 and lambda_ctx > 0)
    )

    def peso(p) -> float:
        if not alturas or peso_alto <= 0:
            return 1.0
        return float(max(alturas.get(p, 1.0), 1.0)) ** peso_alto

    # ── EL CATÁLOGO ARBITRAL, TAMBIÉN POR OBSERVACIÓN (28-ago-2026) ──
    #
    # `identificar_arbitros` juzga la MEDIA DE TODA LA IDENTIDAD, y eso lo
    # rompe una identidad contaminada: el id 292 del benjamín mezcla al
    # árbitro con jugadores naranjas, su media da un tono intermedio
    # (H=28 S=72) que no cae en ningún arquetipo, y con **3.187 recortes**
    # no dispara. **No es cantidad, es PUREZA.**
    #
    # Y la señal está: el 68 % de los recortes de esa identidad están MÁS
    # LEJOS de los dos prototipos de equipo que los prototipos entre sí
    # (mediana 1,12 contra una separación A−B de 0,98). Lo que fallaba era
    # preguntar "¿a cuál de los dos se parece más?" —que siempre tiene
    # respuesta— en vez de "¿se parece a alguno?".
    #
    # Aquí se pregunta lo segundo sobre la MISMA ventana que ya se calcula
    # para el A/B, así que no cuesta una pasada extra. Una observación
    # suelta no convierte a nadie en árbitro: manda la media de la ventana.
    catalogo = bool(cfg.get("catalogo_arbitral", False))
    # `solo_catalogo` separa las dos preguntas que esta función hace sobre
    # la MISMA ventana. Están acopladas en el código pero no en la
    # naturaleza, y medido en Villaviciosa van en direcciones opuestas:
    # la ventana A/B empeora el centroide (4,37 → 4,67) porque allí el
    # recorte suelto es ruido, mientras el catálogo lo mejora (→ 4,10)
    # porque saca de los equipos a quien no es jugador. Con esto se puede
    # tener lo segundo sin lo primero.
    solo_catalogo = bool(cfg.get("solo_catalogo", False))
    activos = ()
    if catalogo:
        from src.team_classification.arbitro import (
            ARQUETIPOS,
            arquetipos_activos,
            brillo_medio,
            tono_dominante,
        )

        pr = getattr(clasificador, "_prototipos", None)
        if pr is not None:
            activos = arquetipos_activos([pr.a, pr.b], ARQUETIPOS)
        if not activos:
            catalogo = False

    # ── El catálogo REQUIERE IDENTIDAD (flag `arbitro.catalogo_requiere_identidad`) ──
    # docs/diagnostico_22oct_f.md, bloque B. APAGADO por defecto. Medido el 22-oct (e): de los
    # frames con ≥ 2 «otro», el 94 % son el árbitro + un JUGADOR, y dos tercios los crea este
    # catálogo al sacar observaciones sueltas de identidades de jugador. Con el flag, el catálogo
    # solo manda una observación a `otro` si su identidad lo dispara en ≥ `frac_identidad` de sus
    # observaciones, o su trozo (el tracklet) en ≥ `frac_trozo`. Si no, se etiqueta A/B.
    cfg_req = (cfg_equipos.get("arbitro", {}) or {}).get(
        "catalogo_requiere_identidad"
    ) or {}
    requiere = catalogo and bool(cfg_req.get("activo", False))

    # ── STAFF QUE ENTRA EN EL CAMPO (flag `por_observacion.staff_dentro_del_campo`) ──
    # docs/staff_dentro_del_campo.md. La regla de staff decide por IDENTIDAD ENTERA, así que
    # una identidad que empieza siendo el entrenador en la banda y luego salta a un jugador
    # (una quimera: es la asociación) pinta de gris al jugador. Con el flag, las observaciones
    # de una identidad de staff con el pie DENTRO del campo (a ≥ margen_m de las líneas) se
    # etiquetan como las de un jugador, y su ventana solo promedia observaciones de dentro:
    # los recortes del entrenador no votan por el lateral. Fuera, sigue siendo staff.
    modelo_campo, _eje = _profundidad_configurada(cfg_equipos)
    cfg_staff_dentro = cfg.get("staff_dentro_del_campo") or {}
    staff_dentro = bool(cfg_staff_dentro.get("activo", False))
    if staff_dentro:
        margen_dentro = float(cfg_staff_dentro.get("margen_m", 1.0))

        def _dentro(pos) -> bool:
            return (
                margen_dentro <= pos[0] <= modelo_campo.largo - margen_dentro
                and margen_dentro <= pos[1] <= modelo_campo.ancho - margen_dentro
            )

        # Intento 2: solo los TROZOS de dentro que se mueven como un jugador. Un trozo lento
        # dentro del campo es alguien plantado junto a la banda (el entrenador pisa 1-2,5 m
        # dentro). Mismo umbral y misma función que el staff lento: `staff.vel_max_lento`.
        solo_rapidos = bool(cfg_staff_dentro.get("solo_trozos_rapidos", False))
        hueco_trozo = float(cfg_staff_dentro.get("hueco_trozo_s", 1.0))
        vel_min = float((cfg_equipos.get("staff") or {}).get("vel_max_lento", 0.0))

        def _trozos_rapidos(obs_dentro: list[tuple]) -> list[tuple]:
            """De [(t, par, k, pos)] ordenadas, las de trozos con velocidad ≥ vel_min."""
            from src.team_classification.staff import velocidad_media_de_observaciones

            if not solo_rapidos or vel_min <= 0:
                return obs_dentro
            salida, trozo = [], []
            for o in obs_dentro + [None]:
                if trozo and (o is None or o[0] - trozo[-1][0] > hueco_trozo):
                    v = velocidad_media_de_observaciones([(q[0], q[3]) for q in trozo])
                    if v is not None and v >= vel_min:
                        salida.extend(trozo)
                    trozo = []
                if o is not None:
                    trozo.append(o)
            return salida

    # Portero quimera fuera de su zona defensiva: una identidad de portero que salta a un jugador
    # de campo y sale más allá de `portero_max_dist_frac` del largo del campo desde su portería se
    # clasifica por color/brillo en esas observaciones (sin mezclar los recortes del portero).
    max_dist_portero = (
        float(cfg.get("portero_max_dist_frac", 0.35)) * modelo_campo.largo
    )

    # ── DECIDIR LA SECUENCIA ENTERA (flag `por_observacion.secuencia`) ──
    # docs/registro_mision.md, H2. Votar cada ventana por separado hace bailar la etiqueta donde
    # el recorte es ruido (F11: 122 cambios A↔B por minuto). Con el flag, el A/B de una identidad
    # se decide para toda su secuencia a la vez: cambia de equipo solo si la evidencia acumulada
    # después del cambio compensa `coste_cambio`. Apagado por defecto (lo de siempre).
    cfg_sec = cfg.get("secuencia") or {}
    tiene_margen_ab = hasattr(clasificador, "margen_ab")
    secuencia = bool(cfg_sec.get("activo", False)) and (
        bool(votos_ext) or tiene_margen_ab
    )
    coste_cambio = float(cfg_sec.get("coste_cambio", 4.0))

    # ── FUERA DEL CAMPO, POR OBSERVACIÓN (flag `por_observacion.fuera_del_campo_m`) ──
    # La regla de staff juzga la MEDIANA de la identidad, y con `min_observaciones` no ve a
    # quien solo aparece unos frames: el banquillo, el público y quien está tras la línea de
    # fondo salían con ficha de equipo. Con el flag, una observación de A/B con el pie a más
    # de `fuera_del_campo_m` metros fuera de las líneas es staff (nadie juega allí). 0 = apagado.
    fuera_m = float(cfg.get("fuera_del_campo_m", 0.0))
    # Tras las LÍNEAS DE FONDO el margen puede ser menor (`fuera_del_fondo_m`): allí no hay banda
    # que pisar en juego, y quien está detrás (público, recogepelotas) queda a 0,3-0,7 m. Por
    # defecto, el mismo margen que en las bandas.
    fondo_m = float(cfg.get("fuera_del_fondo_m", fuera_m))
    # Con `fuera_escala_alto`, el margen de las BANDAS crece con el error de proyección: una caja
    # más baja que la mediana del partido está más lejos y 1 px de pie vale más metros, así que
    # el margen se multiplica por (alto mediano / alto de la caja), nunca por menos de 1. El de
    # las líneas de fondo no cambia (allí el margen ya es pequeño a propósito).
    alto_med = (
        float(np.median(list(alturas.values())))
        if cfg.get("fuera_escala_alto", False) and alturas
        else 0.0
    )
    fuera_de: set[tuple[int, int]] = set()
    # Las que solo están fuera por la franja FINA tras la línea de fondo (entre `fondo_m` y
    # `fuera_m`): ahí un jugador que pisa la línea y el público se confunden por posición, así que
    # con `fondo_margen_color` > 0 solo son staff si su color NO es claramente de un equipo.
    fondo_suave: set[tuple[int, int]] = set()
    # Todas las de fuera: solo se salvan con color MUY claro (`fuera_color_fuerte`, 0 = apagado).
    fuera_todas: set[tuple[int, int]] = set()
    color_fuerte = float(cfg.get("fuera_color_fuerte", 0.0))
    margen_fondo = float(cfg.get("fondo_margen_color", 0.0))
    if fuera_m > 0:
        for id_identidad, identidad in enumerate(identidades, start=1):
            if str(equipos.get(id_identidad, "otro")) not in ("A", "B"):
                continue
            for tracklet in identidad:
                for par, pos in zip(tracklet.det_idxs, tracklet.pos):
                    x, y = float(pos[0]), float(pos[1])
                    banda_m = fuera_m
                    if alto_med > 0:
                        alto = float(alturas.get((int(par[0]), int(par[1])), alto_med))
                        banda_m = fuera_m * max(1.0, alto_med / max(alto, 1.0))
                    if not (
                        -fondo_m <= x <= modelo_campo.largo + fondo_m
                        and -banda_m <= y <= modelo_campo.ancho + banda_m
                    ):
                        fuera_de.add((id_identidad, int(par[0])))
                        fuera_todas.add((id_identidad, int(par[0])))
                        if margen_fondo > 0 and (
                            -fuera_m <= x <= modelo_campo.largo + fuera_m
                            and -banda_m <= y <= modelo_campo.ancho + banda_m
                        ):
                            fondo_suave.add((id_identidad, int(par[0])))

    # ── FRAGMENTOS, POR OBSERVACIÓN (flag `por_observacion.fragmento_alto_rel`) ──
    # Una caja que mide menos de `fragmento_alto_rel` veces el alto de OTRA detección del mismo
    # frame con el pie a ≤ `fragmento_dist_m` m es un trozo de esa persona (cabeza, pierna), no
    # alguien más: a la misma profundidad dos personas miden casi lo mismo. Sale a 'otro'.
    # 0 = apagado.
    frag_rel = float(cfg.get("fragmento_alto_rel", 0.0))
    frag_d = float(cfg.get("fragmento_dist_m", 1.0))
    fragmento_de: set[tuple[int, int]] = set()
    if frag_rel > 0 and alturas:
        por_frame: dict[int, list[tuple]] = {}
        for id_identidad, identidad in enumerate(identidades, start=1):
            for tracklet in identidad:
                for par, pos in zip(tracklet.det_idxs, tracklet.pos):
                    alto = alturas.get((int(par[0]), int(par[1])))
                    if alto is not None:
                        por_frame.setdefault(int(par[0]), []).append(
                            (
                                id_identidad,
                                int(par[1]),
                                float(pos[0]),
                                float(pos[1]),
                                alto,
                            )
                        )
        for f, obs_f in por_frame.items():
            for id_i, j, x, y, alto in obs_f:
                if any(
                    k != j
                    and alto < frag_rel * h2
                    and np.hypot(x - x2, y - y2) <= frag_d
                    for _, k, x2, y2, h2 in obs_f
                ):
                    fragmento_de.add((id_i, f))

    # Fase 1: por cada observación de una identidad A/B, ¿dispara el catálogo? y su A/B.
    por_identidad: dict[int, list[tuple]] = {}
    margenes_de: dict[int, list[tuple[int, float, float]]] = {}
    for id_identidad, identidad in enumerate(identidades, start=1):
        etiqueta = str(equipos.get(id_identidad, "otro"))
        es_staff_dentro = staff_dentro and etiqueta == "staff"
        es_portero_lejos = (
            etiqueta in ("portero_A", "portero_B") and max_dist_portero > 0
        )
        if etiqueta not in ("A", "B") and not es_staff_dentro and not es_portero_lejos:
            continue  # portero, staff y 'otro' los decide la posición
        bajo = False
        if es_portero_lejos:
            xs_id = [float(pos[0]) for tr in identidad for pos in tr.pos]
            if not xs_id:
                continue
            bajo = float(np.median(xs_id)) < modelo_campo.largo / 2.0
        obs = sorted(
            (
                (t, tuple(par), k, pos)
                for k, tracklet in enumerate(identidad)
                for t, par, pos in zip(tracklet.ts, tracklet.det_idxs, tracklet.pos)
                if (not es_staff_dentro or _dentro(pos))
                and (
                    not es_portero_lejos
                    or (float(pos[0]) if bajo else modelo_campo.largo - float(pos[0]))
                    > max_dist_portero
                )
            ),
            key=lambda o: o[0],
        )
        if es_staff_dentro:
            obs = _trozos_rapidos(obs)
        obs = [(t, par, k) for t, par, k, _pos in obs]
        if not obs:
            continue
        pares = [(t, p) for t, p, _k in obs]
        decididas = []
        margenes: list[tuple[int, float, float]] = []
        for t_actual, par, k_trozo in obs:
            cerca = [
                (p, colores[p])
                for t2, p in pares
                if abs(t2 - t_actual) <= ventana / 2 and p in colores
            ]
            if not cerca:
                continue
            if excluir_ocluidas:
                cerca = _recortes_para_votar(
                    cerca, pares, t_actual, colores, ocluidas, ampliar_s
                )
            media = color_medio_limpio(cerca, None)
            if media is None:
                continue
            # ¿Esta ventana viste de árbitro? (si sí, la observación sale del cómputo de
            # equipos y NO se le pregunta a qué equipo se parece más)
            dispara = False
            if catalogo:
                tono = tono_dominante(media)
                if tono is not None:
                    brillo = brillo_medio(media)
                    dispara = any(a.contiene(tono[0], tono[1], brillo) for a in activos)
            nueva = (
                None
                if (dispara and not requiere) or solo_catalogo
                else clasificador.predict_color(media, solo_equipos=forzar)
            )
            margen_ext = None
            if votos_ext and nueva is not None:
                votos = [peso(p) * votos_ext[p] for p, _c in cerca if p in votos_ext]
                if ponderar:
                    puntos = sum(votos)
                    if contexto_s > 0 and lambda_ctx > 0:
                        puntos += lambda_ctx * sum(
                            peso(p) * votos_ext[p]
                            for t2, p in pares
                            if abs(t2 - t_actual) <= contexto_s and p in votos_ext
                        )
                    if puntos != 0:
                        margen_ext, nueva = puntos, ("A" if puntos > 0 else "B")
                elif votos:
                    margen_ext = sum(votos) / len(votos)
                    nueva = "A" if margen_ext >= 0 else "B"
            decididas.append((par, k_trozo, dispara, nueva))
            if secuencia and nueva in ("A", "B"):
                if margen_ext is not None:
                    margenes.append((len(decididas) - 1, margen_ext, t_actual))
                elif tiene_margen_ab:
                    margenes.append(
                        (len(decididas) - 1, clasificador.margen_ab(media), t_actual)
                    )
        if secuencia and margenes:
            margenes_de[id_identidad] = margenes
        por_identidad[id_identidad] = (etiqueta, decididas)

    if secuencia and margenes_de:
        # CALIBRAR la evidencia antes de decidir (intento 2, docs/registro_mision.md): los
        # márgenes no son simétricos. En el alevín B la evidencia a favor del blanco es más
        # grande que la del verde, y sin calibrar la secuencia se tragaba rachas verdes enteras
        # (verdes etiquetados blanco: 8 → 13 de 30). Cada lado se divide por su mediana, así
        # «una ventana típica» vale 1 para los dos equipos, y se acota a ±`tope_evidencia`.
        todos = np.array([m for ms in margenes_de.values() for _i, m, _t in ms])
        esc_a = float(np.median(todos[todos > 0])) if (todos > 0).any() else 1.0
        esc_b = float(np.median(-todos[todos < 0])) if (todos < 0).any() else 1.0
        tope = float(cfg_sec.get("tope_evidencia", 2.0))
        tau_hueco = float(cfg_sec.get("tau_hueco_s", 0.5))
        for id_identidad, margenes in margenes_de.items():
            _etq, decididas = por_identidad[id_identidad]
            evidencia = [
                float(np.clip(m / (esc_a if m > 0 else esc_b), -tope, tope))
                for _i, m, _t in margenes
            ]
            dts = [0.0] + [
                margenes[k][2] - margenes[k - 1][2] for k in range(1, len(margenes))
            ]
            for (i, _m, _t), eq, ev in zip(
                margenes,
                secuencia_ab(evidencia, coste_cambio, dts, tau_hueco),
                evidencia,
            ):
                par, k_trozo, dispara, _vieja = decididas[i]
                decididas[i] = (par, k_trozo, dispara, eq)
                # Color claro de SU equipo (evidencia calibrada a favor de la etiqueta elegida)
                clave = (id_identidad, int(par[0]))
                favor = ev if eq == "A" else -ev
                if clave in fondo_suave and favor >= margen_fondo:
                    fuera_de.discard(clave)
                elif (
                    color_fuerte > 0 and clave in fuera_todas and favor >= color_fuerte
                ):
                    fuera_de.discard(clave)

    # Fase 2 (solo con el flag): fracción que dispara por identidad y por trozo.
    permitido = None
    if requiere:
        frac_id = {
            i: float(np.mean([d[2] for d in dec])) if dec else 0.0
            for i, (_e, dec) in por_identidad.items()
        }
        frac_trozo: dict[tuple[int, int], float] = {}
        for i, (_e, dec) in por_identidad.items():
            por_k: dict[int, list[bool]] = {}
            for _par, k, disp, _n in dec:
                por_k.setdefault(k, []).append(disp)
            for k, v in por_k.items():
                frac_trozo[(i, k)] = float(np.mean(v))
        semilla = cfg_req.get("control_permutar_semilla")
        if semilla is not None:
            # CONTROL del diagnóstico: las fracciones se permutan entre identidades y entre
            # trozos; si la regla depende de verdad de la identidad, esto tiene que empeorarla.
            rng = np.random.default_rng(int(semilla))
            ids, vals = list(frac_id), list(frac_id.values())
            frac_id = dict(zip(ids, rng.permutation(vals)))
            ks, vals = list(frac_trozo), list(frac_trozo.values())
            frac_trozo = dict(zip(ks, rng.permutation(vals)))
        min_id = float(cfg_req.get("frac_identidad", 0.5))
        min_trozo = float(cfg_req.get("frac_trozo", 1.0))

        def _permite(i, k):
            return frac_id[i] >= min_id or frac_trozo[(i, k)] >= min_trozo

        permitido = _permite

    # Fase 3: la decisión (con el flag apagado, exactamente la de siempre).
    salida: dict[tuple[int, int], str] = {}
    n_cambios = 0
    n_arbitro = 0
    n_vetadas = 0
    for id_identidad, (etiqueta, decididas) in por_identidad.items():
        for par, k_trozo, dispara, nueva in decididas:
            if (id_identidad, par[0]) in fuera_de:
                salida[(id_identidad, par[0])] = "staff"
                continue
            if (id_identidad, par[0]) in fragmento_de:
                salida[(id_identidad, par[0])] = "otro"
                continue
            if dispara and (permitido is None or permitido(id_identidad, k_trozo)):
                salida[(id_identidad, par[0])] = "otro"
                n_arbitro += 1
                continue
            if dispara:
                n_vetadas += 1
            if solo_catalogo:
                continue  # el A/B lo sigue decidiendo el voto de la identidad
            salida[(id_identidad, par[0])] = nueva
            n_cambios += nueva != etiqueta
    # ── PORTERO CON DETECCIÓN DÉBIL (flag `por_observacion.portero_conf_min`) ──
    # Las observaciones de un portero no pasan por el voto de color (las decide la posición), así
    # que una detección muy dudosa cerca de la portería (un trozo de caja, una sombra) hereda la
    # ficha de portero. Con el flag, la que tiene confianza del detector < `portero_conf_min`
    # sale a 'otro'. GT demo del alevín A: los dos fantasmas coronados portero_B tienen 0,31 y
    # 0,34; las cajas de personas reales, ≥ 0,67. 0 = apagado.
    conf_portero = float(cfg.get("portero_conf_min", 0.0))
    if conf_portero > 0 and confianzas:
        for id_identidad, identidad in enumerate(identidades, start=1):
            if str(equipos.get(id_identidad, "otro")) not in ("portero_A", "portero_B"):
                continue
            for tracklet in identidad:
                for par in tracklet.det_idxs:
                    c = confianzas.get((int(par[0]), int(par[1])))
                    if c is not None and c < conf_portero:
                        salida[(id_identidad, int(par[0]))] = "otro"
    # ── CAÍDA DE CONFIANZA (flags `por_observacion.conf_caida_rel` y `conf_caida_max`) ──
    # La pista que se engancha un instante a un trozo o a una mancha se delata porque la
    # confianza del detector se hunde respecto a la de SU propia identidad: esa observación
    # sale a 'otro'. Hacen falta las dos condiciones (baja en absoluto y respecto a su
    # mediana): quien siempre se ve mal (jugador lejano) no se toca. 0 = apagado.
    caida_rel = float(cfg.get("conf_caida_rel", 0.0))
    caida_max = float(cfg.get("conf_caida_max", 0.0))
    # EXCEPCIÓN (flags `conf_caida_vecino_m` y `conf_caida_iou_max`, 0 = apagada): la confianza
    # también se hunde cuando un jugador real queda medio tapado por un compañero. Se le deja en
    # su equipo si hay otra detección con el pie a <= vecino_m m y su caja CRUDA no pisa ninguna
    # otra (IoU <= iou_max). Una mancha suelta no tiene vecino; un duplicado pisa la caja de la
    # persona a la que copia. Cajas crudas: las suavizadas se solapan en los cruces.
    vecino_m = float(cfg.get("conf_caida_vecino_m", 0.0))
    iou_max = float(cfg.get("conf_caida_iou_max", 0.0))
    cajas_por_frame: dict[int, list[tuple[int, tuple]]] = {}
    for (f_c, j_c), d_c in (cajas_crudas or {}).items():
        cajas_por_frame.setdefault(int(f_c), []).append((int(j_c), d_c))

    def _tapado_sin_duplicar(frame: int, det: int) -> bool:
        if vecino_m <= 0 or (frame, det) not in (cajas_crudas or {}):
            return False
        d = cajas_crudas[(frame, det)]
        otras = [o for k, o in cajas_por_frame.get(frame, []) if k != det]
        cerca = any(np.hypot(d[0] - o[0], d[1] - o[1]) <= vecino_m for o in otras)
        return cerca and all(_iou(d[2:6], o[2:6]) <= iou_max for o in otras)

    if caida_rel > 0 and confianzas:
        for id_identidad, identidad in enumerate(identidades, start=1):
            obs = [(int(p[0]), int(p[1])) for t in identidad for p in t.det_idxs]
            confs = {o: confianzas[o] for o in obs if o in confianzas}
            if not confs:
                continue
            limite = min(caida_max, caida_rel * float(np.median(list(confs.values()))))
            for (frame, det), c in confs.items():
                if c < limite and not _tapado_sin_duplicar(frame, det):
                    salida[(id_identidad, frame)] = "otro"
    if requiere:
        logger.info(
            "Catálogo que requiere identidad: %d observaciones que disparaban se quedan en A/B "
            "(identidad ≥ %.2f o trozo ≥ %.2f)",
            n_vetadas,
            float(cfg_req.get("frac_identidad", 0.5)),
            float(cfg_req.get("frac_trozo", 1.0)),
        )
    if salida:
        logger.info(
            "Etiqueta por observación (ventana %.1f s): %d observaciones "
            "etiquetadas, %d cambian respecto al voto de su identidad"
            "%s",
            ventana,
            len(salida),
            n_cambios,
            (
                f", {n_arbitro} sacadas de los equipos por el catálogo arbitral"
                if n_arbitro
                else ""
            ),
        )
    return salida


def partir_identidades_por_equipo(
    identidades: list,
    equipos: dict[int, str],
    etiquetas_por_obs: dict[tuple[int, int], str],
) -> tuple[list, dict[int, str], dict[tuple[int, int], str]]:
    """Parte identidades quimera donde cambia la etiqueta resuelta (ignorando 'otro')."""
    from src.tracking.field_tracker import Tracklet

    nuevas_ids, nuevos_eq, nuevas_obs = [], {}, {}
    for i, ident in enumerate(identidades, start=1):
        etq_base = equipos.get(i, "otro")
        obs = sorted(
            (
                (int(f), float(t), pos, int(j))
                for tr in ident
                for t, pos, (f, j) in zip(tr.ts, tr.pos, tr.det_idxs)
            ),
            key=lambda o: o[0],
        )
        trozos, actual, ultimo = [], [], None
        for item in obs:
            et = etiquetas_por_obs.get((i, item[0])) or etq_base
            if et != "otro":
                if ultimo is not None and et != ultimo:
                    trozos.append((ultimo, actual))
                    actual = []
                ultimo = et
            actual.append(item)
        if actual:
            trozos.append((ultimo or etq_base, actual))
        # Con un solo trozo la identidad se conserva tal cual (con sus tracklets originales).
        partir = len(trozos) > 1
        for etq_t, items in trozos if partir else [(etq_base, obs)]:
            nid = len(nuevas_ids) + 1
            if partir:
                f0, t0, p0, j0 = items[0]
                tr = Tracklet(nid, t0, p0, j0, f0)
                for f, t, p, j in items[1:]:
                    tr.anadir(t, p, j, f)
            nuevas_ids.append([tr] if partir else ident)
            nuevos_eq[nid] = etq_t
            for f, _t, _p, _j in items:
                if (i, f) in etiquetas_por_obs:
                    nuevas_obs[(nid, f)] = etiquetas_por_obs[(i, f)]
    return nuevas_ids, nuevos_eq, nuevas_obs
