"""Shared by all tests: no window, no real settings, no real hardware."""

import os
import sys

if os.path.isdir(os.path.join(sys.prefix, "conda-meta")):
    # CuPy, which dask imports, stumbles without it if conda is not activated.
    os.environ.setdefault("CONDA_PREFIX", sys.prefix)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest


class MemorySettings:
    """Stands in for QSettings, so a test never touches the user's own."""

    values = {}

    def __init__(self, *_):
        pass

    def value(self, key):
        return self.values.get(key)

    def setValue(self, key, value):  # noqa: N802 - Qt API
        self.values[key] = value


@pytest.fixture(scope="session")
def app():
    from qtpy.QtWidgets import QApplication
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def messages(monkeypatch):
    """What the plugin tells the user, instead of napari's pop-ups."""
    shown = []
    import napari_lsft._control_widget
    import napari_lsft._widget  # noqa: F401 - imported so it is patched too
    for name, module in list(sys.modules.items()):
        if name.startswith("napari_lsft") and hasattr(module, "show_info"):
            monkeypatch.setattr(module, "show_info", shown.append)
        if name.startswith("napari_lsft") and hasattr(module, "QSettings"):
            monkeypatch.setattr(module, "QSettings", MemorySettings)
    monkeypatch.setattr(MemorySettings, "values", {})
    return shown


@pytest.fixture
def until(app, messages):
    """``until(condition)`` runs the event loop until it holds."""
    import time

    def wait(condition, timeout=20.0):
        end = time.monotonic() + timeout
        while not condition():
            app.processEvents()
            time.sleep(0.005)
            assert time.monotonic() < end, ("timed out", messages)
    return wait


@pytest.fixture
def viewer(app):
    from napari.components import ViewerModel
    return ViewerModel()
