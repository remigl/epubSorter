"""PyInstaller entry point for epub-librarian.exe (command line)."""

import multiprocessing
import sys

from epub_librarian.cli import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
