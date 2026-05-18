"""Application entry point."""

import sys
from pathlib import Path

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication


def main() -> None:
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("penultimate")
    app.setOrganizationName("penultimate")

    icon_path = Path(__file__).parent / "assets" / "app_icon.svg"
    app.setWindowIcon(QIcon(str(icon_path)))

    window = MainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
