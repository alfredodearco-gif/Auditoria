"""Servidor local del editor. Uso: python app.py [archivo.pdf ...]"""

from __future__ import annotations

import argparse
import inspect
import logging
import threading
import uuid
import webbrowser
from pathlib import Path
from urllib.parse import quote

import pymupdf
import uvicorn
from fastapi import Body, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

import conversion
import motor
from motor import ErrorPDF, b64

pymupdf.TOOLS.mupdf_display_errors(False)
logging.getLogger("pyhanko").setLevel(logging.CRITICAL)
logging.getLogger("pyhanko_certvalidator").setLevel(logging.CRITICAL)
AQUI = Path(__file__).parent
CANDADO = threading.RLock()  # MuPDF no admite uso concurrente
MAX_HISTORIAL, MAX_BYTES = 40, 600_000_000
HOSTS = {"127.0.0.1", "localhost"}


class Firmado(Exception):
    pass


class Sesion:
    def __init__(self, nombre, datos, clave=None):
        self.id, self.nombre, self.version = uuid.uuid4().hex, nombre, 0
        self.proteccion, self.solo_lectura, self.aviso = None, False, None
        self.atras, self.adelante, self.guardada = [], [], 0
        try:
            doc = pymupdf.open(stream=datos, filetype="pdf")
        except Exception as e:
            raise ErrorPDF(f"{nombre} no es un PDF válido o está dañado.") from e
        # Se lee una sola vez: consultarlo tras authenticate() reinicia la clave en MuPDF
        # y las cadenas del archivo salen corruptas al descifrar.
        pide_clave = doc.needs_pass
        if pide_clave:
            nivel = doc.authenticate(clave or "")
            if not nivel:
                raise ErrorPDF("CLAVE" if clave is None else "CLAVE_MAL")
        else:
            # Cifrado sin clave de apertura: solo la del propietario levanta las restricciones.
            nivel = doc.authenticate(clave) if clave else 0
        cifrado = pide_clave or doc.metadata.get("encryption")
        if cifrado:
            propietario = bool(nivel & 4)
            self.solo_lectura = not propietario and not doc.permissions & pymupdf.PDF_PERM_MODIFY
            self.proteccion = {"apertura": (clave or "") if pide_clave else "", "propietario": clave or uuid.uuid4().hex,
                               "permisos": doc.permissions if not propietario else conversion.permisos(conversion.PERMISOS)}
            if conversion.tiene_firmas(datos) and not self.solo_lectura:
                self.aviso = "El archivo está cifrado y firmado: al guardarlo desde aquí la firma dejará de ser válida."
            self.original = datos
            datos = doc.tobytes(garbage=1, encryption=pymupdf.PDF_ENCRYPT_NONE)
        if doc.page_count == 0:
            raise ErrorPDF("El PDF no tiene páginas.")
        self._poner(datos)

    def _poner(self, datos, firmado=None):
        self.datos = datos
        self.base = motor.hornear(datos)  # mismo aspecto, sin rotación: sobre esto se edita
        self.vista = pymupdf.open(stream=self.base)
        self.firmado = conversion.tiene_firmas(datos) if firmado is None else firmado

    def cambiar(self, datos, proteccion="igual", firmado=False):
        """Una edición invalida las firmas previas, por eso el documento deja de tratarse como firmado."""
        previo = (self.datos, self.proteccion, self.version, self.firmado)
        self._poner(datos, firmado)
        self.atras.append(previo)
        self.adelante.clear()
        if proteccion != "igual":
            self.proteccion = proteccion
        while len(self.atras) > MAX_HISTORIAL or (len(self.atras) > 1 and sum(len(a[0]) for a in self.atras) > MAX_BYTES):
            self.atras.pop(0)
        self._nueva_version()

    _contador = 0

    def _nueva_version(self):
        self._contador += 1
        self.version = self._contador

    def mover_historial(self, desde, hacia):
        if desde:
            hacia.append((self.datos, self.proteccion, self.version, self.firmado))
            datos, self.proteccion, self.version, firmado = desde.pop()
            self._poner(datos, firmado)

    def exigir_edicion(self):
        if self.solo_lectura:
            raise ErrorPDF("El autor restringió la edición. Ábralo con la contraseña de propietario para modificarlo.")

    def salida(self):
        if self.solo_lectura:
            return self.original
        return conversion.cifrar(self.datos, self.proteccion) if self.proteccion else self.datos

    def info(self):
        v = self.vista
        return {"id": self.id, "nombre": self.nombre, "version": self.version, "paginas": [
                    [round(p.rect.width, 2), round(p.rect.height, 2)] for p in v],
                "marcadores": v.get_toc(), "adjuntos": v.embfile_names(),
                "metadatos": {k: v.metadata.get(k) or "" for k in ("title", "author", "subject", "keywords", "creator", "producer")},
                "deshacer": bool(self.atras), "rehacer": bool(self.adelante), "firmado": self.firmado,
                "protegido": bool(self.proteccion), "solo_lectura": self.solo_lectura, "aviso": self.aviso,
                "sin_guardar": self.version != self.guardada, "bytes": len(self.datos)}


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
SESIONES: dict[str, Sesion] = {}


@app.middleware("http")
async def proteger(request: Request, call_next):
    # Host fijo contra DNS rebinding; cabecera propia para que otra web no pueda enviar órdenes.
    if (request.url.hostname or "") not in HOSTS:
        return JSONResponse({"error": "Host no permitido"}, 403)
    if request.method != "GET" and request.headers.get("x-editor-pdf") != "1":
        return JSONResponse({"error": "Solicitud no permitida"}, 403)
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["X-Frame-Options"] = "SAMEORIGIN"
    if "cache-control" not in r.headers:
        r.headers["Cache-Control"] = "no-cache"
    return r


@app.exception_handler(ErrorPDF)
async def _error(_r, e):
    return JSONResponse({"error": str(e)}, 400)


@app.exception_handler(Firmado)
async def _firmado(_r, _e):
    return JSONResponse({"error": "FIRMADO"}, 409)


@app.exception_handler(Exception)
async def _inesperado(_r, e):
    return JSONResponse({"error": f"Error interno: {type(e).__name__}: {e}"[:400]}, 500)


def sesion(i) -> Sesion:
    if i not in SESIONES:
        raise ErrorPDF("El documento ya no está abierto.")
    return SESIONES[i]


def descarga(nombre, datos):
    return Response(datos, media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(nombre)}", "Cache-Control": "no-store"})


def abrir(nombre, datos, clave=None):
    base = Path(nombre).stem or "documento"
    s = Sesion(base, motor.a_pdf(datos, nombre), clave)
    SESIONES[s.id] = s
    return s


@app.get("/api/estado")
def estado():
    with CANDADO:
        return {"documentos": [s.info() for s in SESIONES.values()], **CAPACIDADES}


@app.post("/api/abrir")
def api_abrir(nombre: str = Body(), archivo: str = Body(), clave: str | None = Body(None)):
    with CANDADO:
        return abrir(nombre, b64(archivo), clave).info()


@app.post("/api/nuevo")
def api_nuevo(ancho: float = Body(612), alto: float = Body(792)):
    with CANDADO:
        d = pymupdf.open()
        d.new_page(width=ancho, height=alto)
        return abrir("Sin título.pdf", d.tobytes()).info()


@app.post("/api/combinar")
def api_combinar(archivos: list[dict] = Body(embed=True)):
    if not archivos:
        raise ErrorPDF("Elija al menos un archivo.")
    with CANDADO:
        out, toc = pymupdf.open(), []
        for a in archivos:
            try:
                d = pymupdf.open(stream=motor.a_pdf(b64(a["archivo"]), a["nombre"]), filetype="pdf")
            except ErrorPDF:
                raise
            except Exception as e:
                raise ErrorPDF(f"{a['nombre']} no se pudo leer.") from e
            if d.needs_pass:
                raise ErrorPDF(f"{a['nombre']} tiene contraseña. Quítela antes de combinar.")
            if d.metadata.get("encryption") and not d.permissions & pymupdf.PDF_PERM_ASSEMBLE:
                raise ErrorPDF(f"El autor de {a['nombre']} no permite combinarlo.")
            base = out.page_count
            toc.append([1, Path(a["nombre"]).stem, base + 1])
            toc += [[n + 1, t, p + base] for n, t, p, *_ in d.get_toc() if p > 0]
            out.insert_pdf(d)
        out.set_toc(toc)
        return abrir("Combinado.pdf", out.tobytes(garbage=3, deflate=True)).info()


@app.post("/api/comparar")
def api_comparar(a: str = Body(), b: str = Body()):
    with CANDADO:
        sa, sb = sesion(a), sesion(b)
        datos, cambios = conversion.comparar(sa.datos, sb.datos)
        s = abrir(f"Comparación {sa.nombre} - {sb.nombre}.pdf", datos)
        return {"info": s.info(), "cambios": cambios}


@app.post("/api/certificado")
def api_certificado(nombre: str = Body(), correo: str = Body(""), clave: str = Body()):
    return descarga("certificado.p12", conversion.crear_certificado(nombre, correo, clave))


@app.post("/api/doc/{i}/cerrar")
def api_cerrar(i: str):
    with CANDADO:
        SESIONES.pop(i, None)
    return {}


@app.get("/api/doc/{i}/pagina/{n}")
def api_imagen(i: str, n: int, z: float = 1, v: int = 0):
    with CANDADO:
        s = sesion(i)
        if not 0 <= n < s.vista.page_count:
            raise ErrorPDF("La página no existe.")
        p = s.vista[n]
        z = min(max(z, .05), 8, (40_000_000 / max(p.rect.get_area(), 1)) ** .5)
        png = p.get_pixmap(matrix=pymupdf.Matrix(z, z)).tobytes("png")
        # Solo se guarda en caché si la imagen corresponde a la versión pedida.
        cache = "private, max-age=3600" if v == s.version else "no-store"
    return Response(png, media_type="image/png", headers={"Cache-Control": cache})


@app.get("/api/doc/{i}/contenido/{n}")
def api_contenido(i: str, n: int):
    """Palabras, objetos, comentarios, campos y enlaces de una página."""
    with CANDADO:
        s = sesion(i)
        if not 0 <= n < s.vista.page_count:
            raise ErrorPDF("La página no existe.")
        p = s.vista[n]
        return {"palabras": [[round(v, 2) for v in w[:4]] + [w[4], w[5], w[6]] for w in p.get_text("words", sort=False)],
                "objetos": motor.objetos(p), "comentarios": motor.comentarios(p), "campos": motor.campos(p),
                "enlaces": [{"bbox": list(l["from"]), "uri": l.get("uri"), "destino": l.get("page")} for l in p.get_links()]}


@app.get("/api/doc/{i}/comentarios")
def api_comentarios(i: str):
    with CANDADO:
        return [{"pagina": p.number, **c} for p in sesion(i).vista for c in motor.comentarios(p)]


@app.get("/api/doc/{i}/buscar")
def api_buscar(i: str, q: str):
    with CANDADO:
        out = []
        for p in sesion(i).vista:
            for r in motor.buscar(p, q):
                ctx = " ".join(p.get_textbox(pymupdf.Rect(0, r[1], p.rect.width, r[3])).split())
                out.append({"pagina": p.number, "bbox": r, "contexto": ctx[:160]})
        return out


@app.get("/api/doc/{i}/firmas")
def api_firmas(i: str):
    with CANDADO:
        s = sesion(i)
        return conversion.validar_firmas(s.original if s.solo_lectura else s.datos)


@app.get("/api/doc/{i}/adjunto")
def api_adjunto(i: str, nombre: str):
    with CANDADO:
        s = sesion(i)
        if nombre not in s.vista.embfile_names():
            raise ErrorPDF("El adjunto no existe.")
        return descarga(Path(nombre).name, s.vista.embfile_get(nombre))


@app.get("/api/doc/{i}/ver.pdf")
def api_ver(i: str):
    """PDF en línea, para imprimir con el visor del navegador."""
    with CANDADO:
        s = sesion(i)
        if s.solo_lectura and not s.proteccion["permisos"] & pymupdf.PDF_PERM_PRINT:
            raise ErrorPDF("El autor no permite imprimir este documento.")
        return Response(s.original if s.solo_lectura else s.datos, media_type="application/pdf", headers={"Cache-Control": "no-store"})


@app.post("/api/doc/{i}/guardar")
def api_guardar(i: str):
    with CANDADO:
        s = sesion(i)
        r = descarga(s.nombre + ".pdf", s.salida())
        r.headers["X-Version"] = str(s.version)
        return r


@app.post("/api/doc/{i}/guardado")
def api_guardado(i: str, version: int = Body(embed=True)):
    """El navegador confirma que terminó de escribir el archivo."""
    with CANDADO:
        s = sesion(i)
        s.guardada = version
        return s.info()


@app.post("/api/doc/{i}/historial/{sentido}")
def api_historial(i: str, sentido: str):
    with CANDADO:
        s = sesion(i)
        if sentido == "deshacer":
            s.mover_historial(s.atras, s.adelante)
        else:
            s.mover_historial(s.adelante, s.atras)
        return s.info()


@app.post("/api/doc/{i}/op/{nombre}")
def api_op(i: str, nombre: str, request: Request, args: dict = Body()):
    f = motor.OPS.get(nombre)
    if not f:
        raise ErrorPDF("Operación desconocida.")
    try:
        inspect.signature(f).bind(None, **args)
    except TypeError as e:
        raise ErrorPDF(f"Parámetros incorrectos: {e}") from e
    with CANDADO:
        s = sesion(i)
        s.exigir_edicion()
        if s.firmado and request.headers.get("x-forzar") != "1":
            raise Firmado
        doc = pymupdf.open(stream=s.base)
        antes = len(s.datos)
        r = f(doc, **args) or {}
        # garbage=1 descarta lo eliminado; niveles mayores tardan segundos en archivos largos.
        opciones = dict(garbage=1, deflate=True)
        if nombre == "comprimir":
            opciones = dict(garbage=4, deflate=True, deflate_images=True, deflate_fonts=True, use_objstms=1)
        datos = doc.tobytes(**opciones)
        if nombre == "comprimir":
            if len(datos) >= antes:
                raise ErrorPDF("El archivo ya está optimizado: comprimirlo no reduce su tamaño.")
            r["mensaje"] = f"De {antes / 1024:,.0f} KB a {len(datos) / 1024:,.0f} KB (−{100 - 100 * len(datos) / antes:.0f} %)."
        s.cambiar(datos)
        return {"info": s.info(), **r}


@app.post("/api/doc/{i}/proteger")
def api_proteger(i: str, apertura: str = Body(""), propietario: str = Body(""), permisos: list[str] = Body([]),
                 quitar: bool = Body(False)):
    with CANDADO:
        s = sesion(i)
        s.exigir_edicion()
        if s.firmado:
            raise ErrorPDF("Cifrar un documento firmado invalida la firma. Protéjalo antes de firmarlo en otra herramienta.")
        if quitar:
            s.cambiar(s.datos, None)
        else:
            if not apertura and not propietario:
                raise ErrorPDF("Escriba al menos una contraseña.")
            if apertura and apertura == propietario:
                raise ErrorPDF("Use contraseñas distintas: con la misma, quien abra el archivo tendrá control total.")
            if any(p not in conversion.PERMISOS for p in permisos):
                raise ErrorPDF("Permiso desconocido.")
            s.cambiar(s.datos, {"apertura": apertura, "propietario": propietario or uuid.uuid4().hex,
                                "permisos": conversion.permisos(permisos)})
        return {"info": s.info()}


@app.post("/api/doc/{i}/firmar")
def api_firmar(i: str, certificado: str = Body(), clave: str = Body(), pagina_n: int = Body(), area: list[float] = Body(),
               motivo: str = Body(""), lugar: str = Body(""), imagen: str | None = Body(None)):
    with CANDADO:
        s = sesion(i)
        s.exigir_edicion()
        if s.proteccion:
            raise ErrorPDF("Quite la contraseña antes de firmar: este editor no firma archivos cifrados.")
        if not 0 <= pagina_n < s.vista.page_count:
            raise ErrorPDF("La página no existe.")
        s.cambiar(conversion.firmar(s.datos, b64(certificado), clave, pagina_n, motor.rect(area), motivo, lugar,
                                    b64(imagen) if imagen else None), firmado=True)
        return {"info": s.info(), "mensaje": "Documento firmado. Guárdelo sin más cambios para conservar la firma."}


@app.post("/api/doc/{i}/exportar")
def api_exportar(i: str, formato: str = Body(), paginas: list[int] | None = Body(None), ppp: int = Body(150),
                 numeros: str = Body("co"), modo: str = Body(""), valor: int = Body(1)):
    with CANDADO:
        s = sesion(i)
        if s.solo_lectura:
            raise ErrorPDF("El autor restringió este documento. Ábralo con la contraseña de propietario para exportarlo.")
        if formato == "dividir":
            return descarga(*conversion.dividir(s.datos, s.nombre, modo, valor))
        return descarga(*conversion.exportar(s.datos, formato, s.nombre, paginas, min(max(ppp, 36), 600), numeros))


@app.get("/")
def raiz():
    return FileResponse(AQUI / "static" / "index.html")


app.mount("/static", StaticFiles(directory=AQUI / "static"), name="static")
CAPACIDADES = conversion.capacidades()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("archivos", nargs="*")
    ap.add_argument("--puerto", type=int, default=8765)
    ap.add_argument("--sin-navegador", action="store_true")
    a = ap.parse_args()
    for ruta in a.archivos:
        try:
            abrir(Path(ruta).name, Path(ruta).read_bytes())
        except (ErrorPDF, OSError) as e:
            print(f"No se abrió {ruta}: {'requiere contraseña' if 'CLAVE' in str(e) else e}")
    url = f"http://127.0.0.1:{a.puerto}"
    print(f"Editor PDF en {url}  (Ctrl+C para cerrar)")
    if not a.sin_navegador:
        threading.Timer(1, webbrowser.open, [url]).start()
    uvicorn.run(app, host="127.0.0.1", port=a.puerto, log_level="warning")


if __name__ == "__main__":
    main()
