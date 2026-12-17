"""Parse Gerber / Excellon files in the app's helper processes.

Parsing is pure-Python CPU work. Run on a worker *thread* it holds the GIL and starves the UI thread,
so opening a board froze the window even though parsing was "in the background". Here the parse runs
in a helper process (app.pool) and only the parsed state comes back to be copied onto the object.
"""
import logging
import multiprocessing
import re


class _Sink:
    """Stands in for app.inform / app.proc_container in the helper process; keeps the messages."""

    def __init__(self):
        self.msgs = []
        self.new_text = ''

    def emit(self, *args):
        if args:
            self.msgs.append(args[0])

    def update_view_text(self, *args):
        pass


class _StubApp:
    def __init__(self, options, decimals, app_units):
        self.options = options
        self.decimals = decimals
        self.app_units = app_units
        self.abort_flag = False
        self.log = logging.getLogger('flatcam.parse_worker')
        self.inform = _Sink()
        self.inform_no_echo = self.inform
        self.proc_container = _Sink()
        self.use_3d_engine = True       # Geometry() asks the canvas for a temp shape collection
        self.plotcanvas = self

    def new_shape_collection(self, **kwargs):
        return None


_KEEP = {'temp_shapes', 'ser_attrs'}


def parse_in_process(kind, filename, options, decimals, app_units, units):
    """Runs in a helper process. Returns (parse_file() result, parsed attributes, status messages)."""
    import camlib
    from appParsers.ParseGerber import Gerber
    from appParsers.ParseExcellon import Excellon

    stub = _StubApp(options, decimals, app_units)
    camlib.Geometry.app = Gerber.app = Excellon.app = stub
    if kind == 'gerber':
        obj = Gerber()
    else:
        obj = Excellon(excellon_circle_steps=options.get('excellon_circle_steps'))
    obj.units = units       # new_object() sets this on the real object before parsing
    before = {k: _pickled(v) for k, v in vars(obj).items()}
    if kind == 'gerber':
        ret = obj.parse_file(filename)
    else:
        ret = obj.parse_file(filename=filename)
    # send back only what parsing changed: everything else the real object already has from its own
    # constructor, and some of it must not be overwritten (its save list, its drawing tolerance, ...)
    state = {k: v for k, v in vars(obj).items()
             if k not in _KEEP and not isinstance(v, re.Pattern) and (k not in before or _pickled(v) != before[k])}
    return ret, state, stub.inform.msgs


def _pickled(value):
    import pickle
    try:
        return pickle.dumps(value)
    except Exception:
        return object()         # unpicklable: never equal, so it counts as changed


def parse_file(obj, kind, filename, app):
    """parse_file() for a Gerber/Excellon object, done in a helper process when possible.
    Raises what parse_file() raises (IOError, ParseError, ...); any problem with the helper itself
    falls back to parsing right here on the calling thread."""
    try:
        args = (kind, filename, _plain_options(app.options), app.decimals, app.app_units, obj.units)
        result = _run_in_helper(app, parse_in_process, args)
    except Exception as err:
        # a bad file re-raises from the in-thread parse and is reported the usual way by the caller
        app.log.debug("parse_worker: helper parse of %s failed (%r), parsing in-thread" % (filename, err))
        return _parse_here(obj, kind, filename)

    ret, state, msgs = result
    for key, val in state.items():
        setattr(obj, key, val)
    for msg in msgs:
        app.inform.emit(msg)
    return ret


class _HelperGone(Exception):
    pass


def _run_in_helper(app, fcn, args):
    """fcn(*args) in app.pool, waited for in short slices: New Project replaces (terminates) the pool, and a
    task in a terminated pool never finishes, so a plain apply() would hang this worker thread for good.
    Stop / abort also gives up the wait; the caller then works in-thread, where the abort is honoured."""
    pool = app.pool
    res = pool.apply_async(fcn, args)
    while True:
        try:
            return res.get(timeout=0.25)
        except multiprocessing.TimeoutError:
            if app.pool is not pool or getattr(app, 'abort_flag', False):
                raise _HelperGone()


def _parse_here(obj, kind, filename):
    return obj.parse_file(filename) if kind == 'gerber' else obj.parse_file(filename=filename)


def _plain_options(options):
    """A picklable plain dict of the app options (skips anything that can't cross to a process)."""
    import pickle
    out = {}
    for key, val in dict(options).items():
        try:
            pickle.dumps(val)
        except Exception:
            continue
        out[key] = val
    return out
