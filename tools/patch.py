"""Apply the Sova UI to an unpacked Thunderbird 153.8 ESR omni.ja."""
import os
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

def patch(path):
    temporary = path.with_suffix(".sova.tmp")
    with zipfile.ZipFile(path) as original, zipfile.ZipFile(temporary, "w") as output:
        for info in original.infolist():
            data = original.read(info)
            if info.filename in (base + "messenger.xhtml", base + "about3Pane.xhtml"):
                text = data.decode()
                head = f'<link rel="stylesheet" href="{url}sova.css"/>\n'
                if info.filename.endswith("/messenger.xhtml"):
                    head += f'<script defer="defer" src="{url}board.js"></script>\n'
                    text = insert(text, '<button id="tasksButton"', '<button id="sova-launch" title="Доска задач (⌘⇧K)" aria-label="Доска задач">▥</button>\n    ')
                    text = insert(text, "</html:body>", (ui / "board.xhtml").read_text())
                data = insert(text, "</head>", head).encode()
            if info.filename.endswith("/branding/brand.ftl"):
                text = data.decode()
                data = "\n".join(line.split(" = ")[0] + " = Sova" if line.startswith(("-brand-short-name =", "-brand-shorter-name =", "-brand-full-name =", "-brand-product-name =")) else line for line in text.split("\n")).encode()
            output.writestr(info, data)
        for name in ("sova.css", "board.js"):
            output.write(ui / name, base + "sova/" + name, zipfile.ZIP_DEFLATED)
    os.replace(temporary, path)

if __name__ == "__main__":
    patch(Path(sys.argv[1]))
