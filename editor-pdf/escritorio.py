"""Versión de escritorio: la misma interfaz en una ventana propia, con diálogos del sistema.

Uso: EditorPDF.exe [archivo.pdf ...]
     EditorPDF.exe --autoprueba informe.txt   (comprueba el programa empaquetado)
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import os
import re
import secrets
import socket
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
import uuid
import webbrowser
from pathlib import Path

import uvicorn
from fastapi import Body

import app as servidor
import motor
from motor import ErrorPDF

TITULO = "Editor PDF"
PUERTO = 8766  # fijo para que la ventana conserve sus preferencias entre sesiones
DATOS = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "EditorPDF"
FICHA = secrets.token_hex(16)
PENDIENTES: dict[str, Path] = {}
RUTAS: dict[str, Path] = {}  # documento abierto -> archivo donde se guarda
ventana = None

servidor.CAPACIDADES["escritorio"] = True


# ---------------------------------------------------------------- archivos

def encolar(rutas):
    """Anota archivos por abrir. La interfaz solo recibe un identificador, nunca elige rutas."""
    out = []
    for r in rutas:
        i = uuid.uuid4().hex
        PENDIENTES[i] = Path(r)
        out.append({"id": i, "nombre": Path(r).name})
    return out


def escribir(ruta: Path, datos: bytes):
    """Escribe en un temporal y reemplaza, para no dañar el original si algo falla."""
    temporal = None
    try:
        with tempfile.NamedTemporaryFile(dir=ruta.parent, prefix=".editor-pdf-", delete=False) as f:
            temporal = Path(f.name)
            f.write(datos)
        os.replace(temporal, ruta)
    except OSError as e:
        if temporal:
            with contextlib.suppress(OSError):
                temporal.unlink()
        raise ErrorPDF(f"No se pudo guardar {ruta.name}. Compruebe que no esté abierto en otro programa y que "
                       "tenga permiso para escribir en esa carpeta.") from e


def pedir_destino(nombre, carpeta=None):
    import webview
    ext = Path(nombre).suffix.lstrip(".").lower()
    r = ventana.create_file_dialog(webview.FileDialog.SAVE, directory=str(carpeta or ""), save_filename=nombre,
                                   file_types=(f"Archivo {ext.upper()} (*.{ext})", "Todos los archivos (*.*)"))
    if not r:
        return None
    ruta = Path(r if isinstance(r, str) else r[0])
    return ruta if ruta.suffix else ruta.with_suffix("." + ext)


@servidor.app.post("/api/escritorio/abrir")
def api_abrir():
    import webview
    r = ventana.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True,
                                   file_types=("Documentos PDF (*.pdf)", "Todos los archivos (*.*)"))
    return encolar(r or [])


@servidor.app.get("/api/escritorio/pendientes")
def api_pendientes():
    return [{"id": i, "nombre": r.name} for i, r in list(PENDIENTES.items())]


@servidor.app.post("/api/escritorio/pendiente")
def api_pendiente(id: str = Body(), clave: str | None = Body(None)):
    ruta = PENDIENTES.get(id)
    if not ruta:
        raise ErrorPDF("El archivo ya no está pendiente.")
    try:
        datos = ruta.read_bytes()
    except OSError as e:
        PENDIENTES.pop(id, None)
        raise ErrorPDF(f"No se pudo leer {ruta.name}.") from e
    try:
        with servidor.CANDADO:
            s = servidor.abrir(ruta.name, datos, clave)
            info = s.info()
    except ErrorPDF as e:
        if not str(e).startswith("CLAVE"):
            PENDIENTES.pop(id, None)
        raise
    PENDIENTES.pop(id, None)
    if ruta.suffix.lower() == ".pdf":
        RUTAS[s.id] = ruta
    return info


@servidor.app.post("/api/escritorio/descartar")
def api_descartar(id: str = Body(embed=True)):
    PENDIENTES.pop(id, None)
    return {}


@servidor.app.post("/api/escritorio/guardar/{i}")
def api_guardar(i: str, como: bool = Body(embed=True)):
    with servidor.CANDADO:
        s = servidor.sesion(i)
        nombre = s.nombre
    ruta = RUTAS.get(i)
    if como or ruta is None:
        # Sin el candado: el diálogo puede quedar abierto mucho tiempo.
        ruta = pedir_destino(nombre + ".pdf", ruta.parent if ruta else None)
        if ruta is None:
            return {"cancelado": True}
    with servidor.CANDADO:
        s = servidor.sesion(i)
        escribir(ruta, s.salida())
        RUTAS[i], s.nombre, s.guardada = ruta, ruta.stem, s.version
        return {"info": s.info(), "mensaje": f"Guardado en {ruta}."}


@servidor.app.post("/api/escritorio/exportado")
def api_exportado(nombre: str = Body(), archivo: str = Body()):
    ruta = pedir_destino(re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", nombre))
    if ruta is None:
        return {"cancelado": True}
    escribir(ruta, motor.b64(archivo))
    return {"mensaje": f"Guardado en {ruta}."}


@servidor.app.post("/api/escritorio/imprimir/{i}")
def api_imprimir(i: str):
    """Abre el documento en el navegador predeterminado, que ofrece el diálogo de impresión."""
    servidor.sesion(i)
    webbrowser.open(f"http://127.0.0.1:{servidor.app.state.puerto}/api/doc/{i}/ver.pdf")
    return {}


@servidor.app.post("/api/escritorio/enlace")
def api_enlace(uri: str = Body(embed=True)):
    if not re.match(r"(https?://|mailto:|tel:)", uri, re.I):
        raise ErrorPDF("El enlace no es de un tipo permitido.")
    webbrowser.open(uri)
    return {}


# ---------------------------------------------------------------- una sola instancia

@servidor.app.post("/api/escritorio/entregar")
def api_entregar(ficha: str = Body(), rutas: list[str] = Body()):
    """Otra ejecución del programa entrega aquí los archivos que le pidieron abrir."""
    if not secrets.compare_digest(ficha, FICHA):
        raise ErrorPDF("Solicitud no permitida.")
    encolar(rutas)
    if ventana:
        ventana.restore()
        ventana.show()
        if rutas:
            ventana.evaluate_js("novedades()")
    return {"ok": True}


def llamar(puerto, ruta, cuerpo=None, crudo=False, espera=60):
    q = urllib.request.Request(f"http://127.0.0.1:{puerto}/api/{ruta}",
                               None if cuerpo is None else json.dumps(cuerpo).encode(),
                               {"content-type": "application/json", "x-editor-pdf": "1"})
    # Sin proxy: es una conexión al propio equipo.
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(q, timeout=espera) as r:
        d = r.read()
        return d if crudo else json.loads(d)


def entregar_a_otra(rutas):
    try:
        d = json.loads((DATOS / "instancia.json").read_text("utf-8"))
        return bool(llamar(d["puerto"], "escritorio/entregar", {"ficha": d["ficha"], "rutas": rutas}, espera=5).get("ok"))
    except Exception:
        return False


# ---------------------------------------------------------------- arranque

def iniciar_servidor():
    s = socket.socket()
    if sys.platform == "win32":
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("127.0.0.1", PUERTO))
    except OSError:
        s.bind(("127.0.0.1", 0))
    puerto = servidor.app.state.puerto = s.getsockname()[1]
    # log_config=None: sin consola, sys.stderr es None y el registro de uvicorn fallaría.
    u = uvicorn.Server(uvicorn.Config(servidor.app, log_config=None))
    threading.Thread(target=u.run, kwargs={"sockets": [s]}, daemon=True).start()
    for _ in range(200):
        if u.started:
            return puerto
        time.sleep(.05)
    raise RuntimeError("El servicio interno no inició.")


def mensaje(texto, botones=0):
    if sys.platform != "win32":
        print(texto)
        return 6
    return ctypes.windll.user32.MessageBoxW(0, texto, TITULO, botones | 0x30 | 0x10000 | 0x40000)


def tiene_webview2():
    if sys.platform != "win32":
        return True
    import winreg
    clave = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for raiz, base in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node"), (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE"),
                       (winreg.HKEY_CURRENT_USER, "Software")):
        with contextlib.suppress(OSError), winreg.OpenKey(raiz, rf"{base}\{clave}") as k:
            if winreg.QueryValueEx(k, "pv")[0] not in ("", "0.0.0.0"):
                return True
    return False


def al_cerrar():
    sin_guardar = [s.nombre for s in servidor.SESIONES.values() if s.version != s.guardada]
    if sin_guardar:
        SI_NO, SI = 0x4 | 0x100, 6
        return mensaje("Hay cambios sin guardar en:\n\n" + "\n".join(sin_guardar) + "\n\n¿Cerrar y perderlos?", SI_NO) == SI
    return True


def abrir_ventana(puerto, prueba=None):
    global ventana
    import webview
    ventana = webview.create_window(TITULO, f"http://127.0.0.1:{puerto}/", width=1360, height=880,
                                    min_size=(900, 600), text_select=True)
    ventana.events.closing += al_cerrar
    webview.start(prueba, private_mode=False, storage_path=str(DATOS / "ventana"),
                  gui="edgechromium" if sys.platform == "win32" else None)


# ---------------------------------------------------------------- autoprueba

def autoprueba(puerto, informe: Path):
    """Ejercita cada librería del paquete y la ventana real. Devuelve True si todo pasó."""
    import base64

    import pymupdf
    b64 = lambda d: base64.b64encode(d).decode()
    lineas, estado = [], {"ok": True}

    def paso(nombre, f):
        try:
            r = f()
            assert r is not False, "resultado inesperado"
            lineas.append(f"ok    {nombre}")
            return r
        except Exception as e:
            estado["ok"] = False
            detalle = e.read().decode("utf-8", "replace") if hasattr(e, "read") else traceback.format_exc()
            lineas.append(f"FALLA {nombre}: {detalle}")

    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((72, 90), "Autoprueba NIT 900.123.456-7")
    for f in range(3):
        for c in range(2):
            r = pymupdf.Rect(72 + c * 120, 120 + f * 24, 192 + c * 120, 144 + f * 24)
            p.draw_rect(r)
            p.insert_text((r.x0 + 4, r.y1 - 7), f"{f}{c}1.234")
    doc = paso("abrir", lambda: llamar(puerto, "abrir", {"nombre": "p.pdf", "archivo": b64(d.tobytes())}))
    if doc:
        i = doc["id"]
        paso("interfaz incluida", lambda: b"novedades" in urllib.request.build_opener(urllib.request.ProxyHandler({}))
             .open(f"http://127.0.0.1:{puerto}/static/app.js").read())
        paso("dibujar página", lambda: llamar(puerto, f"doc/{i}/pagina/0", crudo=True).startswith(b"\x89PNG"))
        paso("editar", lambda: llamar(puerto, f"doc/{i}/op/agregar_texto", {"pagina_n": 0, "x": 72, "y": 300, "texto": "Año €"}))
        paso("girar", lambda: llamar(puerto, f"doc/{i}/op/rotar", {"paginas": [0], "grados": 90}))
        paso("censurar", lambda: llamar(puerto, f"doc/{i}/op/buscar_censura", {"patron": "documento"})
             and llamar(puerto, f"doc/{i}/op/aplicar_censura", {}))
        paso("sello", lambda: llamar(puerto, f"doc/{i}/op/anotar", {"pagina_n": 0, "tipo": "sello", "area": [300, 300, 400, 340], "contenido": "OK"}))
        for f in ("docx", "xlsx", "pptx", "png", "jpg", "txt", "html", "pdf"):
            paso(f"exportar {f}", lambda f=f: len(llamar(puerto, f"doc/{i}/exportar", {"formato": f}, crudo=True)) > 20)

        def firmar():
            p12 = llamar(puerto, "certificado", {"nombre": "Prueba", "clave": "clave123"}, crudo=True)
            llamar(puerto, f"doc/{i}/firmar", {"certificado": b64(p12), "clave": "clave123", "pagina_n": 0, "area": [300, 400, 460, 460]})
            return llamar(puerto, f"doc/{i}/firmas")[0]["integra"]
        paso("firmar y validar", firmar)

        def guardar():
            with tempfile.TemporaryDirectory() as t:
                RUTAS[i] = Path(t) / "Año ñ.pdf"
                llamar(puerto, f"escritorio/guardar/{i}", {"como": False})
                llamar(puerto, f"escritorio/guardar/{i}", {"como": False})
                return RUTAS.pop(i).read_bytes().startswith(b"%PDF")
        paso("guardar en disco", guardar)

    def probar_ventana():
        def comprobar():
            for _ in range(60):
                if ventana.evaluate_js("typeof E === 'object' && document.querySelectorAll('.hoja img').length > 0"
                                       " && document.querySelector('.hoja img').naturalWidth > 0"):
                    return True
                time.sleep(.5)
            return False
        paso("ventana muestra el documento", comprobar)
        informe.write_text("\n".join(lineas) + f"\nRESULTADO {'OK' if estado['ok'] else 'FALLA'}\n", "utf-8")
        for s in servidor.SESIONES.values():
            s.guardada = s.version
        ventana.destroy()

    informe.write_text("\n".join(lineas) + "\nRESULTADO INCOMPLETO\n", "utf-8")
    if sys.platform == "win32":
        abrir_ventana(puerto, probar_ventana)
    else:
        informe.write_text("\n".join(lineas) + f"\nRESULTADO {'OK' if estado['ok'] else 'FALLA'} (sin ventana)\n", "utf-8")
    return estado["ok"]


def main():
    args = sys.argv[1:]
    if args[:1] == ["--autoprueba"]:
        sys.exit(0 if autoprueba(iniciar_servidor(), Path(args[1]).resolve()) else 1)
    rutas = [str(Path(a).resolve()) for a in args if not a.startswith("-")]
    if entregar_a_otra(rutas):
        return
    if not tiene_webview2():
        mensaje("Falta el componente Microsoft Edge WebView2. Se abrirá la página de descarga; "
                "instale «Evergreen Bootstrapper» y abra de nuevo el programa.")
        webbrowser.open("https://developer.microsoft.com/microsoft-edge/webview2/")
        return
    DATOS.mkdir(parents=True, exist_ok=True)
    encolar(rutas)
    puerto = iniciar_servidor()
    instancia = DATOS / "instancia.json"
    instancia.write_text(json.dumps({"puerto": puerto, "ficha": FICHA}), "utf-8")
    try:
        abrir_ventana(puerto)
    finally:
        with contextlib.suppress(OSError):
            instancia.unlink()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        with contextlib.suppress(OSError):
            DATOS.mkdir(parents=True, exist_ok=True)
            (DATOS / "error.txt").write_text(traceback.format_exc(), "utf-8")
        mensaje(f"El programa no pudo iniciar. El detalle quedó en {DATOS / 'error.txt'}")
        sys.exit(1)
