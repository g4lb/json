#!/usr/bin/env python3
"""Compare two C++ checkouts on Google Benchmark benchmarks, in interleaved rounds.

This script changes nothing in either checkout except its own build folder
(`build-a3s-compare/` by default, outside git if you add it to
`.git/info/exclude`):

- Each side builds once with CMake in Release, with the same flags.
  Or give two ready binaries with --old-bin and --new-bin.
- Each round runs the benchmark binary on both sides. The order swaps every round.
- Round 0 is a warmup and is discarded.
- One observation is Google Benchmark's time per iteration in nanoseconds
  (real_time by default, cpu_time with --metric cpu).
- The test is an exact two-sided Mann-Whitney U (normal form with ties).
  A `*` means p < 0.05 / number of benchmarks.

Google Benchmark measures time only. Use --counters to show user counters,
such as bytes_per_second, from the last round.
"""
import argparse
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

UNIT = {"ns": 1.0, "us": 1e3, "ms": 1e6, "s": 1e9}


def build_side(directory, args):
    build = directory / args.build_dir
    flags = " ".join(filter(None, [args.cxxflags]))
    cfg = ["cmake", "-S", str(directory), "-B", str(build), "-DCMAKE_BUILD_TYPE=Release",
           f"-DCMAKE_CXX_FLAGS={flags}"]
    if shutil.which("ninja"):
        cfg += ["-G", "Ninja"]
    if args.cxx:
        cfg.append(f"-DCMAKE_CXX_COMPILER={args.cxx}")
    cfg += args.cmake_arg or []
    for cmd in (cfg, ["cmake", "--build", str(build), "--target", args.target, "-j", str(os.cpu_count() or 4)]):
        done = subprocess.run(cmd, capture_output=True, text=True)
        if done.returncode != 0:
            tail = "\n".join((done.stdout + done.stderr).splitlines()[-30:])
            sys.exit(f"error: {' '.join(cmd[:2])} failed in {directory}:\n{tail}")
    hits = [p for p in build.rglob(args.target) if p.is_file() and os.access(p, os.X_OK)]
    if len(hits) != 1:
        sys.exit(f"error: found {len(hits)} executables named {args.target} under {build}. Use --old-bin/--new-bin.")
    return hits[0]


def run_own(binary, args):
    """The repo's own benchmark program: one result line per benchmark, read with --pattern."""
    import re
    cmd = [str(binary), *(args.arg or [])]
    done = subprocess.run(cmd, capture_output=True, text=True)
    if done.returncode != 0:
        tail = "\n".join((done.stdout + done.stderr).splitlines()[-30:])
        sys.exit(f"error: {binary} failed (exit {done.returncode}):\n{tail}")
    rx = re.compile(args.pattern)
    out = {}
    for line in done.stdout.splitlines():
        m = rx.search(line)
        if m:
            v = float(m.group("value").replace(",", ""))
            out[m.group("name").strip()] = 1e9 / v if args.higher_is_better else v * UNIT[args.value_unit]
    if args.filter:
        fr = re.compile(args.filter)
        out = {k: v for k, v in out.items() if fr.search(k)}
    return out, {}, {}


def run_side(binary, args):
    if args.pattern:
        return run_own(binary, args)
    cmd = [str(binary), "--benchmark_format=json", f"--benchmark_min_time={args.min_time}"]
    if args.filter:
        cmd.append(f"--benchmark_filter={args.filter}")
    done = subprocess.run(cmd, capture_output=True, text=True)
    if done.returncode != 0:
        tail = "\n".join((done.stdout + done.stderr).splitlines()[-30:])
        sys.exit(f"error: {binary} failed (exit {done.returncode}):\n{tail}")
    data = json.loads(done.stdout)
    out, counters = {}, {}
    key = "cpu_time" if args.metric == "cpu" else "real_time"
    for b in data["benchmarks"]:
        if b.get("run_type", "iteration") != "iteration" or b.get("error_occurred"):
            continue
        out[b["name"]] = b[key] * UNIT[b.get("time_unit", "ns")]
        counters[b["name"]] = {k: v for k, v in b.items() if k in ("bytes_per_second", "items_per_second")
                               or (isinstance(v, (int, float)) and k not in (
                                   "iterations", "real_time", "cpu_time", "repetitions", "repetition_index",
                                   "threads", "family_index", "per_family_instance_index"))}
    return out, counters, data.get("context", {})


def ranks(values):
    order = sorted(range(len(values)), key=lambda i: values[i])
    r = [0.0] * len(values)
    ties = []
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2 + 1
        if j > i:
            ties.append(j - i + 1)
        i = j + 1
    return r, ties


def u_counts(n1, n2):
    memo = {}

    def f(a, b):
        if a == 0 or b == 0:
            return [1]
        if (a, b) in memo:
            return memo[(a, b)]
        left, right = f(a - 1, b), f(a, b - 1)
        res = [0] * (a * b + 1)
        for u, c in enumerate(left):
            res[u + b] += c
        for u, c in enumerate(right):
            res[u] += c
        memo[(a, b)] = res
        return res

    return f(n1, n2)


def mann_whitney_p(a, b):
    n1, n2 = len(a), len(b)
    r, ties = ranks(a + b)
    u1 = sum(r[:n1]) - n1 * (n1 + 1) / 2
    u = min(u1, n1 * n2 - u1)
    if not ties and n1 <= 30 and n2 <= 30:
        counts = u_counts(n1, n2)
        return min(1.0, 2 * sum(counts[: int(math.floor(u)) + 1]) / sum(counts))
    n = n1 + n2
    tie = sum(t ** 3 - t for t in ties) / (n * (n - 1))
    sigma = math.sqrt(n1 * n2 / 12 * ((n + 1) - tie))
    if sigma == 0:
        return 1.0
    z = (abs(u1 - n1 * n2 / 2) - 0.5) / sigma
    return min(1.0, math.erfc(z / math.sqrt(2)))


def median(xs):
    s = sorted(xs)
    m = len(s) // 2
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2


def spread(xs):
    s = sorted(xs)
    at = lambda q: s[int(q * (len(s) - 1))]  # noqa: E731
    return (at(0.75) - at(0.25)) / at(0.5) * 100


def fmt_ns(ns):
    for unit, scale in (("s", 1e9), ("ms", 1e6), ("µs", 1e3)):
        if ns >= scale:
            return f"{ns / scale:.3g} {unit}"
    return f"{ns:.3g} ns"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--old", help="checkout with the old code")
    ap.add_argument("--new", help="checkout with the new code")
    ap.add_argument("--target", help="CMake target of the benchmark executable")
    ap.add_argument("--old-bin", help="ready benchmark binary for the old side (skips the build)")
    ap.add_argument("--new-bin", help="ready benchmark binary for the new side (skips the build)")
    ap.add_argument("--build-dir", default="build-a3s-compare", help="build folder inside each checkout")
    ap.add_argument("--cxx", help="C++ compiler for both sides, for example g++-15")
    ap.add_argument("--cxxflags", default="", help="extra CMAKE_CXX_FLAGS for both sides, for example -falign-functions=64")
    ap.add_argument("--cmake-arg", action="append", help="extra cmake configure argument (repeat)")
    ap.add_argument("--filter", help="--benchmark_filter regex (default: all)")
    ap.add_argument("--count", type=int, default=20, help="measured rounds per side (round 0 is extra)")
    ap.add_argument("--min-time", default="0.2s", help="--benchmark_min_time (old releases want a bare number)")
    ap.add_argument("--metric", choices=("real", "cpu"), default="real")
    ap.add_argument("--counters", action="store_true", help="also print user counters of the last round")
    ap.add_argument("--json", help="write raw observations to this file")
    ap.add_argument("--pattern", help="the repo's own benchmark program: a regex with (?P<name>) and "
                    "(?P<value>) for one result line (Google Benchmark flags are then not used)")
    ap.add_argument("--arg", action="append", help="argument for the own program, such as a name filter (repeat)")
    ap.add_argument("--value-unit", default="ns", help="ns, us, ms or s for times (own program)")
    ap.add_argument("--higher-is-better", action="store_true",
                    help="the own program prints a throughput; the table then shows 1e9/value as the cost")
    args = ap.parse_args()

    if args.old_bin and args.new_bin:
        old_bin, new_bin = Path(args.old_bin).resolve(), Path(args.new_bin).resolve()
    else:
        if not (args.old and args.new and args.target):
            sys.exit("error: give --old, --new and --target, or --old-bin and --new-bin.")
        if shutil.which("cmake") is None:
            sys.exit("error: cmake is not on PATH. Run `brew install cmake ninja`.")
        old, new = Path(args.old).resolve(), Path(args.new).resolve()
        old_bin, new_bin = build_side(old, args), build_side(new, args)
    if old_bin == new_bin:
        print("note: old and new are the same binary. This run measures noise only.\n")

    obs = {"old": {}, "new": {}}
    last = {}
    context = {}
    for rnd in range(args.count + 1):
        sides = [("old", old_bin), ("new", new_bin)]
        if rnd % 2:
            sides.reverse()
        for label, binary in sides:
            got, counters, context = run_side(binary, args)
            if not got:
                sys.exit(f"error: no results from {binary}. The filter can match nothing. "
                         "Check names with --benchmark_list_tests.")
            last[label] = counters
            if rnd == 0:
                continue
            for name, ns in got.items():
                obs[label].setdefault(name, []).append(ns)
        print(f"round {rnd}/{args.count} done{' (warmup, discarded)' if rnd == 0 else ''}",
              file=sys.stderr, flush=True)

    only = set(obs["old"]) ^ set(obs["new"])
    if only:
        sys.exit(f"error: these benchmarks are not on both sides: {', '.join(sorted(only))}")
    names = sorted(obs["new"])
    alpha = 0.05 / len(names)

    cpu = f"{context.get('num_cpus', '?')} CPUs, library build {context.get('library_build_type', '?')}"
    print(f"{args.count} interleaved rounds, {args.metric}_time per iteration ({cpu}). "
          f"* means p < 0.05/{len(names)} = {alpha:.4g}.\n")
    if context.get("library_build_type") == "debug":
        print("WARNING: the Google Benchmark library is a debug build. Its own overhead can hide small changes.\n")
    print("| Benchmark | Old | New | Change | p | Old spread | New spread |")
    print("|---|---:|---:|---:|---:|---:|---:|")
    for n in names:
        a, b = obs["old"][n], obs["new"][n]
        mo, mn = median(a), median(b)
        p = mann_whitney_p(a, b)
        mark = " *" if p < alpha else ""
        print(f"| {n} | {fmt_ns(mo)} | {fmt_ns(mn)} | {(mn / mo - 1) * 100:+.2f}%{mark} | {p:.2g} | "
              f"±{spread(a):.1f}% | ±{spread(b):.1f}% |")

    if args.counters:
        print("\nCounters of the last round (old -> new):")
        for n in names:
            co, cn = last.get("old", {}).get(n, {}), last.get("new", {}).get(n, {})
            for k in sorted(set(co) | set(cn)):
                print(f"- {n} {k}: {co.get(k)} -> {cn.get(k)}")

    if args.json:
        Path(args.json).write_text(json.dumps(obs, indent=2))


if __name__ == "__main__":
    main()
