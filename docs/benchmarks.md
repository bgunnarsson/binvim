# Benchmarks

binvim's claim is *fast, light, and it just works*. This page holds the numbers behind the first
two words, the budget they are held to, and how to measure them yourself.

## The budget

| Measure | Budget | What it means |
| --- | --- | --- |
| Startup | ≤ 100 ms | From launch until the file's first screen has been drawn |
| Keystroke | ≤ 16 ms at the 95th percentile | From a key reaching the terminal until the frame it causes has been drawn: inside one 60 Hz frame |
| Memory | ≤ 64 MB | Resident set of binvim and any process under it, once startup has settled |

`scripts/bench.py` measures all three and exits 1 when binvim misses one. Run it on a release
build before a release:

```sh
cargo build --release
python3 -I scripts/bench.py target/release/binvim
```

## How it measures

The script starts the editor on a pseudo-terminal, 120 × 40, the way a terminal emulator would,
and reads everything the editor draws. The file is a copy of `src/render.rs`, about 8,800 lines
of Rust, so tree-sitter parses and highlights a real file on the way to the first frame.

- **Startup** stops the clock when a word from the file's first screen has been drawn: the time
  until you can read your file, not until the process exists.
- **Keystroke** writes `j` and `k` alternately, 60 times a run, and stops each clock when the
  output has been quiet for 30 ms, at the last byte of the frame. Rendering coalesces an input
  burst into one frame (`App::run`), so a key's cost is one frame, however fast keys arrive.
- **Memory** is read three seconds after startup, summed over the editor's process tree.

binvim runs on its defaults, with a scratch cache directory and the update check off, so your
config, sessions and recovery files are not involved. Only the system directories are on its
`PATH`, so no language server starts: one indexing in the background repaints the status line
while it reports progress, and the editor's own cost can't be told apart from that.

Five runs; the table gives the median.

## Results

binvim 0.8.5 (`main` at the commit that added this page), release build, on an Apple M5 Max with
48 GB of memory, macOS 27.0.1:

| Measure | binvim | Budget |
| --- | --- | --- |
| Startup | 48.6 ms (best 47.9) | 100 ms |
| Keystroke, median | 1.6 ms | — |
| Keystroke, 95th percentile | 2.6 ms | 16 ms |
| Memory | 28.3 MB | 64 MB |

## Against Neovim

`--compare` runs another editor the same way, on its own configuration, which is what a
comparison should measure:

```sh
python3 -I scripts/bench.py target/release/binvim --compare nvim
```

Neovim is started with `-n -i NONE`, so it writes no swap or shada file. Its language servers,
unlike binvim's, are whatever its configuration starts. No figures for a Neovim distribution are
published here yet: they belong to a stock LazyVim install, recorded with its version, and none
has been measured.

## Not measured yet

- **Linux and Windows.** The script needs a POSIX pseudo-terminal, so it runs on Linux as it is.
  Windows has no `pty` module and needs a ConPTY harness.
- **Large files.** Past 5 MB or 50,000 lines binvim switches tree-sitter and LSP off
  (`Buffer::is_large`), so a large file opens faster per line than this one. It has no figure of
  its own.
- **Bytes per frame.** A full frame of this file at 120 × 40 is about 66 KB, because every cell
  carries its own colour sequence. That costs nothing on a local terminal and shows over a slow
  SSH link.
