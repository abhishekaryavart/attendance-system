"""Extract audit template + stylesheet from BOTH built EXEs for comparison.

Diagnostic only. Run:  python _extract_both_exes.py
"""
import os
import sys

from PyInstaller.archive.readers import CArchiveReader

TARGETS = {
    os.path.join("dist", "AttendanceSystem.exe"): "_extracted_exe",
    os.path.join("dist_debug", "AttendanceSystemDebug.exe"): "_extracted_debug",
}


def _to_bytes(data):
    if isinstance(data, tuple):
        data = data[0]
    if isinstance(data, str):
        data = data.encode("utf-8")
    return data


def main() -> int:
    for exe, outdir in TARGETS.items():
        if not os.path.exists(exe):
            print(f"MISSING: {exe}")
            continue
        r = CArchiveReader(exe)
        names = list(r.toc.keys())
        wanted = [n for n in names
                  if n.replace("/", "\\").endswith(("audit.html", "style.css"))]
        print(f"\n== {exe} ({len(names)} entries) ==")
        print("   matched:", wanted)
        os.makedirs(outdir, exist_ok=True)
        for key in wanted:
            blob = _to_bytes(r.extract(key))
            dest = os.path.join(outdir,
                                os.path.basename(key.replace("/", "\\")))
            with open(dest, "wb") as fh:
                fh.write(blob)
            print(f"   -> {dest} ({len(blob)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
