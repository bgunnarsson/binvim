#!/usr/bin/env python3
"""Measures binvim against the performance budget in docs/benchmarks.md.

Starts the editor on a pseudo-terminal, as a user's terminal would, and times:

- startup: launch until a word from the file's first screen has been drawn;
- memory: the resident set of the editor and its child processes once startup
  has settled;
- keystrokes: `j` / `k` written to the terminal until the frame they cause has
  been drawn (the output has gone quiet), median and 95th percentile.

    python3 -I scripts/bench.py target/release/binvim
    python3 -I scripts/bench.py target/release/binvim --compare nvim

binvim runs on its defaults with a scratch cache, so neither your config nor
your sessions, recovery files or update check are involved, and with only the
system directories on PATH, so no language server starts: one indexing in the
background repaints the status line and leaves nothing quiet to time. A
`--compare`
editor runs on its own configuration, which is the point of the comparison; it
is started with `-n -i NONE` when it is Neovim, so it writes no swap or shada
file. Exits 1 when binvim misses a budget.

Run it on an idle machine, on a release build.
"""

import argparse
import fcntl
import os
import pty
import re
import select
import shutil
import signal
import statistics
import struct
import subprocess
import sys
import tempfile
import termios
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(ROOT, "src", "render.rs")
# On the first screen of FIXTURE, and one token, so syntax colouring can't
# split it.
MARKER = b"TAB_WIDTH"
ROWS, COLS = 40, 120

BUDGET_STARTUP_MS = 100
BUDGET_KEY_P95_MS = 16
BUDGET_RSS_MB = 64

ESCAPES = re.compile(rb"\x1b(\[[0-9;?<>=:]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)|[@-_])")


def spawn(argv, env, cwd):
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(cwd)
        os.execvpe(argv[0], argv, env)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
    return pid, fd


def read_some(fd, timeout):
    ready, _, _ = select.select([fd], [], [], timeout)
    if not ready:
        return None
    try:
        return os.read(fd, 65536)
    except OSError:
        return b""


def answer_queries(fd, chunk):
    # A terminal answers DA1 and cursor-position queries. An editor that
    # waits on one would otherwise stall until its own timeout.
    if b"\x1b[c" in chunk or b"\x1b[0c" in chunk:
        os.write(fd, b"\x1b[?62;22c")
    if b"\x1b[6n" in chunk:
        os.write(fd, b"\x1b[1;1R")


def drain_until_quiet(fd, quiet):
    """Reads until nothing arrives for `quiet` seconds. Returns the time the
    last byte arrived, or None when nothing did."""
    last = None
    while True:
        chunk = read_some(fd, quiet)
        if not chunk:
            return last
        answer_queries(fd, chunk)
        last = time.perf_counter()


def rss_mb(pid):
    """Resident set of the editor and every process under it: Neovim's TUI
    runs the editor itself in a child `nvim --embed`."""
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,rss="], capture_output=True, text=True)
    procs = [tuple(int(f) for f in line.split()) for line in out.stdout.splitlines() if line.strip()]
    tree = {pid}
    grew = True
    while grew:
        grew = False
        for child, parent, _ in procs:
            if parent in tree and child not in tree:
                tree.add(child)
                grew = True
    return sum(rss for p, _, rss in procs if p in tree) / 1024


def measure(argv, env, cwd, keys):
    start = time.perf_counter()
    pid, fd = spawn(argv, env, cwd)
    seen = b""
    startup = None
    deadline = start + 20
    while startup is None and time.perf_counter() < deadline:
        chunk = read_some(fd, 0.5)
        if chunk is None:
            continue
        if chunk == b"":
            break
        answer_queries(fd, chunk)
        seen += chunk
        if MARKER in ESCAPES.sub(b"", seen):
            startup = time.perf_counter() - start
    if startup is None:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        sys.exit(f"bench: {argv[0]} never drew {MARKER.decode()}")

    # Let deferred startup work (plugins, language servers) finish before the
    # memory reading and the keystrokes.
    time.sleep(3)
    drain_until_quiet(fd, 0.2)
    memory = rss_mb(pid)

    latencies = []
    for i in range(keys):
        sent = time.perf_counter()
        os.write(fd, b"j" if i % 2 == 0 else b"k")
        last = drain_until_quiet(fd, 0.03)
        if last is not None:
            latencies.append((last - sent) * 1000)

    os.write(fd, b"\x1b")
    time.sleep(0.05)
    os.write(fd, b":qa!\r")
    try:
        drain_until_quiet(fd, 0.5)
    finally:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        os.waitpid(pid, 0)
        os.close(fd)
    return startup * 1000, memory, latencies


def summary(name, runs):
    startups = sorted(r[0] for r in runs)
    memory = statistics.median(r[1] for r in runs)
    keys = sorted(k for r in runs for k in r[2])
    p95 = keys[min(len(keys) - 1, int(len(keys) * 0.95))] if keys else float("nan")
    key_median = statistics.median(keys) if keys else float("nan")
    print(
        f"{name:<10} startup {statistics.median(startups):7.1f} ms (best {startups[0]:.1f})"
        f"  rss {memory:6.1f} MB  keystroke median {key_median:5.1f} ms  p95 {p95:5.1f} ms"
    )
    return statistics.median(startups), memory, p95


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("binvim")
    ap.add_argument("--compare", help="another editor to run the same way, e.g. nvim")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--keys", type=int, default=60)
    args = ap.parse_args()

    scratch = tempfile.mkdtemp(prefix="binvim-bench-")
    try:
        work = os.path.join(scratch, "work")
        os.makedirs(work)
        shutil.copy(FIXTURE, os.path.join(work, "render.rs"))
        config = os.path.join(scratch, "config", "binvim")
        os.makedirs(config)
        with open(os.path.join(config, "config.toml"), "w") as f:
            f.write("[update]\ncheck = false\n\n[install]\nprompt_on_open = false\n")
        base = dict(os.environ, TERM="xterm-256color", COLORTERM="truecolor")
        binvim_env = dict(
            base,
            XDG_CONFIG_HOME=os.path.join(scratch, "config"),
            XDG_CACHE_HOME=os.path.join(scratch, "cache"),
            PATH="/usr/bin:/bin:/usr/sbin:/sbin",
        )

        binvim = os.path.abspath(args.binvim)
        runs = [measure([binvim, "render.rs"], binvim_env, work, args.keys) for _ in range(args.runs)]
        startup, memory, p95 = summary("binvim", runs)

        if args.compare:
            argv = [args.compare]
            if os.path.basename(args.compare) == "nvim":
                argv += ["-n", "-i", "NONE"]
            argv.append("render.rs")
            other = [measure(argv, base, work, args.keys) for _ in range(args.runs)]
            summary(os.path.basename(args.compare), other)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    missed = []
    if startup > BUDGET_STARTUP_MS:
        missed.append(f"startup {startup:.1f} ms > {BUDGET_STARTUP_MS} ms")
    if p95 > BUDGET_KEY_P95_MS:
        missed.append(f"keystroke p95 {p95:.1f} ms > {BUDGET_KEY_P95_MS} ms")
    if memory > BUDGET_RSS_MB:
        missed.append(f"rss {memory:.1f} MB > {BUDGET_RSS_MB} MB")
    if missed:
        print("over budget: " + "; ".join(missed))
        sys.exit(1)
    print("within budget")


if __name__ == "__main__":
    main()
