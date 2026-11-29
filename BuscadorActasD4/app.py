"""Aplicación Flask del Buscador de Actas.

Páginas:
  /          búsqueda sobre el índice almacenado (nunca hace scraping)
  /fuentes   URLs registradas, escaneo manual y registro de PDFs descargados

Requiere que search.py defina:

    buscar(con, consulta) -> list[dict]

donde cada dict trae: nombre, url, pagina, fragmento, puntuacion (0 a 1).
Opcional, para resaltar la coincidencia: antes, coincidencia, despues.
"""

import math
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, abort, redirect, render_template, request, send_file, url_for

import db
import scraper
import search

app = Flask(__name__)

DESCARGAS = db.BASE_DIR / "downloads"
LOG_ESCANEO = db.BASE_DIR / "data" / "ultimo_escaneo.log"
POR_PAGINA = 25
ESTADOS = [db.INDEXADO, db.SIN_TEXTO, db.PENDIENTE, db.ERROR]
TIPOS_MENSAJE = {"ok", "info", "aviso", "error"}

# Estado del escaneo en segundo plano (solo uno a la vez)
_trabajo = {"corriendo": False, "inicio": None, "fin": None, "exito": None}
_candado = threading.Lock()


# ---------------------------------------------------------------- utilidades
def _preparar(resultado) -> dict:
    """Copia el resultado y agrega el porcentaje que se muestra en pantalla."""
    r = dict(resultado)
    r["porcentaje"] = min(100, round(float(r["puntuacion"]) * 100))
    return r


def _redirigir_fuentes(mensaje: str, tipo: str):
    return redirect(url_for("fuentes", msg=mensaje, tipo=tipo))


# ---------------------------------------------------------------- búsqueda
@app.route("/")
def index():
    q = request.args.get("q")  # None = primera visita; "" = envió el formulario vacío
    con = db.get_connection()
    try:
        total = con.execute(
            "SELECT COUNT(*) FROM documentos WHERE estado_indexacion = ?",
            (db.INDEXADO,),
        ).fetchone()[0]

        resultados, segundos, vacia = [], None, False
        if q is not None:
            if not q.strip():
                vacia = True
            elif total:
                inicio = time.perf_counter()
                resultados = [_preparar(r) for r in search.buscar(con, q)]
                segundos = round(time.perf_counter() - inicio, 2)
    finally:
        con.close()

    return render_template(
        "index.html",
        q=q or "",
        consultado=q is not None,
        vacia=vacia,
        resultados=resultados,
        segundos=segundos,
        total=total,
    )


# ---------------------------------------------------------------- escaneo
def _escanear():
    """Ejecuta scraper.py run y luego indexer.py (los mismos comandos de la terminal)."""
    entorno = dict(os.environ, PYTHONIOENCODING="utf-8")
    exito = True
    try:
        LOG_ESCANEO.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_ESCANEO, "w", encoding="utf-8") as log:
            for comando in (["scraper.py", "run"], ["indexer.py"]):
                log.write(f"\n$ python {' '.join(comando)}\n")
                log.flush()
                r = subprocess.run(
                    [sys.executable, *comando],
                    cwd=db.BASE_DIR,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env=entorno,
                )
                if r.returncode != 0:
                    exito = False
                    break
    except Exception:
        exito = False
    finally:
        with _candado:
            _trabajo.update(corriendo=False, fin=datetime.now(), exito=exito)


@app.post("/fuentes/agregar")
def agregar_url():
    url = request.form.get("url", "").strip()
    partes = urlparse(url)
    if partes.scheme not in ("http", "https") or not partes.netloc:
        return _redirigir_fuentes(
            "URL inválida: debe empezar con http:// o https:// e incluir el sitio.", "error"
        )
    urls = scraper.cargar_urls()
    if url in urls:
        return _redirigir_fuentes("Esa URL ya estaba registrada.", "aviso")
    urls.append(url)
    scraper.guardar_urls(urls)
    return _redirigir_fuentes(
        "URL agregada. Presiona «Descargar e indexar» para incorporar sus documentos.", "ok"
    )


@app.post("/fuentes/escanear")
def escanear():
    if not scraper.cargar_urls():
        return _redirigir_fuentes("Primero registra al menos una URL.", "aviso")
    with _candado:
        if _trabajo["corriendo"]:
            return _redirigir_fuentes("Ya hay un escaneo en curso.", "aviso")
        _trabajo.update(corriendo=True, inicio=datetime.now(), fin=None, exito=None)
    threading.Thread(target=_escanear, daemon=True).start()
    return _redirigir_fuentes("Escaneo iniciado. Esta página se actualiza sola.", "info")


# ---------------------------------------------------------------- fuentes y registro
@app.get("/fuentes")
def fuentes():
    filtro = request.args.get("estado")
    if filtro not in ESTADOS:
        filtro = None
    pagina = max(1, request.args.get("pagina", 1, type=int))
    mensaje = request.args.get("msg")
    tipo = request.args.get("tipo") if request.args.get("tipo") in TIPOS_MENSAJE else "info"

    con = db.get_connection()
    try:
        docs = con.execute(
            "SELECT id, nombre, url, ruta_local, estado_indexacion, fecha_descarga "
            "FROM documentos ORDER BY id DESC"
        ).fetchall()
    finally:
        con.close()

    # Consistencia entre el registro (SQLite) y la carpeta downloads/
    en_disco = {d["id"]: (db.BASE_DIR / d["ruta_local"]).is_file() for d in docs}
    registrados = {Path(d["ruta_local"]).name for d in docs}
    huerfanos = (
        sum(1 for p in DESCARGAS.glob("*.pdf") if p.name not in registrados)
        if DESCARGAS.is_dir()
        else 0
    )
    faltantes = sum(1 for ok in en_disco.values() if not ok)
    conteo = {e: sum(1 for d in docs if d["estado_indexacion"] == e) for e in ESTADOS}

    visibles = [d for d in docs if filtro is None or d["estado_indexacion"] == filtro]
    total_paginas = max(1, math.ceil(len(visibles) / POR_PAGINA))
    pagina = min(pagina, total_paginas)
    filas = visibles[(pagina - 1) * POR_PAGINA : pagina * POR_PAGINA]

    with _candado:
        trabajo = dict(_trabajo)
    log = ""
    if LOG_ESCANEO.is_file():
        lineas = LOG_ESCANEO.read_text(encoding="utf-8", errors="replace").splitlines()
        log = "\n".join(lineas[-30:])

    return render_template(
        "fuentes.html",
        urls=scraper.cargar_urls(),
        mensaje=mensaje,
        tipo=tipo,
        trabajo=trabajo,
        log=log,
        registrados=len(docs),
        conteo=conteo,
        faltantes=faltantes,
        huerfanos=huerfanos,
        filas=filas,
        en_disco=en_disco,
        filtro=filtro,
        pagina=pagina,
        total_paginas=total_paginas,
        total=conteo[db.INDEXADO],
    )


@app.get("/documentos/<int:doc_id>/pdf")
def pdf_local(doc_id: int):
    """Abre la copia local de un PDF registrado."""
    con = db.get_connection()
    try:
        fila = con.execute(
            "SELECT ruta_local FROM documentos WHERE id = ?", (doc_id,)
        ).fetchone()
    finally:
        con.close()
    if fila is None:
        abort(404)
    ruta = (db.BASE_DIR / fila["ruta_local"]).resolve()
    if DESCARGAS.resolve() not in ruta.parents or not ruta.is_file():
        abort(404)
    return send_file(ruta, mimetype="application/pdf")


if __name__ == "__main__":
    app.run(debug=True)
