# ##########################################################
# FlatCAM Evo: recipe picker shared by Job Automation and  #
# xTool Job.                                               #
# MIT Licence                                              #
# ##########################################################
import os

from PyQt6 import QtWidgets, QtCore

from appGUI.GUIElements import FCComboBox, FCButton, FCLabel, FCEntry
from appAutomation import recipes as rc

import gettext
import appTranslation as fcTranslate
import builtins

fcTranslate.apply_language('strings')
if '_' not in builtins.__dict__:
    _ = gettext.gettext


def recipes_path(app):
    return os.path.join(app.data_path, 'recipes.json')


class RecipeBar(QtWidgets.QWidget):
    """A 'Recipe' row: a list of the saved recipes of one kind (picking one applies it) and a
    menu to save the current values as a recipe, delete, import or export recipes.

    ``apply_fn(recipe)`` applies a recipe; ``capture_fn(name, machine, material)`` returns a
    Recipe holding the plugin's current values (or raises ValueError with a message)."""

    NONE = 0    # combo row 0: no recipe picked

    def __init__(self, app, kind, apply_fn, capture_fn, parent=None):
        super().__init__(parent)
        self.app, self.kind = app, kind
        self.apply_fn, self.capture_fn = apply_fn, capture_fn
        self.store = rc.RecipeStore(recipes_path(app))

        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lbl = FCLabel('%s:' % _("Recipe"))
        lbl.setToolTip(_("Saved settings for one machine and material.\n"
                         "Picking a recipe fills in its values."))
        lay.addWidget(lbl)
        self.combo = FCComboBox()
        self.combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        lay.addWidget(self.combo, 1)
        self.menu_btn = FCButton('⋯')
        self.menu_btn.setToolTip(_("Save the current values as a recipe, delete, import or export recipes."))
        self.menu_btn.setMaximumWidth(30)
        menu = QtWidgets.QMenu(self.menu_btn)
        self.save_act = menu.addAction(_("Save current values as recipe..."), self.on_save)
        self.delete_act = menu.addAction(_("Delete this recipe"), self.on_delete)
        menu.addSeparator()
        menu.addAction(_("Import recipes..."), self.on_import)
        menu.addAction(_("Export recipes..."), self.on_export)
        self.menu_btn.setMenu(menu)
        lay.addWidget(self.menu_btn)

        self.refresh()
        self.combo.activated.connect(self.on_picked)

    # ----------------------------------------------------------------------
    def refresh(self, select=None):
        """Reload the file and refill the list; ``select`` names the recipe to show."""
        self.store.reload()
        for msg in self.store.problems:
            self.app.inform.emit('[WARNING_NOTCL] %s' % msg)
        current = select if select is not None else self.current_name()
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem(_("(choose a recipe)"), None)
        for r in self.store.all(self.kind):
            self.combo.addItem(r.label(), r.name)
            idx = self.combo.count() - 1
            tip = "\n".join(t for t in (r.machine and "%s: %s" % (_("Machine"), r.machine),
                                        r.material and "%s: %s" % (_("Material"), r.material),
                                        r.notes) if t)
            self.combo.setItemData(idx, tip, QtCore.Qt.ItemDataRole.ToolTipRole)
        idx = self.combo.findData(current) if current else -1
        self.combo.setCurrentIndex(idx if idx > 0 else self.NONE)
        self.combo.blockSignals(False)
        self._update_actions()

    def current_name(self):
        return self.combo.currentData() if self.combo.count() else None

    def current(self):
        name = self.current_name()
        return self.store.get(name) if name else None

    def _update_actions(self):
        r = self.current()
        self.delete_act.setEnabled(bool(r and not r.builtin))

    def pick(self, name):
        """Select and apply the recipe ``name``; returns False if there is none."""
        idx = self.combo.findData(name)
        if idx <= 0:
            return False
        self.combo.setCurrentIndex(idx)
        self.on_picked(idx)
        return True

    # ----------------------------------------------------------------------
    def on_picked(self, idx):
        self._update_actions()
        r = self.current()
        if r is None:
            return
        try:
            self.apply_fn(r)
        except Exception as e:
            self.app.inform.emit('[ERROR_NOTCL] %s: %s' % (_("Could not apply the recipe"), str(e)))
            return
        self.app.inform.emit('[success] %s: %s' % (_("Recipe applied"), r.name))

    def on_save(self):
        r = self.current()
        dlg = _SaveDialog(self, r.machine if r else "", r.material if r else "")
        if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        machine, material = dlg.values()
        name = "%s · %s" % (machine, material)
        old = self.store.get(name)
        if old is not None and not old.builtin:
            ret = QtWidgets.QMessageBox.question(
                self, _("Replace recipe?"), _("A recipe named '%s' exists. Replace it?") % name)
            if ret != QtWidgets.QMessageBox.StandardButton.Yes:
                return
        try:
            recipe = self.capture_fn(name, machine, material)
            self.store.put(recipe)
        except (ValueError, OSError) as e:
            self.app.inform.emit('[ERROR_NOTCL] %s: %s' % (_("Could not save the recipe"), str(e)))
            return
        self.refresh(select=name)
        self.app.inform.emit('[success] %s: %s' % (_("Recipe saved"), name))

    def on_delete(self):
        r = self.current()
        if r is None or r.builtin:
            return
        ret = QtWidgets.QMessageBox.question(self, _("Delete recipe?"),
                                             _("Delete the recipe '%s'?") % r.name)
        if ret != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.delete(r.name)
        except OSError as e:
            self.app.inform.emit('[ERROR_NOTCL] %s: %s' % (_("Could not delete the recipe"), str(e)))
        self.refresh(select="")

    def on_import(self):
        path, _f = QtWidgets.QFileDialog.getOpenFileName(self, _("Import recipes"), "",
                                                        _("Recipes (*.json);;All Files (*)"))
        if not path:
            return
        try:
            n = self.store.import_file(path)
        except Exception as e:
            self.app.inform.emit('[ERROR_NOTCL] %s: %s' % (_("Could not import recipes"), str(e)))
            return
        self.refresh()
        self.app.inform.emit('[success] %s: %d' % (_("Recipes imported"), n))

    def on_export(self):
        path, _f = QtWidgets.QFileDialog.getSaveFileName(self, _("Export recipes"), "recipes.json",
                                                        _("Recipes (*.json)"))
        if not path:
            return
        try:
            self.store.export(path)
        except OSError as e:
            self.app.inform.emit('[ERROR_NOTCL] %s: %s' % (_("Could not export recipes"), str(e)))
            return
        self.app.inform.emit('[success] %s: %s' % (_("Recipes exported to"), path))


class _SaveDialog(QtWidgets.QDialog):
    def __init__(self, parent, machine, material):
        super().__init__(parent)
        self.setWindowTitle(_("Save recipe"))
        form = QtWidgets.QFormLayout(self)
        self.machine = FCEntry()
        self.machine.set_value(machine)
        self.material = FCEntry()
        self.material.set_value(material)
        form.addRow(_("Machine") + ':', self.machine)
        form.addRow(_("Material") + ':', self.material)
        form.addRow(FCLabel(_("The recipe is listed as 'Machine · Material'.")))
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Save |
                                        QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def _ok(self):
        if self.values()[0] and self.values()[1]:
            self.accept()

    def values(self):
        return self.machine.get_value().strip(), self.material.get_value().strip()
