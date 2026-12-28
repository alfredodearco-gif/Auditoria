"""Exportación, comparación, cifrado y firma digital."""

from __future__ import annotations

import csv
import datetime as dt
import difflib
import io
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

import pikepdf
import pymupdf

from motor import ErrorPDF, campos, hornear, paginas_validas


def _programa(nombres, rutas):
    for n in nombres:
        if shutil.which(n):
            return shutil.which(n)
    return next((r for r in rutas if os.path.exists(r)), None)


def libreoffice():
    return _programa(["soffice", "libreoffice"], [
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice"])


def tesseract():
    ruta = _programa(["tesseract"], [
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
        "/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract"])
    if ruta:
        import pytesseract
        pytesseract.pytesseract.tesseract_cmd = ruta
    return ruta


def capacidades():
    idiomas = []
    if tesseract():
        import pytesseract
        idiomas = [i for i in pytesseract.get_languages() if i != "osd"]
    return {"office": bool(libreoffice()), "ocr": idiomas}


def office_a_pdf(datos, ext):
    exe = libreoffice()
    if not exe:
        raise ErrorPDF("Para convertir archivos de Office instale LibreOffice. Vea el README.")
    with tempfile.TemporaryDirectory() as d:
        entrada = Path(d) / f"documento.{ext}"
        entrada.write_bytes(datos)
        try:
            subprocess.run([exe, f"-env:UserInstallation={(Path(d) / 'perfil').as_uri()}", "--headless",
                            "--convert-to", "pdf", "--outdir", d, str(entrada)],
                           check=True, capture_output=True, timeout=180)
        except (subprocess.SubprocessError, OSError) as e:
            raise ErrorPDF("LibreOffice no pudo convertir el archivo.") from e
        salida = entrada.with_suffix(".pdf")
        if not salida.exists():
            raise ErrorPDF("LibreOffice no pudo convertir el archivo.")
        return salida.read_bytes()


# ---------------------------------------------------------------- exportar

NUMERO = {
    "co": re.compile(r"^\(?-?\$?\s*-?(\d{1,3}(\.\d{3})+|\d{1,15})(,\d+)?\)?$"),
    "us": re.compile(r"^\(?-?\$?\s*-?(\d{1,3}(,\d{3})+|\d{1,15})(\.\d+)?\)?$"),
}


def a_numero(t, formato):
    """Convierte solo cifras inequívocas. NIT, códigos con cero inicial y demás quedan como texto."""
    s = (t or "").strip()
    if formato not in NUMERO or not NUMERO[formato].match(s) or s.startswith("(") != s.endswith(")"):
        return t
    negativo = "-" in s or s.startswith("(")
    n = re.sub(r"[()\-$\s]", "", s)
    if re.match(r"0\d", n):
        return t
    n = n.replace(".", "").replace(",", ".") if formato == "co" else n.replace(",", "")
    v = float(n) if "." in n else int(n)
    return -v if negativo else v


def _filas_por_posicion(page):
    """Sin tablas trazadas: renglones por altura y columnas por separación horizontal."""
    filas = {}
    for x0, y0, x1, y1, t, *_ in page.get_text("words"):
        clave = next((k for k in filas if abs(k - (y0 + y1) / 2) < (y1 - y0) * .4), (y0 + y1) / 2)
        filas.setdefault(clave, []).append((x0, x1, t, y1 - y0))
    for k in sorted(filas):
        celdas, fin = [], None
        for x0, x1, t, h in sorted(filas[k]):
            if fin is not None and x0 - fin < h * .8:
                celdas[-1] += " " + t
            else:
                celdas.append(t)
            fin = x1
        yield celdas


def _xlsx(doc, paginas, formato):
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    wb = Workbook()
    wb.remove(wb.active)
    for n in paginas:
        page = doc[n]
        tablas = [t.extract() for t in page.find_tables().tables]
        origen = tablas or [list(_filas_por_posicion(page))]
        for i, filas in enumerate(origen, 1):
            if not any(filas):
                continue
            ws = wb.create_sheet(f"Pag {n + 1}" + (f" tabla {i}" if tablas else ""))
            # find_tables crea columnas vacías cuando los bordes se dibujan dobles.
            usadas = [c for c in range(max(map(len, filas))) if any(c < len(f) and f[c] for f in filas)]
            filas = [[f[c] if c < len(f) else None for c in usadas] for f in filas]
            for f, fila in enumerate(filas, 1):
                for c, v in enumerate(fila, 1):
                    v = a_numero(ILLEGAL_CHARACTERS_RE.sub("", v) if v else v, formato)
                    celda = ws.cell(f, c)
                    if isinstance(v, str):
                        # Tipo explícito: un texto que empieza por «=» no debe volverse fórmula.
                        celda.value, celda.data_type = v, "s"
                    elif v is not None:
                        celda.value = v
                        celda.number_format = "#,##0.00" if isinstance(v, float) else "#,##0"
    if not wb.sheetnames:
        raise ErrorPDF("No hay texto para exportar. Si es un escaneo, ejecute primero el OCR.")
    return wb


def _guardar(obj):
    b = io.BytesIO()
    obj.save(b)
    return b.getvalue()


def _zip(archivos):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for nombre, datos in archivos:
            z.writestr(nombre, datos)
    return b.getvalue()


def exportar(datos, formato, nombre, paginas=None, ppp=150, numeros="co"):
    """Devuelve (nombre de archivo, bytes)."""
    doc = pymupdf.open(stream=datos)
    ps = paginas_validas(doc, paginas)
    if formato == "pdf":
        doc.select(ps)
        return f"{nombre}_extracto.pdf", doc.tobytes(garbage=3, deflate=True)
    if formato == "docx":
        import logging
        from pdf2docx import Converter
        logging.getLogger().setLevel(logging.WARNING)
        c, b = Converter(stream=datos), io.BytesIO()
        try:
            c.convert(b, pages=ps)
        finally:
            c.close()
        return f"{nombre}.docx", b.getvalue()
    if formato == "xlsx":
        return f"{nombre}.xlsx", _guardar(_xlsx(doc, ps, numeros))
    if formato == "pptx":
        from pptx import Presentation
        from pptx.util import Pt
        pr = Presentation()
        r0 = doc[ps[0]].rect
        pr.slide_width, pr.slide_height = Pt(r0.width), Pt(r0.height)
        for n in ps:
            r = doc[n].rect
            k = min(r0.width / r.width, r0.height / r.height)
            w, h = r.width * k, r.height * k
            img = io.BytesIO(doc[n].get_pixmap(dpi=int(ppp)).tobytes("png"))
            pr.slides.add_slide(pr.slide_layouts[6]).shapes.add_picture(
                img, Pt((r0.width - w) / 2), Pt((r0.height - h) / 2), Pt(w), Pt(h))
        return f"{nombre}.pptx", _guardar(pr)
    if formato in ("png", "jpg"):
        fs = []
        for n in ps:
            pm = doc[n].get_pixmap(dpi=int(ppp))
            fs.append((f"{nombre}_{n + 1:03d}.{formato}",
                       pm.tobytes("png") if formato == "png" else pm.tobytes("jpeg", jpg_quality=90)))
        return fs[0] if len(fs) == 1 else (f"{nombre}_{formato}.zip", _zip(fs))
    if formato == "txt":
        t = "\n\f".join(doc[n].get_text(sort=True) for n in ps)
        return f"{nombre}.txt", t.encode("utf-8-sig")
    if formato == "html":
        t = "".join(doc[n].get_text("xhtml") for n in ps)
        return f"{nombre}.html", f"<!doctype html><meta charset=utf-8>{t}".encode()
    if formato == "csv":
        b = io.StringIO()
        w = csv.writer(b, delimiter=";")
        w.writerow(["pagina", "campo", "tipo", "valor"])
        k = 0
        for n in ps:
            for c in campos(doc[n]):
                v = str(c["valor"] if c["valor"] is not None else "")
                w.writerow([n + 1, c["nombre"], c["tipo"], "'" + v if v[:1] in "=+-@" and v else v])
                k += 1
        if not k:
            raise ErrorPDF("El documento no tiene campos de formulario.")
        return f"{nombre}_campos.csv", b.getvalue().encode("utf-8-sig")
    raise ErrorPDF("Formato desconocido.")


def dividir(datos, nombre, modo, valor=1):
    doc = pymupdf.open(stream=datos)
    total = doc.page_count
    if modo == "cada":
        k = int(valor)
        if k < 1:
            raise ErrorPDF("Indique un número de páginas mayor que cero.")
        grupos = [(i, min(i + k, total) - 1) for i in range(0, total, k)]
    elif modo == "marcadores":
        ini = sorted({t[2] - 1 for t in doc.get_toc() if t[0] == 1 and t[2] > 0})
        if not ini:
            raise ErrorPDF("El documento no tiene marcadores de primer nivel.")
        ini = sorted({0, *ini})
        grupos = [(a, b - 1) for a, b in zip(ini, ini[1:] + [total])]
    else:
        raise ErrorPDF("Modo de división desconocido.")
    fs = []
    for i, (a, b) in enumerate(grupos, 1):
        d = pymupdf.open(stream=datos)
        d.select(list(range(a, b + 1)))
        fs.append((f"{nombre}_{i:03d}_p{a + 1}-{b + 1}.pdf", d.tobytes(garbage=3, deflate=True)))
    return f"{nombre}_dividido.zip", _zip(fs)


# ---------------------------------------------------------------- comparar

def comparar(datos_a, datos_b):
    """PDF con ambas versiones lado a lado: rojo lo eliminado, verde lo agregado."""
    a, b = pymupdf.open(stream=hornear(datos_a)), pymupdf.open(stream=hornear(datos_b))
    pal = [[(p.number, w[:4], w[4]) for p in d for w in p.get_text("words", sort=True)] for d in (a, b)]
    if not pal[0] and not pal[1]:
        raise ErrorPDF("Ningún documento tiene texto. Ejecute primero el OCR.")
    cambios, marcas = [], ({}, {})
    m = difflib.SequenceMatcher(None, [w[2] for w in pal[0]], [w[2] for w in pal[1]], autojunk=False)
    for tag, i1, i2, j1, j2 in m.get_opcodes():
        if tag == "equal":
            continue
        for lado, tramo in ((0, pal[0][i1:i2]), (1, pal[1][j1:j2])):
            for n, r, _ in tramo:
                marcas[lado].setdefault(n, []).append(r)
        cambios.append({"tipo": {"replace": "cambio", "delete": "eliminado", "insert": "agregado"}[tag],
                        "antes": " ".join(w[2] for w in pal[0][i1:i2])[:300],
                        "despues": " ".join(w[2] for w in pal[1][j1:j2])[:300],
                        "pagina_a": pal[0][min(i1, len(pal[0]) - 1)][0] if pal[0] else 0,
                        "pagina_b": pal[1][min(j1, len(pal[1]) - 1)][0] if pal[1] else 0})
    out = pymupdf.open()
    for n in range(max(a.page_count, b.page_count)):
        rs = [d[n].rect if n < d.page_count else pymupdf.Rect(0, 0, 1, 1) for d in (a, b)]
        w = max(r.width for r in rs)
        p = out.new_page(width=2 * w + 20, height=max(r.height for r in rs))
        for lado, (d, col) in enumerate(((a, (.85, .1, .1)), (b, (.05, .55, .2)))):
            if n >= d.page_count:
                continue
            x = lado * (w + 20)
            if d[n].get_contents():
                p.show_pdf_page(pymupdf.Rect(x, 0, x + rs[lado].width, rs[lado].height), d, n)
            for r in marcas[lado].get(n, []):
                p.draw_rect(pymupdf.Rect(r) + (x, 0, x, 0), color=None, fill=col, fill_opacity=.3)
        p.draw_line((w + 10, 0), (w + 10, p.rect.height), color=(.6, .6, .6))
    return out.tobytes(garbage=3, deflate=True), cambios


# ---------------------------------------------------------------- cifrado

PERMISOS = {"imprimir": pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_PRINT_HQ, "copiar": pymupdf.PDF_PERM_COPY,
            "modificar": pymupdf.PDF_PERM_MODIFY | pymupdf.PDF_PERM_ASSEMBLE,
            "comentar": pymupdf.PDF_PERM_ANNOTATE, "formularios": pymupdf.PDF_PERM_FORM}


def cifrar(datos, proteccion):
    doc = pymupdf.open(stream=datos)
    return doc.tobytes(garbage=1, deflate=True, encryption=pymupdf.PDF_ENCRYPT_AES_256,
                       user_pw=proteccion["apertura"], owner_pw=proteccion["propietario"],
                       permissions=proteccion["permisos"])


def permisos(lista):
    v = pymupdf.PDF_PERM_ACCESSIBILITY
    for p in lista:
        v |= PERMISOS[p]
    return v


# ---------------------------------------------------------------- firma digital

def crear_certificado(nombre, correo, clave):
    """Certificado autofirmado (.p12) por dos años."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import pkcs12
    from cryptography.x509.oid import NameOID
    if not nombre.strip() or len(clave) < 6:
        raise ErrorPDF("Indique el nombre y una clave de al menos 6 caracteres.")
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    attrs = [x509.NameAttribute(NameOID.COMMON_NAME, nombre.strip())]
    if correo:
        attrs.append(x509.NameAttribute(NameOID.EMAIL_ADDRESS, correo))
    suj, ahora = x509.Name(attrs), dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(suj).issuer_name(suj).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(ahora - dt.timedelta(minutes=5))
            .not_valid_after(ahora + dt.timedelta(days=730))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(True, True, False, False, False, False, False, False, False), critical=True)
            .sign(key, hashes.SHA256()))
    return pkcs12.serialize_key_and_certificates(nombre.strip().encode(), key, cert, None,
                                                 serialization.BestAvailableEncryption(clave.encode()))


def _a_coordenadas_pdf(datos, n, rotacion, area):
    """De coordenadas visibles (página rotada y recortada, eje Y hacia abajo) a las del PDF."""
    with pikepdf.open(io.BytesIO(datos)) as pdf:
        m, c = ([float(v) for v in caja] for caja in (pdf.pages[n].mediabox, pdf.pages[n].cropbox))
    x0, y0 = max(min(m[0], m[2]), min(c[0], c[2])), max(min(m[1], m[3]), min(c[1], c[3]))
    x1, y1 = min(max(m[0], m[2]), max(c[0], c[2])), min(max(m[1], m[3]), max(c[1], c[3]))

    def punto(x, y):
        return {0: (x0 + x, y1 - y), 90: (x0 + y, y0 + x), 180: (x1 - x, y0 + y), 270: (x1 - y, y1 - x)}[rotacion]
    (a, b), (d, e) = punto(area[0], area[1]), punto(area[2], area[3])
    return min(a, d), min(b, e), max(a, d), max(b, e)


def firmar(datos, p12, clave, pagina_n, area, motivo="", lugar="", imagen=None):
    """Firma con PKCS#12 como actualización incremental: conserva firmas anteriores."""
    from PIL import Image
    from pyhanko import stamp
    from pyhanko.pdf_utils.images import PdfImage
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.sign import fields, signers
    try:
        firmante = signers.SimpleSigner.load_pkcs12_data(p12, other_certs=[], passphrase=clave.encode())
    except ValueError:
        firmante = None
    if firmante is None:
        raise ErrorPDF("No se pudo abrir el certificado. Revise la clave y que el archivo sea .p12 o .pfx.")
    doc = pymupdf.open(stream=datos)
    q = _a_coordenadas_pdf(datos, pagina_n, doc[pagina_n].rotation, area)
    usados = {w.field_name for p in doc for w in p.widgets() or []}
    i = 1
    while f"Firma{i}" in usados:
        i += 1
    campo = f"Firma{i}"
    w = IncrementalPdfFileWriter(io.BytesIO(datos), strict=False)
    estilo = stamp.TextStampStyle(
        stamp_text="Firmado digitalmente por\n%(signer)s\n%(ts)s" + ("\nMotivo: %(motivo)s" if motivo else ""),
        timestamp_format="%Y-%m-%d %H:%M:%S %z", border_width=0 if imagen else 1,
        background=PdfImage(Image.open(io.BytesIO(imagen))) if imagen else None, background_opacity=.45)
    firmador = signers.PdfSigner(
        signers.PdfSignatureMetadata(field_name=campo, reason=motivo or None, location=lugar or None, md_algorithm="sha256"),
        signer=firmante, stamp_style=estilo,
        new_field_spec=fields.SigFieldSpec(campo, on_page=pagina_n, box=tuple(round(v) for v in q)))
    salida = firmador.sign_pdf(w, appearance_text_params={"motivo": motivo} if motivo else None)
    return salida.getvalue()


def tiene_firmas(datos):
    if b"/ByteRange" not in datos and b"/ObjStm" not in datos:
        return False
    from pyhanko.pdf_utils.reader import PdfFileReader
    try:
        return bool(PdfFileReader(io.BytesIO(datos), strict=False).embedded_signatures)
    except Exception:
        return b"/ByteRange" in datos


def validar_firmas(datos):
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign.validation import validate_pdf_signature
    from pyhanko_certvalidator import ValidationContext
    out = []
    for s in PdfFileReader(io.BytesIO(datos), strict=False).embedded_signatures:
        info = {"campo": s.field_name}
        try:
            sujeto = s.signer_cert.subject
            info["firmante"] = sujeto.native.get("common_name") or sujeto.human_friendly
            e = validate_pdf_signature(s, ValidationContext(allow_fetching=False))
            info.update(integra=bool(e.intact and e.valid), confiable=bool(e.trusted),
                        cubre_todo=e.coverage.name == "ENTIRE_FILE",
                        cambios=e.modification_level.name if e.modification_level else "DESCONOCIDO",
                        fecha=str(e.signer_reported_dt or ""))
        except Exception as e:
            info["error"] = f"No se pudo validar: {e}"[:300]
        out.append(info)
    return out
