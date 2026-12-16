# -*- coding: utf-8 -*-
"""Compatibility facade for the GUI split (implementation lives in app/ui/)."""
from .ui._wiring import *  # noqa: F403
from .ui._wiring import _install_gui_facade

_install_gui_facade(__import__("sys").modules[__name__])
del _install_gui_facade
