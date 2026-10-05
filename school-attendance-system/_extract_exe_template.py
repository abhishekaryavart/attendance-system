"""Extract templates/audit.html (and style.css) from the frozen EXE.

Diagnostic only — prints archive contents + writes extracted files to
_extracted_exe/ for diffing against source. Run:
    python _extract_exe_template.py
"""
import os
import sys

EXE = os.path.join("dist", "AttendanceSystem.exe")
OUT = "_extracted_exe"


def main():
    if not os.path.exists(EXE):
        print(f"EXE not found: {EXE}")
        return 1

    from PyInstaller.archive.readers import CArchiveReader

    r = CArchiveReader(EXE)
    print("reader type :", type(r).__name__)
    print("reader attrs:", [a for a in dir(r) if not a.startswith("_")])

    toc = getattr(r, "toc", None)
    print("toc type    :", type(toc).__name__)
    if isinstance(toc, dict):
        names = list(toc.keys())
    elif isinstance(toc, (list, tuple)):
        names = [e[0] if isinstance(e, (list, tuple)) else str(e) for e in toc]
    else:
        names = [str(toc)]
    print("entries     :", len(names))
    interesting = [n for n in names
                   if "audit" in n or "style.css" in n or "templates" in n]
    print("interesting :", interesting[:40])

    # ── Extract the audit template + stylesheet for diffing ───────────────────
    os.makedirs(OUT, exist_ok=True)
    for key in (r"templates\audit.html", r"static\css\style.css"):
        if key not in toc:
            print(f"MISSING in archive: {key}")
            continue
        data = r.extract(key)
        if isinstance(data, tuple):
            data = data[0]  # some versions return (data, ...)
        if isinstance(data, str):
            data = data.encode("utf-8")
        dest = os.path.join(OUT, os.path.basename(key))
        with open(dest, "wb") as fh:
            fh.write(data)
        print(f"extracted {key!r} -> {dest} ({len(data)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
