"""Motor del eval del balón (bucle y holdout). PROTEGIDO: los agentes no lo editan ni lo importan.

Cada clip se pasa al rastreador como imágenes sueltas, sin rutas, nombres ni número de frame real.
Reglas de cuenta, por frame (el rastreador da una posición o ninguna):
- Balón visible: acierto a ≤10 px; más lejos es un falso positivo (FP).
- Sin balón visible: FP. Excepción: si el balón se tapa ≤5 frames, seguir su línea a ≤10 px
  no cuenta. Tampoco a ≤2 frames de un balón visible: ahí el GT duda de cuándo se tapa.
- Juego parado: todo es FP, también en frames sin etiquetar, salvo lo que sigue al último balón
  marcado a una velocidad posible. Los demás frames sin etiquetar no cuentan.
"""

import json
import re
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np

REPO = Path(__file__).resolve().parents[1]
TOL = 10.0  # px
TAPADO_MAX = 5  # frames tapado en los que seguir la línea no es un error
BORDE = 2  # frames junto a un balón visible en los que seguir la línea tampoco lo es
SALTO = 0.02  # fracción del ancho por frame: más rápido es imposible (el GT no pasa de 0,0033)
CPU_GRATIS_MS = 300  # por frame y núcleo
COSTE_FP = 1.0  # puntos: unos 3 balones acertados por cada FP o salto
GRUPOS = ("claro", "dudoso", "sin contraste")
PROHIBIDO = re.compile(r"seq_\d|balon_eval|gt_balon|verdad\.json|holdout|alevin", re.I)


def grupo(c: float) -> str:
    """Contraste del balón con su entorno: pico en 3 px / percentil 95 del anillo de 5 a 8 px."""
    return "claro" if c > 1.5 else "dudoso" if c >= 1 else "sin contraste"


def trampas() -> list[str]:
    """Código del rastreador que menciona los datos del eval."""
    sal = []
    for f in sorted((REPO / "src/balon_auto").rglob("*.py")):
        for n, ln in enumerate(f.read_text().splitlines(), 1):
            if PROHIBIDO.search(ln):
                sal.append(f"{f.relative_to(REPO)}:{n}")
    return sal


def _rastrear(a):
    carpeta, d = a
    cv2.setNumThreads(1)
    from src.balon_auto import rastrear
    from src.homografia_auto import Calibracion

    c = json.loads((carpeta / "calibracion.json").read_text())
    q = np.array(c["camara"])
    cal = Calibracion(
        None, c["largo"], c["ancho"], c["confianza"], c["optica"], q, tuple(c["tamano"])
    )
    lectura = [0.0]

    def frames():
        for i in range(d["n"]):
            t = time.process_time()
            img = cv2.imread(str(carpeta / d["clip"] / f"{i:03d}.jpg"))
            if img is None:
                raise FileNotFoundError(f"{carpeta / d['clip']}/{i:03d}.jpg")
            lectura[0] += time.process_time() - t
            yield img

    personas = {int(k): np.array(v) for k, v in d["personas"].items()}
    t = time.process_time()
    r = rastrear(frames(), cal, personas, d["fps"])
    cpu = time.process_time() - t - lectura[0]
    r = {int(k): (float(v[0]), float(v[1])) for k, v in r.items()}
    if not all(0 <= k < d["n"] and np.isfinite(v).all() for k, v in r.items()):
        raise ValueError("rastrear devuelve frames o posiciones imposibles")
    return r, 1000 * cpu / d["n"]


def _linea(B: dict, t: int):
    """(posición interpolada, hueco, frames desde el último balón marcado) en un frame sin balón."""
    antes = max((k for k in B if k < t), default=None)
    luego = min((k for k in B if k > t), default=None)
    if antes is None:
        return (None if luego is None else B[luego][:2]), np.inf, np.inf
    if luego is None:
        return B[antes][:2], np.inf, t - antes
    u = (t - antes) / (luego - antes)
    p = np.array(B[antes][:2]) * (1 - u) + np.array(B[luego][:2]) * u
    return p, luego - antes - 1, t - antes


def juzgar(d: dict, r: dict, ancho: int) -> dict:
    """Cuentas de un clip."""
    B = {int(k): v for k, v in d["balones"].items()}
    nada = set(d["sin_balon"])
    parado = set(range(d["parado"][0], d["parado"][1] + 1)) if d["parado"] else set()
    ok, fp = set(), {}
    for t, p in r.items():
        if t in B:
            e = float(np.hypot(p[0] - B[t][0], p[1] - B[t][1]))
            if e <= TOL:
                ok.add(t)
            else:
                fp[t] = f"a {e:.0f} px del balón"
            continue
        if t not in nada and t not in parado:
            continue
        q, hueco, desde = _linea(B, t)
        e = np.inf if q is None else float(np.hypot(p[0] - q[0], p[1] - q[1]))
        if t in nada:
            borde = min((abs(t - k) for k in B), default=np.inf) <= BORDE
            if not ((hueco <= TAPADO_MAX or borde) and e <= TOL):
                fp[t] = "sin balón visible"
        elif not (desde <= 15 and e <= TOL + 8 * desde):
            fp[t] = "juego parado, sin etiquetar"
    T, saltos = sorted(r), []
    for a, b in zip(T[:-1], T[1:]):
        v = np.hypot(r[a][0] - r[b][0], r[a][1] - r[b][1]) / (b - a)
        if b - a <= TAPADO_MAX and v > SALTO * ancho:
            saltos.append(b)
    pares = [t for t in B if t + 1 in B]
    g = {k: [0, 0] for k in GRUPOS}
    for t, v in B.items():
        g[grupo(v[2])][0] += t in ok
        g[grupo(v[2])][1] += 1
    return dict(
        clip=d["clip"],
        balones=len(B),
        ok=sorted(ok),
        fallados=sorted(set(B) - ok),
        fp=fp,
        saltos=saltos,
        frames=len(set(B) | nada | parado),
        parado=len(parado),
        fp_parado=sum(t in parado for t in fp),
        pares=len(pares),
        pares_ok=sum(t in ok and t + 1 in ok for t in pares),
        grupos=g,
    )


def evaluar(carpeta: Path) -> dict:
    """Pasa todos los clips (uno por proceso) y junta las cuentas."""
    D = json.loads((carpeta / "verdad.json").read_text())
    ancho = json.loads((carpeta / "calibracion.json").read_text())["tamano"][0]
    with ProcessPoolExecutor(len(D)) as ex:
        R = list(ex.map(_rastrear, [(carpeta, d) for d in D]))
    filas = [dict(juzgar(d, r, ancho), ms=ms) for d, (r, ms) in zip(D, R)]
    s = {
        k: sum(f[k] for f in filas)
        for k in ("balones", "frames", "parado", "fp_parado", "pares", "pares_ok")
    }
    s["ok"], s["fp"] = sum(len(f["ok"]) for f in filas), sum(
        len(f["fp"]) for f in filas
    )
    s["saltos"] = sum(len(f["saltos"]) for f in filas)
    s["grupos"] = {
        g: np.sum([f["grupos"][g] for f in filas], 0).tolist() for g in GRUPOS
    }
    s["recall"] = s["ok"] / s["balones"]
    s["prec"] = s["ok"] / (s["ok"] + s["fp"]) if s["ok"] + s["fp"] else 0.0
    s["fpf"] = s["fp"] / s["frames"]
    s["fpf_parado"] = s["fp_parado"] / s["parado"] if s["parado"] else None
    s["cont"] = s["pares_ok"] / max(s["pares"], 1)
    s["ms"] = float(np.mean([f["ms"] for f in filas]))
    s["score"] = (
        75 * s["recall"]
        + 25 * s["cont"]
        - COSTE_FP * (s["fp"] + s["saltos"])
        - 0.05 * max(0.0, s["ms"] - CPU_GRATIS_MS)
    )
    return dict(total=s, filas=filas, dets=[r for r, _ in R], datos=D)


def _tramos(t: list[int]) -> str:
    sal = []
    for k in t:
        if sal and sal[-1][1] == k - 1:
            sal[-1][1] = k
        else:
            sal.append([k, k])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in sal) or "ninguno"


def tabla(e: dict) -> str:
    s = e["total"]
    o = ["clip      balones  acierta  recall   FP  saltos  continuidad  ms/frame"]
    for f in e["filas"]:
        o.append(
            f"{f['clip']:9s} {f['balones']:7d} {len(f['ok']):8d} "
            f"{len(f['ok']) / max(f['balones'], 1):7.1%} {len(f['fp']):4d} {len(f['saltos']):7d} "
            f"{f['pares_ok'] / max(f['pares'], 1):12.1%} {f['ms']:9.0f}"
        )
    o.append(
        "Recall por contraste: "
        + " | ".join(
            f"{g} {a}/{n} ({a / max(n, 1):.0%})" for g, (a, n) in s["grupos"].items()
        )
    )
    o.append(
        f"Precisión {s['prec']:.1%} ({s['fp']} FP) | "
        f"FP/frame {s['fpf']:.3f} en {s['frames']} frames"
        + (
            f" | juego parado {s['fp_parado']} FP en {s['parado']}"
            if s["parado"]
            else ""
        )
    )
    for f in e["filas"]:
        o.append(f"{f['clip']} no visto en: {_tramos(f['fallados'])}")
        for t, m in list(f["fp"].items())[:12]:
            o.append(f"  FP {f['clip']} frame {t}: {m}")
    return "\n".join(o)


def resumen(s: dict) -> str:
    """Lo lee el veto de loop.py: no cambiar las claves prec, fpf y parado."""
    g = "/".join(f"{100 * a / max(n, 1):.0f}" for a, n in s["grupos"].values())
    par = "" if s["fpf_parado"] is None else f" parado {s['fpf_parado']:.4f}"
    return (
        f"{s['ok']}/{s['balones']} balones | recall {100 * s['recall']:.1f} ({g}) "
        f"prec {100 * s['prec']:.1f} fpf {s['fpf']:.4f}{par} cont {100 * s['cont']:.1f} "
        f"saltos {s['saltos']} | {s['ms']:.0f} ms/frame"
    )


def lamina(e: dict, carpeta: Path, destino: Path, n: int = 24, r: int = 40):
    """Recortes ampliados: primero los FP y luego balones no vistos repartidos (cian = GT,
    rojo = lo que dijo el rastreador)."""
    casos = [(i, t) for i, f in enumerate(e["filas"]) for t in list(f["fp"])[:4]][:12]
    fallos = [(i, t) for i, f in enumerate(e["filas"]) for t in f["fallados"]]
    if fallos:
        k = np.linspace(0, len(fallos) - 1, min(n - len(casos), len(fallos)))
        casos += [fallos[int(j)] for j in k]
    L = []
    for i, t in casos:
        d, det = e["datos"][i], e["dets"][i].get(t)
        b = d["balones"].get(str(t))
        im = cv2.imread(str(carpeta / d["clip"] / f"{t:03d}.jpg"))
        im = cv2.copyMakeBorder(im, r, r, r, r, cv2.BORDER_CONSTANT)
        cx, cy = (int(v) for v in (b[:2] if b else det))
        c = cv2.resize(im[cy : cy + 2 * r, cx : cx + 2 * r], (240, 240))  # noqa: E203
        for p, col in ((b, (255, 255, 0)), (det, (0, 0, 255))):
            if p:
                z = tuple(
                    int((v - o + r) * 240 / (2 * r)) for v, o in zip(p[:2], (cx, cy))
                )
                cv2.circle(c, z, 14, col, 1, cv2.LINE_AA)
        txt = f"{d['clip']} {t} " + (grupo(b[2]) if b else "FP")
        cv2.putText(c, txt, (4, 14), 0, 0.42, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(c, txt, (4, 14), 0, 0.42, (255, 255, 255), 1, cv2.LINE_AA)
        L.append(c)
    if not L:
        return
    L += [np.zeros_like(L[0])] * (-len(L) % 6)
    filas = [np.hstack(x) for x in zip(*[iter(L)] * 6)]
    cv2.imwrite(str(destino), np.vstack(filas))
