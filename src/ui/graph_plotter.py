"""The graph plotter now lives in :mod:`src.ui.plotter`; this name stays for
the callers that import it from here."""

from .plotter.window import GraphPlotterWindow

__all__ = ["GraphPlotterWindow"]
