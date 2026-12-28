import base64
import io
import sys
import zipfile
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent.parent))
import app as servidor  # noqa: E402
import conversion  # noqa: E402
import motor  # noqa: E402

H = {"x-editor-pdf": "1"}


@pytest.fixture
def api():
    servidor.SESIONES.clear()
    with TestClient(servidor.app, base_url="http://127.0.0.1", headers=H, raise_server_exceptions=False) as c:
        yield c


def png(color=(200, 30, 30), tam=(60, 30)):
    b = io.BytesIO()
    Image.new("RGB", tam, color).save(b, "PNG")
    return b.getvalue()


def b64(d):
    return base64.b64encode(d).decode()


def ejemplo(paginas=1, rot=0, crop=None, media=None):
    d = pymupdf.open()
    for i in range(paginas):
        p = d.new_page(width=600, height=800)
        p.insert_text((100, 100), "Empresa Ejemplo NIT 900.123.456-7", fontsize=12)
        p.insert_text((100, 113), f"Renglón vecino {i + 1}", fontsize=12)
        p.insert_image(pymupdf.Rect(100, 300, 200, 350), stream=png())
        p.insert_image(pymupdf.Rect(300, 300, 400, 350), stream=png())
        p.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(100, 88, 200, 104), "uri": "https://a.co"})
        if media:
            p.set_mediabox(pymupdf.Rect(media))
        if crop:
            p.set_cropbox(pymupdf.Rect(crop))
        p.set_rotation(rot)
    return d.tobytes()


def abrir(api, datos, nombre="x.pdf", **k):
    r = api.post("/api/abrir", json={"nombre": nombre, "archivo": b64(datos), **k})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def op(api, i, nombre, /, **k):
    r = api.post(f"/api/doc/{i}/op/{nombre}", json=k)
    assert r.status_code == 200, r.text
    return r.json()


def cont(api, i, n=0):
    return api.get(f"/api/doc/{i}/contenido/{n}").json()


def salida(api, i):
    return api.post(f"/api/doc/{i}/guardar").content


def pdf(api, i):
    return pymupdf.open(stream=salida(api, i))


def linea(api, i, contiene):
    return next(o for o in cont(api, i)["objetos"] if o["tipo"] == "linea" and contiene in o["texto"])


CASOS = [(0, None), (90, None), (180, None), (270, None), (0, (50, 40, 500, 700)), (90, (50, 40, 500, 700))]


@pytest.mark.parametrize("rot,crop", CASOS)
def test_editar_linea_no_toca_vecinos_ni_enlaces(api, rot, crop):
    i = abrir(api, ejemplo(rot=rot, crop=crop))
    antes = linea(api, i, "NIT")
    vecino = linea(api, i, "vecino")["bbox"]
    op(api, i, "editar_texto", pagina_n=0, lineas_bbox=[antes["bbox"]], texto="Compañía Núñez € 5")
    des = linea(api, i, "Núñez")
    assert des["texto"].strip() == "Compañía Núñez € 5"
    eje = 0 if rot in (90, 270) else 1
    assert abs(des["bbox"][eje] - antes["bbox"][eje]) < 5
    assert linea(api, i, "vecino")["bbox"] == pytest.approx(vecino, abs=.5)
    assert len(cont(api, i)["enlaces"]) == 1
    assert "NIT" not in pdf(api, i)[0].get_text()


def test_editar_linea_en_blanco_borra_y_mover_desplaza(api):
    i = abrir(api, ejemplo())
    l = linea(api, i, "NIT")
    op(api, i, "editar_texto", pagina_n=0, lineas_bbox=[l["bbox"]], texto=l["texto"], dx=20, dy=200)
    assert linea(api, i, "NIT")["bbox"][1] == pytest.approx(l["bbox"][1] + 200, abs=3)
    op(api, i, "editar_texto", pagina_n=0, lineas_bbox=[linea(api, i, "NIT")["bbox"]], texto="")
    assert "NIT" not in pdf(api, i)[0].get_text()


def test_reemplazar_conserva_fragmentos_de_la_linea(api):
    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((72, 72), "Año ", fontname="hebo", fontsize=12)
    p.insert_text((100, 72), "2024 cerrado", fontname="tiro", fontsize=12)
    i = abrir(api, d.tobytes())
    op(api, i, "reemplazar", buscar="2024", por="2025")
    spans = [s for _, _, s in motor.lineas(pdf(api, i)[0])]
    assert "2025 cerrado" in "".join(s["text"] for s in spans)
    assert any("Bold" in s["font"] and "Año" in s["text"] for s in spans)


@pytest.mark.parametrize("rot,crop", CASOS)
def test_imagen_se_mueve_sola_la_elegida(api, rot, crop):
    i = abrir(api, ejemplo(rot=rot, crop=crop))
    ims = [o for o in cont(api, i)["objetos"] if o["tipo"] == "imagen"]
    assert len(ims) == 2
    op(api, i, "mover_imagen", pagina_n=0, indice=0, destino=[20, 200, 120, 260])
    n = [o for o in cont(api, i)["objetos"] if o["tipo"] == "imagen"]
    assert n[0]["bbox"] == pytest.approx([20, 200, 120, 260], abs=.1)
    assert n[1]["bbox"] == pytest.approx(ims[1]["bbox"], abs=.1)
    real = [list(x["bbox"]) for x in pdf(api, i)[0].get_image_info()]
    assert any(r == pytest.approx([20, 200, 120, 260], abs=.5) for r in real)
    op(api, i, "borrar_imagen", pagina_n=0, indice=0)
    assert len([o for o in cont(api, i)["objetos"] if o["tipo"] == "imagen"]) == 1


@pytest.mark.parametrize("rot,crop", CASOS)
def test_censura_elimina_de_verdad(api, rot, crop):
    i = abrir(api, ejemplo(rot=rot, crop=crop))
    b = linea(api, i, "NIT")["bbox"]
    op(api, i, "anotar", pagina_n=0, tipo="nota", puntos=[[b[0], b[1]]], contenido="secreto en nota")
    op(api, i, "crear_campo", pagina_n=0, tipo="texto", nombre="c", area=[b[0], b[1], b[0] + 14, b[1] + 14])
    r = op(api, i, "buscar_censura", patron="documento")
    assert "1 coincidencia" in r["mensaje"]
    assert "900.123.456-7" in pdf(api, i)[0].get_text()
    op(api, i, "marcar_censura", pagina_n=0, rects=[b])
    op(api, i, "aplicar_censura")
    datos = salida(api, i)
    d = pymupdf.open(stream=datos)
    assert "900" not in d[0].get_text() and "vecino" in d[0].get_text()
    crudo = b"".join(d.xref_stream(x) or b"" for x in range(1, d.xref_length()) if d.xref_is_stream(x)) \
        + b"".join(d.xref_object(x).encode() for x in range(1, d.xref_length()))
    assert b"secreto" not in crudo and b"900.123" not in crudo


def test_editar_texto_conserva_marcas_de_censura(api):
    i = abrir(api, ejemplo())
    op(api, i, "marcar_censura", pagina_n=0, rects=[[100, 300, 150, 320]])
    op(api, i, "editar_texto", pagina_n=0, lineas_bbox=[linea(api, i, "vecino")["bbox"]], texto="otro")
    assert [c["tipo"] for c in cont(api, i)["comentarios"]] == ["Redact"]
    assert "NIT" in pdf(api, i)[0].get_text()


def test_paginas(api):
    i = abrir(api, ejemplo(4))
    op(api, i, "ordenar", orden=[3, 0, 1, 2])
    assert "vecino 4" in pdf(api, i)[0].get_text()
    op(api, i, "eliminar_paginas", paginas=[0])
    op(api, i, "duplicar", paginas=[0, 2])
    assert ["vecino 1", "vecino 1", "vecino 2", "vecino 3", "vecino 3"] == \
        [next(f"vecino {k}" for k in range(1, 5) if f"vecino {k}" in p.get_text()) for p in pdf(api, i)]
    op(api, i, "insertar_blanco", posicion=5)
    op(api, i, "insertar_archivo", posicion=0, archivo=b64(png()), nombre="a.png")
    assert pdf(api, i).page_count == 7
    r = op(api, i, "rotar", paginas=[1], grados=90)
    assert r["info"]["paginas"][1] == [800, 600]
    assert api.post(f"/api/doc/{i}/op/eliminar_paginas", json={"paginas": "todas"}).status_code == 400


def test_pagina_duplicada_es_independiente(api):
    i = abrir(api, ejemplo())
    op(api, i, "duplicar", paginas=[0])
    op(api, i, "editar_texto", pagina_n=1, lineas_bbox=[linea(api, i, "NIT")["bbox"]], texto="copia")
    d = pdf(api, i)
    assert "NIT" in d[0].get_text() and "NIT" not in d[1].get_text()


@pytest.mark.parametrize("rot,media", [(0, None), (90, None), (0, (-10, -20, 620, 830)), (270, (-10, -20, 620, 830))])
def test_recorte(api, rot, media):
    i = abrir(api, ejemplo(rot=rot, media=media))
    b = linea(api, i, "NIT")["bbox"]
    op(api, i, "recortar", paginas="todas", area=[b[0] - 20, b[1] - 10, b[2] + 40, b[3] + 90])
    assert linea(api, i, "NIT")["bbox"][:2] == pytest.approx([20, 10], abs=.5)
    op(api, i, "recortar", paginas="todas", area=[10, 5, b[2] - b[0] + 30, b[3] - b[1] + 60])
    assert linea(api, i, "NIT")["bbox"][:2] == pytest.approx([10, 5], abs=.5)


def test_encabezado_bates_marca_y_fondo(api):
    i = abrir(api, ejemplo(3, rot=90))
    op(api, i, "encabezado_pie", plantilla="AUD-{n} de {total}", posicion="abajo-derecha", inicio=8, digitos=5)
    op(api, i, "marca_agua", texto="BORRADOR")
    op(api, i, "marca_agua", archivo=b64(png()), opacidad=.3, detras=True)
    op(api, i, "fondo", color_fondo="#fff8e0")
    d = pdf(api, i)
    assert "AUD-00010 de 3" in d[2].get_text() and "BORRADOR" in d[0].get_text()
    b = next(w for w in d[2].get_text("words") if w[4].startswith("AUD"))
    assert b[1] > d[2].rect.height - 50


@pytest.mark.parametrize("rot", [0, 90])
def test_comentarios(api, rot):
    i = abrir(api, ejemplo(rot=rot))
    b = linea(api, i, "NIT")["bbox"]
    for t in motor.MARCAS:
        op(api, i, "marcar", pagina_n=0, tipo=t, rects=[b], contenido=t, autor="Yo")
    a = [200, 400, 320, 440]
    for t in ("rectangulo", "elipse", "caja_texto", "sello"):
        op(api, i, "anotar", pagina_n=0, tipo=t, area=a, contenido="APROBADO", autor="Yo")
    op(api, i, "anotar", pagina_n=0, tipo="dibujo", puntos=[[[10, 10], [50, 50], [80, 20]]])
    op(api, i, "anotar", pagina_n=0, tipo="flecha", puntos=[[10, 10], [90, 90]])
    op(api, i, "anotar", pagina_n=0, tipo="nota", puntos=[[300, 200]], contenido="Ver soporte")
    cs = cont(api, i)["comentarios"]
    assert len(cs) == 11
    assert {"Yo"} == {c["autor"] for c in cs if c["contenido"] == "APROBADO"}
    nota = next(c for c in cs if c["tipo"] == "Text")
    op(api, i, "editar_comentario", pagina_n=0, xref=nota["xref"], contenido="Corregido", dx=30, dy=0)
    nota2 = next(c for c in cont(api, i)["comentarios"] if c["tipo"] == "Text")
    assert nota2["contenido"] == "Corregido" and nota2["bbox"][0] == pytest.approx(nota["bbox"][0] + 30, abs=1)
    sello = next(c for c in cs if c["tipo"] == "Stamp")
    assert sello["bbox"] == pytest.approx(a, abs=8)
    op(api, i, "borrar_comentario", pagina_n=0, xref=nota2["xref"])
    assert len(api.get(f"/api/doc/{i}/comentarios").json()) == 10
    op(api, i, "borrar_comentarios")
    assert not cont(api, i)["comentarios"]


@pytest.mark.parametrize("rot", [0, 90])
def test_formularios(api, rot):
    i = abrir(api, ejemplo(rot=rot))
    op(api, i, "crear_campo", pagina_n=0, tipo="texto", nombre="nombre", area=[50, 400, 200, 420])
    op(api, i, "crear_campo", pagina_n=0, tipo="casilla", nombre="acepta", area=[50, 440, 65, 455])
    op(api, i, "crear_campo", pagina_n=0, tipo="desplegable", nombre="ciudad", area=[50, 470, 200, 490],
       opciones=["Bogotá", "Cali"])
    for n, v in (("nombre", "José Peña"), ("acepta", True), ("ciudad", "Cali")):
        c = next(c for c in cont(api, i)["campos"] if c["nombre"] == n)
        op(api, i, "llenar_campo", pagina_n=0, nombre=n, area=c["bbox"], valor=v)
    c = {c["nombre"]: c for c in cont(api, i)["campos"]}
    assert c["nombre"]["valor"] == "José Peña" and c["acepta"]["marcado"] and c["ciudad"]["valor"] == "Cali"
    assert c["nombre"]["bbox"] == pytest.approx([50, 400, 200, 420], abs=1)
    csv = api.post(f"/api/doc/{i}/exportar", json={"formato": "csv"}).content.decode("utf-8-sig")
    assert "José Peña" in csv
    op(api, i, "aplanar")
    d = pdf(api, i)
    assert not list(d[0].widgets()) and "Peña" in d[0].get_text()


def test_cifrado(api):
    i = abrir(api, ejemplo())
    r = api.post(f"/api/doc/{i}/proteger", json={"apertura": "abre", "propietario": "duena", "permisos": ["imprimir"]})
    assert r.status_code == 200
    datos = salida(api, i)
    d = pymupdf.open(stream=datos)
    assert d.needs_pass
    assert api.post("/api/abrir", json={"nombre": "x.pdf", "archivo": b64(datos)}).json()["error"] == "CLAVE"
    r = api.post("/api/abrir", json={"nombre": "x.pdf", "archivo": b64(datos), "clave": "mal"})
    assert r.json()["error"] == "CLAVE_MAL"
    lector = abrir(api, datos, clave="abre")
    r = api.post(f"/api/doc/{lector}/op/rotar", json={"paginas": [0], "grados": 90})
    assert r.status_code == 400 and "restringió" in r.json()["error"]
    assert salida(api, lector) == datos
    duena = abrir(api, datos, clave="duena")
    op(api, duena, "rotar", paginas=[0], grados=90)
    assert pdf(api, duena).needs_pass
    api.post(f"/api/doc/{duena}/proteger", json={"quitar": True})
    assert not pdf(api, duena).needs_pass


@pytest.mark.parametrize("rot,crop", CASOS)
def test_firma_digital(api, rot, crop):
    p12 = conversion.crear_certificado("Prueba Local", "", "clave123")
    i = abrir(api, ejemplo(rot=rot, crop=crop))
    area = [200, 380, 360, 440]
    base = dict(certificado=b64(p12), pagina_n=0, area=area, motivo="Revisión", imagen=b64(png()))
    assert api.post(f"/api/doc/{i}/firmar", json={**base, "clave": "mala"}).status_code == 400
    for _ in range(2):
        r = api.post(f"/api/doc/{i}/firmar", json={**base, "clave": "clave123"})
        assert r.status_code == 200, r.text
    assert cont(api, i)["campos"][0]["bbox"] == pytest.approx(area, abs=1.5)
    f = api.get(f"/api/doc/{i}/firmas").json()
    assert len(f) == 2 and all(x.get("integra") for x in f), f
    assert f[1]["cubre_todo"] and not f[1]["confiable"]
    alterado = salida(api, i).replace(b"900.123", b"900.999") if b"900.123" in salida(api, i) else None
    if alterado:
        assert not any(x.get("integra") for x in conversion.validar_firmas(alterado))
    r = api.post(f"/api/doc/{i}/op/rotar", json={"paginas": [0], "grados": 90})
    assert r.status_code == 409
    r = api.post(f"/api/doc/{i}/op/rotar", json={"paginas": [0], "grados": 90}, headers={"x-forzar": "1"})
    assert r.status_code == 200 and not r.json()["info"]["firmado"]
    assert not any(x.get("integra") for x in api.get(f"/api/doc/{i}/firmas").json())
    assert api.post(f"/api/doc/{i}/historial/deshacer").json()["firmado"]
    assert all(x["integra"] for x in api.get(f"/api/doc/{i}/firmas").json())


def test_historial(api):
    i = abrir(api, ejemplo())
    original = salida(api, i)
    r = op(api, i, "rotar", paginas=[0], grados=90)
    assert r["info"]["sin_guardar"]
    r = api.post(f"/api/doc/{i}/historial/deshacer").json()
    assert salida(api, i) == original and not r["sin_guardar"] and r["rehacer"]
    assert api.post(f"/api/doc/{i}/historial/rehacer").json()["paginas"] == [[800, 600]]


def test_exportar(api):
    d = pymupdf.open()
    p = d.new_page()
    filas = [["Cuenta", "Valor"], ["0110", "1.234.567,50"], ["NIT 9", "(2.000)"], ["=1+1", "12.5"]]
    for f, fila in enumerate(filas):
        for c, t in enumerate(fila):
            r = pymupdf.Rect(72 + c * 150, 72 + f * 24, 222 + c * 150, 96 + f * 24)
            p.draw_rect(r)
            p.insert_text((r.x0 + 4, r.y1 - 7), t)
    i = abrir(api, d.tobytes())
    from openpyxl import load_workbook
    exp = lambda **k: api.post(f"/api/doc/{i}/exportar", json=k)
    ws = load_workbook(io.BytesIO(exp(formato="xlsx").content)).worksheets[0]
    assert [[c.value for c in f] for f in ws.iter_rows()] == \
        [["Cuenta", "Valor"], ["0110", 1234567.5], ["NIT 9", -2000], ["=1+1", "12.5"]]
    assert ws["A4"].data_type == "s"
    for f, firma in dict(docx=b"PK", pptx=b"PK", png=b"\x89PNG", jpg=b"\xff\xd8", html=b"<!doc", pdf=b"%PDF").items():
        r = exp(formato=f)
        assert r.status_code == 200 and r.content.startswith(firma), (f, r.text[:200])
    assert "1.234.567,50" in exp(formato="txt").content.decode("utf-8-sig")


def test_dividir_combinar_marcadores(api):
    r = api.post("/api/combinar", json={"archivos": [{"nombre": "a.pdf", "archivo": b64(ejemplo(2))},
                                                     {"nombre": "b.png", "archivo": b64(png())},
                                                     {"nombre": "c.txt", "archivo": b64("Año\n\nfin".encode())}]})
    assert r.status_code == 200, r.text
    i = r.json()["id"]
    assert [m[1:3] for m in r.json()["marcadores"]] == [["a", 1], ["b", 3], ["c", 4]]
    for modo, n in (("cada", 2), ("marcadores", 3)):
        z = api.post(f"/api/doc/{i}/exportar", json={"formato": "dividir", "modo": modo, "valor": 2}).content
        assert len(zipfile.ZipFile(io.BytesIO(z)).namelist()) == n
    op(api, i, "marcadores", lista=[[3, "Uno", 1], [2, "Dos", 99]])
    assert [m[:3] for m in pdf(api, i).get_toc()] == [[1, "Uno", 1], [2, "Dos", 4]]


def test_comparar(api):
    a, b = abrir(api, ejemplo()), abrir(api, ejemplo())
    op(api, b, "reemplazar", buscar="Ejemplo", por="Modelo")
    r = api.post("/api/comparar", json={"a": a, "b": b}).json()
    assert [(c["tipo"], c["antes"], c["despues"]) for c in r["cambios"]] == [("cambio", "Ejemplo", "Modelo")]


@pytest.mark.skipif(not conversion.tesseract(), reason="Tesseract no instalado")
@pytest.mark.parametrize("rot", [0, 90])
def test_ocr_ubica_las_palabras(api, rot):
    src = pymupdf.open(stream=ejemplo())
    d = pymupdf.open()
    p = d.new_page(width=600, height=800)
    p.insert_image(p.rect, stream=src[0].get_pixmap(dpi=200).tobytes("png"))
    i = abrir(api, d.tobytes())
    if rot:
        # Página escaneada de lado que se ve derecha gracias a la rotación.
        d2 = pymupdf.open()
        p = d2.new_page(width=800, height=600)
        p.insert_image(p.rect, stream=src[0].get_pixmap(dpi=200).tobytes("png"), rotate=90)
        p.set_rotation(90)
        i = abrir(api, d2.tobytes())
    op(api, i, "ocr", idioma="spa")
    ws = {w[4]: w for w in cont(api, i)["palabras"]}
    real = next(w for w in src[0].get_text("words") if w[4] == "Empresa")
    assert "Empresa" in ws, list(ws)
    assert ws["Empresa"][:4] == pytest.approx(real[:4], abs=6)


def test_comprimir_metadatos_adjuntos_limpiar(api):
    im = Image.effect_noise((1600, 1600), 60).convert("RGB")
    b = io.BytesIO()
    im.save(b, "JPEG", quality=95)
    d = pymupdf.open()
    d.new_page().insert_image(pymupdf.Rect(50, 50, 300, 300), stream=b.getvalue())
    i = abrir(api, d.tobytes())
    antes = len(salida(api, i))
    op(api, i, "comprimir", nivel="alta")
    assert len(salida(api, i)) < antes / 3
    op(api, i, "metadatos", titulo="Informe", autor="A")
    op(api, i, "adjuntar", nombre="n.txt", archivo=b64(b"hola"))
    assert api.get(f"/api/doc/{i}/adjunto", params={"nombre": "n.txt"}).content == b"hola"
    assert pdf(api, i).metadata["title"] == "Informe"
    op(api, i, "limpiar_ocultos")
    d = pdf(api, i)
    assert not d.embfile_names() and not d.metadata["title"]


def test_enlaces_buscar_render(api):
    i = abrir(api, ejemplo(2))
    op(api, i, "agregar_enlace", pagina_n=0, area=[10, 10, 50, 50], destino=1)
    op(api, i, "borrar_enlace", pagina_n=0, area=[100, 88, 200, 104])
    e = cont(api, i)["enlaces"]
    assert len(e) == 1 and e[0]["destino"] == 1
    assert api.post(f"/api/doc/{i}/op/agregar_enlace",
                    json={"pagina_n": 0, "area": [1, 1, 9, 9], "uri": "javascript:x"}).status_code == 400
    assert len(api.get(f"/api/doc/{i}/buscar", params={"q": "vecino"}).json()) == 2
    assert api.get(f"/api/doc/{i}/pagina/0?z=2").content.startswith(b"\x89PNG")


@pytest.mark.skipif(not conversion.libreoffice(), reason="LibreOffice no instalado")
def test_office(api):
    from openpyxl import Workbook
    wb = Workbook()
    wb.active["A1"] = "Balance"
    b = io.BytesIO()
    wb.save(b)
    assert "Balance" in pdf(api, abrir(api, b.getvalue(), "libro.xlsx"))[0].get_text()


def test_seguridad(api):
    assert api.post("/api/nuevo", json={"ancho": 100, "alto": 100}, headers={"x-editor-pdf": "0"}).status_code == 403
    assert api.get("/api/estado", headers={"host": "malo.com"}).status_code == 403
    assert api.post("/api/abrir", json={"nombre": "x.pdf", "archivo": b64(b"basura")}).status_code == 400
    i = abrir(api, ejemplo())
    assert api.post(f"/api/doc/{i}/op/__init__", json={}).status_code == 400
    assert api.post(f"/api/doc/{i}/op/rotar", json={"otra": 1}).status_code == 400


@pytest.mark.parametrize("rot,crop,media", [(r, c, m) for r in (0, 90, 180, 270) for c in (None, (50, 60, 500, 700))
                                            for m in (None, (-10, -20, 620, 830))])
def test_texto_queda_donde_se_pide(api, rot, crop, media):
    i = abrir(api, ejemplo(rot=rot, crop=crop, media=media))
    op(api, i, "agregar_texto", pagina_n=0, x=150, y=200, texto="AQUI", tam=20)
    op(api, i, "marca_agua", texto="AGUA", angulo=45, tam=40)
    op(api, i, "insertar_imagen", pagina_n=0, area=[210, 220, 270, 250], archivo=b64(png()))
    ws = {w[4]: w for w in cont(api, i)["palabras"]}
    assert ws["AQUI"][0] == pytest.approx(150, abs=2) and ws["AQUI"][3] == pytest.approx(224, abs=4)
    ancho, alto = pdf(api, i)[0].rect.br
    a = ws["AGUA"]
    assert ((a[0] + a[2]) / 2, (a[1] + a[3]) / 2) == pytest.approx((ancho / 2, alto / 2), abs=6)
    im = [o["bbox"] for o in cont(api, i)["objetos"] if o["tipo"] == "imagen"][-1]
    assert im == pytest.approx([210, 220, 270, 250], abs=1)


def test_censura_borra_pixeles_de_un_escaneo(api):
    d = pymupdf.open()
    p = d.new_page(width=600, height=800)
    p.insert_image(p.rect, stream=pymupdf.open(stream=ejemplo())[0].get_pixmap(dpi=100).tobytes("png"))
    i = abrir(api, d.tobytes())
    op(api, i, "marcar_censura", pagina_n=0, rects=[[90, 85, 320, 104]], color_relleno="#ffffff")
    op(api, i, "aplicar_censura")
    d = pdf(api, i)
    im = pymupdf.Pixmap(d, d[0].get_images()[0][0])
    k = im.width / 600
    zona = {im.pixel(x, y) for x in range(int(95 * k), int(315 * k)) for y in range(int(88 * k), int(101 * k))}
    assert len(zona) == 1


def test_descifrar_no_corrompe_cadenas(api):
    import pikepdf
    datos = conversion.cifrar(ejemplo(), {"apertura": "a", "propietario": "b", "permisos": 4})
    for clave in ("a", "b"):
        i = abrir(api, datos, clave=clave)
        with pikepdf.open(io.BytesIO(servidor.SESIONES[i].datos)) as p:
            assert p.pages[0].Annots[0].A.URI == "https://a.co"
    op(api, i, "rotar", paginas=[0], grados=90)
    assert cont(api, i)["enlaces"][0]["uri"] == "https://a.co"


def test_censura_no_desplaza_el_resto_del_renglon(api):
    d = pymupdf.open()
    d.new_page().insert_text((72, 100), "NIT 900.123.456-7 - correo fin")
    i = abrir(api, d.tobytes())
    x = {w[4]: w[0] for w in cont(api, i)["palabras"]}
    op(api, i, "buscar_censura", patron="documento")
    op(api, i, "aplicar_censura")
    y = {w[4]: w[0] for w in cont(api, i)["palabras"]}
    assert "900.123.456-7" not in y and y["fin"] == pytest.approx(x["fin"], abs=.2)


def test_patron_documento_ignora_cifras_con_decimales(api):
    d = pymupdf.open()
    d.new_page().insert_text((72, 100), "Total 1.234.567,00 cc 1.234.567 y 52123456")
    i = abrir(api, d.tobytes())
    assert "2 coincidencia" in op(api, i, "buscar_censura", patron="documento")["mensaje"]


def test_el_texto_de_un_campo_no_se_ofrece_como_texto_editable(api):
    i = abrir(api, ejemplo())
    op(api, i, "crear_campo", pagina_n=0, tipo="texto", nombre="c", area=[50, 400, 200, 420])
    op(api, i, "llenar_campo", pagina_n=0, nombre="c", area=[50, 400, 200, 420], valor="VALOR")
    assert not any("VALOR" in o.get("texto", "") for o in cont(api, i)["objetos"])


@pytest.mark.parametrize("rot", [90, 180, 270])
@pytest.mark.parametrize("crop,media", [(None, None), ((50, 60, 500, 700), None), ((50, 60, 500, 700), (-10, -20, 620, 830))])
def test_hornear_rotacion_no_cambia_el_aspecto(rot, crop, media):
    d = pymupdf.open(stream=ejemplo(crop=crop, media=media))
    p = d[0]
    p.add_highlight_annot(pymupdf.Rect(60, 40, 200, 60))
    p.add_freetext_annot(pymupdf.Rect(60, 420, 200, 450), "Texto libre", fontsize=11)
    p.add_ink_annot([[(100, 480), (150, 520), (200, 480)]])
    p.add_line_annot((220, 420), (300, 500))
    for tipo, nombre, r, valor in ((pymupdf.PDF_WIDGET_TYPE_TEXT, "a", (60, 540, 200, 560), "Valor"),
                                   (pymupdf.PDF_WIDGET_TYPE_CHECKBOX, "b", (220, 540, 240, 560), True)):
        w = pymupdf.Widget()
        w.field_type, w.field_name, w.rect, w.field_value = tipo, nombre, pymupdf.Rect(r), valor
        p.add_widget(w)
    p.set_rotation(rot)
    datos = d.tobytes()
    a = pymupdf.open(stream=datos)[0].get_pixmap()
    h = pymupdf.open(stream=motor.hornear(datos))
    b = h[0].get_pixmap()
    assert h[0].rotation == 0 and (a.width, a.height) == (b.width, b.height)
    distintos = sum(abs(x - y) > 100 for x, y in zip(a.samples, b.samples))
    assert distintos < len(a.samples) * .001
    # Al llenar el campo, el valor nuevo debe quedar con la orientación del original.
    campo = next(c for c in motor.campos(h[0]) if c["nombre"] == "a")
    motor.llenar_campo(h, 0, "a", campo["bbox"], "Valor")
    c = h[0].get_pixmap()
    assert sum(abs(x - y) > 100 for x, y in zip(a.samples, c.samples)) < len(a.samples) * .002
