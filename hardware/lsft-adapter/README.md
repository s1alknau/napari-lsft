# LSFT adapter — assembly and alignment

The adapter holds the whole light path on one 127.5 × 85.5 mm plate that drops into the microscope stage like a well plate. The fibre enters at the edge, two galvo mirrors steer the beam, and a lens focuses it into the capillary. The microscope objective looks up from below.

![Animation: the parts of the adapter are assembled one after another](images/01_assembly_animation.webp)

*Assembly in the order of this guide. [Still image with all part names](images/01_overview_exploded.png).*

> **Status:** this guide describes CAD revision 6f. Parts of this set have not been printed and tested together yet, see [Open points](#open-points).

The electronics are in the [galvo box](../galvo-box/README.md). If something does not work, see [Troubleshooting](../../TROUBLESHOOTING.md).

**Directions.** Coordinates are CAD coordinates in mm: X along the long side, Y along the short side, Z = 0 at the underside of the plate. The capillary lies along **Y** here. The plugin calls the same axis **X**.

## Safety

- **Laser:** wear goggles rated for the wavelength in use. Align at the lowest visible power (start at value 5 of 255). Switch the laser off before you touch lenses, mirrors or the fibre.
- **Galvo drivers:** ±24 V off before you plug, unplug or rewire anything. Follow the [power-up sequence](../../firmware/PINOUT.md#power-up-and-power-down).
- **Water:** test the chamber for leaks away from the microscope.

## Printed parts

The files are in [`stl/`](stl/). Turn each part as listed. Use tree supports where noted.

| File | Part | On the bed | Supports | Qty |
|---|---|---|---|---|
| `grundplatte_s6c.stl` | Base plate | underside | none | 1 |
| `galvohalter_s7.stl` | Galvo holder | underside of the floor | none | 1 |
| `haube_s7.stl` | Hood, **black** and light-tight | roof | none | 1 |
| `probenraum_s4c.stl` | Sample chamber, **PETG, ≥ 4 walls, 100 % infill** | top side | none | 1 |
| `dichtring_halter.stl` | Seal holder | flat | none | 2 |
| `lagerbuchse_innen.stl` | Inner capillary bush | standing | none | 1 |
| `lagerbuchse_aussen.stl` | Outer capillary bush | standing | none | 1 |
| `wellenadapter_v4.stl` | Shaft coupler | standing, motor side down | none | 1 |
| `faserbock.stl` | Fibre holder | top of the bridge | none | 1 |
| `kollimatorschlitten_v2.stl` | Collimator slide | underside of the body | tree, under the arms | 1 |
| `klemmring_6.stl` | Clamp ring for the collimator lens | flat | none | 1 |
| `linsenschlitten_s6b.stl` | Focus lens slide | underside of the body | tree, under the flange | 1 |
| `klemmring_12.stl` | Clamp ring for the focus lens | flat | none | 1 |

## Hardware

**Optics, motion, seals**

| Part | Qty |
|---|---|
| Collimator lens Thorlabs AC064-013-A (f = 13 mm, Ø6.35) | 1 |
| Focus lens Thorlabs AC127-025-A (f = 25 mm, Ø12.7) | 1 |
| Two-axis galvo block, 40K-HT set | 1 |
| FC flange socket and fibre, NA 0.22 | 1 |
| Stepper motor 28BYJ-48 | 1 |
| FEP capillary 1.6 × 3.2 mm (inner × outer), e.g. BOLA S181508 | 1 |
| O-ring 3.2 × 1.0 mm (inner × cord), NBR or FKM, 70 Shore | 2 |
| Cover glass 18 × 18 mm, #1.5 | 2 |
| Neodymium magnet Ø6 × 3.2 mm | 8 |

**Screws**

| Joint | Screw | Qty |
|---|---|---|
| Galvo holder → plate, from below | M3×20 DIN 7984 | 4 |
| Galvo block → holder, from below | M4×8 DIN 7984 (M4×6 if the thread is shorter) | 4 |
| Motor → flange | M3×8 | 2 |
| Shaft coupler clamps | M2×12 DIN 912 + nut | 2 |
| FC socket → fibre holder | M2×8 DIN 912 + nut | 4 |
| Fibre holder → plate | M3×8 DIN 7984 | 2 |
| Collimator slide → plate | M3×12 DIN 7984 | 2 |
| Focus lens slide → plate | M3×8 DIN 7984 | 2 |

The M3 screws cut their own thread in Ø2.8 mm holes: start them straight and tighten gently.

Also needed: superglue, silicone grease, thin epoxy or clear lacquer, black foam (about 7 mm thick, two pieces of 26 × 32 mm), washers for M3 and M4 (0.5 mm), drills Ø5.0 and Ø3.6 for use **by hand**.

---

## Assembly

### Step 1 — Prepare the base plate

![Base plate](images/02_base_plate.png)

1. Glue one magnet into each of the four corner pockets, 0.2 mm below the surface. Let the glue set.
2. Press the inner and outer bush flush into the two capillary holes.
3. Push the capillary through both bushes. It must turn freely. If not, ream the bushes by hand. Take the capillary out again; it goes in at step 10.

### Step 2 — Galvo holder and galvo block

![Galvo holder from below](images/03_galvo_holder_below.png)

1. Screw the holder to the plate from below: 4 × M3×20.
2. Lower the galvo block into the opening **from above**. The holder must already be in place. HT-X points to +X, HT-Y to +Y.
3. Fix the block from below with 4 × M4×8, only hand-tight. The slots are needed for the alignment.

![Galvo block in place](images/04_galvo_block.png)

Do not touch the mirrors.

### Step 3 — Motor and shaft coupler

![Motor and coupler](images/05_motor_coupler.png)

1. Insert both M2 screws and nuts loosely into the coupler.
2. Lower the coupler into its gap from above. It must go in **before the motor**: with the motor in place there is no room to slide it on.
3. Push the motor shaft through the flange into the coupler and screw the motor to the outside of the flange: 2 × M3×8.
4. Tighten the motor-side M2 clamp. Leave the other one open for the capillary.

If a clamp screw faces the plate, connect the motor and turn the coupler with **Rotate +** in the plugin. Do not force the motor by hand.

### Step 4 — Fibre and collimator

![Collimator, section](images/07_collimator_section.png)

1. Put the collimator lens into its slide from the galvo side, **flat side towards the fibre**, until it sits on the shoulder.
2. Press in clamp ring 6, flat side to the lens. Press on the ring, never on the glass.
3. Screw the FC socket to the fibre holder: 4 × M2×8 with nuts.
4. Lower the holder into the channel. The FC thread sticks out through the slot in the edge. Fix it with 2 × M3×8.
5. Set the collimator slide in place with 2 × M3×12, in the middle of its slots.

![Fibre holder and collimator slide](images/06_collimator_fibre.png)

### Step 5 — Focus lens slide

![Focus lens, section](images/08_focus_lens_section.png)

1. Put the focus lens into its slide from the galvo side, **curved side towards the galvo**, flat side on the shoulder.
2. Press in clamp ring 12.
3. Put the slide aside. It goes in after the open-beam alignment.

### Step 6 — Sample chamber

![Sample chamber](images/09_chamber_exploded.png)

1. Smooth both seal grooves with the Ø5.0 drill and both holes with the Ø3.6 drill. Turn by hand and do not go deeper.
2. Coat the inside thinly with epoxy or clear lacquer, because printed walls are porous. Keep grooves, holes and glass slots free. Let it cure.
3. Grease the O-rings and put one into each groove.
4. Press a seal holder in behind each O-ring until it is flush, bed side towards the ring.
5. Slide the bottom glass into the horizontal slot, from the side opposite the light window. Seal the slot opening with silicone grease.
6. Slide the side glass into the vertical slot on the light side from above.

Put the chamber aside until the open beam is aligned.

---

## Alignment

Work in this order. Each step relies on the one before.

![Beam path](images/12_beam_path.png)

**Before you start**

- The [galvo box](../galvo-box/README.md) is wired and the [firmware](../../firmware/README.md#install-in-the-browser) is installed on both boards.
- Hood off, focus lens slide and chamber **not** fitted.
- With ±24 V **off**, plug in both galvo cables and lead them straight out for the first 30 mm. They stay plugged in from now on.
- Galvo drivers on, mirrors at rest: **OFF - mirrors to rest** in the plugin.
- Laser at value 5 of 255, goggles on.
- The galvo holder reaches 16.5 mm below the plate. Put the adapter into the stage frame or on supports, not flat on the table.

### Step 7 — Collimate the beam

1. Hold a card behind the galvo, then move it to about 0.5 m.
2. Shift the collimator slide (±2 mm) until the spot at 0.5 m is about as large as near the adapter, 4–5 mm.
3. Tighten the two screws and check again.

| What you see | Correction |
|---|---|
| Beam widens from the start | Move the collimator away from the fibre |
| Beam narrows first, then widens strongly | Move the collimator towards the fibre |

A fibre is not a point source, so the beam always widens in the end. About 12 mm at 1 m is normal.

### Step 8 — Centre the beam on mirror 1

1. Loosen the four M4 screws slightly.
2. Shift the galvo block along X until the spot is centred on mirror 1 and nothing is cut off.
3. Tighten the screws and check again.

The slots allow ±3 mm, but without filing the block only has room from −1.7 to +1.2 mm (+X is towards the HT-X motor).

### Step 9 — Check height and direction

![Open beam check](images/13_alignment_open_beam.png)

1. **Check A:** where the chamber will sit, the beam centre must be **3.5 mm above the plate surface** and on the centre line of the chamber pocket.
2. **Check B:** 10–20 cm beyond the plate it must have the same height. A different height means the beam is tilted.
3. Correct the height with washers, 0.5 mm at a time:
    - beam too low: M4 washers between holder and block,
    - beam too high: M3 washers between holder posts and plate.
4. After each change, repeat step 8. Shifting the block also changes the height: 1 mm towards +X raises the beam by 1 mm.
5. If check B still differs, fibre holder, collimator slide or galvo block is not seated flat. Loosen it, press it down and tighten again.

### Step 10 — Fit chamber, capillary and focus lens

![Capillary, section](images/10_capillary_section.png)

1. Laser off. Set the chamber into its pocket, side glass towards the galvo.
2. Chamfer the end of the capillary slightly and grease it thinly.
3. Push it in from the plate edge **while turning**: outer bush, chamber, inner bush, then 6 mm into the coupler. Tighten the second M2 clamp.
4. Fill the chamber and watch it for **10 minutes**. It must stay dry outside.
5. Fit the focus lens slide with 2 × M3×8, loosely.

### Step 11 — Focus the light sheet

1. Start with the slide **1.1 mm from the middle of its slots towards the chamber**. That is the calculated position.
2. Fill the capillary with a dilute fluorescent dye and look at the beam with the camera, mirrors at rest.
3. Shift the slide until the thinnest point of the beam lies on the capillary axis. Tighten the screws.

**Always focus with water in the chamber.** In air the focus is about 3 mm closer to the lens.

Expected: about 180 µm thick (FWHM), over a length of about 2.6 mm.

### Step 12 — Check sweep and rotation

1. In **Light sheet (galvo)** choose *Horizontal - X mirror (lower)*, 1.7 mm, and press **Light sheet ON**. The line must run along the capillary.
2. Set the sheet height with **Sheet position** until the sheet passes through the capillary axis.
3. Turn the capillary by 360°. The sample must stay in the picture and not touch the glass.
4. Let the sheet sweep for one minute, then switch it off and ±24 V off. Both galvos must still be cold.

| | Horizontal (mirror 1) | Vertical (mirror 2) |
|---|---|---|
| Travel per degree of mirror rotation | 0.87 mm | 0.86 mm |
| Without light loss | ±3° | ±4° |

### Step 13 — Fit the hood

![Hood](images/11_hood.png)

Laser off.

1. Measure from the plate surface to the tip of the HT-Y board. Up to 30 mm is fine, the roof is at 32 mm.
2. Lower the hood over the plugged-in cables, **without glue**. Both slots are open at the bottom. The rim must sit flat on the plate all round, and no cable may be pinched.
3. Take the hood off. Place the four hood magnets on the plate magnets, so that they attract. Put glue on top and press the hood down. Let it set.
4. Slit two pieces of black foam (26 × 32 mm), put them around the cables and press them into the slot collars.

The magnets are not symmetrical, so the hood fits only one way round. The slot collars stick out 10 mm (HT-X) and 8.5 mm (HT-Y) beyond the plate: check that the stage leaves room for them.

### Final check

- [ ] Chamber dry after 10 minutes
- [ ] Capillary turns 360° without slipping
- [ ] Spot centred on mirror 1, no clipped edge
- [ ] Thinnest point of the beam on the capillary axis
- [ ] No light escapes with the hood on

---

## Open points

- Revision 6f (seals, bushes, slotted galvo holder, new hood) has not been tested as a complete set.
- The hood is laid out from photos of the galvo connectors (±1–2 mm). It has not been printed yet.
- Sheet thickness, sheet length and travel per degree come from a ray trace, not from a measurement.
- The objective is not chosen yet. It needs at least 3 mm working distance, and its tip must fit into 16 × 16 mm.
