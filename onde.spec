# Fabrique dist/Onde/Onde.exe :  .venv\Scripts\python -m PyInstaller --noconfirm onde.spec
# Un dossier plutôt qu'un fichier unique : démarrage immédiat, et moins de fausses alertes d'antivirus.
import json
import re
import sys
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo,
                                                 VarStruct, VSVersionInfo)

import comtypes.client

comtypes.client.GetModule("UIAutomationCore.dll")  # fabrique le module à embarquer

COMPOSANTS = ("bottle", "cffi", "clr_loader", "comtypes", "numpy", "proxy_tools", "psutil", "pycaw", "pyinstaller", "pynacl", "pythonnet",
              "pywebview", "typing_extensions", "setuptools")
identite = json.loads(Path("onde/identite.json").read_text("utf-8"))
nom = identite["nom"]
version = re.search(r'__version__ = "(.+)"', Path("onde/__init__.py").read_text("utf-8")).group(1)
nombres = tuple(int(n) for n in (version + ".0.0.0").split(".")[:4])
infos = VSVersionInfo(
    ffi=FixedFileInfo(filevers=nombres, prodvers=nombres),
    kids=[StringFileInfo([StringTable("040C04B0", [  # français, Unicode
        StringStruct("FileDescription", nom), StringStruct("ProductName", nom),
        StringStruct("FileVersion", version), StringStruct("ProductVersion", version),
        StringStruct("OriginalFilename", nom + ".exe"), StringStruct("CompanyName", identite["editeur"]),
        StringStruct("LegalCopyright", identite["licence"])])]),
        VarFileInfo([VarStruct("Translation", [0x040C, 1200])])])

# Licences des composants embarqués, en un seul texte (page Aide, « Voir les licences »).
def licences():
    from importlib.metadata import distribution
    textes = [f"{nom} : {identite['licence']}\nComposants livrés avec {nom} :\n"]
    for d in map(distribution, COMPOSANTS):
        fichiers = [f for f in d.files if ".dist-info" in str(f) and re.search("licen|copying|notice", f.name, re.I)]
        corps = "\n\n".join(Path(f.locate()).read_text("utf-8", "replace") for f in fichiers) or Path(f"licences/{d.name}.txt").read_text("utf-8")
        textes.append(f"{'=' * 78}\n{d.name} {d.version}\n{'=' * 78}\n{corps}")
    for titre, f in (("Python", Path(sys.base_prefix) / "LICENSE.txt"), ("WebView2 (Microsoft)", Path("licences/webview2.txt")),
                     ("Polices Red Hat", Path("onde/web/polices/OFL.txt")), ("Corrections de casques", Path("onde/corrections/LICENCE.txt")),
                     ("Surround : mesures KU100", Path("surround/LICENCE-mesures.txt")), ("Surround : bibliothèque standard de Rust", Path("licences/rust.txt")), ("VB-CABLE (programme séparé, facultatif)", Path("licences/vbcable.txt"))):
        textes.append(f"{'=' * 78}\n{titre}\n{'=' * 78}\n{f.read_text('utf-8', 'replace')}")
    f = Path(workpath) / "licences.txt"
    f.write_text("\n\n".join(textes), "utf-8-sig")
    return str(f)


a = Analysis(["lancer.pyw"], pathex=["."],
             datas=[("onde/web", "onde/web"), ("onde/onde.ico", "onde"), ("onde/micro-coupe.ico", "onde"), ("onde/batterie/casques.json", "onde/batterie"),
                    ("onde/corrections", "onde/corrections"), ("onde/identite.json", "onde"), (licences(), "onde"), ("onde/secours/rendre-le-son.ps1", "onde/secours")]
                   + [(str(f), "onde") for f in Path("build/vbcable").glob("VBCABLE_Driver_Pack*.zip")],  # outils/telecharger_vbcable.py : le paquet officiel, tel quel
             binaries=[(str(f), "onde") for f in [Path("build/surround/release/onde-surround.exe")] if f.is_file()],  # outils/fabriquer_surround.py ; sans lui, la zone est cachée
             hiddenimports=["comtypes.gen.UIAutomationClient"],
             excludes=["tkinter", "unittest", "pydoc", "test", "PyInstaller"])
# Fournis par Windows 10 et 11 ; la machine de GitHub en a des copies que PyInstaller embarquerait.
a.binaries = [b for b in a.binaries if not re.match(r"(api-ms-win-.*|ucrtbase)\.dll$", Path(b[0]).name, re.I)]
exe = EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name=nom, contents_directory=f"v{version}", icon="onde/onde.ico", version=infos,
          console=False, upx=False)
COLLECT(exe, a.binaries, a.datas, name=nom, upx=False)
