# release/

Produced by `python build/build.py` (not versioned):

- `dist/EPUBLibrarian/EPUBLibrarian.exe` — the application (no terminal needed)
- `dist/EPUBLibrarian/epub-librarian.exe` — the command line
- `EPUBLibrarian-<version>-windows-portable.zip` — portable version (unzip and run)
- `EPUBLibrarian-Setup-<version>.exe` — Windows installer (Inno Setup)

The GitHub Actions workflow builds and publishes these files for every `v*` tag.
