"""Application entry point for cad-dxf-agent."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path


def main():
    """Launch the desktop application."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    from cad_dxf_agent.otel import init_otel

    init_otel()

    from PySide6.QtWidgets import QApplication

    from cad_dxf_agent.ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("cad-dxf-agent")

    parser = argparse.ArgumentParser(
        prog="cad-dxf-agent", description="Open the desktop CAD editor."
    )
    parser.add_argument("drawing", nargs="?", type=Path, help="DXF, DWG, or PDF to open")
    args = parser.parse_args(app.arguments()[1:])

    window = MainWindow()
    window.show()
    if args.drawing is not None:
        window.open_drawing(args.drawing)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
