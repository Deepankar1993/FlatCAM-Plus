"""matplotlib is only needed by the legacy 2D graphics engine; importing it costs seconds at startup.
``mpl_key_event`` answers ``isinstance(event, mpl_key_event)`` exactly like matplotlib's KeyEvent
without importing matplotlib: while matplotlib is not loaded, no event can be one of its events."""
import sys


class _KeyEventMeta(type):
    def __instancecheck__(cls, obj):
        mod = sys.modules.get('matplotlib.backend_bases')
        return mod is not None and isinstance(obj, mod.KeyEvent)


class mpl_key_event(metaclass=_KeyEventMeta):
    pass
