# PDF a Markdown

Convierte todos los PDF de una carpeta a Markdown compacto. Todo ocurre en tu Mac; los PDF no se suben ni se modifican.

## Uso

1. Haz doble clic en `convertir.command`.
2. La primera vez, elige la carpeta donde están tus PDF. Queda recordada.
3. Los resultados aparecen en la subcarpeta `markdown`, con un índice en `_INDICE.md`.

La primera vez necesita internet para instalar `pdfplumber` en `~/Library/Application Support/pdf-a-markdown`.
Si macOS bloquea el archivo, ve a Ajustes del Sistema → Privacidad y seguridad → Abrir igualmente.

Desde la Terminal, con `pdfplumber` instalado: `python3 convertir.py CARPETA`. Con `--todo` rehace también
los ya convertidos, y sobrescribe los cambios que hayas hecho en esos `.md`.

## Qué hace

- Marca los títulos, une los párrafos y respeta las dos columnas.
- Pasa las tablas a Markdown, tengan bordes completos o solo líneas horizontales.
- Quita encabezados, pies y números de página repetidos.
- Indica la página con `<!-- p. 3 -->`, para poder citar.

## Límites

- Las imágenes se sustituyen por `[imagen]`; se conserva su pie, pero no se describe el contenido.
- El texto que hay dentro de los gráficos puede aparecer suelto.
- Las fórmulas y las tablas sin ninguna línea salen como texto y pueden perder su forma.
- Las páginas escaneadas necesitan OCR; el índice avisa de cuáles son.

Comprueba con el PDF las cifras que vayas a citar.
