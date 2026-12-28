# Print handoff

Read this when the user wants to print: a Bambu Studio project 3MF, a slice check, a check of a print orientation, a fit coupon, or measuring the printer's hole and contour compensation. The fdm-design skill owns the design reasoning behind orientation, supports and fits, including the fit rule; this file covers the tool.

## Tool

`scripts/print` writes one Bambu Studio project per print job, checks each part in its print orientation, and can slice the project with the installed Bambu Studio's command line. Run it from the design project's root with the workbench's interpreter (the skill's Running the tools):

```bash
python <cad>/scripts/print project prints/jig.print.json --slice
python <cad>/scripts/print project outputs/bracket.step --rotate 180 0 0 --slice
python <cad>/scripts/print slice prints/jig.3mf
python <cad>/scripts/print check outputs/bracket.step --rotate 0 90 0
python <cad>/scripts/print coupon -o prints/pin-ladder.step --diameter 10 --clearances 0.1 0.2 0.3 0.4
python <cad>/scripts/print coupon -o coupons/petg-holes.step --calibrate holes --diameter 3 --filament PETG --slice
python <cad>/scripts/print save-compensation coupons/petg-holes.3mf --filament PETG --hole 0.1
python <cad>/scripts/print profile
python <cad>/scripts/print presets H2D 0.4 PETG
```

`--format json` gives machine-readable output; `--help` on each command lists every option. Bambu Studio must be installed; set `bambu_studio` in the personal print profile or the `BAMBU_STUDIO` environment variable when it is not in its usual place. Another interpreter that lacks its libraries gets an error saying to use the workbench's.

## The personal print profile

Printer, process, build plate, filaments, colours and supports are stored once per user in `~/.cad-pilot/print-profile.json`, outside every repository. Every job uses it; a job's `profile` table overrides it for that project, except `bambu_studio`, which belongs to the machine. The job's table is merged onto the saved profile key by key, so whatever the job leaves out still applies: leaving a filament out of the job's `filaments` does not remove it, and the saved support interface filament is still used. To print a job without the interface, set `{"support": {"interface_filament": null}}` in its `profile`.

```json
{
  "printer": "Bambu Lab H2D 0.4 nozzle",
  "process": "0.20mm Standard @BBL H2D",
  "bed_type": "High Temp Plate",
  "filament": "PETG",
  "filaments": {
    "PETG": {
      "preset": "Bambu PETG Basic @BBL H2D 0.4 nozzle",
      "colour": "#9E9E9E",
      "compensation": {
        "Bambu Lab H2D 0.4 nozzle": {
          "hole": {
            "mm": 0.1, "measured": "2026-10-31", "resolution": 0.003, "slice_closing_radius": 0.01,
            "process": "0.20mm Standard @BBL H2D", "filament_preset": "Bambu PETG Basic @BBL H2D 0.4 nozzle"
          }
        }
      }
    },
    "PLA": {"preset": "Bambu PLA Basic @BBL H2D", "colour": "#FFFFFF"}
  },
  "support": {"type": "tree(auto)", "interface_filament": "PLA"},
  "process_settings": {"resolution": "0.003", "slice_closing_radius": "0.01"}
}
```

- `printer`, `process` and each filament `preset` are Bambu Studio system preset names; `presets` lists the installed ones, and `profile` checks that every name exists.
- `bed_type` is one of Cool Plate, Engineering Plate, High Temp Plate (smooth PEI), Textured PEI Plate or Supertack Plate. Projects refuse a filament that Bambu gives no bed temperature on that plate.
- `filament` names the default entry of `filaments`; parts pick another by its key.
- `support.type` is `tree(auto)` or `normal(auto)`. `interface_filament` names a filament printed as the support's contact layer under parts in another material, such as PLA under PETG, which peels off cleanly.
- `process_settings` are Bambu process settings applied to every project, written as text the way Bambu Studio writes them (`"wall_loops": "4"`, not `4`, which Bambu ignores). Bambu Studio shows them, and the support settings, as changes to the process preset, including settings no preset file holds, such as the closing radius. Hole and contour compensation (`xy_hole_compensation`, `xy_contour_compensation`, `enable_circle_compensation`) are refused here: they are measured per printer and filament.
- A filament's `compensation` holds what calibration coupons measured, by printer preset: `hole` and `contour`, each with `mm` (per side, as Bambu applies it), the date `measured`, and what the coupon's project sliced with: its `resolution`, `slice_closing_radius` and `process`, and the `filament_preset`. `save-compensation` writes it; do not type or change values by hand. Deleting a `hole` or `contour` entry is safe: that compensation is then unmeasured until it is measured again.

When the file is missing, ask the user, one plain question at a time, which printer and nozzle, quality, filament and colour, build plate and supports they use, then write it and run `profile`. Do not infer these from 3MFs in Downloads, another project or the example above.

## Print jobs

A job file, conventionally `<name>.print.json` beside the project's print outputs, lists named plates and the part files on each. Paths are relative to the job file, with either separator, so a job written on Windows also works on macOS; a root or drive is refused. One job writes one 3MF, by default `<name>.3mf` beside the job, or its `output`. For a handoff, put all its parts in one job, so the user gets one 3MF, and name each plate for what it holds and when to print it, as `Fit test - print first` does below; slice it and read every plate's result before handing the file over. A calibration coupon keeps the project of its own that `coupon --calibrate` writes.

```json
{
  "name": "F2 jig",
  "output": "f2-jig.3mf",
  "profile": {"filaments": {"PETG": {"colour": "#688197"}}},
  "plates": [
    {"name": "Fit test - print first", "parts": [
      {"file": "../outputs/coupon.step", "rotate": [180, 0, 0]},
      {"file": "../outputs/pin-ladder.step"}
    ]},
    {"name": "Frame", "parts": [{"file": "../outputs/frame.step"}]},
    {"name": "Posts", "parts": [{"file": "../outputs/post.step", "rotate": [180, 0, 0], "copies": 4, "support": false}]}
  ]
}
```

- Named plates hold exactly their parts. When they do not fit, the command fails and names the parts, rather than moving them to another plate or file. A job with `parts` instead of `plates` packs them onto as few plates as they need, named after the job.
- Part fields: `file` (STEP, STP or STL), `name` (default: the file name), `rotate` (`[x, y, z]` degrees about the fixed axes, applied X, then Y, then Z), `copies`, `filament` (a profile filament key), `colour` (`#RRGGBB`, a filament slot of its own), `support` (default true), `turn` (default true: the layout may turn the part a quarter turn about Z to fit) and `at` (below).
- A part with `at` (`[x, y]`) is not packed: it goes where the job says, which keeps a placement the user made in Bambu Studio, as `{"file": "../outputs/rail.step", "rotate": [0, 0, 45], "at": [12, 10]}` keeps a long rail lying corner to corner. `at` is the low corner of the part's bounding rectangle after `rotate`, in millimetres from the bed's front-left corner, as the report's `bed_xy_mm` gives it; Bambu Studio stores a transform instead, so work the corner out from the saved project's mesh and transform. It needs a named plate and a single copy, is never turned, and may sit anywhere on the bed, including inside the edge margin the layout keeps. A placed part that leaves the bed is refused. The plate carries a warning when a placed part's convex outline overlaps the prime tower's reserved square or comes within its brim, overlaps an area the printer excludes or another placed part's rectangle, or leaves the area every nozzle reaches; relay those and check the plate's slice.
- Plate fields: `name`, `parts` and `tower` (`[x, y]`), the low corner of that plate's prime tower, as the saved project's `wipe_tower_x` and `wipe_tower_y` hold it for the plate. It must be inside the area every nozzle reaches and off the areas the printer excludes, and is otherwise taken as given. The layout reserves the preset's full tower width, which the printed tower is usually narrower than, so a placed part can clear the tower in the app and still draw the warning here.
- A turned part is set down with its lowest point on the bed. Keep the model's functional frame in source; the job holds the print placement.
- A STEP file prints as one object. Several solids in it print where the file places them, so give an assembly's parts their own files.
- Supports are on in every project with the profile's type, and Bambu Studio adds them only where the orientation needs them. A part's `support: false` turns them off for it (the fdm-design skill says when), and the report warns when a part that needs support has it off. Parts that need support and are printed in another material than the interface get the interface with no gap. A plate whose parts use two filaments gets a prime tower of the preset's tower width, placed on the bed inside the area every nozzle reaches and clear of the bed's excluded areas, and the layout keeps parts clear of it.

## Hole and contour compensation

Bambu Studio's X-Y hole compensation grows every hole a layer encloses by its value on each side (0.1 mm turns a 6.0 mm hole into 6.2 mm) and leaves the outer size alone; X-Y contour compensation moves the outer edge, such as a peg's, the same way. The two are independent. The fdm-design skill's fit rule says why holes print small and why one offset per side corrects it; under that rule these two settings are the only correction for it.

`project` gives each part the value measured for its filament on the profile's printer, or 0 when none is, so parts in different filaments on one plate each get their filament's values. Where that differs from the value the project slices with, it is written as the object's own Bambu Studio setting, which Bambu Studio applies over the project's; a part with nothing measured normally shows no compensation of its own. The report lists, per part, both values and whether each is measured (with its date) or unmeasured, and warns when the process preset, the part's filament preset, the resolution or the closing radius differs from those the value was measured with: it holds only with those, so measure again or put them back.

To measure a filament's compensation:

1. Run the pre-print checks in the fdm-design skill (dry filament, flow dynamics, elephant foot), then ask the user which real part they will test with, near the size their fits use: for holes, a smooth pin such as a dowel pin, a drill bit's shank or a gauge pin, not a screw, whose thread bites and makes a snug fit hard to judge; for pegs, a hole of known size, such as a bearing's bore. Have them measure it with calipers: `--diameter` is that measurement, not the nominal size (an M3 screw, for one, measures about 2.9 mm).
2. `coupon --calibrate holes` writes a bar of holes; `--calibrate pegs` writes a row of pegs on a base. Each rung is the part's diameter plus one compensation value on each side (`--values`, by default 0 to 0.25 mm for holes and -0.15 to 0.1 mm for pegs), marked with as many dimples as its place in the row. It writes the STEP and a project 3MF beside it, sliced with hole and contour compensation forced to 0 whatever the profile holds. Give the user the dimple legend from the report with the 3MF.
3. The user prints it and tries the part: the hole it fits snugly without wobble, or the peg that fits the hole that way. That rung's value is the compensation. A part that fits none needs another range of `--values`.
4. `save-compensation coupons/petg-holes.3mf --filament PETG --hole 0.1` (`--contour` for pegs) shows what it would record for the profile's printer: the value, today's date, and the process, filament preset, resolution and closing radius the coupon's project sliced with. It takes the project the coupon command wrote and named in its report, and refuses any other: one that is not a calibration coupon, one that measures the other compensation, one whose objects do not slice the measured compensation at 0, or one made for another printer or filament. Ask the user, then run it again with `--write`.
5. Print a part that uses the hole again to confirm it, and repeat for each filament.

## Orientation checks

`project` checks every part in its job orientation, and `check` checks one part in any orientation, with the profile's layer height, line width and support angle. Each check reports numbers with locations in the model's own coordinates and heights above the bed:

- Bed contact: area and number of separate contact islands; undersides a little above the bed, which print on support or air, usually a bed face split into two heights.
- Overhangs: area tilted past 45 degrees from vertical (a review trigger), and area past the slicer's support angle (needs support), by region.
- Flat undersides: a bridge, held from below on opposite sides, with its span; an overhang, held on one side, with how far it reaches out; or an island, held nowhere. Each reports the material above it, so a thin wall laid on its side shows as a thin shelf. A bridge spanning at least 5 mm is flagged for review; `check --bridge-limit` sets another span for that command, and `project` always uses 5 mm.
- Walls thinner than two line widths in sampled layer outlines, with their thickness and the heights they run through. Thin places are found on a raster, then measured across the outline itself on lines 5 degrees apart through points spaced along their middle, counting only lines that cross the material about square-on, so a line that cuts off the corner of a thicker wall does not count. A place is listed when any of those measures under two line widths, and its thickness is that of its thinnest part, taken as the second thinnest measurement so that one stray line does not set it: a straight wall reads within 0.1% of its thickness wherever the raster falls, walls that cross or turn a corner read as thick as the walls themselves, a tapered wall reads near its thin end, a thin rib on a thin wall reads as the rib, and a wall at least two line widths thick is not listed. A thin rib or spur on such a wall is listed when it reaches out at least about 3 mm (0.3 mm thick) to 1.5 mm (0.6 mm thick); a shorter one only sometimes, when the wall is within about a raster pitch of two line widths. A sharp tip, whose faces meet at under about 25 degrees, is listed near its point, where it is thinner than two line widths; blunter corners are not. A large place is measured at a bounded number of points at each raster depth, so a part of it less than about a raster pitch thinner than the rest can read as the rest. Where no line across a place is found, the raster's own estimate stands, which can read up to two raster pitches thin. Thin places shorter than 1 mm, such as chamfer and fillet edges, are counted rather than listed.
- Holes the sampled layer outlines enclose: those narrower than the larger of 1 mm and 2.5 nozzle diameters, measured as the widest round pin that fits, with the heights they run through; and those that open to the outside at a neighbouring sampled height, with both heights. Small holes shallower than 1 mm, such as marking dimples, are counted rather than listed, and holes under about two raster pitches across are not seen.

These are measurements of one orientation, not a printability verdict. Compare orientations with `check --rotate` before choosing one, and keep fit faces off bridges and support contact.

## Slice check

`--slice` or `slice` slices every plate with Bambu Studio's command line, in a temporary data folder that leaves the app's own settings alone, and reports each plate's estimated time, filament per slot, support time, whether it printed a prime tower, and Bambu's warnings. Every plate is reported. When a run fails, crashes, logs crossing toolpaths or takes more than 30 minutes, the plates not yet accounted for are sliced one at a time, so each problem lands on its own plate. A plate that takes more than 30 minutes on its own is reported as failed, and the plates after it as not sliced rather than tried, so a command line that hangs costs about an hour, not half an hour a plate. The exit code is 1 when any plate failed or has crossing toolpaths, which the app only warns about. When the command line crashes on macOS, the report names the function it crashed in, from the system's crash report. Slicing opens no window. The times and weights are the slicer's estimates, not a measured print.

`slice` also checks projects saved by Bambu Studio itself, which carry their full settings like the projects this tool writes.

## Fit coupons

`coupon` without `--calibrate` writes a STEP of a bar with round holes for a part of the nominal `--diameter`, one hole per diametral clearance, each marked with as many dimples as its place in the list; `--peg` also writes a peg at the nominal diameter. It finds the clearance a fit needs, so print it in a project like any part, with the measured compensation applied. Print it flat with the real mating part or the peg, record which dimple count fits, and keep that result with the project's notes and print configuration. Calibration coupons, which measure the compensation itself, are described above.

## Reporting

- Give the user the 3MF path every time; the tool prints it last as `3MF: <path>`, also when slicing or opening the written project then fails. Open the project in Bambu Studio with `--open` when the user wants to see it or print it.
- Report the profile used, each plate's parts and any warning on a plate, the compensation each part slices with and any warning about it, the orientation numbers and flags that matter for the design, and the slice results. Name a check that did not run as not checked.

## Limits

- Bambu Studio and its system presets only; presets the user saved in the app are not read.
- A project holds at most 36 plates.
- Part meshes must be closed solids: every edge shared by exactly two triangles, and every triangle facing out of the material, as a separate shell facing inwards does only when it is a void inside another. Separate solids in one file or body are counted and flagged. STEP faces are meshed to within 0.01 mm, and the mesh is kept in the cad tools' user cache (`CAD_PILOT_CACHE`), named by the file's contents, so checking the same STEP again skips meshing.
- The layout packs bounding rectangles: it does not nest parts, and a part placed with `at` keeps its whole rectangle from the others.
