"""MainWindow's feature blocks, one mixin per file.

Each mixin is a plain class of MainWindow methods for one feature: no state and
no __init__ of its own. MainWindow.__init__ still creates every attribute they
use and wires every signal, and Qt's event overrides stay on MainWindow, so the
window reads top to bottom as before; only the feature code moved.

A test that swaps a module-level name (a glass dialog, a file dialog, a save
function) must swap it in the module whose code calls it, which is now the
mixin's, not main_window's.
"""
