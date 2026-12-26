"""Windows: packs the frozen program (PyInstaller --onedir folder) into an unsigned .msix for the Microsoft Store.
The Store signs it with the Digonto publisher certificate, so no code-signing certificate is needed here.

python packaging/msix.py --app-dir src/digonto-pdf --frozen <...>/dist/digonto-pdf --out dist --arch x64
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
from xml.sax.saxutils import escape

PUBLISHER = "CN=C9994985-48DB-4477-B918-5470629D4F30"   # Partner Center > Product identity (same for every Digonto app)
PUBLISHER_NAME = "Digonto"


def identity_name(app_name):
    # Partner Center gives "Digonto PDF" the identity name Digonto.DigontoPDF, "Digonto DTF RIP" Digonto.DigontoDTFRIP
    return "Digonto." + re.sub(r"[^A-Za-z0-9]", "", app_name)


def logos(app_dir, slug, dst):
    """Store tiles from the app icon (Qt is in every Digonto build)"""
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtCore import Qt
    QGuiApplication.instance() or QGuiApplication(["msix", "-platform", "offscreen"])
    src = None
    for cand in (f"{slug}-512.png", f"{slug}-256.png", "icon.png"):
        p = os.path.join(app_dir, "assets", cand)
        if os.path.isfile(p):
            src = QImage(p)
            break
    if src is None or src.isNull():
        raise SystemExit("no app icon png in assets/")
    os.makedirs(dst, exist_ok=True)

    def square(name, size, pad=0.0):
        img = QImage(size, size, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        inner = int(round(size * (1 - 2 * pad)))
        s = src.scaled(inner, inner, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        p = QPainter(img)
        p.drawImage((size - s.width()) // 2, (size - s.height()) // 2, s)
        p.end()
        img.save(os.path.join(dst, name))

    def wide(name, w, h):
        img = QImage(w, h, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        s = src.scaled(int(h * 0.8), int(h * 0.8), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        p = QPainter(img)
        p.drawImage((w - s.width()) // 2, (h - s.height()) // 2, s)
        p.end()
        img.save(os.path.join(dst, name))

    square("StoreLogo.png", 50)
    square("Square44x44Logo.png", 44)
    for t in (16, 24, 32, 48, 256):     # taskbar / Start without the coloured plate
        square(f"Square44x44Logo.targetsize-{t}_altform-unplated.png", t)
        square(f"Square44x44Logo.targetsize-{t}.png", t)
    square("Square71x71Logo.png", 71, 0.1)
    square("Square150x150Logo.png", 150, 0.15)
    square("Square310x310Logo.png", 310, 0.15)
    wide("Wide310x150Logo.png", 310, 150)


def manifest(app, arch, exe):
    name = app["name"]
    v = (app["version"].split(".") + ["0", "0", "0"])[:3]
    version = ".".join(str(int(x)) for x in v) + ".0"           # the Store wants the 4th number to be 0
    desc = escape(app.get("comment") or name)
    fta = ""
    exts = [e.lower() for e in app.get("extensions", []) if re.fullmatch(r"\.[a-z0-9]+", e.lower())]
    if exts:
        types = "".join(f"\n              <uap:FileType>{e}</uap:FileType>" for e in exts)
        fta = f"""
        <Extensions>
          <uap:Extension Category="windows.fileTypeAssociation">
            <uap:FileTypeAssociation Name="{re.sub(r'[^a-z0-9]', '', app['slug'].lower())}files">
              <uap:SupportedFileTypes>{types}
              </uap:SupportedFileTypes>
            </uap:FileTypeAssociation>
          </uap:Extension>
        </Extensions>"""
    return f"""<?xml version="1.0" encoding="utf-8"?>
<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10"
         xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10"
         xmlns:rescap="http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities"
         IgnorableNamespaces="uap rescap">
  <Identity Name="{identity_name(name)}" Publisher="{PUBLISHER}" Version="{version}" ProcessorArchitecture="{arch}" />
  <Properties>
    <DisplayName>{escape(name)}</DisplayName>
    <PublisherDisplayName>{PUBLISHER_NAME}</PublisherDisplayName>
    <Logo>Assets\\StoreLogo.png</Logo>
  </Properties>
  <Dependencies>
    <TargetDeviceFamily Name="Windows.Desktop" MinVersion="10.0.17763.0" MaxVersionTested="10.0.26100.0" />
  </Dependencies>
  <Resources>
    <Resource Language="en-us" />
  </Resources>
  <Applications>
    <Application Id="App" Executable="{exe}" EntryPoint="Windows.FullTrustApplication">
      <uap:VisualElements DisplayName="{escape(name)}" Description="{desc}" BackgroundColor="transparent"
                          Square150x150Logo="Assets\\Square150x150Logo.png" Square44x44Logo="Assets\\Square44x44Logo.png">
        <uap:DefaultTile Wide310x150Logo="Assets\\Wide310x150Logo.png" Square71x71Logo="Assets\\Square71x71Logo.png"
                         Square310x310Logo="Assets\\Square310x310Logo.png" />
      </uap:VisualElements>{fta}
    </Application>
  </Applications>
  <Capabilities>
    <rescap:Capability Name="runFullTrust" />
  </Capabilities>
</Package>
"""


def makeappx():
    found = shutil.which("makeappx")
    if found:
        return found
    kits = r"C:\Program Files (x86)\Windows Kits\10\bin"
    for sub in ("x64", "arm64", "x86"):
        c = sorted(glob.glob(os.path.join(kits, "10.*", sub, "makeappx.exe")))
        if c:
            return c[-1]
    raise SystemExit("makeappx.exe not found (Windows SDK)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app-dir", required=True)
    ap.add_argument("--frozen", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--arch", default="x64", choices=["x64", "arm64"])
    ap.add_argument("--manifest-only", action="store_true")
    a = ap.parse_args()
    app = json.load(open(os.path.join(a.app_dir, "digonto-app.json"), encoding="utf-8"))
    exe = app["slug"] + ".exe"
    if not os.path.isfile(os.path.join(a.frozen, exe)) and not a.manifest_only:
        raise SystemExit(f"{exe} missing in {a.frozen}")
    stage = os.path.join(os.path.dirname(os.path.abspath(a.frozen)), "msix")
    shutil.rmtree(stage, ignore_errors=True)
    if os.path.isdir(a.frozen):
        shutil.copytree(a.frozen, stage)
    else:
        os.makedirs(stage)
    with open(os.path.join(stage, "AppxManifest.xml"), "w", encoding="utf-8") as f:
        f.write(manifest(app, a.arch, exe))
    logos(a.app_dir, app["slug"], os.path.join(stage, "Assets"))
    if a.manifest_only:
        print(stage)
        return
    os.makedirs(a.out, exist_ok=True)
    out = os.path.join(a.out, f"{app['slug']}-windows-{a.arch}.msix")
    subprocess.run([makeappx(), "pack", "/d", stage, "/p", out, "/o"], check=True)
    print("MADE", out)


if __name__ == "__main__":
    main()
