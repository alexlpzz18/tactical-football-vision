"""Imagen mediana de un vídeo: el campo sin jugadores. Se guarda en disco y no se recalcula."""

import hashlib
from pathlib import Path

import cv2
import numpy as np

CACHE = Path("outputs/homografia_auto/fondos")
EXT_IMAGEN = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}


def mediana_video(ruta: Path, n: int = 40, cache: Path = CACHE) -> np.ndarray:
    ruta = Path(ruta).resolve()
    st = ruta.stat()
    clave = hashlib.sha1(
        f"{ruta}|{st.st_size}|{st.st_mtime_ns}|{n}".encode()
    ).hexdigest()[:16]
    destino = Path(cache) / f"{clave}.png"
    if destino.exists():
        return cv2.imread(str(destino))
    cap = cv2.VideoCapture(str(ruta))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    frames = []
    for i in np.linspace(total * 0.03, total * 0.97, n).astype(int):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(i))
        ok, f = cap.read()
        if ok:
            frames.append(f)
    cap.release()
    if len(frames) < 5:
        raise ValueError(f"No se pueden leer fotogramas de {ruta}")
    img = np.median(np.stack(frames), axis=0).astype(np.uint8)
    destino.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(destino), img)
    return img


def cargar_fondo(entrada) -> np.ndarray:
    """Acepta un array BGR, una imagen o un vídeo."""
    if isinstance(entrada, np.ndarray):
        return entrada
    ruta = Path(entrada)
    if ruta.suffix.lower() in EXT_IMAGEN:
        img = cv2.imread(str(ruta))
        if img is None:
            raise ValueError(f"No se puede leer {ruta}")
        return img
    return mediana_video(ruta)
