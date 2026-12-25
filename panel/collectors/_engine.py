"""The one place where the panel finds the engine: puts `<repo>/src` on `sys.path` once and imports `aia`.

Every collector does `from . import _engine` (or `from collectors import _engine`) before its own `from aia import …`;
no module touches `sys.path` itself. Importing `aia` here is on purpose: a broken engine stops the panel at start
with a clear traceback instead of showing empty data in some routes and crashing in others.
"""
import os, sys

SRC = os.path.normpath(os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "src"))
if SRC not in sys.path:
    sys.path.insert(0, SRC)

import aia  # noqa: E402,F401  (fail loudly at start)
