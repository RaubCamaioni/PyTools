# Round containers: press-on and screw-top lids

Approved 2026-11-15.

## Intent

`container_with_lid` (tool 268) and `silica_gel_container` (tool 379) are rectangular. Add circular
versions of both, each with a press-on lid and with a screw-top lid.

## Goals

Four new CadQuery models in `tools/models/`, each returning a body and its lid side by side as one
compound (two solids), registered in `tools/catalog.yaml` under `home/storage`:

| | Press-on lid | Screw-top lid |
|---|---|---|
| Plain | `round_container_press_lid` | `round_container_screw_lid` |
| Slotted for silica gel | `round_silica_gel_container_press_lid` | `round_silica_gel_container_screw_lid` |

## Non-goals

- Changing `container_with_lid`, `silica_gel_container` or `tools/container_with_lid_circle.py`
  (the last is rectangular despite its name; left alone).
- A slanted rim (`angle`) or a `fillet` parameter: neither suits a round screw lid.

## Approaches

1. **Four separate tools (picked).** Every existing model takes only numeric parameters, and the
   catalog is one tool per file, so this matches how the site already works.
2. One tool per shape with a lid-type switch. Needs a non-numeric parameter no model uses today.
3. Add a "round" switch to the two existing tools. Same problem, and it risks the working models.

## Design

- **Sizing:** `diameter` and `height` are the inside space. `thickness`, `clearance` and `top_ratio`
  carry over from the rectangular models with the same meaning.
- **Press-on:** the lid's skirt slips over a ledge on the body, as on the square box. Retention is a
  continuous ring bead on the body's ledge and a matching groove in the lid skirt (`ledge`,
  `ridge_top`, `ridge_bot` as multiples of `clearance`, like the original).
- **Screw-top:** male thread on the body's neck, female thread in the lid. Parameters `pitch` and
  `turns`; `clearance` is applied radially to the thread. Trapezoidal profile with 45 degree flanks
  so it prints without supports.
- **Slots (silica versions):** upright slots spaced evenly around the wall, straight slots across the
  floor and the lid top. The ledge or thread band stays solid. `slot`, `slot_gap`, `slot_length` and
  the 600-slot cap behave as in `silica_gel_container`.
- Each file is self-contained (models do not import each other), like the existing ones.

## Left to the builder

- Thread construction technique in CadQuery/OCC, and the exact bead/groove dimensions.
- How to verify: CadQuery is not installed on the dev machine; install it or use the sandbox image.
  Each model must build with defaults into exactly two valid solids, and the lid must fit the body
  without interference (boolean intersection of the assembled pair is empty).
