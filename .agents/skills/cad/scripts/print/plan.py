"""Print plans: a job's parts meshed, turned and checked, their filament slots, the full Bambu Studio
settings, and each plate's layout."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

from scipy.spatial import ConvexHull

from .bambu import BED_TEMPERATURE_KEYS, BambuStudio, Presets, setting
from .compensation import Compensation, conditions, own_settings, part_compensation
from .job import Job, PartSpec
from .layout import Footprint, Placement, Rect, outline_clear, pack
from .meshes import PrintMesh, load_mesh
from .orientation import CheckSettings, OrientationReport, check_orientation
from .profile import PrintProfile


EDGE_MARGIN_MM = 5.0
PART_GAP_MM = 8.0
# Bambu Studio moves a prime tower closer than this to the edge of the area every nozzle reaches.
TOWER_MARGIN_MM = 15.0
# The app's default tower corner, which no preset sets.
TOWER_DEFAULT_XY = (15.0, 220.0)
# Bambu's automatic tower brim reaches 8 mm on tall plates.
TOWER_BRIM_MM = 8.0
TOWER_SEARCH_STEP_MM = 5.0
MAX_PLATES = 36  # the most a Bambu Studio project holds; its command line crashes loading more
# Bambu Studio's default purge between two filaments, and to load or unload one (mm³).
PURGE_MM3 = 280
LOAD_UNLOAD_MM3 = 140
# Bambu Studio's advice for a support interface in another material: no gap between the interface
# and the part, a solid interface, and support layers that match the part's.
ZERO_GAP_INTERFACE = {
    "support_top_z_distance": "0",
    "support_bottom_z_distance": "0",
    "support_interface_spacing": "0",
    "support_interface_pattern": "rectilinear_interlaced",
    "independent_support_layer_height": "0",
}


class PlanError(ValueError):
    pass


@dataclass(frozen=True)
class Slot:
    number: int
    key: str
    preset: str
    colour: str
    material: str


@dataclass
class PartPlan:
    spec: PartSpec
    mesh: PrintMesh
    check: OrientationReport
    slot: Slot
    uses_interface: bool
    object_settings: dict[str, str] = field(default_factory=dict)
    compensation: list[Compensation] = field(default_factory=list)


@dataclass(frozen=True)
class Instance:
    part: int
    copy: int
    rect: Rect
    turned: bool


@dataclass
class PlatePlan:
    """A plate's parts, its prime tower when it prints one, the spot a tower takes on it either
    way, and warnings about the placements the job made itself."""

    name: str
    instances: list[Instance]
    tower: Rect | None
    tower_spot: Rect
    warnings: list[str] = field(default_factory=list)


@dataclass
class ProjectPlan:
    job: Job
    profile: PrintProfile
    parts: list[PartPlan]
    slots: list[Slot]
    plates: list[PlatePlan]
    settings: dict
    bed: Rect
    # For a calibration coupon, the compensation it measures ("hole" or "contour"): every part is
    # sliced with hole and contour compensation at 0.
    calibration: str | None = None

    @property
    def version(self) -> str:
        return str(self.settings.get("version", ""))

    def instance_name(self, instance: Instance) -> str:
        part = self.parts[instance.part]
        return part.spec.name if part.spec.copies == 1 else f"{part.spec.name} {instance.copy}"


def _rect(points: list[str] | str) -> Rect:
    """The bounding rectangle of Bambu's "XxY" corner lists."""
    if isinstance(points, str):
        points = points.split(",")
    xy = [tuple(float(v) for v in point.split("x")) for point in points if point]
    return Rect(min(x for x, _ in xy), min(y for _, y in xy), max(x for x, _ in xy), max(y for _, y in xy))


def _keep_outs(settings: dict) -> list[Rect]:
    """The bed's excluded rectangles: four corners each, in one list or comma-joined strings. A lone
    "0x0" means none; a fifth corner repeating the first only closes the outline."""
    rects = []
    for key in ("bed_exclude_area", "wrapping_exclude_area"):
        points = [point.strip() for entry in settings.get(key) or [] for point in entry.split(",") if point.strip()]
        for start in range(0, len(points) - len(points) % 4, 4):
            rect = _rect(points[start : start + 4])
            if rect.width > 0 and rect.depth > 0:
                rects.append(rect)
    return rects


def _slots(job: Job, profile: PrintProfile, material: Callable[[str], str]) -> tuple[list[Slot], dict[PartSpec, Slot]]:
    slots: dict[tuple[str, str], Slot] = {}
    by_part = {}
    for spec in job.parts:
        key = spec.filament or profile.filament
        if key not in profile.filaments:
            raise PlanError(f"part {spec.name!r} asks for filament {key!r}; the print profile has {', '.join(profile.filaments)}")
        filament = profile.filaments[key]
        colour = spec.colour or filament.colour
        if (key, colour) not in slots:
            slots[(key, colour)] = Slot(len(slots) + 1, key, filament.preset, colour, material(filament.preset))
        by_part[spec] = slots[(key, colour)]
    return list(slots.values()), by_part


def _tower(settings: dict, reach: Rect, keep_out: list[Rect]) -> tuple[Rect, Rect]:
    """Where the prime tower goes: the app's default corner, moved inside the area every nozzle
    reaches and onto the bed (the H2D's default x sits outside its right nozzle's reach, the default
    y beyond an A1 mini's bed), then to the nearest spot clear of the bed's excluded areas. The
    command line, unlike the app, does not move a tower that is out of place. The tower is kept as
    a square of the preset's tower width, which Bambu's ribbed tower stays within. Returns the
    tower and the area it keeps clear with its brim."""
    size = float(setting(settings.get("prime_tower_width", "35")))
    brim = float(setting(settings.get("prime_tower_brim_width", "-1")))
    brim = TOWER_BRIM_MM if brim < 0 else brim
    x0, y0 = reach.x0 + TOWER_MARGIN_MM, reach.y0 + TOWER_MARGIN_MM
    x1, y1 = reach.x1 - TOWER_MARGIN_MM - size, reach.y1 - TOWER_MARGIN_MM - size
    if x1 < x0 or y1 < y0:
        raise PlanError("the bed has no room for a prime tower")
    default = settings.get("wipe_tower_x"), settings.get("wipe_tower_y")
    x = float(setting(default[0])) if default[0] else TOWER_DEFAULT_XY[0]
    y = float(setting(default[1])) if default[1] else TOWER_DEFAULT_XY[1]
    x, y = min(max(x, x0), x1), min(max(y, y0), y1)

    def steps(low: float, high: float) -> list[float]:
        return [low + TOWER_SEARCH_STEP_MM * i for i in range(int((high - low) // TOWER_SEARCH_STEP_MM) + 1)] + [high]

    spots = sorted({(x, y), *((cx, cy) for cx in steps(x0, x1) for cy in steps(y0, y1))}, key=lambda p: math.hypot(p[0] - x, p[1] - y))
    for cx, cy in spots:
        tower = Rect(cx, cy, cx + size, cy + size)
        if not any(tower.grown(brim).overlaps(rect) for rect in keep_out):
            return tower, tower.grown(brim)
    raise PlanError("the bed has no room for a prime tower clear of its excluded areas")


def _reach(settings: dict) -> Rect:
    bed = _rect(settings["printable_area"])
    for area in settings.get("extruder_printable_area") or []:
        nozzle = _rect(area)
        bed = Rect(max(bed.x0, nozzle.x0), max(bed.y0, nozzle.y0), min(bed.x1, nozzle.x1), min(bed.y1, nozzle.y1))
    return bed


def _max_height(settings: dict) -> float:
    heights = [float(setting(settings["printable_height"]))]
    heights += [float(h) for h in settings.get("extruder_printable_height") or []]
    return min(heights)


def _outline(mesh: PrintMesh) -> list[tuple[float, float]]:
    """The convex outline of an oriented part seen from above, counter-clockwise, in coordinates
    measured from its footprint's low corner."""
    points = mesh.vertices[:, :2]
    return [(float(x), float(y)) for x, y in points[ConvexHull(points).vertices]]


def _too_big(plan_parts: list[PartPlan], item: Footprint, area: Rect, beside_tower: bool) -> PlanError:
    return PlanError(
        f"{plan_parts[item.key[0]].spec.name} ({item.width:.1f} x {item.depth:.1f} mm as printed) does not fit the plate: "
        f"its usable area is X {area.x0:g}..{area.x1:g} and Y {area.y0:g}..{area.y1:g} mm"
        + (", less the prime tower's corner" if beside_tower else "")
    )


def _pack_plates(
    plan_parts: list[PartPlan],
    job: Job,
    area: Rect,
    keep_out: list[Rect],
    tower: Rect,
    tower_keep_out: Rect,
    interface: Slot | None,
    bed: Rect,
    reach: Rect,
) -> list[PlatePlan]:
    """Each plate's parts laid out in ``area``. A part with ``at`` goes where the job puts it,
    anywhere on the ``bed``, and the rest are packed clear of its rectangle; a plate's own
    ``tower`` replaces the default spot, inside the ``reach`` of every nozzle. What the layout would
    have kept such a part or tower clear of is a warning on the plate, not a refusal: the job's
    placement is taken as given, and a convex outline says only that a part may be in the way."""
    brim = tower.x0 - tower_keep_out.x0

    def needs_tower(indices: set[int]) -> bool:
        slots = {plan_parts[i].slot.number for i in indices}
        if interface is not None and any(plan_parts[i].uses_interface for i in indices):
            slots.add(interface.number)
        return len(slots) > 1

    footprints: list[list[Footprint]] = []
    at: dict[int, tuple[float, float] | None] = {}
    index = 0
    for plate in job.plates:
        items = []
        for spec in plate.parts:
            at[index] = spec.at
            width, depth, _ = (float(v) for v in plan_parts[index].mesh.size)
            items += [Footprint((index, copy), width, depth, spec.turn) for copy in range(1, spec.copies + 1)]
            index += 1
        footprints.append(items)
    plates: list[PlatePlan] = []
    for plate, items in zip(job.plates, footprints):
        spot, spot_keep_out = tower, tower_keep_out
        warnings: list[str] = []
        if plate.tower is not None:
            where = f"plate {plate.name!r}: tower [{plate.tower[0]:g}, {plate.tower[1]:g}] puts the {tower.width:g} mm prime tower"
            spot = Rect(plate.tower[0], plate.tower[1], plate.tower[0] + tower.width, plate.tower[1] + tower.depth)
            spot_keep_out = spot.grown(brim)
            if not reach.contains(spot):
                raise PlanError(f"{where} outside X {reach.x0:g}..{reach.x1:g} and Y {reach.y0:g}..{reach.y1:g} mm, the area every nozzle reaches")
            if any(spot.overlaps(rect) for rect in keep_out):
                raise PlanError(f"{where} on an area of the bed the printer excludes")
            if not bed.contains(spot_keep_out) or any(spot_keep_out.overlaps(rect) for rect in keep_out):
                warnings.append(f"the prime tower's {brim:g} mm brim leaves the bed or overlaps an area the printer excludes")
        beside_tower = needs_tower({item.key[0] for item in items})
        fixed: list[Placement] = []
        for item in items:
            name, corner = plan_parts[item.key[0]].spec.name, at[item.key[0]]
            if corner is None:
                continue
            rect = Rect(corner[0], corner[1], corner[0] + item.width, corner[1] + item.depth)
            if not bed.contains(rect):
                raise PlanError(
                    f"{name} ({item.width:.1f} x {item.depth:.1f} mm as printed) at [{corner[0]:g}, {corner[1]:g}] spans "
                    f"X {rect.x0:.1f}..{rect.x1:.1f} and Y {rect.y0:.1f}..{rect.y1:.1f} mm; "
                    f"the bed is X {bed.x0:g}..{bed.x1:g} and Y {bed.y0:g}..{bed.y1:g} mm"
                )
            outline = [(x + rect.x0, y + rect.y0) for x, y in _outline(plan_parts[item.key[0]].mesh)]
            if not reach.contains(rect):
                warnings.append(f"{name} is partly outside the area every nozzle reaches")
            if beside_tower and not outline_clear(outline, spot):
                warnings.append(f"{name}'s outline overlaps the prime tower's reserved {spot.width:g} mm square; the printed tower is usually narrower")
            elif beside_tower and not outline_clear(outline, spot_keep_out):
                warnings.append(f"{name} is within {brim:g} mm of the prime tower's reserved square, where the tower's brim can reach")
            if not all(outline_clear(outline, rect) for rect in keep_out):
                warnings.append(f"{name} overlaps an area of the bed the printer excludes")
            warnings += [f"{name} and {plan_parts[other.key[0]].spec.name} are placed over each other's rectangle" for other in fixed if other.rect.overlaps(rect)]
            fixed.append(Placement(item.key, rect, False))
        remaining = [item for item in items if at[item.key[0]] is None]
        while True:
            reserve = needs_tower({item.key[0] for item in remaining} | {p.key[0] for p in fixed})
            blocked = keep_out + ([spot_keep_out] if reserve else []) + [p.rect for p in fixed]
            placed, remaining = pack(remaining, area, blocked, PART_GAP_MM)
            if remaining and not placed and not fixed:
                # Even the largest part does not fit an empty plate.
                raise _too_big(plan_parts, remaining[0], area, reserve)
            if remaining and not job.auto_plates:
                for item in remaining:
                    alone = needs_tower({item.key[0]})
                    if not pack([item], area, keep_out + ([spot_keep_out] if alone else []), PART_GAP_MM)[0]:
                        raise _too_big(plan_parts, item, area, alone)
                names = ", ".join(sorted({plan_parts[item.key[0]].spec.name for item in remaining}))
                raise PlanError(
                    f"plate {plate.name!r} is full: {names} do not fit beside the rest. Move them to another named plate."
                )
            name = plate.name if not plates or not job.auto_plates else f"{plate.name} {len(plates) + 1}"
            instances = [Instance(p.key[0], p.key[1], p.rect, p.turned) for p in [*fixed, *placed]]
            used = {i.part for i in instances}
            plates.append(PlatePlan(name, sorted(instances, key=lambda i: (i.part, i.copy)), spot if needs_tower(used) else None, spot, warnings))
            fixed, warnings = [], []
            if not remaining:
                break
    if job.auto_plates and len(plates) > 1:
        plates[0].name = f"{plates[0].name} 1"
    if len(plates) > MAX_PLATES:
        raise PlanError(f"{len(plates)} plates; a Bambu Studio project holds at most {MAX_PLATES}. Split the job.")
    return plates


def _project_settings(resolved: dict, profile: PrintProfile, slots: list[Slot], interface: Slot | None, system_process: dict, towers: list[Rect]) -> dict:
    """The project's settings; ``towers`` holds the spot a prime tower takes on each plate."""
    settings = dict(resolved)
    overrides: dict[str, object] = {"enable_support": "1", "support_type": profile.support_type, **profile.process_settings}
    if interface is not None:
        overrides.update(support_interface_filament=str(interface.number), **ZERO_GAP_INTERFACE)
    settings.update(overrides)
    settings["curr_bed_type"] = profile.bed_type
    # The command line crashes slicing several filaments when any slot lacks a colour.
    settings["filament_colour"] = [slot.colour for slot in slots]
    settings["filament_map"] = ["1"] * len(slots)
    # Slicing refuses purge tables not sized for every nozzle and pair of filaments, and the
    # settings export does not size them; the app fills them from Bambu's defaults the same way.
    nozzles, count = len(settings.get("nozzle_diameter") or ["0.4"]), len(slots)
    settings["flush_volumes_matrix"] = [
        "0" if row == column else str(PURGE_MM3) for _ in range(nozzles) for row in range(count) for column in range(count)
    ]
    settings["flush_volumes_vector"] = [str(LOAD_UNLOAD_MM3)] * (2 * count)
    settings["flush_multiplier"] = ["1"] * nozzles
    # The settings export leaves the nozzle list empty and slicing then finds no valid nozzle;
    # Bambu Studio's own projects list one nozzle of the chosen flow type per extruder.
    if not settings.get("extruder_nozzle_stats"):
        settings["extruder_nozzle_stats"] = [f"{volume}#1" for volume in settings.get("nozzle_volume_type", ["Standard"])]
    settings["wipe_tower_x"] = [f"{tower.x0:g}" for tower in towers]
    settings["wipe_tower_y"] = [f"{tower.y0:g}" for tower in towers]
    # Bambu Studio keeps a project's process value only when the key is listed here, and takes its
    # preset's or its own default for the rest. A preset file leaves out the settings it keeps at the
    # app's default (the gap closing radius among them), so those are compared with the resolved value.
    defaults = {**resolved, **system_process}
    changed = sorted(key for key, value in overrides.items() if key in defaults and defaults[key] != value)
    # One entry each for the process, every filament, then the printer.
    settings["different_settings_to_system"] = [";".join(changed), *[""] * len(slots), ""]
    return settings


def check_settings(presets: Presets, profile: PrintProfile, **options) -> CheckSettings:
    """The orientation checks' layer height, line width and support angle for this profile."""
    settings = {**presets.flat("machine", profile.printer), **presets.flat("process", profile.process), **profile.process_settings}
    return CheckSettings.from_settings(settings, **options)


def plan_project(job: Job, profile: PrintProfile, studio: BambuStudio, *, calibration: str | None = None) -> ProjectPlan:
    """Every part with its filament slot, support and compensation settings, laid out on its plates.
    ``calibration`` names the compensation a calibration coupon measures, and forces both to 0 for it,
    whatever the profile measured."""
    presets = studio.presets
    presets.require("machine", profile.printer)
    presets.require("process", profile.process)
    system_process = presets.flat("process", profile.process)
    process = {**system_process, **profile.process_settings}
    checks = check_settings(presets, profile)

    def material(preset: str) -> str:
        # Only the filaments a job uses need presets in this installation.
        return setting(presets.flat("filament", preset)["filament_type"])

    slots, slot_of = _slots(job, profile, material)

    loaded: dict = {}
    oriented: dict = {}
    parts: list[PartPlan] = []
    for spec in job.parts:
        if spec.file not in loaded:
            loaded[spec.file] = load_mesh(spec.file)
        key = (spec.file, spec.rotate)
        if key not in oriented:
            mesh = loaded[spec.file].oriented(spec.rotate)
            oriented[key] = (mesh, check_orientation(mesh, checks))
        mesh, check = oriented[key]
        parts.append(PartPlan(spec, mesh, check, slot_of[spec], False))

    interface = None
    if profile.support_interface is not None:
        filament = profile.filaments[profile.support_interface]
        interface_material = material(filament.preset)
        for part in parts:
            part.uses_interface = part.spec.support and part.check.needs_support and part.slot.material != interface_material
        if any(part.uses_interface for part in parts):
            interface = next((s for s in slots if (s.key, s.colour) == (filament.key, filament.colour)), None)
            if interface is None:
                interface = Slot(len(slots) + 1, filament.key, filament.preset, filament.colour, interface_material)
                slots.append(interface)
            for part in parts:
                if part.spec.support and not part.uses_interface:
                    # Support the check did not expect, or under the interface's own material, stays in
                    # the part's filament with the process's gaps: no second filament, no unplanned tower.
                    part.object_settings["support_interface_filament"] = "0"
    for part in parts:
        if not part.spec.support:
            part.object_settings["enable_support"] = "0"

    resolved = studio.resolved_settings(profile.printer, profile.process, [slot.preset for slot in slots])
    gaps = {**resolved, **process}
    for part in parts:
        if part.object_settings.get("support_interface_filament") == "0":
            part.object_settings.update({key: setting(gaps[key]) for key in ZERO_GAP_INTERFACE if key in gaps})
    temperatures = resolved.get(BED_TEMPERATURE_KEYS[profile.bed_type], [])
    for slot in slots:
        value = temperatures[slot.number - 1] if slot.number - 1 < len(temperatures) else None
        if value is not None and float(value) <= 0:
            raise PlanError(f"{slot.preset} cannot be printed on the {profile.bed_type} (Bambu sets no bed temperature for it)")

    bed = _rect(resolved["printable_area"])
    reach = _reach(resolved)
    area = Rect(reach.x0 + EDGE_MARGIN_MM, reach.y0 + EDGE_MARGIN_MM, reach.x1 - EDGE_MARGIN_MM, reach.y1 - EDGE_MARGIN_MM)
    max_height = _max_height(resolved)
    for part in parts:
        height = float(part.mesh.size[2])
        if height > max_height:
            raise PlanError(f"{part.spec.name} is {height:.1f} mm tall in this orientation; the printer takes {max_height:g} mm")
    keep_out = _keep_outs(resolved)
    tower, tower_keep_out = _tower(resolved, reach, keep_out)
    plates = _pack_plates(parts, job, area, keep_out, tower, tower_keep_out, interface, bed, reach)
    settings = _project_settings(resolved, profile, slots, interface, system_process, [plate.tower_spot for plate in plates])
    # Bambu Studio applies an object's own values over the project's, so an object carries its filament's
    # compensation where the two differ, and a calibration coupon always.
    calibrating = calibration is not None
    for part in parts:
        now = conditions(settings, part.slot.preset)
        part.compensation = part_compensation(profile, part.slot.key, now, calibrating=calibrating)
        part.object_settings.update(own_settings(part.compensation, settings, calibrating=calibrating))
    return ProjectPlan(job, profile, parts, slots, plates, settings, bed, calibration)


def plate_origin(index: int, plate_count: int, bed: Rect) -> tuple[float, float]:
    """Where Bambu Studio lays out plate ``index`` (0-based): a grid of square-ish columns, each a
    fifth of a bed apart."""
    columns = math.ceil(math.sqrt(plate_count))
    row, column = divmod(index, columns)
    return column * bed.x1 * 1.2, -row * bed.y1 * 1.2
