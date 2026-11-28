"""Entry point.

* ``python main.py``            -> graphical interface
* ``python main.py <command>``  -> command line (same engine), e.g. ``python main.py scan D:\\Livres``
"""

import sys


def run() -> int:
    if len(sys.argv) > 1:
        from epub_librarian.cli import main as cli_main

        return cli_main()
    from epub_librarian.gui.app import main as gui_main

    return gui_main()


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    raise SystemExit(run())
