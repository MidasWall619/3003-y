"""Turn compiler errors in a build log into GitHub annotations (::error ...).

Usage: python packaging/annotate_errors.py build.log
"""
import os
import re
import sys

PATTERNS = [
    re.compile(r"^(?P<file>[^\s:][^:]*?):(?P<line>\d+):(?:\d+:)? (?:fatal )?error: (?P<msg>.*)$"),        # clang/gcc
    re.compile(r"^\s*(?P<file>[A-Za-z]:[^(]+|[^(]+)\((?P<line>\d+)(?:,\d+)?\): (?:fatal )?error (?P<msg>C\d+: .*)$"),  # MSVC
    re.compile(r"^(?P<file>CMake Error) at (?P<loc>.*)$"),
]
root = os.getcwd().replace("\\", "/")
seen, n = set(), 0
for raw in open(sys.argv[1], errors="replace"):
    line = raw.rstrip()
    for pat in PATTERNS:
        m = pat.match(line)
        if not m:
            continue
        d = m.groupdict()
        f = (d.get("file") or "").replace("\\", "/").strip()
        if f.startswith(root):
            f = f[len(root):].lstrip("/")
        msg = (d.get("msg") or d.get("loc") or line).replace("%", "%25").replace("\n", " ")[:900]
        key = (f, d.get("line"), msg)
        if key in seen:
            break
        seen.add(key)
        if d.get("line"):
            print(f"::error file={f},line={d['line']}::{f}:{d['line']}: {msg}")
        else:
            print(f"::error::{line[:900]}")
        n += 1
        break
    if n >= 25:
        break
if n == 0:
    tail = open(sys.argv[1], errors="replace").read()[-3000:].replace("\n", " | ").replace("%", "%25")
    print(f"::error::build failed; log tail: {tail}")
