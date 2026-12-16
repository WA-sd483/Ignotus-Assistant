# -*- coding: utf-8 -*-
"""Module-type proxy for facade namespaces: writes propagate to implementation modules."""
from types import ModuleType


class _FacadeModule(ModuleType):
    def __setattr__(self, name, value):
        ModuleType.__setattr__(self, name, value)
        if not name.startswith("__"):
            for mod in self.__dict__.get("__facade_modules__", ()):
                setattr(mod, name, value)


def install_facade(module, modules):
    ModuleType.__setattr__(module, "__facade_modules__", tuple(modules))
    ModuleType.__setattr__(module, "__class__", _FacadeModule)
