"""Operaciones sobre PDF. Cada función de OPS recibe un documento abierto y lo modifica.

Las coordenadas son siempre las visibles en pantalla (puntos, origen arriba a la
izquierda). Como PyMuPDF trabaja en coordenadas sin rotar, los documentos deben pasar
antes por `hornear()`.
"""

from __future__ import annotations

import base64
import datetime as dt
import io
import math
import re
from contextlib import contextmanager

import pikepdf
import pymupdf


class ErrorPDF(Exception):
    """Error que se muestra tal cual al usuario."""


OPS = {}


def op(f):
    OPS[f.__name__] = f
    return f


def hornear(datos):
    """Convierte la rotación de página (/Rotate) en contenido girado, sin cambiar lo que se ve.

    Sustituye a Page.remove_rotation() de PyMuPDF, que ubica mal campos y comentarios
    en páginas recortadas o giradas 270 grados.
    """
    with pymupdf.open(stream=datos) as doc:
        if not any(p.rotation for p in doc):
            return datos
    with pikepdf.open(io.BytesIO(datos)) as pdf:
        for page in pdf.pages:
            nodo, giro = page.obj, None
            while nodo is not None and giro is None:
                giro, nodo = nodo.get("/Rotate"), nodo.get("/Parent")
            giro = int(giro or 0) % 360
            if giro:
                _hornear_pagina(pdf, page, giro)
        b = io.BytesIO()
        pdf.save(b)
        return b.getvalue()


def _hornear_pagina(pdf, page, giro):
    x0, y0, x1, y1 = _normal(page.mediabox)
    mat = pikepdf.Matrix(*{90: (0, -1, 1, 0, -y0, x1), 180: (-1, 0, 0, -1, x1, y1), 270: (0, 1, -1, 0, y1, -x0)}[giro])
    giro_solo = pikepdf.Matrix(mat.a, mat.b, mat.c, mat.d, 0, 0)

    def puntos(v):
        v = [float(n) for n in v]
        return pikepdf.Array([round(n, 4) for i in range(0, len(v) - 1, 2) for n in mat.transform((v[i], v[i + 1]))])

    def area(v):
        return pikepdf.Array(_normal(puntos(_normal(v))))

    cajas = {"/MediaBox": page.mediabox, "/CropBox": page.cropbox}
    cajas.update({k: page.obj[k] for k in ("/BleedBox", "/TrimBox", "/ArtBox") if k in page.obj})
    for k, v in list(cajas.items()):
        page.obj[k] = area(v)
    page.obj.Rotate = 0
    # Se cierran los «q» que el original deje abiertos para que la matriz no se propague.
    abiertos = 0
    for ins in pikepdf.parse_content_stream(page, "q Q"):
        abiertos = abiertos + 1 if str(ins.operator) == "q" else max(0, abiertos - 1)
    cm = " ".join(f"{v:g}" for v in mat.shorthand)
    page.contents_add(f"q {cm} cm\n".encode(), prepend=True)
    page.contents_add(b"\n" + b"Q " * (abiertos + 1))

    def girar_apariencia(st):
        copia = pdf.make_stream(b"")  # la apariencia puede compartirse con otra página
        for k, v in st.items():
            if k not in ("/Length", "/Filter", "/DecodeParms"):
                copia[k] = v
        copia.write(st.read_raw_bytes(), filter=st.get("/Filter"), decode_parms=st.get("/DecodeParms"))
        previa = pikepdf.Matrix(*[float(v) for v in st.get("/Matrix", [1, 0, 0, 1, 0, 0])])
        copia.Matrix = pikepdf.Array([round(v, 6) for v in (previa @ giro_solo).shorthand])
        return copia

    for a in page.obj.get("/Annots", []):
        if "/Rect" in a:
            a.Rect = area(a.Rect)
        for k in ("/QuadPoints", "/L", "/Vertices", "/CL"):
            if k in a:
                a[k] = puntos(a[k])
        if "/InkList" in a:
            a.InkList = pikepdf.Array([puntos(t) for t in a.InkList])
        for k, v in list(a.get("/AP", {}).items()):
            if isinstance(v, pikepdf.Stream):
                a.AP[k] = girar_apariencia(v)
            elif isinstance(v, pikepdf.Dictionary):
                a.AP[k] = pikepdf.Dictionary({e: girar_apariencia(s) if isinstance(s, pikepdf.Stream) else s
                                              for e, s in v.items()})
        # Orientación con la que el texto se redibuja al llenar el campo o editar la nota.
        if a.get("/Subtype") == "/Widget":
            mk = pikepdf.Dictionary(dict(a.get("/MK", {}).items()))
            mk.R = (int(mk.get("/R", 0)) - giro) % 360
            a.MK = mk
        elif a.get("/Subtype") == "/FreeText":
            a.Rotate = (int(a.get("/Rotate", 0)) - giro) % 360


def _normal(v):
    a, b, c, d = (float(n) for n in v)
    return [min(a, c), min(b, d), max(a, c), max(b, d)]


def pagina(doc, n):
    if not isinstance(n, int) or not 0 <= n < doc.page_count:
        raise ErrorPDF(f"La página {n} no existe.")
    p = doc[n]
    if p.rotation:
        raise ErrorPDF("Página girada sin preparar.")  # el llamador debe pasar por hornear()
    return p


@contextmanager
def sin_recorte(page):
    """TextWriter ubica mal el texto en páginas recortadas: se escribe sin recorte y se restaura.

    Entrega el desplazamiento que debe sumarse a las coordenadas visibles.
    """
    media, corte = page.mediabox, _caja_pdf(page, page.rect)
    o = pymupdf.Point(corte.x0 - media.x0, media.y1 - corte.y1)
    if corte == media:
        yield o
        return
    previo = page.parent.xref_get_key(page.xref, "CropBox")[1]
    _poner_recorte(page, media)
    try:
        yield o
    finally:
        page.parent.xref_set_key(page.xref, "CropBox", previo)


def _caja_pdf(page, r):
    """Rectángulo visible (sin rotación) en coordenadas propias del PDF."""
    return (pymupdf.Rect(r) * ~page.transformation_matrix).normalize()


def _poner_recorte(page, r):
    page.parent.xref_set_key(page.xref, "CropBox", f"[{r.x0:g} {r.y0:g} {r.x1:g} {r.y1:g}]")


def paginas_validas(doc, paginas):
    if paginas in (None, "todas"):
        return list(range(doc.page_count))
    ok = sorted({int(n) for n in paginas})
    if not ok:
        raise ErrorPDF("No hay páginas seleccionadas.")
    if ok[0] < 0 or ok[-1] >= doc.page_count:
        raise ErrorPDF("El rango incluye páginas que no existen.")
    return ok


def color(c):
    if c in (None, ""):
        return None
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", c):
        raise ErrorPDF(f"Color no válido: {c}")
    return tuple(int(c[i:i + 2], 16) / 255 for i in (1, 3, 5))


def rect(r):
    r = pymupdf.Rect(r).normalize()
    if r.is_empty or r.is_infinite:
        raise ErrorPDF("El área seleccionada está vacía.")
    return r


def b64(s):
    if "," in s[:100]:
        s = s.split(",", 1)[1]
    return base64.b64decode(s)


# ---------------------------------------------------------------- fuentes

BASE = {
    "sans": ("helv", "hebo", "heit", "hebi"),
    "serif": ("tiro", "tibo", "tiit", "tibi"),
    "mono": ("cour", "cobo", "coit", "cobi"),
}


def fuente_base(familia="sans", negrita=False, cursiva=False):
    return pymupdf.Font(BASE.get(familia, BASE["sans"])[bool(negrita) + 2 * bool(cursiva)])


def estilo(span):
    """Familia, negrita y cursiva de un span según sus banderas y el nombre de la fuente."""
    nombre, flags = span["font"].lower(), span["flags"]
    if flags & 8 or "courier" in nombre or "mono" in nombre:
        familia = "mono"
    elif "arial" in nombre or "helvet" in nombre or "sans" in nombre or "calibri" in nombre:
        familia = "sans"
    elif flags & 4 or "times" in nombre or "serif" in nombre:
        familia = "serif"
    else:
        familia = "sans"
    return familia, bool(flags & 16) or "bold" in nombre, bool(flags & 2) or "italic" in nombre or "oblique" in nombre


def fuente_original(page, span, texto):
    """La fuente incrustada si puede dibujar `texto`; si no, None.

    En una fuente recortada (prefijo ABCDEF+) solo se confía en los caracteres que
    la página ya usa con ella: los demás pueden existir en la tabla y estar en blanco.
    """
    doc = page.parent
    for xref, ext, _tipo, base, *_ in page.get_fonts(full=True):
        if base.split("+")[-1] != span["font"].split("+")[-1] or ext in ("n/a", "", None):
            continue
        try:
            fuente = pymupdf.Font(fontbuffer=doc.extract_font(xref)[3])
        except Exception:
            continue
        chars = set(texto) - {" "}
        if not all(fuente.has_glyph(ord(c)) for c in chars):
            continue
        if "+" in base:
            usados = {c for _, _, s in lineas(page) if s["font"] == span["font"] for c in s["text"]}
            if not chars <= usados or (" " in texto and not fuente.has_glyph(32)):
                continue
        return fuente
    return None


def escribir(page, punto, texto, fuente, tam, col, direccion=(1, 0), opacidad=1, invisible=False, detras=False):
    with sin_recorte(page) as o:
        punto = pymupdf.Point(punto) + o
        tw = pymupdf.TextWriter(page.rect)
        tw.append(punto, texto, font=fuente, fontsize=tam)
        morph = None
        if abs(direccion[1]) > 1e-3 or direccion[0] < 0:
            c, s = direccion
            morph = (punto, pymupdf.Matrix(c, -s, s, c, 0, 0))
        tw.write_text(page, color=col or (0, 0, 0), opacity=opacidad, morph=morph,
                      render_mode=3 if invisible else 0, overlay=not detras)


# ---------------------------------------------------------------- texto existente

def lineas(page):
    """(bloque, línea, span) de todo el texto de la página."""
    for b in page.get_text("dict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)["blocks"]:
        for l in b.get("lines", []):
            for s in l["spans"]:
                yield b, l, s


def _centro(r):
    return pymupdf.Point((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)


def objetos(page):
    """Párrafos, líneas e imágenes editables."""
    out = []
    # get_text() incluye el texto de campos y comentarios, que se edita por otra vía.
    ajenos = [w.rect for w in page.widgets() or []] + \
        [a.rect for a in page.annots(types=[pymupdf.PDF_ANNOT_FREE_TEXT, pymupdf.PDF_ANNOT_STAMP])]
    for i, b in enumerate(page.get_text("dict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)["blocks"]):
        ls = []
        for l in b.get("lines", []):
            texto = "".join(s["text"] for s in l["spans"])
            if not texto.strip() or any(_centro(l["bbox"]) in r for r in ajenos):
                continue
            s = max(l["spans"], key=lambda s: len(s["text"].strip()))
            fam, neg, cur = estilo(s)
            ls.append({"tipo": "linea", "bloque": i, "bbox": list(l["bbox"]), "texto": texto,
                       "tam": round(s["size"], 2), "color": f"#{s['color'] & 0xFFFFFF:06x}",
                       "familia": fam, "negrita": neg, "cursiva": cur, "fuente": s["font"]})
        out += ls
    for im in imagenes(page):
        out.append({"tipo": "imagen", "indice": im["indice"], "bbox": list(im["bbox"])})
    return out


def _borrar_texto(page, rects):
    """Quita el texto de `rects` sin afectar fondo, imágenes, enlaces ni marcas de censura."""
    pendientes = [(a.rect, a.colors.get("fill")) for a in page.annots(types=[pymupdf.PDF_ANNOT_REDACT])]
    for a in list(page.annots(types=[pymupdf.PDF_ANNOT_REDACT])):
        page.delete_annot(a)
    enlaces = page.get_links()
    for r in rects:
        r = pymupdf.Rect(r)
        # Franja central: evita borrar renglones vecinos cuyas cajas se solapan.
        if r.width >= r.height:
            r = pymupdf.Rect(r.x0, r.y0 + r.height * .4, r.x1, r.y1 - r.height * .4)
        else:
            r = pymupdf.Rect(r.x0 + r.width * .4, r.y0, r.x1 - r.width * .4, r.y1)
        page.add_redact_annot(r, fill=False)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=0)
    # get_links() devuelve datos viejos tras censurar: se consulta el arreglo /Annots.
    quedan = {int(x) for x in re.findall(r"(\d+) 0 R", page.parent.xref_get_key(page.xref, "Annots")[1])}
    if page.parent.xref_get_key(page.xref, "Annots")[0] == "xref":
        x = int(page.parent.xref_get_key(page.xref, "Annots")[1].split()[0])
        quedan = {int(v) for v in re.findall(r"(\d+) 0 R", page.parent.xref_object(x))}
    for l in enlaces:
        if l["xref"] not in quedan:
            page.insert_link({k: v for k, v in l.items() if k not in ("xref", "id")})
    for r, fill in pendientes:
        page.add_redact_annot(r, fill=fill or (0, 0, 0))


def _linea_en(page, bbox):
    r = pymupdf.Rect(bbox)
    mejor, dist = None, 3.0
    for _, l, _ in lineas(page):
        d = max(abs(a - b) for a, b in zip(l["bbox"], r))
        if d < dist:
            mejor, dist = l, d
    if mejor is None:
        raise ErrorPDF("El texto cambió de lugar. Selecciónelo de nuevo.")
    return mejor


@op
def editar_texto(doc, pagina_n, lineas_bbox, texto, tam=None, color_texto=None, familia=None,
                 negrita=None, cursiva=None, dx=0, dy=0):
    """Reescribe una o varias líneas. `texto` vacío las borra; dx/dy las desplaza.

    Los parámetros de estilo en None conservan el original.
    """
    page = pagina(doc, pagina_n)
    originales = [_linea_en(page, b) for b in lineas_bbox]
    if not originales:
        raise ErrorPDF("No hay texto seleccionado.")
    nuevas = texto.split("\n") if texto else []
    viejas = ["".join(s["text"] for s in l["spans"]) for l in originales]
    hay_estilo = any(v is not None for v in (tam, color_texto, familia, negrita, cursiva))
    escrituras = []
    for i, t in enumerate(nuevas):
        l = originales[min(i, len(originales) - 1)]
        extra = max(0, i - len(originales) + 1)
        if i < len(viejas) and t == viejas[i] and not hay_estilo:
            piezas = [(s, s["text"], s["origin"]) for s in l["spans"]]
        else:
            s = max(l["spans"], key=lambda s: len(s["text"].strip()))
            piezas = [(s, t, l["spans"][0]["origin"])]
        for s, tx, org in piezas:
            if not tx.strip():
                continue
            fam0, neg0, cur0 = estilo(s)
            cambia_fuente = any(v is not None and v != o for v, o in
                                ((familia, fam0), (negrita, neg0), (cursiva, cur0)))
            f = None if cambia_fuente else fuente_original(page, s, tx)
            f = f or fuente_base(familia or fam0, neg0 if negrita is None else negrita,
                                 cur0 if cursiva is None else cursiva)
            z = float(tam or s["size"])
            c, sn = l["dir"]
            salto = extra * z * 1.2
            p = (org[0] + dx - sn * salto, org[1] + dy + c * salto)
            col = color(color_texto) if color_texto else pymupdf.sRGB_to_pdf(s["color"] & 0xFFFFFF)
            escrituras.append((p, tx, f, z, col, l["dir"]))
    _borrar_texto(page, [l["bbox"] for l in originales])
    for p, tx, f, z, col, d in escrituras:
        escribir(page, p, tx, f, z, col, d)


@op
def reemplazar(doc, buscar, por, mayusculas=False, paginas=None):
    """Buscar y reemplazar conservando el formato de cada fragmento."""
    if not buscar:
        raise ErrorPDF("Escriba el texto que desea buscar.")
    patron = re.compile(re.escape(buscar), 0 if mayusculas else re.I)
    total = 0
    for n in paginas_validas(doc, paginas):
        if not page_contiene(doc[n], patron):
            continue
        page = pagina(doc, n)
        borrar, escrituras, vistas = [], [], set()
        for _, l, _ in lineas(page):
            if id(l) in vistas:
                continue
            vistas.add(id(l))
            if not any(patron.search(s["text"]) for s in l["spans"]):
                continue
            borrar.append(l["bbox"])
            corr = 0.0
            for s in l["spans"]:
                nuevo, k = patron.subn(lambda _m: por, s["text"])
                total += k
                f = fuente_original(page, s, nuevo) or fuente_base(*estilo(s))
                c, sn = l["dir"]
                p = (s["origin"][0] + corr * c, s["origin"][1] + corr * sn)
                if nuevo.strip():
                    escrituras.append((p, nuevo, f, s["size"],
                                       pymupdf.sRGB_to_pdf(s["color"] & 0xFFFFFF), l["dir"]))
                if k:
                    corr += f.text_length(nuevo, s["size"]) - f.text_length(s["text"], s["size"])
        if borrar:
            _borrar_texto(page, borrar)
            for e in escrituras:
                escribir(page, *e)
    if not total:
        raise ErrorPDF("No se encontró el texto en un mismo fragmento de formato.")
    return {"mensaje": f"{total} reemplazo(s)."}


def page_contiene(page, patron):
    return any(patron.search(s["text"]) for _, _, s in lineas(page))


@op
def agregar_texto(doc, pagina_n, x, y, texto, tam=12, color_texto="#000000", familia="sans",
                  negrita=False, cursiva=False):
    if not texto.strip():
        raise ErrorPDF("El texto está vacío.")
    page = pagina(doc, pagina_n)
    f = fuente_base(familia, negrita, cursiva)
    for i, t in enumerate(texto.split("\n")):
        if t:
            escribir(page, (x, y + tam + i * tam * 1.2), t, f, float(tam), color(color_texto))


# ---------------------------------------------------------------- imágenes
# Se editan en el flujo de contenido (operador Do) para tocar solo la aparición elegida.

def _recorrer_imagenes(pdf_page):
    """(posición de la instrucción, CTM) de cada imagen dibujada directamente en la página."""
    instrucciones = list(pikepdf.parse_content_stream(pdf_page))
    xobjs = pdf_page.resources.get("/XObject", {}) if pdf_page.resources is not None else {}
    ctm, pila, halladas = pikepdf.Matrix(), [], []
    for i, ins in enumerate(instrucciones):
        o = str(ins.operator)
        if o == "q":
            pila.append(ctm)
        elif o == "Q" and pila:
            ctm = pila.pop()
        elif o == "cm":
            ctm = pikepdf.Matrix(*[float(v) for v in ins.operands]) @ ctm
        elif o == "Do":
            x = xobjs.get(str(ins.operands[0]))
            if x is not None and x.get("/Subtype") == "/Image":
                halladas.append((i, ctm))
        elif o == "INLINE IMAGE":
            halladas.append((i, ctm))
    return instrucciones, halladas


def imagenes(page):
    """Imágenes de la página, en el orden del flujo de contenido."""
    doc = page.parent
    contenido = page.read_contents()
    if b"Do" not in contenido and b"BI" not in contenido:
        return []
    nombres = {}
    for it in page.get_images(full=True):
        if it[9] == 0:
            nombres["/" + it[7]] = it[0]
    aux = pikepdf.new()
    aux.add_blank_page()
    pg = aux.pages[0]
    pg.obj.Contents = aux.make_stream(contenido)
    pg.obj.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(
        {k: aux.make_stream(b"", Subtype=pikepdf.Name.Image) for k in nombres}))
    try:
        ins, halladas = _recorrer_imagenes(pg)
    except pikepdf.PdfError:
        return []
    tm = page.transformation_matrix
    out = []
    for k, (i, m) in enumerate(halladas):
        r = pymupdf.Rect(0, 0, 1, 1) * pymupdf.Matrix(*m.shorthand) * tm
        nombre = str(ins[i].operands[0]) if str(ins[i].operator) == "Do" else None
        out.append({"indice": k, "bbox": r.normalize(), "xref": nombres.get(nombre), "ctm": m})
    return out


def _editar_imagen(doc, page, indice, nuevo_rect):
    ims = imagenes(page)
    if not 0 <= indice < len(ims):
        raise ErrorPDF("La imagen ya no está en la página.")
    im = ims[indice]
    aux = pikepdf.new()
    aux.add_blank_page()
    pg = aux.pages[0]
    pg.obj.Contents = aux.make_stream(page.read_contents())
    pg.obj.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(
        {"/" + it[7]: aux.make_stream(b"", Subtype=pikepdf.Name.Image)
         for it in page.get_images(full=True) if it[9] == 0}))
    ins, halladas = _recorrer_imagenes(pg)
    pos, m = halladas[indice]
    if nuevo_rect is None:
        ins[pos:pos + 1] = []
    else:
        ctm = pymupdf.Matrix(*m.shorthand)
        tm = page.transformation_matrix
        viejo, nuevo = im["bbox"], rect(nuevo_rect)
        a = pymupdf.Matrix(1, 0, 0, 1, -viejo.x0, -viejo.y0) \
            * pymupdf.Matrix(nuevo.width / viejo.width, nuevo.height / viejo.height) \
            * pymupdf.Matrix(1, 0, 0, 1, nuevo.x0, nuevo.y0)
        inv = ~ctm
        if not any(inv):
            raise ErrorPDF("La imagen tiene una transformación que no se puede modificar.")
        cm = ctm * tm * a * ~tm * inv
        O = pikepdf.Operator
        ins[pos:pos + 1] = [
            pikepdf.ContentStreamInstruction([], O("q")),
            pikepdf.ContentStreamInstruction([round(v, 6) for v in cm], O("cm")),
            ins[pos],
            pikepdf.ContentStreamInstruction([], O("Q")),
        ]
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, pikepdf.unparse_content_stream(ins))
    page.set_contents(xref)
    return im


@op
def mover_imagen(doc, pagina_n, indice, destino):
    _editar_imagen(doc, pagina(doc, pagina_n), indice, destino)


@op
def borrar_imagen(doc, pagina_n, indice):
    _editar_imagen(doc, pagina(doc, pagina_n), indice, None)


@op
def reemplazar_imagen(doc, pagina_n, indice, archivo):
    page = pagina(doc, pagina_n)
    im = _editar_imagen(doc, page, indice, None)
    page.insert_image(im["bbox"], stream=b64(archivo))


@op
def insertar_imagen(doc, pagina_n, area, archivo):
    pagina(doc, pagina_n).insert_image(rect(area), stream=b64(archivo), keep_proportion=True)


# ---------------------------------------------------------------- páginas

@op
def rotar(doc, paginas, grados):
    for n in paginas_validas(doc, paginas):
        doc[n].set_rotation((doc[n].rotation + int(grados)) % 360)


@op
def eliminar_paginas(doc, paginas):
    ps = paginas_validas(doc, paginas)
    if len(ps) >= doc.page_count:
        raise ErrorPDF("Un PDF debe conservar al menos una página.")
    doc.delete_pages(ps)


@op
def ordenar(doc, orden):
    if sorted(orden) != list(range(doc.page_count)):
        raise ErrorPDF("El orden debe incluir cada página una vez.")
    # move_page y no select(): conserva marcadores y campos.
    actual = list(range(doc.page_count))
    for destino, original in enumerate(orden):
        desde = actual.index(original)
        if desde != destino:
            doc.move_page(desde, destino)
            actual.insert(destino, actual.pop(desde))


@op
def duplicar(doc, paginas):
    for n in reversed(paginas_validas(doc, paginas)):
        doc.fullcopy_page(n, n + 1 if n + 1 < doc.page_count else -1)


@op
def insertar_blanco(doc, posicion, ancho=None, alto=None):
    ref = doc[min(max(posicion - 1, 0), doc.page_count - 1)].rect
    doc.new_page(posicion if posicion < doc.page_count else -1,
                 width=ancho or ref.width, height=alto or ref.height)


@op
def insertar_archivo(doc, posicion, archivo, nombre):
    otro = pymupdf.open(stream=a_pdf(b64(archivo), nombre))
    if otro.needs_pass:
        raise ErrorPDF(f"{nombre} tiene contraseña. Ábralo y quite la protección primero.")
    doc.insert_pdf(otro, start_at=posicion if posicion < doc.page_count else -1)


@op
def recortar(doc, paginas, area):
    r = rect(area)
    for n in paginas_validas(doc, paginas):
        page = pagina(doc, n)
        q = r & page.rect
        if q.is_empty or q.width < 10 or q.height < 10:
            raise ErrorPDF(f"El recorte no cabe en la página {n + 1}.")
        _poner_recorte(page, _caja_pdf(page, q))


@op
def quitar_recorte(doc, paginas):
    for n in paginas_validas(doc, paginas):
        _poner_recorte(doc[n], doc[n].mediabox)


@op
def encabezado_pie(doc, plantilla, posicion="abajo-centro", paginas=None, tam=9, color_texto="#000000",
                   margen=28, inicio=1, digitos=1):
    """Encabezado, pie o numeración Bates. Admite {n}, {total}, {pagina} y {fecha}."""
    if not plantilla.strip():
        raise ErrorPDF("Escriba el texto del encabezado o pie.")
    f, v, h = fuente_base(), *posicion.split("-")
    for i, n in enumerate(paginas_validas(doc, paginas)):
        page = pagina(doc, n)
        t = plantilla
        for k, val in {"{n}": str(int(inicio) + i).zfill(int(digitos)), "{pagina}": str(n + 1),
                       "{total}": str(doc.page_count), "{fecha}": dt.date.today().strftime("%d/%m/%Y")}.items():
            t = t.replace(k, val)
        ancho = f.text_length(t, tam)
        x = {"izquierda": margen, "centro": (page.rect.width - ancho) / 2}.get(h, page.rect.width - margen - ancho)
        y = margen + tam * .3 if v == "arriba" else page.rect.height - margen
        escribir(page, (x, y), t, f, float(tam), color(color_texto))


@op
def marca_agua(doc, texto="", archivo=None, paginas=None, tam=60, color_texto="#b00020", opacidad=.2,
               angulo=45, detras=False, escala=.5):
    if not texto.strip() and not archivo:
        raise ErrorPDF("Escriba un texto o elija una imagen.")
    imagen = None
    if archivo:
        # La opacidad se aplica en el canal alfa: insert_image no la admite.
        from PIL import Image
        im = Image.open(io.BytesIO(b64(archivo))).convert("RGBA")
        im.putalpha(im.getchannel("A").point(lambda a: int(a * float(opacidad))))
        buf = io.BytesIO()
        im.save(buf, "PNG")
        imagen, prop = buf.getvalue(), im.height / im.width
    f = fuente_base(negrita=True)
    xref = 0
    for n in paginas_validas(doc, paginas):
        page = pagina(doc, n)
        c = pymupdf.Point(page.rect.width / 2, page.rect.height / 2)
        if imagen:
            w = page.rect.width * float(escala)
            r = pymupdf.Rect(c.x - w / 2, c.y - w * prop / 2, c.x + w / 2, c.y + w * prop / 2)
            xref = page.insert_image(r, stream=None if xref else imagen, xref=xref, overlay=not detras)
        else:
            z = float(tam)
            a = math.radians(float(angulo))
            u, v = math.cos(a), -math.sin(a)
            dx, dy = -f.text_length(texto, z) / 2, z * .35
            escribir(page, (c.x + dx * u - dy * v, c.y + dx * v + dy * u), texto, f, z, color(color_texto),
                     (u, v), float(opacidad), detras=detras)


@op
def fondo(doc, color_fondo, paginas=None):
    for n in paginas_validas(doc, paginas):
        page = pagina(doc, n)
        page.draw_rect(page.rect, color=None, fill=color(color_fondo), overlay=False)


# ---------------------------------------------------------------- comentarios

MARCAS = {"resaltar": "add_highlight_annot", "subrayar": "add_underline_annot",
          "tachar": "add_strikeout_annot", "ondulado": "add_squiggly_annot"}


def _firmar_annot(a, contenido="", autor="", col=None, opacidad=None, relleno=None, grosor=None):
    a.set_info(content=contenido or "", title=autor or "",
               creationDate=pymupdf.get_pdf_now(), modDate=pymupdf.get_pdf_now())
    if grosor:
        a.set_border(width=float(grosor))
    if col or relleno:
        a.set_colors(stroke=col, fill=relleno)
    if opacidad is not None:
        a.set_opacity(float(opacidad))
    a.update()


@op
def marcar(doc, pagina_n, tipo, rects, color_marca="#ffd84d", contenido="", autor=""):
    page = pagina(doc, pagina_n)
    if tipo not in MARCAS:
        raise ErrorPDF("Tipo de marca desconocido.")
    a = getattr(page, MARCAS[tipo])([rect(r).quad for r in rects])
    _firmar_annot(a, contenido, autor, color(color_marca))


@op
def anotar(doc, pagina_n, tipo, puntos=None, area=None, contenido="", autor="", color_trazo="#d0312d",
           relleno=None, grosor=2, opacidad=1, tam=12):
    page = pagina(doc, pagina_n)
    col, fill = color(color_trazo), color(relleno)
    if tipo == "nota":
        _firmar_annot(page.add_text_annot(puntos[0], contenido), contenido, autor, col)
    elif tipo == "caja_texto":
        r = rect(area)
        a = page.add_freetext_annot(r, contenido, fontsize=float(tam), text_color=col, fill_color=fill)
        a.set_info(title=autor or "")
        a.update()
    elif tipo in ("linea", "flecha"):
        a = page.add_line_annot(*puntos[:2])
        if tipo == "flecha":
            a.set_line_ends(pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_CLOSED_ARROW)
        _firmar_annot(a, contenido, autor, col, opacidad, col if tipo == "flecha" else None, grosor)
    elif tipo in ("rectangulo", "elipse"):
        a = (page.add_rect_annot if tipo == "rectangulo" else page.add_circle_annot)(rect(area))
        _firmar_annot(a, contenido, autor, col, opacidad, fill, grosor)
    elif tipo == "dibujo":
        trazos = [[tuple(map(float, p)) for p in t] for t in puntos if len(t) > 1]
        if not trazos:
            raise ErrorPDF("El trazo está vacío.")
        _firmar_annot(page.add_ink_annot(trazos), contenido, autor, col, opacidad, None, grosor)
    elif tipo == "sello":
        # Los sellos integrados del estándar están en inglés; se dibuja uno propio.
        f = fuente_base(negrita=True)
        r = rect(area)
        z = min(r.height * .55, .88 * r.width / max(f.text_length(contenido or " ", 1), .01))
        aux = pymupdf.open()
        q = aux.new_page(width=r.width, height=r.height)
        q.draw_rect(q.rect + (2, 2, -2, -2), color=col, width=2, radius=.15)
        escribir(q, ((r.width - f.text_length(contenido, z)) / 2, r.height / 2 + z * .35), contenido, f, z, col)
        a = page.add_stamp_annot(r, stamp=q.get_pixmap(dpi=300, alpha=True).tobytes("png"))
        a.set_info(content=contenido, title=autor or "")
        a.update()
    else:
        raise ErrorPDF("Tipo de comentario desconocido.")


def comentarios(page):
    out = []
    for a in page.annots() or []:
        if a.type[0] in (pymupdf.PDF_ANNOT_WIDGET, pymupdf.PDF_ANNOT_LINK, pymupdf.PDF_ANNOT_POPUP):
            continue
        i = a.info
        c = a.colors.get("stroke") or a.colors.get("fill")
        out.append({"xref": a.xref, "tipo": a.type[1], "bbox": list(a.rect), "contenido": i.get("content", ""),
                    "autor": i.get("title", ""), "fecha": i.get("modDate", ""),
                    "color": pymupdf_hex(c)})
    return out


def pymupdf_hex(c):
    if not c or len(c) not in (1, 3):
        return None
    c = list(c) * 3 if len(c) == 1 else c
    return "#" + "".join(f"{round(max(0, min(1, v)) * 255):02x}" for v in c[:3])


def _annot(page, xref):
    for a in page.annots():
        if a.xref == xref:
            return a
    raise ErrorPDF("El comentario ya no existe.")


@op
def editar_comentario(doc, pagina_n, xref, contenido=None, color_marca=None, dx=0, dy=0):
    page = pagina(doc, pagina_n)
    a = _annot(page, xref)
    if contenido is not None:
        a.set_info(content=contenido, modDate=pymupdf.get_pdf_now())
    if color_marca and a.type[0] != pymupdf.PDF_ANNOT_FREE_TEXT:
        a.set_colors(stroke=color(color_marca))
    if dx or dy:
        if a.type[0] in (pymupdf.PDF_ANNOT_HIGHLIGHT, pymupdf.PDF_ANNOT_UNDERLINE,
                         pymupdf.PDF_ANNOT_STRIKE_OUT, pymupdf.PDF_ANNOT_SQUIGGLY):
            raise ErrorPDF("Las marcas de texto no se mueven: bórrela y márquela de nuevo.")
        a.set_rect(a.rect + (dx, dy, dx, dy))
    if a.type[0] != pymupdf.PDF_ANNOT_STAMP:
        a.update()


@op
def borrar_comentario(doc, pagina_n, xref):
    page = pagina(doc, pagina_n)
    page.delete_annot(_annot(page, xref))


@op
def borrar_comentarios(doc, paginas=None):
    for n in paginas_validas(doc, paginas):
        page = pagina(doc, n)
        for x in [c["xref"] for c in comentarios(page) if c["tipo"] != "Redact"]:
            page.delete_annot(_annot(page, x))


# ---------------------------------------------------------------- enlaces, marcadores, adjuntos

@op
def agregar_enlace(doc, pagina_n, area, uri=None, destino=None):
    page = pagina(doc, pagina_n)
    if destino is not None:
        if not 0 <= destino < doc.page_count:
            raise ErrorPDF("La página de destino no existe.")
        page.insert_link({"kind": pymupdf.LINK_GOTO, "from": rect(area), "page": destino,
                          "to": pymupdf.Point(0, 0)})
    else:
        if not re.match(r"(https?://|mailto:|tel:)", uri or ""):
            raise ErrorPDF("El enlace debe empezar por https://, http://, mailto: o tel:.")
        page.insert_link({"kind": pymupdf.LINK_URI, "from": rect(area), "uri": uri})


@op
def borrar_enlace(doc, pagina_n, area):
    page = pagina(doc, pagina_n)
    for l in page.get_links():
        if all(abs(a - b) < 1 for a, b in zip(l["from"], area)):
            page.delete_link(l)
            return
    raise ErrorPDF("El enlace ya no existe.")


@op
def marcadores(doc, lista):
    previo, limpio = 0, []
    for nivel, titulo, pag in lista:
        nivel = max(1, min(int(nivel), previo + 1))
        limpio.append([nivel, str(titulo) or "Sin título", max(1, min(int(pag), doc.page_count))])
        previo = nivel
    doc.set_toc(limpio)


@op
def adjuntar(doc, nombre, archivo):
    if nombre in doc.embfile_names():
        raise ErrorPDF("Ya existe un adjunto con ese nombre.")
    doc.embfile_add(nombre, b64(archivo), filename=nombre)


@op
def quitar_adjunto(doc, nombre):
    doc.embfile_del(nombre)


@op
def metadatos(doc, titulo="", autor="", asunto="", palabras=""):
    m = dict(doc.metadata)
    m.update(title=titulo, author=autor, subject=asunto, keywords=palabras, modDate=pymupdf.get_pdf_now())
    doc.set_metadata({k: v for k, v in m.items() if k not in ("format", "encryption")})


# ---------------------------------------------------------------- formularios

TIPOS_CAMPO = {"texto": pymupdf.PDF_WIDGET_TYPE_TEXT, "casilla": pymupdf.PDF_WIDGET_TYPE_CHECKBOX,
               "lista": pymupdf.PDF_WIDGET_TYPE_LISTBOX, "desplegable": pymupdf.PDF_WIDGET_TYPE_COMBOBOX}


def campos(page):
    out = []
    for w in page.widgets() or []:
        out.append({"nombre": w.field_name, "tipo": w.field_type_string,
                    "valor": w.field_value, "bbox": list(w.rect),
                    "opciones": [o if isinstance(o, str) else o[-1] for o in (w.choice_values or [])],
                    "multilinea": bool(w.field_type == pymupdf.PDF_WIDGET_TYPE_TEXT and w.field_flags & 4096),
                    "solo_lectura": bool(w.field_flags & 1),
                    "marcado": w.field_value not in (False, "Off", "", None)})
    return out


def _widget(page, nombre, area):
    """Por nombre y posición: el xref cambia cada vez que se reescribe el archivo."""
    for w in page.widgets():
        if w.field_name == nombre and all(abs(a - b) < 1 for a, b in zip(w.rect, area)):
            return w
    raise ErrorPDF("El campo ya no existe.")


@op
def crear_campo(doc, pagina_n, tipo, nombre, area, opciones=None, multilinea=False, tam=0):
    page = pagina(doc, pagina_n)
    if tipo not in TIPOS_CAMPO:
        raise ErrorPDF("Tipo de campo desconocido.")
    if not nombre.strip():
        raise ErrorPDF("El campo necesita un nombre.")
    if any(w.field_name == nombre for p in doc for w in p.widgets() or []):
        raise ErrorPDF("Ya existe un campo con ese nombre.")
    w = pymupdf.Widget()
    w.field_type, w.field_name, w.rect = TIPOS_CAMPO[tipo], nombre, rect(area)
    w.border_color, w.border_width, w.text_fontsize = (.45, .5, .55), 1, float(tam)
    if tipo in ("lista", "desplegable"):
        if not opciones:
            raise ErrorPDF("Escriba al menos una opción.")
        w.choice_values, w.field_value = opciones, opciones[0]
    if tipo == "casilla":
        w.field_value = False
    if multilinea:
        w.field_flags = 4096
    page.add_widget(w)


@op
def llenar_campo(doc, pagina_n, nombre, area, valor):
    page = pagina(doc, pagina_n)  # la referencia mantiene vivo el campo
    w = _widget(page, nombre, area)
    if w.field_flags & 1:
        raise ErrorPDF("El campo es de solo lectura.")
    w.field_value = valor
    w.update()


@op
def borrar_campo(doc, pagina_n, nombre, area):
    page = pagina(doc, pagina_n)
    page.delete_widget(_widget(page, nombre, area))


@op
def aplanar(doc, formularios=True, anotaciones=True):
    if any(a.type[0] == pymupdf.PDF_ANNOT_REDACT for p in doc for a in p.annots() or []):
        raise ErrorPDF("Hay marcas de censura sin aplicar. Aplíquelas o bórrelas antes de acoplar.")
    doc.bake(annots=anotaciones, widgets=formularios)


# ---------------------------------------------------------------- censura

PATRONES = {
    "correo": r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+",
    "documento": r"(?<![\d.])(?:\d{1,3}(?:\.\d{3}){2,3}|\d{6,10})(?:-\d)?(?!\d|,\d)",
    "celular": r"(?<!\d)(?:\+?57[ -]?)?3\d{2}[ -]?\d{3}[ -]?\d{4}(?!\d)",
    "tarjeta": r"(?<!\d)(?:\d{4}[ -]?){3}\d{4}(?!\d)",
}


def buscar(page, texto=None, patron=None):
    """Rectángulos de cada coincidencia. `patron` es una clave de PATRONES."""
    if patron:
        rx = re.compile(PATRONES[patron])
        out = []
        for b in page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)["blocks"]:
            for l in b.get("lines", []):
                chars = [c for s in l["spans"] for c in s["chars"]]
                for m in rx.finditer("".join(c["c"][:1] or " " for c in chars)):
                    r = pymupdf.Rect()
                    for c in chars[m.start():m.end()]:
                        r |= pymupdf.Rect(c["bbox"])
                    out.append(list(r))
        return out
    return [list(r) for r in page.search_for(texto)] if texto else []


@op
def marcar_censura(doc, pagina_n, rects, color_relleno="#000000"):
    page = pagina(doc, pagina_n)
    for r in rects:
        page.add_redact_annot(rect(r), fill=color(color_relleno))


@op
def buscar_censura(doc, texto=None, patron=None, paginas=None, color_relleno="#000000"):
    if patron and patron not in PATRONES:
        raise ErrorPDF("Patrón desconocido.")
    if not patron and not (texto or "").strip():
        raise ErrorPDF("Escriba el texto que desea censurar.")
    total = 0
    for n in paginas_validas(doc, paginas):
        page = pagina(doc, n)
        for r in buscar(page, texto, patron):
            page.add_redact_annot(r, fill=color(color_relleno))
            total += 1
    if not total:
        raise ErrorPDF("No hubo coincidencias. Si es un escaneo, ejecute primero el OCR.")
    return {"mensaje": f"{total} coincidencia(s) marcada(s). Revíselas y aplique la censura."}


def _texto_en(page, areas):
    """Franjas centrales de los tramos de texto cubiertos por `areas`.

    Una letra está cubierta si el área toca su ancho y al menos el 35 % de su alto.
    """
    out = []
    for b in page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)["blocks"]:
        for l in b.get("lines", []):
            vertical = abs(l["dir"][1]) > abs(l["dir"][0])
            tramo = None
            for c in [c for s in l["spans"] for c in s["chars"]] + [None]:
                q = pymupdf.Rect(c["bbox"]) if c else None
                cubierta = False
                if c and c["c"].strip():
                    for r in areas:
                        x = min(q.x1, r.x1) - max(q.x0, r.x0)
                        y = min(q.y1, r.y1) - max(q.y0, r.y0)
                        ancho, alto, tot, base = (y, x, q.width, q.height) if vertical else (x, y, q.height, q.width)
                        cubierta |= ancho > min(.5, base * .2) and alto >= tot * .35
                if cubierta:
                    tramo = q if tramo is None else tramo | q
                elif tramo is not None and (q is None or c["c"].strip()):
                    t = tramo
                    out.append(pymupdf.Rect(t.x0 + t.width * .4, t.y0 + .1, t.x1 - t.width * .4, t.y1 - .1) if vertical
                               else pymupdf.Rect(t.x0 + .1, t.y0 + t.height * .4, t.x1 - .1, t.y1 - t.height * .4))
                    tramo = None
    return out


@op
def aplicar_censura(doc):
    """Elimina el contenido bajo las marcas: texto, píxeles, vectores, comentarios y campos."""
    total = 0
    for n in range(doc.page_count):
        if not any(a.type[0] == pymupdf.PDF_ANNOT_REDACT for a in doc[n].annots() or []):
            continue
        page = pagina(doc, n)
        marcas = [(a.rect, a.colors.get("fill")) for a in page.annots(types=[pymupdf.PDF_ANNOT_REDACT])]
        areas = [r for r, _ in marcas]
        total += len(areas)
        for nombre, area in [(w.field_name, tuple(w.rect)) for w in page.widgets() or [] if any(w.rect.intersects(r) for r in areas)]:
            page.delete_widget(_widget(page, nombre, area))
        for x in [a.xref for a in page.annots() if a.type[0] != pymupdf.PDF_ANNOT_REDACT
                  and any(a.rect.intersects(r) for r in areas)]:
            page.delete_annot(_annot(page, x))
        # El texto va aparte: MuPDF borra toda letra cuya caja roce el área, y las cajas de
        # renglones contiguos se solapan. Los píxeles sí se eliminan en el área completa.
        franjas = _texto_en(page, areas)
        for x in [a.xref for a in page.annots(types=[pymupdf.PDF_ANNOT_REDACT])]:
            page.delete_annot(_annot(page, x))
        for r in franjas:
            page.add_redact_annot(r, fill=False)
        if franjas:
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=0)
        # Un trazo con curvas puede ser texto vectorizado: basta tocarlo para eliminarlo entero.
        # Rectángulos y líneas (cuadrículas, sombreados) solo se quitan si quedan cubiertos.
        curvas = any(i[0] == "c" for d in page.get_drawings() if any(d["rect"].intersects(r) for r in areas)
                     for i in d["items"])
        for r, fill in marcas:
            page.add_redact_annot(r, fill=fill or (0, 0, 0))
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED if curvas
                              else pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                              text=pymupdf.PDF_REDACT_TEXT_NONE)
        if _texto_en(page, areas):
            raise ErrorPDF(f"No se pudo eliminar todo el texto de la página {n + 1}. No se aplicó la censura.")
    if not total:
        raise ErrorPDF("No hay marcas de censura.")
    return {"mensaje": f"{total} área(s) eliminada(s) de forma definitiva."}


@op
def limpiar_ocultos(doc):
    """Quita metadatos, adjuntos, JavaScript, texto oculto y miniaturas. Conserva enlaces y valores de campos."""
    if any(a.type[0] == pymupdf.PDF_ANNOT_REDACT for p in doc for a in p.annots() or []):
        raise ErrorPDF("Hay marcas de censura sin aplicar.")
    doc.scrub(redactions=False, remove_links=False, reset_fields=False, reset_responses=False)
    doc.set_metadata({})


# ---------------------------------------------------------------- optimizar y OCR

@op
def comprimir(doc, nivel="media"):
    ppp, calidad = {"baja": (200, 80), "media": (150, 65), "alta": (96, 45)}[nivel]
    doc.rewrite_images(dpi_threshold=ppp + 20, dpi_target=ppp, quality=calidad)
    doc.subset_fonts()


@op
def ocr(doc, paginas=None, idioma="spa", ppp=300, forzar=False):
    """Añade una capa de texto invisible y conserva intacta la imagen de la página."""
    import pytesseract
    from PIL import Image
    hechas = omitidas = 0
    f = fuente_base()
    for n in paginas_validas(doc, paginas):
        if not forzar and len(doc[n].get_text().strip()) > 20:
            omitidas += 1
            continue
        page = pagina(doc, n)
        pm = page.get_pixmap(dpi=int(ppp), annots=False)
        im = Image.frombytes("RGB", (pm.width, pm.height), pm.samples)
        try:
            d = pytesseract.image_to_data(im, lang=idioma, output_type=pytesseract.Output.DICT)
        except pytesseract.TesseractNotFoundError:
            raise ErrorPDF("Tesseract no está instalado. Vea el README.")
        except pytesseract.TesseractError as e:
            raise ErrorPDF(f"El OCR falló: {str(e)[:200]}")
        k = 72 / int(ppp)
        for t, x, y, w, h, c in zip(d["text"], d["left"], d["top"], d["width"], d["height"], d["conf"]):
            if not t.strip() or float(c) < 30 or w < 2 or h < 2:
                continue
            # El tamaño se ajusta al ancho de la palabra para que la selección coincida.
            z = max(2.0, min(w * k / max(f.text_length(t, 1), .01), h * k * 1.8))
            escribir(page, (x * k, (y + h) * k), t + " ", f, z, None, invisible=True)
        hechas += 1
    if not hechas:
        raise ErrorPDF("Las páginas ya tienen texto. Marque «Forzar» para reconocerlas de todos modos.")
    return {"mensaje": f"OCR en {hechas} página(s); {omitidas} omitida(s) por tener texto."}


# ---------------------------------------------------------------- conversión de entrada

EXT_IMAGEN = {"png", "jpg", "jpeg", "bmp", "gif", "tif", "tiff", "webp"}
EXT_OFFICE = {"doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp", "rtf", "csv", "html", "htm"}


def a_pdf(datos, nombre):
    """Convierte imágenes, texto y documentos de Office a PDF."""
    ext = nombre.rsplit(".", 1)[-1].lower() if "." in nombre else ""
    if datos[:1024].lstrip().startswith(b"%PDF") or ext == "pdf":
        return datos
    if ext in EXT_IMAGEN:
        from PIL import Image, ImageOps, ImageSequence
        out = pymupdf.open()
        with Image.open(io.BytesIO(datos)) as im:
            for cuadro in ImageSequence.Iterator(im):
                ppp = cuadro.info.get("dpi", (0, 0))[0]
                c = ImageOps.exif_transpose(cuadro)
                c = c.convert("RGBA") if c.mode in ("P", "LA", "RGBA") else c.convert("RGB")
                buf = io.BytesIO()
                c.save(buf, "PNG" if c.mode == "RGBA" or ext != "jpg" and ext != "jpeg" else "JPEG",
                       **({} if c.mode == "RGBA" or ext not in ("jpg", "jpeg") else {"quality": 95}))
                k = 72 / float(ppp) if ppp and ppp > 30 else min(1, 612 / c.width)
                p = out.new_page(width=c.width * k, height=c.height * k)
                p.insert_image(p.rect, stream=buf.getvalue())
        return out.tobytes(deflate=True)
    if ext in ("txt", "md"):
        texto = _decodificar(datos)
        out = pymupdf.open()
        f = fuente_base("mono")
        renglones = [r[i:i + 90] for r in texto.replace("\t", "    ").splitlines() for i in range(0, max(len(r), 1), 90)]
        for i in range(0, max(len(renglones), 1), 58):
            p = out.new_page(width=612, height=792)
            for j, r in enumerate(renglones[i:i + 58]):
                if r.strip():
                    escribir(p, (56, 60 + j * 12), r, f, 9, None)
        return out.tobytes(garbage=3, deflate=True)
    if ext in EXT_OFFICE:
        import conversion
        return conversion.office_a_pdf(datos, ext)
    raise ErrorPDF(f"No se puede convertir {nombre}: formato no admitido.")


def _decodificar(datos):
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return datos.decode(enc)
        except UnicodeDecodeError:
            pass
    return datos.decode("latin-1")
