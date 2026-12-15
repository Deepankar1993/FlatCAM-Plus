"""Quick Plugins bar: a user-chosen set of plugin shortcuts in a toolbar (right side by
default; it can be dragged to any edge or floated like the other toolbars).

The bar holds plugin NAMES (option ``global_quick_plugins``), not the plugin actions: the
plugin actions are re-created when the layout changes (``App.init_tools``), so each button
looks its plugin up in the Plugins menu when clicked.
"""
from PyQt6 import QtCore, QtGui, QtWidgets

import gettext
import appTranslation as fcTranslate
import builtins

fcTranslate.apply_language('strings')
if '_' not in builtins.__dict__:
    _ = gettext.gettext

OPTION_KEY = 'global_quick_plugins'
ICON_PX = 24                   # every button icon is drawn at this size
BUTTON_W = 96                  # every button the same width when the bar is vertical
DEFAULT_QUICK_PLUGINS = ['xTool Job', 'Job Automation', 'Isolation', 'Drilling', 'Milling',
                         'Cutout', '2-Sided']


def plugin_name(action):
    """Menu text of a plugin action without the shortcut part and mnemonic '&'."""
    return action.text().split('\t')[0].replace('&', '').strip()


def plugin_actions(menu):
    """{name: QAction} of every plugin entry in ``menu`` (submenus included, in menu order)."""
    out = {}
    for act in menu.actions():
        if act.isSeparator():
            continue
        sub = act.menu()
        if sub is not None:
            out.update(plugin_actions(sub))
            continue
        name = plugin_name(act)
        if name and name not in out:
            out[name] = act
    return out


def clean_selection(selected, available):
    """``selected`` names kept in order, without duplicates and names that do not exist."""
    seen, out = set(), []
    for n in selected or []:
        if n in available and n not in seen:
            seen.add(n)
            out.append(n)
    return out


class QuickPluginsBar(QtWidgets.QToolBar):
    def __init__(self, app, parent=None):
        super().__init__(_('Quick Plugins Toolbar'), parent)
        self.app = app
        # (renamed from 'QuickPlugins_TB' when the default moved to the right, so a window
        # state saved with the bar on the left does not pull it back there)
        self.setObjectName('QuickPluginsR_TB')
        self.setOrientation(QtCore.Qt.Orientation.Vertical)
        self.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.setIconSize(QtCore.QSize(ICON_PX, ICON_PX))
        self.setStyleSheet("QToolBar{spacing:0px;}")
        self.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context_menu)
        self.orientationChanged.connect(self._on_orientation)
        self._buttons = {}

    # ------------------------------------------------------------------ data
    def _menu(self):
        return getattr(self.app.ui, 'menu_plugins', None)

    def available(self):
        menu = self._menu()
        return plugin_actions(menu) if menu is not None else {}

    def selection(self):
        opts = self.app.options
        sel = opts.get(OPTION_KEY)
        if sel is None:
            sel = list(DEFAULT_QUICK_PLUGINS)
        return clean_selection(sel, self.available())

    def set_selection(self, names):
        self.app.options[OPTION_KEY] = list(names)
        self.rebuild()

    # ------------------------------------------------------------------ UI
    def rebuild(self):
        """Re-create the buttons from the saved selection (after the plugins are installed)."""
        self.clear()
        self._buttons = {}
        avail = self.available()
        tb_icons = self._toolbar_icons()
        for name in self.selection():
            src = avail[name]
            act = QtGui.QAction(self._uniform_icon(tb_icons.get(name) or src.icon()), name, self)
            tip = src.toolTip() or name
            shortcut = src.text().split('\t')[1] if '\t' in src.text() else ''
            act.setToolTip('%s%s' % (tip, ('  (%s)' % shortcut) if shortcut and shortcut not in tip else ''))
            act.triggered.connect(lambda _c=False, n=name: self.run_plugin(n))
            self.addAction(act)
            self._buttons[name] = act
        self.addSeparator()
        edit = QtGui.QAction(self._uniform_icon(QtGui.QIcon(self.app.resource_location + '/gear32.png')),
                             _('Customize...'), self)
        edit.setToolTip(_('Choose which plugins are on this bar and their order.\n'
                          'Right click a button to remove it.'))
        edit.triggered.connect(self.on_customize)
        self.addAction(edit)
        self._size_buttons()

    def _toolbar_icons(self):
        """{button text: icon} of the main toolbars: their plugin icons are all 32 px, the menu
        icons are mixed sizes (or missing)."""
        out = {}
        for tb in self.app.ui.findChildren(QtWidgets.QToolBar):
            if tb is self:
                continue
            for a in tb.actions():
                txt = plugin_name(a)
                if txt and not a.icon().isNull() and txt not in out:
                    out[txt] = a.icon()
        return out

    def _uniform_icon(self, icon):
        """``icon`` drawn into an ICON_PX square (largest source size, scaled smoothly and
        centred), so every button shows the same size; a blank square when there is none."""
        px = ICON_PX
        canvas = QtGui.QPixmap(px, px)
        canvas.fill(QtCore.Qt.GlobalColor.transparent)
        if icon is not None and not icon.isNull():
            sizes = icon.availableSizes()
            big = max(sizes, key=lambda s: s.width() * s.height()) if sizes else QtCore.QSize(64, 64)
            src = icon.pixmap(big)
            if not src.isNull():
                src = src.scaled(px, px, QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                                 QtCore.Qt.TransformationMode.SmoothTransformation)
                p = QtGui.QPainter(canvas)
                p.drawPixmap((px - src.width()) // 2, (px - src.height()) // 2, src)
                p.end()
        return QtGui.QIcon(canvas)

    def run_plugin(self, name):
        act = self.available().get(name)
        if act is None:
            self.app.inform.emit('[WARNING_NOTCL] %s: %s' % (_("Plugin not found"), name))
            return
        act.trigger()

    def _on_orientation(self, orientation):
        self._size_buttons()

    def _size_buttons(self):
        """Same width for every button on a vertical bar (icon above the name)."""
        vertical = self.orientation() == QtCore.Qt.Orientation.Vertical
        for a in self.actions():
            w = self.widgetForAction(a)
            if isinstance(w, QtWidgets.QToolButton):
                if vertical:
                    w.setFixedWidth(BUTTON_W)
                else:
                    w.setMinimumWidth(0)
                    w.setMaximumWidth(16777215)

    def _on_context_menu(self, pos):
        menu = QtWidgets.QMenu(self)
        act = self.actionAt(pos)
        name = next((n for n, a in self._buttons.items() if a is act), None)
        if name is not None:
            sel = self.selection()
            i = sel.index(name)
            rem = menu.addAction('%s "%s"' % (_("Remove"), name))
            rem.triggered.connect(lambda: self.set_selection([n for n in sel if n != name]))
            if i > 0:
                up = menu.addAction(_("Move up"))
                up.triggered.connect(lambda: self.set_selection(sel[:i - 1] + [name, sel[i - 1]] + sel[i + 1:]))
            if i < len(sel) - 1:
                down = menu.addAction(_("Move down"))
                down.triggered.connect(lambda: self.set_selection(sel[:i] + [sel[i + 1], name] + sel[i + 2:]))
            menu.addSeparator()
        add = menu.addMenu(_("Add plugin"))
        current = set(self.selection())
        for n, a in self.available().items():
            if n in current:
                continue
            item = add.addAction(a.icon(), n)
            item.triggered.connect(lambda _c=False, n=n: self.set_selection(self.selection() + [n]))
        add.setEnabled(bool(add.actions()))
        menu.addAction(_('Customize...'), self.on_customize)
        menu.exec(self.mapToGlobal(pos))

    def on_customize(self):
        dlg = QuickPluginsDialog(self.available(), self.selection(), parent=self.app.ui)
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self.set_selection(dlg.result_names())


class QuickPluginsDialog(QtWidgets.QDialog):
    """Tick the plugins to show; drag them to set the order."""

    def __init__(self, available, selected, parent=None):
        super().__init__(parent)
        self.setWindowTitle(_('Quick Plugins'))
        self.resize(340, 520)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(QtWidgets.QLabel(_('Tick the plugins to show on the bar.\n'
                                         'Drag to change their order.')))
        self.list = QtWidgets.QListWidget()
        self.list.setDragDropMode(QtWidgets.QAbstractItemView.DragDropMode.InternalMove)
        names = list(selected) + [n for n in available if n not in selected]
        for n in names:
            it = QtWidgets.QListWidgetItem(available[n].icon(), n)
            it.setFlags(it.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable
                        | QtCore.Qt.ItemFlag.ItemIsDragEnabled)
            it.setCheckState(QtCore.Qt.CheckState.Checked if n in selected
                             else QtCore.Qt.CheckState.Unchecked)
            self.list.addItem(it)
        lay.addWidget(self.list)
        row = QtWidgets.QHBoxLayout()
        reset = QtWidgets.QPushButton(_('Defaults'))
        reset.clicked.connect(lambda: self._set_checked(DEFAULT_QUICK_PLUGINS))
        none = QtWidgets.QPushButton(_('Clear'))
        none.clicked.connect(lambda: self._set_checked([]))
        row.addWidget(reset)
        row.addWidget(none)
        row.addStretch()
        lay.addLayout(row)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                             | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def _set_checked(self, names):
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setCheckState(QtCore.Qt.CheckState.Checked if it.text() in names
                             else QtCore.Qt.CheckState.Unchecked)

    def result_names(self):
        return [self.list.item(i).text() for i in range(self.list.count())
                if self.list.item(i).checkState() == QtCore.Qt.CheckState.Checked]
