# ##########################################################
# FlatCAM Evo: Board to Job - one click from board files   #
# to machine files, with a saved recipe.                   #
# MIT Licence                                              #
# ##########################################################
import os

from PyQt6 import QtWidgets, QtGui, QtCore

from appTool import AppTool
from appGUI.GUIElements import (VerticalScrollArea, FCLabel, FCButton, FCFrame, GLay, FCEntry,
                                RadioSet)
from appAutomation import board_job as bj
from appAutomation import recipes as rc

import logging
import gettext
import appTranslation as fcTranslate
import builtins

fcTranslate.apply_language('strings')
if '_' not in builtins.__dict__:
    _ = gettext.gettext

log = logging.getLogger('base')

LOAD_TIMEOUT_TICKS = 480        # x 250 ms: a file that fails to load never shows up


class ToolBoardToJob(AppTool):
    plugin_tooltip = _("Board to Job: pick a folder of board files, Mill or Laser and a recipe, "
                       "then one click makes the isolation, drilling and cutout G-code, "
                       "or the xTool laser job.")

    def __init__(self, app):
        AppTool.__init__(self, app)
        self.app = app
        self.decimals = self.app.decimals
        self._busy = False
        self._stop = False
        self._wait = None
        self._timer = None
        self._layers = {}
        self._phase = None              # 'load' | 'mill' | 'laser' while a run is under way
        self._laser_hooked = False
        self._loaded_from = {}          # object name -> (path, mtime) of the files this plugin loaded
        self.result = None      # the last run: {'ok': bool, 'message': str, 'files': [...]}
        self.build_panel()
        self.mark_ui_built()

    def build_panel(self):
        self.clear_ui(self.layout)
        self.ui = BoardToJobUI(layout=self.layout, app=self.app)
        self.pluginName = self.ui.pluginName
        self.connect_signals_at_init()

    def run(self, toggle=True):
        self.app.defaults.report_usage("ToolBoardToJob()")
        if toggle:
            if self.app.ui.splitter.sizes()[0] == 0:
                self.app.ui.splitter.setSizes([1, 1])
            found_idx = None
            for idx in range(self.app.ui.notebook.count()):
                if self.app.ui.notebook.widget(idx).objectName() == "plugin_tab":
                    found_idx = idx
                    break
            if not found_idx:
                try:
                    self.app.ui.notebook.addTab(self.app.ui.plugin_tab, _("Plugin"))
                except RuntimeError:
                    self.app.ui.plugin_tab = QtWidgets.QWidget()
                    self.app.ui.plugin_tab.setObjectName("plugin_tab")
                    self.app.ui.plugin_tab_layout = QtWidgets.QVBoxLayout(self.app.ui.plugin_tab)
                    self.app.ui.plugin_tab_layout.setContentsMargins(2, 2, 2, 2)
                    self.app.ui.plugin_scroll_area = VerticalScrollArea()
                    self.app.ui.plugin_tab_layout.addWidget(self.app.ui.plugin_scroll_area)
                    self.app.ui.notebook.addTab(self.app.ui.plugin_tab, _("Plugin"))
                self.app.ui.notebook.setCurrentWidget(self.app.ui.plugin_tab)
        super().run()
        self.set_tool_ui()
        self.app.ui.notebook.setTabText(2, _("Board to Job"))

    def install(self, icon=None, separator=None, **kwargs):
        AppTool.install(self, icon, separator, **kwargs)

    def set_tool_ui(self):
        if self.needs_ui_rebuild():
            self.build_panel()
        self.ui.mill_recipes.refresh()
        self.ui.laser_recipes.refresh()
        self.on_machine_changed()
        self._set_busy(self._busy)

    def connect_signals_at_init(self):
        ui = self.ui
        ui.machine_radio.activated_custom.connect(self.on_machine_changed)
        ui.folder_btn.clicked.connect(lambda: self._browse(ui.folder_entry))
        ui.out_btn.clicked.connect(lambda: self._browse(ui.out_entry))
        ui.go_btn.clicked.connect(self.on_go)
        ui.stop_btn.clicked.connect(self.on_stop)

    # ------------------------------------------------------------------ ui
    def on_machine_changed(self, *args):
        laser = self.ui.machine_radio.get_value() == bj.LASER
        self.ui.mill_recipes.setVisible(not laser)
        self.ui.laser_recipes.setVisible(laser)

    def _browse(self, entry):
        path = QtWidgets.QFileDialog.getExistingDirectory(self.app.ui, _("Select a folder"),
                                                          entry.get_value() or "")
        if path:
            entry.set_value(path)

    def _set_busy(self, busy):
        self._busy = busy
        self.ui.go_btn.setEnabled(not busy)
        self.ui.stop_btn.setEnabled(busy)

    def _status(self, text, level=None):
        self.ui.status_label.setText(text)
        if level:
            self.app.inform.emit('[%s] %s' % (level, text))

    def _finish(self, ok, message, files=()):
        self._phase = None
        self._unhook_laser()
        self.result = {'ok': ok, 'message': message, 'files': list(files)}
        self._set_busy(False)
        self._status(message, 'success' if ok else 'ERROR_NOTCL')

    def _abort(self, message):
        if self._timer is not None:
            self._timer.stop()
        self._finish(False, message)

    def _safely(self, fn, *args):
        """Run a step of the job; an unexpected error ends the run instead of leaving it busy."""
        try:
            fn(*args)
        except Exception as e:
            log.exception("ToolBoardToJob: %s" % fn.__name__)
            self._abort('%s: %s' % (_("Board to Job failed"), e))

    # ------------------------------------------------------------------ go
    def on_go(self):
        if self._busy:
            return
        ui = self.ui
        machine = ui.machine_radio.get_value()
        folder = str(ui.folder_entry.get_value() or '').strip()
        out = str(ui.out_entry.get_value() or '').strip() or \
            bj.default_out_dir(folder, self.app.project_filename)
        if not out:
            self._status(_("Choose an output folder (or a board folder)."), 'ERROR_NOTCL')
            return
        if not os.path.isabs(os.path.expanduser(out)):
            # like xTool Job: a relative folder is relative to the saved project
            if not self.app.project_filename:
                self._status(_('"%s" is relative to the project folder: save the project first, '
                               'or enter a full path.') % out, 'ERROR_NOTCL')
                return
            from appPlugins.xtool_core.job import resolve_out_dir
            out = resolve_out_dir(out, self.app.project_filename)
        if folder and not os.path.isdir(folder):
            self._status(_("The board folder does not exist."), 'ERROR_NOTCL')
            return
        self._run = {'machine': machine, 'out': out, 'folder': folder,
                     'recipe': (ui.laser_recipes if machine == bj.LASER else ui.mill_recipes).current()}
        self.result = None
        self._stop = False
        self._set_busy(True)
        if folder:
            self._safely(self._load_folder, folder)
        else:
            self._safely(self._use_loaded)

    def on_stop(self):
        if not self._busy:
            return
        if self._phase == 'mill':
            self._stop = True           # the runner stops before the next step
        elif self._phase == 'laser':
            self._status(_("The xTool export cannot be stopped; it finishes on its own."))
        else:
            self._abort(_("Stopped."))

    def _use_loaded(self):
        """No folder: the selected objects, else the Board Panel, else everything loaded."""
        objs = [(o.obj_options['name'], o.kind) for o in self.app.collection.get_list()]
        selected = [o.obj_options['name'] for o in self.app.collection.get_selected()]
        gerbers, excellons, source = bj.pick_loaded(objs, selected)
        if source == 'several_panels':
            self._finish(False, _("Several board panels are loaded: select the objects of the one to use "
                                  "(or delete the others), then press the button again."))
            return
        if source == 'panel':
            self.app.inform.emit(_("Using the board panel's layers (select objects to use others)."))
        self._layers_ready(gerbers, excellons)

    def _load_folder(self, folder):
        from appPlugins.xtool_core.adapter import kicad_layer_files
        gerbers, drills = kicad_layer_files(folder)
        if not gerbers and not drills:
            self._finish(False, _("No Gerber or drill files found in %s") % folder)
            return
        if self._run['machine'] == bj.MILL:
            # the mill plan uses top copper, outline and drills only: load just those
            self._run['bottom'] = bj.find_layers([os.path.basename(p) for p in gerbers], [])['bottom_copper']
            gerbers, drills = bj.files_needed(bj.MILL, gerbers, drills)
        existing = set(self.app.collection.get_names())
        wanted = {'gerber': [], 'excellon': []}
        for kind, paths in (('gerber', gerbers), ('excellon', drills)):
            opener = self.app.f_handlers.open_gerber if kind == 'gerber' else self.app.f_handlers.open_excellon
            for path in paths:
                key = (os.path.abspath(path), os.path.getmtime(path))
                name = os.path.basename(path)
                if name in existing and self._loaded_from.get(name) == key:
                    wanted[kind].append(name)       # this very file is loaded already
                    continue
                # an object of that name from another board (or an older file): load a fresh copy
                name = _free_name(name, existing)
                existing.add(name)
                self._loaded_from[name] = key
                wanted[kind].append(name)
                self.app.worker_task.emit({'fcn': opener, 'params': [path, name]})
        self._phase = 'load'
        self._wait = {'wanted': wanted, 'ticks': 0}
        self._status(_("Loading %d board files ...") % (len(gerbers) + len(drills)))
        if self._timer is None:
            self._timer = QtCore.QTimer(self)
            self._timer.setInterval(250)
            self._timer.timeout.connect(lambda: self._safely(self._on_load_tick))
        self._timer.start()

    def _on_load_tick(self):
        w = self._wait
        w['ticks'] += 1
        names = set(self.app.collection.get_names())
        missing = [n for lst in w['wanted'].values() for n in lst if n not in names]
        if missing and w['ticks'] <= LOAD_TIMEOUT_TICKS:
            return
        self._timer.stop()
        if missing:
            self.app.inform.emit('[WARNING_NOTCL] %s: %s' % (_("These files did not load"), ', '.join(missing)))
        self._layers_ready([n for n in w['wanted']['gerber'] if n in names],
                           [n for n in w['wanted']['excellon'] if n in names])

    def _layers_ready(self, gerbers, excellons):
        machine = self._run['machine']
        layers = bj.find_layers(gerbers, excellons)
        self._layers = layers
        self.ui.layers_label.setText('\n'.join('%s: %s' % (_(label), layers.get(role) or _("(none)"))
                                               for role, label in bj.ROLE_LABELS))
        probs = bj.problems(machine, layers)
        if probs:
            self._finish(False, ' '.join(probs))
            return
        for n in bj.notes(machine, dict(layers, bottom_copper=layers['bottom_copper'] or self._run.get('bottom'))):
            self.app.inform.emit('[WARNING_NOTCL] %s' % n)
        try:
            os.makedirs(self._run['out'], exist_ok=True)
        except OSError as e:
            self._finish(False, '%s: %s' % (_("Could not create the output folder"), e))
            return
        if machine == bj.LASER:
            self._run_laser(gerbers, excellons)
        else:
            self._run_mill(layers)

    # ------------------------------------------------------------------ mill
    def _run_mill(self, layers):
        from appAutomation import job_model
        from appAutomation.job_compiler import compile_job_lines, CompileError
        from appAutomation import job_runner

        recipe = self._run['recipe']
        job = bj.mill_plan(layers, self._run['out'], recipe, self.app.app_units.upper())
        job.external_objects = [v for v in layers.values() if v]
        errors = [m for sev, m in job.validate() if sev == job_model.ERROR]
        if errors:
            self._finish(False, ' '.join(errors))
            return
        if not getattr(self.app, 'shell', None) or not getattr(self.app.shell, 'tcl', None):
            self._finish(False, _("Tcl shell is not initialized."))
            return
        job = job_model.with_unique_outputs(job, self.app.collection.get_names())
        try:
            lines = compile_job_lines(job)
        except CompileError as e:
            self._finish(False, '%s: %s' % (_("Compile error"), e))
            return
        self._status(_("Milling job: running %d steps ...") % len(lines))
        self._phase = 'mill'
        failed = []
        before = set(self.app.collection.get_names())

        def on_step(phase, r):
            if phase == 'start':
                self._status(_("Step %d of %d ...") % (r.index + 1, len(lines)))
            elif not r.ok and not r.skipped:
                failed.append(r.message or r.line)

        def read_error():
            try:
                return self.app.shell.tcl.eval('set errorInfo')
            except Exception:
                return ""

        # the heavy commands (isolate, cncjob, drillcncjob, write_gcode) run on worker threads;
        # the GUI thread waits for each in a local event loop, so the window stays responsive
        job_runner.execute_lines(eval_fn=lambda ln: self.app.shell.tcl.eval(ln), lines=lines,
                                 on_step=on_step, should_stop=lambda: self._stop, read_error=read_error)
        files = [s.params['filename'] for s in job.steps if s.type == job_model.EXPORT_GCODE
                 and os.path.isfile(s.params.get('filename', ''))]
        if self._stop:
            self._finish(False, _("Stopped."), files)
        elif failed:
            self._finish(False, '%s: %s' % (_("The milling job failed"), failed[0][:300]), files)
        else:
            self._finish(True, _("Milling job written to %s: %s") % (
                self._run['out'], ', '.join(os.path.basename(f) for f in files)), files)
            self._plot_new(before)

    def _plot_new(self, before):
        """Draw the objects this run made (the loaded board is drawn already), on workers."""
        app = self.app

        def plot(obj):
            with app.proc_container.new(_("Plotting")):
                if obj.kind == 'cncjob':
                    obj.plot(kind=app.options["cncjob_plot_kind"], dia=app.options["cncjob_tooldia"])
                else:
                    obj.plot()
        for obj in app.collection.get_list():
            if obj.obj_options['name'] not in before and obj.obj_options.get('plot', True):
                app.worker_task.emit({'fcn': plot, 'params': [obj]})

    # ------------------------------------------------------------------ laser
    def _run_laser(self, gerbers, excellons):
        xt = self.app.xtool_tool
        if xt._busy:
            self._finish(False, _("An xTool export is already running."))
            return
        xt.set_tool_ui()
        xt.refresh_layer_combos(guess=True, among=set(gerbers) | set(excellons))
        if self._run['recipe'] is not None:
            xt.apply_recipe(self._run['recipe'])
        xt.ui.out_dir_entry.set_value(self._run['out'])
        self._status(_("Laser job: exporting the xTool job ..."))
        self._phase = 'laser'
        self.ui.stop_btn.setEnabled(False)      # the export cannot be interrupted
        self._unhook_laser()
        xt.export_done_sig.connect(self._on_laser_done)
        self._laser_hooked = True
        xt.on_export()          # raising: _safely ends the run and _finish unhooks

    def _unhook_laser(self):
        if self._laser_hooked:
            self._laser_hooked = False
            try:
                self.app.xtool_tool.export_done_sig.disconnect(self._on_laser_done)
            except (TypeError, RuntimeError):
                pass

    def _on_laser_done(self, res):
        self._unhook_laser()
        if 'error' in res:
            self._finish(False, '%s: %s' % (_("The xTool export failed"), res['error']))
        elif res.get('cnc_error'):
            self._finish(False, '%s: %s' % (_("xTool CNC files failed"), res['cnc_error']), res['files'])
        else:
            self._finish(True, _("xTool job written to %s (%d files)") % (res['folder'], len(res['files'])),
                         res['files'])


def _free_name(name, taken):
    """``name``, or 'stem_2.ext', 'stem_3.ext' ... when an object already has it."""
    if name not in taken:
        return name
    stem, ext = os.path.splitext(name)
    n = 2
    while '%s_%d%s' % (stem, n, ext) in taken:
        n += 1
    return '%s_%d%s' % (stem, n, ext)


class BoardToJobUI:
    pluginName = _("Board to Job")

    def __init__(self, layout, app):
        from appPlugins.recipe_bar import RecipeBar
        self.app = app
        self.layout = layout

        title = FCLabel("%s" % self.pluginName, size=16, bold=True)
        title.setToolTip(ToolBoardToJob.plugin_tooltip)
        self.layout.addWidget(title)

        frame = FCFrame()
        self.layout.addWidget(frame)
        grid = GLay(v_spacing=5, h_spacing=3)
        frame.setLayout(grid)

        lbl = FCLabel('%s:' % _("Board folder"))
        lbl.setToolTip(_("A folder of Gerber and drill files (e.g. a KiCad plot folder).\n"
                         "Empty: use the objects already loaded - the selected ones when they include\n"
                         "a top copper layer, else the Board Panel's layers when a panel is loaded, else all."))
        self.folder_entry = FCEntry()
        self.folder_entry.setPlaceholderText(_("empty = loaded objects"))
        self.folder_btn = FCButton('...')
        self.folder_btn.setMaximumWidth(30)
        grid.addWidget(lbl, 0, 0)
        grid.addWidget(self.folder_entry, 0, 1)
        grid.addWidget(self.folder_btn, 0, 2)

        lbl = FCLabel('%s:' % _("Machine"))
        lbl.setToolTip(_("Mill: isolation, drilling and cutout G-code.\n"
                         "Laser: the xTool job (SVGs for xTool Studio + the CNC drilling/outline files)."))
        self.machine_radio = RadioSet([{'label': _("Mill"), 'value': bj.MILL},
                                       {'label': _("Laser (xTool)"), 'value': bj.LASER}], compact=True)
        grid.addWidget(lbl, 1, 0)
        grid.addWidget(self.machine_radio, 1, 1, 1, 2)

        def no_capture(*a):
            raise ValueError(_("Save recipes from Job Automation or xTool Job."))
        self.mill_recipes = RecipeBar(app, rc.KIND_MILL, apply_fn=lambda r: None, capture_fn=no_capture)
        self.laser_recipes = RecipeBar(app, rc.KIND_LASER, apply_fn=lambda r: None, capture_fn=no_capture)
        for bar in (self.mill_recipes, self.laser_recipes):
            bar.save_act.setVisible(False)
            grid.addWidget(bar, 2, 0, 1, 3)

        lbl = FCLabel('%s:' % _("Output folder"))
        lbl.setToolTip(_("Where the job files go. Empty: a 'job' folder inside the board folder."))
        self.out_entry = FCEntry()
        self.out_entry.setPlaceholderText(_("empty = <board folder>/job"))
        self.out_btn = FCButton('...')
        self.out_btn.setMaximumWidth(30)
        grid.addWidget(lbl, 3, 0)
        grid.addWidget(self.out_entry, 3, 1)
        grid.addWidget(self.out_btn, 3, 2)

        self.go_btn = FCButton(_("Make the Job"), bold=True)
        self.go_btn.setIcon(QtGui.QIcon(self.app.resource_location + '/play16.png'))
        self.go_btn.setToolTip(_("Load the board, find its layers and write the job files."))
        self.stop_btn = FCButton(_("Stop"))
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.go_btn, 1)
        row.addWidget(self.stop_btn)
        self.layout.addLayout(row)

        self.layout.addWidget(FCLabel('%s' % _("Layers found"), bold=True))
        self.layers_label = FCLabel("")
        self.layers_label.setWordWrap(True)
        self.layout.addWidget(self.layers_label)
        self.status_label = FCLabel("")
        self.status_label.setWordWrap(True)
        self.layout.addWidget(self.status_label)
        self.layout.addStretch(1)
