"""Extraccion de texto e indexacion de los PDFs descargados.

Uso:
    python indexer.py                  # indexa los documentos pendientes
    python indexer.py --todo           # vuelve a indexar todos
    python indexer.py --ocr            # OCR de las actas escaneadas (sin_texto)
    python indexer.py --ocr --limite 3 # prueba rapida con 3 documentos
    python indexer.py --ocr --todos    # OCR de TODOS los sin_texto, no solo actas

Para cada PDF: extrae el texto pagina por pagina, lo divide en fragmentos y
lo guarda en la tabla `fragmentos` junto con su version normalizada.

El OCR (reconocimiento de texto en imagenes) es lento, por eso es opcional y,
por defecto, solo se aplica a documentos cuyo nombre parece un acta o sesion.
Requiere Tesseract instalado con el idioma espanol.
"""

import argparse
import os
import re
import sys
import time

import db
from search import normalizar

try:
    import pymupdf
except ImportError:  # versiones antiguas de PyMuPDF
    import fitz as pymupdf

# --------------------------------------------------------------------------
# Configuracion (ajustar aqui)
# --------------------------------------------------------------------------
MAX_CARACTERES = 1200          # tamano maximo de un fragmento
SOLAPE = 200                   # caracteres que se repiten entre fragmentos contiguos
MIN_CARACTERES_TOTALES = 30    # por debajo de esto el PDF se considera sin texto

OCR_IDIOMA = "spa"             # idioma de Tesseract
OCR_DPI = 300                  # resolucion con la que se lee cada pagina
# El OCR solo se aplica a documentos cuyo nombre o archivo coincida con esto
PATRON_ACTAS = re.compile(r"acta|sesi", re.IGNORECASE)
# Lugares donde suele estar la carpeta "tessdata" de Tesseract
CARPETAS_TESSDATA = [
    r"C:\Program Files\Tesseract-OCR\tessdata",
    r"C:\Program Files (x86)\Tesseract-OCR\tessdata",
    "/usr/share/tesseract-ocr/5/tessdata",
    "/usr/share/tesseract-ocr/4.00/tessdata",
    "/usr/share/tessdata",
    "/usr/local/share/tessdata",
    "/opt/homebrew/share/tessdata",
]


# --------------------------------------------------------------------------
# OCR
# --------------------------------------------------------------------------
def configurar_tesseract() -> None:
    """Localiza los datos de idioma de Tesseract y fija TESSDATA_PREFIX."""
    archivo = f"{OCR_IDIOMA}.traineddata"
    actual = os.environ.get("TESSDATA_PREFIX")
    for carpeta in ([actual] if actual else []) + CARPETAS_TESSDATA:
        if carpeta and os.path.isfile(os.path.join(carpeta, archivo)):
            os.environ["TESSDATA_PREFIX"] = carpeta
            return
    raise SystemExit(
        f"No encuentro {archivo}. Para usar OCR:\n"
        "  1. Instala Tesseract (en Windows: instalador de UB Mannheim) y marca el\n"
        "     idioma 'Spanish' durante la instalacion.\n"
        "  2. Si se instalo en otra ruta, define la variable de entorno TESSDATA_PREFIX\n"
        "     con la carpeta 'tessdata' que contiene spa.traineddata."
    )


# --------------------------------------------------------------------------
# Extraccion y division
# --------------------------------------------------------------------------
def extraer_paginas(ruta, ocr: bool = False) -> list[tuple[int, str]]:
    """Devuelve [(numero_de_pagina, texto), ...] empezando en la pagina 1."""
    paginas = []
    with pymupdf.open(ruta) as doc:
        for n, pagina in enumerate(doc, 1):
            if ocr:
                ocr_pagina = pagina.get_textpage_ocr(
                    language=OCR_IDIOMA, dpi=OCR_DPI, full=True
                )
                texto = pagina.get_text("text", textpage=ocr_pagina)
            else:
                texto = pagina.get_text("text")
            paginas.append((n, texto))
    return paginas


def dividir(texto: str) -> list[str]:
    """Divide el texto de una pagina en fragmentos de hasta MAX_CARACTERES.

    Corta en limites de palabra y deja un solape entre fragmentos contiguos,
    para que una frase partida por el corte aparezca completa en alguno.
    """
    texto = re.sub(r"\s+", " ", texto).strip()
    if not texto:
        return []
    if len(texto) <= MAX_CARACTERES:
        return [texto]

    palabras = texto.split(" ")
    n = len(palabras)
    fragmentos = []
    inicio = 0
    while inicio < n:
        fin, largo = inicio, 0
        while fin < n and largo + len(palabras[fin]) + 1 <= MAX_CARACTERES:
            largo += len(palabras[fin]) + 1
            fin += 1
        if fin == inicio:  # una "palabra" mas larga que el maximo
            fin = inicio + 1
        fragmentos.append(" ".join(palabras[inicio:fin]))
        if fin >= n:
            break
        # retroceder ~SOLAPE caracteres para el siguiente fragmento
        nuevo, retro = fin, 0
        while nuevo > inicio + 1 and retro < SOLAPE:
            nuevo -= 1
            retro += len(palabras[nuevo]) + 1
        inicio = nuevo
    return fragmentos


# --------------------------------------------------------------------------
# Indexacion
# --------------------------------------------------------------------------
def indexar_documento(con, doc, ocr: bool = False) -> str:
    """Indexa un documento y devuelve su nuevo estado.

    Con ocr=True, si la lectura falla (p. ej. Tesseract mal instalado) lanza
    la excepcion para que main() decida, en vez de marcar el documento.
    """
    ruta = db.BASE_DIR / doc["ruta_local"]
    if not ruta.exists():
        print(f"   ! no existe el archivo {doc['ruta_local']}")
        return db.ERROR

    try:
        paginas = extraer_paginas(ruta, ocr=ocr)
    except Exception as e:  # PDF danado, cifrado, OCR no disponible, etc.
        if ocr:
            raise
        print(f"   ! no se pudo leer {doc['ruta_local']}: {e}")
        return db.ERROR

    filas = []
    for numero, texto in paginas:
        for fragmento in dividir(texto):
            filas.append((doc["id"], numero, fragmento, normalizar(fragmento)))

    if sum(len(f[2]) for f in filas) < MIN_CARACTERES_TOTALES:
        if not ocr:
            con.execute("DELETE FROM fragmentos WHERE documento_id = ?", (doc["id"],))
        return db.SIN_TEXTO  # probablemente escaneado (solo imagen)

    con.execute("DELETE FROM fragmentos WHERE documento_id = ?", (doc["id"],))
    con.executemany(
        "INSERT INTO fragmentos (documento_id, pagina, texto, texto_normalizado) "
        "VALUES (?, ?, ?, ?)",
        filas,
    )
    return db.INDEXADO


def _seleccionar(con, args) -> list:
    if args.ocr:
        filas = con.execute(
            "SELECT id, nombre, ruta_local FROM documentos "
            "WHERE estado_indexacion = ? ORDER BY id",
            (db.SIN_TEXTO,),
        ).fetchall()
        if not args.todos:
            filas = [f for f in filas if PATRON_ACTAS.search(f["nombre"] + " " + f["ruta_local"])]
    else:
        filas = con.execute(
            "SELECT id, nombre, ruta_local FROM documentos "
            "WHERE estado_indexacion = ? ORDER BY id",
            (db.PENDIENTE,),
        ).fetchall()
    return filas[: args.limite] if args.limite else filas


def main() -> int:
    ap = argparse.ArgumentParser(description="Extrae e indexa el texto de los PDFs.")
    ap.add_argument("--todo", action="store_true", help="reindexar todos los documentos")
    ap.add_argument("--ocr", action="store_true", help="aplicar OCR a los documentos sin texto")
    ap.add_argument("--todos", action="store_true", help="con --ocr: no limitar a actas/sesiones")
    ap.add_argument("--limite", type=int, default=0, help="procesar como maximo N documentos")
    args = ap.parse_args()

    if args.ocr:
        configurar_tesseract()

    con = db.get_connection()
    if args.todo and not args.ocr:
        con.execute("UPDATE documentos SET estado_indexacion = ?", (db.PENDIENTE,))
        con.commit()

    pendientes = _seleccionar(con, args)
    if not pendientes:
        print(
            "No hay documentos sin texto que coincidan para OCR."
            if args.ocr
            else "No hay documentos pendientes de indexar."
        )
        return 0

    resumen = {db.INDEXADO: 0, db.SIN_TEXTO: 0, db.ERROR: 0}
    problemas = []
    fallos_seguidos = 0
    for i, doc in enumerate(pendientes, 1):
        inicio_t = time.perf_counter()
        print(f"[{i}/{len(pendientes)}] {doc['nombre']}", flush=True)
        try:
            estado = indexar_documento(con, doc, ocr=args.ocr)
        except Exception as e:  # solo ocurre con --ocr
            fallos_seguidos += 1
            print(f"   ! fallo el OCR: {e}")
            if fallos_seguidos >= 3:
                print(
                    "\nEl OCR fallo 3 veces seguidas; probablemente Tesseract o sus datos de "
                    "idioma no estan bien instalados. Los documentos siguen como sin_texto."
                )
                break
            continue
        fallos_seguidos = 0
        if args.ocr:
            print(f"   {time.perf_counter() - inicio_t:.1f} s")
        con.execute(
            "UPDATE documentos SET estado_indexacion = ? WHERE id = ?", (estado, doc["id"])
        )
        con.commit()
        resumen[estado] += 1
        if estado != db.INDEXADO:
            problemas.append((estado, doc["nombre"], doc["ruta_local"]))

    print(
        f"\nResumen: {resumen[db.INDEXADO]} indexados, "
        f"{resumen[db.SIN_TEXTO]} sin texto, {resumen[db.ERROR]} con error."
    )
    if problemas:
        print("\nPDFs que no se pudieron indexar:")
        for estado, nombre, ruta in problemas:
            etiqueta = "sin texto (posible escaneo)" if estado == db.SIN_TEXTO else "error"
            print(f"  - {nombre} [{etiqueta}] -> {ruta}")
        if not args.ocr and any(p[0] == db.SIN_TEXTO for p in problemas):
            print("\nPuedes leer los escaneos con OCR: python indexer.py --ocr")
    con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
