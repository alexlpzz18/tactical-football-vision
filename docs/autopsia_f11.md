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

---

# Bloque 1 y 2: diagnóstico fino y plan (3-dic-2026, tarde)

Petición de Alex tras la autopsia. 0 GPU, 0 horas suyas, nada de producción tocado: todo son
contrafactuales sobre los CSV de hoy y variantes del banco con interruptores que ya existen.
Scripts: `scripts/autopsia_saltos.py` y `scripts/contrafactuales_pizarra_f11.py`. Objetivo
añadido a los de F11: **saltos de > 3 m en 0,2 s ≤ 5/min** (benjamín 0).

## 1. De dónde salen los saltos

Cada salto de la pizarra se clasifica por lo que hay en las DETECCIONES de su identidad en ± 2,5 s,
y la misma clasificación se aplica a instantes AL AZAR como control.

| | alevín B: saltos · azar | alevín A: saltos · azar |
|---|---|---|
| junto a un hueco de la identidad tras el que reaparece imposiblemente lejos (> 8 m/s) | **39,5 % · 8,0 %** | **40,7 % · 3,7 %** |
| junto a un hueco con reaparición alcanzable | 36,5 % · 31,1 % | 51,9 % · 40,7 % |
| sin hueco cerca | 17,5 % · 55,1 % | 3,7 % · 40,7 % |
| la pizarra puenteando un hueco del CSV | **0 %** | **0 %** |
| en los tercios medio y lejano | 92 % | 100 % |

- **El puente de 3 s no produce saltos.** Produce exceso (sección 3), no teletransportes.
- **Los saltos nacen en los huecos de la identidad**, y sobre todo donde reaparece en otro sitio.
  El suavizado de ~2 s reparte esa reaparición entre las últimas filas reales: el salto aparece
  entre dos filas cuya detección está quieta (primer ejemplo: la identidad 1 a 12,5 s, fila
  +3,3 m con su detección +0,4 m). Una clasificación sin control (la velocidad de las
  detecciones en ± 2,5 s) decía «geometría» al 93 %: en el fondo casi toda identidad pasa de
  10 m/s por temblor en 5 s. Se descartó.
- En los dos saltos del alevín A que tienen GT a los dos lados, la ficha cambia de persona.

Variantes del banco sobre el pipeline de HOY (interruptores de noviembre, `docs/registro_mision.md`
entradas 2-7), configs de la rama:

| | alevín B: saltos · p99 · más de 11 · ids/min · eventos · mini-GT | alevín A: saltos · equipo equivocado · error pos. · IDF1 |
|---|---|---|
| hoy | 52,0 · 15,1 · 55,1/51,9 · 44,9 · 70,4 · 89,9 % | 27,1 · 17,39 % · 0,705 · 0,493 |
| **RTS a = 3** | **7,1 · 10,3 · 53,1/50,2 · 43,7 · 70,3 · 89,9 %** | **2,0 · 17,74 % · 0,697 · 0,489** |
| RTS + corte de teletransportes | 0,86 · 7,5 · 53,5/44,8 · **56,6 · 97,9** · 87,3 % | 1,0 · 17,80 % · 0,688 · 0,490 |
| RTS + corte + re-enlace | 1,38 · 7,6 · 61,7/50,6 · 43,5 · 72,6 · **62,0 %** | 2,0 · 17,80 % · 0,688 · 0,502 |

- RTS solo quita el 86 % (alevín B) y el 93 % (alevín A) de los saltos sin tocar el mini-GT ni las
  identidades. Coste: +0,35 puntos de equipo equivocado en el alevín A (~5 observaciones de 1.518).
- El corte deja los saltos en ~1/min pero fragmenta (+26 % identidades, +39 % eventos).
- El re-enlace de noviembre, sobre el pipeline de hoy, ROMPE el equipo del alevín B (mini-GT 62 %):
  une fichas de equipos distintos. No se usa tal cual.

## 2. El 34 % de «mal puestas» del alevín A

| origen de la fila mal puesta (204, todas las del GT) | % |
|---|---|
| su detección TAMBIÉN está lejos de la persona (> su radio) | **54 %** |
| su detección está bien y es la FILA (suavizada) la que se desplaza | 16 % |
| ficha sin detección (interpolada o puente) | 24 % |
| real sin detección en ese frame / detección de otra persona | 5 % |

El 54 % es **geometría**: todas las detecciones de una zona (y 22-45 m, x > 65 m; 580 casadas) se
desvían de su persona del GT en la MISMA dirección, mediana +0,8-0,9 m en y y +0,3-0,7 m en x,
contra ~0,1 m en el resto del campo. Las mal puestas son la cola de ese sesgo (mediana 2,8 m). Es
la lente o la homografía en el lado derecho de la imagen (o la proyección del GT, que se anota sobre
el fotograma sin corregir): un sesgo tiene dueño. No es asociación.

## 3. Fichas sin detección en la pizarra: barrido

Más de N por equipo (A · B) con lo que pinta la pizarra, y con GT las fichas bien / no bien:

| regla | alevín B | alevín A | alevín A GT: bien · no bien | benjamín 20 min | benjamín GT: bien · no bien |
|---|---|---|---|---|---|
| hoy (puente 3 s, interpoladas de huecos ≤ 6 s) | 55,1 · 51,9 | 43,6 · 24,0 | 1.406 · 763 | 3,5 · 16,0 | 712 · 96 |
| sin puentes | 41,3 · 42,4 | 29,7 · 13,5 | 1.387 · 667 | 1,5 · 12,1 | 709 · 83 |
| sin puentes, interpoladas ≤ 1,5 s | 36,3 · 38,0 | 20,7 · 10,9 | 1.371 · 631 | 1,5 · 12,1 | 709 · 83 |
| sin puentes, interpoladas ≤ 1 s | 32,1 · 35,2 | 19,4 · 10,2 | 1.362 · 611 | 1,5 · 11,9 | 709 · 83 |
| **sin puentes, interpoladas ≤ 0,5 s** | **26,4 · 30,3** | **18,2 · 7,8** | **1.354 · 578** | **1,1 · 10,4** | **708 · 82** |
| solo reales | 21,8 · 26,3 | 16,9 · 5,7 | 1.333 · 562 | 0,9 · 8,4 | 705 · 72 |

No hay meseta: la curva es monótona. El punto se elige con una regla de intercambio. En el alevín A,
cada paso quita, por cada ficha bien que se pierde, 2,3 malas (sin puentes → 1,5 s), 2,2 (→ 1 s),
**4,1 (→ 0,5 s)** y 0,8 (→ solo reales). **0,5 s es el codo**: el último paso que quita más de una
mala por cada buena. Allí se pierde el 3,7 % de las fichas bien del alevín A y el 0,6 % del
benjamín.

## 4. Portero con la camiseta del rival

Hoy el portero se corona por IDENTIDAD (`aplicar_regla_portero_ultimo_hombre`: un conjunto de
fragmentos que pisan el área y son último hombre ≥ 55 % de sus frames, con presencia conjunta
≥ 50 %). En el alevín B el portero de los blancos (de verde) vive dentro de identidades QUIMERA: la
885 dura 414 s, tiene 1.829 filas A y 1.600 B y es último hombre solo el 17 % de las veces. No se
corona y se queda con su color, el del rival. Resultado: `portero_A` existe en el 64 % de los
frames y `portero_B` en el 99,8 %. En 6.315 frames, el último hombre del área alta es un «verde de
campo».

Contrafactual por FOTOGRAMA (la fila real más profunda dentro del área y del campo pasa a portero de
quien defiende ese lado, si el frame no tiene ya portero): 7.519 filas. La hoja de 32 al azar
(`hoja_portero_por_frame.jpg`) da, en el lado de los blancos, 10 de 20 de verdad el portero; los
falsos son gente detrás de la red (x > 100: ya fuera de la pizarra) y una figura roja junto al poste.
En el lado de los verdes, 10 de 12 son su portero, pero **2 son atacantes blancos convertidos en
portero verde**. Pizarra: verdes 51,9 → 44,4 %, blancos 55,1 → 65,8 % (su portero vuelve a contar
para ellos y destapa el resto de su exceso), y **los cambios A↔B suben de 87 a 144/min**: reetiquetar
filas sueltas dentro de una quimera hace parpadear la ficha. En el alevín A y el benjamín cambia 1 y
0 filas (allí el portero ya se corona).

## 5. El árbitro en F11

- **Por qué no hay regla hoy**: las reglas por identidad (catálogo arbitral, `uno_solo`) necesitan
  que el árbitro se separe en el histograma HS, cuya máscara anti-césped borra su lima («TERCER
  GRUPO VACÍO» en el log del alevín B). La pista Viterbi del benjamín vive de la puntuación de
  chaleco por detección, y en F11 la banda está a `null` («la pista del árbitro es F7»).
- **BACKLOG 34 decía que hacía falta GPU: no es así.** `scripts/cache_chaleco.py` lee el vídeo con el
  ffmpeg CLI y corre en el Mac.
- **Viabilidad medida** en los recortes de las hojas: con la banda «lima» H 28-55, S ≥ 120, V ≥ 150
  sobre el torso, AUC 0,89 árbitro contra el resto. 7 de los 9 árbitros dan 0,09-0,22, y el máximo
  de las 202 detecciones que no son árbitro es 0,037. Los 2 que dan 0 están a contraluz o dentro
  del reflejo. Es la misma separación que en el benjamín (AUC 0,85-0,90), que funciona porque el
  Viterbi exige continuidad.
- ⚠️ La banda es por partido (como en el benjamín): no es 100 % automática hasta que la banda se
  estime sola (el tercer color saturado de la gente que se mueve dentro del campo).

## 6. SigLIP: qué hay en el recorte de los 9 fallos

- El recorte YA es de torso (15-60 % del alto × 20-80 % del ancho), y en esos 9 mide 3-7 × 7-12 px:
  no se puede apretar más.
- Píxeles del torso en la banda azul de las vallas: **70 %** en los 9 fallos, 0 % en los oscuros bien
  etiquetados (también en los del fondo, que tienen césped detrás) y 35-65 % en los blancos (su
  camiseta es blanca y azul).
- **Restar el fondo (cámara fija, mediana de 60 frames) no lo arregla**: quita el 67 % de los
  píxeles, y los que quedan siguen siendo un 77 % azulados (H ≈ 102, V ≈ 109). Con 4-7 px de ancho
  cada píxel mezcla camiseta y valla. Lo que sí los separa de los blancos delante de la misma valla
  es el BRILLO (V ≈ 109 contra 170).
- **Agregar por identidad** con lo que se ve de cerca (y < 40 m) arreglaría 4 de los 9: SigLIP acierta
  allí el 66-99 %. Los otros 5 son identidades cortas que nunca salen del fondo (3) o mezclan dos
  personas.
- ⇒ Una cabeza supervisada entrenada con estos dos partidos aprendería «azul con brillo medio =
  oscuros», que es justo la valla de Villaviciosa: el riesgo de sobreajuste que señala Alex es real.

## 7. Plan del bloque 1 (criterios escritos ANTES de tocar código)

**1a. La pizarra deja de inventar fichas sin detección.**
- Qué: en `replay_tactico`, no puentear huecos del CSV (`max_hueco_s` 3 → 0,25) y pintar las filas
  interpoladas solo si su hueco dura ≤ 0,5 s. Quien mide la pizarra (`linea_base_mision`) lee el
  mismo parámetro, para que la medida y el dibujo no se separen. El CSV y el informe no cambian.
  Alternativa de producto que decide Alex: pintarlas atenuadas en vez de no pintarlas.
- Criterio: alevín B «más de 11» ≤ 30 % en los dos equipos (medido 26,4 · 30,3); alevín A, GT bien
  ≥ 96 % de hoy y no bien ≥ 20 % menos (medido −3,7 % y −24 %); benjamín, GT bien ≥ 99 % y «más de
  7» que no suba.
- Control de herramienta: un test de que la pizarra y la medida usan el mismo umbral, y una hoja de
  20 instantes del alevín B antes/después con las fichas quitadas marcadas.

**1b. Los saltos: RTS a = 3 en el F11.**
- Qué: `suavizado.metodo: rts` con `aceleracion_ms2: 3.0` en el tracking de F11 (el benjamín tiene
  el suyo y no se toca).
- Criterio: alevín B saltos ≤ 10/min (medido 7,1) y mini-GT ≥ 89,9 %; alevín A saltos ≤ 5/min
  (medido 2,0) y equipo equivocado ≤ +0,5 puntos (medido +0,35); identidades/min que no suban.
- No llega al objetivo de ≤ 5/min en el alevín B: lo que queda son reenganches lejanos, que hoy solo
  quita el corte a costa de fragmentar. Un segundo frente (corte + un re-enlace que no cruce
  equipos) sería ruta nueva, con su propio criterio.
- ⚠️ No mejora todo a la vez (+0,35 puntos de equipo equivocado en el alevín A), así que la adopción es
  de Alex.

## 8. Plan del bloque 2 (estructural, sin etiquetar)

**2a. Portero por TRAMO, no por fila.** Partir la identidad en los tramos SOSTENIDOS (≥ 1 s) en
que es la fila más profunda dentro del área y del campo, y coronar ese tramo como portero de quien
defiende el lado. Las tres puertas que el contrafactual enseñó: dentro del campo, continuidad y que
el tramo no nazca en un ataque (el portero ya estaba ahí antes de que llegue el balón: está quieto
en el área ≥ 1 s antes de ser el último). Criterio: hoja de 40 tramos coronados al azar con ≥ 90 %
porteros de verdad; `portero_A` presente ≥ 90 % de los frames del alevín B; cambios A↔B/min que no
suban; mini-GT ≥ 89,9 %; alevín A y benjamín con GT sin empeorar.

**2b. Árbitro F11 con la pista Viterbi que ya existe.** Medir la banda lima y el modelo de emisión
con ~60 árbitros y ~200 no árbitros (las hojas de hoy más una hoja nueva; las marcas las puedo hacer
yo, como hoy, o Alex en 10 minutos); `cache_chaleco.py` del alevín B p1 en el Mac (CPU, ~20 min);
`arbitro.viterbi` encendido solo en el config del alevín B. Criterio: hoja de 40 instantes de la
pista con ≥ 90 % árbitro; filas de árbitro en A/B (proxy por la banda) ≥ 70 % menos; mini-GT ≥ 89,9
%; «más de 11» del equipo verde baja. Segundo paso, si paga: estimar la banda sola en cada partido.

## 9. El etiquetado de equipo (para cuando Alex dé el OK)

- **Volumen**: lo que propuse eran ~1.500 recortes POR PARTE (4.500 en total). Lo corrijo: para la
  VERDAD de equipo bastan **300 por parte, 900 en total** (~30-45 min con `hoja_equipos_clic.py`),
  estratificados por profundidad y tiempo. Con 300, un acierto del 90 % se mide con un IC del 95 %
  de unos ± 3,5 puntos; hoy el mini-GT de 79 da ± 7.
- **La cabeza supervisada, después y con validación dejando un partido fuera** (entrenar con el
  alevín B y medir en el alevín A, y al revés; y el benjamín sin empeorar), como pide Alex. Antes,
  dos arreglos sin etiquetas que el diagnóstico de la sección 6 apunta: agregar por identidad con
  lo que se ve de cerca (la H6 de `registro_mision.md`: 4 de 9) y un prototipo que dependa del
  fondo (el brillo separa a los oscuros delante de la valla de los blancos delante de la misma
  valla).

---

# Implementación (3-dic-2026, noche): 1a, 1b y 2a adoptados; SigLIP ponderado, negativo

Con el OK de Alex. Rama `alevinb-preparacion`, 0 GPU. Banco: `outputs/autopsia_f11/bloque1/`
(1a + 1b) y `outputs/autopsia_f11/final/` (1a + 1b + 2a).

## 1a. La pizarra no pinta fichas sin detección

- `src/report/replay_tactico.py`: `MAX_HUECO_S` 3 → **0,25 s** (la animación ya no cruza huecos) y
  `MAX_HUECO_INTERP_S` **0,5 s** (`filtrar_huecos_largos`: las interpoladas solo se pintan si su
  hueco, de detección a detección, dura ≤ 0,5 s). El balón conserva su hueco visual
  (`MAX_HUECO_BALON_S` 3 s, campo `h` por ficha en el JS).
- `scripts/linea_base_mision.py` importa las dos constantes: la medida ve lo que se dibuja (test
  `tests/test_pizarra_sin_deteccion.py`, que además compara muestra a muestra el HTML con la medida;
  mutación comprobada: con 6 s fallan 2 tests).
- `tests/test_replay_tactico.py`: la cola interpolada SIN detección de cierre de su CSV sintético
  ya no se pinta (el processor no extrapola: esa cola solo existe en el test).

Criterios (escritos antes, todos cumplidos): alevín B más de 11 **25,5 · 29,8 %** (≤ 30);
alevín A fichas bien **96,3 %** de las de hoy (≥ 96) y no bien −24,5 %; benjamín fichas bien
**99,4 %** (≥ 99) y más de 7 baja (6,5/22,7 → 0/11,3; 20 min: 4,1/14,0 → 1,5/9,7).

⚠️ **Coste que el criterio no miraba**: las apariciones/desapariciones por minuto suben de 70 a 257
(alevín B), de 98 a 283 (alevín A) y de 21 a 60 (benjamín). Cada hueco que la pizarra ya no rellena
es una ficha que se apaga y se enciende. Los apagones duran poco: mediana 1,0 s (alevín B), 1,2 s
(alevín A) y 1,3 s (benjamín); la mitad, ≤ 1 s. Es el precio de no pintar lo que no se ve (en esos
huecos la ficha acertaba un tercio de las veces).

## 1b. RTS a = 3 en el F11

`configs/tracking.yaml` (solo F11; el benjamín usa `tracking_benja.yaml`). Criterios cumplidos:
alevín B saltos **52 → 6,1/min** (≤ 10) y mini-GT 89,9 % (=); alevín A **27 → 1,0/min** (≤ 5) y
equipo equivocado 17,39 → 17,74 % (+0,35, tope +0,5); identidades/min sin subir (44,9 → 43,7; 70,1).

## 2a. Portero por tramo

`src/team_classification/portero_por_tramo.py`, bloque `portero_por_tramo` en
`configs/team_classification_alevinb.yaml` y `configs/team_classification.yaml` (F11), aplicado en
el processor antes de quitar fantasmas.

- **Lados por mitad, automáticos**: cada parte es una pasada y los lados se deducen en ella. Pero la
  señal de siempre (x media de los jugadores de campo, `deducir_lados`) NO decide en la 1.ª parte
  del alevín B (66,0 contra 64,3 m: el juego vive en la mitad derecha) y la regla de porteros caía
  al valor del config («A defiende x alto»), que acertaba por suerte. Nueva señal de respaldo,
  `porteros.lados_por_ultimo_defensa`: el SEGUNDO más profundo de cada lado (el primero suele ser el
  portero, cuya etiqueta no vale). Coherente en las cuatro pasadas con la posición de los porteros
  (alevín B p1 68/60 %, p2 68/83 %, alevín A 76/98 %, benjamín 78/85 %). Se usa en el módulo nuevo
  y en `pipeline_equipos` antes de caer al config.
- **Salvaguarda de balón parado (Alex)**: con 1 s, la hoja de 40 tramos dio ~18 porteros de verdad
  entre los 25 etiquetados como rival, 2-3 atacantes oscuros coronados y 15 de 15 defensas blancos
  entre los ya etiquetados como blancos (que no cambiaban de equipo, solo de papel). Ajustes: **solo
  se actúa sobre tramos etiquetados como del RIVAL** (el fallo que se arregla) y **2 s**. Hoja de 40
  tramos con eso (`hoja_portero_por_tramo_2s_rival.jpg`): **~38 de 40 son el portero** (verde claro o
  gris dentro de la portería); 1 figura oscura junto al poste y 1 caja diminuta.

| alevín B | sin 2a | con 2a (2 s, solo rival) |
|---|---|---|
| tramos coronados | — | 96 (4.387 filas) |
| más de 11 (blancos · verdes) | 25,5 · 29,8 | 32,7 · 24,0 |
| cambios A↔B/min | 58,6 | 58,3 |
| `portero_A` presente | 64,5 % de los frames | 84,7 % |
| mini-GT | 89,9 % | **88,6 %** (1 de 79) |
| hoja de 211 fichas a ojo: equipo mal | 12/168 (7,1 %) | 11/168 (6,5 %); 2 de 3 porteros rivales arreglados |

- Los verdes bajan 5,8 puntos y los blancos suben 7,2: su portero vuelve a contar para ellos y
  destapa el resto de su exceso (los oscuros contados como blancos, sección 6).
- ⚠️ **El mini-GT pierde 1 jugador** (fila 49, frame 15633: un verde plantado en el área contraria
  ≥ 2 s, coronado portero de los blancos). Cumple los dos criterios de Alex (≥ 90 % en la hoja y sin
  subir cambios de color), pero no el «mini-GT ≥ 89,9 %» del plan, por un jugador (dentro del ± 7 de
  ese instrumento). Queda encendido; la decisión es de Alex.
- ⚠️ **Herramienta**: `medir_gt_equipos_alevinb.py` busca la fila por (frame, id del tracker), y el
  2a mueve filas a un id NUEVO. Aquí se comprobó a mano por posición (la fila 49 era un cambio real,
  no una fila perdida), pero el instrumento cuenta como «sin fila» cualquier fila partida.
- En el alevín A y el benjamín: 0 tramos (allí el portero ya se corona). `test_processor_v2`: el
  CSV del tramo v3 de Villaviciosa lleva 1 identidad más (89 → 90), justo el caso que el log ya
  avisaba («SIN PORTERO en el lado de B… la mejor candidata es la identidad 70»).

## SigLIP ponderado por cercanía (intento 1): NEGATIVO

`etiquetar_por_observacion`: cada voto pesa alto**`externas_peso_altura` y, opcionalmente, cuentan
los votos de la misma identidad a ± `externas_contexto_s` con peso `externas_lambda_contexto`. El
processor pasa el alto de cada caja. Interruptores apagados por defecto.

| alevín B | mini-GT | hoja a ojo: equipo mal (fondo) | cambios A↔B/min |
|---|---|---|---|
| bloque 1 | 89,9 % | 12/168 (9/38) | 58,6 |
| peso alto² | 88,6 % | 12/168 (9/38) | 63,1 |
| alto² + contexto ± 5 s (λ 0,5) | 88,6 % | 15/168 (8/38) | 34,6 |
| alto² + contexto ± 10 s (λ 1) | 82,3 % | 19/168 (9/38) | 21,0 |

El contexto calma el baile de colores (−41 % / −64 %), pero arrastra la etiqueta equivocada a través
de las quimeras y el error de equipo SUBE; el peso por altura solo no cambia nada. No se adopta. Un
segundo intento tendría que agregar solo dentro de tramos de una sola persona. El alevín A no tiene
embeddings SigLIP (el trabajo `siglip_equipos` nunca corrió su parte `sig_villa`): medirlo ahí
pide ~1 CU de GPU.

## Hojas para Alex

- **Árbitro**: `outputs/hoja_arbitro_alevinb/index.html`, 95 recortes barajados (50 probables por
  la banda lima, 30 de frontera, 15 de control; el grupo no se ve). Tecla 4 = árbitro. Revisados 12:
  los probables son el árbitro, y los de frontera también (la banda los puntúa bajo: es lo que la hoja
  tiene que enseñar). Script: `scripts/hoja_arbitro_candidatos.py`.
- **GT de equipo, alevín B p1**: `outputs/hoja_equipos_alevinb/index.html` (300; ya existía).
- **GT de equipo, alevín A**: `outputs/hoja_equipos_alevina/index.html`, **267** (en 60 s no hay frames
  para 300 estratificados), con la corrección de lente de la pata (`hoja_equipos_clic.py --k1 --k2`,
  nuevo: las cajas del caché están en el fotograma corregido). Equipos: blanco y amarillo.

---

# Árbitro, brillo relativo y cajas dobles (3-dic-2026, tarde)

⚠️ **Corrección de Alex**: el rival del alevín B viste de **NEGRO**, no de verde oscuro. En lo
anterior de este documento, «verdes» = los negros. Corregido en nombres, notas y configs
(`demo_alevinb.py`, `informe_alevinb.py`, hojas, `nombres_equipos.py`, docstrings, tests). La
referencia de color interna de los negros sigue siendo #1f6b3a: es el tono VERDOSO que toma su
prototipo en la feature (el césped se cuela en un recorte oscuro), no su camiseta. Ojo: el portero
de los blancos SÍ viste de verde; el color lo junta con los negros.

## Nueva verdad de equipo: la hoja de 300 de Alex (alevín B p1)

137 blancos, 113 negros, 15 porteros, 13 árbitros, 17 «no juega», 5 dudosos
(`outputs/hoja_equipos_alevinb/marcas_hoja_equipos_alevinb.csv`). La del alevín A no se marca (Alex,
sin tiempo): lo medido aquí es de UN partido.

**Acierto de equipo de la pizarra sobre los 250 jugadores de campo: 86,4 %** (cerca 98,9 · media
92,0 · **lejos 69,3 %**); los 13 árbitros contados en un equipo. Ni el bloque 1 ni el 2a lo mueven
(no tocan la etiqueta de los jugadores de campo). Las filas que el 2a parte se buscan por posición.

## 2b. La pista Viterbi del árbitro en el alevín B (validación)

- **Banda** con las 95 marcas de Alex (75 árbitros) + 9 árbitros y 157 jugadores de las hojas de la
  autopsia, rejilla H0 × H1 × S0 × V0: meseta con H0 indiferente (24-40), **H ≤ 70, S ≥ 60,
  V ≥ 150** (AUC 0,992; la provisional 28-55/120/150 daba 0,982). Centro: **(32, 70, 60, 150)**.
  **Validación independiente** (13 árbitros y 265 jugadores de la hoja de equipo, muestreados sin
  mirar el color): AUC **0,922** (provisional 0,807); 11 de 13 árbitros por encima del p99 de los
  jugadores (0,004); los 2 que dan 0, a contraluz o en el reflejo.
- **Modelo de emisión** (`configs/arbitro_viterbi_alevinb.json`): mismos bins que el benjamín,
  97 árbitros y 441 jugadores.
- **Caché de chaleco** en el Mac (`cache_chaleco.py`, ffmpeg CLI, CPU, ~20 min):
  `data/tracking_alevinb/cache_chaleco_alevinb_p1.pkl`.

| alevín B p1 | sin pista | con pista |
|---|---|---|
| más de 11 (blancos · negros) | 32,7 · 24,0 | **32,3 · 11,3** |
| cambios A↔B/min | 58,3 | 55,9 |
| cambios de color/min (incluye «otro») | 59,1 | **142,9** |
| árbitro contado en un equipo (hoja de Alex) | 13/13 | **2/13** |
| jugadores y porteros pasados a «otro» (hoja de Alex) | 0/265 | **0/265** |
| filas de la pista que son el árbitro (hoja de 32 al azar) | — | **32/32** |
| frames con pista | — | 85 % |

Criterios del plan: precisión ≥ 90 % (32/32), árbitro en A/B −85 % (≥ 70), los negros bajan; el
mini-GT no cambia (88,6 %, el mismo que sin pista). **Coste**: los cambios de color totales se
multiplican por 2,4 porque el árbitro vivía dentro de quimeras: la ficha alterna negro/«otro» según
a quién lleve. El arreglo natural es el del portero: partir la pista del árbitro en su propia
identidad. Encendida en `team_classification_alevinb.yaml` como validación.

⚠️ Las patas del banco con otro caché (p2, `_conf010`) apuntan a SU caché de chaleco: la del p1
tiene los índices de otro caché y la puntuación caería sobre otras cajas sin error.

**Automatizar la banda (propuesta, 3 líneas)**:
1. Por partido, los píxeles brillantes y saturados (S ≥ 60, V ≥ 150) del torso SIN máscara de las
   detecciones que se mueven dentro del campo, en un histograma de tono.
2. Los dos equipos ocupan sus modos; el árbitro es el modo saturado que NO está en ningún
   prototipo de equipo y que como mucho UNA persona lleva a la vez (≈ 1 por frame, por todo el
   campo).
3. Banda = ese modo ± su anchura, con S0/V0 del p10 de sus píxeles; se valida con la propia pista
   (precisión en una hoja y 0 jugadores robados) antes de usarla.

## La prueba del brillo relativo (blancos contra negros), sin entrenar nada

`scripts/prueba_brillo_relativo.py`: por recorte, mediana de V de los píxeles del torso que NO son
fondo (|Δ BGR| ≥ 30 respecto al fondo mediano de la cámara fija) menos la del fondo en esos mismos
píxeles. Criterio escrito antes de medir y umbral NATURAL 0 (más claro que el fondo = blanco), sin
ajustar nada al partido.

| | AUC v_rel | acierto umbral 0 | acierto SigLIP del recorte | AUC brillo absoluto |
|---|---|---|---|---|
| total (137 · 110) | **0,975** | **93,9 %** | 90,7 % | 0,876 |
| delante de la valla (17 · 11) | **1,0** | **89,3 %** | 60,7 % | 0,877 |
| franja lejana (51 · 35) | 0,949 | **88,4 %** | 76,7 % | 0,826 |
| franja media | 0,983 | 94,6 % | 97,3 % | 0,882 |
| franja cercana | 1,0 | 98,9 % | 98,9 % | 0,944 |

**Los tres criterios se cumplen** (AUC ≥ 0,95 y ≥ 0,90 delante de la valla; gana a SigLIP lejos y
delante de la valla; ≥ 85 % en las tres franjas). Lo que separa es el CONTRASTE con el fondo, no el
brillo absoluto. Límites: un partido; solo vale cuando los dos equipos difieren en brillo (en el
alevín A, blanco contra amarillo, los dos son más claros que el césped), así que en producción iría
detrás de un selector por partido (como SigLIP) y combinado con él donde SigLIP falla (lejos).

## Cajas que engloban a dos jugadores: cuántas y de dónde salen

`scripts/diagnostico_cajas_dobles.py`.

- **Censo por forma (caché, 321.150 cajas en el campo)**: una persona mide de ancho 0,38 veces su
  alto (mediana). Con ancho/alto ≥ 0,75 y alto normal para su fila salen 783 cajas (0,24 %, 0,05
  por frame), pero a ojo (`outputs/cajas_dobles/hoja_anchas.jpg`) solo ~10 de 40 son dos jugadores:
  el resto son jugadores corriendo con las piernas abiertas y 5 carteles. **La forma no las
  encuentra**: dos jugadores solapados en profundidad no hacen la caja más ancha. En las hojas de la
  autopsia, ~6 % de las cajas de jugador bien etiquetadas contenían a dos personas.
- **Origen** de 18 cajas dobles CONFIRMADAS a ojo (las ~10 del censo + las fundidas de las hojas):
  SAHI repetido en CPU como producción (cortes 4 × 2 con solape 0,2 + imagen entera, umbral 0,05) y
  predicciones ANTES de fusionar. Control: la CPU reproduce 13 de las 18 cajas del caché (dirección,
  no número exacto).

| origen | cajas |
|---|---|
| (b) **predicción directa** del modelo: ya saca una caja para dos (IoU ≥ 0,85) | 7 (en 2, la fusión además se traga las individuales) |
| (a) **creada por la fusión**: el modelo predice a los dos por separado y GREEDYNMM (IOS 0,5) los une | 5 |
| mixta: una caja casi doble del modelo (IoU 0,55-0,82) más 2-4 individuales dentro que la fusión une | 6 |

**La fusión interviene en ~11 de 18 y el modelo solo, en ~5.** La que lo causa es la de producción
de SAHI: `postprocess_type` GREEDYNMM con `match_metric` IOS y umbral 0,5 (los valores por defecto):
dos cajas se fusionan si su solape cubre la mitad de la más pequeña, y la caja resultante es la
UNIÓN. Corregirla sin reentrenar ya se intentó dos veces y está cerrado: IOU en vez de IOS mete
fragmentos de cuerpo (`docs/ios_vs_iou_jugadores.md`) y una fusión que no absorbe cajas de altura
completa deja la caja doble como falso positivo (`docs/segunda_opinion_27nov.md`). Una tercera vía,
no probada, sería NMS (quedarse con la caja de más confianza en vez de unir): quitaría las 5
«creadas por la fusión», no las directas, y pide redetectar (GPU). Las directas son **evidencia
para el reentreno**: etiquetar a cada jugador en su caja aunque estén pegados (el 13 % de las que
faltan en el tercio lejano del alevín A ya salía de ahí).

---

# Pista del árbitro partida, brillo relativo integrado y banda automática (3-dic-2026, noche)

## 1. La pista del árbitro en su propia identidad

`arbitro.viterbi.partir_identidad` (`arbitro_viterbi.filas_de_la_pista` y `partir_pista`): al
exportar, las filas de la pista y las interpoladas que caen entre dos de ellas salen de las
quimeras a UNA identidad propia del árbitro. Encendido en `team_classification_alevinb.yaml`.

| alevín B p1 | pista sin partir | pista partida |
|---|---|---|
| cambios de color/min | 142,9 | **58,3** |
| negros más de 11 | 11,3 % | **10,8 %** |
| jugadores y porteros a «otro» (hoja de Alex) | 0/265 | **0/265** |
| árbitro contado en un equipo | 2/13 | 2/13 |
| apariciones/min | 263 | 310 |
| saltos/min | 6,1 | 7,7 |

Coste: la quimera se queda con huecos donde estaba el árbitro y la ficha del árbitro salta cuando
la pista cambia de detección.

## 2. Brillo relativo con selector automático: integrado, APAGADO hasta decisión

`src/team_classification/brillo_relativo.py` (lógica), `scripts/cache_brillo_relativo.py` (caché
por partido en CPU, fondo mediano de la cámara fija) y `processor._etiquetas_brillo`. Selector
fijado antes de medir: medianas de los dos equipos a lados opuestos de 0 y separación ≥ 2
desviaciones robustas, con ≥ 50 detecciones limpias por equipo (alto ≥ la mediana del partido y sin
solaparse). Con el selector encendido vota el brillo en las cajas por debajo de la altura mediana.

| partido | decisión del selector | efecto |
|---|---|---|
| alevín B p1 (blanco · negro) | **encendido** (+32 · −46, separación 5,6) | blancos más de 11 32,2 → **19,9 %**; acierto de equipo (hoja de Alex) 86,4 → **88,8 %**, lejos 69,3 → **77,3 %**; pero negros más de 11 10,8 → 15,4 %, media 92,0 → 90,7 % y cambios A↔B 55,9 → 69,9/min |
| alevín A (blanco · amarillo y NEGRO) | **encendido** (+16 · −33, separación 3,5) | equipo equivocado 17,7 → **14,4 %**, centroide 4,48 → **3,19 m**, anchura 4,17 → **3,53 m**, cambios A↔B 91 → **63**; pero un equipo más de 11 7,7 → 15,9 % |
| benjamín 60 s y 20 min | **apagado** (separación 0,38 y 0,51) | CSV idéntico byte a byte |

⚠️ **El control negativo no era negativo.** El equipo «amarillo» del alevín A viste de amarillo y
negro, y su torso sale más oscuro que el césped artificial al sol (recortes revisados: positivos =
blancos, negativos = amarillo y negro, más el árbitro de azul y algún blanco a contraluz). El
selector acierta al encenderse: en ese partido sí hay contraste de brillo. No mejora todo a la vez
en ninguno de los dos F11, así que queda `activo: false` en los tres YAML hasta la decisión de Alex.

## 3. Banda del árbitro automática: experimento, no se activa

`src/team_classification/banda_arbitro.py`, `scripts/estimar_banda_arbitro.py` (300 fotogramas).

- **Con los umbrales fijados antes de mirar** (una persona a la vez: p95 ≤ 1; recorre el campo:
  IQR de x ≥ 20 % del largo), **no sale en ninguno de los dos**. El tono del árbitro sí es el primer
  candidato de una persona en ambos: alevín B H 48-54 (falla por 19,5 m de IQR contra 20) y
  benjamín H 42-48 (falla porque a veces hay 2 detecciones de ese tono a la vez).
- **A posteriori** (p95 ≤ 2, IQR ≥ 15 %): alevín B (44, 61, 66, 155), dentro de la manual
  (32, 70, 60, 150) y con el 84,5 % de sus píxeles; benjamín (36, 50, 75, 159), que contiene todos
  los de la manual (38, 48, 112, 173). En las marcas de Alex la automática separa algo peor (AUC
  0,985 contra 0,992; en la hoja de equipo independiente 0,845 contra 0,922): al ser más estrecha
  se deja píxeles del árbitro.
- Encuentra el tono correcto, pero con umbrales elegidos después de mirar dos partidos y una banda
  peor que la manual. Pide un tercer partido para fijar los umbrales antes de activarla.
