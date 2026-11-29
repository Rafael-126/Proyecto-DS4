# Buscador de Actas

Sistema en Python que recopila actas en PDF publicadas en sitios web, indexa su contenido y permite consultarlo desde un buscador web hecho con Flask. La búsqueda tolera pequeños errores de escritura gracias a la similitud de Levenshtein.

Proyecto final · Universidad de Sonora · Ingeniería en Sistemas

## Integrantes

| Nombre completo | Usuario de GitHub | Módulos principales |
|---|---|---|
| Rafael Justiniani Uriarte | [@Rafael-126](https://github.com/Rafael-126) | Pruebas y administración del repositorio de GitHub |
| Miguel Angel Arvayo Gracia | [@MIKE06-GR](https://github.com/MIKE06-GR) | Backend |
| Mario Alexis Garcia Rodriguez | [@MarioAl3xis](https://github.com/MarioAl3xis) | Frontend |

## Descripción

Flujo del sistema: **registro de URLs → descarga de PDFs → indexación → búsqueda y resultados**

- **Scraping** (`scraper.py`): parte de las URLs registradas en `config/urls.json` (por defecto, la página de actas de la Facultad Interdisciplinaria de Ingeniería: `https://fi-ing.unison.mx/actas/`), sigue los enlaces necesarios hasta encontrar PDFs y los descarga.
- **Indexación** (`indexer.py`): extrae el texto de cada PDF con PyMuPDF, lo divide en fragmentos y lo guarda en SQLite junto con su nombre original y su URL.
- **Búsqueda** (`app.py` + `search.py`): la aplicación Flask compara la consulta contra el índice almacenado y muestra los resultados ordenados por similitud. Las búsquedas nunca ejecutan el scraping.

## Estructura del repositorio

```
buscador-actas/
├── app.py            # Aplicación Flask
├── scraper.py        # Recorrido de enlaces y descarga de PDFs
├── indexer.py        # Extracción de texto e indexación
├── search.py         # Normalización y similitud (Levenshtein)
├── db.py             # Conexión y esquema SQLite
├── config/
│   └── urls.json     # URLs registradas para escanear
├── downloads/        # PDFs descargados (se crea sola)
├── data/
│   └── actas.db      # Base de datos SQLite (se crea sola)
├── templates/        # Plantillas HTML (base.html, index.html)
├── static/
│   └── style.css     # Estilos de la interfaz
├── requirements.txt
└── README.md
```

## Instalación

Requisitos: Python 3.10 o superior.

```bash
git clone <URL-DEL-REPOSITORIO>
cd <carpeta-del-repositorio>

python -m venv venv
# Windows:
venv\Scripts\activate
# Linux / macOS:
source venv/bin/activate

pip install -r requirements.txt
```

## Uso

### 1. Descargar actas

```bash
python scraper.py run
```

Recorre todas las URLs registradas, descarga los PDFs nuevos y muestra un resumen (descargados, ya existentes, fallidos).

### 2. Indexar

```bash
python indexer.py
```

Extrae el texto de los PDFs que aún no están indexados. Al final muestra un resumen (indexados, sin texto, con error) y lista los PDFs de los que no se pudo extraer texto. Con `python indexer.py --todo` se vuelven a indexar todos los documentos.

### 3. Buscar

```bash
python app.py
```

Abre http://127.0.0.1:5000 en el navegador, escribe la consulta y presiona **Buscar**. La interfaz carga Bootstrap desde un CDN, por lo que necesita conexión a internet para verse con todos sus estilos.

### Actualizar (nuevas actas publicadas)

Basta con repetir los pasos 1 y 2. Solo se descargan e indexan los documentos nuevos.

```bash
python scraper.py run
python indexer.py
```

### Agregar nuevas URLs

Sin modificar el código:

```bash
python scraper.py add-url "https://ejemplo.com/pagina-de-actas"
python scraper.py list-urls
python scraper.py run
python indexer.py
```

Las URLs quedan guardadas en `config/urls.json` y se reutilizan en ejecuciones posteriores. Si la URL ya estaba registrada o no empieza con `http://` o `https://`, el programa lo avisa y no la agrega.

## Almacenamiento y control de archivos

- **PDFs:** se guardan en `downloads/`.
- **Base de datos** (`data/actas.db`, SQLite), con dos tablas:
  - `documentos`: URL original (única), texto del enlace (nombre del acta), ruta local, hash SHA-256 del contenido, fecha de descarga (UTC) y estado de indexación (`pendiente`, `indexado`, `sin_texto` o `error`).
  - `fragmentos`: documento, número de página, texto original y texto normalizado.
- **Sin duplicados:** la URL del PDF es clave única. Antes de descargar se consulta la tabla y se verifica que el archivo exista en disco; si el registro existe pero el archivo falta, se vuelve a descargar y el documento queda como `pendiente` para indexarse de nuevo.
- **Nombres repetidos:** los archivos se guardan como `<hash-corto-de-URL>_<nombre>.pdf`, de modo que dos documentos distintos con el mismo nombre no se sobrescriben.
- **Descargas seguras:** cada PDF se descarga primero a un archivo temporal (`.part`) y solo se guarda si empieza con la firma `%PDF`; si la descarga falla, el temporal se elimina.
- **Indexación incremental:** solo se procesan los documentos con estado `pendiente`.
- **PDFs sin texto** (por ejemplo, escaneados): se marcan con estado `sin_texto` y se listan al terminar la indexación.

## Control del recorrido

Parámetros al inicio de `scraper.py`:

- **Profundidad máxima de enlaces:** 3 niveles desde la URL inicial (`MAX_PROFUNDIDAD`).
- **Máximo de páginas por URL registrada:** 300 (`MAX_PAGINAS_POR_URL`).
- **Pausa entre solicitudes:** 1 segundo (`PAUSA`).
- **Tiempo máximo por solicitud:** 30 segundos (`TIMEOUT`), con hasta 3 reintentos ante errores temporales (códigos 429, 500, 502, 503 y 504).
- **Conjunto de URLs visitadas** para evitar ciclos.
- **Solo se siguen enlaces del mismo dominio** de la URL inicial y relacionados con actas: aquellos cuya ruta o texto contiene alguna de las palabras clave `acta`, `acuerdo`, `sesion`, `consejo` o `historial` (sin distinguir acentos ni mayúsculas), además de las páginas de un solo año, como `/2018-3/`.
- Errores de conexión, enlaces rotos y descargas fallidas se registran y el proceso continúa.

## Criterio de similitud y ordenamiento

- **Normalización:** tanto la consulta como los fragmentos se pasan a minúsculas, sin acentos y con espacios colapsados.
- **Fragmentos:** el indexador divide cada página en fragmentos de hasta 1,200 caracteres, con un traslape de 200 caracteres entre fragmentos contiguos.
- **Comparación:** cada fragmento normalizado se recorre con una ventana deslizante de N palabras, donde N es el número de palabras de la consulta (con variantes de ±1). Cada ventana se compara con la consulta usando `Levenshtein.ratio()`, que devuelve un valor entre 0 y 1.
- **Relevancia:** la puntuación de un fragmento es la mejor ratio obtenida entre sus ventanas. Si la consulta aparece tal cual dentro del texto, la puntuación es 1.0.
- **Umbral:** se descartan los fragmentos con puntuación menor a 0.75 (`UMBRAL` en `search.py`).
- **Orden:** de mayor a menor puntuación. A igualdad, primero el fragmento más corto.
- **Sin repetidos:** como los fragmentos se traslapan, una misma coincidencia podría aparecer dos veces; se muestra un solo resultado por página de cada documento (el de mayor puntuación). Se devuelven como máximo 50 resultados.
- **Presentación:** se muestra el texto original alrededor de la mejor ventana (15 palabras de contexto a cada lado), con la coincidencia resaltada y la puntuación en porcentaje.
- **Casos especiales:** la consulta vacía muestra un mensaje pidiendo escribir algo, y si no hay coincidencias sobre el umbral se informa claramente.

## Resultados mostrados

Para cada coincidencia:

- Nombre original del acta (texto del enlace de origen).
- Número de página y fragmento con contexto, con la coincidencia resaltada.
- Enlace a la URL original del PDF.
- Indicador de similitud (porcentaje).

## Limitaciones conocidas

- **Los PDFs escaneados (solo imagen) no se pueden indexar sin OCR.** En nuestra prueba con la página de actas de la Facultad, 313 de 801 PDFs (alrededor del 39 %) quedaron como `sin_texto`, por lo que esas actas no aparecen en las búsquedas.
- La búsqueda compara contra todos los fragmentos, así que con un índice muy grande puede volverse lenta.
- No se interpretan sinónimos: solo se toleran variaciones de escritura.
- La comparación es contigua: una consulta de varias palabras solo coincide si las palabras aparecen juntas y en ese orden (con tolerancia de ±1 palabra).
- El scraper solo encuentra PDFs enlazados con `<a href="...pdf">` en HTML estático; no ejecuta JavaScript.
- El filtro de palabras clave puede dejar fuera páginas relevantes de otros sitios cuyos enlaces no usen esos términos (se ajustan en `PALABRAS_CLAVE`).
- Si el mismo PDF se publica bajo dos URLs distintas, se guarda dos veces (la unicidad se controla por URL, no por contenido).
- Con la pausa de 1 segundo entre solicitudes, la primera descarga completa de un sitio grande tarda varios minutos.

## Extras implementados

- Interfaz con Bootstrap y estilos propios (paleta blanco, amarillo y azul), diseño adaptable a móviles, coincidencias resaltadas y mensajes claros.
- Reintentos automáticos ante errores temporales del servidor.
- Opción `--todo` para reindexar todos los documentos.

## Dependencias

Listadas en `requirements.txt`:

- `requests` y `beautifulsoup4`: descarga y análisis de páginas web.
- `PyMuPDF`: extracción de texto de los PDFs.
- `Flask`: aplicación web.
- `Levenshtein`: similitud entre textos.