# ##########################################################
# FlatCAM Evo: Toolpath Preview - run time, animated run   #
# and a copper check against the bit or laser beam.        #
# MIT Licence                                              #
# ##########################################################
import bisect
import time

from PyQt6 import QtWidgets, QtCore
from shapely.geometry import Point, LineString

from appTool import AppTool
from appGUI.GUIElements import (VerticalScrollArea, FCLabel, FCButton, FCFrame, GLay, FCComboBox,
                                FCDoubleSpinner, RadioSet)
from appAutomation import toolpath as tpm
from appAutomation import track_check as tc

import logging
import gettext
import appTranslation as fcTranslate
import builtins

fcTranslate.apply_language('strings')
if '_' not in builtins.__dict__:
    _ = gettext.gettext

log = logging.getLogger('base')

FRAME_MS = 50               # animation: 20 frames a second
TRAIL_POINTS = 4000         # a drawn cutting path is thinned to about this many points
TRAIL_COLOR = '#00C8FFFF'
SPEEDS = (1, 5, 20, 100, 500)


class ToolToolpathPreview(AppTool):
    plugin_tooltip = _("Toolpath Preview: how long a CNC job runs, an animated run of the tool, "
                       "and the places where copper is closer than the bit or laser beam can cut.")

    # worker -> GUI thread
    parsed_sig = QtCore.pyqtSignal(object, object)          # (token, Toolpath or error str)
    checked_sig = QtCore.pyqtSignal(object, object)         # (token, result dict or error str)

    def __init__(self, app):
        AppTool.__init__(self, app)
        self.app = app
        self.decimals = self.app.decimals
        self.tp = None              # the parsed Toolpath of the chosen CNC job
        self._token = 0
        self._check_token = 0
        self._t = 0.0               # animation clock, seconds into the run
        self._drawn = False
        self._spots = []
        self._runs = []             # tpm.cut_runs of the job: drawn one shape each, kept between frames
        self._run_ends = []
        self._run_keys = {}         # run index -> shape key on app.tool_shapes
        self._live_keys = []        # redrawn every frame: the run being cut and the tool
        self._spot_keys = []
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(FRAME_MS)
        self._last_frame = None
        self._timer.timeout.connect(self._on_frame)
        self.parsed_sig.connect(self._on_parsed)
        self.checked_sig.connect(self._on_checked)
        self.build_panel()
        self.mark_ui_built()

    def build_panel(self):
        self.clear_ui(self.layout)
        self.ui = ToolpathPreviewUI(layout=self.layout, app=self.app)
        self.pluginName = self.ui.pluginName
        self.connect_signals_at_init()

    def run(self, toggle=True):
        self.app.defaults.report_usage("ToolToolpathPreview()")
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
        self.app.ui.notebook.setTabText(2, _("Toolpath Preview"))

    def install(self, icon=None, separator=None, **kwargs):
        AppTool.install(self, icon, separator, **kwargs)

    def set_tool_ui(self):
        if self.needs_ui_rebuild():
            self.build_panel()
        self._clear_canvas()
        self.refresh_objects()
        rapid = self.app.options.get('tools_mill_feedrate_rapid', 1500)
        if self.app.app_units.upper() == 'IN':
            rapid *= 25.4       # the option is in project units / min; the estimator wants mm/min
        self.ui.rapid_entry.set_value(rapid)
        self.on_cnc_changed()

    def connect_signals_at_init(self):
        ui = self.ui
        ui.cnc_combo.currentIndexChanged.connect(self.on_cnc_changed)
        ui.rapid_entry.valueChanged.connect(self._show_estimate)
        ui.play_btn.clicked.connect(self.on_play)
        ui.restart_btn.clicked.connect(self.on_restart)
        ui.slider.sliderMoved.connect(self.on_seek)
        ui.tool_radio.activated_custom.connect(self.on_tool_kind)
        ui.check_btn.clicked.connect(self.on_check)
        ui.spot_list.currentRowChanged.connect(self.on_spot_picked)

    def refresh_objects(self):
        ui = self.ui
        for combo, kind in ((ui.cnc_combo, 'cncjob'), (ui.copper_combo, 'gerber')):
            cur = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItems([o.obj_options['name'] for o in self.app.collection.get_list() if o.kind == kind])
            if cur:
                combo.setCurrentText(cur)
            combo.blockSignals(False)

    # ------------------------------------------------------------------ time + animation
    def _rapid(self):
        return max(float(self.ui.rapid_entry.get_value() or 0), 1.0)

    def on_cnc_changed(self, *args):
        self._timer.stop()
        self.ui.play_btn.setText(_("Play"))
        self.tp = None
        self._runs, self._run_ends = [], []
        self._t = 0.0
        self._token += 1
        self._clear_canvas()
        self._show_spots()
        self.ui.clock_label.setText('')
        self.ui.slider.setValue(0)
        obj = self.app.collection.get_by_name(self.ui.cnc_combo.currentText())
        if obj is None or obj.kind != 'cncjob':
            self.ui.time_label.setText(_("Choose a CNC job."))
            return
        text = obj.source_file if isinstance(obj.source_file, str) else ''
        if not text:
            self.ui.time_label.setText(_("This CNC job has no G-code yet."))
            return
        dia = _cnc_tooldia(obj)
        if dia and self.ui.tool_radio.get_value() == 'bit':
            self.ui.width_entry.set_value(dia)
        self.ui.time_label.setText(_("Reading the G-code ..."))
        token = self._token

        def work():
            try:
                tp = tpm.parse_gcode(text)
                self.parsed_sig.emit(token, (tp, tpm.cut_runs(tp)))
            except Exception as e:
                log.exception("ToolToolpathPreview parse")
                self.parsed_sig.emit(token, str(e))
        self.app.worker_task.emit({'fcn': work, 'params': []})

    def _on_parsed(self, token, res):
        if token != self._token:
            return          # the user picked another job meanwhile
        if isinstance(res, str):
            self.ui.time_label.setText('%s: %s' % (_("Could not read the G-code"), res))
            return
        self.tp, self._runs = res
        self._run_ends = [r[1] for r in self._runs]
        self._show_estimate()
        self._draw_frame()

    def _show_estimate(self, *args):
        if self.tp is None:
            return
        est = self.tp.estimate(self._rapid())
        u = 'in' if self.tp.inch else 'mm'
        f = 1 / 25.4 if self.tp.inch else 1.0
        lines = [
            '<b>%s: %s</b>' % (_("Estimated run time"), tpm.format_duration(est['total_s'])),
            '%s: %s  (%.0f %s)' % (_("Cutting"), tpm.format_duration(est['cut_s']), est['cut_mm'] * f, u),
            '%s: %s  (%.0f %s)' % (_("Rapid moves"), tpm.format_duration(est['rapid_s']), est['rapid_mm'] * f, u),
        ]
        if est['dwell_s']:
            lines.append('%s: %s' % (_("Pauses (dwell)"), tpm.format_duration(est['dwell_s'])))
        lines.append('%s: %d' % (_("Plunges"), est['plunges']))
        if self.tp.no_feed:
            lines.append('<span style="color:#d08000">%s</span>' %
                         _("%d cutting moves have no feed rate; they are timed at the rapid rate.") %
                         self.tp.no_feed)
        lines.append('<i>%s</i>' % _("Acceleration is not counted: the machine takes somewhat longer."))
        self.ui.time_label.setText('<br>'.join(lines))
        self._update_clock()

    def on_play(self):
        if self.tp is None or not self.tp.moves:
            return
        if self._timer.isActive():
            self._timer.stop()
            self.ui.play_btn.setText(_("Play"))
            return
        if self._t >= self.tp.duration(self._rapid()):
            self._t = 0.0
        self._last_frame = None
        self._timer.setInterval(FRAME_MS)
        self._timer.start()
        self.ui.play_btn.setText(_("Pause"))

    def on_restart(self):
        self._t = 0.0
        self._draw_frame()

    def on_seek(self, value):
        if self.tp is not None:
            self._t = self.tp.duration(self._rapid()) * value / 1000.0
            self._draw_frame()

    def _on_frame(self):
        if self.tp is None:
            self._timer.stop()
            return
        speed = SPEEDS[self.ui.speed_combo.currentIndex()]
        now = time.perf_counter()
        # by the clock, not the frame count: x1 is real time even when frames come slower (2D engine)
        step = FRAME_MS / 1000.0 if self._last_frame is None else min(now - self._last_frame, 1.0)
        self._last_frame = now
        self._t += speed * step
        total = self.tp.duration(self._rapid())
        if self._t >= total:
            self._t = total
            self._timer.stop()
            self.ui.play_btn.setText(_("Play"))
        self._draw_frame()
        # a frame dearer than its slot (many objects on the 2D engine): still leave a full slot for the
        # user's input before the next one
        cost_ms = (time.perf_counter() - now) * 1000.0
        want = int(max(FRAME_MS, cost_ms + FRAME_MS))
        if abs(want - self._timer.interval()) > 0.2 * self._timer.interval():   # setInterval restarts it
            self._timer.setInterval(want)

    def _update_clock(self):
        if self.tp is None:
            return
        total = self.tp.duration(self._rapid())
        self.ui.clock_label.setText('%s / %s' % (tpm.format_duration(self._t), tpm.format_duration(total)))
        if not self.ui.slider.isSliderDown():
            self.ui.slider.setValue(int(1000 * self._t / total) if total else 0)

    def _draw_frame(self):
        """Finished cutting paths stay on the canvas; each frame only redraws the path being cut
        and the tool, so a frame costs the same on a job of 100 or 100 000 moves."""
        shapes = self.app.tool_shapes
        if shapes is None or self.tp is None or not self.isVisible():
            return
        x, y, z, i = self.tp.position_at(self._t, self._rapid())
        done = bisect.bisect_left(self._run_ends, i)        # runs that ended before move i
        for j in [k for k in self._run_keys if k >= done]:  # after a seek back
            shapes.remove(self._run_keys.pop(j))
        for j in range(done):
            if j not in self._run_keys:
                self._run_keys[j] = shapes.add(shape=LineString(_thin(self._runs[j][2])), layer=0,
                                               color=TRAIL_COLOR, visible=True, tolerance=0.0)
        for k in self._live_keys:
            shapes.remove(k)
        self._live_keys = []
        if done < len(self._runs) and self._runs[done][0] <= i:
            first, _last, pts = self._runs[done]
            live = _thin(pts[:i - first + 1] + [(x, y)])
            if len(live) > 1:
                self._live_keys.append(shapes.add(shape=LineString(live), layer=0, color=TRAIL_COLOR,
                                                  visible=True, tolerance=0.0))
        r = max(float(self.ui.width_entry.get_value() or 0) / 2, 0.05 if not self.tp.inch else 0.002)
        down = z <= 0
        self._live_keys.append(shapes.add(shape=Point(x, y).buffer(r, 16), layer=0,
                                          color='#FF2020FF' if down else '#20C020FF',
                                          face_color='#FF202080' if down else '#20C02080', visible=True))
        shapes.redraw()
        self._drawn = True
        self._update_clock()

    def _clear_canvas(self):
        self._run_keys, self._live_keys, self._spot_keys = {}, [], []
        if self._drawn and self.app.tool_shapes is not None:
            try:
                self.app.tool_shapes.clear(update=True)
            except Exception as e:
                log.debug("ToolToolpathPreview._clear_canvas() --> %s" % str(e))
        self._drawn = False

    # ------------------------------------------------------------------ copper check
    def on_tool_kind(self, *args):
        if self.ui.tool_radio.get_value() == 'beam':
            w = float(self.app.options.get('tools_xtool_line_width', 0.05))     # mm
            self.ui.width_entry.set_value(w / 25.4 if self.app.app_units.upper() == 'IN' else w)
        else:
            obj = self.app.collection.get_by_name(self.ui.cnc_combo.currentText())
            dia = _cnc_tooldia(obj) if obj is not None and obj.kind == 'cncjob' else None
            if dia:
                self.ui.width_entry.set_value(dia)

    def on_check(self):
        obj = self.app.collection.get_by_name(self.ui.copper_combo.currentText())
        if obj is None or obj.kind != 'gerber':
            self.ui.check_label.setText(_("Choose a copper layer (Gerber)."))
            return
        width = float(self.ui.width_entry.get_value() or 0)
        min_track = float(self.ui.min_track_entry.get_value() or 0)
        if width <= 0:
            self.ui.check_label.setText(_("Enter the bit or beam width."))
            return
        self._check_token += 1
        token = self._check_token
        geom = obj.solid_geometry
        self.ui.check_btn.setEnabled(False)
        self.ui.check_label.setText(_("Checking the copper ..."))

        def work():
            try:
                polys = tc.copper_areas(geom)
                self.checked_sig.emit(token, {'gaps': tc.narrow_gaps(polys, width),
                                              'thin': tc.thin_tracks(polys, min_track),
                                              'width': width, 'min_track': min_track})
            except Exception as e:
                log.exception("ToolToolpathPreview check")
                self.checked_sig.emit(token, str(e))
        self.app.worker_task.emit({'fcn': work, 'params': []})

    def _on_checked(self, token, res):
        if token != self._check_token:
            return
        self.ui.check_btn.setEnabled(True)
        if isinstance(res, str):
            self.ui.check_label.setText('%s: %s' % (_("The check failed"), res))
            return
        u = self.app.app_units.lower()
        gaps, thin = res['gaps'], res['thin']
        self._spots = [('gap', s) for s in gaps] + [('thin', s) for s in thin]
        if not self._spots:
            self.ui.check_label.setText('<span style="color:#00a000">%s</span>' % (
                _("No copper closer than %s %s, no track thinner than %s %s.") %
                (self.app.dec_format(res['width'], self.decimals), u,
                 self.app.dec_format(res['min_track'], self.decimals), u)))
        else:
            msg = []
            if gaps:
                msg.append(_("%d places where copper is closer than the tool (%s %s): the tool cannot "
                             "cut between them, so they may stay joined. Narrowest: %s %s.") %
                           (len(gaps), self.app.dec_format(res['width'], self.decimals), u,
                            self.app.dec_format(gaps[0][2], self.decimals), u))
            if thin:
                msg.append(_("%d tracks thinner than %s %s: they may be cut away.") %
                           (len(thin), self.app.dec_format(res['min_track'], self.decimals), u))
            self.ui.check_label.setText('<span style="color:#d00000">%s</span>' % '<br>'.join(msg))
            self.app.inform.emit('[WARNING_NOTCL] %s' % ' '.join(msg))
        self.ui.spot_list.clear()
        for kind, (x, y, w) in self._spots:
            self.ui.spot_list.addItem('%s  %s %s  (%s, %s)' % (
                _("gap") if kind == 'gap' else _("thin"), self.app.dec_format(w, self.decimals), u,
                self.app.dec_format(x, self.decimals), self.app.dec_format(y, self.decimals)))
        self.ui.spot_list.setVisible(bool(self._spots))
        self._show_spots()

    def _show_spots(self):
        """The last copper check's spots, drawn once (not every animation frame)."""
        shapes = self.app.tool_shapes
        if shapes is None or not self.isVisible():
            return
        for k in self._spot_keys:
            shapes.remove(k)
        self._spot_keys = [shapes.add(shape=Point(x, y).buffer(max(w, 0.01) * 1.5, 16).exterior, layer=0,
                                      color='#FF0000FF' if kind == 'gap' else '#FF9900FF', visible=True)
                           for kind, (x, y, w) in self._spots]
        shapes.redraw()
        self._drawn = True

    def on_spot_picked(self, row):
        if 0 <= row < len(self._spots):
            x, y, _w = self._spots[row][1]
            try:
                self.app.plotcanvas.fit_center(loc=(x, y))
            except Exception as e:
                log.debug("ToolToolpathPreview.on_spot_picked() --> %s" % str(e))

    # ------------------------------------------------------------------ closing
    def hideEvent(self, event):
        self._timer.stop()
        self.ui.play_btn.setText(_("Play"))
        self._clear_canvas()
        super().hideEvent(event)


def _thin(pts):
    """At most about TRAIL_POINTS points, keeping the last one."""
    step = len(pts) // TRAIL_POINTS + 1
    return pts if step == 1 else pts[::step] + [pts[-1]]


def _cnc_tooldia(obj):
    """The (first) tool diameter of a CNC job, in project units, or None."""
    try:
        for tool in obj.tools.values():
            return float(tool['tooldia'])
    except (AttributeError, KeyError, TypeError, ValueError):
        pass
    return None


class ToolpathPreviewUI:
    pluginName = _("Toolpath Preview")

    def __init__(self, layout, app):
        self.app = app
        self.layout = layout
        units = app.app_units.lower()

        title = FCLabel("%s" % self.pluginName, size=16, bold=True)
        title.setToolTip(ToolToolpathPreview.plugin_tooltip)
        self.layout.addWidget(title)

        # ---- run time + animation
        self.layout.addWidget(FCLabel('%s' % _("Run"), color='blue', bold=True))
        frame = FCFrame()
        self.layout.addWidget(frame)
        grid = GLay(v_spacing=5, h_spacing=3)
        frame.setLayout(grid)

        grid.addWidget(FCLabel('%s:' % _("CNC job")), 0, 0)
        self.cnc_combo = FCComboBox()
        grid.addWidget(self.cnc_combo, 0, 1, 1, 3)

        lbl = FCLabel('%s:' % _("Rapid rate"))
        lbl.setToolTip(_("How fast the machine moves with the tool up (G0), in mm/min.\n"
                         "G-code does not say it, so set your machine's value."))
        self.rapid_entry = FCDoubleSpinner()
        self.rapid_entry.set_range(1, 100000)
        self.rapid_entry.set_precision(0)
        grid.addWidget(lbl, 1, 0)
        grid.addWidget(self.rapid_entry, 1, 1, 1, 2)
        grid.addWidget(FCLabel('mm/min'), 1, 3)

        self.time_label = FCLabel('')
        self.time_label.setWordWrap(True)
        grid.addWidget(self.time_label, 2, 0, 1, 4)

        self.play_btn = FCButton(_("Play"))
        self.play_btn.setToolTip(_("Animate the tool along the job on the canvas.\n"
                                   "Red: cutting (below Z 0). Green: moving above the board."))
        self.restart_btn = FCButton(_("Restart"))
        self.speed_combo = FCComboBox()
        self.speed_combo.addItems(['x%d' % s for s in SPEEDS])
        self.speed_combo.setCurrentIndex(2)
        self.speed_combo.setToolTip(_("Animation speed against the real run time."))
        grid.addWidget(self.play_btn, 3, 0)
        grid.addWidget(self.restart_btn, 3, 1)
        grid.addWidget(self.speed_combo, 3, 2, 1, 2)

        self.slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.slider.setRange(0, 1000)
        self.clock_label = FCLabel('')
        grid.addWidget(self.slider, 4, 0, 1, 4)
        grid.addWidget(self.clock_label, 5, 0, 1, 4)

        # ---- copper check
        self.layout.addWidget(FCLabel('%s' % _("Copper check"), color='red', bold=True))
        frame = FCFrame()
        self.layout.addWidget(frame)
        grid = GLay(v_spacing=5, h_spacing=3)
        frame.setLayout(grid)

        grid.addWidget(FCLabel('%s:' % _("Copper layer")), 0, 0)
        self.copper_combo = FCComboBox()
        grid.addWidget(self.copper_combo, 0, 1, 1, 2)

        lbl = FCLabel('%s:' % _("Tool"))
        lbl.setToolTip(_("Bit: the CNC job's tool diameter.\nLaser beam: xTool Job's line width."))
        self.tool_radio = RadioSet([{'label': _("Bit"), 'value': 'bit'},
                                    {'label': _("Laser beam"), 'value': 'beam'}], compact=True)
        grid.addWidget(lbl, 1, 0)
        grid.addWidget(self.tool_radio, 1, 1, 1, 2)

        lbl = FCLabel('%s:' % _("Tool width"))
        lbl.setToolTip(_("Copper closer than this cannot be separated in one pass."))
        self.width_entry = FCDoubleSpinner()
        self.width_entry.set_range(0, 100)
        self.width_entry.set_precision(app.decimals)
        self.width_entry.set_value(0.2 if units == 'mm' else 0.008)
        grid.addWidget(lbl, 2, 0)
        grid.addWidget(self.width_entry, 2, 1)
        grid.addWidget(FCLabel(units), 2, 2)

        lbl = FCLabel('%s:' % _("Thinnest track"))
        lbl.setToolTip(_("Copper narrower than this is reported: the cut or the laser may eat it away.\n"
                         "0 turns this part of the check off."))
        self.min_track_entry = FCDoubleSpinner()
        self.min_track_entry.set_range(0, 100)
        self.min_track_entry.set_precision(app.decimals)
        self.min_track_entry.set_value(0.15 if units == 'mm' else 0.006)
        grid.addWidget(lbl, 3, 0)
        grid.addWidget(self.min_track_entry, 3, 1)
        grid.addWidget(FCLabel(units), 3, 2)

        self.check_btn = FCButton(_("Check the copper"))
        self.check_btn.setToolTip(_("Marks on the canvas where copper is closer than the tool width "
                                    "or thinner than the thinnest track. Click a line to go there."))
        grid.addWidget(self.check_btn, 4, 0, 1, 3)
        self.check_label = FCLabel('')
        self.check_label.setWordWrap(True)
        grid.addWidget(self.check_label, 5, 0, 1, 3)
        self.spot_list = QtWidgets.QListWidget()
        self.spot_list.setMaximumHeight(160)
        self.spot_list.setVisible(False)
        grid.addWidget(self.spot_list, 6, 0, 1, 3)

        self.layout.addStretch(1)
