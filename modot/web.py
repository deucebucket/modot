"""`modot build --web` and `modot serve`: a game for the browser. The pack comes from the same place as for every
system; the player is Godot's own web export template (the single-threaded one unless asked for threads), which
modot only renames and fills in, as Godot's exporter does, so no editor and no export preset are needed."""

import base64
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request
import zlib
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .platform import WINDOWS, ModotError, engine_folder, find_browser, find_importer, game_environment

# Headers that make a page cross-origin isolated, which the threaded template needs (SharedArrayBuffer). The default
# single-threaded template needs none of them, so it runs behind any plain web server; serving with them costs nothing.
ISOLATION = {"Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Embedder-Policy": "require-corp",
             "Cross-Origin-Resource-Policy": "same-origin"}
SPLASH_HIDDEN = "show-image--false"
FILES = ("js", "wasm", "audio.worklet.js", "audio.position.worklet.js")  # what each template holds besides its page


def template_name(threads):
    return "web_release.zip" if threads else "web_nothreads_release.zip"


def find_template(threads=False, given=None):
    """Godot's web template: the one given, MODOT_WEB_TEMPLATE, one beside standalone modot, or the one in the export
    templates folder of the Godot that makes the pack (the folder the editor's Manage Export Templates fills)."""
    name = template_name(threads)
    for chosen in (given, os.environ.get("MODOT_WEB_TEMPLATE")):
        if chosen:
            if not Path(chosen).is_file():
                raise ModotError(f"The web template {chosen} is not a file.")
            return Path(chosen)
    shipped = engine_folder()
    if shipped and (shipped / name).is_file():
        return shipped / name
    from .exporting import godot_version, templates_folder
    file = None
    try:
        godot = find_importer()
        file = templates_folder(godot, godot_version(godot)) / name
    except ModotError:
        pass
    if file is not None and file.is_file():
        return file
    raise ModotError(f"The web template {name} is missing. It is in Godot's export templates download, whose templates/ "
                     "folder holds it (the editor's Manage Export Templates installs all of them). Unpack that, or just this "
                     "file, into " + (f"{file.parent}" if file else "Godot's export_templates folder")
                     + ", or give its path with --web-template or MODOT_WEB_TEMPLATE. Its Godot must be the one that makes "
                     "the pack.", template=name)


def page(html, title, config, threads, favicon=False):
    """Godot's page with its placeholders filled the way the exporter fills them (no splash picture, no extra head)."""
    for key, value in (("$GODOT_PROJECT_NAME", re.sub(r"[<>&\"]", "", title)), ("$GODOT_SPLASH_CLASSES", SPLASH_HIDDEN),
                       ("$GODOT_SPLASH", ""), ("$GODOT_URL", config["executable"] + ".js"),
                       ("$GODOT_THREADS_ENABLED", "true" if threads else "false"),
                       ("$GODOT_HEAD_INCLUDE", '<link rel="icon" type="image/png" href="favicon.png">' if favicon else ""),
                       ("$GODOT_CONFIG", json.dumps(config))):
        html = html.replace(key, value)
    return html


def assemble(name, title, pack, out, threads=False, template=None, favicon=None):
    """out/<name>-web/ with index.html, <name>.js, .wasm and .pck, and its zip beside it. Returns both."""
    template = find_template(threads, template)
    folder = out / f"{name}-web"
    from .package import MADE_HERE, PACKING
    if folder.exists():
        if not (folder / MADE_HERE).is_file():
            raise ModotError(f"{folder} already exists and modot didn't make it. Move it, or use another --out.")
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    (folder / MADE_HERE).touch()
    with zipfile.ZipFile(template) as source:
        names = set(source.namelist())
        needed = [f"godot.{ending}" for ending in ("js", "wasm", "html")]
        if not all(n in names for n in needed):
            raise ModotError(f"{template} is not a Godot web template: it lacks {[n for n in needed if n not in names]}.")
        for ending in FILES:
            if f"godot.{ending}" in names:
                with source.open(f"godot.{ending}") as read, open(folder / f"{name}.{ending}", "wb") as write:
                    shutil.copyfileobj(read, write)
        html = source.read("godot.html").decode("utf-8")
    shutil.copy(pack, folder / f"{name}.pck")
    sizes = {f"{name}.pck": (folder / f"{name}.pck").stat().st_size, f"{name}.wasm": (folder / f"{name}.wasm").stat().st_size}
    config = {"args": [], "canvasResizePolicy": 2, "ensureCrossOriginIsolationHeaders": threads, "executable": name,
              "experimentalVK": False, "fileSizes": sizes, "focusCanvas": True, "gdextensionLibs": [], "serviceWorker": ""}
    if favicon:
        (folder / "favicon.png").write_bytes(favicon)
    (folder / "index.html").write_text(page(html, title, config, threads, bool(favicon)), encoding="utf-8")
    archive = out / f"{name}-web.zip"
    archive.unlink(missing_ok=True)
    with zipfile.ZipFile(archive, "w", PACKING) as zipped:  # flat, the page first: unpacked, any web server serves it
        for path in sorted(folder.iterdir(), key=lambda p: (p.name != "index.html", p.name)):
            if path.name != MADE_HERE:
                zipped.write(path, path.name)
    return folder, archive


class Handler(SimpleHTTPRequestHandler):
    """Serves a folder with the isolation headers, the right type for .wasm, and no caching (a build changes)."""
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".wasm": "application/wasm", ".js": "text/javascript",
                      ".pck": "application/octet-stream"}

    def end_headers(self):
        for key, value in ISOLATION.items():
            self.send_header(key, value)
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *args):  # modot prints one JSON object, not a log
        pass


def server(folder, port=0, host="127.0.0.1"):
    """A server for the folder, not yet running: .serve_forever() runs it, .server_address says where."""
    folder = Path(folder)
    if not (folder / "index.html").is_file():
        raise ModotError(f"{folder} has no index.html: give the folder `modot build --web` made.")
    try:
        return ThreadingHTTPServer((host, port), partial(Handler, directory=str(folder)))
    except OSError as error:
        raise ModotError(f"Can't serve on {host}:{port}: {error}.") from None


def serve(folder, port=8060, host="127.0.0.1"):
    """`modot serve`: prints where, then runs until stopped."""
    httpd = server(folder, port, host)
    print(json.dumps({"serving": f"http://{host}:{httpd.server_address[1]}/", "folder": str(Path(folder).resolve()),
                      "headers": ISOLATION}), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return {"stopped": True}


def colours(png):
    """How many different colours a PNG of 8 bits a colour holds (counted on the whole picture; stdlib only)."""
    data = Path(png).read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return 0
    at, header, idat = 8, None, b""
    while at < len(data):
        size, kind = struct.unpack(">I4s", data[at:at + 8])
        body = data[at + 8:at + 8 + size]
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat += body
        at += 12 + size
    if not header or header[2] != 8 or header[3] not in (2, 6) or header[6]:
        return 0
    width, height, _, kind, _, _, _ = header
    step = 3 if kind == 2 else 4
    raw, row, seen = zlib.decompress(idat), b"\0" * (width * step), set()
    at = 0
    for _ in range(height):
        method, line = raw[at], bytearray(raw[at + 1:at + 1 + width * step])
        at += 1 + width * step
        for i in range(len(line)):
            left = line[i - step] if i >= step else 0
            up, corner = row[i], row[i - step] if i >= step else 0
            if method == 1:
                line[i] = (line[i] + left) & 255
            elif method == 2:
                line[i] = (line[i] + up) & 255
            elif method == 3:
                line[i] = (line[i] + (left + up) // 2) & 255
            elif method == 4:
                p = left + up - corner
                a, b, c = abs(p - left), abs(p - up), abs(p - corner)
                line[i] = (line[i] + (left if a <= b and a <= c else up if b <= c else corner)) & 255
        row = bytes(line)
        seen.update(row[i:i + step] for i in range(0, len(row), step))
    return len(seen)


class Link:
    """What talking to a browser over the DevTools protocol needs: commands with an id, events that come between."""
    session = None  # set when the link is to the whole browser, and a page is reached through a session
    next_id = 0

    def call(self, method, params=None, seen=None, wait=30):
        """Sends one command and returns its result; events that come before it go to the list `seen`."""
        self.next_id += 1
        message = {"id": self.next_id, "method": method, "params": params or {}}
        if self.session:
            message["sessionId"] = self.session
        self.send(json.dumps(message))
        give_up = time.monotonic() + wait
        while True:
            reply = json.loads(self.receive(max(0.1, give_up - time.monotonic())))
            if reply.get("id") == self.next_id:
                if "error" in reply:
                    raise ModotError(f"The browser refused {method}: {reply['error'].get('message')}")
                return reply.get("result", {})
            if seen is not None:
                seen.append(reply)


class Pipe(Link):
    """DevTools over two pipes, which the browser reads and writes as its file descriptors 3 and 4 (null-terminated JSON).
    No port is opened, so no other program can reach the browser while it runs."""

    def __init__(self, to_browser, from_browser):
        self.out, self.into = from_browser, to_browser
        self.buffer = b""

    def send(self, text):
        os.write(self.into, text.encode() + b"\0")

    def receive(self, wait):
        import select
        give_up = time.monotonic() + wait
        while b"\0" not in self.buffer:
            left = give_up - time.monotonic()
            if left <= 0 or not select.select([self.out], [], [], left)[0]:
                raise TimeoutError("no answer from the browser")
            chunk = os.read(self.out, 1 << 16)
            if not chunk:
                raise ModotError("The browser closed the DevTools connection.")
            self.buffer += chunk
        message, self.buffer = self.buffer.split(b"\0", 1)
        return message.decode("utf-8", errors="replace")

    def close(self):
        for fd in (self.out, self.into):
            try:
                os.close(fd)
            except OSError:
                pass


class Socket(Link):
    """The little of a WebSocket (RFC 6455) that DevTools needs: text messages, no extensions. Only where a pipe can't be
    given to the browser (Windows): the browser then listens on 127.0.0.1 for as long as the check runs, with a profile
    made for it alone."""

    def __init__(self, port, path, timeout=10):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(1024)
            if not chunk:
                raise ModotError("The browser closed the DevTools connection.")
            head += chunk
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ModotError("The browser refused the DevTools connection.", said=head[:200].decode("latin-1"))
        self.rest = head.split(b"\r\n\r\n", 1)[1]

    def _read(self, count):
        while len(self.rest) < count:
            chunk = self.sock.recv(1 << 16)
            if not chunk:
                raise ModotError("The browser closed the DevTools connection.")
            self.rest += chunk
        taken, self.rest = self.rest[:count], self.rest[count:]
        return taken

    def send(self, text):
        data = text.encode()
        mask = os.urandom(4)
        size = len(data)
        head = bytes([0x81]) + (bytes([0x80 | size]) if size < 126 else bytes([0x80 | 126]) + struct.pack(">H", size)
                                if size < 65536 else bytes([0x80 | 127]) + struct.pack(">Q", size))
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def receive(self, wait):
        self.sock.settimeout(wait)
        message = b""
        while True:
            first, second = self._read(2)
            size = second & 127
            if size == 126:
                size = struct.unpack(">H", self._read(2))[0]
            elif size == 127:
                size = struct.unpack(">Q", self._read(8))[0]
            body = self._read(size)
            if first & 15 == 8:
                raise ModotError("The browser closed the DevTools connection.")
            if first & 15 in (0, 1, 2):
                message += body
                if first & 128:
                    return message.decode("utf-8", errors="replace")

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def launch(command, temp):
    """Starts the browser with DevTools. On Linux and macOS it speaks over pipes (--remote-debugging-pipe, descriptors 3
    and 4), so there is no port. On Windows a pipe can't be handed over that way, so it listens on 127.0.0.1 only, with the
    fresh profile in `temp`. Returns the process and the way to reach it once it is up (a function returning a Link)."""
    if WINDOWS:
        started = subprocess.Popen([command[0], "--remote-debugging-port=0", "--remote-debugging-address=127.0.0.1", *command[1:]],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=game_environment())

        def connect():
            port_file, give_up = Path(temp) / "profile/DevToolsActivePort", time.monotonic() + 30
            while time.monotonic() < give_up and not (port_file.is_file() and len(port_file.read_text().split()) >= 2):
                if started.poll() is not None:
                    raise ModotError("the browser stopped at once")
                time.sleep(0.2)
            if not port_file.is_file():
                raise ModotError("the browser did not open its DevTools port")
            port = int(port_file.read_text().split()[0])
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=10) as reply:
                tab = next(t for t in json.load(reply) if t.get("type") == "page")
            return Socket(port, tab["webSocketDebuggerUrl"].split(str(port), 1)[1])
        return started, connect
    import fcntl
    commands_read, commands_write = os.pipe()
    answers_read, answers_write = os.pipe()
    high = [fcntl.fcntl(fd, fcntl.F_DUPFD, 10) for fd in (commands_read, answers_write)]  # clear of 3 and 4, which the shell sets up; the shell is told which numbers they got
    for fd in (commands_read, answers_write):
        os.close(fd)
    try:
        started = subprocess.Popen(["/bin/sh", "-c", 'exec "$@" 3<&%d 4>&%d %d<&- %d<&-' % (high[0], high[1], high[0], high[1]), "sh", command[0],
                                    "--remote-debugging-pipe", *command[1:]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, env=game_environment(), pass_fds=high)
    finally:
        for fd in high:
            os.close(fd)
    os.set_inheritable(commands_write, False)
    os.set_inheritable(answers_read, False)

    def connect():
        link = Pipe(commands_write, answers_read)
        target = link.call("Target.createTarget", {"url": "about:blank"})["targetId"]
        link.session = link.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        return link
    return started, connect


LOADED = "document.getElementById('status') === null"  # Godot's page removes its loading overlay once the game runs


def check(folder, wait=90, size=(640, 384), project=None):
    """Loads the build in a headless Chromium-based browser, behind modot's own server, and sees the first frame: the
    page says the game is running (Godot's loading bar is gone), the engine printed its banner, and a picture of the
    page is more than one flat colour. `wait` is seconds to give a slow computer. Returns what it saw, or why not.
    `project` is where the browser must not be found (a game can't bring its own)."""
    browser = find_browser(project)
    if not browser:
        return {"starts": "not tried: no browser found. Install Chrome or Chromium, or set MODOT_BROWSER to it (a full path)."}
    httpd = server(folder)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    seen, banner, errors, shot, loaded = [], [], [], None, False
    try:
        with tempfile.TemporaryDirectory(prefix="modot-web-", ignore_cleanup_errors=True) as temp:
            command = [browser, "--headless=new", f"--user-data-dir={temp}/profile",
                       "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", "--mute-audio",
                       "--autoplay-policy=no-user-gesture-required", "--no-first-run", "--disable-extensions",
                       "--hide-scrollbars", f"--window-size={size[0]},{size[1]}", "about:blank"]
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                command.insert(1, "--no-sandbox")  # Chrome refuses to start as root otherwise
            started, connect = launch(command, temp)
            link = None
            try:
                try:
                    link = connect()
                except ModotError as error:
                    return {"starts": False, "error": str(error)}
                link.call("Runtime.enable", seen=seen)
                link.call("Page.navigate", {"url": f"http://127.0.0.1:{httpd.server_address[1]}/"}, seen)
                give_up = time.monotonic() + wait
                while time.monotonic() < give_up and not loaded:
                    time.sleep(1)
                    try:  # while the engine starts, the page's thread is busy and may not answer for a while
                        loaded = link.call("Runtime.evaluate", {"expression": LOADED}, seen, wait=10).get("result", {}).get("value") is True
                    except TimeoutError:
                        pass
                if loaded:
                    time.sleep(1)  # a few frames
                    taken = link.call("Page.captureScreenshot", {"format": "png"}, seen, wait=max(10, min(60, give_up - time.monotonic() + 30)))
                    shot = Path(temp) / "first.png"
                    shot.write_bytes(base64.b64decode(taken["data"]))
                for event in seen:
                    if event.get("method") == "Runtime.consoleAPICalled":
                        text = " ".join(str(a.get("value", "")) for a in event["params"]["args"])
                        (banner if "Godot Engine" in text else errors if event["params"]["type"] in ("error", "assert") else []).append(text)
                shown = colours(shot) if shot else 0
            except (OSError, ModotError, StopIteration, KeyError, ValueError) as error:
                return {"starts": False, "error": f"the browser could not be driven: {error or type(error).__name__}"}
            finally:
                if link:
                    link.close()
                started.terminate()
                try:
                    started.wait(10)
                except subprocess.TimeoutExpired:
                    started.kill()
                    started.wait()
    finally:
        httpd.shutdown()
        httpd.server_close()
    result = {"starts": bool(loaded and banner and shown > 1), "console": banner[:1], "colours": shown}
    if not loaded:
        result["error"] = f"the game had not started after {wait} seconds"
    if errors:
        result["errors"] = errors[:5]
    return result
