"""Tests del script de fusión del dataset de jugadores (histórico + lote_500_yt)."""

import importlib.util
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "fusionar_dataset_jugadores", RAIZ / "scripts" / "fusionar_dataset_jugadores.py"
)
fus = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fus)

XML = """<?xml version="1.0" encoding="utf-8"?>
<annotations><version>1.1</version>
  <image id="0" name="yt_x_f0000001.png" width="100" height="50">
    <box label="equipo_A" xtl="10" ytl="10" xbr="20" ybr="30"></box>
    <box label="portero" xtl="50" ytl="5" xbr="60" ybr="45">
      <attribute name="equipo">equipo_B</attribute></box>
    <box label="arbitro" xtl="70" ytl="10" xbr="80" ybr="40"></box>
  </image>
  <image id="1" name="yt_x_f0000002.png" width="100" height="50"></image>
</annotations>"""


def _lote(tmp: Path) -> Path:
    d = tmp / "lote" / "yt_x" / "images"
    d.mkdir(parents=True)
    for n in ("yt_x_f0000001.png", "yt_x_f0000002.png"):
        (d / n).write_bytes(b"png")
    (tmp / "lote" / "yt_x" / "annotations.xml").write_text(XML)
    return tmp / "lote"


def _historico(tmp: Path) -> Path:
    h = tmp / "hist"
    (h / "images").mkdir(parents=True)
    (h / "labels").mkdir()
    (h / "images" / "a.jpg").write_bytes(b"jpg")
    (h / "labels" / "a.txt").write_text("3 0.5 0.5 0.1 0.2\n")
    return h


def test_salida_a_colapsa_todo_a_player(tmp_path):
    fus.main(
        [
            "--historico",
            str(_historico(tmp_path)),
            "--lote500",
            str(_lote(tmp_path)),
            "--salida",
            str(tmp_path / "out"),
        ]
    )
    lab = tmp_path / "out" / "detector_yolo_1300" / "labels" / "train"
    clases = {
        linea.split()[0]
        for f in lab.glob("*.txt")
        for linea in f.read_text().split("\n")
        if linea
    }
    assert clases == {"0"}
    assert len(list(lab.glob("*.txt"))) == 3  # 1 histórica + 2 nuevas (una sin cajas)
    assert (
        "nc: 1" in (tmp_path / "out" / "detector_yolo_1300" / "data.yaml").read_text()
    )


def test_salida_b_conserva_clases_y_equipo_del_portero(tmp_path):
    fus.main(["--lote500", str(_lote(tmp_path)), "--salida", str(tmp_path / "out")])
    d = tmp_path / "out" / "clasificador_roles_500" / "yt_x"
    lineas = (d / "labels" / "yt_x_f0000001.txt").read_text().split()
    assert [lineas[i] for i in (0, 5, 10)] == ["0", "2", "3"]
    roles = (d / "roles.csv").read_text()
    assert "portero,equipo_B" in roles


def test_portero_sin_equipo_falla(tmp_path):
    lote = _lote(tmp_path)
    xml = lote / "yt_x" / "annotations.xml"
    xml.write_text(XML.replace('<attribute name="equipo">equipo_B</attribute>', ""))
    with pytest.raises(ValueError):
        fus.main(["--lote500", str(lote), "--salida", str(tmp_path / "out")])


def test_val_partidos_va_a_val(tmp_path):
    fus.main(
        [
            "--lote500",
            str(_lote(tmp_path)),
            "--salida",
            str(tmp_path / "out"),
            "--val-partidos",
            "yt_x",
        ]
    )
    assert (
        len(
            list(
                (tmp_path / "out" / "detector_yolo_1300" / "labels" / "val").glob(
                    "*.txt"
                )
            )
        )
        == 2
    )


def test_no_sobrescribe(tmp_path):
    lote = _lote(tmp_path)
    fus.main(["--lote500", str(lote), "--salida", str(tmp_path / "out")])
    with pytest.raises(SystemExit):
        fus.main(["--lote500", str(lote), "--salida", str(tmp_path / "out")])
