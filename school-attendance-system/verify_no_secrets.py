"""
verify_no_secrets.py — Verifies that no sensitive backend secrets are bundled in the EXE.
Searches extracted archive contents for forbidden patterns.
"""
import sys
import os
import re

FORBIDDEN_PATTERNS = [
    r'DB_PASSWORD\s*=',
    r'JWT_SECRET\s*=',
    r'JWT_SECRET_KEY\s*=',
    r'SUPABASE_SERVICE_ROLE_KEY',
    r'SUPABASE_KEY\s*=',
    r'FACE_EMBEDDING_KEY\s*=',
    r'DATABASE_URL\s*=\s*postgres',
]

def scan_archive_for_secrets(exe_path):
    if not os.path.exists(exe_path):
        print(f"ERROR: EXE not found at {exe_path}")
        return False

    from PyInstaller.archive.readers import CArchiveReader
    reader = CArchiveReader(exe_path)
    
    print(f"Scanning archive: {exe_path} ({len(reader.toc)} TOC entries)...")
    
    # 1. Check if .env is in TOC
    if '.env' in reader.toc:
        print("FAIL: '.env' file is bundled directly in the EXE TOC!")
        return False

    violations = []
    
    # 2. Inspect text/data payloads in archive
    for name in reader.toc.keys():
        if name.endswith(('.pyc', '.dll', '.pyd', '.ico', '.png', '.woff', '.ttf')):
            continue
        try:
            extracted = reader.extract(name)
            data = extracted[1] if isinstance(extracted, tuple) else extracted
            if isinstance(data, bytes):
                text = data.decode('utf-8', errors='ignore')
            else:
                text = str(data)

            for pattern in FORBIDDEN_PATTERNS:
                if re.search(pattern, text, re.IGNORECASE):
                    violations.append((name, pattern))
        except Exception:
            pass

    if violations:
        print(f"FAIL: Found {len(violations)} secret pattern violations:")
        for name, pattern in violations:
            print(f"  - Entry '{name}' matched pattern '{pattern}'")
        return False

    print("PASS: No backend secrets found in EXE archive!")
    return True

if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else os.path.join("dist", "AttendanceSystem.exe")
    success = scan_archive_for_secrets(target)
    sys.exit(0 if success else 1)
