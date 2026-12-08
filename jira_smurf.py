#!/usr/bin/env python3
"""Export Jira Cloud or Data Center stories as CSV or HTML, or plan them in a Gantt chart.

This is the command; the code is in the smurf package. For scripts that import this module, it also
gives every function and setting of the package by its name, such as jira_smurf.load_gantt_config.
Those names are read-only: patch a function in the module of the package that defines it, which
defined_in tells, so that every caller sees the patch.
"""

import importlib
import sys
import types

import smurf
from smurf.cli import run

_MODULES = [importlib.import_module(f"smurf.{name}") for name in smurf.MODULE_NAMES]
# The module of the package that defines each name. A module also holds the names it imports, such as
# date or requests; only the names it defines itself are given here.
_DEFINED_IN = {}
for _module in _MODULES:
    for _name, _value in vars(_module).items():
        if _name.startswith("__") or isinstance(_value, types.ModuleType):
            continue
        if getattr(_value, "__module__", _module.__name__) != _module.__name__ and callable(_value):
            continue  # imported, such as date or ThreadPoolExecutor
        _DEFINED_IN.setdefault(_name, _module)
globals().update({name: getattr(module, name) for name, module in _DEFINED_IN.items()})


def defined_in(name):
    """Return the module of the smurf package that defines name, such as smurf.jira_api for jira_get."""
    return _DEFINED_IN[name]


class _ReadOnlyModule(types.ModuleType):
    def __setattr__(self, name, value):
        if name in _DEFINED_IN:
            raise AttributeError(f"jira_smurf.{name} is a copy of {_DEFINED_IN[name].__name__}.{name}; "
                                 f"patch it there, with jira_smurf.defined_in({name!r})")
        super().__setattr__(name, value)


if __name__ == "__main__":
    # Only the command reads .env, so importing this module, as the tests and the demo do, never does
    run()
else:
    sys.modules[__name__].__class__ = _ReadOnlyModule
