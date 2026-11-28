"""Aplicación Flask: buscador sobre el índice almacenado (nunca hace scraping).

Requiere que search.py defina:

    buscar(con, consulta) -> list[dict]

donde cada dict trae: nombre, url, pagina, fragmento, puntuacion (0 a 1).
Opcional, para resaltar la coincidencia: antes, coincidencia, despues.
"""

import time

from flask import Flask, render_template, request

import db
import search

app = Flask(__name__)


def _preparar(resultado) -> dict:
    """Copia el resultado y agrega el porcentaje que se muestra en pantalla."""
    r = dict(resultado)
    r["porcentaje"] = min(100, round(float(r["puntuacion"]) * 100))
    return r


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


if __name__ == "__main__":
    app.run(debug=True)
