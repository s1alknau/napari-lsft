# Galvo box — assembly guide

The galvo box holds all of the rig's electronics in one 3D-printed enclosure (226 × 200 × 106 mm):

- the ESP32 that switches the lasers and turns the capillary (OSOYOO ESP32 breakout),
- the UC2 galvo interface board,
- the ULN2003 stepper driver,
- the 24 V → 12 V DC/DC converter,
- the two galvo current drivers,
- the ±24 V power supply,
- a 40 mm fan.

Pin maps and wiring are in [firmware/PINOUT.md](../../firmware/PINOUT.md). This guide covers the mechanical assembly.

![Assembled box](images/11_lid.png)

All images are rendered from the CAD model (Autodesk Inventor). The electronics are drawn as coloured blocks, and every printed part is grey or blue-grey. Coordinates are in mm: x runs left to right (0–226), y runs front to back (0 = front), z runs bottom to top. "Front" is the side with the galvo driver openings.

## Design rules

- **No heat-set inserts.** Every machine screw goes either into a hex nut (ISO 4032 M3) seated in a printed nut trap, or self-taps into a Ø2.8 mm hole.
- **Cylinder-head screws only.** Every screw seat is a counterbore for ISO 4762 (DIN 912) socket-head screws, Ø6.5 × 3.2 mm. Where height is tight, a Ø6.5 × 2.2 mm counterbore takes DIN 7984 low-head screws instead. No part uses a countersink.
- **Self-tapping holes** are Ø2.8 mm with a 0.5 × 45° lead-in chamfer. Start each screw straight and tighten gently, because the thread is formed in plastic and strips if overtightened.

## Printed parts

The files in [`stl/`](stl/) are already in print orientation. Every part fits a 256 × 256 × 256 mm bed (Bambu Lab A1).

| File | Part | Qty |
|---|---|---|
| `Korpus_v2.stl` | Enclosure body, 6 mm floor with counterbores, nut traps and foot pockets | 1 |
| `Deckel_v2_flach.stl` | Lid with SMA access window and the "Nematostella LSFT" engraving, printed upside down | 1 |
| `Schlitten_Treiber.stl` | Driver sled (floor level, carries the two galvo drivers) | 1 |
| `Treiber_Klemmrahmen_flach.stl` | Front clamp frame for the galvo drivers | 1 |
| `Schlitten_Platinen.stl` | Shelf with a 10 mm grid of Ø2.8 holes, for the boards | 1 |
| `Adapter_Netzteil.stl` | PSU adapter (H-frame, 4 mm) | 1 |
| `Adapter_OSOYOO.stl` | Adapter plate for the OSOYOO ESP32 | 1 |
| `Adapter_UC2_v2.stl` | Adapter plate for the UC2 galvo board | 1 |
| `Adapter_ULN2003.stl` | Adapter plate for the ULN2003 stepper driver | 1 |
| `Adapter_DCDC.stl` | Adapter plate for the DC/DC converter | 1 |
| `Kabelblende_Netzteil_v2_2teilig.stl` | Two-part snap-in cable plate for the mains cable (both halves in one file) | 1 |

## Hardware

| Joint | Screw | Counterpart | Qty |
|---|---|---|---|
| PSU → PSU adapter | DIN 7984 M3×5 (low head; ISO 14580 or ISO 1207 M3×5 also fit) | Thread in the PSU | 2 |
| PSU adapter → floor | ISO 4762 M3×8, from below | Ø2.8 in the adapter, self-tapping | 4 |
| Driver sled → floor | ISO 4762 M3×10, from below | ISO 4032 nut on top of the sled | 2 |
| Galvo driver brackets → sled + floor | ISO 4762 M3×12, from below | ISO 4032 nut + ISO 7089 washer | 8 |
| Clamp frame → drivers (inner screws) | ISO 4762 M3×14 | ISO 4032 nut, no washer | 4 |
| Clamp frame → enclosure (outer screws, optional) | ISO 4762 M3×12 | ISO 4032 nut in the nut trap | 4 |
| Fan → left wall | M3×16 or fan screws | ISO 4032 nut | 4 |
| Adapter plates → shelf | ISO 4762 M3×8 | Ø2.8 in the shelf, self-tapping | 16 |
| Boards → adapter bosses | M3×5 to M3×8 | Ø2.8 × 9 in the boss, self-tapping | 14 |
| Shelf → enclosure ribs | ISO 4762 M3×12 | ISO 4032 nut in the nut trap | 4 |
| Lid → enclosure | ISO 4762 M3×10 | ISO 4032 nut in the nut trap | 4 |

You also need:
- 4 self-adhesive rubber feet, Ø ≤ 12 mm,
- 1 cable tie,
- about 22 M3 hex nuts (ISO 4032).

Tools: 2.5 mm hex key, a small screwdriver for the board screws, and tweezers or a magnetised screwdriver to drop nuts into the traps.

**M3 × 5 on the boards.** With a 1.6 mm board, an M3×5 engages about 3.4 mm of the boss, of which about 2.9 mm is thread after the chamfer. That is enough for the light boards (OSOYOO, ULN2003). If a screw spins without tightening, replace it with an M3×8: the hole is 9 mm deep.

**PSU screw length.** Only 2 mm heads fit the PSU-adapter counterbores. A 3 mm ISO 4762 head rocks the adapter. The M3×5 reaches 3.2 mm into the PSU. Check the maximum screw depth printed on your supply before using a longer screw.

---

## Step 1 — Prepare the enclosure

![Underside of the enclosure](images/01_enclosure_bottom.png)

1. Remove support material and any stringing from the nut traps.
2. Stick the four rubber feet into the Ø12 mm foot pockets at the corners. The screw heads on the underside sit in counterbores, so the box stands only on the feet.

![Nut traps](images/02_enclosure_nut_traps.png)

3. Push one M3 nut into each nut trap. There are 12 traps in four corner pillars and ribs:
   - 4 for the lid, near the top of the corner pillars,
   - 4 for the shelf, in the support ribs, about 4 mm below the shelf,
   - 4 for the clamp frame, at the front pillars.
4. Check that a screw finds each nut: run an M3 screw in through the hole and back out. If a nut is loose, a drop of glue or a strip of tape keeps it in place.

The open areas in the walls have these jobs:
- **Front window** (top of the front wall): USB and power to the OSOYOO, laser cables, USB to the UC2 board.
- **Left wall, upper slot:** stepper motor cable.
- **Left wall, round opening:** 40 mm fan.
- **Right wall:** exhaust slots.
- **Rear wall:** mains cable, plus a round hole for an optional M16 cable gland.

## Step 2 — PSU adapter

![PSU adapter in the enclosure](images/03_psu_adapter.png)

1. Place the PSU upside down on the bench. Set the adapter on it so that the two Ø3.4 holes on the cross bars line up with the PSU's two M3 threads, 32 mm apart. The counterbores face away from the PSU.
2. Fix it with 2 × DIN 7984 M3×5.
3. Turn the PSU over and set it into the rear-left of the enclosure, so the four Ø2.8 holes at the ends of the side bars sit over the four floor slots.
4. From below, drive 4 × ISO 4762 M3×8 through the slots into the adapter. The slots let you shift the PSU a little before you tighten.

![PSU in place](images/04_psu.png)

The PSU top ends at z = 46 mm, 1 mm below the shelf.

## Step 3 — Mains cable and cable plate

![Cable plate at the rear](images/05_cable_plate.png)

The mains cable leaves through the rear cutout. The two-part cable plate closes the cutout around the cable, so it can be fitted with the cable already connected.

1. Connect the mains cable to the PSU (L, N, PE) according to the PSU's label. **Do this with the cable unplugged.**
2. Lay the upper and lower halves around the cable (about 8 mm) from the outside, so that the sleeve and the outward guide surround it.
3. Push the plate into the cutout until the snap arms click on the inside of the wall.
4. Pull a cable tie through the groove on the inner sleeve and tighten it around the cable as strain relief.

## Step 4 — Galvo drivers, sled and clamp frame

![Driver sled with both drivers](images/06_driver_sled.png)

1. Screw both galvo drivers onto the driver sled with their heat-sink brackets: M3×12 from below, with a nut and washer on top.
2. Set the sled on the floor at the front so the drivers face the two openings in the front wall.
3. Fix the sled from below with 2 × M3×10, nuts on top of the sled.
4. Put the clamp frame on the outside of the front wall. Clamp the two driver plates with the 4 inner M3×14 screws and nuts.
   - The 4 inner screws are enough to hold the frame.
   - The 4 outer screws (M3×12 into the nut traps) are optional.
5. Mount the 40 mm fan on the inside of the left wall: 4 × M3×16 with nuts.

The X driver is drawn red and the Y driver blue. Which mirror each one moves is recorded in [PINOUT.md](../../firmware/PINOUT.md) ("Which mirror is which").

## Step 5 — Adapter plates on the shelf

Mount the boards on the shelf **outside the box**. It is much easier to reach every screw there.

![Hole map of the shelf](images/07_shelf_hole_map.png)

Each adapter is fastened with 4 × ISO 4762 M3×8 from above, through the raised rings, into the shelf's grid holes. The map above is a top view with the front at the bottom:

| Adapter | Holes (x, y) | How to find them |
|---|---|---|
| OSOYOO (purple) | O1 (20, 20), O2 (90, 20), O3 (30, 70), O4 (90, 70) | O1 and O2: second row from the front, 2nd and 9th hole from the left. O3 and O4: 5 rows further back. |
| ULN2003 (orange) | S1 (30, 140), S2 (40, 140), S3 (30, 150), S4 (40, 150) | Second and third row behind the left cable cutout, 3rd and 4th hole from the left. |
| UC2 (teal) | U1 (120, 10), U2 (160, 10), U3 (120, 100), U4 (150, 100) | U1 and U2: front row (y = 10). U3 and U4: 10th row from the front (y = 100). |
| DC/DC (green) | D1 (130, 120), D2 (140, 120), D3 (140, 130), D4 (150, 130) | 12th and 13th row from the front, just in front of the large right cutout. |

The red **P** holes are the four shelf screws (step 7). Keep them free.

Each adapter's rings line up with grid holes in only one position, so if all four rings sit centred over holes, the adapter is in the right place.
- **ULN2003:** its square 10 × 10 mm pattern also fits rotated. Turn it so the white motor connector points to the left wall.
- **UC2:** orient it so the SMA trigger sockets are at the front, under the lid window.

![Adapters on the shelf](images/08_shelf_adapters.png)

## Step 6 — Boards on the adapters

![Boards on the shelf](images/09_shelf_boards.png)

Screw each board onto the bosses of its adapter. The screws self-tap into the Ø2.8 holes.

| Board | Hole pattern | Screws |
|---|---|---|
| OSOYOO ESP32 | 71 × 67 mm, holes 5 mm from the short edges and 2.5 mm from the long edges. USB and the Vin barrel jack face the front. | 4 × M3×5 |
| ULN2003 | 4 bosses. The pattern is from the CAD model and not yet measured on the board. | 4 × M3×5 |
| UC2 galvo board (50 × 99.2 mm, without its cube frames) | 4 bosses, taken from the old UC2 carrier. SMA trigger sockets at the front. | 4 × M3×5 to M3×8 |
| DC/DC 24 V → 12 V | 4 bosses | 4 × M3×5 to M3×8 |

The UC2 adapter's bosses are Ø10 mm. If a board hole does not line up, you can drill a new Ø2.5 hole in the same boss.

## Step 7 — Shelf into the enclosure

![Shelf installed](images/10_assembled_open.png)

1. Before the shelf goes in, connect everything that sits under it:
   - PSU outputs → galvo drivers (±24 V), and PSU → DC/DC input.
   - Signal cables from the UC2 board's `GALVO SIG` headers down to the drivers. Mind the pin-1 note in [PINOUT.md](../../firmware/PINOUT.md).
2. Route these cables through the two cut-outs in the shelf.
3. Lower the shelf onto the support ribs and fix it with 4 × ISO 4762 M3×12 into the nut traps (the red **P** holes in step 5).

## Step 8 — Cable routing

| Cable | Exit |
|---|---|
| OSOYOO USB and Vin (DC jack) | Front window, directly in front of the board |
| Laser cables | Front window, below the USB cable, bent in the same direction |
| UC2 USB | Angled cable out of the right-hand front window |
| Stepper motor (ULN2003 → 28BYJ-48) | Slot in the left wall |
| Mains | Rear cable plate |
| Galvo cables | Slot in the right-hand part of the front wall |

## Step 9 — Lid

1. Put the lid on. The SMA window sits over the UC2 board's three trigger sockets, so you can plug and unplug them with the lid closed.
2. Fasten it with 4 × ISO 4762 M3×10 into the nut traps.

---

## Open points

- **ULN2003 hole pattern.** The four bosses come from the model and have not been measured on the board. Check them with a caliper before printing, or drill new holes in the bosses.
- **PSU height in the model.** The placeholder is 38 mm tall and the real PSU is 39 mm. The 1 mm gap below the shelf already allows for the real height.
- **Cable plate.** The snap fit and the strain relief have not been tested on a print yet.

## Earlier enclosure (Korpus v1)

The first printed body used M3 heat-set inserts and a 3 mm floor. With it:
- use M3×8 into the inserts for the lid and the outer clamp-frame screws;
- use self-adhesive feet at least 5 mm high, so the screw heads under the floor clear the table.

The shelf fits both bodies. Its v1 mounting holes are Ø4.2 (made for inserts), so fix it either with M5×10 self-tapping into them, or fill the holes with epoxy and redrill for M3. Every adapter and board step is the same for both versions.
