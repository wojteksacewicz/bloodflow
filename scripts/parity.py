"""Runs the same commands through gflow-rs and bloodflow and compares exit codes and output bytes.

Usage: parity.py GFLOW_RS BLOODFLOW [NAME_FILTER]
"""
import base64, fcntl, hashlib, json, os, pathlib, pty, re, shutil, stat, struct, subprocess, sys, tempfile, time, uuid, zlib

RUST, BLOOD = map(os.path.abspath, sys.argv[1:3])
ONLY = sys.argv[3] if len(sys.argv) > 3 else ""
P = "11111111-1111-4111-8111-111111111111"
ID = "22222222-2222-4222-8222-222222222222"

def same(text):
    text = text.replace("bloodflow", "gflow-rs").replace("BLOODFLOW", "GFLOW_RS")
    text = re.sub(r" at line \d+ column \d+", "", text)
    return text

def run(binary, args, data, env, cwd):
    p = subprocess.run([binary, *args], input=data, capture_output=True, env=env, cwd=cwd, timeout=30)
    return p.returncode, p.stdout.decode()

def j(**kw):
    return json.dumps(kw).encode()

def mcp(*messages):
    return b"".join((m if isinstance(m, bytes) else json.dumps(m).encode()) + b"\n" for m in messages)

def call(name, **arguments):
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}

CASES = {
    "capabilities": (["capabilities"], b""), "no args": ([], b""), "version": (["--version"], b""), "help": (["--help"], b""),
    "help image": (["image", "--help"], b""), "help video": (["video", "-h"], b""), "help plan": (["plan", "image", "--help"], b""),
    "help check": (["check", "video", "--help"], b""), "help batch": (["batch", "--help"], b""), "unknown": (["nonsense"], b""),
    "plan": (["plan", "image"], j(project=P, prompt="hi", resolution="2k", thinking="HIGH", count=4)),
    "plan prompt": (["plan", "image", "sunset"], b""), "plan dash": (["plan", "image", "-x"], b""),
    "plan both": (["plan", "image", "sunset"], b"{}"),
    "plan video": (["plan", "video"], j(project=P, prompt="hi")), "plan video paid": (["plan", "video"], j(project=P, prompt="hi", max_credits=12, duration=8)),
    "plan alias": (["plan", "image"], j(project=P, prompt=" a\r\nb\r ", model="nano3")), "plan alias video": (["plan", "video"], j(prompt="x", model=" Omni ")),
    "plan wrong model": (["plan", "image"], j(prompt="x", model="veo 4")), "plan model": (["plan", "video"], j(prompt="x", model="Nano Banana 3")),
    "plan out": (["plan", "image"], j(prompt="x", out_file="shot.png")), "plan out dir": (["plan", "image"], j(prompt="x", out_dir="new/dir", count=2)),
    "plan taken": (["plan", "image"], j(prompt="x", out_file="taken.png")), "plan alt taken": (["plan", "image"], j(prompt="x", out_file="taken.jpg")),
    "plan out many": (["plan", "image"], j(prompt="x", out_file="a.png", count=2)), "plan out ext": (["plan", "image"], j(prompt="x", out_file="a.gif")),
    "plan out both": (["plan", "image"], j(prompt="x", out="a.png", out_file="b.png")), "plan long name": (["plan", "image"], j(prompt="x", out="n" * 256 + ".png")),
    "plan refs": (["plan", "image"], j(project=P, prompt="x", refs=["ref.png"], ref_ids=[ID], characters=["Ada"])),
    "plan bad ref": (["plan", "image"], j(prompt="x", refs=["missing.png"])), "plan text ref": (["plan", "image"], j(prompt="x", refs=["note.txt"])),
    "plan bound": (["plan", "image"], j(prompt="x", ref_ids=[ID])), "plan self ref": (["plan", "image"], j(project=P, prompt="x", ref_ids=[P])),
    "plan id": (["plan", "image"], j(project=P, prompt="x", id=ID)), "plan nil id": (["plan", "image"], j(prompt="x", id="0" * 32)),
    "plan urn": (["plan", "image"], j(project="urn:uuid:" + P, prompt="x")), "plan frames": (["plan", "video"], j(prompt="x", frame_ids=[ID, P], duration=11)),
    "wait": (["plan", "image"], j(prompt="x", wait=1)), "dup": (["plan", "image"], b'{"prompt":"a","prompt":"b"}'),
    "video guard": (["video"], j(project=P, prompt="x")), "video nan": (["video"], j(prompt="x", max_credits=-1)),
    "design none": (["design", "nope"], b"{}"), "status none": (["status"], b""), "status bad": (["status", ID], b""), "library none": (["library"], b""),
    "stop": (["stop"], b""), "nil project": (["models", "image", "0" * 32], b""), "clean flag": (["clean", "--nope"], b""),
    "mcp init": (["mcp"], mcp({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, {"jsonrpc": "2.0", "id": "a", "method": "ping"}, {"jsonrpc": "2.0", "method": "note"})),
    "mcp list": (["mcp"], mcp({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})),
    "mcp errors": (["mcp"], mcp(b"{oops", {"id": 1, "method": "nope"}, call("nope"), b"")),
    "mcp big": (["mcp"], b"x" * ((8 << 20) + 5000) + b"\n" + mcp({"id": 2, "method": "ping"})),
    "mcp calls": (["mcp"], mcp(call("capabilities"), call("plan", mode="image", prompt="x", project=P), call("plan", mode="gif", prompt="x"),
        call("plan", mode="image"), call("image", prompt="x", nope=1), call("video", prompt="x"), call("doctor", project=P), call("status", progress="x"),
        call("batch", action="status", id=ID, max_credits=1), call("options", mode="image"))),
}
BAD = {"count": [0, 5, 256, "2", 1.0, None], "aspect": ["2:7", 3], "resolution": ["4K", ""], "thinking": ["auto"], "asking": [True], "project": ["../", None, "0" * 32],
       "duration": [4], "max_credits": [1, 4294967296, -1], "refs": ["x", [1]], "characters": [[" "], ["a\n"]], "prompt": ["", 3, "x" * 32001], "id": [None, 5], "ref_ids": [["z"]], "ünk": [1]}
for key, values in BAD.items():
    for i, v in enumerate(values):
        CASES[f"bad {key} {i}"] = (["plan", "image"], json.dumps({"prompt": "x", key: v}).encode())

def png(kind, size=32):
    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))

    inter = kind == "interlaced"
    palette = kind == "palette"
    deep = kind == "16bit"
    header = struct.pack(">IIBBBBB", size, size, 16 if deep else 8, 3 if palette else 6, 0, 0, inter)
    if kind == "wide":
        header = struct.pack(">IIBBBBB", 16385, 1, 8, 6, 0, 0, 0)
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(bytes(1 + 16385 * 4)))
            + chunk(b"IEND", b"")
        )
    data = bytearray()
    for x, y, dx, dy in (
        [(0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)]
        if inter
        else [(0, 0, 1, 1)]
    ):
        for j in range(y, size, dy):
            data.append(0)
            for i in range(x, size, dx):
                if palette:
                    data.append((i + j) % 2)
                else:
                    for c in [i * 7, j * 5, 180, (i + j) * 4]:
                        data.extend([c, c] if deep else [c])
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + (chunk(b"PLTE", b"\x01\x22\xff\xff\xff\xff") if palette else b"")
        + chunk(b"IDAT", zlib.compress(data))
        + chunk(b"IEND", b"")
    )


def samples(cwd):
    for kind in ["8bit", "16bit", "palette", "interlaced", "wide"]:
        (cwd / f"{kind}.png").write_bytes(png(kind))
    (cwd / "small.png").write_bytes(png("8bit", 16))

    def tool(*args):
        subprocess.run(args, cwd=cwd, check=True)

    tool("ffmpeg", "-v", "error", "-i", "8bit.png", "baseline.jpg")
    tool("jpegtran", "-progressive", "-outfile", "progressive.jpg", "baseline.jpg")
    for kind, args in [("lossy", ["-noalpha"]), ("alpha", []), ("lossless", ["-lossless"])]:
        tool("cwebp", "-quiet", *args, "8bit.png", "-o", kind + ".webp")


TARGET = dict(project=P, media_id=ID)
for mode, sizes in [("image", ["2k", "4K", "8k", "1080p", None]), ("video", ["720P", "1080p", "4k", "8K"])]:
    for size in sizes:
        CASES[f"surface upscale {mode} {size}"] = (["upscale", "plan"], j(**TARGET, mode=mode, resolution=size))
for i, opts in enumerate(
    [dict(max_credits=8), dict(allow_unpriced=True), dict(foo=1), dict(id="0" * 32), dict(allow_unpriced=0)]
):
    CASES[f"surface upscale guard {i}"] = (["upscale", "plan"], j(**TARGET, mode="video", resolution="4k", **opts))
for action in ["edit", "extend"]:
    for i, opts in enumerate(
        [
            {},
            dict(duration=10),
            dict(duration=2),
            dict(duration=11),
            dict(max_credits=9),
            dict(prompt=" "),
            dict(refs=[]),
            dict(project=ID),
            dict(duration="4"),
        ]
    ):
        CASES[f"surface clip {action} {i}"] = (
            ["clip", action, "plan"],
            j(**(TARGET | dict(prompt="private") | opts)),
        )
for label, args, data in [
    ("upscale credit", ["upscale", "run"], j(**TARGET, mode="video", resolution="4k", id=P, max_credits=0)),
    ("upscale collision", ["upscale", "plan"], j(**TARGET, mode="image", resolution="4K", out="taken.jpg")),
    ("clip guard", ["clip", "edit", "run"], j(**TARGET, prompt="private", id=P, max_credits=0)),
    ("options model", ["options", "image", P], j(model="")),
    ("options refs", ["options", "image", P], j(references=True)),
    ("options unknown", ["options", "video", P], j(prompt="private")),
    ("options type", ["options", "video", P], j(references=1)),
    ("doctor bad", ["doctor", "live", "--deep", "invalid"], b""),
    ("doctor nil", ["doctor", "live", "--deep", "0" * 32], b""),
    ("create name", ["project", "create"], j(name="  ", id=ID)),
    ("create duplicate", ["project", "create"], j(name="private", id=ID)),
    ("create unknown", ["project", "create"], j(name="private", id=ID, nope=0)),
    ("upload duplicate", ["upload"], j(project=P, id=ID, path="8bit.png")),
    ("upload fields", ["upload"], j(project=P, id=ID, path=3)),
    ("upload missing", ["upload"], j(project=P, id=ID, path="missing.png")),
    ("upload text", ["upload"], j(project=P, id=ID, path="note.txt")),
]:
    CASES["surface " + label] = (args, data)
for name in [
    "8bit.png",
    "16bit.png",
    "palette.png",
    "interlaced.png",
    "baseline.jpg",
    "progressive.jpg",
    "alpha.webp",
    "lossy.webp",
    "lossless.webp",
]:
    CASES["surface image " + name] = (["plan", "image"], j(prompt="ok", refs=[name]))
for label, name in [("wide", "wide.png"), ("large", "large.png")]:
    CASES["surface upload " + label] = (["upload"], j(project=P, id=ID, path=name))
    CASES["surface image " + label] = (["plan", "image"], j(prompt="ok", refs=[name]))
    CASES["surface design " + label] = (["design", "svg"], j(layers=[name], out="result.svg"))
for ext in ["png", "jpg", "webp"]:
    CASES["surface upload corrupt " + ext] = (["upload"], j(project=P, id=ID, path="bad." + ext))
    CASES["surface image corrupt " + ext] = (["plan", "image"], j(prompt="ok", refs=["bad." + ext]))
for i, layers in enumerate(
    [
        ["8bit.png", "16bit.png", "palette.png", "interlaced.png"],
        [],
        ["8bit.png", "small.png"],
        ["baseline.jpg"],
        ["8bit.png"] * 33,
        [1],
    ]
):
    CASES[f"surface design svg {i}"] = (["design", "svg"], j(layers=layers, out="result.svg"))
CASES["surface design overwrite"] = (["design", "svg"], j(layers=["8bit.png"], out="taken.svg"))
DOCS = {
    "roundtrip": "<svg><image href='DATA'/><image href='SECOND'/></svg>",
    "xlink": "<s:svg xmlns:s='http://www.w3.org/2000/svg'><s:image xlink:href='DATA'/></s:svg>",
    "external": "<svg><image href='DATA'/><image href='file:///not-allowed'/></svg>",
    "invalid": "<svg><image href='data:image/png;base64,AAAA'/></svg>",
    "doctype": "<!DOCTYPE svg><svg/>",
    "missing": "<svg><image/></svg>",
    "foreign": "<svg><image xmlns='urn:other' href='DATA'/></svg>",
    "ambiguous": "<svg><image href='DATA' xlink:href='DATA'/></svg>",
    "nested": "<svg>" + "<g>" * 128 + "</g>" * 128 + "</svg>",
    "unclosed": "<svg><image href='DATA'/>",
    "double": "<svg/><svg/>",
    "mismatch": "<svg><g></svg>",
    "too many": "<svg>" + "<image href='DATA'/>" * 33 + "</svg>",
}
for value in ["!", "abc", "AB==", "AA=A", "AAAAA"]:
    DOCS["base64 " + value] = f"<svg><image href='data:image/png;base64,{value}'/></svg>"
for key in DOCS:
    CASES["surface design layers " + key] = (["design", "layers"], j(source="source.svg", out="result"))


def surface_setup(case, home, cwd, binary, fixtures):
    if "duplicate" in case:
        (home / ".local" / "share" / ("gflow-rs" if binary == RUST else "bloodflow") / ID).mkdir(parents=True)
    if any(k in case for k in ["design", "image", "upload"]):
        if not fixtures.exists():
            fixtures.mkdir()
            samples(fixtures)
        for f in fixtures.iterdir():
            (cwd / f.name).write_bytes(f.read_bytes())
        for ext, base in [("png", "8bit"), ("jpg", "baseline"), ("webp", "alpha")]:
            (cwd / ("bad." + ext)).write_bytes((cwd / (base + "." + ext)).read_bytes()[:18])
    if case.endswith(" large"):
        with (cwd / "large.png").open("wb") as file:
            file.truncate((32 << 20) + 1)
    if case.startswith("surface design layers "):

        def embed(kind):
            return "data:image/png;base64,\n " + base64.b64encode(png(kind)).decode()

        doc = (
            DOCS[case.removeprefix("surface design layers ")]
            .replace("DATA", embed("8bit"))
            .replace("SECOND", embed("palette"))
        )
        (cwd / "source.svg").write_text(doc)
    (cwd / "taken.svg").write_text("keep")


def surface_files(cwd):
    return {
        str(f.relative_to(cwd)): f.read_bytes() if f.is_file() else None
        for f in cwd.rglob("*")
        if f.relative_to(cwd).parts[0].startswith(("result", "taken.svg", ".gflow-design-"))
    }


B = "33333333-3333-4333-8333-333333333333"
M = "44444444-4444-4444-8444-444444444444"
ROW = dict(mode="image", id=ID, project=P, prompt="sunset")
MANIFEST = j(id=B, jobs=[ROW])
BATCH = f"batches/{B}"
MEDIA = f"{ID}/{M}.png"
STATUS = f"{ID}/status.json"
CHECKPOINT = f"{BATCH}/checkpoint.json"
QUEUE = dict(
    id=B,
    project=None,
    fingerprint="fixture",
    digests=[[]],
    max_credits=0,
    reserved_credits=0,
    jobs=[dict(id=ID, project=P, mode="image", count=2, max_credits=0)],
)


def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


PIXELS = (
    b"\x89PNG\r\n\x1a\n"
    + chunk(b"IHDR", struct.pack(">IIBBBBB", 320, 180, 8, 2, 0, 0, 0))
    + chunk(b"IDAT", zlib.compress(bytes(180 * (1 + 320 * 3))))
    + chunk(b"IEND", b"")
)
FILE = dict(
    media_id=M, path=f"$ROOT/{MEDIA}", ext="png", width=320, height=180, sha256=hashlib.sha256(PIXELS).hexdigest()
)
STATUS_CMDS = [(f"status {ID}", b""), (f"status --progress {ID}", b"")]
BATCH_STATUS = (f"batch status {B}", b"")
CANCEL = (f"batch cancel {B}", b"")
RECOVER = ("recover", j(id=ID))
DOWNLOAD = ("download", j(media_id=M))


def cached(count=1):
    return {
        MEDIA: PIXELS,
        f"{ID}/media.json": dict(
            id=ID, project=P, mode="image", aspect="16:9", count=count, items=[dict(media_id=M)]
        ),
        STATUS: dict(
            id=ID, project=P, state="complete" if count == 1 else "partial", submitted=True, files=[FILE]
        ),
    }


def queue(state):
    return {CHECKPOINT: [0, state, []], f"{BATCH}/queue.json": QUEUE, f"batches/{ID}.claim": uuid.UUID(B).bytes}


SEQUENCES = {
    "batch random": ({}, [("batch plan", j(jobs=[dict(ROW)]))]),
    "batch lost worker": (
        {"daemon.lock": None},
        [("batch run", MANIFEST), BATCH_STATUS, *STATUS_CMDS, ("batch run", MANIFEST), CANCEL],
    ),
    "batch emergency": (
        {
            **cached(),
            **queue("delivery_failed"),
            f"{BATCH}/queue.json": dict(QUEUE, jobs=[dict(QUEUE["jobs"][0], count=1)]),
            f"{BATCH}/{STATUS}": dict(cached()[STATUS], status_write_failed=True),
            STATUS: dict(id=ID, state="submission_uncertain"),
        },
        [*STATUS_CMDS, BATCH_STATUS, RECOVER, BATCH_STATUS, *STATUS_CMDS],
    ),
    "batch cancelled preparing": (
        {**queue("submitting"), STATUS: dict(id=ID, state="preparing", submitted=False)},
        [CANCEL, BATCH_STATUS, *STATUS_CMDS],
    ),
    "batch refused": (
        {**queue("submitting"), STATUS: dict(id=ID, state="refused")},
        [BATCH_STATUS, CANCEL, BATCH_STATUS],
    ),
    "batch damaged delivery": (
        {**cached(2), **queue("partial"), MEDIA: b"changed"},
        [(f"batch accept-partial {B}", b""), BATCH_STATUS],
    ),
    "batch interrupted": (
        {**cached(2), **queue("submitting")},
        [BATCH_STATUS, RECOVER, BATCH_STATUS, (f"batch accept-partial {B}", b""), BATCH_STATUS],
    ),
    "batch unclaimed": ({CHECKPOINT: [0, "submitting"], f"{BATCH}/queue.json": QUEUE}, [BATCH_STATUS, CANCEL]),
    "batch output collision": (
        {},
        [("batch plan", j(id=B, jobs=[dict(ROW, out="a.jpg"), dict(ROW, id=M, out="a.png")]))],
    ),
    "batch bad id": ({}, [("batch status not-a-uuid", b""), ("batch cancel bad", b"")]),
    "catalog bad input": (
        {},
        [
            ("library", j(project=3)),
            ("download", j(mode=3)),
            ("download", j(media_id=None)),
            ("download", j(mode="bad")),
            ("recover", b"{}"),
            ("recover", j(id="bad")),
        ],
    ),
    "batch verified resume": (
        {
            **cached(),
            **queue("submitting"),
            f"{BATCH}/queue.json": dict(QUEUE, fingerprint="$FINGERPRINT", jobs=[dict(QUEUE["jobs"][0], count=1)]),
        },
        [BATCH_STATUS, ("batch run", MANIFEST), BATCH_STATUS],
    ),
    "batch defaults": (
        {},
        [
            (
                "batch plan",
                j(
                    id=B,
                    jobs=[dict(mode="image", prompt="a"), dict(mode="video", prompt="b")],
                    per_video_credits=5,
                ),
            )
        ],
    ),
    "batch duplicate": ({}, [("batch plan", j(id=B, jobs=[ROW, ROW])), ("batch start", j(id=B, jobs=[ROW, ROW]))]),
    "batch resume": (
        {},
        [
            ("batch plan", MANIFEST),
            ("batch run", MANIFEST),
            BATCH_STATUS,
            ("batch run", MANIFEST),
            ("batch run", j(id=B, jobs=[dict(ROW, prompt="changed")])),
            CANCEL,
            BATCH_STATUS,
            *STATUS_CMDS,
        ],
    ),
    "batch start": ({}, [("batch start", MANIFEST), BATCH_STATUS, CANCEL, BATCH_STATUS, *STATUS_CMDS]),
    "batch partial": (
        {**cached(2), **queue("partial")},
        [BATCH_STATUS, (f"batch accept-partial {B}", b""), BATCH_STATUS, *STATUS_CMDS],
    ),
    "batch uncertain": (queue("submitting"), [BATCH_STATUS, CANCEL, BATCH_STATUS, *STATUS_CMDS]),
    "batch ready": (
        {CHECKPOINT: [0, "paused"], f"{BATCH}/queue.json": QUEUE},
        [BATCH_STATUS, *STATUS_CMDS, CANCEL, ("batch plan", MANIFEST)],
    ),
    "status complete": (cached(), STATUS_CMDS),
    "status partial": (cached(2), STATUS_CMDS),
    "status uncertain": (
        {STATUS: dict(id=ID, state="submission_uncertain", submitted=None, retry=False)},
        STATUS_CMDS,
    ),
    "status damaged": ({STATUS: b"{"}, STATUS_CMDS),
    "status missing": ({}, STATUS_CMDS),
    "catalog local": (
        cached(),
        [
            ("library", b""),
            DOWNLOAD,
            ("download", j(media_id=M, out_file="result.png")),
            RECOVER,
            *STATUS_CMDS,
            RECOVER,
        ],
    ),
    "catalog partial": (cached(2), [RECOVER, *STATUS_CMDS]),
    "catalog damaged": ({**cached(), MEDIA: b"changed"}, [("library", b""), DOWNLOAD, RECOVER, *STATUS_CMDS]),
    "catalog missing": ({k: v for k, v in cached().items() if k != MEDIA}, [("library", b""), *STATUS_CMDS]),
    "catalog security": (
        {
            STATUS: dict(id=ID, state="submission_uncertain", code="flow_security_warning"),
            f"{ID}/media.json": cached()[f"{ID}/media.json"],
        },
        [RECOVER, *STATUS_CMDS],
    ),
    "catalog missing recover": (
        {k: v for k, v in cached().items() if k != MEDIA}
        | {STATUS: dict(id=ID, state="submission_uncertain", code="flow_security_warning")},
        [DOWNLOAD, RECOVER],
    ),
    "catalog invalid": (
        {},
        [("library", j(test=1)), ("download", j(media_id=M, unknown=True)), ("recover", j(id=ID))],
    ),
    "status changed output": (
        {**cached(), STATUS: dict(cached()[STATUS], files=[dict(FILE, path="$ROOT/lost.png")])},
        STATUS_CMDS,
    ),
    "status delivery damaged": (
        {**cached(), f"{ID}/delivery/status.json": dict(generation_digest="wrong")},
        STATUS_CMDS,
    ),
    "catalog failed save": ({**cached(), f"{ID}/delivery": b"blocked"}, [RECOVER, *STATUS_CMDS]),
    "catalog denied overwrite": (
        {**cached(), f"{ID}/media.json": dict(cached()[f"{ID}/media.json"], project=B)},
        [RECOVER, DOWNLOAD],
    ),
    "catalog malformed": ({**cached(), f"{M}/media.json": b"{"}, [("library", b""), DOWNLOAD]),
    "clean invalid": (
        {},
        [("clean --older-than bad", b""), ("clean --older-than", b""), ("clean --older-than 1dd", b"")],
    ),
    "clean storage": (
        {
            **cached(),
            STATUS: dict(id=ID, state="complete"),
            f"{M}/status.json": dict(id=M, state="submission_uncertain"),
            "profile/data": b"abc",
        },
        [("clean", b""), ("clean --older-than 1d", b""), ("clean --yes", b""), ("clean", b"")],
    ),
    "uninstall storage": (
        {**cached(), "profile/data": b"abc", "downloads/file": b"x"},
        [("uninstall --keep-media", b""), ("uninstall --keep-media --yes", b"")],
    ),
    "logout storage": ({"profile/data": b"x"}, [("logout", b"")]),
}


def snapshot(root, normalize):
    files = {}
    for p in sorted(root.rglob("*")):
        data = None
        if p.is_file():
            raw = p.read_bytes()
            if p.name == "indexed-v3" and len(raw) == 16:
                data = "current" if int.from_bytes(raw, "little") == p.parent.stat().st_mtime_ns else "stale"
            elif p.suffix == ".json":
                try:
                    data = json.loads(normalize(raw.decode()))
                except ValueError:
                    data = raw.hex()
            elif p.suffix in (".queued", ".claim", ".cancelled") and len(raw) % 16 == 0:
                data = [normalize(str(uuid.UUID(bytes=raw[i : i + 16]))) for i in range(0, len(raw), 16)]
            else:
                data = raw.hex()
        files[normalize(str(p.relative_to(root)))] = (oct(stat.S_IMODE(p.stat().st_mode)), data)
    return files


def sequence(binary, seed, commands, tmp):
    with tempfile.TemporaryDirectory(dir=tmp) as tmpdir:
        home = pathlib.Path(tmpdir)
        root = home / ".local/share" / ("bloodflow" if binary == BLOOD else "gflow-rs")
        root.mkdir(parents=True, mode=0o700)
        exe = home / "tool"
        shutil.copy2(binary, exe)
        env = {
            "HOME": str(home),
            "PATH": os.environ["PATH"],
            "TMPDIR": str(home),
            "BLOODFLOW_CHROME": str(home / "no-chrome"),
            "GFLOW_RS_CHROME": str(home / "no-chrome"),
        }
        ids = {}
        generation_digest = None

        def normalize(s):
            s = same(s.replace(str(root), "$ROOT").replace(str(home), "$HOME"))
            if generation_digest:
                s = s.replace(generation_digest, "$GENERATION_SHA256")

            def replace(m):
                key = m.group()
                return key if key in (P, ID, B, M) else ids.setdefault(key, f"uuid{len(ids)}")

            return re.sub(r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}", replace, s)

        canonical = json.dumps(dict(id=B, jobs=[ROW], max_credits=0), sort_keys=True, separators=(",", ":"))
        fingerprint = hashlib.sha256(os.fsencode(tmp) + b"\0" + canonical.encode()).hexdigest()
        for name, value in seed.items():
            dest = root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if value is None:
                dest.mkdir(mode=0o700)
                continue
            data = (
                value
                if isinstance(value, bytes)
                else json.dumps(value, sort_keys=True, separators=(",", ":"))
                .replace("$ROOT", str(root))
                .replace("$FINGERPRINT", fingerprint)
                .encode()
            )
            if name == (f"{BATCH}/{STATUS}" if f"{BATCH}/{STATUS}" in seed else STATUS):
                generation_digest = hashlib.sha256(data).hexdigest()
            dest.write_bytes(data)
            dest.chmod(0o600)
        results = []
        for cmd, data in commands:
            cwd = tmp if cmd.startswith("batch ") else home
            args = cmd.split()
            if "--yes" in args or cmd == "logout":
                master, slave = pty.openpty()
                try:
                    p = subprocess.run(
                        [exe, *args], stdin=slave, capture_output=True, env=env, cwd=cwd, timeout=10
                    )
                    code, out = p.returncode, p.stdout.decode()
                finally:
                    os.close(master)
                    os.close(slave)
            elif (
                cmd in ("batch run", "batch start")
                and "daemon.lock" not in seed
                and data == MANIFEST
                and not (root / CHECKPOINT).exists()
            ):
                with (root / "queue").open("wb") as gate:
                    fcntl.flock(gate, fcntl.LOCK_EX)
                    proc = subprocess.Popen(
                        [exe, *args],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        env=env,
                        cwd=cwd,
                    )
                    proc.stdin.write(data)
                    proc.stdin.close()
                    proc.stdin = None
                    if cmd == "batch start":
                        proc.wait(timeout=5)
                    until = time.monotonic() + 5
                    while (
                        not (root / CHECKPOINT).exists()
                        or json.loads((root / CHECKPOINT).read_text())[1] != "dispatching"
                    ):
                        if time.monotonic() > until:
                            raise TimeoutError(cmd)
                        time.sleep(0.01)
                    for step in (BATCH_STATUS, ("batch run", MANIFEST), CANCEL):
                        rc, reply = run(exe, step[0].split(), step[1], env, tmp)
                        results.append((step[0], rc, normalize(reply)))
                stdout, stderr = proc.communicate(timeout=10)
                code, out = proc.returncode, stdout.decode()
                with (root / BATCH / "runner").open("rb") as runner:
                    deadline = time.monotonic() + 10
                    while True:
                        try:
                            fcntl.flock(runner, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            break
                        except BlockingIOError:
                            if time.monotonic() >= deadline:
                                raise TimeoutError("batch runner still active")
                            time.sleep(0.01)
            else:
                code, out = run(exe, args, data, env, cwd)
            results.append((cmd, code, normalize(out)))
        copies = {p.name: (stat.S_IMODE(p.stat().st_mode), p.read_bytes()) for p in home.glob("*.png")}
        return results, snapshot(root, normalize), exe.exists(), copies


def sequences(tmp):
    failures = 0
    for name, (seed, commands) in SEQUENCES.items():
        if ONLY not in name and ONLY != "storage":
            continue
        a, b = (sequence(binary, seed, commands, tmp) for binary in (RUST, BLOOD))
        if a != b:
            failures += 1
            print("DIFF", name)
            for x, y in zip(a[0], b[0]):
                if x != y:
                    print(" rust ", x, "\n blood", y)
                    break
            for key in sorted(a[1].keys() | b[1].keys()):
                if a[1].get(key) != b[1].get(key):
                    print(key, a[1].get(key), b[1].get(key))
                    break
            if a[3] != b[3]:
                print("output copies differ")
            if a[2] != b[2]:
                print("executable exists", a[2], b[2])
    return failures


def main():
    failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp).resolve()
        for case, (args, data) in CASES.items():
            if ONLY not in case:
                continue
            results = []
            for binary in (RUST, BLOOD):
                home, cwd = tmp / "home", tmp / "work"
                subprocess.run(["rm", "-rf", home, cwd], check=True)
                home.mkdir()
                cwd.mkdir()
                (cwd / "taken.png").write_bytes(b"x")
                (cwd / "note.txt").write_text("hello")
                subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        "color=red:s=64x64",
                        "-frames:v",
                        "1",
                        str(cwd / "ref.png"),
                    ],
                    check=True,
                ) if "ref" in case else None
                env = {
                    "GFLOW_RS_CHROME": str(home / "no-chrome"),
                    "BLOODFLOW_CHROME": str(home / "no-chrome"),
                    "HOME": str(home), "PATH": os.environ["PATH"], "TMPDIR": str(tmp),
                }
                if case.startswith("surface "):
                    surface_setup(case, home, cwd, binary, tmp / "fixtures")
                code, out = run(binary, args, data, env, cwd)
                files = {}
                if case.startswith("surface "):
                    assert not list(home.glob(".local/share/*/queue")), case
                    files = surface_files(cwd)
                results.append((code, same(out), files))
            if results[0] != results[1]:
                failed += 1
                if results[0][2] != results[1][2]:
                    a, b = results[0][2], results[1][2]
                    print(
                        "different files:",
                        sorted((a.keys() ^ b.keys()) | {f for f in a.keys() & b.keys() if a[f] != b[f]}),
                    )
                print(
                    f"DIFF {case}\n  rust  {results[0][0]} {results[0][1][:700].strip()}\n  blood {results[1][0]} {results[1][1][:700].strip()}"
                )
        failed += sequences(tmp)
    total = sum(ONLY in c for c in CASES) + sum(ONLY == "storage" or ONLY in c for c in SEQUENCES)
    print(f"{total - failed}/{total} identical")
    return failed


sys.exit(bool(main()))
