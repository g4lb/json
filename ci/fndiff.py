#!/usr/bin/env python3
"""List functions whose machine code differs between two binaries, ignoring addresses."""
import re, subprocess, sys
def funcs(path):
    out = subprocess.run(["objdump", "-d", "--no-show-raw-insn", path], capture_output=True, text=True).stdout
    fs, name, body = {}, None, []
    for line in out.splitlines():
        m = re.match(r'^[0-9a-f]+ <(.+)>:$', line)
        if m:
            if name: fs[name] = "\n".join(body)
            name, body = m.group(1), []
            continue
        if not name or not line.strip(): continue
        line = re.sub(r'^\s*[0-9a-f]+:\s*', '', line)
        line = re.sub(r'\b[0-9a-f]{3,}\s+(<[^>]+>)', r'\1', line)
        line = re.sub(r'#\s*[0-9a-f]+\s*', '# ', line)
        line = re.sub(r'-?0x[0-9a-f]+\(%rip\)', 'X(%rip)', line)
        body.append(line)
    if name: fs[name] = "\n".join(body)
    return fs
a, b = funcs(sys.argv[1]), funcs(sys.argv[2])
common = sorted(set(a) & set(b))
diff = [n for n in common if a[n] != b[n]]
print(f"functions: {len(a)} old, {len(b)} new, {len(common)} in both, {len(diff)} differ")
print(f"only old: {len(set(a)-set(b))}, only new: {len(set(b)-set(a))}")
dm = subprocess.run(["c++filt"], input="\n".join(diff), capture_output=True, text=True).stdout.splitlines()
for n in dm: print("DIFF", n[:300])
for n in subprocess.run(["c++filt"], input="\n".join(sorted(set(b)-set(a))), capture_output=True, text=True).stdout.splitlines(): print("NEW", n[:300])
for n in subprocess.run(["c++filt"], input="\n".join(sorted(set(a)-set(b))), capture_output=True, text=True).stdout.splitlines(): print("GONE", n[:300])
