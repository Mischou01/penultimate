# PyInstaller spec for the Windows build: `pyinstaller packaging/penultimate.spec`
# from the repo root, with the app's dependencies installed.
#
# One folder rather than one file: a single .exe unpacks all of Qt, numpy,
# matplotlib and sympy into a temp folder on every launch, which costs seconds
# before a window appears.
from pathlib import Path

root = Path(SPECPATH).parent

a = Analysis(
    [str(root / "packaging" / "launcher.py")],
    pathex=[str(root)],
    # pyproject.toml lands beside src/, where updater.installed_version() looks.
    datas=[
        (str(root / "src" / "assets"), "src/assets"),
        (str(root / "pyproject.toml"), "."),
    ],
    excludes=["tkinter"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    exclude_binaries=True,
    name="Penultimate",
    icon=str(root / "src" / "assets" / "app_icon.png"),
    console=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Penultimate")
