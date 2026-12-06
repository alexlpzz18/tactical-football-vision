"""Perfiles de tracking: composición nombrada del pipeline completo.

Este módulo es el ÚNICO lugar donde se compone el pipeline de tracking
(Etapa A → cosido → filtros → exclusión → cota). Lo usan tanto el banco
de evaluación como el procesador de producción, de modo que el banco mide
LITERALMENTE el mismo código que corre en producción y adoptar un perfil
es una decisión de configuración, no un rewrite.

Perfiles:
- "oficial": el pipeline validado conservador (Etapa A con min_frames=3 +
  cosido goloso). Baseline: 89 identidades, HOTA 0.106, cobertura 0.140.
- "candidato": la pila de la Tarea 3 (rescate de cortos + cosido global +
  exclusión espacial con salvaguarda de marcaje + cota blanda de
  plantilla). 58 identidades, HOTA 0.172, cobertura 0.384.
- "bytetrack": la base NUEVA (11-ago-2026). La asociación la hace
  ByteTrack sobre nuestras detecciones y encima va el cosido por PUREZA,
  sin cota de plantilla. Medido contra el mismo banco: cobertura 0.558,
  concurrencia 23 (GT 22), IDF1 0.443, tasa de IDSW 0.147 y 5 quimeras,
  frente a 0.551 / 34 / 0.259 / 0.301 / 23 del candidato. Domina al
  candidato en todo salvo un empate técnico en cobertura.

Los parámetros finos de cada pieza viven en configs/tracking.yaml; el
perfil decide QUÉ piezas se activan y con qué overrides.
"""

import bisect
import logging

import numpy as np

from src.tracking.asociacion_bytetrack import (
    ParametrosByteTrack,
    ParametrosCosteColor,
    asociar_con_bytetrack,
)
from src.tracking.corte_en_cruces import ParametrosCorteCruces, cortar_y_reenlazar
from src.tracking.cosido_pureza import ParametrosCosidoPureza, coser_por_pureza
from src.tracking.cota_plantilla import fusionar_hasta_cota
from src.tracking.exclusion_espacial import fusionar_identidades_duplicadas
from src.tracking.field_tracker import ConservativeTracker, ParametrosEtapaA, Tracklet
from src.tracking.puerta_reentrada import (
    ParametrosPuertaReentrada,
    aplicar_puerta_reentrada,
)
from src.tracking.stitcher import (
    ParametrosCosido,
    TrackletStitcher,
    filtrar_identidades_cortas,
)

logger = logging.getLogger(__name__)

PERFILES = ("oficial", "candidato", "bytetrack")

# Perfiles a los que NO se les aplica la fase reparadora del post-proceso
# (consolidación y corte de velocidad). Esas dos piezas se construyeron
# para tapar defectos de NUESTRA asociación —racimos de fichas duplicadas
# y cadenas quimera que teletransportan— y sobre una asociación que no los
# tiene solo restan. Medido sobre la base ByteTrack (11-ago-2026):
#
#   solo interpolación        cob. 0.558  IDF1 0.443  quimeras 5
#   + corte de velocidad      cob. 0.553  IDF1 0.402  quimeras 5
#   + post-proceso completo   cob. 0.459  IDF1 0.433  quimeras 2
#
# El corte pierde IDF1 sin ganar pureza, y la consolidación se lleva por
# delante un 18 % de la cobertura.
_SOLO_INTERPOLA = ("bytetrack",)

# Umbral de "recorte cercano" para las firmas de la salvaguarda de marcaje
# (coherente con la agregación del clasificador de equipos)
_UMBRAL_MY_FIRMA = 45.0
_COLOR_MAX_DIST_FIRMA = 1.2


def correr_perfil(
    cache: list[dict],
    fps: float,
    sample: int,
    cfg_tracking: dict,
    perfil: str = "oficial",
    colores: dict | None = None,
    clasificador=None,
    cfg_equipos: dict | None = None,
    embeddings: dict | None = None,
) -> list[list[Tracklet]]:
    """Corre el pipeline de tracking completo según el perfil.

    Args:
        cache: lista de frames del caché de detecciones (ver cache_io).
        fps, sample: metadatos del caché.
        cfg_tracking: contenido de configs/tracking.yaml.
        perfil: 'oficial' o 'candidato'.
        colores: caché de colores {(frame_idx, det_idx): feature} — solo lo
            usa el candidato para la salvaguarda de marcaje (opcional).
        clasificador: TeamClassifierColor YA entrenado, para las firmas de
            la salvaguarda (opcional; sin él no hay salvaguarda).

    Returns:
        Identidades (listas de tracklets), listas para el adaptador de
        evaluación o para el export de producción.
    """
    if perfil not in PERFILES:
        raise ValueError(f"Perfil desconocido: {perfil!r} (usa uno de {PERFILES})")

    if perfil == "bytetrack":
        return _perfil_bytetrack(
            cache, fps, sample, cfg_tracking, colores, embeddings, clasificador
        )

    params_a = dict(cfg_tracking["etapa_a"])
    params_cosido = dict(cfg_tracking["cosido"])
    if perfil == "candidato":
        params_a["min_frames"] = 1  # rescate de cortos
        params_cosido["metodo"] = "global"

    tracker = ConservativeTracker(ParametrosEtapaA.desde_dict(params_a))
    tracklets = tracker.procesar(cache, fps, sample)

    stitcher = TrackletStitcher(ParametrosCosido.desde_dict(params_cosido))
    identidades = stitcher.coser(tracklets)  # sin veto de color (medido: no aporta)

    if perfil == "candidato":
        cfg_rescate = cfg_tracking.get("rescate_cortos", {})
        identidades = filtrar_identidades_cortas(
            identidades, cfg_rescate.get("min_frames_identidad", 3)
        )

        # ⚠️ SE LEE `activa`, que antes se ignoraba.
        #
        # Los cuatro configs de tracking traen `activa: false` en estas dos
        # secciones y este código nunca miraba la clave: las dos fusiones
        # corrían igual. `postprocesar` sí la lee para consolidación e
        # interpolación, así que la asimetría era pura despiste.
        #
        # La cota de plantilla es además el fracaso canónico del proyecto
        # ("ya fracasamos con la cota de plantilla por confundirlo") y
        # CLAUDE.md la daba por apagada. Estaba dormido —los dos configs
        # de producción usan `perfil: bytetrack`, que no pasa por aquí—
        # pero el día que alguien probara `candidato` se habría comido una
        # fusión que creía desactivada. Cazado por la auditoría de guardas
        # del 27-ago-2026.
        firmas = _firmas_de_marcaje(identidades, colores, clasificador, cfg_equipos)
        cfg_excl = cfg_tracking.get("exclusion_espacial", {})
        if cfg_excl.get("activa", True):
            identidades = fusionar_identidades_duplicadas(
                identidades,
                cfg_excl.get("dist_max", 1.5),
                cfg_excl.get("min_frames_comunes", 3),
                firmas=firmas,
                color_max_dist=_COLOR_MAX_DIST_FIRMA,
            )

        cfg_cota = cfg_tracking.get("cota_plantilla", {})
        if cfg_cota.get("activa", True):
            identidades = fusionar_hasta_cota(
                identidades,
                cfg_cota.get("cota", 23),
                cfg_cota.get("coste_max", 4.0),
            )

    logger.info("Perfil %s: %d identidades", perfil, len(identidades))
    return identidades


def _perfil_bytetrack(
    cache: list[dict],
    fps: float,
    sample: int,
    cfg_tracking: dict,
    colores: dict | None,
    embeddings: dict | None = None,
    clasificador=None,
) -> list[list[Tracklet]]:
    """Asociación con ByteTrack + cosido por pureza (sin cota de plantilla).

    No pasa por la Etapa A ni por el cosido/exclusión/cota del candidato:
    esas piezas existían para arreglar los defectos de NUESTRA asociación
    y, medidas sobre una asociación que no los tiene, solo restan (ver
    docs/experimentos_tracking.md, "¿Aporta nuestro tracking...?": el
    post-proceso completo bajaba la cobertura de ByteTrack de 0.516 a
    0.441).
    """
    # Término de COLOR en la asociación (flag `coste_color`, apagado por defecto;
    # docs/diagnostico_22oct_g.md, bloque B). Sus umbrales van relativos a ‖A − B‖, la separación
    # de los prototipos del clasificador ya entrenado.
    params_color = ParametrosCosteColor.desde_dict(cfg_tracking.get("coste_color"))
    params_cruces = ParametrosCorteCruces.desde_dict(cfg_tracking.get("corte_cruces"))
    # Variante SIN COLOR (docs/diagnostico_23oct_b.md, bloque 2): mismo corte, reenlace solo por
    # movimiento con la puerta que crece con el hueco. No puede convivir con la de color.
    params_sin_color = ParametrosCorteCruces.desde_dict(
        cfg_tracking.get("corte_cruces_sin_color")
    )
    params_sin_color.usar_color = False
    if params_cruces.activo and params_sin_color.activo:
        raise ValueError(
            "corte_cruces y corte_cruces_sin_color no pueden ir los dos encendidos"
        )
    separacion = None
    if params_color.activo or params_cruces.activo:
        if clasificador is None or getattr(clasificador, "_prototipos", None) is None:
            raise ValueError(
                "coste_color y corte_cruces necesitan el clasificador de equipos entrenado"
            )
        pr = clasificador._prototipos
        separacion = float(np.linalg.norm(pr.a - pr.b))
    asociacion = (cfg_tracking.get("bytetrack") or {}).get("asociacion", "bytetrack")
    if asociacion == "eiou":
        # IoU de cajas ampliadas en rondas, sin Kalman (docs/plan_literatura.md, método 1).
        # Interruptor `bytetrack.asociacion: eiou`; por defecto, ByteTrack.
        from src.tracking.asociacion_eiou import ParametrosEIoU, asociar_con_eiou

        if params_color.activo:
            raise ValueError("bytetrack.asociacion: eiou no admite coste_color")
        identidades = asociar_con_eiou(
            cache, fps, sample, ParametrosEIoU.desde_dict(cfg_tracking.get("eiou"))
        )
    elif asociacion == "bytetrack":
        identidades = asociar_con_bytetrack(
            cache,
            fps,
            sample,
            ParametrosByteTrack.desde_dict(cfg_tracking.get("bytetrack")),
            colores=colores,
            separacion=separacion,
            params_color=params_color,
        )
    else:
        raise ValueError(f"bytetrack.asociacion desconocida: {asociacion}")
    # CORTAR EN LOS CRUCES Y REENLAZAR (flag `corte_cruces`, apagado; docs/diagnostico_22oct_g.md,
    # B2): se parte cada pista donde su caja se solapa con otra y se reúne lo que sale del cruce
    # con lo que entró, por movimiento en metros y color de los frames limpios.
    if params_cruces.activo:
        identidades = cortar_y_reenlazar(
            identidades, cache, colores, separacion, params_cruces
        )
    elif params_sin_color.activo:
        identidades = cortar_y_reenlazar(
            identidades, cache, None, None, params_sin_color
        )
    dt = sample / fps if fps else 0.12
    # Puerta de apariencia en la RE-ENTRADA, ANTES del cosido: aquí se
    # parte lo que ByteTrack recuperó sobre la persona equivocada, y el
    # cosido de abajo es quien puede volver a unirlo si se equivocó.
    alturas = {
        (e["frame_idx"], i): float(d[5] - d[3])
        for e in cache
        for i, d in enumerate(e["dets"])
    }
    params_puerta = ParametrosPuertaReentrada.desde_dict(
        cfg_tracking.get("puerta_reentrada")
    )
    cruces = _detecciones_en_cruce(cache) if params_puerta.mirar_cruces else None
    identidades = aplicar_puerta_reentrada(
        identidades,
        colores,
        dt,
        params_puerta,
        embeddings=embeddings,
        alturas=alturas,
        cruces=cruces,
    )
    cfg_rescate = cfg_tracking.get("rescate_huerfanas") or {}
    if cfg_rescate.get("activo", False):
        identidades = _rescatar_cadenas_huerfanas(
            identidades, cache, fps, sample, cfg_rescate
        )
    # El cosido corre SIN resolución local, a propósito: aquí se leía una clave
    # `_resolucion` que «inyectaba el processor» y que nadie escribía, así que el
    # resultado siempre fue `resolucion=None`. Cablearla se midió en las dos patas y
    # NO se adopta: fabrica quimeras (docs/resolucion_en_cosido.md). Sin resolución,
    # `jitter_px` no tiene efecto en este perfil.
    identidades = coser_por_pureza(
        identidades,
        colores,
        ParametrosCosidoPureza.desde_dict(cfg_tracking.get("cosido_pureza")),
        resolucion=None,
        jitter_px=_jitter(cfg_tracking, uso="cosido"),
        dt=dt,
    )
    if cfg_rescate.get("activo", False):
        identidades = _rellenar_huecos_huerfanas(identidades, cache, cfg_rescate)
    return identidades


def _rescatar_cadenas_huerfanas(
    identidades: list[list[Tracklet]],
    cache: list[dict],
    fps: float,
    sample: int,
    cfg: dict,
) -> list[list[Tracklet]]:
    """Rescata cadenas de detecciones huérfanas (≥ min_frames) en metros."""
    asignadas = {par for ident in identidades for tr in ident for par in tr.det_idxs}
    conf_min = float(cfg.get("conf_min", 0.30))
    dist_ex = float(cfg.get("dist_existente_m", 1.5))
    params_a = ParametrosEtapaA(
        v_max=float(cfg.get("v_max", 9.0)),
        margen=float(cfg.get("margen", 1.0)),
        ambig_factor=float(cfg.get("ambig_factor", 0.5)),
        max_gap_dts=float(cfg.get("max_gap_dts", 3.0)),
        min_frames=int(cfg.get("min_frames", 2)),
    )
    orphan_cache = []
    mapa_idx: dict[int, list[int]] = {}
    for e in cache:
        fr = e["frame_idx"]
        dets = e["dets"]
        asig_pos = np.array(
            [[d[0], d[1]] for j, d in enumerate(dets) if (fr, j) in asignadas],
            dtype=float,
        )
        odets = []
        omap = []
        for j, d in enumerate(dets):
            if (fr, j) in asignadas or d[6] < conf_min:
                continue
            if len(asig_pos) > 0:
                if (
                    np.min(np.linalg.norm(asig_pos - np.array([d[0], d[1]]), axis=1))
                    <= dist_ex
                ):
                    continue
            odets.append(d)
            omap.append(j)
        orphan_cache.append({"frame_idx": fr, "t": e["t"], "dets": odets})
        mapa_idx[fr] = omap

    rescatados = ConservativeTracker(params_a).procesar(orphan_cache, fps, sample)
    if not rescatados:
        return identidades

    next_id = max((tr.id for ident in identidades for tr in ident), default=0) + 1
    for tr in rescatados:
        tr.det_idxs = [(fr, mapa_idx[fr][oj]) for fr, oj in tr.det_idxs]
        tr.id = next_id
        next_id += 1
    logger.info("Rescate huérfanas: %d cadenas añadidas", len(rescatados))
    return list(identidades) + [[tr] for tr in rescatados]


def _rellenar_huecos_huerfanas(
    identidades: list[list[Tracklet]],
    cache: list[dict],
    cfg: dict,
) -> list[list[Tracklet]]:
    """Convierte huecos interpolados en observaciones reales si cae una huérfana cerca."""
    dist_hueco = float(cfg.get("dist_hueco_m", 1.5))
    max_hueco = float(cfg.get("max_hueco_s", 6.0))
    conf_min = float(cfg.get("conf_min", 0.30))
    if dist_hueco <= 0 or not identidades:
        return identidades

    asignadas = {par for ident in identidades for tr in ident for par in tr.det_idxs}
    frames_ord = [e["frame_idx"] for e in cache]
    t_por_frame = {e["frame_idx"]: e["t"] for e in cache}
    huerfanas: dict[int, list[tuple[int, np.ndarray]]] = {}
    for e in cache:
        fr = e["frame_idx"]
        lista = [
            (j, np.array([d[0], d[1]], dtype=float))
            for j, d in enumerate(e["dets"])
            if (fr, j) not in asignadas and d[6] >= conf_min
        ]
        if lista:
            huerfanas[fr] = lista

    cand_por_frame: dict[int, list[tuple[float, int, int, np.ndarray]]] = {}
    for idx, ident in enumerate(identidades):
        obs = sorted(
            (f, t_por_frame[f], pos)
            for tr in ident
            for pos, (f, _) in zip(tr.pos, tr.det_idxs)
            if f in t_por_frame
        )
        for (f0, t0, p0), (f1, t1, p1) in zip(obs[:-1], obs[1:]):
            if t1 - t0 <= 0 or t1 - t0 > max_hueco:
                continue
            i0 = bisect.bisect_right(frames_ord, f0)
            i1 = bisect.bisect_left(frames_ord, f1)
            for fr in frames_ord[i0:i1]:
                lista = huerfanas.get(fr)
                if not lista:
                    continue
                alfa = (t_por_frame[fr] - t0) / (t1 - t0)
                pi = p0 + alfa * (p1 - p0)
                for j, po in lista:
                    dist = float(np.linalg.norm(po - pi))
                    if dist <= dist_hueco:
                        cand_por_frame.setdefault(fr, []).append((dist, idx, j, po))

    extra: dict[int, list[tuple[float, np.ndarray, int, int]]] = {}
    for fr, cands in cand_por_frame.items():
        cands.sort(key=lambda x: x[0])
        usados_id: set[int] = set()
        usados_j: set[int] = set()
        for _dist, idx, j, po in cands:
            if idx in usados_id or j in usados_j:
                continue
            usados_id.add(idx)
            usados_j.add(j)
            extra.setdefault(idx, []).append((t_por_frame[fr], po, j, fr))

    for idx, nuevos in extra.items():
        obs_tot = [
            (t, pos, det_idx, fr)
            for tr in identidades[idx]
            for t, pos, (fr, det_idx) in zip(tr.ts, tr.pos, tr.det_idxs)
        ]
        obs_tot.extend(nuevos)
        obs_tot.sort(key=lambda o: (o[3], o[0]))
        t0, p0, j0, f0 = obs_tot[0]
        tr_nuevo = Tracklet(identidades[idx][0].id, t0, p0, j0, f0)
        for t, pos, det_idx, fr in obs_tot[1:]:
            tr_nuevo.anadir(t, pos, det_idx, fr)
        identidades[idx] = [tr_nuevo]

    if extra:
        n_obs = sum(len(v) for v in extra.values())
        logger.info("Rescate huecos: %d huérfanas reintegradas", n_obs)
    return identidades


def _detecciones_en_cruce(cache: list[dict], iou_min: float = 0.1) -> set:
    """Claves (frame, det_idx) cuya caja se solapa con otra del mismo frame.

    Es donde la geometría deja de distinguir a dos cuerpos, y por tanto
    donde el emparejamiento por IoU se juega a cara o cruz.
    """

    def iou(a, b):
        x1, y1 = max(a[0], b[0]), max(a[1], b[1])
        x2, y2 = min(a[2], b[2]), min(a[3], b[3])
        inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
        if inter <= 0:
            return 0.0
        ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
        return inter / ua if ua > 0 else 0.0

    en_cruce = set()
    for e in cache:
        cajas = [d[2:6] for d in e["dets"]]
        for i, ci in enumerate(cajas):
            for j, cj in enumerate(cajas):
                if i != j and iou(ci, cj) > iou_min:
                    en_cruce.add((e["frame_idx"], i))
                    break
    return en_cruce


def _jitter(cfg_tracking: dict, uso: str = "corte") -> float:
    """Vibración de la caja del detector en píxeles, según para qué.

    El mismo número NO sirve para las dos cosas, y medirlo lo dejó claro
    (benjamín, 10-ago-2026):

    - El **corte de velocidad** pregunta "¿este salto cabe dentro del
      ruido?". Ahí hay que usar el ruido REAL medido (3,5 px de
      desplazamiento entre frames), o se trocean identidades sanas.
    - La **consolidación** pregunta algo distinto: "¿estas dos fichas son
      la misma persona?". Ensancharla con todo el margen de ruido
      sobre-fusiona jugadores distintos, y esas quimeras acaban
      troceadas por el propio corte. Medido: con jitter 3,5 en ambos, la
      vida mediana de las identidades del medio campo caía de 13,5 s a
      6,9 s frente a usar 2,0 solo en la consolidación.

    Por eso `jitter_px_consolidacion` se puede fijar aparte; si no está,
    se hereda `jitter_px` (comportamiento de antes).
    """
    cfg = cfg_tracking.get("escalado_resolucion", {})
    base = cfg.get("jitter_px", 2.0)
    if uso == "consolidacion":
        return cfg.get("jitter_px_consolidacion", base)
    return base


def postprocesar(
    identidades: list[list[Tracklet]],
    equipos: dict[int, str],
    frames_ts: list[tuple[int, float]],
    cfg_tracking: dict,
    resolucion=None,
    perfil: str = "candidato",
) -> tuple[list, dict[int, str]]:
    """Fase POST-clasificación, compartida banco↔producción.

    Orden medido (docs/experimentos_tracking.md, "concurrencia"):
      1. identidades → trayectorias crudas (todo observación real)
      2. CONSOLIDACIÓN de fichas del mismo equipo montadas — antes de
         interpolar, para que la fusión se decida con observaciones reales
         y la identidad resultante llegue más densa a la interpolación
      3. INTERPOLACIÓN de los huecos que queden

    Consolidar DESPUÉS de interpolar es peor (medido): se comparan estelas
    interpoladas entre sí y la fusión hereda los fantasmas.

    Args:
        identidades: salida de correr_perfil.
        equipos: {id_identidad: etiqueta} ya clasificado (con porteros y
            staff aplicados).
        frames_ts: [(frame_idx, t), ...] de todos los frames del caché.
        cfg_tracking: contenido de configs/tracking.yaml.
        resolucion: ResolucionCampo opcional (src/tracking/resolucion.py).
            Con ella los umbrales de corte, consolidación e interpolación
            se adaptan a los metros-por-píxel de cada zona, en vez de ser
            los mismos junto a la cámara y en el fondo.
        perfil: qué asociación produjo las identidades. Con "bytetrack"
            se saltan la consolidación y el corte de velocidad (ver
            _SOLO_INTERPOLA).

    Returns:
        (trayectorias, equipos) — los equipos se renumeran si la
        consolidación fusiona identidades.
    """
    from src.tracking.consolidacion import consolidar_colocadas
    from src.tracking.corte_velocidad import cortar_por_velocidad
    from src.tracking.interpolacion import (
        identidades_a_trayectorias,
        interpolar_trayectorias,
    )

    from src.tracking.suavizado import ParametrosSuavizado, suavizar_trayectorias

    trayectorias = identidades_a_trayectorias(identidades)
    reparadoras = perfil not in _SOLO_INTERPOLA

    # SUAVIZADO antes de interpolar: ataca el ruido de proyección, que es
    # lo que hace ilegible el fondo del campo (allí 1 px vale medio metro
    # y el temblor de la caja simula decenas de m/s). No toca la
    # identidad ni el número de puntos, así que la cobertura no se paga.
    cfg_suave = cfg_tracking.get("suavizado", {})
    if cfg_suave.get("activo", False) and cfg_suave.get("metodo") == "rts":
        # RTS con ruido local medido de los datos (docs/registro_mision.md, H1). Interruptor:
        # `suavizado.metodo: rts`. Con media o savgol, el camino de siempre.
        from src.tracking.suavizado_rts import ParametrosRTS, suavizar_rts

        trayectorias = suavizar_rts(
            trayectorias,
            dict(frames_ts),
            ParametrosRTS.desde_dict(cfg_suave.get("rts")),
        )
    elif cfg_suave.get("activo", False):
        trayectorias = suavizar_trayectorias(
            trayectorias,
            ParametrosSuavizado.desde_dict(cfg_suave),
            resolucion=resolucion,
            dt=cfg_suave.get("dt", 0.12),
        )

    cfg_consol = cfg_tracking.get("consolidacion", {})
    if reparadoras and cfg_consol.get("activa", False):
        trayectorias, equipos = consolidar_colocadas(
            trayectorias,
            equipos,
            dist_max=cfg_consol.get("dist_max", 6.0),
            min_frames_comunes=cfg_consol.get("min_frames_comunes", 20),
            resolucion=resolucion,
            jitter_px=_jitter(cfg_tracking, "consolidacion"),
        )

    # Corte de teletransportes: va DESPUÉS de consolidar (una fusión puede
    # crear un salto) y ANTES de interpolar (para no rellenar el salto).
    cfg_corte = cfg_tracking.get("corte_velocidad", {})
    if reparadoras and cfg_corte.get("activo", False):
        trayectorias, equipos = cortar_por_velocidad(
            trayectorias,
            equipos,
            dict(frames_ts),
            v_max=cfg_corte.get("v_max", 8.5),
            duracion_min=cfg_corte.get("duracion_min", 0.5),
            min_observaciones=cfg_corte.get("min_observaciones", 3),
            v_teleport=cfg_corte.get("v_teleport", 60.0),
            resolucion=resolucion,
            jitter_px=_jitter(cfg_tracking),
        )

    cfg_interp = cfg_tracking.get("interpolacion", {})
    if cfg_interp.get("activa", False):
        trayectorias = interpolar_trayectorias(
            trayectorias,
            frames_ts,
            cfg_interp.get("max_hueco", 6.0),
            resolucion=resolucion,
            hueco_min=cfg_interp.get("hueco_min", 1.0),
        )

    return trayectorias, equipos


def _firmas_de_marcaje(
    identidades: list[list[Tracklet]],
    colores: dict | None,
    clasificador,
    cfg_equipos: dict | None = None,
) -> dict[int, tuple[str, np.ndarray]] | None:
    """Firma fiable por identidad para la salvaguarda de marcaje.

    (etiqueta de equipo, color medio) construidos SOLO con recortes
    cercanos (my < umbral), donde el color es señal. Identidades sin
    recortes cercanos no tienen firma (no se puede juzgar).
    """
    if colores is None or clasificador is None:
        return None
    # El eje de PROFUNDIDAD depende de dónde esté la cámara (banda vs
    # detrás de portería): con el eje equivocado, "recorte cercano"
    # selecciona por una coordenada que no mide la distancia.
    from src.team_classification.pipeline_equipos import _profundidad_configurada

    modelo, profundidad = _profundidad_configurada(cfg_equipos or {})
    umbral = (
        (cfg_equipos or {})
        .get("agregacion", {})
        .get("umbral_profundidad_m", _UMBRAL_MY_FIRMA)
    )
    firmas = {}
    for indice, identidad in enumerate(identidades):
        from src.team_classification.feature_v2 import parte_camiseta_hs

        cercanos = [
            parte_camiseta_hs(colores[par])
            for tracklet in identidad
            for pos, par in zip(tracklet.pos, tracklet.det_idxs)
            if par in colores and profundidad.de(pos, modelo) < umbral
        ]
        if cercanos:
            media = np.mean(cercanos, axis=0)
            firmas[indice] = (clasificador.predict_color(media), media)
    logger.info(
        "Salvaguarda de marcaje: firma fiable para %d/%d identidades",
        len(firmas),
        len(identidades),
    )
    return firmas
