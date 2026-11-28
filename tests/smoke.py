"""Exercise the real calendar backend and Sova controls in a disposable profile."""
import json
import platform
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

def receive(stream):
    length = bytearray()
    while (char := stream.read(1)) != b":":
        if not char:
            raise EOFError("Marionette connection closed")
        length.extend(char)
    return json.loads(stream.read(int(length)))

def exercise(connection):
    with connection.makefile("rb") as stream:
        receive(stream)
        def command(name, parameters):
            packet = json.dumps([0, 1, name, parameters]).encode()
            connection.sendall(str(len(packet)).encode() + b":" + packet)
            _, _, error, result = receive(stream)
            if error:
                raise RuntimeError(error)
            return result
        command("WebDriver:NewSession", {"capabilities": {}})
        command("Marionette:SetContext", {"value": "chrome"})
        script = Path(__file__).with_name("board-smoke.js").read_text()
        result = command("WebDriver:ExecuteAsyncScript", {
            "script": """const done=arguments[arguments.length-1];
              (async()=>{const w=Services.wm.getMostRecentWindow("mail:3pane"),d=w.document;
            """ + script + "})().then(done, error=>done({error:String(error)}));",
            "args": [], "newSandbox": True})["value"]
        print(result)
        assert result["stages"] == [["IN-PROCESS", 50, False], ["COMPLETED", 100, True], ["NEEDS-ACTION", 0, False]]
        assert result["newEnabled"]
        command("WebDriver:DeleteSession", {})

with tempfile.TemporaryDirectory() as directory:
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    prefs = {
        "marionette.port": port,
        "browser.dom.window.dump.enabled": True,
        "dom.min_background_timeout_value": 0,
        "gfx.webrender.software": True,
        "mail.shell.checkDefaultClient": False,
        "mail.provider.suppress_dialog_on_startup": True,
        "mailnews.start_page.enabled": False,
        "calendar.integration.notify": False,
        "mail.root.none-rel": "[ProfD]Mail",
        "mail.accountmanager.accounts": "account1",
        "mail.accountmanager.localfoldersserver": "server1",
        "mail.account.account1.server": "server1",
        "mail.server.server1.type": "none",
        "mail.server.server1.hostname": "Local Folders",
        "mail.server.server1.userName": "nobody",
        "mail.server.server1.directory-rel": "[ProfD]Mail/Local Folders",
    }
    Path(directory, "user.js").write_text("".join(
        f"user_pref({json.dumps(k)}, {json.dumps(v)});\n" for k, v in prefs.items()))
    flags = [] if platform.system() == "Darwin" else ["-headless"]
    process = subprocess.Popen([sys.argv[1], *flags, "-no-remote", "-profile", directory,
                                "-marionette", "--remote-allow-system-access"],
                               env=os.environ.copy())
    try:
        for _ in range(120):
            if process.poll() is not None:
                raise RuntimeError(f"Thunderbird exited with {process.returncode}")
            try:
                connection = socket.create_connection(("127.0.0.1", port), 0.5)
                break
            except OSError:
                time.sleep(0.5)
        else:
            raise TimeoutError("Thunderbird did not start")
        with connection:
            connection.settimeout(120)
            exercise(connection)
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=15)
