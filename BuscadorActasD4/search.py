"""Normalizacion de texto y similitud (Levenshtein).

Por ahora solo contiene normalizar(), que usa indexer.py para guardar el
texto normalizado. La busqueda por similitud se agrega en el siguiente paso.
"""
import Levenshtein
import re
import unicodedata


def normalizar(texto: str) -> str:
    """Minusculas, sin acentos y con espacios colapsados.

    Se aplica igual a la consulta y a los fragmentos, para que se comparen
    en las mismas condiciones.
    """
    texto = unicodedata.normalize("NFD", texto.lower())
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", texto).strip()

UMBRAL = 0.75            # similitud mínima para considerar una coincidencia
CONTEXTO_PALABRAS = 15   # palabras de contexto a cada lado de la coincidencia
MAX_RESULTADOS = 50


def mejor_ventana(consulta: str, texto: str):
    """Devuelve (puntuación, inicio, fin): la mejor ventana de palabras del texto.

    consulta y texto ya están normalizados. inicio/fin son índices de palabra.
    """
    n = len(consulta.split())
    pos = texto.find(consulta)
    if pos != -1:  # la consulta aparece tal cual
        inicio = texto.count(" ", 0, pos)
        return 1.0, inicio, inicio + n

    palabras = texto.split()
    mejor = (0.0, 0, 0)
    lc = len(consulta)
    for tam in sorted({max(1, n - 1), n, n + 1}):
        for i in range(len(palabras) - tam + 1):
            ventana = " ".join(palabras[i:i + tam])
            lv = len(ventana)
            # Cota máxima de ratio(): si no puede superar el umbral ni la mejor, se salta
            if 2 * min(lc, lv) / (lc + lv) < max(mejor[0], UMBRAL):
                continue
            r = Levenshtein.ratio(consulta, ventana)
            if r > mejor[0]:
                mejor = (r, i, i + tam)
    return mejor


def buscar(con, consulta: str, umbral: float = UMBRAL, limite: int = MAX_RESULTADOS):
    """Busca en el índice. Devuelve dicts ordenados de mayor a menor similitud."""
    consulta_n = normalizar(consulta)
    if not consulta_n:
        return []

    candidatos = []
    filas = con.execute(
        """SELECT f.pagina, f.texto, f.texto_normalizado, d.nombre, d.url
           FROM fragmentos f JOIN documentos d ON d.id = f.documento_id
           WHERE d.estado_indexacion = ?""",
        ("indexado",),
    )
    for fila in filas:
        puntuacion, i, j = mejor_ventana(consulta_n, fila["texto_normalizado"])
        if puntuacion >= umbral:
            candidatos.append((puntuacion, len(fila["texto_normalizado"]), fila, i, j))

    # Mayor puntuación primero; a igualdad, el fragmento más corto
    candidatos.sort(key=lambda c: (-c[0], c[1]))

    resultados, vistos = [], set()
    for puntuacion, _, fila, i, j in candidatos:
        clave = (fila["url"], fila["pagina"])  # los fragmentos se solapan: 1 resultado por página
        if clave in vistos:
            continue
        vistos.add(clave)

        palabras = fila["texto"].split()
        a = max(0, i - CONTEXTO_PALABRAS)
        b = min(len(palabras), j + CONTEXTO_PALABRAS)
        resultados.append({
            "nombre": fila["nombre"],
            "url": fila["url"],
            "pagina": fila["pagina"],
            "puntuacion": puntuacion,
            "fragmento": fila["texto"],
            "antes": ("… " if a > 0 else "") + " ".join(palabras[a:i]),
            "coincidencia": " ".join(palabras[i:j]),
            "despues": " ".join(palabras[j:b]) + (" …" if b < len(palabras) else ""),
        })
        if len(resultados) >= limite:
            break
    return resultados