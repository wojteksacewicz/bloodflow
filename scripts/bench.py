"""Times gflow-cli (Python), gflow-rs (Rust) and bloodflow (Blood) on work each of them really does.

Usage: bench.py GFLOW_CLI GFLOW_RS BLOODFLOW CHROME [ROUNDS]

Every number is a whole process: started, answered, exited. Runs alternate between programs, so a
busy moment on the machine hits all of them. gflow-cli is left out where it has no equivalent command.
"""
import json, os, pathlib, statistics, struct, subprocess, sys, tempfile, time, zlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fakeflow import FakeFlow

NAMES = ("gflow-cli", "gflow-rs", "bloodflow")
BIN = dict(zip(NAMES, map(os.path.abspath, sys.argv[1:4])))
CHROME = sys.argv[4]
ROUNDS = int(sys.argv[5]) if len(sys.argv) > 5 else 25
P = "11111111-1111-4111-8111-111111111111"
OWN = NAMES[1:]

def photo(path):
    w, h = 4096, 2304
    noise = os.urandom(w * 3)
    rows = b"".join(b"\1" + noise[i % 97:] + noise[:i % 97] for i in range(h))
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows, 1)) + chunk(b"IEND", b""))

def once(args, data, env, cwd, check):
    with tempfile.TemporaryFile() as inp, tempfile.TemporaryFile() as out:
        inp.write(data); inp.seek(0)
        start = time.perf_counter()
        child = subprocess.Popen(args, stdin=inp, stdout=out, stderr=subprocess.DEVNULL, env=env, cwd=cwd)
        _, status, usage = os.wait4(child.pid, 0)
        took = time.perf_counter() - start
        child.returncode = os.waitstatus_to_exitcode(status)
        out.seek(0); text = out.read().decode()
    if child.returncode or not check(text): raise SystemExit(f"{args}: exit {child.returncode}\n{text[:600]}")
    return took * 1000, (usage.ru_utime + usage.ru_stime) * 1000, usage.ru_maxrss / (1 << 20 if sys.platform == "darwin" else 1024)

def main():
    mcp = b"".join(json.dumps(m).encode() + b"\n" for m in (
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "bench", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"}, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}))
    j = lambda **kw: json.dumps(kw).encode()
    tools = lambda text: '"tools"' in text
    ok = lambda text: bool(json.loads(text))
    work = {
        "Print version": ({"gflow-cli": ["--version"], **{n: ["--version"] for n in OWN}}, b"", bool),
        "Print capabilities": ({"gflow-cli": ["capabilities", "--json"], **{n: ["capabilities"] for n in OWN}}, b"", ok),
        "Start MCP, list tools": ({"gflow-cli": ["mcp", "run"], **{n: ["mcp"] for n in OWN}}, mcp, tools),
        "Plan an image": ({n: ["plan", "image"] for n in OWN}, j(project=P, prompt="coast"), ok),
        "Plan with a 4K reference": ({n: ["plan", "image"] for n in OWN}, j(project=P, prompt="coast", refs=["photo.png"]), ok),
        "Generate an image": ({n: ["image"] for n in OWN}, j(project=P, prompt="coast", out_dir="shots"), lambda t: json.loads(t)["state"] == "complete"),
    }
    with tempfile.TemporaryDirectory(prefix="bench") as tmp:
        root = pathlib.Path(tmp).resolve(); photo(root / "photo.png")
        with FakeFlow(CHROME, root / "flow") as flow:
            report = {}
            homes = {n: root / n for n in NAMES}
            for n, home in homes.items():
                home.mkdir(); (home / "photo.png").symlink_to(root / "photo.png")
            env = {n: {"HOME": str(homes[n]), "PATH": f"{flow.bin}:/opt/homebrew/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "TMPDIR": os.environ.get("TMPDIR", "/tmp"), "GFLOW_RS_CHROME": str(flow.chrome), "BLOODFLOW_CHROME": str(flow.chrome),
                       "GFLOW_CLI_UPDATE_CHECK": "off", "GFLOW_CLI_TELEMETRY": "off"} for n in NAMES}
            for label, (commands, data, check) in work.items():
                rounds = 8 if label == "Generate an image" else ROUNDS
                samples = {n: [] for n in commands}
                for i in range(rounds + 1):
                    flow.tiles.clear()
                    for n in (list(commands) if i % 2 else list(commands)[::-1]):
                        got = once([BIN[n], *commands[n]], data, env[n], homes[n], check)
                        if i: samples[n].append(got)
                report[label] = {n: dict(zip(("ms", "cpu_ms", "mib"), (round(statistics.median(c), 2) for c in zip(*rows)))) for n, rows in samples.items()}
                print(label.ljust(26), "  ".join(f"{n} {v['ms']:.1f} ms, {v['mib']:.0f} MiB" for n, v in report[label].items()), flush=True)
    pathlib.Path("build/bench.json").write_text(json.dumps(report, indent=1))

main()
