# Arrange 3D

Arrange 3D brings the align, distribute, gather and rearrange with options for three dimensions. It moves
selected objects as rigid units: they are translated only, never
deformed, rotated or scaled.

The tools in the Arrange 3D plugin were inspired by the Inkscape Project and built to work within IngeTrazo.

The author has tested the current build in IngeTrazo 0.6.6.

## Installation

Install `arrange_3d.py` in one IngeTrazo plugins folder only. 
Restart IngeTrazo after installing or
replacing the file, then choose **Extensions > Arrange 3D...**.

## How it works

Select two or more objects, choose an operation in one block of the
panel, and click the action button at the bottom of that block. Their action buttons are named
**Align**, **Distribute**, **Gather** and **Rearrange**, so each block
ends with the button that applies its own operation.

Selected groups are units. Selected loose geometry is grouped into
connected pieces, and each connected piece is a unit. Selecting a face
or an edge of a grouped or loose box expands the unit to the whole box,
so a face is not detached from its object. Every unit is measured by
its world bounding box, and the status line names each unit with the
displacement it received.

<img width="2048" height="1152" alt="arrange_3d" src="https://github.com/user-attachments/assets/9ddd122a-f37b-4dad-973f-487415b22ffc" />

## Align

Choose a **Reference**:

- **Selection** -- the bounding box of everything selected.
- **First selected** or **Last selected** -- one selected unit.
- **Largest** or **Smallest** -- one selected unit, by bounding-box
  volume.
- **Scene origin** -- the point (0, 0, 0).

Then choose **Min**, **Centre** or **Max** on the **X**, **Y** or **Z**
axis and click **Align**. Each unit moves along that axis until the
chosen side or centre of its bounding box reaches the reference. The
other two axes do not change. If every unit is already at the target,
the status line says so and names the zero displacement of each unit.

## Distribute

Choose a **Mode** and an axis, then click **Distribute**:

- **Centres** spaces the unit centres evenly along X, Y or Z.
- **Equal gaps** makes the clear space between neighbouring bounding
  boxes equal along the chosen axis.

The first and last units along the axis stay fixed, and the units
between them move. Distribution needs at least three units.

## Gather

Gather is the unclump operation: it collects the selected units
without overlap.

- **Plane** -- **XY**, **XZ** or **YZ**.
- **Layout** -- **Line** or **Grid**.
- **Order** -- **Current order**, **Size** or **Name**.
- **Gap** -- the clear space left between neighbouring bounding
  boxes.
- **Columns** -- the number of columns in a grid; **Auto** chooses a
  near-square arrangement.

The gathered block starts at the minimum corner of the selection and
rests at the selection minimum along the normal of the chosen plane,
so it stays where the selection was. Click **Gather** to apply it.

## Rearrange

Rearrange reads the spatial order of the unit centres, along the axis
with the greatest spread, rather than the order in which objects were
clicked.

- **Exchange pairs** swaps neighbouring units in pairs. With three
  units, the first two swap places and the third stays.
- **Cycle** moves each unit to the centre of the next unit in spatial
  order, with the last one taking the first centre.
- **Reverse order** reverses the spatial order: the end units swap
  centres and a middle unit stays.
- **Shuffle**, with its **Seed**, permutes the centres reproducibly.
  When the centres differ, no unit keeps its own centre.
- **Grid** places the units on a three-dimensional grid: columns along
  X, rows along Y and layers along Z, with cells sized by the largest
  unit so nothing overlaps.
- **Circle** and **Helix** place the units on a ring in the chosen
  **XY**, **XZ** or **YZ** plane. The ring radius grows from the unit
  widths and the gap. Circle keeps each unit at its own height along
  the plane normal; Helix rises along that normal from unit to unit.

Exchanging identical boxes among the same centres can leave the
drawing looking unchanged, even though the named objects have moved.
The status line names every displacement and says when this is the
case. If all centres coincide, exchanging them cannot move anything;
the status line reports that and points to Gather, Grid, Circle or
Helix to separate the objects.

## Settings

- **Save settings** stores the panel settings in the current file.
  Save the IngeTrazo file itself for the settings to persist, and they
  are reloaded for that file. A new file opens with the defaults.
- **Export settings...** writes the settings to a JSON file.
- **Import settings...** reads a JSON settings file. An invalid file
  is refused and the panel is left unchanged.

Settings include the align reference, the distribute mode, the gather
plane, layout, order, gap and columns, the shuffle seed and the ring
plane.

## Undo, components and shared meshes

Each arrangement is one undo step: one Ctrl+Z returns every moved unit
to its previous position. Grouped units move through the native group
move command; loose geometry moves through a mesh snapshot. Both are
combined into the same single history step when a selection mixes
groups and loose geometry.

Moving a component moves all its copies, because they share one mesh.
If two selected units share the same mesh, the second one cannot move
independently: it stays referenced and named in the status line, but
it is not moved, and no geometry is cloned behind your back.

## Licence

Arrange 3D is free software under the GNU General Public License,
version 3 or later (GPL-3.0-or-later). See
<https://www.gnu.org/licenses/>.
