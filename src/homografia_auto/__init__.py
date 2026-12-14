"""Homografía automática de un campo nuevo: solo hace falta el vídeo (o una imagen) y la modalidad.

    from src.homografia_auto import calibrar
    r = calibrar("partido.mp4", "F11", png="depuracion.png")
    r.pixel_a_metros([[960, 540]]), r.largo, r.ancho, r.confianza

Desde consola:  python -m src.homografia_auto VIDEO_O_IMAGEN F11|F7 [--png salida.png]
"""

from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from src.homografia_auto import ajuste, camara, confianza, depuracion, lineas
from src.homografia_auto.fondo import cargar_fondo

ANCHO_TRABAJO = 2560  # a menos resolución desaparecen las rayas finas del fondo
CONFIANZA_MINIMA = 0.5  # por debajo, pedir los 4 clics a mano


@dataclass
class Calibracion:
    """Resultado en píxeles de la imagen ORIGINAL."""

    H: np.ndarray | None  # píxel sin distorsión → metros
    largo: float | None
    ancho: float | None
    confianza: float
    optica: str = ""  # «plana» | «cilindrica»
    camara: np.ndarray | None = None  # 8 parámetros (src/homografia_auto/camara.py)
    tamano: tuple[int, int] = (0, 0)
    medidas: dict = field(default_factory=dict)

    @property
    def necesita_clics(self) -> bool:
        return self.H is None or self.confianza < CONFIANZA_MINIMA

    def pixel_a_metros(self, px) -> np.ndarray:
        """Píxeles originales → metros, deshaciendo la lente. NaN si no cae en el suelo."""
        px = np.atleast_2d(np.asarray(px, float))
        if self.camara is None:
            return np.full(px.shape, np.nan)
        return camara.a_suelo(self.camara, px, self.optica, *self.tamano)


def calibrar(entrada, modalidad: str, png: str | Path | None = None) -> Calibracion:
    """`entrada`: vídeo, imagen o array BGR. `modalidad`: «F11» o «F7»."""
    if modalidad not in ("F11", "F7"):
        raise ValueError("modalidad tiene que ser F11 o F7")
    original = cargar_fondo(entrada)
    h0, w0 = original.shape[:2]
    esc = min(1.0, ANCHO_TRABAJO / w0)
    img = cv2.resize(
        original, (round(w0 * esc), round(h0 * esc)), interpolation=cv2.INTER_AREA
    )
    cesped = lineas.mascara_cesped(img)
    rayas, resp = lineas.rayas(img, cesped)
    grupos = lineas.agrupar_rayas(img, rayas, resp, cesped)
    k3 = np.ones((3, 3), np.uint8)
    escenas = [
        ajuste.escena(
            (
                np.where(
                    cv2.dilate(
                        ((rayas > 0) & (cv2.dilate(g, k3) == 0)).astype(np.uint8), k3
                    )
                    > 0,
                    0.0,
                    resp,
                )
                if len(grupos) > 1
                else resp
            ),
            g,
            cesped,
        )
        for g in grupos
    ]
    if len(grupos) > 1:
        # La unión también compite: si el color parte un mismo campo (sombra,
        # desgaste), ningún grupo suelto lo contiene entero.
        grupos.append(rayas)
        escenas.append(ajuste.escena(resp, rayas, cesped))
    sols = ajuste.buscar(escenas, modalidad)
    med = confianza.medir(sols, escenas[sols[0].grupo]) if sols else {}
    conf = confianza.probabilidad(med) if sols else 0.0
    if sols and conf < 0.5 and sols[0].q[2] < confianza.H_MINIMA:
        # El coste de cada grupo de rayas se mide sobre sus propias rayas, y un grupo de otra
        # modalidad (o de distractores) se explica fácil con una cámara aplastada. Si la mejor por
        # coste no tiene apoyo y tiene la cámara rasante (búsqueda aplastada), gana la candidata
        # final con la cámara plausible y más apoyo real en la imagen.
        base = list(sols)
        for i in range(1, len(base)):
            orden = [base[i]] + base[:i] + base[i + 1 :]  # noqa: E203
            m_i = confianza.medir(orden, escenas[base[i].grupo])
            c_i = confianza.probabilidad(m_i)
            if c_i > conf + 0.05 and base[i].q[2] >= confianza.H_MINIMA:
                med, conf, sols = m_i, c_i, orden
    s = sols[0] if sols else None
    e = escenas[s.grupo] if s is not None else escenas[0]
    rayas_vis = grupos[s.grupo] if s is not None else rayas
    if png is not None:
        Path(png).parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(
            str(png), depuracion.dibujar(img, rayas_vis, cesped, s, med, conf, e, rayas)
        )
    if s is None:
        return Calibracion(None, None, None, 0.0, tamano=(w0, h0))
    q = s.q.copy()
    q[6] /= esc
    return Calibracion(
        camara.homografia(q, w0, h0), s.largo, s.ancho, conf, s.optica, q, (w0, h0), med
    )
