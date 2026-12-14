"""Headless tests for the Quick Plugins bar helpers (appGUI/QuickPluginsBar.py).

    python tests/test_quick_plugins.py
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from appGUI.QuickPluginsBar import clean_selection, plugin_name, DEFAULT_QUICK_PLUGINS


class _Act:
    def __init__(self, text):
        self._t = text

    def text(self):
        return self._t


def test_plugin_name_strips_shortcut_and_mnemonic():
    assert plugin_name(_Act('xTool Job\tCtrl+Alt+T')) == 'xTool Job'
    assert plugin_name(_Act('&Isolation')) == 'Isolation'
    assert plugin_name(_Act('  2-Sided  ')) == '2-Sided'


def test_clean_selection_keeps_order_drops_unknown_and_duplicates():
    avail = {'A': 1, 'B': 1, 'C': 1}
    assert clean_selection(['C', 'X', 'A', 'C'], avail) == ['C', 'A']
    assert clean_selection(None, avail) == []


def test_defaults_match_factory_defaults():
    import defaults
    assert defaults.AppDefaults.factory_defaults['global_quick_plugins'] == DEFAULT_QUICK_PLUGINS


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("PASS", fn.__name__)
        except Exception as e:  # noqa
            failed += 1
            print("FAIL", fn.__name__, "->", repr(e))
    print("\n%d passed, %d failed, %d total" % (len(fns) - failed, failed, len(fns)))
    return failed


if __name__ == "__main__":
    sys.exit(1 if _run_all() else 0)
