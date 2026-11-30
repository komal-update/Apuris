"""Compatibility imports for models serialized before the Apuris rename.

Pickled routing classifiers refer to their original ``relay_ml.*`` module paths. Keep
those paths importable so existing model artifacts continue to load after deployment.
"""

import importlib
import sys

_MODULES = (
    "cluster",
    "embed",
    "llm",
    "naming",
    "pipeline",
    "sla",
    "text",
    "routing",
    "routing.classifiers",
    "routing.train",
    "routing.training",
    "routing.zeroshot",
)

for _name in _MODULES:
    _module = importlib.import_module(f"apuris_ml.{_name}")
    sys.modules[f"{__name__}.{_name}"] = _module
    if "." not in _name:
        setattr(sys.modules[__name__], _name, _module)
