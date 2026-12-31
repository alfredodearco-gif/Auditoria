# PyInstaller: ejecutar desde editor-pdf con  pyinstaller windows/EditorPDF.spec
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

raiz = Path(SPECPATH).parent
datas, binaries, hiddenimports = [(str(raiz / "static"), "static")], [], ["app", "motor", "conversion"]
# Librerías que cargan plantillas o módulos en tiempo de ejecución.
for paquete in ("pdf2docx", "docx", "pptx", "pyhanko", "pyhanko_certvalidator", "tzdata"):
    try:
        d, b, h = collect_all(paquete)
    except Exception:
        continue
    datas += d
    binaries += b
    hiddenimports += h
hiddenimports += collect_submodules("uvicorn")

a = Analysis([str(raiz / "escritorio.py")], pathex=[str(raiz)], datas=datas, binaries=binaries,
             hiddenimports=hiddenimports, excludes=["tkinter", "matplotlib", "pytest", "IPython"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="EditorPDF", console=False, upx=False,
          icon=str(raiz / "windows" / "icono.ico"))
COLLECT(exe, a.binaries, a.datas, name="EditorPDF", upx=False)
