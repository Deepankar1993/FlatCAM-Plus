
from PyQt6 import QtWidgets
from PyQt6.QtCore import Qt

from appGUI.GUIElements import FCLabel, GLay, FCFrame, FCDoubleSpinner, FCSpinner, FCEntry, FCComboBox, RadioSet
from appGUI.preferences.OptionsGroupUI import OptionsGroupUI

import gettext
import appTranslation as fcTranslate
import builtins

fcTranslate.apply_language('strings')
if '_' not in builtins.__dict__:
    _ = gettext.gettext


class ToolsXToolPrefGroupUI(OptionsGroupUI):
    def __init__(self, app, parent=None):
        super(ToolsXToolPrefGroupUI, self).__init__(self, parent=parent)

        self.setTitle(str(_("xTool Job")))
        self.decimals = app.decimals
        self.options = app.options

        # #############################################################################################################
        # Laser Frame
        # #############################################################################################################
        self.laser_label = FCLabel('%s' % _("Laser"), color='blue', bold=True)
        self.layout.addWidget(self.laser_label)

        laser_frame = FCFrame()
        self.layout.addWidget(laser_frame)
        laser_grid = GLay(v_spacing=5, h_spacing=3)
        laser_frame.setLayout(laser_grid)

        row = 0
        # Line width
        self.lw_label = FCLabel('%s:' % _("Line width"))
        self.lw_label.setToolTip(_("Width of the laser line, in mm."))
        self.lw_entry = self._dspin(0.001, 5.0, 0.01, 3)
        laser_grid.addWidget(self.lw_label, row, 0)
        laser_grid.addWidget(self.lw_entry, row, 1)
        row += 1

        # Step
        self.step_label = FCLabel('%s:' % _("Step"))
        self.step_label.setToolTip(_("Distance between consecutive laser lines when filling, in mm."))
        self.step_entry = self._dspin(0.001, 5.0, 0.01, 3)
        laser_grid.addWidget(self.step_label, row, 0)
        laser_grid.addWidget(self.step_entry, row, 1)
        row += 1

        # Gap
        self.gap_label = FCLabel('%s:' % _("Gap"))
        self.gap_label.setToolTip(_("Copper gap (clearance) to cut around traces and pads, in mm.\n"
                                    "Recommended range 0.20 - 0.30; must not be smaller than the line width."))
        self.gap_entry = self._dspin(0.001, 5.0, 0.01, 3)
        laser_grid.addWidget(self.gap_label, row, 0)
        laser_grid.addWidget(self.gap_entry, row, 1)
        row += 1

        # Margin
        self.margin_label = FCLabel('%s:' % _("Margin"))
        self.margin_label.setToolTip(_("Margin around the board, in mm."))
        self.margin_entry = self._dspin(0.0, 1000.0, 0.5, 3)
        laser_grid.addWidget(self.margin_label, row, 0)
        laser_grid.addWidget(self.margin_entry, row, 1)
        row += 1

        # Mark diameter
        # NOTE: a double spinner is used here instead of an editable combo because FCComboBox.set_value()
        # only does text matching; the xTool plugin panel offers the 0.8 / 1.0 / 1.2 / 3.175 combo.
        self.mark_dia_label = FCLabel('%s:' % _("Mark diameter"))
        self.mark_dia_label.setToolTip(_("Diameter of the alignment marks, in mm.\n"
                                         "Typical values: 0.8, 1.0, 1.2, 3.175."))
        self.mark_dia_entry = self._dspin(0.1, 50.0, 0.1, 3)
        laser_grid.addWidget(self.mark_dia_label, row, 0)
        laser_grid.addWidget(self.mark_dia_entry, row, 1)
        row += 1

        # Flip method
        self.flip_method_label = FCLabel('%s:' % _("Flip method"))
        self.flip_method_label.setToolTip(_("How the board is aligned after flipping it for the second side."))
        self.flip_method_radio = RadioSet([{'label': _('Align by eye'), 'value': 'eye'},
                                           {'label': _('Pin jig'), 'value': 'pin'}], compact=True)
        laser_grid.addWidget(self.flip_method_label, row, 0)
        laser_grid.addWidget(self.flip_method_radio, row, 1)
        row += 1

        # Flip direction
        self.flip_dir_label = FCLabel('%s:' % _("Flip direction"))
        self.flip_dir_label.setToolTip(_("Axis around which the board is flipped."))
        self.flip_dir_radio = RadioSet([{'label': _('Left–right'), 'value': 'lr'},
                                        {'label': _('Top–bottom'), 'value': 'tb'}], compact=True)
        laser_grid.addWidget(self.flip_dir_label, row, 0)
        laser_grid.addWidget(self.flip_dir_radio, row, 1)
        row += 1

        # Output folder
        self.out_dir_label = FCLabel('%s:' % _("Output folder"))
        self.out_dir_label.setToolTip(_("Default folder for the exported job files.\n"
                                        "Leave empty to be asked each time."))
        self.out_dir_entry = FCEntry()
        laser_grid.addWidget(self.out_dir_label, row, 0)
        laser_grid.addWidget(self.out_dir_entry, row, 1)

        # #############################################################################################################
        # CNC Frame
        # #############################################################################################################
        self.cnc_label = FCLabel('%s' % _("CNC"), color='green', bold=True)
        self.layout.addWidget(self.cnc_label)

        cnc_frame = FCFrame()
        self.layout.addWidget(cnc_frame)
        cnc_grid = GLay(v_spacing=5, h_spacing=3)
        cnc_frame.setLayout(cnc_grid)

        row = 0
        # Preprocessor
        self.pp_label = FCLabel('%s:' % _("Preprocessor"))
        self.pp_label.setToolTip(_("The preprocessor that dictates the G-code dialect."))
        self.pp_cb = FCComboBox()
        self.pp_cb.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.pp_cb.setSizePolicy(QtWidgets.QSizePolicy.Policy.MinimumExpanding,
                                 QtWidgets.QSizePolicy.Policy.Preferred)
        self.pp_cb.addItems(self.options["tools_drill_preprocessor_list"])
        for it in range(self.pp_cb.count()):
            self.pp_cb.setItemData(it, self.pp_cb.itemText(it), Qt.ItemDataRole.ToolTipRole)
        cnc_grid.addWidget(self.pp_label, row, 0)
        cnc_grid.addWidget(self.pp_cb, row, 1)
        row += 1

        def add_row(label, tip, widget_attr, widget):
            nonlocal row
            lbl = FCLabel('%s:' % label)
            lbl.setToolTip(tip)
            setattr(self, widget_attr, widget)
            cnc_grid.addWidget(lbl, row, 0)
            cnc_grid.addWidget(widget, row, 1)
            row += 1

        add_row(_("Drill Z"), _("Drilling depth (negative), in mm."),
                "drill_z_entry", self._dspin(-1000.0, 0.0, 0.1, self.decimals))
        add_row(_("Drill feed"), _("Feedrate while drilling, in mm/min."),
                "drill_feed_entry", self._dspin(0.0, 100000.0, 10.0, 2))
        spindle = FCSpinner()
        spindle.set_range(0, 1000000)
        spindle.set_step(100)
        add_row(_("Spindle speed"), _("Spindle speed in RPM."), "spindle_entry", spindle)
        add_row(_("Outline Z"), _("Total outline cut depth (negative), in mm."),
                "outline_z_entry", self._dspin(-1000.0, 0.0, 0.1, self.decimals))
        add_row(_("Outline depth/pass"), _("Depth of cut per pass when milling the outline, in mm."),
                "outline_dpp_entry", self._dspin(0.0, 1000.0, 0.05, self.decimals))
        add_row(_("Outline feed"), _("Feedrate while milling the outline, in mm/min."),
                "outline_feed_entry", self._dspin(0.0, 100000.0, 10.0, 2))
        add_row(_("Outline tool dia"), _("Diameter of the outline milling tool, in mm."),
                "outline_tooldia_entry", self._dspin(0.0, 100.0, 0.1, self.decimals))
        add_row(_("Safe Z"), _("Travel height used between operations, in mm."),
                "safe_z_entry", self._dspin(-1000.0, 1000.0, 0.5, self.decimals))

        GLay.set_common_column_size([laser_grid, cnc_grid], 0)

        self.layout.addStretch()

    @staticmethod
    def _dspin(lo, hi, step, decimals):
        w = FCDoubleSpinner()
        w.set_precision(decimals)
        w.set_range(lo, hi)
        w.setSingleStep(step)
        return w
