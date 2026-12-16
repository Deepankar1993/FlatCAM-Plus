# ##########################################################
# FlatCAM Evo: xTool Job Plugin                            #
# File Author: FlatCAM Evo Team                            #
# MIT Licence                                              #
# ##########################################################

import os
import re
from contextlib import contextmanager

from PyQt6 import QtWidgets, QtCore
from shapely.geometry import LineString, box
from shapely.ops import unary_union

from appTool import AppTool
from appGUI.GUIElements import (VerticalScrollArea, FCLabel, FCButton, FCFrame, GLay, FCEntry,
                                FCComboBox, FCDoubleSpinner, RadioSet)
from appPlugins.xtool_core import (XToolSettings, Registration, Mark, MarkSize, MARK_NAMES,
                                   MARK_DIA_CHOICES,
                                   BoardInput, guess_layers, kicad_layer_files,
                                   geom_to_mm, tools_to_mm, outline_polygon, drill_holes, keepout_copper, NONE_LABEL,
                                   mark_draw_shapes, mark_label_shapes, build_job, sanitise_name,
                                   build_test_patterns)
# Pure (Qt-free) export helpers live in the core so headless tests can import them.
from appPlugins.xtool_core.cnc import (to_mm_factor, scale_tools_dict, marks_excellon_tools,  # noqa: F401
                                       pp_pause_kind, pause_preamble, outline_cut_path)
from appPlugins.xtool_core.job import (resolve_out_dir, SUFFIX_OUTLINE, SUFFIX_MARKS_DRILL, SUFFIX_DRILL, SUFFIX_DRILL_DRL,
                                       KNOWN_SUFFIXES)
from appPlugins.xtool_core.settings import MAX_ENGRAVE_SPEED, MAX_SCORE_SPEED
from appPlugins.xtool_core.registration import footprint_nogo

# KiCad footprint-outline layers that are no-go for registration marks (with the silkscreen)
_NOGO_LAYER = re.compile(r'courtyard|crtyd|[._-]fab\b|[fb][._]fab', re.IGNORECASE)
from appAutomation.job_runner import is_failure_result

import logging
import gettext
import appTranslation as fcTranslate
import builtins

fcTranslate.apply_language('strings')
if '_' not in builtins.__dict__:
    _ = gettext.gettext

log = logging.getLogger('base')

# Ctrl+Alt+X is "abort current task" and Ctrl+Alt+J is Job Automation.
SHORTCUT = 'Ctrl+Alt+T'

_RED = '#d93025'
_AMBER = '#e69500'
_GREEN = '#1e8e3e'


TMP_PREFIX = '_xtool_tmp_'
# Length / feed options (app units) that drillcncjob / cncjob fall back to when an argument is
# not passed; scaled to mm while an inch project generates the (always mm) CNC files.
_UNIT_OPTION_KEYS = tuple('tools_mill_' + k for k in (
    'cutz', 'travelz', 'feedrate', 'feedrate_z', 'feedrate_rapid', 'extracut_length', 'depthperpass',
    'toolchangez', 'startz', 'endz', 'feedrate_probe')) + tuple('tools_drill_' + k for k in (
        'cutz', 'travelz', 'feedrate_z', 'feedrate_rapid', 'depthperpass', 'toolchangez', 'startz', 'endz',
        'offset', 'feedrate_probe'))
TESTS_FOLDER = 'xtool_tests'


class ToolXTool(AppTool):
    # (job, folder, files result) -> CNC phase on the GUI thread (Tcl needs the GUI thread)
    cnc_phase_sig = QtCore.pyqtSignal(object, object, object)
    # the worker failed before the CNC phase: re-enable the export buttons on the GUI thread
    export_failed_sig = QtCore.pyqtSignal()
    # every export ends with one of these: the _finish_export result, or {'error': message}
    export_done_sig = QtCore.pyqtSignal(object)
    # background mark placement finished: result dict back to the GUI thread
    marks_ready_sig = QtCore.pyqtSignal(object)

    plugin_tooltip = _("Exports a double-sided PCB job for the xTool laser: isolation, legend and test-pattern SVGs "
                       "plus drill/outline G-Code, all sharing two registration marks.")

    def __init__(self, app):
        AppTool.__init__(self, app)

        self.app = app
        self.decimals = self.app.decimals
        self.canvas = self.app.plotcanvas

        self.ui = XToolUI(layout=self.layout, app=self.app)
        self.pluginName = self.ui.pluginName

        # True while the UI is filled programmatically (no re-suggest / re-validate storms)
        self._loading = False
        # 'a' / 'b' while waiting for a canvas click, else None
        self._pick_which = None
        self._pick_connected = False
        self.mr = None
        # the board name we generated last, so that a hand-edited name is never overwritten
        self._auto_name = ''
        # True while our marks are on app.tool_shapes
        self._drawn = False
        # {(outline name, top copper name): (bounds_mm, board_poly)}
        self._board_cache = {}
        # {(top, bottom, drills names, unit factor): (copper [(side, geom_mm)], holes geom_mm)}
        self._keepout_cache = {}
        self._kicad_timer = None
        self._suggest_error = None
        self._kicad_wait = {'names': set(), 'ticks': 0}
        # True from the moment an export starts until its CNC phase (or failure) is finished:
        # keeps both export buttons disabled whatever the user edits meanwhile
        self._busy = False
        # newest background placement; older results that arrive late are dropped
        self._suggest_token = 0
        # bumped whenever the caches are cleared: a worker result for older geometry is not cached
        self._geo_gen = 0
        self._geo_pending = False
        self._place_pending = None      # the ``force`` of a mark placement still on a worker
        self._export_after_marks = False
        self._export_ready = False

        self.connect_signals_at_init()

    # ------------------------------------------------------------------ units
    @property
    def unit_factor(self):
        """Multiply app units by this to get millimetres."""
        return 25.4 if str(self.app.app_units).upper() == 'IN' else 1.0

    # -------------------------------------------------------------- plugin shell
    def run(self, toggle=True):
        self.app.defaults.report_usage("ToolXTool()")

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
            try:
                if self.app.ui.plugin_scroll_area.widget().objectName() == self.pluginName and found_idx:
                    if not self.app.ui.notebook.currentWidget() is self.app.ui.plugin_tab:
                        self.app.ui.notebook.setCurrentWidget(self.app.ui.plugin_tab)
                    else:
                        self.app.ui.notebook.setCurrentWidget(self.app.ui.properties_tab)
                        self.app.ui.notebook.removeTab(2)
                        if not self.app.collection.get_list():
                            self.app.ui.splitter.setSizes([0, 1])
            except AttributeError:
                pass
        else:
            if self.app.ui.splitter.sizes()[0] == 0:
                self.app.ui.splitter.setSizes([1, 1])

        super().run()
        self.set_tool_ui()
        self.app.ui.notebook.setTabText(2, _("xTool Job"))

    def install(self, icon=None, separator=None, **kwargs):
        AppTool.install(self, icon, separator, shortcut=SHORTCUT, **kwargs)

    def connect_signals_at_init(self):
        ui = self.ui
        ui.recipe_bar.apply_fn = self.apply_recipe
        ui.recipe_bar.capture_fn = self.capture_recipe
        for combo in (ui.top_copper_combo, ui.outline_combo):
            combo.currentIndexChanged.connect(self.on_layers_changed)
        ui.flip_method_radio.activated_custom.connect(self.on_registration_mode_changed)
        ui.flip_dir_radio.activated_custom.connect(self.on_registration_mode_changed)
        ui.margin_entry.valueChanged.connect(self.on_registration_mode_changed)
        ui.mark_place_radio.activated_custom.connect(self.on_registration_mode_changed)
        ui.suggest_button.clicked.connect(lambda: self.on_suggest_marks_async(force=True))

        for key, (xe, ye, btn) in ui.mark_rows.items():
            xe.editingFinished.connect(lambda k=key: self.on_mark_edited(k))
            ye.editingFinished.connect(lambda k=key: self.on_mark_edited(k))
            btn.clicked.connect(lambda _c=False, k=key: self.on_pick_mark(k))
        for w in (ui.mark_ring_entry, ui.mark_keepout_entry):
            w.valueChanged.connect(self.on_mark_dia_changed)

        for w in (ui.line_width_entry, ui.step_entry, ui.gap_entry, ui.kerf_entry):
            w.valueChanged.connect(self.update_export_enabled)
        ui.mark_dia_combo.currentTextChanged.connect(self.on_mark_dia_changed)
        ui.name_entry.textChanged.connect(self.update_export_enabled)
        ui.pp_combo.currentIndexChanged.connect(self.update_export_enabled)
        for combo in (ui.bottom_copper_combo, ui.drills_combo, ui.top_legend_combo,
                      ui.bottom_legend_combo):
            combo.currentIndexChanged.connect(self.on_keepout_layers_changed)

        ui.out_dir_button.clicked.connect(self.on_choose_out_dir)
        ui.out_dir_entry.editingFinished.connect(self.on_out_dir_edited)
        ui.refresh_button.clicked.connect(self.refresh_layer_combos)
        ui.load_kicad_button.clicked.connect(self.on_load_kicad_folder)
        ui.export_button.clicked.connect(self.on_export)
        ui.export_tests_button.clicked.connect(self.on_export_tests)
        self.cnc_phase_sig.connect(self._on_cnc_phase)
        self.export_failed_sig.connect(lambda: self._set_busy(False))
        self.export_failed_sig.connect(lambda: self.export_done_sig.emit({'error': _("xTool export failed")}))
        self.marks_ready_sig.connect(self._on_marks_ready)

    # ------------------------------------------------------------- UI loading
    def set_tool_ui(self):
        opts = self.app.options
        self.ui.recipe_bar.refresh()
        self._loading = True
        try:
            ui = self.ui
            ui.line_width_entry.set_value(float(opts['tools_xtool_line_width']))
            ui.step_entry.set_value(float(opts['tools_xtool_step']))
            ui.gap_entry.set_value(float(opts['tools_xtool_gap']))
            ui.kerf_entry.set_value(float(opts.get('tools_xtool_kerf', 0.02)))
            ui.margin_entry.set_value(float(opts['tools_xtool_margin']))
            ui.flip_method_radio.set_value(opts['tools_xtool_flip_method'])
            ui.flip_dir_radio.set_value(opts['tools_xtool_flip_dir'])
            ui.mark_place_radio.set_value(opts['tools_xtool_mark_place'])
            self._set_mark_dia(float(opts['tools_xtool_mark_dia']))
            ui.mark_ring_entry.set_value(float(opts.get('tools_xtool_mark_ring', 0.3)))
            ui.mark_keepout_entry.set_value(float(opts.get('tools_xtool_mark_keepout', 0.5)))

            ui.drill_z_entry.set_value(float(opts['tools_xtool_drill_z']))
            ui.drill_feed_entry.set_value(float(opts['tools_xtool_drill_feed']))
            ui.spindle_entry.set_value(float(opts['tools_xtool_spindle']))
            ui.outline_z_entry.set_value(float(opts['tools_xtool_outline_z']))
            ui.outline_dpp_entry.set_value(float(opts['tools_xtool_outline_dpp']))
            ui.outline_feed_entry.set_value(float(opts['tools_xtool_outline_feed']))
            ui.outline_tooldia_entry.set_value(float(opts['tools_xtool_outline_tooldia']))
            ui.out_dir_entry.set_value(str(opts['tools_xtool_out_dir']))
            self._update_out_dir_tip()

            ui.pp_combo.clear()
            pps = sorted(self.app.preprocessors.keys())
            ui.pp_combo.addItems(pps)
            wanted = opts['tools_xtool_pp']
            if wanted in pps:
                ui.pp_combo.set_value(wanted)

            self._board_cache.clear()
            self._keepout_cache.clear()
            self.refresh_layer_combos(guess=True, suggest=False)
        finally:
            self._loading = False

        # opening places no marks on the GUI thread: marks already in the fields are kept, and
        # only empty fields get an automatic placement, computed on a worker thread
        if self.registration_from_ui() is None and self.ui.mark_place_radio.get_value() != 'manual':
            self.on_suggest_marks_async()
        else:
            self.draw_marks()
            self.update_export_enabled()

    # laser power/speed live in Preferences (job.txt); the line geometry in the panel
    _RECIPE_OPTION_KEYS = ('engrave_speed', 'engrave_power', 'score_speed', 'score_power_min',
                           'score_power_max')

    def apply_recipe(self, recipe):
        vals = recipe.settings
        for key, entry in (('line_width', self.ui.line_width_entry), ('step', self.ui.step_entry),
                           ('gap', self.ui.gap_entry), ('kerf', self.ui.kerf_entry)):
            if key in vals:
                entry.set_value(float(vals[key]))
                self.app.options['tools_xtool_' + key] = float(vals[key])
        for key in self._RECIPE_OPTION_KEYS:
            if key in vals:
                self.app.options['tools_xtool_' + key] = float(vals[key])
        problems, settings = self.settings_problems()
        if settings is not None:
            # settings_from_ui caps the speeds at the M2 limits: check the recipe's own values
            for key in ('engrave_speed', 'score_speed'):
                setattr(settings, key, float(vals.get(key, getattr(settings, key))))
            problems = settings.validate()
        for severity, msg in problems:
            self.app.inform.emit('[%s] %s' % ('ERROR_NOTCL' if severity == 'error' else 'WARNING_NOTCL', msg))
        self.update_export_enabled()

    def capture_recipe(self, name, machine, material):
        from appAutomation.recipes import Recipe
        return Recipe.from_laser_values(name, vars(self.settings_from_ui()), machine, material)

    def _set_mark_dia(self, val):
        text = ('%.4f' % val).rstrip('0').rstrip('.')
        combo = self.ui.mark_dia_combo
        idx = combo.findText(text)
        if idx >= 0:
            combo.setCurrentIndex(idx)
        else:
            combo.setEditText(text)

    # ----------------------------------------------------------- layer combos
    def _objects(self, kind):
        out = []
        for obj in self.app.collection.get_list():
            if obj.kind == kind:
                out.append(obj)
        return out

    def _obj_by_name(self, name, kind):
        if not name or name == NONE_LABEL:
            return None
        for obj in self._objects(kind):
            if obj.obj_options['name'] == name:
                return obj
        return None

    def refresh_layer_combos(self, *args, guess=False, suggest=True, among=None):
        """Repopulate the layer combos from the project; keep selections that still exist.
        ``among``: guess the layers from these object names only (e.g. one board's files)."""
        ui = self.ui
        gerbers = [o.obj_options['name'] for o in self._objects('gerber')]
        excellons = [o.obj_options['name'] for o in self._objects('excellon')]
        guessed = guess_layers([n for n in gerbers if among is None or n in among],
                               [n for n in excellons if among is None or n in among]) if guess else {}

        was_loading = self._loading
        self._loading = True
        try:
            for role, combo, names, optional in (
                    ('top_copper', ui.top_copper_combo, gerbers, False),
                    ('bottom_copper', ui.bottom_copper_combo, gerbers, True),
                    ('top_legend', ui.top_legend_combo, gerbers, True),
                    ('bottom_legend', ui.bottom_legend_combo, gerbers, True),
                    ('top_mask', ui.top_mask_combo, gerbers, True),
                    ('bottom_mask', ui.bottom_mask_combo, gerbers, True),
                    ('top_paste', ui.top_paste_combo, gerbers, True),
                    ('bottom_paste', ui.bottom_paste_combo, gerbers, True),
                    ('outline', ui.outline_combo, gerbers, True),
                    ('drills', ui.drills_combo, excellons, True)):
                keep = None if guess else combo.currentText()
                combo.clear()
                if optional:
                    combo.addItem(NONE_LABEL)
                combo.addItems(names)
                # a bottom layer is auto-picked only when it has geometry (KiCad also plots
                # empty bottom layers); a bottom copper layer makes the job double sided
                auto = guessed.get(role)
                if auto and role.startswith('bottom_') and not self._has_geometry(auto):
                    auto = None
                pick = keep if keep in names else auto
                if pick in names:
                    combo.setCurrentText(pick)
                elif not optional and names:
                    combo.setCurrentIndex(0)
                else:
                    combo.setCurrentIndex(0)
            if not ui.name_entry.text().strip() or ui.name_entry.text() == self._auto_name:
                self._auto_name = self._derive_board_name(ui.top_copper_combo.currentText())
                ui.name_entry.setText(self._auto_name)
        finally:
            self._loading = was_loading
        self._clear_geometry_caches()
        if suggest and not was_loading:
            self.on_suggest_marks_async()

    def _has_geometry(self, name):
        obj = self._obj_by_name(name, 'gerber')
        if obj is None:
            return False
        geom = obj.solid_geometry
        if isinstance(geom, (list, tuple)):
            return any(g is not None and not g.is_empty for g in geom)
        return geom is not None and not geom.is_empty

    # ------------------------------------------------------- load KiCad folder
    def on_load_kicad_folder(self):
        """Open every non-empty Gerber and drill file of a KiCad plot folder, then assign the
        layers automatically."""
        start = self.app.options.get('global_last_folder') or ''
        if self.app.project_filename:
            start = os.path.dirname(self.app.project_filename)
        folder = QtWidgets.QFileDialog.getExistingDirectory(
            self.app.ui, _("Select the KiCad Gerber (plot) folder"), start)
        if not folder:
            return
        self.load_kicad_folder(folder)

    def load_kicad_folder(self, folder):
        """Load the layer files of ``folder`` (names already open are skipped); when they are
        in, every layer slot is guessed again. Returns the names being loaded."""
        gerbers, drills = kicad_layer_files(folder)
        if not gerbers and not drills:
            self.app.inform.emit('[WARNING_NOTCL] %s: %s' % (
                _("No Gerber or drill files found in"), folder))
            return []
        existing = set(self.app.collection.get_names())
        pending = []
        for kind, paths in (('gerber', gerbers), ('excellon', drills)):
            opener = (self.app.f_handlers.open_gerber if kind == 'gerber'
                      else self.app.f_handlers.open_excellon)
            for path in paths:
                name = os.path.basename(path)
                if name in existing:
                    continue
                pending.append(name)
                self.app.worker_task.emit({'fcn': opener, 'params': [path, name]})
        self.app.inform.emit('%s: %d' % (_("Loading KiCad layers"), len(pending)))
        self._kicad_wait = {'names': set(pending), 'ticks': 0}
        if self._kicad_timer is None:
            self._kicad_timer = QtCore.QTimer(self)
            self._kicad_timer.setInterval(250)
            self._kicad_timer.timeout.connect(self._on_kicad_load_tick)
        self._kicad_timer.start()
        return pending

    def _on_kicad_load_tick(self):
        w = self._kicad_wait
        w['ticks'] += 1
        names = set(self.app.collection.get_names())
        # 2 minutes at most: a file that fails to load never shows up
        if not (w['names'] - names) or w['ticks'] > 480:
            self._kicad_timer.stop()
            missing = sorted(w['names'] - names)
            self.refresh_layer_combos(guess=True)
            if missing:
                self.app.inform.emit('[WARNING_NOTCL] %s: %s' % (
                    _("KiCad layers loaded, these failed"), ', '.join(missing)))
            else:
                self.app.inform.emit('[success] %s' % _("KiCad layers loaded and assigned."))

    @staticmethod
    def _derive_board_name(top_name):
        stem = os.path.splitext(top_name or '')[0]
        stem = re.sub(r'[-_. ]?(F[._]Cu|top|gtl)$', '', stem, flags=re.IGNORECASE)
        return stem or 'board'

    def on_layers_changed(self, *args):
        if self._loading:
            return
        if not self.ui.name_entry.text().strip() or self.ui.name_entry.text() == self._auto_name:
            self._auto_name = self._derive_board_name(self.ui.top_copper_combo.currentText())
            self.ui.name_entry.setText(self._auto_name)
        self.on_suggest_marks_async()

    # ---------------------------------------------------------- settings / marks
    def settings_from_ui(self):
        ui = self.ui
        try:
            mark_dia = float(ui.mark_dia_combo.currentText().replace(',', '.'))
        except ValueError:
            raise ValueError(_("Mark drill must be a number."))
        opts = self.app.options
        base = XToolSettings()

        def opt(key, default):
            try:
                return float(opts.get(key, default))
            except (TypeError, ValueError):
                return default
        return XToolSettings(
            line_width=ui.line_width_entry.get_value(),
            step=ui.step_entry.get_value(),
            gap=ui.gap_entry.get_value(),
            margin=ui.margin_entry.get_value(),
            mark_dia=mark_dia,
            mark_ring=ui.mark_ring_entry.get_value(),
            mark_keepout=ui.mark_keepout_entry.get_value(),
            mark_place=ui.mark_place_radio.get_value(),
            flip_method=ui.flip_method_radio.get_value(),
            flip_dir=ui.flip_dir_radio.get_value(),
            kerf=ui.kerf_entry.get_value(),
            # laser power/speed for job.txt: Preferences only
            # (capped at the M2 module's limits: an older saved value may be higher)
            engrave_speed=min(opt('tools_xtool_engrave_speed', base.engrave_speed), MAX_ENGRAVE_SPEED),
            engrave_power=opt('tools_xtool_engrave_power', base.engrave_power),
            score_speed=min(opt('tools_xtool_score_speed', base.score_speed), MAX_SCORE_SPEED),
            score_power_min=opt('tools_xtool_score_power_min', base.score_power_min),
            score_power_max=opt('tools_xtool_score_power_max', base.score_power_max))

    def _read_mark(self, which):
        """Mark ``which`` ('a' .. 'd') from its fields, or None when empty / invalid."""
        xe, ye, _btn = self.ui.mark_rows[which]
        try:
            return Mark(float(xe.text().replace(',', '.')), float(ye.text().replace(',', '.')))
        except ValueError:
            return None

    def _write_mark(self, which, mark):
        xe, ye, _btn = self.ui.mark_rows[which]
        if mark is None:
            xe.setText('')
            ye.setText('')
            return
        xe.setText('%.4f' % mark.x)
        ye.setText('%.4f' % mark.y)

    def _write_marks(self, reg):
        """All four mark rows from ``reg`` (rows past its marks are cleared)."""
        for i, key in enumerate(('a', 'b', 'c', 'd')):
            self._write_mark(key, reg.marks[i] if i < len(reg.marks) else None)

    def _board_centre(self):
        info = self._board_info()
        if info is None:
            return None
        b = info[1].bounds
        return (b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0

    def registration_from_ui(self):
        """Registration from the mark fields (A and B required, C and D optional; a blank
        row is skipped), mirrored about the board centre; None while A or B is missing."""
        a, b = self._read_mark('a'), self._read_mark('b')
        if a is None or b is None:
            return None
        marks = [a, b] + [m for m in (self._read_mark('c'), self._read_mark('d')) if m is not None]
        return Registration(marks, self.ui.flip_method_radio.get_value(),
                            self.ui.flip_dir_radio.get_value(), self._board_centre())

    def mark_size_from_ui(self):
        dia = self._mark_dia_or_none()
        if dia is None:
            return None
        return MarkSize(dia, self.ui.mark_ring_entry.get_value(),
                        self.ui.mark_keepout_entry.get_value())

    def on_registration_mode_changed(self, *args):
        if self._loading:
            return
        self.on_suggest_marks_async()

    def on_mark_dia_changed(self, *args):
        if self._loading:
            return
        self.draw_marks()
        self.update_export_enabled()

    def on_suggest_marks(self, *args, force=False):
        """Place the marks for the chosen placement. In manual placement only an explicit
        click (``force``) does, as a starting point."""
        info = self._board_info()
        if info is None:
            self.draw_marks()
            self.update_export_enabled(sync=True)
            return
        bounds, poly = info
        place = self.ui.mark_place_radio.get_value()
        if place == 'manual' and not force:
            # manual: the marks are the user's; only a Suggest click seeds them
            self.draw_marks()
            self.update_export_enabled(sync=True)
            return
        self._suggest_error = None
        try:
            margin = self.ui.margin_entry.get_value()
            method = self.ui.flip_method_radio.get_value()
            direction = self.ui.flip_dir_radio.get_value()
            size = self.mark_size_from_ui()
            if size is None:
                raise ValueError(_("Mark drill must be a number greater than zero."))
            centre = self._board_centre()
            if place == 'outside':
                reg = Registration.suggest(bounds, margin, method, direction, size, centre)
            else:
                copper, holes, pours = self._keepout()
                reg, warnings = Registration.suggest_inside(
                    poly, method, direction, size, copper=copper, holes=holes, pours=pours,
                    gap=self.ui.gap_entry.get_value(), centre=centre, nogo=self._nogo())
                for w in warnings:
                    self.app.inform.emit('[WARNING_NOTCL] %s' % w)
        except ValueError as err:
            # inside placement found no room for 3 marks: say so (with the size that fits),
            # keep whatever is in the fields
            self._suggest_error = str(err)
            self.app.inform.emit('[ERROR_NOTCL] %s' % str(err))
            self.draw_marks()
            self.update_export_enabled(sync=True)
            return
        except Exception as err:
            log.debug("ToolXTool.on_suggest_marks() --> %s" % str(err))
            self.draw_marks()
            self.update_export_enabled(sync=True)
            return
        self._write_marks(reg)
        self._marks_bounds = tuple(bounds)
        sp = reg.min_spacing()
        if sp is not None:
            self.app.inform.emit('%s: %.1f mm (%s-%s)' % (
                _("Marks placed - smallest distance between marks"), sp[0], sp[1], sp[2]))
        self.draw_marks()
        self.update_export_enabled(sync=True)

    def on_keepout_layers_changed(self, *args):
        """Bottom copper / drills changed: inside marks depend on them, so re-suggest those."""
        if self._loading:
            return
        if self.ui.mark_place_radio.get_value() == 'inside':
            self.on_suggest_marks_async()
        else:
            self.draw_marks()
            self.update_export_enabled()

    def _keepout_names(self):
        ui = self.ui
        return (ui.top_copper_combo.currentText(), ui.bottom_copper_combo.currentText(),
                ui.drills_combo.currentText())

    def _keepout(self, names=None, cache=None):
        """(copper [(side, geometry_mm)] without pours, drill holes geometry_mm or None,
        pours [(side, geometry_mm)]) for the registration marks. The bottom copper is not
        mirrored: the mark hole goes straight through the board.
        ``names`` / ``cache``: a snapshot taken on the GUI thread, for a worker thread."""
        names = names or self._keepout_names()
        cache = self._keepout_cache if cache is None else cache
        f = self.unit_factor
        key = names + (f,)          # units change the millimetre geometry
        if key in cache:
            return cache[key]
        result = ([], None, [])
        try:
            top = self._obj_by_name(names[0], 'gerber')
            bottom = self._obj_by_name(names[1], 'gerber')
            copper, pours = keepout_copper(tools_to_mm(top.tools, f) if top else None,
                                           tools_to_mm(bottom.tools, f) if bottom else None)
            drills = []
            exc = self._obj_by_name(names[2], 'excellon')
            if exc is not None:
                for tool in exc.tools.values():
                    pts = [Mark(p.x * f, p.y * f) for p in tool.get('drills', [])]
                    if pts:
                        drills.append((float(tool['tooldia']) * f, pts))
            result = (copper, drill_holes(drills), pours)
        except Exception as err:
            log.debug("ToolXTool._keepout() --> %s" % str(err))
        cache[key] = result
        return result

    def _nogo_names(self, legends=True):
        ui = self.ui
        names = []
        if legends:
            names += [ui.top_legend_combo.currentText(), ui.bottom_legend_combo.currentText()]
        names += [o.obj_options['name'] for o in self._objects('gerber')
                  if _NOGO_LAYER.search(o.obj_options['name'])]
        return tuple(names)

    def _nogo(self, legends=True, names=None, cache=None):
        """No-go area for marks (mm): the selected silkscreen layers (with ``legends``) plus
        every loaded courtyard / fab Gerber, each shape filled so a footprint outline blocks
        the whole footprint. None when there is none."""
        names = self._nogo_names(legends) if names is None else names
        cache = self._keepout_cache if cache is None else cache
        f = self.unit_factor
        key = ('nogo',) + tuple(names) + (f,)
        if key in cache:
            return cache[key]
        geoms = []
        for n in names:
            obj = self._obj_by_name(n, 'gerber')
            if obj is None:
                continue
            g = obj.solid_geometry
            if isinstance(g, (list, tuple)):
                g = unary_union([x for x in g if x is not None and not x.is_empty])
            if g is not None and not g.is_empty:
                geoms.append(geom_to_mm(g, f))
        try:
            result = footprint_nogo(*geoms)
        except Exception as err:
            log.debug("ToolXTool._nogo() --> %s" % str(err))
            result = None
        cache[key] = result
        return result

    # --------------------------------------------- background geometry / placement
    # The keep-out and no-go areas take seconds on a real board (hundreds of buffers), so the
    # UI never computes them: a worker fills a copy of the cache (and places the marks when
    # asked) and hands it back through marks_ready_sig.
    def _geometry_warm(self):
        f = self.unit_factor
        return (self._keepout_names() + (f,) in self._keepout_cache and
                ('nogo',) + self._nogo_names(True) + (f,) in self._keepout_cache)

    def _start_geometry_job(self, info=None, place=None):
        """Compute keep-out / no-go (and the marks, with ``place``) off the GUI thread."""
        self._suggest_token += 1
        job = {'token': self._suggest_token, 'gen': self._geo_gen, 'info': info, 'place': place,
               'keep': self._keepout_names(), 'nogo': self._nogo_names(True),
               'nogo_nl': self._nogo_names(False), 'cache': dict(self._keepout_cache)}
        self._geo_pending = True
        self.app.worker_task.emit({'fcn': self._geometry_worker, 'params': [job]})

    def _geometry_worker(self, job):
        res = {'job': job}
        try:
            cache = job['cache']
            copper, holes, pours = self._keepout(job['keep'], cache)
            nogo = self._nogo(names=job['nogo'], cache=cache)
            self._nogo(names=job['nogo_nl'], cache=cache)
            p, info = job['place'], job['info']
            if p is not None and info is not None:
                bounds, poly = info
                b = poly.bounds
                centre = ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)
                try:
                    if p['size'] is None:
                        raise ValueError(_("Mark drill must be a number greater than zero."))
                    if p['place'] == 'outside':
                        reg, warnings = Registration.suggest(
                            bounds, p['margin'], p['method'], p['direction'], p['size'], centre), []
                    else:
                        reg, warnings = Registration.suggest_inside(
                            poly, p['method'], p['direction'], p['size'], copper=copper, holes=holes,
                            pours=pours, gap=p['gap'], centre=centre, nogo=nogo)
                    res.update(reg=reg, warnings=warnings, bounds=tuple(bounds))
                except ValueError as err:
                    res['error'] = str(err)
        except Exception as err:
            log.debug("ToolXTool._geometry_worker() --> %s" % str(err))
        self.marks_ready_sig.emit(res)

    def _on_marks_ready(self, res):
        job = res['job']
        if job['gen'] == self._geo_gen:        # not computed for a board that moved since
            self._keepout_cache.update(job['cache'])
        if job['token'] != self._suggest_token:
            return                              # a newer job is on its way
        self._geo_pending = False
        self._place_pending = None
        if 'error' in res:
            self._suggest_error = res['error']
            self.app.inform.emit('[ERROR_NOTCL] %s' % res['error'])
        elif 'reg' in res:
            self._suggest_error = None
            for w in res['warnings']:
                self.app.inform.emit('[WARNING_NOTCL] %s' % w)
            self._write_marks(res['reg'])
            self._marks_bounds = res['bounds']
            sp = res['reg'].min_spacing()
            if sp is not None:
                self.app.inform.emit('%s: %.1f mm (%s-%s)' % (
                    _("Marks placed - smallest distance between marks"), sp[0], sp[1], sp[2]))
        self.draw_marks()
        self.update_export_enabled()
        if self._export_after_marks:
            self._export_after_marks = False
            if 'error' not in res:
                self._export_ready = True
                self.on_export()
            else:
                self.export_done_sig.emit({'error': res['error']})

    def on_suggest_marks_async(self, *args, force=False):
        """on_suggest_marks for UI events: the placement runs on a worker thread."""
        if self._loading:
            return
        place = self.ui.mark_place_radio.get_value()
        info = self._board_info()
        if info is None or (place == 'manual' and not force):
            self.draw_marks()
            self.update_export_enabled()
            return
        self._start_geometry_job(info, {
            'place': place, 'margin': self.ui.margin_entry.get_value(),
            'method': self.ui.flip_method_radio.get_value(), 'direction': self.ui.flip_dir_radio.get_value(),
            'size': self.mark_size_from_ui(), 'gap': self.ui.gap_entry.get_value()})
        self._place_pending = bool(force)
        self.ui.status_label.setText(_("Placing the registration marks ..."))

    def _placement_outstanding(self):
        """The marks must be placed again before an export: the board moved since they were
        placed, or a placement asked for by a UI change has not come back yet."""
        return self._marks_stale() or self._place_pending is not None

    def _clear_geometry_caches(self):
        self._board_cache.clear()
        self._keepout_cache.clear()
        self._geo_gen += 1

    def _mark_dia_or_none(self):
        try:
            dia = float(self.ui.mark_dia_combo.currentText().replace(',', '.'))
        except ValueError:
            return None
        return dia if dia > 0 else None

    def on_mark_edited(self, which):
        if self._loading:
            return
        self._apply_pin_constraint(which)
        self.draw_marks()
        self.update_export_enabled()

    def _apply_pin_constraint(self, which):
        """Pin jig: marks A and B sit on the flip line (the board centre line), where the pins
        go; an edited A or B is projected onto it. C and D are free."""
        if self.ui.flip_method_radio.get_value() != 'pin' or which not in ('a', 'b'):
            return
        m, centre = self._read_mark(which), self._board_centre()
        if m is None or centre is None:
            return
        reg = Registration([m, m], 'pin', self.ui.flip_dir_radio.get_value(), centre)
        new = reg.constrain(m)
        if abs(new.x - m.x) > 1e-9 or abs(new.y - m.y) > 1e-9:
            self._write_mark(which, new)
            self.app.inform.emit('[WARNING_NOTCL] %s %s %s' % (
                _("Pin jig: mark"), which.upper(), _("was moved onto the flip line.")))

    # ------------------------------------------------------------- board info
    def _board_info(self):
        """(bounds_mm, board_polygon_mm) from the outline, else the top copper; None if neither."""
        f = self.unit_factor
        outline = self._obj_by_name(self.ui.outline_combo.currentText(), 'gerber')
        top = self._obj_by_name(self.ui.top_copper_combo.currentText(), 'gerber')
        key = (outline.obj_options['name'] if outline else None, top.obj_options['name'] if top else None)
        if key in self._board_cache:
            return self._board_cache[key]

        result = None
        try:
            if outline is not None:
                geom = self._outline_geometry(outline)
                if geom is not None and not geom.is_empty:
                    poly = outline_polygon(geom)
                    bounds = tuple(geom.bounds)
                    if poly is None or poly.is_empty:
                        poly = box(*bounds)
                    result = (bounds, poly)
            if result is None and top is not None:
                b = top.bounds()
                bounds = (b[0] * f, b[1] * f, b[2] * f, b[3] * f)
                result = (bounds, box(*bounds))
        except Exception as err:
            log.debug("ToolXTool._board_info() --> %s" % str(err))
            result = None
        self._board_cache[key] = result
        return result

    def _outline_geometry(self, obj):
        """Outline follow geometry in millimetres as a single shapely geometry."""
        geoms = obj.follow_geometry
        if not isinstance(geoms, (list, tuple)):
            geoms = [geoms]
        flat = []
        for g in geoms:
            flat.extend(getattr(g, 'geoms', [g]))
        flat = [g for g in flat if g is not None and not g.is_empty]
        if not flat:
            return None
        return geom_to_mm(unary_union(flat), self.unit_factor)

    def board_input_from_ui(self):
        """BoardInput (millimetres) for the selected layers; used by the exporters."""
        f = self.unit_factor
        ui = self.ui

        def gerber(combo):
            return self._obj_by_name(combo.currentText(), 'gerber')

        def solid(obj):
            if obj is None:
                return None
            geom = obj.solid_geometry
            if isinstance(geom, (list, tuple)):
                geom = unary_union([g for g in geom if g is not None and not g.is_empty])
            return geom_to_mm(geom, f)

        top, bottom = gerber(ui.top_copper_combo), gerber(ui.bottom_copper_combo)
        outline = gerber(ui.outline_combo)
        drills = []
        exc = self._obj_by_name(ui.drills_combo.currentText(), 'excellon')
        if exc is not None:
            for tool in exc.tools.values():
                pts = [Mark(p.x * f, p.y * f) for p in tool.get('drills', [])]
                if pts:
                    drills.append((float(tool['tooldia']) * f, pts))
        return BoardInput(
            name=ui.name_entry.text().strip(),
            top_copper=tools_to_mm(top.tools, f) if top else None,
            bottom_copper=tools_to_mm(bottom.tools, f) if bottom else None,
            top_legend=solid(gerber(ui.top_legend_combo)),
            bottom_legend=solid(gerber(ui.bottom_legend_combo)),
            top_mask=solid(gerber(ui.top_mask_combo)),
            bottom_mask=solid(gerber(ui.bottom_mask_combo)),
            top_paste=solid(gerber(ui.top_paste_combo)),
            bottom_paste=solid(gerber(ui.bottom_paste_combo)),
            mark_nogo=self._nogo(legends=False),
            outline=self._outline_geometry(outline) if outline else None,
            drills=drills)

    # --------------------------------------------------------------- validation
    def settings_problems(self):
        """(severity, message) problems of the laser/mark settings alone (all that the test
        patterns need), plus the XToolSettings (None when unreadable)."""
        problems = []
        try:
            settings = self.settings_from_ui()
            problems += settings.validate()
        except ValueError as err:
            settings = None
            problems.append(('error', str(err)))
        return problems, settings

    @staticmethod
    def pp_pause_warning(pp):
        """Warning text when preprocessor ``pp`` has no reliable M0 pause, else None."""
        kind = pp_pause_kind(pp)
        if kind == 'warn':
            return _("Preprocessor '%s' may not pause on M0: check that the alignment stops "
                     "work on your machine.") % pp
        if kind == 'dwell':
            return _("Preprocessor '%s' has no M0: the alignment stops are long dwells.") % pp
        return None

    def collect_problems(self, sync=True):
        """All (severity, message) problems plus the Registration (None if marks incomplete).
        With ``sync`` False the keep-out check waits for the worker instead of computing here."""
        problems, settings = self.settings_problems()

        if self._obj_by_name(self.ui.top_copper_combo.currentText(), 'gerber') is None:
            problems.append(('error', _("Select the top copper layer.")))
        if not self.ui.name_entry.text().strip():
            problems.append(('error', _("Enter a board name.")))

        reg = self.registration_from_ui()
        if reg is None:
            problems.append(('error', self._suggest_error or
                             _("Set the registration marks (at least A and B; use 3 or 4).")))
        else:
            info = self._board_info()
            size = self.mark_size_from_ui()
            if info is not None and size is not None and not sync and not self._geometry_warm():
                problems.append(('error', _("Checking the marks against the board ...")))
                if not self._geo_pending:
                    self._start_geometry_job()
            elif info is not None and size is not None:
                copper, holes, pours = self._keepout()
                has_outline = self._obj_by_name(self.ui.outline_combo.currentText(), 'gerber') is not None
                place = self.ui.mark_place_radio.get_value()
                problems += reg.validate(info[1], size, copper=copper, holes=holes, pours=pours,
                                         require_inside=(place != 'outside') if has_outline else None,
                                         gap=self.ui.gap_entry.get_value(), nogo=self._nogo())

        exc = self._obj_by_name(self.ui.drills_combo.currentText(), 'excellon')
        if exc is not None:
            n_slots = sum(len(t.get('slots', []) or []) for t in exc.tools.values())
            if n_slots:
                problems.append(('warning', _("The drill file has %d slot(s): slots are NOT exported, "
                                              "only round holes.") % n_slots))
        pp_warn = self.pp_pause_warning(self.ui.pp_combo.get_value())
        if pp_warn:
            problems.append(('warning', pp_warn))
        return problems, reg

    def update_export_enabled(self, *args, sync=False):
        if self._loading:
            return
        problems, reg = self.collect_problems(sync=sync)
        errors = [m for s, m in problems if s == 'error']
        warnings = [m for s, m in problems if s != 'error']

        parts = []
        for m in errors:
            parts.append('<span style="color:%s">&#10007; %s</span>' % (_RED, m))
        for m in warnings:
            parts.append('<span style="color:%s">&#9888; %s</span>' % (_AMBER, m))
        if not errors and reg is not None:
            kind, v = reg.flip_axis()
            sp = reg.min_spacing()
            parts.append('<span style="color:%s">&#10003; %d %s %s = %.2f mm%s</span>' % (
                _GREEN, len(reg.marks), _("marks set - flip line"), kind, v,
                (' - %s %.1f mm' % (_("smallest spacing"), sp[0])) if sp else ''))
        self.ui.status_label.setText('<br>'.join(parts))

        ok = not errors
        # the test patterns need no board: only the laser/mark settings must be valid
        tests_ok = not [m for sev, m in self.settings_problems()[0] if sev == 'error']
        self.ui.export_button.setEnabled(ok and not self._busy)
        self.ui.export_tests_button.setEnabled(tests_ok and not self._busy)
        return ok

    # ------------------------------------------------------------------ drawing
    def draw_marks(self):
        try:
            self._draw_marks()
        except Exception as err:
            log.error("ToolXTool.draw_marks() --> %s" % str(err))

    def _draw_marks(self):
        """Ring + cross for both marks and the flip line, on app.tool_shapes (both backends)."""
        shapes = self.app.tool_shapes
        if shapes is None:
            return
        reg = self.registration_from_ui()
        if reg is None or not self.isVisible():
            self._clear_marks()
            return
        size = self.mark_size_from_ui()
        if size is None:
            self._clear_marks()
            return
        dia = size.drill

        f = self.unit_factor
        shapes.clear(update=True)
        tol = 0.01
        for name, m in reg.named():
            burn, segs = mark_draw_shapes(m, tuple(size), f)
            # hole disc + keep-out annulus (burned); the copper ring between them shows through
            for poly in burn:
                shapes.add(shape=poly, layer=0, tolerance=tol, color='#FF00FFFF',
                           face_color='#FF00FFAF', visible=True)
            for seg in segs:
                shapes.add(shape=seg, layer=0, tolerance=tol, color='#FFD700FF', visible=True)
            # its letter (canvas only, never in the laser files)
            for poly in mark_label_shapes(name, m, size.outer, reg.rotation_centre(), f):
                shapes.add(shape=poly, layer=0, tolerance=tol, color='#FFD700FF',
                           face_color='#FFD700FF', visible=True)

        kind, v = reg.flip_axis()
        xs = [m.x for m in reg.marks]
        ys = [m.y for m in reg.marks]
        info = self._board_info()
        if info is not None:
            xs += [info[0][0], info[0][2]]
            ys += [info[0][1], info[0][3]]
        pad = max(dia, 2.0)
        if kind == 'x':
            line = LineString([(v / f, (min(ys) - pad) / f), (v / f, (max(ys) + pad) / f)])
        else:
            line = LineString([((min(xs) - pad) / f, v / f), ((max(xs) + pad) / f, v / f)])
        shapes.add(shape=line, layer=0, tolerance=tol, color='#00B0FFFF', visible=True)
        shapes.redraw()
        self._drawn = True

    def _clear_marks(self):
        if self._drawn and self.app.tool_shapes is not None:
            try:
                self.app.tool_shapes.clear(update=True)
            except Exception as err:
                log.debug("ToolXTool._clear_marks() --> %s" % str(err))
        self._drawn = False

    # ------------------------------------------------------------ canvas picking
    def on_pick_mark(self, which):
        """Click on the canvas to set mark ``which`` ('a' .. 'd')."""
        if which not in ('a', 'b', 'c', 'd'):
            return
        if self._pick_connected:
            self.on_pick_exit(cancelled=True)

        self._pick_which = which
        self.canvas = self.app.plotcanvas
        self.app.ui.notebook.setDisabled(True)
        self.app.call_source = "xtool_tool"
        self._pick_connected = True

        self.app.inform.emit('%s %s. %s' % (_("Click on the canvas to place mark"), which.upper(),
                                           _("Right click to cancel.")))
        self.mr = self.canvas.graph_event_connect('mouse_release', self.on_mouse_click_release)
        if self.app.use_3d_engine:
            self.canvas.graph_event_disconnect('mouse_release', self.app.on_mouse_click_release_over_plot)
        else:
            self.canvas.graph_event_disconnect(self.app.mr)

    def on_mouse_click_release(self, event):
        if self.app.use_3d_engine:
            event_pos = event.pos
            right_button = 2
            dragging = self.app.event_is_dragging
        else:
            event_pos = (event.xdata, event.ydata)
            right_button = 3
            dragging = self.app.ui.popMenu.mouse_is_panning

        if event.button == 1:
            pos_canvas = self.canvas.translate_coords(event_pos)
            if pos_canvas[0] is None or pos_canvas[1] is None:
                return
            if self.app.grid_status():
                try:
                    pos_canvas = self.app.geo_editor.snap(pos_canvas[0], pos_canvas[1])
                except TypeError:
                    return
            f = self.unit_factor
            which = self._pick_which
            self.on_pick_exit()
            self.set_mark(which, Mark(pos_canvas[0] * f, pos_canvas[1] * f))
            self.app.inform.emit('[success] %s %s.' % (_("Mark set"), which.upper()))
        elif event.button == right_button and dragging is False:
            self.on_pick_exit(cancelled=True)

    def set_mark(self, which, mark):
        """Set a mark programmatically (canvas pick or tests), with the pin-mode constraint."""
        self._write_mark(which, Mark(*mark))
        self._apply_pin_constraint(which)
        self.draw_marks()
        self.update_export_enabled()

    def on_pick_exit(self, cancelled=False):
        self.app.call_source = "app"
        self.app.ui.notebook.setDisabled(False)
        self.disconnect_events()
        self._pick_which = None
        if cancelled:
            self.app.inform.emit('[WARNING_NOTCL] %s' % _("Cancelled by user request."))

    def disconnect_events(self):
        if not self._pick_connected:
            return
        self._pick_connected = False
        try:
            self.app.mr = self.canvas.graph_event_connect('mouse_release',
                                                          self.app.on_mouse_click_release_over_plot)
            if self.app.use_3d_engine:
                self.canvas.graph_event_disconnect('mouse_release', self.on_mouse_click_release)
            else:
                self.canvas.graph_event_disconnect(self.mr)
        except Exception as err:
            log.debug("ToolXTool.disconnect_events() --> %s" % str(err))

    # --------------------------------------------------------------- misc / exit
    def on_choose_out_dir(self):
        start = self.ui.out_dir_entry.get_value() or self.app.options.get('global_last_folder') or ''
        path = QtWidgets.QFileDialog.getExistingDirectory(self, _("Choose the output folder"), start)
        if path:
            self.ui.out_dir_entry.set_value(path)
            self.app.options['tools_xtool_out_dir'] = path      # remembered for the next session
            self._update_out_dir_tip()

    def on_plugin_cleanup(self):
        self._teardown()

    def _teardown(self):
        if self._pick_connected:
            self.on_pick_exit(cancelled=True)
        self._clear_marks()

    def hideEvent(self, event):
        # another plugin replaced us in the Plugin tab, or the tab was closed/switched
        try:
            self._teardown()
        except Exception as err:
            log.debug("ToolXTool.hideEvent() --> %s" % str(err))
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._loading and self.registration_from_ui() is not None:
            QtCore.QTimer.singleShot(0, self.draw_marks)

    # ------------------------------------------------------------------ export
    def _out_root(self):
        """Absolute output folder; a relative entry (e.g. 'xtool-out') is relative to the
        folder of the saved project file."""
        out = str(self.ui.out_dir_entry.get_value() or '').strip()
        if not out:
            raise ValueError(_("Choose an output folder."))
        if not os.path.isabs(os.path.expanduser(out)) and not self.app.project_filename:
            raise ValueError(_('"%s" is relative to the project folder: save the project first, '
                               'or enter a full path.') % out)
        return resolve_out_dir(out, self.app.project_filename)

    def on_out_dir_edited(self):
        """Remember a typed folder (a relative one too) for the next session and show where
        it resolves to."""
        out = str(self.ui.out_dir_entry.get_value() or '').strip()
        self.app.options['tools_xtool_out_dir'] = out
        self._update_out_dir_tip()

    def _update_out_dir_tip(self):
        tip = _("Output folder. A relative name such as 'xtool-out' is created in the folder of "
                "the saved project file.")
        try:
            tip += '\n%s: %s' % (_("Writes to"), self._out_root())
        except ValueError as err:
            tip += '\n%s' % str(err)
        self.ui.out_dir_entry.setToolTip(tip)

    def _marks_stale(self):
        """Automatic marks placed for a board that has moved since."""
        if self.ui.mark_place_radio.get_value() == 'manual':
            return False
        info = self._board_info()
        placed_on = getattr(self, '_marks_bounds', None)
        return info is not None and placed_on is not None and \
            any(abs(a - b) > 1e-6 for a, b in zip(info[0], placed_on))

    def collect_export_job(self, fresh=False):
        """Read everything the export needs from the UI into plain data (GUI thread only).
        Raises ValueError with a user message on blocking problems. ``fresh``: the caches were
        just rebuilt for this export."""
        # the caches are keyed by layer name, so a moved board would still read its old place
        if not fresh:
            self._clear_geometry_caches()
        # automatic placement follows the board when it moved (Move to Origin, offset)
        # since the marks were placed
        if self._placement_outstanding():
            # synchronous export: place now; a placement still on a worker is dropped
            force = bool(self._place_pending)
            self._suggest_token += 1
            self._geo_pending = False
            self._place_pending = None
            self.on_suggest_marks(force=force)
        problems, reg = self.collect_problems()
        errors = [m for sev, m in problems if sev == 'error']
        if errors:
            raise ValueError(errors[0])
        ui = self.ui
        f = to_mm_factor(self.app.app_units)
        return {
            'input': self.board_input_from_ui(),
            'settings': self.settings_from_ui(),
            'reg': reg,
            'version': str(self.app.version),
            'out_root': self._out_root(),
            'warnings': [m for sev, m in problems if sev != 'error'],
            'pp': ui.pp_combo.get_value(),
            'drill_z': ui.drill_z_entry.get_value(),
            'drill_feed': ui.drill_feed_entry.get_value(),
            'spindle': int(ui.spindle_entry.get_value()),
            'outline_z': ui.outline_z_entry.get_value(),
            'outline_dpp': ui.outline_dpp_entry.get_value(),
            'outline_feed': ui.outline_feed_entry.get_value(),
            'outline_tooldia': ui.outline_tooldia_entry.get_value(),
            'safe_z': float(self.app.options['tools_xtool_safe_z']),
            # FlatCAM's drilling/milling options are in app units; the CNC files are in mm
            'toolchange_z': float(self.app.options['tools_drill_toolchangez']) * f,
            'drill_rapid': float(self.app.options['tools_drill_feedrate_rapid']) * f,
            'mill_rapid': float(self.app.options['tools_mill_feedrate_rapid']) * f,
            'prepend': str(self.app.options.get('cncjob_prepend', '') or ''),
            'has_drills': self._obj_by_name(ui.drills_combo.currentText(), 'excellon') is not None,
        }

    def on_export(self):
        if self._busy:
            self.app.inform.emit('[WARNING_NOTCL] %s' % _("An xTool export is already running."))
            return
        if not self._export_ready:
            # fresh keep-out (and marks, when the board moved) are computed on a worker first;
            # the export continues from _on_marks_ready
            self._clear_geometry_caches()
            self._export_after_marks = True
            self.app.inform.emit(_("Preparing the xTool job ..."))
            if self._placement_outstanding():
                # a new job supersedes any placement still running, so it places again
                self.on_suggest_marks_async(force=bool(self._place_pending))
            else:
                self._start_geometry_job()
            return
        self._export_ready = False
        try:
            job = self.collect_export_job(fresh=True)
        except ValueError as err:
            self.app.inform.emit('[ERROR_NOTCL] %s' % str(err))
            self.export_done_sig.emit({'error': str(err)})
            return
        self.app.inform.emit(_("Exporting the xTool job ..."))
        self._set_busy(True)
        self.app.worker_task.emit({'fcn': self._export_worker, 'params': [job]})

    def _set_busy(self, busy):
        """Export buttons off while an export runs (edits meanwhile cannot re-enable them);
        afterwards back to the validation state."""
        self._busy = bool(busy)
        if busy:
            self.ui.export_button.setEnabled(False)
            self.ui.export_tests_button.setEnabled(False)
        else:
            self.update_export_enabled()

    def _export_worker(self, job):
        """Worker thread: SVGs + job.txt (pure geometry and file IO), then hand the CNC part
        back to the GUI thread through a queued signal (the Tcl interpreter and the object
        collection must only be used from the GUI thread)."""
        with self.app.proc_container.new('%s ...' % _("Exporting")):
            try:
                folder, result = self._export_files(job)
            except Exception as err:
                log.error("ToolXTool._export_worker() --> %s" % str(err))
                self.app.inform.emit('[ERROR_NOTCL] %s: %s' % (_("xTool export failed"), str(err)))
                self.export_failed_sig.emit()
                return
        self.cnc_phase_sig.emit(job, folder, result)

    def _on_cnc_phase(self, job, folder, result):
        self._finish_export(job, folder, result)

    def _export_sync(self, job=None):
        """The whole export on the calling (GUI) thread. Returns a summary dict, or None."""
        try:
            if job is None:
                job = self.collect_export_job()
            folder, result = self._export_files(job)
        except Exception as err:
            self.app.inform.emit('[ERROR_NOTCL] %s: %s' % (_("xTool export failed"), str(err)))
            return None
        return self._finish_export(job, folder, result)

    def _finish_export(self, job, folder, result):
        try:
            cnc_warnings, written, cnc_error = self._export_cnc(job, folder)
        finally:
            self._set_busy(False)
        warnings = []
        for w in list(job['warnings']) + list(result.warnings) + cnc_warnings:
            if w not in warnings:
                warnings.append(w)
        if cnc_error:
            self.app.inform.emit('[ERROR_NOTCL] %s: %s. %s: %s' % (
                _("CNC export failed, NO G-Code / drill file was written (the SVGs and job.txt are in"),
                folder + ')', _("Reason"), cnc_error))
        elif warnings:
            self.app.inform.emit('[WARNING] %s: %s  |  %s' % (_("xTool job exported to"), folder,
                                                               '  |  '.join(warnings)))
        else:
            self.app.inform.emit('[success] %s: %s' % (_("xTool job exported to"), folder))
        done = {'folder': folder, 'files': sorted(list(result.files) + written), 'warnings': warnings,
                'cnc_error': cnc_error}
        self.export_done_sig.emit(done)
        return done

    @staticmethod
    def _write_text(path, text):
        """Write a text file, or ``bytes`` as they are (the PDF laser sheet)."""
        if isinstance(text, (bytes, bytearray)):
            with open(path, 'wb') as fh:
                fh.write(text)
            return
        with open(path, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(text)

    @staticmethod
    def _remove_board_files(folder, board):
        """Remove every file this export can write for ``board`` (SVGs, notes, G-Code, .drl).
        Returns the names that could not be removed."""
        left = []
        for sfx in KNOWN_SUFFIXES:
            name = '%s_%s' % (board, sfx)
            path = os.path.join(folder, name)
            if os.path.lexists(path):
                try:
                    os.remove(path)
                except OSError as err:
                    log.warning("ToolXTool could not remove %s: %s" % (path, str(err)))
                    left.append(name)
        return left

    def _export_files(self, job):
        """Build the SVGs/notes and write them to <out>/<board>/. Thread-safe (no Qt).
        Returns (folder, JobResult); raises ValueError / RuntimeError with a user message.

        Every file of this board from an earlier export (the G-Code and .drl included) is
        removed BEFORE anything is written, so a failure part way can never leave new SVGs next
        to old ones or old G-Code made for different marks. The CNC phase writes the G-Code
        afterwards and removes it again if it fails."""
        inp = job['input']
        try:
            result = build_job(inp, job['settings'], job['reg'], job['version'])
        except ValueError as err:
            raise ValueError('%s (%s)' % (str(err), _("nothing was written, existing files are unchanged")))
        board = sanitise_name(inp.name)
        folder = os.path.join(job['out_root'], board)
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as err:
            raise RuntimeError('%s (%s)' % (str(err), _("nothing was written")))
        left = self._remove_board_files(folder, board)
        if left:
            raise RuntimeError('%s %s: %s. %s' % (
                _("Could not remove the old job files in"), folder, ', '.join(left),
                _("Nothing new was written; the files listed belong to an earlier export and may not "
                  "match each other.")))
        try:
            for name, text in result.files.items():
                self._write_text(os.path.join(folder, name), text)
        except OSError as err:
            left = self._remove_board_files(folder, board)
            msg = '%s. %s %s' % (str(err), _("NO valid job files are in"), folder)
            if left:
                msg += ' (%s: %s)' % (_("could not remove, do NOT use"), ', '.join(left))
            else:
                msg += ' (%s)' % _("all files of this board were removed")
            raise RuntimeError(msg)
        return folder, result

    # ------------------------------------------------------------- CNC export
    @contextmanager
    def _mm_units(self):
        """The CNC files are always millimetres. In an inch project the app is switched to MM
        for the (synchronous, GUI-thread) CNC generation, so the mm temp objects are not
        converted and the preprocessors emit G21. The length/feed fallback options the Tcl
        commands read (_UNIT_OPTION_KEYS) are scaled to mm for that time; all restored afterwards."""
        app = self.app
        if str(app.app_units).upper() == 'MM':
            yield
            return
        opts = getattr(app.options, 'options', app.options)
        prev_opt = opts['units']
        prev_app = app.app_units
        prev_io = getattr(app.f_handlers, 'app_units', None)
        f = to_mm_factor(prev_opt)
        saved = {}
        # bypass the change callback (no preferences-form update, nothing persisted)
        dict.__setitem__(opts, 'units', 'MM')
        app.app_units = 'MM'
        app.f_handlers.app_units = 'MM'
        for k in _UNIT_OPTION_KEYS:
            v = opts.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                saved[k] = v
                dict.__setitem__(opts, k, v * f)
        try:
            yield
        finally:
            dict.__setitem__(opts, 'units', prev_opt)
            app.app_units = prev_app
            if prev_io is not None:
                app.f_handlers.app_units = prev_io
            for k, v in saved.items():
                dict.__setitem__(opts, k, v)

    def _delete_temp(self, names):
        for name in names:
            try:
                if self.app.collection.get_by_name(name) is not None:
                    self.app.collection.delete_by_name(name, select_project=False)
            except Exception as err:
                log.debug("ToolXTool._delete_temp() %s --> %s" % (name, str(err)))

    def _tcl(self, cmd):
        res = self.app.shell.tcl.eval(cmd)
        if is_failure_result(res):
            raise RuntimeError('%s -> %s' % (cmd.split(' ')[0], res))
        return res

    def _new_excellon(self, name, tools, travel_z):
        for t in tools.values():
            # per-tool data the drilling code reads (mm, no Z offset)
            t['data'] = {'tools_drill_travelz': travel_z, 'tools_drill_offset': 0.0}

        def init(exc_obj, app_obj):
            exc_obj.units = 'MM'
            exc_obj.tools = tools
            exc_obj.create_geometry()

        ret = self.app.app_obj.new_object('excellon', name, init, plot=False, autoselected=False)
        if ret == 'fail' or self.app.collection.get_by_name(name) is None:
            raise RuntimeError(_("Could not create the temporary Excellon object."))
        return ret

    def _new_geometry(self, name, lines, tooldia):
        def init(geo_obj, app_obj):
            geo_obj.units = 'MM'
            geo_obj.multigeo = False
            geo_obj.solid_geometry = list(lines)
            geo_obj.obj_options['tools_mill_tooldia'] = tooldia

        ret = self.app.app_obj.new_object('geometry', name, init, plot=False, autoselected=False)
        if ret == 'fail' or self.app.collection.get_by_name(name) is None:
            raise RuntimeError(_("Could not create the temporary Geometry object."))
        return ret

    def _write_gcode(self, cnc_name, path, preamble):
        cnc = self.app.collection.get_by_name(cnc_name)
        if cnc is None:
            raise RuntimeError('%s: %s' % (_("No CNC job was generated"), cnc_name))
        if cnc.export_gcode(path, preamble=preamble, to_file=True) == 'fail' or not os.path.isfile(path):
            raise RuntimeError('%s: %s' % (_("Could not write"), path))

    def _write_drl(self, exc_obj, name, path):
        """Excellon copy through the app's exporter, always metric like the G-Code."""
        opts = getattr(self.app.options, 'options', self.app.options)
        # metric + decimal-point coordinates: the fixed-digit format overflows above 99 mm
        forced = {'excellon_exp_units': 'METRIC', 'excellon_exp_format': 'dec'}
        prev = {k: opts[k] for k in forced}
        for k, v in forced.items():
            dict.__setitem__(opts, k, v)     # bypass the change callback
        try:
            text = self.app.f_handlers.export_excellon(obj_name=name, filename=None, local_use=exc_obj,
                                                       use_thread=False)
        finally:
            for k, v in prev.items():
                dict.__setitem__(opts, k, v)
        if not text or text == 'fail':
            raise RuntimeError('%s: %s' % (_("Could not write"), path))
        # the exporter writes tool diameters with 2 decimals (3.175 -> 3.17): restore the precision
        dias = {str(k): float(t['tooldia']) for k, t in exc_obj.tools.items()}

        def fix(m):
            d = dias.get(m.group(1))
            return m.group(0) if d is None else 'T%sF00S00C%.4f' % (m.group(1), d)

        text = re.sub(r'^T(\d+)F00S00C[0-9.]+$', fix, text, flags=re.MULTILINE)
        with open(path, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(text)

    def _export_cnc(self, job, folder):
        """Drill + outline G-Code and the Excellon copy, through FlatCAM's own objects and Tcl
        commands. GUI thread only. Returns (warnings, written file names, error or None).
        Old CNC files are removed first and every CNC file is removed again on failure, so the
        folder never holds G-Code made for different marks than the SVGs."""
        warnings, written, error = [], [], None
        inp, reg, s = job['input'], job['reg'], job['settings']
        board = sanitise_name(inp.name)
        pp = job['pp']
        pp_warn = self.pp_pause_warning(pp)
        if pp_warn:
            warnings.append(pp_warn)
        preamble = pause_preamble(reg, job['safe_z'], pp)
        if job.get('prepend', '').strip():
            # export_gcode() drops the user's prepend snippet when a preamble is given
            preamble += job['prepend'].rstrip('\n') + '\n'
        offset = (-reg.a.x, -reg.a.y)

        def out(sfx):
            return os.path.join(folder, '%s_%s' % (board, sfx))

        tmp = TMP_PREFIX + board
        names = {k: '%s_%s' % (tmp, k) for k in ('marks_exc', 'marks_cnc', 'drill_exc', 'drill_cnc',
                                                  'outline_geo', 'outline_cnc')}
        was_dirty = self.app.should_we_save
        self._delete_temp(names.values())       # leftovers of an aborted run
        if not job['has_drills']:
            warnings.append(_("No drill file selected: the drill files contain only the marks."))
        cnc_targets = [out(sfx) for sfx in (SUFFIX_MARKS_DRILL, SUFFIX_DRILL, SUFFIX_DRILL_DRL, SUFFIX_OUTLINE)]

        def remove_targets():
            for t in cnc_targets:
                if os.path.exists(t):
                    os.remove(t)

        # -dpp = full depth: one plunge per hole, whatever the app's multi-depth preference is.
        # -order none: drill the tools in Excellon order (tool 1 = the marks first, spec). With the
        # default diameter sort the end code was attached to the (largest) mark tool, which the
        # exporter still writes first -> spindle stop / end move in the middle of the file.
        drill_opts = ('-drillz %.4f -dpp %.4f -travelz %.4f -feedrate_z %.4f -feedrate_rapid %.4f '
                      '-spindlespeed %d -toolchangez %.4f -toolchangexy 0,0 -startz %.4f -endz %.4f '
                      '-endxy 0,0 -order none -pp %s' % (
                          job['drill_z'], max(abs(job['drill_z']), 0.01), job['safe_z'], job['drill_feed'],
                          job['drill_rapid'], job['spindle'], job['toolchange_z'], job['safe_z'],
                          job['safe_z'], pp))
        try:
            remove_targets()
            with self._mm_units():
                # marks only (drilled before etching)
                self._new_excellon(names['marks_exc'], marks_excellon_tools(
                    reg, s.mark_dia, inp.drills, offset, marks_only=True), job['safe_z'])
                self._tcl('drillcncjob %s %s -outname %s' % (names['marks_exc'], drill_opts,
                                                             names['marks_cnc']))
                self._write_gcode(names['marks_cnc'], out(SUFFIX_MARKS_DRILL), preamble)
                written.append(os.path.basename(out(SUFFIX_MARKS_DRILL)))

                # marks + board drills, plus the Excellon copy
                exc = self._new_excellon(names['drill_exc'], marks_excellon_tools(
                    reg, s.mark_dia, inp.drills, offset), job['safe_z'])
                self._tcl('drillcncjob %s %s -outname %s' % (names['drill_exc'], drill_opts,
                                                             names['drill_cnc']))
                self._write_gcode(names['drill_cnc'], out(SUFFIX_DRILL), preamble)
                written.append(os.path.basename(out(SUFFIX_DRILL)))
                self._write_drl(exc, names['drill_exc'], out(SUFFIX_DRILL_DRL))
                written.append(os.path.basename(out(SUFFIX_DRILL_DRL)))

                # outline score
                lines, warn = outline_cut_path(inp.outline, job['outline_tooldia'], offset)
                if warn:
                    warnings.append(warn)
                if not lines:
                    warnings.append(_("No outline selected: the outline G-Code was not written."))
                else:
                    self._new_geometry(names['outline_geo'], lines, job['outline_tooldia'])
                    # plunge (feedrate_z) uses the panel's drill feed: the machine's Z feed
                    self._tcl('cncjob %s -dia %.4f -z_cut %.4f -dpp %.4f -feedrate %.4f -feedrate_z %.4f '
                              '-feedrate_rapid %.4f -z_move %.4f -spindlespeed %d -startz %.4f -endz %.4f '
                              '-endxy 0,0 -pp %s -outname %s' % (
                                  names['outline_geo'], job['outline_tooldia'], job['outline_z'],
                                  job['outline_dpp'], job['outline_feed'], job['drill_feed'],
                                  job['mill_rapid'], job['safe_z'], job['spindle'],
                                  job['safe_z'], job['safe_z'], pp, names['outline_cnc']))
                    self._write_gcode(names['outline_cnc'], out(SUFFIX_OUTLINE), preamble)
                    written.append(os.path.basename(out(SUFFIX_OUTLINE)))
        except Exception as err:
            log.error("ToolXTool._export_cnc() --> %s" % str(err))
            error = str(err) or err.__class__.__name__
            written = []
            try:
                remove_targets()
            except OSError as rm_err:
                error += ' (%s: %s)' % (_("could not remove old CNC files"), str(rm_err))
        finally:
            self._delete_temp(names.values())
            self.app.should_we_save = was_dirty   # temp objects do not dirty the project
        return warnings, written, error

    def on_export_tests(self):
        if self._busy:
            self.app.inform.emit('[WARNING_NOTCL] %s' % _("An xTool export is already running."))
            return None
        try:
            problems, settings = self.settings_problems()
            errors = [m for sev, m in problems if sev == 'error']
            if errors:
                raise ValueError(errors[0])
            folder = os.path.join(self._out_root(), TESTS_FOLDER)
            os.makedirs(folder, exist_ok=True)
            for name, text in build_test_patterns(settings).items():
                with open(os.path.join(folder, name), 'w', encoding='utf-8', newline='\n') as fh:
                    fh.write(text)
        except (ValueError, OSError) as err:
            self.app.inform.emit('[ERROR_NOTCL] %s: %s' % (_("Test pattern export failed"), str(err)))
            return None
        self.app.inform.emit('[success] %s: %s' % (_("Test patterns exported to"), folder))
        return folder


class XToolUI:

    pluginName = _("xTool Job")

    def __init__(self, layout, app):
        self.app = app
        self.decimals = self.app.decimals
        self.layout = layout

        self.tools_frame = QtWidgets.QFrame()
        self.tools_frame.setContentsMargins(0, 0, 0, 0)
        self.layout.addWidget(self.tools_frame)
        self.tools_box = QtWidgets.QVBoxLayout()
        self.tools_box.setContentsMargins(0, 0, 0, 0)
        self.tools_frame.setLayout(self.tools_box)

        title = FCLabel("%s" % self.pluginName, size=16, bold=True)
        title.setToolTip(_("Export a single or double sided PCB job for the xTool laser."))
        self.tools_box.addWidget(title)

        def section(text, tip):
            lbl = FCLabel(text, color='darkorange', bold=True)
            lbl.setToolTip(tip)
            self.tools_box.addWidget(lbl)
            frame = FCFrame()
            self.tools_box.addWidget(frame)
            grid = GLay(v_spacing=5, h_spacing=3)
            frame.setLayout(grid)
            return grid

        def spin(lo, hi, step, prec=4):
            w = FCDoubleSpinner()
            w.set_precision(prec)
            w.set_range(lo, hi)
            w.set_step(step)
            return w

        # ---------------------------------------------------------------- board + layers
        grid = section(_("Layers"), _("The Gerber/Excellon objects that make up the board."))
        row = 0
        grid.addWidget(FCLabel('%s:' % _("Board name")), row, 0)
        self.name_entry = FCEntry()
        grid.addWidget(self.name_entry, row, 1)
        row += 1

        def combo_row(label, tip):
            nonlocal row
            lbl = FCLabel('%s:' % label)
            lbl.setToolTip(tip)
            combo = FCComboBox()
            combo.setToolTip(tip)
            grid.addWidget(lbl, row, 0)
            grid.addWidget(combo, row, 1)
            row += 1
            return combo

        self.top_copper_combo = combo_row(_("Top copper"), _("Required. The copper layer burned on the top side."))
        self.bottom_copper_combo = combo_row(_("Bottom copper"),
                                             _("Optional. When set, the job is double sided."))
        self.top_legend_combo = combo_row(_("Top legend"), _("Optional. Silkscreen of the top side."))
        self.bottom_legend_combo = combo_row(_("Bottom legend"), _("Optional. Silkscreen of the bottom side."))
        mask_tip = _("Optional. Exported as a mask removal SVG: after etching and applying solder\n"
                     "mask, engrave it to burn the mask off the pads. Mask = every pad opening\n"
                     "(through-hole too); Paste = SMD pads only.")
        self.top_mask_combo = combo_row(_("Top mask"), mask_tip)
        self.bottom_mask_combo = combo_row(_("Bottom mask"), mask_tip)
        self.top_paste_combo = combo_row(_("Top paste"), mask_tip)
        self.bottom_paste_combo = combo_row(_("Bottom paste"), mask_tip)
        self.outline_combo = combo_row(_("Outline"), _("Optional. Board outline (Edge Cuts)."))
        self.drills_combo = combo_row(_("Drills"), _("Optional. Excellon drill file."))
        self.refresh_button = FCButton(_("Refresh layers"))
        self.refresh_button.setToolTip(_("Re-read the project objects into the layer lists."))
        self.load_kicad_button = FCButton(_("Load KiCad folder..."))
        self.load_kicad_button.setToolTip(_("Open every Gerber and drill file of a KiCad plot folder\n"
                                            "(empty layers are skipped) and assign the layers."))
        btn_row = QtWidgets.QHBoxLayout()
        btn_row.addWidget(self.load_kicad_button)
        btn_row.addWidget(self.refresh_button)
        grid.addLayout(btn_row, row, 0, 1, 2)

        # ---------------------------------------------------------------- laser
        grid = section(_("Laser (xTool)"), _("Isolation line geometry."))
        from appPlugins.recipe_bar import RecipeBar
        from appAutomation.recipes import KIND_LASER
        # its apply/capture functions are set by the plugin
        self.recipe_bar = RecipeBar(app, KIND_LASER, apply_fn=lambda r: None, capture_fn=lambda *a: None)
        self.recipe_bar.setToolTip(_("Saved laser settings for one machine and material: line width, step,\n"
                                     "gap, kerf, and the engrave/score speed and power written to job.txt."))
        grid.addWidget(self.recipe_bar, 0, 0, 1, 2)
        self.line_width_entry = spin(0.001, 5.0, 0.01)
        self.step_entry = spin(0.001, 5.0, 0.01)
        self.gap_entry = spin(0.001, 5.0, 0.01)
        self.kerf_entry = spin(0.0, 1.0, 0.005)
        for r, (text, w, tip) in enumerate((
                (_("Line width"), self.line_width_entry, _("Width of one laser line [mm].")),
                (_("Step"), self.step_entry, _("Spacing between parallel isolation lines [mm].")),
                (_("Isolation gap"), self.gap_entry,
                 _("Total isolation gap [mm]. Recommended 0.20 - 0.30.")),
                (_("Kerf offset"), self.kerf_entry,
                 _("Moves every score (trace isolation) line this much further away\n"
                   "from the copper, for the laser kerf [mm]. Default 0.02."))), 1):
            lbl = FCLabel('%s [mm]:' % text)
            lbl.setToolTip(tip)
            grid.addWidget(lbl, r, 0)
            grid.addWidget(w, r, 1)

        # ---------------------------------------------------------------- registration
        grid = section(_("Registration marks"),
                       _("Three or four marks that align the CNC and re-align the board after\n"
                         "flipping it. Keep the pattern lopsided so a wrong flip shows."))
        self.flip_method_radio = RadioSet([{'label': _('Align by eye'), 'value': 'eye'},
                                           {'label': _('Pin jig'), 'value': 'pin'}], compact=True)
        self.flip_dir_radio = RadioSet([{'label': _('Left-Right'), 'value': 'lr'},
                                        {'label': _('Top-Bottom'), 'value': 'tb'}], compact=True)
        lbl = FCLabel('%s:' % _("Flip method"))
        lbl.setToolTip(_("Align by eye: marks at opposite corners.\n"
                         "Pin jig: both marks on the flip axis so the holes drop onto the same pins."))
        grid.addWidget(lbl, 0, 0)
        grid.addWidget(self.flip_method_radio, 0, 1, 1, 3)
        lbl = FCLabel('%s:' % _("Flip axis"))
        lbl.setToolTip(_("The bottom layer is mirrored about the board outline's centre line:\n"
                         "Left-Right = the vertical line (X axis value), Top-Bottom = the horizontal line."))
        grid.addWidget(lbl, 1, 0)
        grid.addWidget(self.flip_dir_radio, 1, 1, 1, 3)

        self.mark_rows = {}
        for r, name in enumerate(MARK_NAMES, 2):
            xe, ye = FCEntry(), FCEntry()
            btn = FCButton(_("Pick on canvas"))
            self.mark_rows[name.lower()] = (xe, ye, btn)
            lbl = FCLabel('%s %s [mm]:' % (_("Mark"), name))
            if name in ('C', 'D'):
                lbl.setToolTip(_("Optional (leave both fields empty to skip), but use at least 3 marks."))
            grid.addWidget(lbl, r, 0)
            grid.addWidget(xe, r, 1)
            grid.addWidget(ye, r, 2)
            grid.addWidget(btn, r, 3)
        # old attribute names (A, B) kept for scripts and tests
        self.ax_entry, self.ay_entry, self.pick_a_button = self.mark_rows['a']
        self.bx_entry, self.by_entry, self.pick_b_button = self.mark_rows['b']
        grid.addWidget(FCLabel('X / Y'), 6, 1, 1, 2)

        self.mark_dia_combo = FCComboBox()
        self.mark_dia_combo.setEditable(True)
        self.mark_dia_combo.addItems([('%g' % d) for d in MARK_DIA_CHOICES])
        self.mark_dia_combo.setToolTip(_("Mark hole (drill) diameter [mm]. Default 0.8; any size.\n"
                                         "Under 0.8 mm is fine for a visual mark, but thin pins bend."))
        self.mark_ring_entry = spin(0.0, 1000.0, 0.05, 3)
        self.mark_ring_entry.setToolTip(_("Copper ring left around the hole [mm]. Default 0.3;\n"
                                          "under 0.3 mm etching may eat it away."))
        self.mark_keepout_entry = spin(0.0, 1000.0, 0.1, 3)
        self.mark_keepout_entry.setToolTip(_("Bare keep-out beyond the ring [mm], burned by the laser.\n"
                                             "No copper or score line may enter it. Default 0.5."))
        grid.addWidget(FCLabel('%s [mm]:' % _("Mark drill")), 7, 0)
        grid.addWidget(self.mark_dia_combo, 7, 1)
        grid.addWidget(FCLabel('%s:' % _("Ring")), 7, 2)
        grid.addWidget(self.mark_ring_entry, 7, 3)
        grid.addWidget(FCLabel('%s [mm]:' % _("Keep-out")), 8, 0)
        grid.addWidget(self.mark_keepout_entry, 8, 1)
        self.margin_entry = spin(0.0, 100.0, 0.5, 2)
        self.margin_entry.setToolTip(_("Outside placement: gap between the board and the marks [mm]."))
        grid.addWidget(FCLabel('%s:' % _("Margin")), 8, 2)
        grid.addWidget(self.margin_entry, 8, 3)
        self.mark_place_radio = RadioSet([{'label': _('Outside'), 'value': 'outside'},
                                          {'label': _('Inside (auto)'), 'value': 'inside'},
                                          {'label': _('Manual'), 'value': 'manual'}],
                                         compact=True)
        lbl = FCLabel('%s:' % _("Placement"))
        lbl.setToolTip(_("Outside: beyond the board outline; A and B on the centre line along the\n"
                         "flip axis, one beyond each end, C and D near two opposite corners.\n"
                         "Inside (auto): free spots inside the outline, the mark and keep-out clear of\n"
                         "copper (plus the isolation gap) on both layers and of holes, 1 mm from the\n"
                         "edge, spread out and lopsided. Needs room for 3 marks at the set size, else\n"
                         "it says so and suggests the largest size that fits.\n"
                         "Manual: type X/Y or pick on the canvas; every mark is checked."))
        grid.addWidget(lbl, 9, 0)
        grid.addWidget(self.mark_place_radio, 9, 1, 1, 3)
        self.suggest_button = FCButton(_("Suggest marks"))
        grid.addWidget(self.suggest_button, 10, 0, 1, 4)

        self.status_label = QtWidgets.QLabel()
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self.tools_box.addWidget(self.status_label)

        # ---------------------------------------------------------------- CNC
        grid = section(_("CNC (drill + outline)"), _("Settings for the drill and outline G-Code."))
        self.pp_combo = FCComboBox()
        grid.addWidget(FCLabel('%s:' % _("Preprocessor")), 0, 0)
        grid.addWidget(self.pp_combo, 0, 1, 1, 3)

        self.drill_z_entry = spin(-100.0, 100.0, 0.1, 4)
        self.drill_feed_entry = spin(1.0, 10000.0, 10.0, 1)
        self.spindle_entry = spin(0.0, 100000.0, 100.0, 0)
        self.outline_z_entry = spin(-100.0, 100.0, 0.1, 4)
        self.outline_dpp_entry = spin(0.01, 10.0, 0.05, 3)
        self.outline_feed_entry = spin(1.0, 10000.0, 10.0, 1)
        self.outline_tooldia_entry = spin(0.05, 10.0, 0.1, 3)
        for r, (text, w) in enumerate((
                (_("Drill Z cut [mm]"), self.drill_z_entry),
                (_("Drill feed [mm/min]"), self.drill_feed_entry),
                (_("Spindle [RPM]"), self.spindle_entry),
                (_("Outline Z score [mm]"), self.outline_z_entry),
                (_("Outline depth/pass [mm]"), self.outline_dpp_entry),
                (_("Outline feed [mm/min]"), self.outline_feed_entry),
                (_("Outline tool dia [mm]"), self.outline_tooldia_entry)), 1):
            grid.addWidget(FCLabel('%s:' % text), r, 0)
            grid.addWidget(w, r, 1, 1, 3)

        # ---------------------------------------------------------------- output
        grid = section(_("Output"), _("Where the job files are written."))
        self.out_dir_entry = FCEntry()
        self.out_dir_button = FCButton('...')
        self.out_dir_button.setMaximumWidth(40)
        grid.addWidget(FCLabel('%s:' % _("Output folder")), 0, 0)
        grid.addWidget(self.out_dir_entry, 0, 1)
        grid.addWidget(self.out_dir_button, 0, 2)

        self.export_button = FCButton(_("Export xTool Job"), bold=True)
        self.export_button.setToolTip(_("Disabled until the marks and layers are valid."))
        self.export_tests_button = FCButton(_("Export Test Patterns"))
        self.export_tests_button.setToolTip(_("Export the laser test pattern files."))
        self.tools_box.addWidget(self.export_button)
        self.tools_box.addWidget(self.export_tests_button)

        self.tools_box.addStretch()

        self.export_button.setDisabled(True)
        self.export_tests_button.setDisabled(True)
