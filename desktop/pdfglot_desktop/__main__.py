"""Start the app: ``pdfglot-desktop [file.pdf]``."""

import multiprocessing
import sys
from pathlib import Path

from . import screen


def main() -> None:
    multiprocessing.freeze_support()
    screen.be_scale_aware()  # before the first window
    if sys.argv[1:2] == ["--check"]:
        from .check import check

        source, target, url = sys.argv[2:]
        sys.exit(check(Path(source), Path(target), url))
    from .app import App

    App(Path(sys.argv[1]) if len(sys.argv) > 1 else None).run()


if __name__ == "__main__":
    main()
