# -*- coding: utf-8 -*-
"""Composite PetWindow: cooperative mixins."""
from .geometry import *
from .window_core import PetWindowCoreMixin
from .window_behavior import PetWindowBehaviorMixin
from .window_view import PetWindowViewMixin


class PetWindow(PetWindowCoreMixin, PetWindowBehaviorMixin, PetWindowViewMixin, QWidget):
    pass


# Keep PetWindow.__dict__ compatible with the pre-split single class (property/method lookups).
for _mixin in (PetWindowCoreMixin, PetWindowBehaviorMixin, PetWindowViewMixin):
    for _name, _value in vars(_mixin).items():
        if not _name.startswith("__") and _name not in PetWindow.__dict__:
            setattr(PetWindow, _name, _value)
del _mixin, _name, _value
