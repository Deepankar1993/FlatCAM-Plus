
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

        # Kerf offset
        self.kerf_label = FCLabel('%s:' % _("Kerf offset"))
        self.kerf_label.setToolTip(_("Moves every score (trace isolation) line this much further away\n"
                                     "from the copper, for the laser kerf, in mm. Default 0.02."))
        self.kerf_entry = self._dspin(0.0, 1.0, 0.005, 3)
        laser_grid.addWidget(self.kerf_label, row, 0)
        laser_grid.addWidget(self.kerf_entry, row, 1)
        row += 1

        # Laser power / speed written into job.txt
        for attr, text, tip, lo, hi, step in (
                ('engrave_speed', _("Engrave speed"),
                 _("xTool Studio engrave speed for pad rings, the edge band and mark rings, in mm/s.\n"
                   "The M2 10 W module engraves at up to 600 mm/s."),
                 1.0, 600.0, 10.0),
                ('engrave_power', _("Engrave power"),
                 _("xTool Studio engrave power for pad rings, the edge band and mark rings, in %."),
                 0.0, 100.0, 1.0),
                ('score_speed', _("Score speed"),
                 _("xTool Studio score speed for the trace isolation lines, in mm/s.\n"
                   "The M2 10 W module scores at up to 300 mm/s."),
                 1.0, 300.0, 10.0),
                ('score_power_min', _("Score power from"),
                 _("Lower end of the score power range written into job.txt, in %."),
                 0.0, 100.0, 1.0),
                ('score_power_max', _("Score power to"),
                 _("Upper end of the score power range written into job.txt, in %."),
                 0.0, 100.0, 1.0)):
            lbl = FCLabel('%s:' % text)
            lbl.setToolTip(tip)
            entry = self._dspin(lo, hi, step, 1)
            setattr(self, attr + '_label', lbl)
            setattr(self, attr + '_entry', entry)
            laser_grid.addWidget(lbl, row, 0)
            laser_grid.addWidget(entry, row, 1)
            row += 1

        # Margin
        self.margin_label = FCLabel('%s:' % _("Margin"))
        self.margin_label.setToolTip(_("Margin around the board, in mm."))
        self.margin_entry = self._dspin(0.0, 1000.0, 0.5, 3)
        laser_grid.addWidget(self.margin_label, row, 0)
        laser_grid.addWidget(self.margin_entry, row, 1)
        row += 1

        # Mark drill / ring / keep-out (no fixed limits: tiny marks on crowded boards, big pin
        # holes where there is room)
        # NOTE: a double spinner is used here instead of an editable combo because FCComboBox.set_value()
        # only does text matching; the xTool plugin panel offers the 0.8 / 1.0 / 1.2 / 3.175 combo.
        self.mark_dia_label = FCLabel('%s:' % _("Mark drill"))
        self.mark_dia_label.setToolTip(_("Registration mark hole (drill) diameter, in mm. Default 0.8.\n"
                                         "Under 0.8 mm works as a visual mark, but thin pins bend."))
        self.mark_dia_entry = self._dspin(0.001, 1000.0, 0.1, 3)
        laser_grid.addWidget(self.mark_dia_label, row, 0)
        laser_grid.addWidget(self.mark_dia_entry, row, 1)
        row += 1

        self.mark_ring_label = FCLabel('%s:' % _("Mark copper ring"))
        self.mark_ring_label.setToolTip(_("Copper ring around the mark hole, in mm. Default 0.3;\n"
                                          "under 0.3 mm etching may eat it away."))
        self.mark_ring_entry = self._dspin(0.001, 1000.0, 0.05, 3)
        laser_grid.addWidget(self.mark_ring_label, row, 0)
        laser_grid.addWidget(self.mark_ring_entry, row, 1)
        row += 1

        self.mark_keepout_label = FCLabel('%s:' % _("Mark keep-out"))
        self.mark_keepout_label.setToolTip(_("Bare keep-out beyond the ring, in mm (burned; no copper or\n"
                                             "score lines inside). Default 0.5."))
        self.mark_keepout_entry = self._dspin(0.0, 1000.0, 0.1, 3)
        laser_grid.addWidget(self.mark_keepout_label, row, 0)
        laser_grid.addWidget(self.mark_keepout_entry, row, 1)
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
        self.flip_dir_label = FCLabel('%s:' % _("Flip axis"))
        self.flip_dir_label.setToolTip(_("The bottom layer is mirrored about the board outline's centre\n"
                                         "line: Left-right = the vertical line, Top-bottom = the horizontal one."))
        self.flip_dir_radio = RadioSet([{'label': _('Left–right'), 'value': 'lr'},
                                        {'label': _('Top–bottom'), 'value': 'tb'}], compact=True)
        laser_grid.addWidget(self.flip_dir_label, row, 0)
        laser_grid.addWidget(self.flip_dir_radio, row, 1)
        row += 1

        # Mark placement
        self.mark_place_label = FCLabel('%s:' % _("Mark placement"))
        self.mark_place_label.setToolTip(_("Where the registration marks go.\n"
                                           "Outside: beyond the board outline.\n"
                                           "Inside (auto): free spots inside the board, found automatically.\n"
                                           "Manual: positions typed in or picked on the canvas."))
        self.mark_place_radio = RadioSet([{'label': _('Outside'), 'value': 'outside'},
                                          {'label': _('Inside (auto)'), 'value': 'inside'},
                                          {'label': _('Manual'), 'value': 'manual'}],
                                         compact=True)
        laser_grid.addWidget(self.mark_place_label, row, 0)
        laser_grid.addWidget(self.mark_place_radio, row, 1)
        row += 1

        # Output folder
        self.out_dir_label = FCLabel('%s:' % _("Output folder"))
        self.out_dir_label.setToolTip(_("Default folder for the exported job files.\n"
                                        "A relative name such as 'xtool-out' is created in the folder\n"
                                        "of the saved project file. Leave empty to be asked each time."))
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
