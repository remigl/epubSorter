"""Build the Windows application (also works on Linux/macOS for local testing).

pip install -e ".[build]"
python build/build.py            # -> release/dist/EPUBLibrarian/ + portable zip (+ installer if Inno Setup is found)
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from epub_librarian import __version__  # noqa: E402

RELEASE = ROOT / "release"
DIST = RELEASE / "dist"
WORK = ROOT / "build" / "_work"


def run(cmd: list[str], **kw) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)


def find_iscc() -> str | None:
    for candidate in (
        shutil.which("iscc"),
        shutil.which("ISCC"),
        r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        r"C:\Program Files\Inno Setup 6\ISCC.exe",
    ):
        if candidate and Path(candidate).exists():
            return candidate
    return None


def main() -> int:
    shutil.rmtree(DIST, ignore_errors=True)
    run([sys.executable, "-m", "PyInstaller", str(ROOT / "build" / "epub_librarian.spec"), "--noconfirm", "--clean",
         "--workpath", str(WORK), "--distpath", str(DIST)])  # fmt: skip
    app_dir = DIST / "EPUBLibrarian"
    exe = ".exe" if os.name == "nt" else ""
    cli = app_dir / f"epub-librarian{exe}"
    run([str(cli), "--version"])

    suffix = "windows" if os.name == "nt" else sys.platform
    archive = shutil.make_archive(
        str(RELEASE / f"EPUBLibrarian-{__version__}-{suffix}-portable"), "zip", DIST, "EPUBLibrarian"
    )
    print(f"Portable archive: {archive}")

    if os.name == "nt":
        iscc = find_iscc()
        if iscc:
            run([iscc, f"/DMyAppVersion={__version__}", str(ROOT / "installer" / "EPUBLibrarian.iss")])
        else:
            print("Inno Setup not found: installer skipped (https://jrsoftware.org/isinfo.php)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
