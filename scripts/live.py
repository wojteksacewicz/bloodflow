"""Drives gflow-rs and bloodflow through whole browser jobs against scripts/fakeflow.py and compares them.

Usage: live.py GFLOW_RS BLOODFLOW CHROME [NAMES, comma separated]
"""
import difflib, json, os, pathlib, pty, re, signal, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fakeflow import FakeFlow, png

RUST, BLOOD = map(os.path.abspath, sys.argv[1:3])
CHROME = sys.argv[3]
ONLY = sys.argv[4] if len(sys.argv) > 4 else ""
P = "11111111-1111-4111-8111-111111111111"
ID = "22222222-2222-4222-8222-222222222222"
j = lambda **kw: json.dumps(kw).encode()

REF, CLIP = "33333333-3333-4333-8333-333333333333", "44444444-4444-4444-8444-444444444444"
status = (["status", ID], b"")

def lose(pattern):
    """A step that deletes files from the home folder, as an interrupted run or a tidy owner would."""
    def step(run):
        for f in list(run.home.glob(pattern)): f.unlink()
    return step

class Run:
    """One binary in one home folder: what it printed and what is still running."""
    def __init__(self, binary, env, home):
        self.binary, self.env, self.home, self.lines, self.child = binary, env, home, [], None
    def start(self, args, data):
        self.child = subprocess.Popen([self.binary, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env, cwd=self.home / "work")
        self.child.stdin.write(data); self.child.stdin.close(); self.child.stdin = None
    def terminal(self, *args):
        """Starts a command that insists on a person at a terminal."""
        near, far = pty.openpty()
        self.child = subprocess.Popen([self.binary, *args], stdin=far, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env, cwd=self.home / "work")
        os.close(far); self.tty = near
    def finish(self, note=""):
        try:
            out, err = self.child.communicate(timeout=LIMIT)
        except subprocess.TimeoutExpired:
            self.child.terminate()
            out, err = self.child.communicate()
            note = f"still running after {LIMIT} s\n"
        self.lines.append(f"{note}exit {self.child.returncode}\n{out.decode()}{err.decode()}")
    def call(self, args, data=b""):
        self.start(args, data); self.finish()
    def until(self, args, ready):
        """Repeats a status command until its output is ready, and records only that last output."""
        limit = time.monotonic() + LIMIT
        while True:
            before = len(self.lines)
            self.call(args)
            if ready in self.lines[-1] or time.monotonic() > limit: return
            del self.lines[before:]
            time.sleep(0.1)

def person(*args): return lambda run: run.terminal(*args)
def browser_up(run):
    limit = time.monotonic() + LIMIT
    while not subprocess.run(["pgrep", "-f", f"user-data-dir={run.home}"], capture_output=True).stdout:
        assert time.monotonic() < limit, "no browser"
        time.sleep(0.05)
    time.sleep(1)
def background(*args, **data): return lambda run: run.start(list(args), j(**data))
def submitted(run):
    """Waits until the job has clicked Generate and is waiting for its result."""
    limit = time.monotonic() + LIMIT
    while not any("submission_uncertain" in f.read_text() for f in run.home.glob(".local/share/*/*/status.json")):
        assert time.monotonic() < limit, "never submitted"
        time.sleep(0.02)
    time.sleep(1)
def killed(sign): return lambda run: (run.child.send_signal(sign), run.finish())
def browser_dies(run):
    pids = subprocess.run(["pgrep", "-f", f"user-data-dir={run.home}"], capture_output=True, text=True).stdout.split()
    assert pids, "no browser"
    for pid in pids: subprocess.run(["kill", "-9", pid], capture_output=True)
def ends(run): run.finish()
def settles(*args, ready='"runner_active":false'): return lambda run: run.until(list(args), ready)

CASES = {
    "doctor live": [(["doctor", "live"], b"")], "doctor deep": [(["doctor", "live", "--deep", P], b"")],
    "projects": [(["projects"], b"")], "credits": [(["credits"], b"")],
    "models image": [(["models", "image", P], b"")], "models video": [(["models", "video", P], b"")],
    "options image": [(["options", "image", P], b"")], "options video": [(["options", "video", P], j(references=True))],
    "check image": [(["check", "image"], j(project=P, prompt="x", aspect="16:9", resolution="2K", thinking="high", count=3))],
    "check video": [(["check", "video"], j(project=P, prompt="x", duration=8, resolution="720p", max_credits=20, count=2))],
    "check model": [(["check", "image"], j(project=P, prompt="x", model="Nano Banana 9"))],
    "image": [(["image"], j(project=P, prompt="two\n\nlines", count=2, id=ID, out_dir="shots")), status, (["image"], j(project=P, prompt="again", id=ID)), (["library"], b"")],
    "image default project": [(["image"], j(prompt="new", id=ID)), (["plan", "image"], j(prompt="next"))],
    "image partial": [(["image"], j(project=P, prompt="partial", count=2, id=ID)), status],
    "image denied": [(["image"], j(project=P, prompt="denied", id=ID)), status],
    "image unusual": [(["image"], j(project=P, prompt="unusual", id=ID)), status],
    "image forbidden": [(["image"], j(project=P, prompt="forbidden", id=ID)), status],
    "image limit": [(["image"], j(project=P, prompt="limit", id=ID)), status],
    "image refs": [(["image"], j(project=P, prompt="blend", refs=["ref.png"], ref_ids=[REF], characters=["Ada"], id=ID)), status],
    "video": [(["video"], j(project=P, prompt="turn", count=1, duration=5, max_credits=10, id=ID, out_file="turn.mp4")), status],
    "video frames": [(["video"], j(project=P, prompt="turn", frames=["ref.png"], frame_ids=[], duration=5, max_credits=10, id=ID)), status],
    "video over budget": [(["video"], j(project=P, prompt="turn", count=2, max_credits=10, id=ID)), status],
    "upload": [(["upload"], j(project=P, id=ID, path="ref.png")), status],
    "project create": [(["project", "create"], j(id=ID, name="Trailer")), status],
    "clip check": [(["clip", "extend", "check"], j(project=P, media_id=CLIP, prompt="go on", duration=6))],
    "clip edit": [(["clip", "edit", "run"], j(project=P, media_id=CLIP, prompt="blue", id=ID, max_credits=12)), status],
    "clip extend": [(["clip", "extend", "run"], j(project=P, media_id=CLIP, prompt="go on", duration=6, id=ID, max_credits=20)), status],
    "clip blocked": [(["clip", "edit", "run"], j(project=P, media_id=CLIP, prompt="wrong target", id=ID, max_credits=12)), status],
    "clip budget": [(["clip", "edit", "run"], j(project=P, media_id=CLIP, prompt="blue", id=ID, max_credits=11)), status],
    "upscale options": [(["upscale", "options"], j(project=P, media_id=REF, mode="image"))],
    "upscale image": [(["upscale", "run"], j(project=P, media_id=REF, mode="image", resolution="2K", id=ID, out="big.png")), status],
    "upscale unpriced": [(["upscale", "run"], j(project=P, media_id=REF, mode="image", resolution="4K", id=ID)), status],
    "upscale video": [(["upscale", "run"], j(project=P, media_id=CLIP, mode="video", resolution="1080p", id=ID)), status],
    "download image": [(["download"], j(project=P, media_id=REF, mode="image", aspect="1:1", out="copy.png"))],
    "download clip": [(["download"], j(project=P, media_id=CLIP, mode="video", aspect="16:9", out="copy.mp4"))],
    "recover image": [(["image"], j(project=P, prompt="again", id=ID)), lose(f".local/share/*/{ID}/*.png"), (["recover"], j(id=ID)), status],
    "recover clip": [(["video"], j(project=P, prompt="turn", duration=5, max_credits=10, id=ID)), lose(f".local/share/*/{ID}/*.mp4"), (["recover"], j(id=ID, out="back.mp4")), status],
    "batch": [(["batch", "run"], j(id=ID, jobs=[{"mode": "image", "project": P, "prompt": "a"}, {"mode": "image", "project": P, "prompt": "b", "count": 2}])), (["batch", "status", ID], b"")],
    "batch stops": [(["batch", "run"], j(id=ID, jobs=[{"mode": "image", "project": P, "prompt": "unusual"}, {"mode": "image", "project": P, "prompt": "b"}])), (["batch", "status", ID], b"")],
    "login": [person("login"), ends, person("login"), ends, (["credits"], b"")],
    "login without a terminal": [(["login"], b""), (["open"], b"")],
    "open": [person("open", P), browser_up, browser_dies, ends],
    "crash after submit": [background("image", project=P, prompt="partial", count=2, id=ID), submitted, killed(signal.SIGKILL), status, (["image"], j(project=P, prompt="partial", count=2, id=ID)), status],
    "interrupt after submit": [background("image", project=P, prompt="partial", count=2, id=ID), submitted, killed(signal.SIGTERM), status],
    "browser dies": [background("image", project=P, prompt="partial", count=2, id=ID), submitted, browser_dies, ends, status, (["image"], j(project=P, prompt="partial", count=2, id=ID))],
    "batch in background": [(["batch", "start"], j(id=ID, jobs=[{"mode": "image", "project": P, "prompt": "a"}, {"mode": "image", "project": P, "prompt": "b"}])), settles("batch", "status", ID)],
    "job in background": [(["image"], j(project=P, prompt="later", id=ID, wait=False)), settles("status", ID, ready='"state":"complete"')],
    "batch browser dies": [(["batch", "start"], j(id=ID, jobs=[{"mode": "image", "project": P, "prompt": "partial", "count": 2}, {"mode": "image", "project": P, "prompt": "b"}])), submitted, browser_dies, settles("batch", "status", ID)],
    "mcp": [(["mcp"], b"".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": n, "arguments": a}}).encode() + b"\n" for i, (n, a) in enumerate([
        ("image", {"project": P, "prompt": "over mcp", "id": ID}), ("status", {"id": ID}), ("projects", {})])))],
}

UUIDS = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

def plain(text, home, seen):
    text = text.replace(str(home), "HOME").replace("bloodflow", "gflow-rs").replace("BLOODFLOW", "GFLOW_RS")
    text = text.replace("Invalid argument (os error 22)", "browser disconnected")
    text = re.sub(r"\b[0-9a-f]{32}\b", "HEX", text)
    text = re.sub(r'("(?:generation_digest|fingerprint)": ?)"[0-9a-f]{64}"', r'\1"DIGEST"', text)
    text = re.sub(r"(data/uploads/\S+) 0o6[04][04]:", r"\1 mode:", text)
    text = UUIDS.sub(lambda m: seen.setdefault(m[0], f"id{len(seen)}"), text)
    text = re.sub(r'"(\w*(?:_ms|_reads)|replies)(\\?": ?)\d+', r'"\1\g<2>0', text)
    return re.sub(r'"chrome_version":"[^"]*"', '"chrome_version":"V"', text)

def tree(home):
    out = {}
    root = next(home.glob(".local/share/*"), None)
    for base, name in ((root, "data"), (home / "work", "work")):
        for f in sorted(base.rglob("*")) if base else []:
            rel = f.relative_to(base)
            if rel.parts[0] == "profile" or f.is_dir(): continue
            body = json.dumps(json.loads(f.read_text()), sort_keys=True) if f.suffix == ".json" and f.name != "browser.json" else f.stat().st_size
            out[f"{name}/{rel} {oct(f.stat().st_mode & 0o777)}"] = body
    return out

READS = {"as29s", "Zzl0ze"}
LIMIT = int(os.environ.get("LIMIT", 60))

def play(binary, name, steps, clip):
    with tempfile.TemporaryDirectory(prefix="live", ignore_cleanup_errors=True) as tmp:
        home = pathlib.Path(tmp).resolve(); (home / "work").mkdir()
        with FakeFlow(CHROME, home / "flow") as flow:
            flow.clip = clip
            flow.add_tile("Study", REF); flow.add_tile("Take", CLIP, "55555555-5555-4555-8555-555555555555")
            (home / "work/ref.png").write_bytes(png(64, 36, (9, 120, 40)))
            env = {"HOME": str(home), "PATH": f"{flow.bin}:/opt/homebrew/bin:/usr/bin:/bin", "GFLOW_RS_CHROME": str(flow.chrome), "BLOODFLOW_CHROME": str(flow.chrome), "TMPDIR": os.environ.get("TMPDIR", "/tmp")}
            run, start = Run(binary, env, home), time.monotonic()
            for step in steps:
                step(run) if callable(step) else run.call(*step)
            lines = run.lines
            took = time.monotonic() - start
            files = tree(home)
            seen = {P: "PROJECT", ID: "JOB", REF: "REF", CLIP: "CLIP"}
            text = plain("\n".join(lines), home, seen)
            listing = sorted((f"{name}: {body}" for name, body in files.items()), key=lambda row: UUIDS.sub(lambda m: seen.get(m[0], "~"), row))
            text += "\n" + "\n".join(sorted(plain(row, home, seen) for row in listing))
            posts = [(rpc, data[1:]) for rpc, data in flow.posts if rpc != "nzlxg"]
            reads = sorted((p for p in posts if p[0] in READS), key=str)
            subprocess.run(["pkill", "-9", "-f", f"user-data-dir={home}"])
            return text + "\nposts " + plain(json.dumps([reads, [p for p in posts if p[0] not in READS]]), home, seen), took

def main():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "clip.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=1920x1080:d=0.2", "-c:v", "libx264", "-pix_fmt", "yuv420p", path], check=True)
        clip = open(path, "rb").read()
    names = [n for n in CASES if any(n == part[1:] if part.startswith("=") else part in n for part in ONLY.split(","))]
    with ThreadPoolExecutor(4) as pool:
        runs = {n: [pool.submit(play, b, n, CASES[n], clip) for b in (RUST, BLOOD)] for n in names}
        bad = 0
        for n in names:
            (want, a), (got, b) = (r.result() for r in runs[n])
            same = want == got; bad += not same
            exits = " ".join(re.findall(r"^exit (-?\d+)$", want, re.M))
            print(f"{'same' if same else 'DIFF'}  {n}  (exit {exits})  rust {a:.2f}s  blood {b:.2f}s", flush=True)
            if not same or "-v" in sys.argv:
                rows = want.split("\n") if same else difflib.unified_diff(want.split("\n"), got.split("\n"), "rust", "blood", n=0, lineterm="")
                print("\n".join(f"  {row}" for row in rows))
    print(f"{len(names) - bad}/{len(names)} identical")
    sys.exit(bool(bad))

main()
