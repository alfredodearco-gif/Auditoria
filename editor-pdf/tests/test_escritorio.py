import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from test_editor import H, b64, conversion, ejemplo, servidor  # noqa: E402

import escritorio  # noqa: E402


@pytest.fixture
def esc(monkeypatch):
    servidor.SESIONES.clear()
    escritorio.PENDIENTES.clear()
    escritorio.RUTAS.clear()
    respuesta = {"r": None}
    monkeypatch.setattr(escritorio, "ventana", types.SimpleNamespace(
        create_file_dialog=lambda *a, **k: respuesta["r"], restore=lambda: None, show=lambda: None,
        evaluate_js=lambda s: respuesta.update(js=s)))
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace(FileDialog=types.SimpleNamespace(OPEN=1, SAVE=2)))
    with TestClient(servidor.app, base_url="http://127.0.0.1", headers=H, raise_server_exceptions=False) as c:
        c.dialogo = respuesta
        yield c


def abrir(c, ruta, **k):
    c.dialogo["r"] = (str(ruta),)
    p = c.post("/api/escritorio/abrir", json={}).json()[0]
    return c.post("/api/escritorio/pendiente", json={"id": p["id"], **k})


def test_abrir_editar_y_guardar_sobre_el_original(esc, tmp_path):
    f = tmp_path / "Año ñ.pdf"
    f.write_bytes(ejemplo())
    i = abrir(esc, f).json()["id"]
    esc.post(f"/api/doc/{i}/op/rotar", json={"paginas": [0], "grados": 90})
    esc.dialogo["r"] = None  # Guardar no debe preguntar
    r = esc.post(f"/api/escritorio/guardar/{i}", json={"como": False}).json()
    assert not r["info"]["sin_guardar"] and f.read_bytes() == servidor.SESIONES[i].datos
    assert [x.name for x in tmp_path.iterdir()] == [f.name]


def test_guardar_como_y_cancelar(esc, tmp_path):
    f = tmp_path / "a.pdf"
    f.write_bytes(ejemplo())
    i = abrir(esc, f).json()["id"]
    esc.dialogo["r"] = None
    assert esc.post(f"/api/escritorio/guardar/{i}", json={"como": True}).json() == {"cancelado": True}
    esc.dialogo["r"] = str(tmp_path / "b")
    assert esc.post(f"/api/escritorio/guardar/{i}", json={"como": True}).json()["info"]["nombre"] == "b"
    assert (tmp_path / "b.pdf").exists() and escritorio.RUTAS[i].name == "b.pdf"


def test_documento_convertido_no_sobrescribe_el_origen(esc, tmp_path):
    f = tmp_path / "nota.txt"
    f.write_text("hola")
    i = abrir(esc, f).json()["id"]
    esc.dialogo["r"] = None
    assert esc.post(f"/api/escritorio/guardar/{i}", json={"como": False}).json() == {"cancelado": True}
    assert f.read_text() == "hola"


def test_fallo_al_guardar_conserva_el_original(esc, tmp_path, monkeypatch):
    f = tmp_path / "a.pdf"
    f.write_bytes(ejemplo())
    antes = f.read_bytes()
    i = abrir(esc, f).json()["id"]
    esc.post(f"/api/doc/{i}/op/rotar", json={"paginas": [0], "grados": 90})
    monkeypatch.setattr(escritorio.os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError()))
    r = esc.post(f"/api/escritorio/guardar/{i}", json={"como": False})
    assert r.status_code == 400 and "otro programa" in r.json()["error"]
    assert f.read_bytes() == antes and len(list(tmp_path.iterdir())) == 1
    assert servidor.SESIONES[i].info()["sin_guardar"]


def test_clave_y_pendientes(esc, tmp_path):
    f = tmp_path / "c.pdf"
    f.write_bytes(conversion.cifrar(ejemplo(), {"apertura": "a", "propietario": "b", "permisos": 4}))
    esc.dialogo["r"] = (str(f),)
    p = esc.post("/api/escritorio/abrir", json={}).json()[0]
    for clave, error in ((None, "CLAVE"), ("x", "CLAVE_MAL")):
        assert esc.post("/api/escritorio/pendiente", json={"id": p["id"], "clave": clave}).json()["error"] == error
    assert esc.post("/api/escritorio/pendiente", json={"id": p["id"], "clave": "b"}).status_code == 200
    assert not esc.get("/api/escritorio/pendientes").json()


def test_exportar_enlaces_e_instancia(esc, tmp_path, monkeypatch):
    esc.dialogo["r"] = (str(tmp_path / "x.xlsx"),)
    assert "Guardado" in esc.post("/api/escritorio/exportado", json={"nombre": "x.xlsx", "archivo": b64(b"PK")}).json()["mensaje"]
    assert (tmp_path / "x.xlsx").read_bytes() == b"PK"
    abiertos = []
    monkeypatch.setattr(escritorio.webbrowser, "open", abiertos.append)
    assert esc.post("/api/escritorio/enlace", json={"uri": "file:///c:/x.exe"}).status_code == 400
    assert esc.post("/api/escritorio/enlace", json={"uri": "https://a.co"}).status_code == 200 and abiertos == ["https://a.co"]
    assert esc.post("/api/escritorio/entregar", json={"ficha": "x", "rutas": ["a.pdf"]}).status_code == 400
    assert esc.post("/api/escritorio/entregar", json={"ficha": escritorio.FICHA, "rutas": ["a.pdf"]}).status_code == 200
    assert esc.dialogo["js"] == "novedades()" and len(escritorio.PENDIENTES) == 1
