# Editor PDF

Editor de PDF para uso personal. Funciona en el navegador, pero el programa y los archivos permanecen en su equipo: el servidor solo escucha en `127.0.0.1` y no envía documentos a internet.

## Aplicación de Windows

`EditorPDF-Instalador.exe` instala el programa solo para su usuario, sin permisos de administrador y sin necesidad de Python. GitHub lo construye con cada cambio de esta carpeta: pestaña **Actions → Editor PDF para Windows →** última ejecución **→ Artifacts**. Hay que iniciar sesión en GitHub para descargarlo.

El instalador no tiene firma de código, así que Windows puede mostrar un aviso: **Más información → Ejecutar de todas formas**. Para actualizar, ejecute el instalador nuevo encima del anterior. Imprimir abre el documento en el navegador predeterminado.

Si el programa no inicia, el detalle queda en `%LOCALAPPDATA%\EditorPDF\error.txt`.

## Usarlo en el navegador, sin instalador

1. Instale [Python 3.10 o superior](https://www.python.org/downloads/).
2. En Windows, haga doble clic en `iniciar.bat`. En macOS o Linux, ejecute `./iniciar.sh`.

La primera vez descarga las dependencias; después abre directamente. Use Chrome o Edge para que **Guardar** escriba sobre el archivo original; en otros navegadores se descarga una copia. Para salir, cierre la ventana de la consola.

Dos programas opcionales habilitan funciones adicionales:

| Programa | Habilita |
| --- | --- |
| [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki) con el idioma español | Reconocimiento de texto (OCR) |
| [LibreOffice](https://www.libreoffice.org/) | Abrir y combinar archivos de Word, Excel y PowerPoint |

## Funciones

| Grupo | Incluye |
| --- | --- |
| Editar | Corregir, mover y borrar texto e imágenes; buscar y reemplazar; encabezados, pies, numeración Bates, marcas de agua, fondos y enlaces |
| Comentar | Notas, resaltado, subrayado, tachado, cuadros de texto, dibujo, formas, sellos y medición |
| Páginas | Reordenar, girar, eliminar, duplicar, insertar, extraer, dividir y recortar |
| Combinar y comparar | Unir PDF, imágenes, texto y Office; comparar el texto de dos versiones |
| Formularios | Crear y llenar campos, exportar los datos, acoplar |
| Firmar | Firma manuscrita, firma digital con certificado `.p12`/`.pfx`, validación de integridad |
| Proteger | Cifrado AES-256, permisos, censura definitiva y eliminación de información oculta |
| Convertir | A Word, Excel, PowerPoint, PNG, JPG, texto y HTML |
| Escaneo y tamaño | OCR, compresión y propiedades del documento |

## Límites conocidos

- **Edición de texto por renglones.** El párrafo no se reacomoda al cambiar el largo de una línea. Si la fuente original no contiene los caracteres nuevos, se usa Helvetica, Times o Courier.
- **Firma digital sin estampa cronológica** ni consulta de revocación. El certificado creado aquí es autofirmado y otros programas mostrarán el emisor como no verificado.
- **Conversiones.** Concilie las cifras exportadas a Excel contra el PDF. PowerPoint recibe cada página como imagen.
- **Censura.** La búsqueda por patrón puede omitir datos: revise las marcas antes de aplicarlas y el resultado después.
- **No incluye** PDF/A ni preimpresión, etiquetado de accesibilidad, botones de opción nuevos en formularios, edición de JavaScript, 3D o multimedia, ni los servicios en la nube de Acrobat (envío a firma, revisión compartida, asistente de IA).

## Desarrollo

`motor.py` contiene las operaciones sobre el PDF, `conversion.py` la exportación, el cifrado y las firmas, `app.py` el servidor, `escritorio.py` la ventana de Windows, `windows/` el empaquetado y `static/` la interfaz. Pruebas:

```sh
.venv/bin/python -m pip install pytest httpx
.venv/bin/python -m pytest tests
```

PyMuPDF se distribuye bajo AGPL. El uso personal no exige nada adicional; si entrega el programa a terceros o lo ofrece como servicio, revise antes esa licencia.
