# ##########################################################
# FlatCAM Evo: Board Panel - several copies of one or more #
# different boards fitted on one blank.                    #
# MIT Licence                                              #
# ##########################################################
from copy import deepcopy

from PyQt6 import QtWidgets, QtCore
from shapely.affinity import affine_transform
from shapely.geometry import box
from shapely.ops import unary_union

from appTool import AppTool
from appGUI.GUIElements import (VerticalScrollArea, FCLabel, FCButton, FCFrame, GLay, FCDoubleSpinner,
                                FCCheckBox)
from appAutomation import panel_layout as pl
from camlib import flatten_shapely_geometry

import logging
import gettext
import appTranslation as fcTranslate
import builtins

fcTranslate.apply_language('strings')
if '_' not in builtins.__dict__:
    _ = gettext.gettext

log = logging.getLogger('base')


class ToolBoardPanel(AppTool):
    plugin_tooltip = _("Board Panel: fit several copies of one board, or of different boards, on one blank, "
                       "then make one object per layer (all top copper together, all drills together ...) "
                       "ready for isolation, drilling and cutout.")

    done_sig = QtCore.pyqtSignal(object)        # worker -> GUI: {'ok', 'message', 'objects'}

    def __init__(self, app):
        AppTool.__init__(self, app)
        self.app = app
        self.decimals = self.app.decimals
        self.boards = []            # [{'name', 'objects': [names], 'roles': {name: role}, 'bounds'}]
        self.placements = []
        self._drawn = False
        self._busy = False
        self.result = None
        self.done_sig.connect(self._on_done)
        self.build_panel()
        self.mark_ui_built()

    def build_panel(self):
        self.clear_ui(self.layout)
        self.ui = BoardPanelUI(layout=self.layout, app=self.app)
        self.pluginName = self.ui.pluginName
        self.connect_signals_at_init()

    def run(self, toggle=True):
        self.app.defaults.report_usage("ToolBoardPanel()")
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
        self.app.ui.notebook.setTabText(2, _("Board Panel"))

    def install(self, icon=None, separator=None, **kwargs):
        AppTool.install(self, icon, separator, **kwargs)

    def set_tool_ui(self):
        if self.needs_ui_rebuild():
            self.build_panel()
        self._fill_table()
        self.ui.make_btn.setEnabled(not self._busy)

    def connect_signals_at_init(self):
        ui = self.ui
        ui.add_btn.clicked.connect(self.on_add_selected)
        ui.remove_btn.clicked.connect(self.on_remove)
        ui.arrange_btn.clicked.connect(self.on_arrange)
        ui.make_btn.clicked.connect(self.on_make)

    # ------------------------------------------------------------------ boards
    def on_add_selected(self):
        names = [o.obj_options['name'] for o in self.app.collection.get_selected()
                 if o.kind in ('gerber', 'excellon')]
        if not names:
            self._status(_("Select the Gerber and drill objects of one board in the project list first."),
                         'WARNING_NOTCL')
            return
        self.add_board(names)

    def add_board(self, names, copies=1):
        """One board made of these objects; its size is its outline's box (else all its objects')."""
        objs = [self.app.collection.get_by_name(n) for n in names]
        objs = [o for o in objs if o is not None and o.kind in ('gerber', 'excellon')]
        if not objs:
            return None
        gerbers = [o.obj_options['name'] for o in objs if o.kind == 'gerber']
        excellons = [o.obj_options['name'] for o in objs if o.kind == 'excellon']
        roles = pl.layer_roles(gerbers, excellons)
        outline = next((n for n, r in roles.items() if r == 'outline'), None)
        sized = [self.app.collection.get_by_name(outline)] if outline else objs
        try:
            bs = [o.bounds() for o in sized]
            bounds = (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))
        except Exception as e:
            self._status('%s: %s' % (_("Could not size the board"), e), 'ERROR_NOTCL')
            return None
        if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
            self._status(_("The board has no size (empty outline?)."), 'ERROR_NOTCL')
            return None
        name = pl.common_prefix(gerbers + excellons) or (gerbers + excellons)[0]
        taken = {b['name'] for b in self.boards}
        n = 2
        while name in taken:        # two boards called 'brd' would read the same in every message
            name = '%s (%d)' % (name.split(' (')[0], n)
            n += 1
        board = {'name': name,
                 'objects': [o.obj_options['name'] for o in objs], 'roles': roles, 'bounds': bounds,
                 'copies': copies}
        self.boards.append(board)
        self._fill_table()
        self._status(_("Added %s: %s x %s %s, %d objects.") % (
            board['name'], self.app.dec_format(bounds[2] - bounds[0], self.decimals),
            self.app.dec_format(bounds[3] - bounds[1], self.decimals), self.app.app_units.lower(), len(objs)))
        return board

    def on_remove(self):
        row = self.ui.table.currentRow()
        if 0 <= row < len(self.boards):
            self._read_copies()
            del self.boards[row]
            self.ui.table.setRowCount(0)        # the rows no longer match the boards: do not re-read
            self._fill_table()

    def _fill_table(self):
        t = self.ui.table
        if t.rowCount() <= len(self.boards):
            self._read_copies()         # rows match the first boards (one may be new): keep typed counts
        t.setRowCount(len(self.boards))
        u = self.app.app_units.lower()
        for row, b in enumerate(self.boards):
            minx, miny, maxx, maxy = b['bounds']
            item = QtWidgets.QTableWidgetItem(b['name'])
            item.setToolTip('\n'.join('%s: %s' % (n, b['roles'].get(n, '')) for n in b['objects']))
            item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
            t.setItem(row, 0, item)
            size = QtWidgets.QTableWidgetItem('%s x %s %s' % (self.app.dec_format(maxx - minx, 2),
                                                             self.app.dec_format(maxy - miny, 2), u))
            size.setFlags(size.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
            t.setItem(row, 1, size)
            spin = QtWidgets.QSpinBox()
            spin.setRange(0, 999)
            spin.setValue(int(b.get('copies', 1)))
            t.setCellWidget(row, 2, spin)

    def _read_copies(self):
        for row, b in enumerate(self.boards):
            spin = self.ui.table.cellWidget(row, 2)
            if spin is not None:
                b['copies'] = spin.value()

    # ------------------------------------------------------------------ arrange
    def on_arrange(self):
        self._read_copies()
        ui = self.ui
        w, h = ui.width_entry.get_value(), ui.height_entry.get_value()
        if not self.boards:
            self._status(_("Add at least one board."), 'WARNING_NOTCL')
            return False
        items = [(i, b['bounds'][2] - b['bounds'][0], b['bounds'][3] - b['bounds'][1], b['copies'])
                 for i, b in enumerate(self.boards)]
        self.placements, missed = pl.pack(items, w, h, spacing=ui.spacing_entry.get_value(),
                                          margin=ui.margin_entry.get_value(), rotate=ui.rotate_cb.get_value())
        wanted = sum(b['copies'] for b in self.boards)
        msg = _("%d of %d copies fit, %d%% of the blank used.") % (
            len(self.placements), wanted, round(100 * pl.used_share(self.placements, w, h)))
        if missed:
            msg += ' ' + _("Do not fit: %s.") % ', '.join(
                '%s x%d' % (self.boards[k]['name'], n) for k, n in missed.items())
        self._status(msg, 'WARNING_NOTCL' if missed else None)
        self._draw(w, h)
        return True

    def _draw(self, w, h):
        shapes = self.app.tool_shapes
        if shapes is None or not self.isVisible():
            return
        shapes.clear(update=False)
        shapes.add(shape=box(0, 0, w, h).exterior, layer=0, color='#FFD700FF', visible=True)
        for p in self.placements:
            shapes.add(shape=box(p.x, p.y, p.x + p.w, p.y + p.h), layer=0, color='#00C8FFFF',
                       face_color='#00C8FF40', visible=True)
        shapes.redraw()
        self._drawn = True

    # ------------------------------------------------------------------ make
    def on_make(self):
        if self._busy or not self.on_arrange():
            return
        if not self.placements:
            self._status(_("No copy fits on the blank."), 'ERROR_NOTCL')
            return
        groups = {}         # (role, kind) -> [(object, matrix)]
        missing = set()
        for p in self.placements:
            board = self.boards[p.key]
            m = pl.placement_matrix(board['bounds'], p)
            for name in board['objects']:
                obj = self.app.collection.get_by_name(name)
                if obj is None:
                    missing.add(name)
                else:
                    groups.setdefault((board['roles'].get(name, name), obj.kind), []).append((obj, m))
        if missing:
            self._status(_("These objects were deleted or renamed since they were added: %s. "
                           "Remove the board and add it again.") % ', '.join(sorted(missing)), 'ERROR_NOTCL')
            return
        n_copies = len(self.placements)
        self._busy = True
        self.result = None
        self.ui.make_btn.setEnabled(False)
        self._status(_("Making the panel ..."))
        app = self.app

        def work():
            made = []
            try:
                with app.proc_container.new(_("Making the panel")):
                    for (role, kind), items in sorted(groups.items()):
                        name = pl.panel_name(role)
                        init = _gerber_init(app, name, items) if kind == 'gerber' else _excellon_init(app, name, items)
                        res = app.app_obj.new_object(kind, name, init, plot=True, autoselected=False)
                        if res in ('fail', 'defective'):       # new_object swallows init errors
                            raise RuntimeError(_("the layer %s could not be made") % name)
                        made.append(name)
                self.done_sig.emit({'ok': True, 'objects': made,
                                    'message': _("Panel made with %d copies: %s.") % (n_copies, ', '.join(made))})
            except Exception as e:
                log.exception("ToolBoardPanel.on_make()")
                self.done_sig.emit({'ok': False, 'objects': made, 'message': '%s: %s' % (_("The panel failed"), e)})
        app.worker_task.emit({'fcn': work, 'params': []})

    def _on_done(self, res):
        self._busy = False
        self.result = res
        self.ui.make_btn.setEnabled(True)
        self._status(res['message'], 'success' if res['ok'] else 'ERROR_NOTCL')

    def _status(self, text, level=None):
        self.ui.status_label.setText(text)
        if level:
            self.app.inform.emit('[%s] %s' % (level, text))

    def hideEvent(self, event):
        if self._drawn and self.app.tool_shapes is not None:
            try:
                self.app.tool_shapes.clear(update=True)
            except Exception as e:
                log.debug("ToolBoardPanel.hideEvent() --> %s" % str(e))
        self._drawn = False
        super().hideEvent(event)


# ---------------------------------------------------------------------- object builders (worker thread)
def _tx(geom, m):
    if geom is None:
        return None
    if isinstance(geom, (list, tuple)):
        return [_tx(g, m) for g in geom]
    return affine_transform(geom, m) if hasattr(geom, 'geom_type') else geom


def _copy_options(new_obj, src, app_obj):
    for k, v in src.obj_options.items():
        if k != 'name':
            try:
                new_obj.obj_options[k] = v
            except KeyError:
                app_obj.log.warning("Board Panel: failed to copy option %s" % k)


def _gerber_init(app, name, items):
    def init(new_obj, app_obj):
        tools, solid, follow = {}, [], []
        nid = 10
        for obj, m in items:
            for ap, val in obj.tools.items():
                geo = [{k: _tx(g, m) for k, g in el.items()} for el in val.get('geometry', [])]
                if str(ap) == '0':
                    # regions (pours, zones): export writes them only from aperture 0, so all copies share it
                    tools.setdefault(0, {'type': 'REG', 'size': 0.0, 'geometry': []})['geometry'] += geo
                    continue
                new_val = {k: deepcopy(v) for k, v in val.items() if k != 'geometry'}
                new_val['geometry'] = geo
                tools[nid] = new_val
                nid += 1
            solid.append(_tx(obj.solid_geometry, m))
            follow.append(_tx(obj.follow_geometry, m))
        _copy_options(new_obj, items[0][0], app_obj)
        new_obj.tools = tools
        new_obj.solid_geometry = unary_union(flatten_shapely_geometry(solid))
        new_obj.follow_geometry = flatten_shapely_geometry(follow)
        try:
            new_obj.source_file = app.f_handlers.export_gerber(obj_name=name, filename=None,
                                                               local_use=new_obj, use_thread=False)
        except Exception as e:
            app_obj.log.debug("Board Panel: Gerber source not made: %s" % e)
    return init


def _excellon_init(app, name, items):
    def init(new_obj, app_obj):
        tools = {}
        by_dia = {}
        for obj, m in items:
            for val in obj.tools.values():
                dia = round(float(val['tooldia']), app.decimals)
                tid = by_dia.get(dia)
                if tid is None:
                    tid = by_dia[dia] = len(tools) + 1
                    tools[tid] = {'tooldia': dia, 'drills': [], 'slots': [], 'solid_geometry': [],
                                  'data': deepcopy(val.get('data', {}))}
                tools[tid]['drills'] += [affine_transform(pt, m) for pt in val.get('drills', [])]
                tools[tid]['slots'] += [(affine_transform(a, m), affine_transform(b, m))
                                        for a, b in val.get('slots', [])]
        _copy_options(new_obj, items[0][0], app_obj)
        new_obj.multitool = True
        new_obj.tools = tools
        new_obj.zeros = items[0][0].zeros
        new_obj.units = items[0][0].units
        new_obj.create_geometry()
        try:
            new_obj.source_file = app.f_handlers.export_excellon(obj_name=name, filename=None,
                                                                 local_use=new_obj, use_thread=False)
        except Exception as e:
            app_obj.log.debug("Board Panel: Excellon source not made: %s" % e)
    return init


class BoardPanelUI:
    pluginName = _("Board Panel")

    def __init__(self, layout, app):
        self.app = app
        self.layout = layout
        units = app.app_units.lower()
        mm = units == 'mm'

        title = FCLabel("%s" % self.pluginName, size=16, bold=True)
        title.setToolTip(ToolBoardPanel.plugin_tooltip)
        self.layout.addWidget(title)

        # ---- blank
        self.layout.addWidget(FCLabel('%s' % _("Blank"), color='blue', bold=True))
        frame = FCFrame()
        self.layout.addWidget(frame)
        grid = GLay(v_spacing=5, h_spacing=3)
        frame.setLayout(grid)

        def spinner(row, label, tip, value):
            lbl = FCLabel('%s:' % label)
            lbl.setToolTip(tip)
            sp = FCDoubleSpinner()
            sp.set_range(0, 10000)
            sp.set_precision(app.decimals)
            sp.set_value(value if mm else value / 25.4)
            grid.addWidget(lbl, row, 0)
            grid.addWidget(sp, row, 1)
            grid.addWidget(FCLabel(units), row, 2)
            return sp

        self.width_entry = spinner(0, _("Width"), _("The blank's width (X). Its lower-left corner is at 0, 0."), 100)
        self.height_entry = spinner(1, _("Height"), _("The blank's height (Y)."), 80)
        self.margin_entry = spinner(2, _("Margin"), _("Kept free along the blank's edges (clamps)."), 5)
        self.spacing_entry = spinner(3, _("Spacing"), _("Between copies: at least the cutout bit, plus a little."), 3)
        self.rotate_cb = FCCheckBox(_("Turn boards 90° when it fits better"))
        self.rotate_cb.set_value(True)
        grid.addWidget(self.rotate_cb, 4, 0, 1, 3)

        # ---- boards
        self.layout.addWidget(FCLabel('%s' % _("Boards"), color='green', bold=True))
        frame = FCFrame()
        self.layout.addWidget(frame)
        grid = GLay(v_spacing=5, h_spacing=3)
        frame.setLayout(grid)

        self.table = QtWidgets.QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([_("Board"), _("Size"), _("Copies")])
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setMinimumHeight(110)
        grid.addWidget(self.table, 0, 0, 1, 2)

        self.add_btn = FCButton(_("Add selected objects as a board"))
        self.add_btn.setToolTip(_("Select all the Gerber and drill objects of ONE board in the project list "
                                  "(copper, outline, drills ...), then click. Its size is its outline's."))
        self.remove_btn = FCButton(_("Remove board"))
        grid.addWidget(self.add_btn, 1, 0)
        grid.addWidget(self.remove_btn, 1, 1)

        # ---- go
        self.arrange_btn = FCButton(_("Arrange"))
        self.arrange_btn.setToolTip(_("Fit the copies on the blank and show them on the canvas."))
        self.make_btn = FCButton(_("Make the panel"))
        self.make_btn.setToolTip(_("Make one object per layer with every copy in place: panel-F_Cu, "
                                   "panel-Edge_Cuts, panel-PTH ... Then isolate, drill and cut them out "
                                   "as one board (Job Automation or xTool Job)."))
        self.make_btn.setStyleSheet("QPushButton {font-weight: bold;}")
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.arrange_btn)
        row.addWidget(self.make_btn)
        self.layout.addLayout(row)

        self.status_label = FCLabel('')
        self.status_label.setWordWrap(True)
        self.layout.addWidget(self.status_label)
        self.layout.addStretch(1)
