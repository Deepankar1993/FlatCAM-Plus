# ##########################################################
# FlatCAM Evo: one-click board to job - planning core      #
# Pure Python. NO Qt. Unit-testable headlessly.            #
# MIT Licence                                              #
# ##########################################################
"""
Board to Job: a folder of board files (or the objects already loaded) -> the layers found ->
a mill plan (isolation, drilling, cutout) or the xTool laser export, with a saved recipe.
"""
import os

from appAutomation import job_model as jm
from appAutomation import presets
from appAutomation import step_schema
from appPlugins.xtool_core.adapter import guess_layers

MILL = "mill"
LASER = "laser"

ROLE_LABELS = (("top_copper", "Top copper"), ("bottom_copper", "Bottom copper"),
               ("outline", "Outline"), ("drills", "Drills"))


def find_layers(gerber_names, excellon_names):
    """{role: object name or None} for top/bottom copper, outline and drills."""
    got = guess_layers(list(gerber_names), list(excellon_names))
    return {role: got.get(role) for role, _label in ROLE_LABELS}


PANEL_PREFIX = "panel-"


def pick_loaded(objects, selected=()):
    """The loaded objects Board to Job uses when no folder is given. ``objects``: [(name, kind)]
    in load order, kind 'gerber' / 'excellon' / other; ``selected``: the selected names.

    1. the selected Gerber / Excellon objects, when they include a top copper layer (a lone
       object left selected after loading - the app selects what it loads - is not a choice);
    2. else, when a Board Panel is loaded (its ``panel-F_Cu``), the panel's layers (``panel-*``),
       so the original boards loaded next to it are not picked by mistake; with several panels loaded ('panel-F_Cu' and 'panel-F_Cu_1'), none:
       source 'several_panels' - the user selects the one to use;
    3. else every loaded Gerber / Excellon.
    Returns (gerber names, excellon names, source), source 'selected', 'panel', 'several_panels' or 'all'."""
    from appAutomation.panel_layout import PANEL_NAMES
    objs = [(n, k) for n, k in objects if k in ("gerber", "excellon")]
    chosen = [o for o in objs if o[0] in set(selected)]
    source = "selected"
    if not find_layers([n for n, k in chosen if k == "gerber"], [])["top_copper"]:
        top = PANEL_PREFIX + PANEL_NAMES["top_copper"]
        # the collection names a repeated 'panel-F_Cu' 'panel-F_Cu_1', 'panel-F_Cu_2' ...
        tops = [n for n, k in objs if k == "gerber" and
                (n == top or (n.rpartition("_")[0] == top and n.rpartition("_")[2].isdigit()))]
        if len(tops) > 1:
            chosen, source = [], "several_panels"
        elif tops:
            chosen, source = [o for o in objs if o[0].startswith(PANEL_PREFIX)], "panel"
        else:
            chosen, source = objs, "all"
    return ([n for n, k in chosen if k == "gerber"], [n for n, k in chosen if k == "excellon"], source)


def files_needed(machine, gerber_paths, drill_paths):
    """The files a machine's job uses: the mill plan needs top copper, outline and drills only;
    the xTool job also uses the bottom copper, legends and masks, so it keeps them all."""
    if machine != MILL:
        return list(gerber_paths), list(drill_paths)
    layers = find_layers([os.path.basename(p) for p in gerber_paths],
                         [os.path.basename(p) for p in drill_paths])
    keep = {layers.get(r) for r in ("top_copper", "outline", "drills")} - {None}
    return ([p for p in gerber_paths if os.path.basename(p) in keep],
            [p for p in drill_paths if os.path.basename(p) in keep])


def problems(machine, layers):
    """Messages that stop the job: the layers the machine needs and did not get."""
    out = []
    if not layers.get("top_copper"):
        out.append("No top copper layer found (a name like '-F_Cu', '.gtl' or 'top copper').")
    if machine == LASER and not layers.get("outline"):
        out.append("The xTool job needs the board outline (a name like '-Edge_Cuts', '.gm1' or 'outline').")
    return out


def notes(machine, layers):
    """What the job will leave out, for the status line."""
    out = []
    if machine == MILL:
        if layers.get("bottom_copper"):
            out.append("Bottom copper is not milled (one-sided plan); use Job Automation or xTool Job "
                       "for two-sided boards.")
        if not layers.get("drills"):
            out.append("No drill file: no drilling.")
        if not layers.get("outline"):
            out.append("No outline: no cutout.")
    return out


def mill_plan(layers, out_dir, recipe=None, units="MM"):
    """The isolation (+ drilling + cutout when those layers exist) plan of a board, with the
    recipe's values and every other value at its step default."""
    bindings = {presets.TOP_COPPER: layers["top_copper"]}
    if layers.get("drills"):
        bindings[presets.DRILLS] = layers["drills"]
    if layers.get("outline"):
        bindings[presets.OUTLINE] = layers["outline"]
    job = presets.build_from_objects("iso_drill_cutout", bindings, out_dir, None)
    job.units = units
    if recipe is not None:
        recipe.apply_to_job(job)
    for step in job.steps:
        for k, v in step_schema.default_params(step.type).items():
            step.params.setdefault(k, v)
    return job


def default_out_dir(board_folder, project_file=None):
    """<board folder>/job, or next to the project, or '' when neither is known."""
    if board_folder:
        return os.path.join(board_folder, "job")
    if project_file:
        return os.path.join(os.path.dirname(project_file), "job")
    return ""
