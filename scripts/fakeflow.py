"""A pretend Google Flow on 127.0.0.1, for driving the real binaries without an account.

`with FakeFlow(chrome, workdir) as flow:` serves every host Chrome asks for from this process and
gives `flow.chrome`, a wrapper to use as the browser, and `flow.bin`, a folder whose `curl` can only
reach this server. The prompt picks what happens: see `reply`.
"""
import http.server, json, os, pathlib, re, ssl, struct, subprocess, threading, time, urllib.parse, uuid, zlib

PAGES = pathlib.Path(__file__).resolve().parent / "flow"

def png(w, h, color):
    rows = b"".join(b"\0" + bytes(color) * w for _ in range(h))
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")

class FakeFlow:
    def __init__(self, chrome, workdir, project="11111111-1111-4111-8111-111111111111"):
        self.dir = pathlib.Path(workdir); self.real = chrome; self.project = project
        self.posts, self.tiles, self.clips = [], [], {}
        self.clip = None

    def __enter__(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        key, cert = self.dir / "key.pem", self.dir / "cert.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert, "-days", "2", "-subj", "/CN=flow.google.com"], check=True, capture_output=True)
        flow = self
        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *a): pass
            def send(self, body, kind="text/html; charset=utf-8", status=200, name=None):
                body = body.encode() if isinstance(body, str) else body
                self.send_response(status); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(body)))
                if name: self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                self.end_headers(); self.wfile.write(body)
            def do_GET(self): flow.get(self)
            def do_POST(self): flow.post(self)
        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True
            def handle_error(self, *a): pass
        self.server = Server(("127.0.0.1", 0), Handler)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(cert, key)
        self.server.socket = ctx.wrap_socket(self.server.socket, server_side=True, do_handshake_on_connect=False)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.bin = self.dir / "bin"; self.bin.mkdir(exist_ok=True)
        self.chrome = self.bin / "chrome"
        self.script(self.chrome, f'exec "{self.real}" --headless=new --use-mock-keychain --disable-background-networking --disable-component-update --disable-sync --ignore-certificate-errors --host-resolver-rules="MAP * 127.0.0.1:{self.port}" "$@"')
        self.script(self.bin / "curl", f'exec /usr/bin/curl -q -k --connect-to "::127.0.0.1:{self.port}" "$@"')
        return self

    def script(self, path, line):
        path.write_text("#!/bin/sh\n" + line + "\n"); path.chmod(0o755)

    def __exit__(self, *a):
        self.server.shutdown(); self.server.server_close()

    def add_tile(self, title, media=None, clip=None):
        media = media or str(uuid.uuid4())
        token = media.replace("-", "")
        self.tiles.insert(0, {"id": media, "title": title, "video": bool(clip), "flow": clip, "url": f"https://flow.google.com/asb/640x640-{token}"})
        return media

    def get(self, h):
        path = h.path.split("?")[0]
        page = lambda name: (PAGES / name).read_text()
        if path == "/": h.send(page("home.html").replace("LINKS", f'<a href="/project/{self.project}">Project</a>'))
        elif path == "/shared.js": h.send(page("shared.js"), "text/javascript")
        elif path.startswith("/tiles/"): h.send(json.dumps(self.tiles), "application/json")
        elif "/edit/" in path: h.send(page("editor.html"))
        elif path.startswith("/project/"): h.send(page("project.html"))
        elif path.startswith("/asb/"):
            w, hgt = (int(x) for x in re.match(r"/asb/(\d+)x(\d+)", path).groups())
            h.send(png(w, hgt, (200, 40, 60)), "image/png")
        elif path.startswith("/export/"):
            size, media = path.split("/")[2:4]
            clip = any(t["id"] == media and t["video"] for t in self.tiles)
            h.send(self.clip if clip else png(2048, 2048, (40, 90, 200)), "application/octet-stream", name="render.bin")
        elif path.startswith("/video/") and self.clip: h.send(self.clip, "video/mp4")
        else: h.send("not found", status=404)

    def post(self, h):
        body = h.rfile.read(int(h.headers.get("Content-Length", 0))).decode()
        calls = json.loads(urllib.parse.parse_qs(body)["f.req"][0])[0]
        rows, status = [], 200
        for rpc, data, *_ in calls:
            data = json.loads(data)
            self.posts.append((rpc, data))
            code, row = self.reply(rpc, data)
            status = max(status, code)
            rows.append(row)
        text = rows[0] if isinstance(rows[0], str) else ")]}'\n\n" + json.dumps(rows)
        h.send(text, "application/json", status)

    def clip_row(self, project, media, workflow, done=True):
        info = [None] * 14; info[8] = [3 if done else 6]
        if done: info[13] = len(self.clip)
        link = [None] * 9; link[8] = f"https://flow-content.google/video/{media}?sig=x"
        return [workflow, project, media, None, None, info, None, [link if done else []]]

    def reply(self, rpc, data):
        """Prompts: `denied` a refused submission, `unusual` a security warning, `forbidden` HTTP 403,
        `limit` an error tile, `lost` an unreadable reply, `partial` one result too few, else success."""
        prompt = data[1] if len(data) > 1 else ""
        frame = lambda payload: (200, ["wrb.fr", rpc, json.dumps(payload), None, None, None, "generic"])
        if prompt == "denied": return 200, ["wrb.fr", rpc, None, None, None, [7, None, [["type.googleapis.com/google.rpc.ErrorInfo", ["PUBLIC_ERROR_MODEL_ACCESS_DENIED"]]]], "generic"]
        if prompt == "unusual": return frame(["PUBLIC_ERROR_UNUSUAL_ACTIVITY"])
        if prompt == "forbidden": return 403, "no"
        if prompt in ("lost", "limit"): return 200, "oops"
        if rpc == "nzlxg": return frame([1234])
        if rpc == "jHPbke": return frame([self.project, ["Untitled"]])
        if rpc == "o8DA4": return frame(data)
        if rpc == "maseQ": return frame([[self.add_tile(data[1]), data[0]]])
        if rpc == "ogiZ0b":
            rows = []
            for _ in range(data[2] - (prompt == "partial")):
                media, flow_id = self.add_tile("Render"), str(uuid.uuid4())
                meta = [None] * 14; meta[7] = prompt; meta[13] = f"https://lh3.googleusercontent.com/asb/640x640-{media.replace('-', '')}=w1600"
                rows.append([media, None, flow_id, None, None, None, [meta]]); rows.append([flow_id, None, None, None, data[0]])
            return frame(rows)
        if rpc == "YhhmEf":
            self.clips[prompt] = [(str(uuid.uuid4()), str(uuid.uuid4())) for _ in range(data[2])]
            for media, flow_id in self.clips[prompt]: self.add_tile("Clip", media, flow_id)
            return frame([self.clip_row(data[0], media, flow_id, False) for media, flow_id in self.clips[prompt]])
        if rpc in ("jIps6", "fZytfe"):
            source = next(t for t in self.tiles if t["flow"] == data[0][0][0][1])
            media = source["id"] if rpc == "fZytfe" else self.add_tile("Edit", None, "new")
            tile = next(t for t in self.tiles if t["id"] == media); tile["flow"] = str(uuid.uuid4())
            self.clips[data[2]] = [(media, tile["flow"])]
            return frame([self.clip_row(data[1][5], media, tile["flow"], False)])
        if rpc == "jwpduf": return frame([self.clip_row(data[0], *ids) for ids in self.clips.get(prompt, [])])
        if rpc in ("Zzl0ze", "as29s"):
            rows = [self.clip_row(data[0], t["id"], t["flow"]) for t in self.tiles if t["id"] == data[1] and t["video"]]
            return frame([rows, [[data[1], None, None, [None, None, None, None, rows[0][0]]]]] if rpc == "Zzl0ze" else rows)
        return frame([])
