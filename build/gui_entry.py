"""PyInstaller entry point for EPUBLibrarian.exe (windowed, no terminal)."""

import multiprocessing
import sys

from epub_librarian.gui.app import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
