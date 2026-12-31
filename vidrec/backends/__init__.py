"""Backend registry: `backend = <name>` in vidctl.conf picks one. Add a line here per backend."""
from __future__ import annotations

import importlib

from ..api import Backend, BackendError

_BACKENDS = {
    "gsr": ("gsr", "GsrBackend"),
}

def get(name: str) -> type[Backend]:
    try:
        module, cls = _BACKENDS[name]
    except KeyError:
        raise BackendError(f"unknown backend {name!r} (have: {', '.join(_BACKENDS)})") from None
    return getattr(importlib.import_module(f".{module}", __name__), cls)
