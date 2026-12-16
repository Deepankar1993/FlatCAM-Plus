# ##########################################################
# FlatCAM Evo: saved recipes per machine and material      #
# Pure Python. NO Qt. Unit-testable headlessly.            #
# MIT Licence                                              #
# ##########################################################
"""
A recipe is a named set of machine settings for one machine and one material:

* ``mill``  - isolation, CNC job, drilling, cutout and copper-clear values, stored per step type
              (the keys Job Automation steps use), always in millimetres;
* ``laser`` - the xTool Job values (line width, step, gap, kerf, engrave/score speed and power), mm.

Recipes live in one JSON file (``recipes.json`` in the user's FlatCAM folder). A few built-in
starting points are always listed; a user recipe with the same name replaces the built-in one.
"""
import copy
import re
import json
import os

from appAutomation import job_model as jm

KIND_MILL = "mill"
KIND_LASER = "laser"
FORMAT_VERSION = 1

# the step values a mill recipe owns, per step type
MILL_KEYS = {
    jm.ISOLATE: ("dia", "passes", "overlap"),
    jm.CNCJOB: ("z_cut", "z_move", "feedrate", "feedrate_z", "spindlespeed", "pp"),
    jm.DRILLCNCJOB: ("drillz", "travelz", "feedrate_z", "spindlespeed", "pp"),
    # cut_z is the through-board depth of the cutout's CNC job, not a cutout flag
    jm.CUTOUT: ("dia", "margin", "gapsize", "gaps", "cut_z"),
    jm.NCC: ("tooldia", "overlap", "margin"),
}
# the xTool Job values a laser recipe owns (XToolSettings field names)
LASER_KEYS = ("line_width", "step", "gap", "kerf", "engrave_speed", "engrave_power",
              "score_speed", "score_power_min", "score_power_max")
# mill values that are lengths or length/min feeds: converted when the project is in inches
LENGTH_KEYS = {"dia", "z_cut", "z_move", "feedrate", "feedrate_z", "drillz", "travelz",
               "margin", "gapsize", "cut_z", "tooldia"}
MM_PER_IN = 25.4


_PLAIN = re.compile(r"^[A-Za-z0-9_.,+\- ]*$")


def _plain(recipe, key, value):
    """A recipe value as stored: a number, or a plain word / number list (no Tcl specials).
    The job compiler quotes values too; this refuses an odd imported file up front."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError("recipe '%s': bad value for %s" % (recipe, key))
    if isinstance(value, str) and not _PLAIN.match(value):
        raise ValueError("recipe '%s': %s may only hold letters, digits and . , + - _" % (recipe, key))
    return value


class Recipe:
    __slots__ = ("name", "kind", "machine", "material", "notes", "settings", "builtin")

    def __init__(self, name, kind, machine="", material="", notes="", settings=None, builtin=False):
        self.name = str(name)
        self.kind = kind
        self.machine = str(machine or "")
        self.material = str(material or "")
        self.notes = str(notes or "")
        self.settings = copy.deepcopy(settings) if settings else {}
        self.builtin = builtin

    def label(self):
        return "%s (built-in)" % self.name if self.builtin else self.name

    def to_dict(self):
        return {"name": self.name, "kind": self.kind, "machine": self.machine,
                "material": self.material, "notes": self.notes,
                "settings": copy.deepcopy(self.settings)}

    @classmethod
    def from_dict(cls, d):
        """A recipe from a JSON dict; raises ValueError for one that cannot be used."""
        if not isinstance(d, dict) or not isinstance(d.get("name"), str) or not d["name"].strip():
            raise ValueError("recipe without a name")
        kind = d.get("kind")
        settings = d.get("settings")
        if kind not in (KIND_MILL, KIND_LASER) or not isinstance(settings, dict):
            raise ValueError("recipe '%s': bad kind or settings" % d.get("name"))
        clean = {}
        if kind == KIND_LASER:
            for k in LASER_KEYS:
                if k in settings:
                    clean[k] = float(settings[k])
        else:
            for st, keys in MILL_KEYS.items():
                vals = settings.get(st)
                if isinstance(vals, dict):
                    clean[st] = {k: _plain(d["name"], k, vals[k]) for k in keys if k in vals}
        return cls(d["name"].strip(), kind, d.get("machine", ""), d.get("material", ""),
                   d.get("notes", ""), clean)

    # ------------------------------------------------------------------ mill
    def apply_to_job(self, job):
        """Write this mill recipe's values into the matching steps of ``job`` (in its units).
        The CNC job that cuts a cutout gets the recipe's through-board depth (cut_z)."""
        if self.kind != KIND_MILL:
            raise ValueError("'%s' is a laser recipe" % self.name)
        f = 1.0 / MM_PER_IN if str(job.units).upper() == "IN" else 1.0
        cut_outputs = {s.params.get("outname") for s in job.steps if s.type == jm.CUTOUT}
        cut_z = self.settings.get(jm.CUTOUT, {}).get("cut_z")
        for step in job.steps:
            is_cut_cnc = step.type == jm.CNCJOB and step.params.get("name") in cut_outputs
            for k, v in self.settings.get(step.type, {}).items():
                # the cutout's CNC job never takes the isolation depth: only the recipe's cut_z
                if (step.type == jm.CUTOUT and k == "cut_z") or (is_cut_cnc and k == "z_cut"):
                    continue
                step.params[k] = _scale(k, v, f)
            if is_cut_cnc and cut_z is not None:
                step.params["z_cut"] = _scale("cut_z", cut_z, f)
        return job

    @classmethod
    def from_job(cls, name, job, machine="", material="", notes=""):
        """A mill recipe from the current values of a plan's steps (stored in mm)."""
        f = MM_PER_IN if str(job.units).upper() == "IN" else 1.0
        cut_outputs = {s.params.get("outname") for s in job.steps if s.type == jm.CUTOUT}
        settings = {}
        for step in job.steps:
            keys = MILL_KEYS.get(step.type)
            if not keys:
                continue
            if step.type == jm.CNCJOB and step.params.get("name") in cut_outputs:
                if step.params.get("z_cut") is not None:
                    settings.setdefault(jm.CUTOUT, {})["cut_z"] = _scale("cut_z", step.params["z_cut"], f)
                continue
            dst = settings.setdefault(step.type, {})
            for k in keys:      # the first step of each type defines the recipe
                if step.params.get(k) is not None and k not in dst:
                    dst[k] = _scale(k, step.params[k], f)
        settings = {k: v for k, v in settings.items() if v}
        if not settings:
            raise ValueError("The plan has no isolation, CNC job, drilling, cutout or copper-clear steps.")
        return cls(name, KIND_MILL, machine, material, notes, settings)

    # ----------------------------------------------------------------- laser
    @classmethod
    def from_laser_values(cls, name, values, machine="", material="", notes=""):
        return cls(name, KIND_LASER, machine, material, notes,
                   {k: float(values[k]) for k in LASER_KEYS if k in values})


def _scale(key, value, factor):
    """Convert a length/feed value by ``factor``; other values pass through."""
    if factor == 1.0 or key not in LENGTH_KEYS:
        return value
    if isinstance(value, str):      # NCC tool list: "0.5, 1.0"
        try:
            return ",".join("%g" % round(float(t) * factor, 6) for t in value.split(",") if t.strip())
        except ValueError:
            return value
    try:
        return round(float(value) * factor, 6)
    except (TypeError, ValueError):
        return value


# Starting points: tune them on a scrap piece first.
BUILTIN = [
    Recipe("3018 GRBL · FR4 1 oz · 0.2 mm V-bit", KIND_MILL, "3018 GRBL", "FR4 1 oz copper",
           "Starting point. 20-30 deg V-bit for isolation, 1 mm end mill for cutout, "
           "0.8 mm drill. Test on scrap first.",
           {jm.ISOLATE: {"dia": 0.2, "passes": 2, "overlap": 10.0},
            jm.CNCJOB: {"z_cut": -0.07, "z_move": 2.0, "feedrate": 150.0, "feedrate_z": 60.0,
                        "spindlespeed": 10000, "pp": "GRBL_11"},
            jm.DRILLCNCJOB: {"drillz": -1.8, "travelz": 2.0, "feedrate_z": 60.0,
                             "spindlespeed": 10000, "pp": "GRBL_11"},
            jm.CUTOUT: {"dia": 1.0, "margin": 0.0, "gapsize": 1.5, "gaps": "4", "cut_z": -1.7},
            jm.NCC: {"tooldia": "0.8", "overlap": 40.0, "margin": 1.0}}, builtin=True),
    Recipe("xTool M2 10 W · FR4 copper", KIND_LASER, "xTool M2 10 W", "FR4 copper",
           "The xTool Job defaults: score 300 mm/s at 85-90 %, engrave 600 mm/s at 90 %.",
           {"line_width": 0.05, "step": 0.04, "gap": 0.25, "kerf": 0.02,
            "engrave_speed": 600.0, "engrave_power": 90.0,
            "score_speed": 300.0, "score_power_min": 85.0, "score_power_max": 90.0}, builtin=True),
]


def get_builtin(kind):
    return next(r for r in BUILTIN if r.kind == kind)


class RecipeStore:
    """The built-in recipes plus the user's own, kept in one JSON file."""

    def __init__(self, path):
        self.path = path
        self.user = []
        self.problems = []      # messages about entries that could not be read
        self._kept = []         # entries this version cannot read: written back unchanged
        self._unreadable = False
        self.reload()

    def reload(self):
        self.user, self.problems, self._kept, self._unreadable = [], [], [], False
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            self._unreadable = True
            self.problems.append("Could not read %s: %s" % (self.path, e))
            return
        self.user, self._kept = self._parse(_entries(data))

    def _parse(self, entries):
        out, bad = [], []
        for d in entries:
            try:
                out.append(Recipe.from_dict(d))
            except Exception as e:
                bad.append(d)
                self.problems.append("Skipped a recipe: %s" % e)
        return out, bad

    def all(self, kind=None):
        mine = {r.name for r in self.user}
        lst = [r for r in BUILTIN if r.name not in mine] + list(self.user)
        return [r for r in lst if kind is None or r.kind == kind]

    def get(self, name):
        return next((r for r in self.all() if r.name == name), None)

    def put(self, recipe):
        """Add or replace (by name) a user recipe and save."""
        self.reload()           # another panel may have saved since this one read the file
        recipe.builtin = False
        self.user = [r for r in self.user if r.name != recipe.name] + [recipe]
        self.save()

    def delete(self, name):
        """Delete a user recipe; returns False for a built-in or unknown name."""
        self.reload()
        n = len(self.user)
        self.user = [r for r in self.user if r.name != name]
        if len(self.user) == n:
            return False
        self.save()
        return True

    def save(self):
        if self._unreadable and os.path.exists(self.path):
            # keep the file that could not be read instead of writing over it
            os.replace(self.path, self.path + ".bak")
            self._unreadable = False
            self.problems.append("The unreadable recipes file was kept as %s.bak" % self.path)
        _write_json(self.path, [r.to_dict() for r in self.user] + self._kept)

    def export(self, path, names=None):
        _write_json(path, [r.to_dict() for r in self.all() if names is None or r.name in names])

    def import_file(self, path):
        """Add every readable recipe in ``path`` (same name replaces); returns how many."""
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        self.reload()
        got, _bad = self._parse(_entries(data))
        for r in got:
            self.user = [u for u in self.user if u.name != r.name] + [r]
        if got:
            self.save()
        return len(got)


def _entries(data):
    entries = data.get("recipes") if isinstance(data, dict) else None
    return entries if isinstance(entries, list) else []


def _write_json(path, recipes):
    # write a temp file and swap it in, so a crash mid-write cannot wipe the saved recipes
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"version": FORMAT_VERSION, "recipes": recipes}, f, indent=2)
    os.replace(tmp, path)
