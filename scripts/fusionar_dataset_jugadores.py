#!/usr/bin/env python
"""Une el dataset histórico de jugadores (~840 frames, YOLO de una clase) con el lote de 500
fotogramas de YouTube anotado en CVAT (lote_500_yt), en dos salidas. NO entrena nada.

Salida A — `detector_yolo_1300/` (detector de personas):
    Todas las cajas a la clase única 0 (`player`): equipo_A, equipo_B, portero y arbitro colapsan.
    Estructura YOLO estándar: images/{train,val}, labels/{train,val} y data.yaml.

Salida B — `clasificador_roles_500/` (roles, solo el lote nuevo):
    Conserva las 4 clases (equipo_A=0, equipo_B=1, portero=2, arbitro=3) y el atributo `equipo`
    del portero, AGRUPADO POR PARTIDO: una carpeta por partido con images/, labels/ y roles.csv
    (una fila por caja con su clase, el equipo del portero y la caja en píxeles).
    Por qué por partido: equipo_A/equipo_B solo significan algo dentro de un partido (cada vídeo
    fija qué equipación es A y cuál B). Mezclarlos o partir un partido entre train y val filtraría
    información.

Entradas:
    --historico DIR   (repetible) carpetas YOLO con images/ y labels/ (cualquier id de clase → 0).
    --lote500 DIR     carpeta del lote; dentro, una subcarpeta por partido con images/*.png y el
                      XML de CVAT for images 1.1 (busca annotations.xml en la propia subcarpeta,
                      en export/ o en export_local/).
    --val-partidos    partidos del lote nuevo que van a validación en la salida A (por defecto
                      ninguno). El histórico va entero a train salvo --val-historico.
    --salida DIR      donde se crean detector_yolo_1300/ y clasificador_roles_500/.

Ejemplo:
    python scripts/fusionar_dataset_jugadores.py \\
        --historico data/datasets/lote_alex_478 --historico data/datasets/lote_ayudante_360 \\
        --lote500 outputs/lote_500_yt --val-partidos yt_06_alcobendas \\
        --salida data/datasets/fusion_1300
"""

import argparse
import csv
import logging
import random
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

logger = logging.getLogger("fusionar_dataset_jugadores")

CLASES_ROLES = ["equipo_A", "equipo_B", "portero", "arbitro"]
EXTENSIONES = (".png", ".jpg", ".jpeg")


def leer_xml_cvat(ruta_xml: Path) -> dict:
    """Lee un XML de CVAT for images 1.1 → {nombre_imagen: (ancho, alto, [cajas])}.

    Cada caja: dict con label, x1, y1, x2, y2 y equipo (solo porteros; None en el resto).
    Las etiquetas que no son de las 4 clases se ignoran con un aviso.
    """
    imagenes = {}
    for img in ET.parse(ruta_xml).getroot().iter("image"):
        cajas = []
        for box in img.iter("box"):
            label = box.get("label")
            if label not in CLASES_ROLES:
                logger.warning(
                    "%s: etiqueta desconocida %r ignorada", img.get("name"), label
                )
                continue
            equipo = None
            for attr in box.iter("attribute"):
                if attr.get("name") == "equipo":
                    equipo = (attr.text or "").strip() or None
            if label == "portero" and equipo not in ("equipo_A", "equipo_B"):
                raise ValueError(
                    f"{img.get('name')}: portero sin atributo equipo válido"
                )
            cajas.append(
                {
                    "label": label,
                    "x1": float(box.get("xtl")),
                    "y1": float(box.get("ytl")),
                    "x2": float(box.get("xbr")),
                    "y2": float(box.get("ybr")),
                    "equipo": equipo if label == "portero" else None,
                }
            )
        nombre = Path(img.get("name")).name
        imagenes[nombre] = (int(img.get("width")), int(img.get("height")), cajas)
    return imagenes


def a_yolo(caja: dict, ancho: int, alto: int, clase: int) -> str:
    """Caja en píxeles → línea YOLO normalizada (clase cx cy w h), recortada a la imagen."""
    x1, x2 = max(0.0, caja["x1"]), min(float(ancho), caja["x2"])
    y1, y2 = max(0.0, caja["y1"]), min(float(alto), caja["y2"])
    return (
        f"{clase} {(x1 + x2) / 2 / ancho:.6f} {(y1 + y2) / 2 / alto:.6f} "
        f"{(x2 - x1) / ancho:.6f} {(y2 - y1) / alto:.6f}"
    )


def buscar_xml(carpeta: Path) -> Path | None:
    for cand in (
        "annotations.xml",
        "export/annotations.xml",
        "export_local/annotations.xml",
    ):
        if (carpeta / cand).exists():
            return carpeta / cand
    return None


def partidos_del_lote(lote: Path) -> dict:
    """{partido: (carpeta, anotaciones)} para cada subcarpeta con images/ y un XML de CVAT."""
    partidos = {}
    for d in sorted(p for p in lote.iterdir() if p.is_dir()):
        xml = buscar_xml(d)
        if xml is None or not (d / "images").is_dir():
            continue
        partidos[d.name] = (d, leer_xml_cvat(xml))
    if not partidos:
        raise SystemExit(f"No hay partidos con images/ y annotations.xml en {lote}")
    return partidos


def copiar_par(img: Path, lineas: list, dest: Path, split: str, nombre: str) -> None:
    """Copia la imagen y escribe su .txt (vacío si no hay cajas: también es un ejemplo válido)."""
    (dest / "images" / split).mkdir(parents=True, exist_ok=True)
    (dest / "labels" / split).mkdir(parents=True, exist_ok=True)
    shutil.copy2(img, dest / "images" / split / f"{nombre}{img.suffix.lower()}")
    (dest / "labels" / split / f"{nombre}.txt").write_text(
        "\n".join(lineas) + ("\n" if lineas else ""), encoding="utf-8"
    )


def salida_detector(
    historicos, partidos, val_partidos, val_historico, dest: Path, semilla=0
) -> dict:
    """Salida A: una sola clase (0 = player)."""
    cuenta = {"train": 0, "val": 0, "cajas": 0}
    rng = random.Random(semilla)
    for hist in historicos:
        imgs = sorted(
            p for p in (hist / "images").rglob("*") if p.suffix.lower() in EXTENSIONES
        )
        if not imgs:
            raise SystemExit(f"{hist}: no hay imágenes en images/")
        n_val = round(len(imgs) * val_historico)
        en_val = set(rng.sample(range(len(imgs)), n_val)) if n_val else set()
        for i, img in enumerate(imgs):
            rel = img.relative_to(hist / "images").with_suffix(".txt")
            txt = hist / "labels" / rel
            lineas = []
            if txt.exists():
                for linea in txt.read_text().split("\n"):
                    partes = linea.split()
                    if len(partes) == 5:
                        lineas.append(
                            "0 " + " ".join(partes[1:])
                        )  # cualquier clase → player
            split = "val" if i in en_val else "train"
            copiar_par(img, lineas, dest, split, f"hist_{hist.name}_{img.stem}")
            cuenta[split] += 1
            cuenta["cajas"] += len(lineas)
    for partido, (carpeta, anots) in partidos.items():
        split = "val" if partido in val_partidos else "train"
        for nombre, (ancho, alto, cajas) in anots.items():
            img = carpeta / "images" / nombre
            if not img.exists():
                raise SystemExit(f"Falta la imagen {img}")
            lineas = [a_yolo(c, ancho, alto, 0) for c in cajas]
            copiar_par(img, lineas, dest, split, Path(nombre).stem)
            cuenta[split] += 1
            cuenta["cajas"] += len(lineas)
    (dest / "data.yaml").write_text(
        f"path: {dest.resolve()}\ntrain: images/train\nval: images/val\nnc: 1\nnames: [player]\n",
        encoding="utf-8",
    )
    return cuenta


def salida_roles(partidos, dest: Path) -> dict:
    """Salida B: 4 clases + equipo del portero, una carpeta por partido."""
    cuenta = {}
    for partido, (carpeta, anots) in partidos.items():
        d = dest / partido
        (d / "images").mkdir(parents=True, exist_ok=True)
        (d / "labels").mkdir(parents=True, exist_ok=True)
        filas = []
        por_clase = dict.fromkeys(CLASES_ROLES, 0)
        for nombre, (ancho, alto, cajas) in anots.items():
            img = carpeta / "images" / nombre
            shutil.copy2(img, d / "images" / nombre)
            lineas = []
            for c in cajas:
                lineas.append(a_yolo(c, ancho, alto, CLASES_ROLES.index(c["label"])))
                por_clase[c["label"]] += 1
                filas.append(
                    [
                        partido,
                        nombre,
                        c["label"],
                        c["equipo"] or "",
                        f"{c['x1']:.1f}",
                        f"{c['y1']:.1f}",
                        f"{c['x2']:.1f}",
                        f"{c['y2']:.1f}",
                    ]
                )
            (d / "labels" / f"{Path(nombre).stem}.txt").write_text(
                "\n".join(lineas) + ("\n" if lineas else ""), encoding="utf-8"
            )
        with open(d / "roles.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(
                ["partido", "imagen", "clase", "equipo_portero", "x1", "y1", "x2", "y2"]
            )
            w.writerows(filas)
        cuenta[partido] = {"frames": len(anots), **por_clase}
    (dest / "data.yaml").write_text(
        "# Un partido por carpeta; equipo_A/equipo_B solo tienen sentido dentro de cada partido.\n"
        f"nc: {len(CLASES_ROLES)}\nnames: [{', '.join(CLASES_ROLES)}]\n"
        f"partidos: [{', '.join(partidos)}]\n",
        encoding="utf-8",
    )
    return cuenta


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--historico", type=Path, action="append", default=[])
    ap.add_argument("--lote500", type=Path, required=True)
    ap.add_argument("--salida", type=Path, required=True)
    ap.add_argument("--val-partidos", nargs="*", default=[])
    ap.add_argument(
        "--val-historico",
        type=float,
        default=0.0,
        help="fracción del histórico que va a val en la salida A (0 = todo a train)",
    )
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    for d in (a.salida / "detector_yolo_1300", a.salida / "clasificador_roles_500"):
        if d.exists() and any(d.iterdir()):
            raise SystemExit(f"{d} ya existe y no está vacía: no se sobrescribe")
    partidos = partidos_del_lote(a.lote500)
    desconocidos = set(a.val_partidos) - set(partidos)
    if desconocidos:
        raise SystemExit(f"--val-partidos desconocidos: {sorted(desconocidos)}")

    ca = salida_detector(
        a.historico,
        partidos,
        set(a.val_partidos),
        a.val_historico,
        a.salida / "detector_yolo_1300",
    )
    logger.info("Salida A detector_yolo_1300: %s", ca)
    cb = salida_roles(partidos, a.salida / "clasificador_roles_500")
    for partido, c in cb.items():
        logger.info("Salida B %s: %s", partido, c)


if __name__ == "__main__":
    main()
