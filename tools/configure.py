"""Configure a private copy of the macOS application bundle."""
import json
import plistlib
import shutil
import sys
from pathlib import Path
from patch import patch

app = Path(sys.argv[1]) / "Contents"
resources = app / "Resources"
patch(resources / "omni.ja")
path = app / "Info.plist"
info = plistlib.loads(path.read_bytes())
info.update(CFBundleName="Sova", CFBundleDisplayName="Sova",
            CFBundleExecutable="sova", CFBundleIdentifier="ru.dschkn.sova",
            CFBundleGetInfoString="Sova 0.2.1 Preview · Thunderbird 153.8 ESR",
            CFBundleVersion="21", CFBundleShortVersionString="0.2.1",
            CFBundleIconFile="Sova.icns", LSMinimumSystemVersion="11.0",
            NSContactsUsageDescription="Доступ к контактам для адресной книги Sova.")
info.pop("SMPrivilegedExecutables", None)
path.write_bytes(plistlib.dumps(info))
shutil.copyfile(Path(__file__).resolve().parents[1] / "ui/Sova.icns", resources / "Sova.icns")
distribution = resources / "distribution"
distribution.mkdir(exist_ok=True)
(distribution / "policies.json").write_text(json.dumps({"policies": {"DisableAppUpdate": True}}))
