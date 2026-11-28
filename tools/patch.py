"""Apply the Sova UI to an unpacked Thunderbird 153.8 ESR omni.ja."""
import os
import re
from pathlib import Path
import sys
import zipfile

ui = Path(__file__).resolve().parents[1] / "ui"
base = "chrome/messenger/content/messenger/"
url = "chrome://messenger/content/sova/"

def insert(data, anchor, addition):
    if data.count(anchor) != 1:
        raise ValueError(f"Unexpected Thunderbird layout at {anchor!r}")
    return data.replace(anchor, addition + anchor)

def space_icons():
    paths = [
        ("chat","Рабочие чаты","M4 4h16v12H9l-5 4z M8 8h8m-8 4h5"),
        ("team","Команда","M5 20v-2a4 4 0 0 1 8 0v2 M6 7a3 3 0 1 0 6 0a3 3 0 1 0 -6 0 M16 4a3 3 0 0 1 0 6m0 3a5 5 0 0 1 4 5v2"),
        ("board","Командные задачи","M3 4h18v16H3z M9 4v16m6-16v16 M5 8h2m4 4h2m4-4h2"),
        ("alerts","Уведомления","M4 17h16l-2-3v-4a6 6 0 0 0-12 0v4z M10 20h4"),
    ]
    for key,label,path in paths:
        yield key,label,f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" aria-hidden="true"><path d="{path}"/></svg>'

def patch(path):
    temporary = path.with_suffix(".sova.tmp")
    with zipfile.ZipFile(path) as original, zipfile.ZipFile(temporary, "w") as output:
        for info in original.infolist():
            data = original.read(info)
            if info.filename.startswith(base) and info.filename.endswith(".xhtml") and b"</head>" in data and b"chrome://messenger/skin/" in data:
                text = data.decode()
                head = f'<link rel="stylesheet" href="{url}sova.css"/>\n'
                if info.filename.endswith("/messenger.xhtml"):
                    head += f'<script defer="defer" src="{url}board.js"></script>\n'
                    text = insert(text, '<vbox id="calendar-deactivated-notification-location-tasks">', (ui / "board.xhtml").read_text())
                    head += f'<script defer="defer" src="{url}workspace.js"></script>'
                    buttons = "".join(f'<button class="sova-space" data-page="{page}" title="{label}" aria-label="{label}">{icon}</button>' for page,label,icon in space_icons())
                    text = insert(text, '<button id="chatButton"', buttons)
                data = insert(text, "</head>", head).encode()
            if info.filename.endswith("/msgAccountCentral.xhtml"):
                text = data.decode()
                text = re.sub(r'<p data-l10n-id="about-paragraph"></p>.*?</p>', '<p>Sova · Почта, календарь и задачи</p>', text, count=1, flags=re.S)
                text = text.replace("https://support.mozilla.org/products/thunderbird","https://github.com/dschkn/sova/issues")
                text = text.replace("https://www.thunderbird.net/participate/","https://github.com/dschkn/sova")
                text = text.replace("https://developer.thunderbird.net/","https://github.com/dschkn/sova#readme")
                data = text.encode()
            if info.filename.endswith("/accountCentral.css"):
                data = data.replace(b"background-image: var(--bg-watermark);", b"background-image: none;")
            if info.filename.endswith("/branding/brand.ftl"):
                text = data.decode()
                data = "\n".join(line.split(" = ")[0] + " = Sova" if line.startswith(("-brand-short-name =", "-brand-shorter-name =", "-brand-full-name =", "-brand-product-name =")) else line for line in text.split("\n")).encode()
            if info.filename.endswith("/branding/brand.dtd"):
                data = re.sub(rb'(<!ENTITY\s+brand(?:Short|Shorter|Full|Product)Name\s+")[^"]+', rb'\g<1>Sova', data)
            if info.filename.endswith("/branding/brand.properties"):
                data = re.sub(rb'(?m)^(brand(?:Short|Shorter|Full|Product)Name=).*$', rb'\g<1>Sova', data)
            if info.filename.endswith(("/branding/about-logo.svg","/branding/logo-gradient.svg")):
                data = (ui/"owl.svg").read_bytes()
            if info.filename.endswith("/branding/about-wordmark.svg"):
                data = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 220 70"><text x="4" y="56" font-family="sans-serif" font-size="60" fill="#819554">Sova</text></svg>'
            output.writestr(info, data)
        for name in ("sova.css", "board.js", "workspace.js"):
            output.write(ui / name, base + "sova/" + name, zipfile.ZIP_DEFLATED)
    os.replace(temporary, path)

if __name__ == "__main__":
    patch(Path(sys.argv[1]))
