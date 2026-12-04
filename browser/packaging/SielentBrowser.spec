# Build with 64-bit CPython 3.12 on Windows, using packaging/build.ps1.
from pathlib import Path
from importlib.metadata import distribution
import sys
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

packaging_dir = Path(SPECPATH)
root = packaging_dir.parent
icon = str(packaging_dir / "sielent.ico")
datas = [
    (str(root / "sielent" / "native" / "SielentTabs.exe"), "sielent/native"),
    (str(root / "sielent" / "static"), "sielent/static"),
    (str(Path(sys.base_prefix) / "LICENSE.txt"), "licenses/python"),
    (str(Path(sys.base_prefix) / "tcl/tk8.6/license.terms"), "licenses/tk"),
    (str(packaging_dir / "notices"), "licenses"),
]
for pkg in ("websocket-client", "psutil", "pyinstaller"):
    dist = distribution(pkg)
    for member in dist.files:
        if member.name.lower() in {"license", "copying.txt"}:
            datas.append((str(dist.locate_file(member)), "licenses/" + pkg))

analysis = Analysis(
    [str(packaging_dir / "entry.py")],
    pathex=[str(root)], datas=datas,
    excludes=["PIL", "IPython", "numpy", "scipy", "cryptography", "python_socks", "socks",
              "wsaccel", "readline", "pyreadline3", "win32api", "win32evtlog", "win32evtlogutil", "pywintypes"],
)
pyz = PYZ(analysis.pure)


def program(name, console):
    strings = {
        "FileDescription": "SIELENT BROWSER command line" if console else "SIELENT BROWSER workspace",
        "FileVersion": "1.3.0.0", "ProductVersion": "1.3.0.0", "ProductName": "SIELENT BROWSER",
        "InternalName": name, "OriginalFilename": name + ".exe",
    }
    version = VSVersionInfo(
        FixedFileInfo(filevers=(1, 3, 0, 0), prodvers=(1, 3, 0, 0), OS=0x40004, fileType=1),
        [StringFileInfo([StringTable("040904b0", [StringStruct(k, v) for k, v in strings.items()])]),
         VarFileInfo([VarStruct("Translation", [0x0409, 1200])])],
    )
    return EXE(pyz, analysis.scripts, [], exclude_binaries=True, name=name, icon=icon,
               version=version, console=console, upx=False)


gui = program("SielentBrowser", console=False)
cli = program("sielent", console=True)
bundle = COLLECT(gui, cli, analysis.binaries, analysis.datas, name="SielentBrowser", upx=False)
