#!/usr/bin/env python3
"""Convierte todos los PDF de una carpeta a Markdown compacto (títulos, texto y tablas).

Uso: python3 convertir.py CARPETA [--todo]

Los resultados van a CARPETA/markdown. Los PDF nunca se modifican. Solo se
convierten los PDF nuevos o cambiados, salvo con --todo.
Compatible con Python 3.9, el que trae macOS.
"""

import argparse
import logging
import os
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pdfplumber

SALIDA = "markdown"
INDICE = "_INDICE.md"

NUMERADO = re.compile(r"^(\d{1,2}(?:\.\d{1,2})*)\.?\s+[^\W\d_]")
VINETA = re.compile(r"^(?:[•·▪‣◦●○■\uf0b7\uf0a7]|\(cid:127\)|[–-](?=\s))\s*")
ITEM = re.compile(r"^(?:\d{1,2}[.)]|[a-z]\)|\[\d+\])\s")
PIE = re.compile(
    r"^(?:Tabla|Cuadro|Table|Tabelle|Figura|Fig\.|Figure|Abbildung|Abb\.)\s*\d", re.I
)
PUNTOS = re.compile(r"\s*(?:\.\s?){4,}\s*(?=\S*$)")
NUM_PAGINA = re.compile(
    r"^[-–\s]*(?:p[áa]g(?:ina|\.)?|page|seite|s\.)?\s*(?:\d+|[ivxl]+)"
    r"(?:\s*(?:/|de|of|von)\s*\d+)?[-–\s]*$",
    re.I,
)
NEGRITA = re.compile(r"bold|black|heavy|semibold|demi|medi(?!um)|cmbx", re.I)
LIGADURAS = str.maketrans(
    {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "\xa0": " "}
)


class Bloque:
    """Una línea, tabla o imagen con su posición en la página."""

    def __init__(self, tipo, x0, top, x1, bottom, **datos):
        self.tipo, self.x0, self.top, self.x1, self.bottom = tipo, x0, top, x1, bottom
        self.texto = datos.get("texto", "")
        self.filas = datos.get("filas")
        self.size = datos.get("size", 0)
        self.negrita = datos.get("negrita", False)
        self.margen = (0, 0)  # límites de la columna de texto


# ---------- Texto ----------


def agrupar_lineas(palabras):
    """Agrupa palabras en líneas según cuánto se solapan verticalmente."""
    lineas = []
    # De mayor a menor, para que los superíndices se unan a su línea base.
    for p in sorted(palabras, key=lambda p: (-round(p["size"]), p["top"])):
        mejor, solape = None, 0.5
        for linea in lineas:
            base = linea[0]
            igual = abs(p["size"] - base["size"]) < 0.15 * base["size"]
            if igual and abs(p["bottom"] - base["bottom"]) > 0.35 * base["size"]:
                continue  # interlineado muy apretado: es otra línea
            comun = min(p["bottom"], base["bottom"]) - max(p["top"], base["top"])
            menor = min(p["bottom"] - p["top"], base["bottom"] - base["top"])
            if menor > 0 and comun / menor > solape:
                mejor, solape = linea, comun / menor
        if mejor is None:
            lineas.append([p])
        else:
            mejor.append(p)
    for linea in lineas:
        linea.sort(key=lambda p: p["x0"])
    return sorted(lineas, key=lambda l: min(p["top"] for p in l))


def tamano(palabras):
    c = Counter()
    for p in palabras:
        c[round(p["size"] * 2) / 2] += len(p["text"])
    return c.most_common(1)[0][0]


def texto_linea(linea):
    size = tamano(linea)
    fondo = statistics.median(p["bottom"] for p in linea if p["size"] > size * 0.85)
    partes, previa = [], None
    for p in linea:
        texto = p["text"].translate(LIGADURAS)
        pegada = previa is not None and p["x0"] - previa["x1"] < size * 0.12
        # 10⁻⁶ no puede acabar como «10-6».
        if (
            pegada
            and p["size"] < size * 0.85
            and fondo - p["bottom"] > size * 0.15
            and re.match(r"^[+\-−–]?\d", texto)
        ):
            texto = "^" + texto
        partes.append(texto if pegada or previa is None else " " + texto)
        previa = p
    return "".join(partes).strip()


def unir(a, b):
    """Une dos líneas de un párrafo y deshace la división silábica."""
    if a.endswith("\xad"):
        return a[:-1] + b
    if re.search(r"[^\W\d_][-‐]$", a) and re.match(r"[^\W\d_]", b) and b[0].islower():
        if re.match(r"(?:und|oder|bzw|and|or|y|o)\b", b):
            return a + " " + b
        return a[:-1] + b
    return a + " " + b


def texto_celda(palabras):
    texto = ""
    for linea in agrupar_lineas(palabras):
        parte = texto_linea(linea)
        texto = unir(texto, parte) if texto else parte
    return texto


def dentro(p, caja):
    x, y = (p["x0"] + p["x1"]) / 2, (p["top"] + p["bottom"]) / 2
    return caja[0] <= x <= caja[2] and caja[1] <= y <= caja[3]


# ---------- Tablas ----------


def limpiar_filas(filas):
    filas = [f for f in filas if any(f)]
    if not filas:
        return []
    columnas = [i for i in range(len(filas[0])) if any(f[i] for f in filas)]
    return [[f[i] for i in columnas] for f in filas]


def partir_fila(celdas):
    """Separa las filas que comparten una misma celda dibujada.

    Algunas tablas solo trazan una línea cada varias filas. Se reconoce porque
    casi todas las celdas tienen el mismo número de líneas, a la misma altura.
    """
    lineas = [agrupar_lineas(c) for c in celdas]
    cuentas = [len(l) for l in lineas if l]
    k = max(cuentas, default=0)
    iguales = cuentas.count(k)
    filas = agrupar_lineas([p for c in celdas for p in c]) if k > 1 else []
    if k < 2 or iguales < 3 or iguales < 0.7 * len(cuentas) or len(filas) != k:
        return [[texto_celda(c) for c in celdas]]
    ids = [{id(p) for p in f} for f in filas]
    return [[texto_celda([p for p in c if id(p) in i]) for c in celdas] for i in ids]


def tablas_con_bordes(pagina, palabras):
    for tabla in pagina.find_tables():
        # En un diagrama las «celdas» se pisan o abarcan párrafos enteros.
        reparto = Counter()
        for c in tabla.cells:
            reparto.update(id(p) for p in palabras if dentro(p, c))
        if any(n > 1 for n in reparto.values()):
            continue
        filas = []
        for fila in tabla.rows:
            celdas = [[p for p in palabras if c and dentro(p, c)] for c in fila.cells]
            filas += partir_fila(celdas)
        filas = limpiar_filas(filas)
        if len(filas) < 2 or len(filas[0]) < 2:
            continue
        if sum(bool(c) for f in filas for c in f) < 0.35 * len(filas) * len(filas[0]):
            continue  # normalmente es la rejilla de un gráfico
        if len(filas) == len(filas[0]) == 2 and not all(c for f in filas for c in f):
            continue
        if max(len(c) for f in filas for c in f) > 1500:
            continue
        yield Bloque("tabla", *tabla.bbox, filas=filas)


def columnas_por_huecos(palabras):
    tramos = []
    for p in sorted(palabras, key=lambda p: p["x0"]):
        if tramos and p["x0"] - tramos[-1][1] < max(5, 0.55 * p["size"]):
            tramos[-1][1] = max(tramos[-1][1], p["x1"])
        else:
            tramos.append([p["x0"], p["x1"]])
    return tramos


def tablas_sin_verticales(pagina, palabras, ocupadas):
    """Tablas con solo reglas horizontales, habituales en artículos y tesis."""
    grupos = []
    for r in list(pagina.lines) + list(pagina.rects):
        if abs(r["bottom"] - r["top"]) > 2 or r["x1"] - r["x0"] < 80:
            continue
        if any(
            c[0] - 3 <= r["x0"]
            and c[1] - 3 <= r["top"] <= c[3] + 3
            and r["x1"] <= c[2] + 3
            for c in ocupadas
        ):
            continue
        for g in grupos:
            if abs(g[0]["x0"] - r["x0"]) < 3 and abs(g[0]["x1"] - r["x1"]) < 3:
                g.append(r)
                break
        else:
            grupos.append([r])
    for g in grupos:
        ys = []
        for y in sorted(r["top"] for r in g):
            if not ys or y - ys[-1] > 4:
                ys.append(y)
        x0, x1 = g[0]["x0"] - 2, g[0]["x1"] + 2
        i = 0
        while i + 2 < len(ys):
            for j in range(len(ys) - 1, i + 1, -1):
                filas = leer_sin_verticales(palabras, x0, x1, ys[i], ys[i + 1], ys[j])
                if filas:
                    yield Bloque("tabla", x0, ys[i], x1, ys[j], filas=filas)
                    i = j
                    break
            else:
                i += 1


def leer_sin_verticales(palabras, x0, x1, arriba, media, abajo):
    cabecera = [p for p in palabras if dentro(p, (x0, arriba, x1, media))]
    cuerpo = [p for p in palabras if dentro(p, (x0, media, x1, abajo))]
    if not cabecera or not cuerpo:
        return None
    # Los huecos se buscan en el cuerpo: una cabecera puede abarcar varias columnas.
    tramos = columnas_por_huecos(cuerpo)
    if len(tramos) < 2:
        return None

    def repartir(linea):
        celdas = [[] for _ in tramos]
        for p in linea:
            c = (p["x0"] + p["x1"]) / 2
            distancia = [max(t[0] - c, c - t[1], 0) for t in tramos]
            celdas[distancia.index(min(distancia))].append(p)
        return [texto_linea(c) if c else "" for c in celdas]

    titulo = [""] * len(tramos)
    for linea in agrupar_lineas(cabecera):
        titulo = [
            unir(a, b) if a and b else a or b for a, b in zip(titulo, repartir(linea))
        ]
    filas = [titulo]
    for linea in agrupar_lineas(cuerpo):
        fila = repartir(linea)
        llenas = sum(bool(c) for c in fila)
        if len(filas) > 1 and not fila[0] and llenas <= len(fila) / 2:
            filas[-1] = [
                unir(a, b) if a and b else a or b for a, b in zip(filas[-1], fila)
            ]
        else:
            filas.append(fila)
    return filas


def tabla_md(filas):
    def fila_md(f):
        return "|" + "|".join(c.replace("|", "\\|") for c in f) + "|"

    return "\n".join(
        [fila_md(filas[0]), "|" + "-|" * len(filas[0])]
        + [fila_md(f) for f in filas[1:]]
    )


# ---------- Página ----------


def buscar_canal(lineas, ancho):
    """Devuelve la x que separa dos columnas de texto, o None."""
    if len(lineas) < 10:
        return None
    mejor = None
    for x in range(int(ancho * 0.4), int(ancho * 0.6), 2):
        cruzan = sum(
            any(p["x0"] < x + 4 and p["x1"] > x - 4 for p in l) for l in lineas
        )
        if mejor is None or cruzan < mejor[0]:
            mejor = (cruzan, x)
    cruzan, x = mejor
    if cruzan > 0.35 * len(lineas):
        return None
    for lado in (lambda p: p["x1"] <= x, lambda p: p["x0"] >= x):
        partes = [[p for p in l if lado(p)] for l in lineas]
        partes = [p for p in partes if p]
        if len(partes) < 8:
            return None
        if statistics.median(len(p) for p in partes) < 4:
            return None
        if statistics.median(p[-1]["x1"] - p[0]["x0"] for p in partes) < 0.22 * ancho:
            return None
    return x


def leer_pagina(pagina):
    """Devuelve los bloques de la página en orden de lectura."""
    chars = pagina.chars
    girados = sum(not c.get("upright", True) for c in chars)
    if 0 < girados < len(chars) / 2:  # sellos laterales y ejes de gráficos
        pagina = pagina.filter(
            lambda o: o["object_type"] != "char" or o.get("upright", True)
        )
    # Negrita simulada con letras repetidas. Es lento: solo si hace falta.
    distintos = {(c["text"], round(c["x0"]), round(c["top"])) for c in chars}
    if len(distintos) < 0.97 * len(chars):
        pagina = pagina.dedupe_chars()
    palabras = pagina.extract_words(
        extra_attrs=["fontname", "size"], x_tolerance_ratio=0.15
    )
    ancho, alto = float(pagina.width), float(pagina.height)

    bloques = list(tablas_con_bordes(pagina, palabras))
    cajas = [(b.x0, b.top, b.x1, b.bottom) for b in bloques]
    bloques += tablas_sin_verticales(pagina, palabras, cajas)
    cajas = [(b.x0, b.top, b.x1, b.bottom) for b in bloques]
    libres = [p for p in palabras if not any(dentro(p, c) for c in cajas)]

    for im in pagina.images:
        w, h = im["x1"] - im["x0"], im["bottom"] - im["top"]
        if w * h > 0.03 * ancho * alto:
            bloques.append(
                Bloque("imagen", im["x0"], im["top"], im["x1"], im["bottom"])
            )

    lineas = agrupar_lineas(libres)
    canal = buscar_canal(lineas, ancho)
    if canal:
        # Cada columna por separado: sus líneas no tienen por qué coincidir en altura.
        anchas, resto = [], []
        for l in lineas:
            if any(p["x0"] < canal + 4 and p["x1"] > canal - 4 for p in l):
                anchas.append(l)
            else:
                resto += l
        izq = [p for p in resto if p["x0"] < canal]
        der = [p for p in resto if p["x0"] >= canal]
        lineas = anchas + agrupar_lineas(izq) + agrupar_lineas(der)
    for l in lineas:
        letras = [p for p in l if re.search(r"[^\W\d_]", p["text"])]
        bloques.append(
            Bloque(
                "linea",
                l[0]["x0"],
                min(p["top"] for p in l),
                max(p["x1"] for p in l),
                max(p["bottom"] for p in l),
                texto=texto_linea(l),
                size=tamano(l),
                negrita=bool(letras)
                and all(NEGRITA.search(p["fontname"]) for p in letras),
            )
        )
    return ordenar(bloques, canal), alto


def ordenar(bloques, canal):
    bloques.sort(key=lambda b: (b.top, b.x0))

    def poner_margen(grupo):
        lineas = [b for b in grupo if b.tipo == "linea"]
        if lineas:
            margen = (min(b.x0 for b in lineas), max(b.x1 for b in lineas))
            for b in lineas:
                b.margen = margen

    if not canal:
        poner_margen(bloques)
        return bloques
    anchos = [b for b in bloques if b.x0 < canal - 4 and b.x1 > canal + 4]
    izq = [b for b in bloques if b.x1 <= canal + 4]
    der = [b for b in bloques if b.x0 >= canal - 4 and b.x1 > canal + 4]
    for grupo in (anchos, izq, der):
        poner_margen(grupo)
    orden = []
    for corte in anchos + [None]:
        for lado in (izq, der):
            while lado and (corte is None or lado[0].top < corte.top):
                orden.append(lado.pop(0))
        if corte:
            orden.append(corte)
    return orden


# ---------- Documento ----------


def clave(b):
    texto = (
        b.texto if b.tipo == "linea" else " ".join(c for f in b.filas or [] for c in f)
    )
    return re.sub(r"\d+", "#", texto)


def quitar_repetidos(paginas):
    """Quita encabezados, pies y números de página. Devuelve los textos quitados."""
    vistos = defaultdict(set)

    def en_margen(b, alto):
        return (
            b.bottom < alto * (0.2 if b.tipo == "tabla" else 0.12)
            or b.top > alto * 0.88
        )

    def lugar(b):
        return clave(b), round(b.top / 8)

    for n, (bloques, alto) in enumerate(paginas):
        for b in bloques:
            if (
                b.tipo != "imagen"
                and en_margen(b, alto)
                and re.search(r"[^\W\d_]{2}", clave(b))
            ):
                texto, y = lugar(b)
                for vecino in (y - 1, y, y + 1):
                    vistos[texto, vecino].add(n)
    quitados = {}
    for bloques, alto in paginas:
        quedan = []
        for b in bloques:
            if b.tipo != "imagen" and en_margen(b, alto):
                if b.tipo == "linea" and NUM_PAGINA.match(b.texto):
                    continue
                if len(vistos.get(lugar(b), ())) >= 3:
                    quitados.setdefault(
                        clave(b),
                        b.texto or " ".join(c for f in b.filas for c in f if c),
                    )
                    continue
            quedan.append(b)
        bloques[:] = quedan
    return list(quitados.values())


def marcar_titulos(paginas):
    lineas = [b for bloques, _ in paginas for b in bloques if b.tipo == "linea"]
    if not lineas:
        return
    c = Counter()
    for b in lineas:
        c[b.size] += len(b.texto)
    cuerpo = c.most_common(1)[0][0]
    titulos = []
    for b in lineas:
        if (
            len(b.texto) > 160
            or not re.search(r"[^\W\d_]{2}", b.texto)
            or PIE.match(b.texto)
            or PUNTOS.search(b.texto)
            or VINETA.match(b.texto)
        ):
            continue
        grande = b.size >= cuerpo * 1.08 and b.size - cuerpo >= 0.9
        numerado = NUMERADO.match(b.texto)
        if grande or (
            b.negrita
            and numerado
            and b.size >= cuerpo * 0.95
            and len(b.texto) < 110
            and b.texto[-1] not in ".,;"
        ):
            b.tipo = "titulo"
            b.nivel = min(6, 2 + numerado.group(1).count(".")) if numerado else None
            titulos.append(b)
    # Un título sin número toma el nivel de los numerados de su mismo tamaño.
    por_tamano = defaultdict(Counter)
    for b in titulos:
        if b.nivel:
            por_tamano[b.size][b.nivel] += 1
    tamanos = sorted({b.size for b in titulos}, reverse=True)
    for b in titulos:
        if not b.nivel:
            if por_tamano[b.size]:
                b.nivel = por_tamano[b.size].most_common(1)[0][0]
            else:
                b.nivel = min(6, 1 + tamanos.index(b.size))


def nuevo_parrafo(b, a, paso):
    """¿Empieza la línea b un párrafo distinto al de la línea anterior a?"""
    if VINETA.match(b.texto) or ITEM.match(b.texto) or PIE.match(b.texto):
        return True
    if PUNTOS.search(a.texto) or PUNTOS.search(b.texto):
        return True
    if abs(a.size - b.size) > 0.9 or a.negrita != b.negrita and len(a.texto) < 60:
        return True
    if b.top < a.top or a.margen != b.margen:  # salto de columna
        return a.texto[-1] in ".:?!" or not b.texto[0].islower()
    if b.top - a.top > 1.35 * paso.get(b.size, 1.25 * b.size):
        return True
    izquierda, derecha = b.margen
    sangria = (
        b.x0 - izquierda > 6
        and b.x0 - a.x0 > 6
        and not (VINETA.match(a.texto) or ITEM.match(a.texto))
    )
    corta = a.x1 < derecha - 0.15 * (derecha - izquierda) and a.texto[-1] in ".:?!"
    return sangria or corta


def pasos(paginas):
    """Interlineado típico de cada tamaño de letra."""
    difs = defaultdict(list)
    for bloques, _ in paginas:
        for a, b in zip(bloques, bloques[1:]):
            if (
                a.tipo == b.tipo == "linea"
                and a.size == b.size
                and 0 < b.top - a.top < 3 * b.size
            ):
                difs[b.size].append(b.top - a.top)
    # Percentil 25: el salto entre párrafos no debe inflar el interlineado.
    return {s: sorted(d)[len(d) // 4] for s, d in difs.items() if len(d) >= 4}


def componer(paginas):
    """Une los bloques en trozos de Markdown."""
    paso = pasos(paginas)
    trozos = []  # [tipo, contenido, último bloque]
    for n, (bloques, _) in enumerate(paginas, 1):
        marca = f"<!-- p. {n} -->"
        previo = trozos[-1] if trozos else None
        primero = bloques[0] if bloques else None
        pendiente = None
        if (
            previo
            and primero
            and previo[0] == "tabla"
            and primero.tipo == "tabla"
            and previo[1][0] == primero.filas[0]
        ):
            previo[1].extend(primero.filas[1:])  # tabla que sigue en otra página
            bloques = bloques[1:]
            trozos.append(["marca", marca, None])
        elif (
            previo
            and primero
            and previo[0] == "parrafo"
            and primero.tipo == "linea"
            and previo[1][-1] not in ".:?!"
            and primero.texto[0].islower()
            and abs(previo[2].size - primero.size) < 0.9
        ):
            pendiente = marca
        else:
            trozos.append(["marca", marca, None])
        for b in bloques:
            previo = trozos[-1] if trozos else None
            if b.tipo == "tabla":
                trozos.append(["tabla", [list(f) for f in b.filas], b])
            elif b.tipo == "imagen":
                trozos.append(["imagen", "[imagen]", b])
            elif b.tipo == "titulo":
                a = previo[2] if previo and previo[0] == "titulo" else None
                if (
                    a
                    and a.nivel == b.nivel
                    and a.size == b.size
                    and not NUMERADO.match(b.texto)
                    and 0 < b.top - a.top < 1.8 * b.size
                ):
                    previo[1] = unir(previo[1], b.texto)
                    previo[2] = b
                else:
                    trozos.append(["titulo", "#" * b.nivel + " " + b.texto, b])
            elif pendiente:
                previo[1] = unir(previo[1], b.texto)
                # La marca va tras la primera línea para no partir palabras.
                previo[1] += " " + pendiente
                previo[2] = b
                pendiente = None
            elif (
                previo
                and previo[0] == "parrafo"
                and not nuevo_parrafo(b, previo[2], paso)
            ):
                previo[1] = unir(previo[1], b.texto)
                previo[2] = b
            else:
                texto = VINETA.sub("- ", b.texto)
                texto = PUNTOS.sub(" … ", texto)
                trozos.append(["parrafo", re.sub(r"^#", r"\\#", texto), b])
    salida = ""
    anterior = None
    for tipo, contenido, _ in trozos:
        texto = tabla_md(contenido) if tipo == "tabla" else contenido
        lista = tipo == "parrafo" and (texto.startswith("- ") or " … " in texto)
        if salida:
            salida += "\n" if lista and anterior else "\n\n"
        salida += texto
        anterior = lista
    return salida


def convertir_pdf(ruta):
    """Devuelve (markdown, número de páginas, avisos)."""
    paginas, vacias, raros, total = [], [], 0, 0
    with pdfplumber.open(ruta) as pdf:
        for n, pagina in enumerate(pdf.pages, 1):
            bloques, alto = leer_pagina(pagina)
            paginas.append((bloques, alto))
            texto = "".join(c["text"] for c in pagina.chars)
            if len(texto.strip()) < 10 and pagina.images:
                vacias.append(n)
            total += len(texto)
            raros += texto.count("(cid:") * 6 + texto.count("\ufffd")
            pagina.close()
    avisos = []
    if vacias:
        lista = ", ".join(map(str, vacias[:10])) + ("…" if len(vacias) > 10 else "")
        avisos.append(
            f"{len(vacias)} pág. escaneadas sin texto, necesitan OCR ({lista})"
        )
    if total and raros > 0.05 * total:
        avisos.append(
            "muchos caracteres ilegibles, la fuente del PDF no trae su codificación"
        )
    quitados = quitar_repetidos(paginas)
    marcar_titulos(paginas)
    cuerpo = componer(paginas)
    if quitados:
        omitido = " | ".join(quitados)[:300].replace("--", "–")
        cuerpo = f"<!-- Repetido en cada página, omitido: {omitido} -->\n\n{cuerpo}"
    return cuerpo, len(paginas), avisos


# ---------- Carpeta ----------


def buscar_pdfs(carpeta):
    for raiz, dirs, archivos in os.walk(carpeta):
        dirs[:] = sorted(
            d
            for d in dirs
            if not d.startswith(".") and Path(raiz, d) != carpeta / SALIDA
        )
        for a in sorted(archivos):
            if a.lower().endswith(".pdf") and not a.startswith("."):
                yield Path(raiz, a)


def guardar(ruta, texto):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(ruta.name + ".tmp")
    temporal.write_text(texto, encoding="utf-8")
    os.replace(temporal, ruta)


def leer_ficha(texto):
    m = re.match(r"---\n(.*?)\n---\n", texto, re.S)
    return (
        dict(l.split(": ", 1) for l in m.group(1).splitlines() if ": " in l)
        if m
        else {}
    )


def convertir_carpeta(carpeta, todo=False):
    carpeta = Path(carpeta).expanduser().resolve()
    salida = carpeta / SALIDA
    pdfs = list(buscar_pdfs(carpeta))
    if not pdfs:
        print(f"No hay ningún PDF en {carpeta}")
        return 0
    errores, indice = [], []
    for i, pdf in enumerate(pdfs, 1):
        relativa = pdf.relative_to(carpeta)
        destino = salida / relativa.with_suffix(".md")
        print(f"[{i}/{len(pdfs)}] {relativa} … ", end="", flush=True)
        if (
            not todo
            and destino.exists()
            and destino.stat().st_mtime >= pdf.stat().st_mtime
        ):
            print("sin cambios")
        else:
            try:
                cuerpo, paginas, avisos = convertir_pdf(pdf)
            except Exception as e:  # un PDF dañado no debe parar los demás
                motivo = (
                    "protegido con contraseña"
                    if "Password" in repr(e)
                    else type(e).__name__
                )
                print(f"ERROR ({motivo})")
                errores.append((relativa, motivo))
                continue
            ficha = f"---\norigen: {relativa.as_posix()}\npaginas: {paginas}\n"
            if avisos:
                ficha += f"avisos: {'; '.join(avisos)}\n"
            guardar(destino, f"{ficha}---\n\n{cuerpo}\n")
            print(
                f"{paginas} pág." + (f" AVISO: {'; '.join(avisos)}" if avisos else "")
            )
        texto = destino.read_text(encoding="utf-8")
        ficha = leer_ficha(texto)
        titulo = re.search(r"^#+ (.+)$", texto, re.M)
        enlace = destino.relative_to(salida).as_posix()
        indice.append(
            [
                f"[{enlace}](<{enlace}>)",
                titulo.group(1) if titulo else "",
                ficha.get("paginas", ""),
                str(round(len(texto) / 4000, 1)),
                ficha.get("avisos", ""),
            ]
        )
    filas = [
        ["Archivo", "Primer título", "Páginas", "Miles de tokens (aprox.)", "Avisos"]
    ] + indice
    texto = "# Índice\n\n" + tabla_md(filas) + "\n"
    if errores:
        texto += "\nNo convertidos:\n\n" + "".join(
            f"- {r.as_posix()}: {m}\n" for r, m in errores
        )
    guardar(salida / INDICE, texto)
    print(
        f"\nListo: {len(indice)} en {salida}"
        + (f"; {len(errores)} con error" if errores else "")
    )
    return 1 if errores else 0


def main():
    ap = argparse.ArgumentParser(
        description="Convierte los PDF de una carpeta a Markdown."
    )
    ap.add_argument("carpeta")
    ap.add_argument(
        "--todo",
        action="store_true",
        help="volver a convertir también los ya convertidos",
    )
    args = ap.parse_args()
    if not Path(args.carpeta).expanduser().is_dir():
        ap.error(f"no existe la carpeta {args.carpeta}")
    logging.getLogger("pdfminer").setLevel(logging.ERROR)
    return convertir_carpeta(args.carpeta, args.todo)


if __name__ == "__main__":
    sys.exit(main())
