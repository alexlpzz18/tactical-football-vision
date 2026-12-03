# Autopsia de la pizarra F11 (3-dic-2026)

Petición de Alex: con todo lo demás parado (demo, informes, PDF, modo reunión), entender por qué la
pizarra del alevín B (parte 1) tiene **44,9 identidades/min** y **más de 11 jugadores en un equipo
el 55,1 % (blancos) y el 51,9 % (verdes) del tiempo**, pese a detectar 20,22 jugadores reales por
frame. El objetivo es decidir dónde invertir el etiquetado. 0 GPU.

Rama `alevinb-preparacion`. Todo se mide con lo que la pizarra pinta DE VERDAD
(`linea_base_mision`: sus filtros, su interpolación entre filas y su **puente de huecos de hasta
3 s**), no con las filas del CSV. Scripts: `scripts/autopsia_exceso.py` (estructura y causas contra
el GT) y `scripts/autopsia_hoja_exceso.py` (hojas para revisar a ojo). Salidas en
`outputs/autopsia_f11/`.

## 1. La tabla: benjamín frente a F11

Configs de la rama, los mismos que producción. Alevín B con SigLIP; alevín A con HS (su selector no
corre SigLIP en `configs/processor.yaml`).

| | Benjamín 20 min (min 5-20) | Benjamín, 60 s del GT | **Alevín B p1 (25 min)** | Alevín A, 60 s del GT |
|---|---|---|---|---|
| personas en el campo | 15 | 15 | 23 | 23 |
| identidades/min | 13,9 | 25,0 | **44,9** | 70,1 |
| identidades por persona y minuto | **0,93** | 1,67 | **1,95** | 3,05 |
| % del tiempo con más de N (A · B) | 4,1 · 14,0 | 6,5 · 22,7 | **55,1 · 51,9** | 43,6 · 24,0 |
| ídem, contando solo fichas con detección | 0,9 · 8,3 (parte entera) | 0 · 7,5 | **22,8 · 27,3** | 16,0 · 6,5 |
| fichas de la pizarra SIN detección | 4,3 % | 5,2 % | **12,6 %** | 11,9 % |
| equipo equivocado | 1,2 % (GT, 1-a-1, 2 m) | 1,2 % | ~10 % (mini-GT de 79: 89,9 % bien) | 17,4 % (GT) |
| presencia (casadas, 2 m) | 88,8 % | 88,8 % | sin GT | 73,1 % · faltan en el tercio lejano 35 % (radio por profundidad) |
| cambios A↔B/min (por persona) | 34,1 (2,3) | 45,0 (3,0) | 87,4 (3,8) | 113,2 (4,9) |
| saltos de > 3 m en 0,2 s, por min | 0 | 0 | 52,0 | 27,1 |
| velocidad p99 de las fichas | 5,3 m/s | 6,0 | 15,1 | 11,6 |
| apariciones/desapariciones por min | 22,7 | 21,0 | 70,4 | 98,2 |
| IDF1 · fichas por persona (GT) | 0,628 · 3,07 | 0,628 · 3,07 | — | 0,493 · 5,73 |
| intercambios entre rivales en cruce | 20 | 20 | — | 67 |

Dos lecturas antes de fijar objetivos (aritmética del dominio):

- **Las identidades/min hay que dividirlas por personas y comparar a igual duración.** Un tramo de
  60 s infla la cifra (el benjamín da 25,0 en 60 s y 13,9 en 15 min). Por persona y a igual
  duración, el alevín B (1,95) está a **2,1 veces** el benjamín (0,93), no a 3,2.
- **El benjamín tampoco está limpio en «más de 7» en el equipo B** (14-23 %: es el árbitro, que se
  cuenta en el B). Lo que lo separa del F11 es lo grande que es el exceso y de qué está hecho, no
  que no exista.

Objetivos propuestos para F11, a la escala del benjamín: más de 11 ≤ 15 % por equipo · identidades
≤ 1,2 por persona y minuto (≤ 28/min con 23 personas) · equipo equivocado ≤ 3 % · fichas sin
detección ≤ 5 % · saltos ≤ 5/min · faltan en el tercio lejano ≤ 20 % (radio por profundidad).

## 2. De qué está hecho el exceso (estructura, todo el tramo, sin GT)

En los instantes con más de N, cada ficha es `real` (su fila más cercana es una detección),
`interp` (fila interpolada del CSV) o `puente` (la pizarra la pinta a través de un hueco del CSV de
más de 0,25 s).

| | % con más de N, todas | sin puentes | solo reales | exceso medio |
|---|---|---|---|---|
| alevín B, A · B | 55,1 · 51,9 | 41,3 · 42,4 | **22,8 · 27,3** | 2,15 · 2,22 |
| alevín A, A · B | 43,6 · 24,0 | 29,7 · 13,5 | 16,0 · 6,5 | 1,56 · 1,59 |
| benjamín 20 min, A · B | 3,5 · 16,0 | 1,5 · 12,1 | 0,9 · 8,3 | 1,05 · 1,26 |

En el alevín B, en los instantes con exceso hay de media 11,2-11,5 fichas reales + 1,0-1,1
interpoladas + 0,7-0,8 de puente: **unas 1,9 de las 2,2 fichas de exceso no tienen detección
detrás**. Y las fichas reales de más también existen (fila 3 de la sección 4).

## 3. Los fantasmas ya están en el pipeline, y la pizarra los vuelve a pintar

`quitar_fantasmas.activo: true` está en `configs/tracking.yaml` desde el 27-nov: **ya están en el
CSV oficial** (8.431 filas quitadas en el alevín B p1). Apagado frente a encendido:

| | más de 11 (A · B) | sin puentes (A) | identidades/min |
|---|---|---|---|
| fantasmas dentro | 55,9 · 51,9 | 47,3 | 44,9 |
| fantasmas quitados (producción) | 55,1 · 51,9 | 41,3 | 44,9 |

Quitar la fila fantasma deja un HUECO en esa identidad, y la pizarra puentea huecos de hasta 3 s
interpolando: las fichas de puente suben de 0,53 a 0,84 por instante con exceso. **El arreglo del
CSV se deshace en el dibujo**: es la sexta herramienta que resume y miente. Las identidades/min no
se mueven porque quitar filas no quita identidades. Promoverlo «más» no da nada; lo que falta es
que la pizarra no puentee un hueco creado por un fantasma (o, en general, cómo pinta las fichas
sin detección, sección 6).

## 4. Causas de cada ficha de más

### Alevín A, contra el GT (100 frames, árbitro anotado)

Casado 1-a-1 con todas las personas del GT. Radio por profundidad
(`oraculo_f11_radio_profundidad.py`, K = 3,5 px de pie: 2,9-4,3 m en el fondo). 67 (frame,
equipo) con exceso y 301 fichas que no están bien.

| causa de la ficha que sobra | radio por profundidad | radio fijo 2 m | radio fijo 4 m |
|---|---|---|---|
| a) jugador del rival (equipo equivocado) | **43 %** | 31 % | 55 % |
| b) duplicado (la persona ya tiene ficha) | **19 %** | 14 % | 30 % |
| fila mal puesta (alguien a 3,5-7 m) | 34 % | 49 % | 5 % |
| c) nadie a la vista (falso positivo o ficha muerta) | 3 % | 6 % | 8 % |
| d) árbitro | 1 % | 1 % | 2 % |

El reparto depende del radio (un criterio de emparejado es un parámetro), pero el orden no: **equipo
equivocado y duplicado mandan**. Las «mal puestas» a 2 m pasan a ser casi todas de rival o
duplicado al abrir el radio.

### Alevín B, a ojo (16 frames, 211 fichas)

`autopsia_hoja_exceso.py`: un frame por cada octavo del tramo y equipo, al azar entre los que tienen
exceso en ese equipo. Cada ficha con detección lleva **la caja de su fila**; cada ficha sin
detección, una cruz donde cae su posición. Marcas en `outputs/autopsia_f11/hojas_alevinb/marcas_claude.json`.
**Control**: se ampliaron los 16 recortes marcados «rival» (`control_rival.jpg`) y 4 se corrigieron
a «bien» (cajas fundidas de dos personas y uno dentro del reflejo del sol).

| causa (54 fichas sobrantes) | % | con caja | sin detección |
|---|---|---|---|
| a) jugador del rival | **33 %** | 12 (9 de campo + 3 veces el PORTERO de los blancos, de verde) | 6 |
| ficha sin detección sobre césped vacío | **30 %** | 0 | 16 |
| d) árbitro (amarillo flúor) | **19 %** | 9 | 1 |
| c) falso positivo del detector (pilar, reflejo, poste, detrás de la red) | 9 % | 4 | 1 |
| b) duplicado | 7 % | 0 | 4 |
| staff | 2 % | 0 | 1 |

- Fichas bien por equipo en esos frames: mediana **10 de 11**. Incluso cuando sobran, falta uno:
  dos flujos brutos que se compensan.
- Quitando solo esa causa, el frame queda en ≤ 11 en: sin detección 8/16 · rival 7/16 · árbitro
  4/16 · duplicado 1/16 · falso positivo 1/16.
- **De las 30 fichas sin detección de la muestra, 1 es un jugador bien puesto.**
- **El equipo equivocado está en el RECORTE, no en la asociación**: en 8 de los 9 jugadores de campo
  del rival, la etiqueta SigLIP de su propia detección también es la equivocada (en las fichas
  bien, SigLIP coincide en 149/156). Son jugadores oscuros en el fondo, contra las vallas azules y
  a contraluz. Los otros 3 son el portero de los blancos (verde, como el rival), al que la regla
  de portero no coronó.
- Cajas fundidas de dos jugadores: ~9 de las 157 fichas bien (6 %).

## 5. Las fichas sin detección, en todos los frames con GT

| aciertan (casadas con un jugador de su equipo) | real | interp | puente |
|---|---|---|---|
| alevín A (radio por profundidad) | 69 % (1.902) | 38 % (152) | 32 % (115) |
| benjamín (2 m) | 90 % (775) | 41 % (17) | 31 % (16) |

En los dos formatos una ficha sin detección acierta un tercio de las veces. El F11 no las tiene
peores: **tiene el triple** (12 % de la pizarra contra 4-5 %). En el alevín A son el 6,8 % de las
fichas bien puestas: es lo que se perdería si no se pintaran.

## 6. Detección en F11: qué sabemos y qué falta

Del embudo del tercio lejano del alevín A (`docs/segunda_opinion_27nov.md`), de las personas que
faltan: **detector 50 %** (la fusión se traga a uno de dos jugadores de pie: 13 %; solo salen con
conf 0,1-0,3: 21 %; < 0,1 o nunca: 15 %), tracking 10 %, localización de píxel 31 %. Bajar el
umbral mete más basura que personas, y la opción 1 en el alevín B inventa gente detrás de la red,
cajas en el reflejo y figuras en las vallas (`docs/plan_opcion1_dos_etapas.md`).

**Directamente, el detector explica poco del exceso** (9 % en el alevín B, ≤ 3 % en el alevín A).
Lo que el detector sí decide es lo que FALTA (la mediana de 10 de 11) y parte de la fragmentación
(pistas que se cortan en el fondo).

Pipeline de entrenamiento en el repo: `scripts/ensamblar_dataset_v4.py` (ensambla lotes y AUDITA
diferencias entre etiquetadores), `scripts/auditar_composicion_dataset.py` (partidos del dataset),
`configs/entrenamiento_v4.yaml` y `docs/entrenar_v4.md` (dos celdas de Colab; yolov8s 1280 en el
v4pre con 478 imágenes, mAP50 0,90), `scripts/colab_comprobaciones_reentreno.py` y el patrón del
reentreno del balón (`docs/plan_reentreno_balon.md`: test por MINUTOS enteros, criterio escrito
antes). El dataset vive en Drive.

## 7. Dónde invertir el etiquetado (propuesta)

1. **Antes de etiquetar nada: cómo pinta la pizarra lo que no se ve** (0 GPU, 0 etiquetas). Las
   fichas sin detección son el 30-37 % de lo que sobra en el alevín B y aciertan un tercio. Techo
   medido: sin puentes, 55 → 41 %; solo con fichas reales, 55 → 23-27 %, a costa del ~7 % de las
   fichas bien. Como mínimo, no puentear un hueco creado por un fantasma. Necesita su plan con
   criterio (la pizarra es lo que se juzga).
2. **Etiquetado 1, el que más rinde por hora: recortes de EQUIPO + ÁRBITRO en F11**, con
   `hoja_equipos_clic.py` (una tecla por recorte, caja de la fila, indexado por frame y caja: no
   caduca). Ataca a) + d) = **52 % del exceso del alevín B y 44 % del alevín A**. Propuesta: ~1.500
   recortes por parte en 3 partes F11 (alevín A, alevín B p1 y p2), estratificados hacia el fondo, el
   contraluz y las porterías, con las teclas blanco / oscuro / portero / árbitro / otro. A ~2 s por
   recorte, unas 2,5 h. Da dos cosas: el GT de equipo de F11 que hoy no existe (el mini-GT es de 79
   jugadores) y datos para entrenar una cabeza «mismo equipo / distinto equipo» sobre los embeddings
   SigLIP que siga sin saber los nombres de equipo (se agrupa por partido: 100 % automático),
   evaluada dejando un partido fuera. Las etiquetas de árbitro sirven para una regla o clase de
   árbitro en F11, donde hoy no corre ninguna (BACKLOG 34).
3. **Etiquetado 2, el detector** (después, y con criterio de producto, no de mAP: el v4 subió el mAP
   y no movió la aguja). Dataset mínimo: **~300 imágenes F11** sobre `best_v4pre.pt`:
   - ~150 del tercio lejano (alevín A, alevín B, cadete), con los minutos de sol y reflejo, cada
     persona en su caja aunque mida 15 px y **nunca una caja para dos** (la fusión es el 13 %);
   - ~80 de negativos duros: gente detrás de la red de la portería lejana, reflejo del sol, postes,
     el pilar y la barandilla cercana. Mejor con una clase «fuera» que sin etiquetar, para no
     enseñarle a ignorar a un jugador pegado a la valla;
   - ~70 con árbitro y porteros (clase árbitro);
   - test aparte por minutos enteros y por partido (nunca el minuto del GT del alevín A), más ~40
     frames del fondo del alevín B como test de detección, que hoy no existe.

   Con preanotación del v4pre, ~3-5 min por imagen F11 (25-35 cajas): **15-25 h**. Se puede
   abaratar etiquetando solo los cortes de SAHI del fondo (4 × 2, los que ve el detector). Coste en
   Colab, estimado: el ajuste fino (yolov8s 1280, ~800 imágenes, 60-100 épocas) ~2-3 CU en T4; la
   evaluación cuesta más que el entrenamiento: alevín B entero 8,6 CU (medido el 30-nov en T4),
   alevín A 60 s ~1 CU, benjamín 20 min ~3 CU (0,25 CU por cada 1.000 frames). **~15 CU por ciclo.**
   Criterio: faltan en el tercio lejano 35 % → ≤ 25 % y falsos positivos en el fondo ≤ 0,35 por
   frame, sin degradar el benjamín.

## Avisos

- El juicio a ojo es de un solo revisor (Claude) sobre 16 frames, y la ampliación cambió 4 de 16
  marcas «rival». El portero rival se distingue por la portería, no por el color. Los números del
  alevín B son orden de magnitud (± 10 puntos); los del alevín A son medida.
- El GT del alevín A son 60 s, y en ese partido corre HS, no SigLIP.
- En el benjamín el GT no anota al árbitro: allí sale como «nadie» o «mal puesta».
