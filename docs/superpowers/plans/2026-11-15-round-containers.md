# Round Containers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Four circular CadQuery container models: plain and slotted-for-silica-gel, each with a press-on lid and with a screw-top lid.

**Architecture:** One self-contained file per model in `tools/models/` (models never import each other; the silica files repeat the geometry of their plain counterpart, as `silica_gel_container.py` repeats `container_with_lid.py`). Each file exposes `body(...)` and `lid(...)` returning one `cq.Solid` each **in the closed, assembled position** (body floor on z=0, lid on top of it, both on the Z axis), plus the tool function, which flips the lid open-side-up, drops it to z=0, moves it aside in +X and returns both as one compound.

**Tech Stack:** Python 3.10, CadQuery >= 2.3 (OCC), numpy, pytest.

**Spec:** `docs/superpowers/specs/2026-11-15-round-containers-design.md`

## Global Constraints

- Tool function name == file name == catalog key. Parameters are all `float` with defaults; return type `cq.Workplane` wrapping `cq.Compound.makeCompound([body, lid])` (exactly 2 solids, body first).
- First docstring line is the site's description: one sentence, plain words.
- `diameter` and `height` are the inside space of the closed container.
- Print orientation: both parts sit flat on z=0 with the open side up; lid centre at x = 1.2 x the larger outer diameter.
- No `angle`, no `fillet` parameter. Do not touch `container_with_lid.py`, `silica_gel_container.py`, `tools/container_with_lid_circle.py`.
- Catalog entries go in `tools/catalog.yaml` in alphabetical position among the `models/` entries, `categories: [home/storage]`, no `description` key (models use the docstring).
- No git commits: the user has not asked for any. Leave changes in the working tree.
- Environment (once, before Task 1): create a venv outside the repo and install `cadquery` and `pytest`; run tests from the repo root with `<venv>/Scripts/python -m pytest test/test_round_containers.py -v`.

## Review Focus

1. Tiny container (`diameter=8, height=5`): must build two valid solids, or raise `ValueError` with a plain message; never an OCC crash or an invalid solid.
2. Screw `turns` below 1 or `pitch` so large the thread band exceeds `height`: clamp (`turns >= 1`, band <= body wall height) rather than produce a neck taller than the body.
3. `clearance=0` and `ridge_top=ridge_bot=0`: press-on model still builds (skip the bead and groove when their radial size is 0).
4. Slot settings that leave no room (`slot_length` > wall height, `slot` wider than the floor): that surface gets no slots; the model still builds.
5. Slot count explosion (`diameter=150, slot=0.5, slot_gap=0.4`): `ValueError` mentioning `600`, raised before any cutting.

Each is pinned by a test in the task that owns the code (below).

## Shared test helpers (written in Task 1, reused after)

`test/test_round_containers.py` starts with:

```python
import sys, pathlib, importlib
import cadquery as cq
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "tools" / "models"))

def load(name):
    return importlib.import_module(name)

def solids(wp):
    out = wp.val().Solids()
    assert len(out) == 2 and all(s.isValid() for s in out)
    return out

def overlap(a, b):
    return a.intersect(b).Volume()

def cavity(diameter, height, z0):
    """The promised inside space, 0.2 mm shy on every side."""
    return cq.Solid.makeCylinder(diameter / 2 - 0.2, height - 0.4, cq.Vector(0, 0, z0 + 0.2))
```

---

### Task 1: `round_container_press_lid`

**Files:**
- Create: `tools/models/round_container_press_lid.py`
- Create: `test/test_round_containers.py`
- Modify: `tools/catalog.yaml` (entry `round_container_press_lid`, tags `[container, round, lid, snap, storage]`)

**Interfaces (produces):**

```python
def body(diameter, height, thickness, ledge, clearance, top_ratio, ridge) -> cq.Solid
def lid(diameter, height, thickness, ledge, clearance, top_ratio, ridge) -> cq.Solid   # assembled position
def round_container_press_lid(
    diameter: float = 30.0, height: float = 20.0, thickness: float = 2.0, ledge: float = 5.0,
    clearance: float = 0.1, top_ratio: float = 0.3, ridge_top: float = 2.0, ridge_bot: float = 3.0,
) -> cq.Workplane
```

Geometry (same arithmetic as `container_with_lid`, on radii): `r = diameter/2`, `R = r + thickness`, `total = height + 2*thickness + ledge`, `lower = total*(1 - top_ratio)`, `upper = total*top_ratio`. Clamp `top_ratio` so both `lower` and `upper` are at least `thickness + ledge + 1`.
- Body: cup of outer radius `R`, height `lower`, floor `thickness`. The top `ledge` mm of the wall is cut back from outside to radius `r + (thickness - clearance)/2`. Bead: a ring revolved on that cut-back surface at mid-ledge, half-ellipse section, radial size `clearance*ridge_bot`, axial half-height `ledge/8`.
- Lid (assembled): cup of outer radius `R`, height `upper`, open side down, rim resting on the body's shoulder, so it spans z from `lower - ledge` to `lower - ledge + upper`. Its lowest `ledge` mm is cut back from inside to radius `r + (thickness + clearance)/2`. Groove: same ring, radial size `clearance*ridge_top`, cut at the bead's height.
- Build both by revolving a 2D profile; skip bead/groove when its radial size is 0.

- [ ] **Step 1: Write the failing tests** (after the helpers above)

```python
PRESS = dict(diameter=30.0, height=20.0, thickness=2.0, ledge=5.0, clearance=0.1, top_ratio=0.3)

def test_press_builds_two_solids_side_by_side():
    m = load("round_container_press_lid")
    b, l = solids(m.round_container_press_lid())
    bb, lb = b.BoundingBox(), l.BoundingBox()
    assert abs(bb.xlen - 34) < 0.7 and abs(bb.zlen - 29 * 0.7) < 0.01   # bead may widen xlen slightly
    assert abs(bb.zmin) < 1e-6 and abs(lb.zmin) < 1e-6
    assert lb.xmin > bb.xmax

def test_press_lid_fits_and_keeps_inside_space():
    m = load("round_container_press_lid")
    b, l = m.body(**PRESS, ridge=0.1), m.lid(**PRESS, ridge=0.2)       # bead smaller than groove
    assert overlap(b, l) < 0.01
    c = cavity(30, 20, 2)
    assert overlap(b, c) < 0.01 and overlap(l, c) < 0.01

def test_press_default_bead_snaps():
    m = load("round_container_press_lid")
    b, l = m.body(**PRESS, ridge=0.3), m.lid(**PRESS, ridge=0.2)       # defaults: bead 0.3, groove 0.2
    assert 0 < overlap(b, l) < 5

@pytest.mark.parametrize("kw", [dict(diameter=8, height=5), dict(clearance=0), dict(ridge_top=0, ridge_bot=0)])
def test_press_edge_cases_build(kw):
    solids(load("round_container_press_lid").round_container_press_lid(**kw))
```

- [ ] **Step 2: Run, expect FAIL** with `ModuleNotFoundError: round_container_press_lid`.
- [ ] **Step 3: Implement the three functions** in `tools/models/round_container_press_lid.py`. Docstring first line: "A round box and its lid side by side; the lid presses over the box's rim and a ring bead holds it."
- [ ] **Step 4: Run, expect all 6 PASS.**
- [ ] **Step 5: Add the catalog entry.** Verify: `python -c "import yaml;d=yaml.safe_load(open('tools/catalog.yaml'));print(d['round_container_press_lid'])"` prints the entry.

---

### Task 2: `round_container_screw_lid`

**Files:**
- Create: `tools/models/round_container_screw_lid.py`
- Modify: `test/test_round_containers.py`, `tools/catalog.yaml` (tags `[container, round, lid, screw, thread, jar]`)

**Interfaces (produces):**

```python
def thread(radius, pitch, turns, depth, crest, inward: bool) -> cq.Solid   # helical ridge on a cylinder of this radius, z from 0
def body(diameter, height, thickness, pitch, turns, clearance) -> cq.Solid
def lid(diameter, height, thickness, pitch, turns, clearance) -> cq.Solid  # assembled position
def round_container_screw_lid(
    diameter: float = 30.0, height: float = 20.0, thickness: float = 2.0,
    pitch: float = 3.0, turns: float = 2.0, clearance: float = 0.1,
) -> cq.Workplane
```

Geometry (jar style: plain cup, the lid is wider than the body). `top_ratio` does not apply to this lid and is not a parameter.
- `r = diameter/2`, `R = r + thickness`. Thread: `depth = 0.3*pitch`, crest width `0.2*pitch`, 45 degree flanks (root width `0.8*pitch`), right-handed.
- `band = pitch*(turns + 1)`; clamp `turns >= 1`, then reduce `turns` until `band <= height`; `pitch` is clamped to at least 1.
- Body: cup, outer radius `R`, total height `thickness + height` (floor `thickness`). Male thread on the outside, radius `R` to `R + depth`, occupying the top `band`, starting `pitch/2` below the rim.
- Lid (assembled): top plate `thickness` thick whose underside rests on the body rim (z = `thickness + height`); skirt inner radius `R + depth + clearance`, skirt length `band`, outer radius `R + depth + clearance + thickness`. Female thread projects inward by `depth` (to `R + clearance`), same profile with the crest narrowed by `2*clearance`, axially placed mid-way between the male turns when the lid is fully seated.
- Thread construction is the implementer's choice (sweep the trapezoid along `cq.Wire.makeHelix` with an auxiliary-spine/Frenet sweep, or loft/ruled sections). Requirements: union with the cup gives one valid solid; thread ends are trimmed flat inside the band (intersect with an annular band), nothing pokes past the rim or below the skirt.

- [ ] **Step 1: Write the failing tests**

```python
SCREW = dict(diameter=30.0, height=20.0, thickness=2.0, pitch=3.0, turns=2.0, clearance=0.1)

def test_screw_builds_two_solids_side_by_side():
    m = load("round_container_screw_lid")
    b, l = solids(m.round_container_screw_lid())
    bb, lb = b.BoundingBox(), l.BoundingBox()
    assert abs(bb.zlen - 22) < 0.01 and abs(lb.zlen - 11) < 0.01        # lid: 2 + band 9
    assert abs(lb.xlen - (34 + 2 * (0.9 + 0.1 + 2))) < 0.05
    assert abs(bb.zmin) < 1e-6 and abs(lb.zmin) < 1e-6 and lb.xmin > bb.xmax

def test_screw_lid_fits_and_keeps_inside_space():
    m = load("round_container_screw_lid")
    b, l = m.body(**SCREW), m.lid(**SCREW)
    assert overlap(b, l) < 0.01
    c = cavity(30, 20, 2)
    assert overlap(b, c) < 0.01 and overlap(l, c) < 0.01

def test_screw_threads_engage():
    """Lifting the lid straight up must collide: the threads overlap radially."""
    m = load("round_container_screw_lid")
    b, l = m.body(**SCREW), m.lid(**SCREW)
    assert overlap(b, l.translate(cq.Vector(0, 0, 1.5))) > 1

def test_screw_unscrews():
    """Turning 90 degrees while rising a quarter pitch stays clear."""
    m = load("round_container_screw_lid")
    b, l = m.body(**SCREW), m.lid(**SCREW)
    moved = l.rotate(cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), 90).translate(cq.Vector(0, 0, 0.75))
    assert overlap(b, moved) < 0.01

@pytest.mark.parametrize("kw", [dict(diameter=8, height=5), dict(turns=0.2), dict(pitch=30), dict(clearance=0)])
def test_screw_edge_cases_build(kw):
    solids(load("round_container_screw_lid").round_container_screw_lid(**kw))
```

If `test_screw_unscrews` fails with the lid turning the other way (-90), the thread is left-handed: fix the thread, not the test.

- [ ] **Step 2: Run, expect the new tests FAIL** with `ModuleNotFoundError`.
- [ ] **Step 3: Implement** in `tools/models/round_container_screw_lid.py`. Docstring first line: "A round jar and its screw-on lid side by side; the thread prints without supports."
- [ ] **Step 4: Run, expect all PASS.** Also confirm the default build takes under 20 s (sandbox time is limited); if not, simplify the thread construction.
- [ ] **Step 5: Add the catalog entry**, verify as in Task 1.

---

### Task 3: `round_silica_gel_container_press_lid`

**Files:**
- Create: `tools/models/round_silica_gel_container_press_lid.py` (Task 1's `body`/`lid` copied in, plus slots)
- Modify: `test/test_round_containers.py`, `tools/catalog.yaml` (tags `[silica, gel, desiccant, container, round, slotted, snap]`)

**Interfaces (produces):** `body` and `lid` as in Task 1, plus

```python
MAX_SLOTS = 600
def grid(span, pitch) -> list[float]                                   # copy from silica_gel_container.py
def segments(start, end, longest, gap) -> tuple[list[float], float]    # copy from silica_gel_container.py
def wall_slots(part, radius, z0, z1, thickness, slot, gap, longest) -> tuple[cq.Solid, int]
def disc_slots(part, radius, z, thickness, slot, gap, longest) -> tuple[cq.Solid, int]
def slot_counts(...) -> int      # total for both parts, computed without cutting
def round_silica_gel_container_press_lid(
    diameter: float = 40.0, height: float = 30.0, thickness: float = 2.0,
    slot: float = 2.0, slot_gap: float = 2.0, slot_length: float = 12.0, ledge: float = 5.0,
    clearance: float = 0.1, top_ratio: float = 0.3, ridge_top: float = 2.0, ridge_bot: float = 3.0,
) -> cq.Workplane
```

Slot rules (clamps as in `silica_gel_container`: `slot >= 0.5`, `slot_gap >= 0.4`, `slot_length >= 2*slot + slot_gap`):
- **Wall:** upright slots, `count = floor(2*pi*(radius) / (slot + gap))` evenly around (radius = outer wall radius), split along z with `segments(z0, z1, longest, gap)`; none if the segment length is below `slot`. Body wall range: `thickness + gap/2` to `lower - ledge - gap`. Lid wall range: above its cut-back band (`ledge + gap` from its rim) up to `gap/2` below its top plate. Cut as radial through-cuts, round-ended.
- **Disc (body floor and lid top):** straight parallel slots at `x` in `grid(2*(r - gap) - slot, slot + gap)`; each runs along y across the chord at that x inside radius `r - gap`, split with `segments`; pieces shorter than `slot` dropped. Never cuts into the wall.
- Compute the total count first; above `MAX_SLOTS` raise `ValueError(f"more than {MAX_SLOTS} slots: use a wider slot or slot_gap, or a smaller container")`.
- Batch each surface's cutters into one compound before cutting (one boolean per surface).

- [ ] **Step 1: Write the failing tests**

```python
def test_silica_press_is_slotted_and_still_closes():
    plain, m = load("round_container_press_lid"), load("round_silica_gel_container_press_lid")
    kw = dict(diameter=40.0, height=30.0)
    b, l = solids(m.round_silica_gel_container_press_lid(**kw))
    pb, pl = solids(plain.round_container_press_lid(**kw))
    assert b.Volume() < 0.9 * pb.Volume() and l.Volume() < 0.97 * pl.Volume()
    assert abs(b.BoundingBox().zlen - pb.BoundingBox().zlen) < 0.01      # rim untouched
    # mating band solid: the top `ledge` (5 mm) of the body is identical to the plain one
    top = pb.BoundingBox().zmax
    band = cq.Solid.makeCylinder(40, 5, cq.Vector(0, 0, top - 5))
    assert abs(b.intersect(band).Volume() - pb.intersect(band).Volume()) < 0.01

def test_silica_press_slot_cap():
    m = load("round_silica_gel_container_press_lid")
    with pytest.raises(ValueError, match="600"):
        m.round_silica_gel_container_press_lid(diameter=150, slot=0.5, slot_gap=0.4)

@pytest.mark.parametrize("kw", [dict(diameter=8, height=5), dict(slot_length=500), dict(slot=30)])
def test_silica_press_edge_cases_build(kw):
    solids(load("round_silica_gel_container_press_lid").round_silica_gel_container_press_lid(**kw))
```

`body`/`lid` here take the Task 1 arguments plus `slot, slot_gap, slot_length` (keyword) and return the slotted part.

- [ ] **Step 2: Run, expect FAIL** with `ModuleNotFoundError`.
- [ ] **Step 3: Implement.** Docstring: first line "A round press-lid box for silica gel packets: the wall, floor and lid are cut with slots so air reaches the packets."; then the parameter paragraph adapted from `silica_gel_container`.
- [ ] **Step 4: Run, expect all PASS**; default build under 30 s.
- [ ] **Step 5: Add the catalog entry**, verify.

---

### Task 4: `round_silica_gel_container_screw_lid`

**Files:**
- Create: `tools/models/round_silica_gel_container_screw_lid.py` (Task 2's geometry plus Task 3's slot functions, copied in)
- Modify: `test/test_round_containers.py`, `tools/catalog.yaml` (tags `[silica, gel, desiccant, container, round, slotted, screw, thread]`)

**Interfaces (produces):** Task 2's `thread`/`body`/`lid` and Task 3's slot functions, plus

```python
def round_silica_gel_container_screw_lid(
    diameter: float = 40.0, height: float = 30.0, thickness: float = 2.0,
    slot: float = 2.0, slot_gap: float = 2.0, slot_length: float = 12.0,
    pitch: float = 3.0, turns: float = 2.0, clearance: float = 0.1,
) -> cq.Workplane
```

Slots: body floor (disc), body wall from `thickness + gap/2` up to `gap` below the thread band, lid top plate (disc, inside radius `r - gap`). The lid skirt and the body's thread band stay solid.

- [ ] **Step 1: Write the failing tests**

```python
def test_silica_screw_is_slotted_and_thread_intact():
    plain, m = load("round_container_screw_lid"), load("round_silica_gel_container_screw_lid")
    kw = dict(diameter=40.0, height=30.0)
    b, l = solids(m.round_silica_gel_container_screw_lid(**kw))
    pb, pl = solids(plain.round_container_screw_lid(**kw))
    assert b.Volume() < 0.95 * pb.Volume() and l.Volume() < pl.Volume()
    band = cq.Solid.makeCylinder(40, 9, cq.Vector(0, 0, 32 - 9))         # the top 9 mm of the body
    assert abs(b.intersect(band).Volume() - pb.intersect(band).Volume()) < 0.01

def test_silica_screw_slot_cap():
    m = load("round_silica_gel_container_screw_lid")
    with pytest.raises(ValueError, match="600"):
        m.round_silica_gel_container_screw_lid(diameter=150, slot=0.5, slot_gap=0.4)

@pytest.mark.parametrize("kw", [dict(diameter=8, height=5), dict(height=10), dict(slot=30)])
def test_silica_screw_edge_cases_build(kw):
    solids(load("round_silica_gel_container_screw_lid").round_silica_gel_container_screw_lid(**kw))
```

- [ ] **Step 2: Run, expect FAIL** with `ModuleNotFoundError`.
- [ ] **Step 3: Implement.** Docstring first line: "A round screw-lid jar for silica gel packets: the wall, floor and lid top are cut with slots so air reaches the packets."
- [ ] **Step 4: Run the whole file, expect all PASS**; default build under 30 s.
- [ ] **Step 5: Add the catalog entry**, verify. Then export all four defaults to STL in the scratchpad and render a preview image of each for the user to look at.
