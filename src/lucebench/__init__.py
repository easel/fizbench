"""Backwards-compatibility shim for the renamed ``fizbench`` package.

Existing scripts importing ``lucebench`` or ``lucebench.<submodule>`` continue
to resolve against ``fizbench`` while emitting a ``DeprecationWarning``.
"""

from __future__ import annotations

import warnings

import fizbench as _fizbench

warnings.warn(
    "The 'lucebench' package has been renamed to 'fizbench'; please update imports to 'fizbench'.",
    DeprecationWarning,
    stacklevel=2,
)

__version__ = _fizbench.__version__
__path__ = _fizbench.__path__
