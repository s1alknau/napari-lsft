# Galvo box — assembly guide

One 3D-printed enclosure (226 × 200 × 106 mm) holds all electronics: the ESP32 on its OSOYOO breakout, the UC2 galvo board, the ULN2003 stepper driver, both galvo drivers, the ±24 V supply and a 40 mm fan. The 24 V → 12 V converter sits outside.

This guide covers the mechanics. Wiring is in the [pin reference](../../firmware/PINOUT.md), the light path in the [LSFT adapter guide](../lsft-adapter/README.md).

> **Mains voltage:** work on the supply only with the mains plug pulled.

![Assembled box](images/11_lid.png)

The images come from the CAD model. Positions are in mm: x from left to right, y from front to back, z upwards. The front is the side with the galvo driver openings.

## Rules for all screws

- Screws go into M3 nuts (ISO 4032) in printed traps, or cut their own thread in Ø2.8 mm holes. There are no heat-set inserts.
- All seats are counterbores for cylinder heads: DIN 912, or low-head DIN 7984 where noted. Do not use countersunk screws.
- Start self-tapping screws straight and tighten gently. The plastic thread strips easily.

## Printed parts

The files in [`stl/`](stl/) are already in print orientation and fit a 256 mm bed (Bambu Lab A1). Where a part needs support, use **tree supports**: they keep nut traps and counterbores free.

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
| `Kabelblende_Netzteil_v2_2teilig.stl` | Two-part snap-in cable plate for the mains cable (both halves in one file) | 1 |

## Purchased parts

Boards, galvo set, supply, fan and screws: see the [component list](../COMPONENTS.md) with quantities, prices and shops.

## Screws

Which screw goes where:

| Joint | Screw | Counterpart | Qty |
|---|---|---|---|
| PSU → PSU adapter | DIN 7984 M3×5 (low head; ISO 14580 or ISO 1207 M3×5 also fit) | Thread in the PSU | 2 |
| PSU adapter → floor | ISO 4762 M3×8, from below | Ø2.8 in the adapter, self-tapping | 4 |
| Driver sled → floor | ISO 4762 M3×10, from below | ISO 4032 nut on top of the sled | 2 |
| Galvo driver brackets → sled + floor | ISO 4762 M3×12, from below | ISO 4032 nut + ISO 7089 washer | 8 |
| Clamp frame → drivers (inner screws) | ISO 4762 M3×14 | ISO 4032 nut, no washer | 4 |
| Clamp frame → enclosure (outer screws, optional) | ISO 4762 M3×12 | ISO 4032 nut in the nut trap | 4 |
| Fan → left wall | M3×16 or fan screws | ISO 4032 nut | 4 |
| Adapter plates → shelf | ISO 4762 M3×8 | Ø2.8 in the shelf, self-tapping | 12 |
| Boards → adapter bosses | M3×5 to M3×8 | Ø2.8 × 9 in the boss, self-tapping | 12 |
| Shelf → enclosure ribs | ISO 4762 M3×12 | ISO 4032 nut in the nut trap | 4 |
| Lid → enclosure | ISO 4762 M3×10 | ISO 4032 nut in the nut trap | 4 |

You need 30 M3 nuts in total. Tools: 2.5 mm hex key, small screwdriver, tweezers.

- **Board screw spins?** Use M3×8 instead of M3×5. The hole is 9 mm deep.
- **PSU:** use only low heads (2 mm), a DIN 912 head makes the adapter rock. Before using a longer screw, check the maximum depth printed on the supply.

## Optional accessory: USB hub

Only needed if the PC has too few USB ports for the two boards and the camera.

| Part | Why this one | Qty |
|---|---|---|
| Exsys EX-1184HMVS-2, 4-port USB 3.2 Gen 1 metal hub (5–24 V input; dealers list a 12 V supply and a cable as included) | The USB plugs can be screwed down at the hub, so a moved cable does not disconnect the galvo board. This needs USB cables with matching locking screws. | 1 |

It has not been tested with this setup yet.

- **On the hub:** the LSFT board and the galvo board. **Not on the hub:** the camera. It needs a USB 3 port of its own on the PC.
- Place the hub outside the box, on its own power supply. Do not feed it from the ±24 V supply.
- Secure the cable at the galvo board as well, that plug has no screws.
- **Switch on:** hub, connect in the plugin, ±24 V last. Switch off in reverse order. If the galvo board loses USB, it restarts and a mirror can stay deflected: switch the ±24 V off at once.
- Keep each board on the same hub port, otherwise its COM number can change.

---

## Step 1 — Prepare the enclosure

![Underside of the enclosure](images/01_enclosure_bottom.png)

1. Remove support material and any stringing from the nut traps.
2. Stick the four rubber feet into the corner pockets.

![Nut traps](images/02_enclosure_nut_traps.png)

3. Push one M3 nut into each nut trap. There are 12 traps in four corner pillars and ribs:
    - 4 for the lid, near the top of the corner pillars,
    - 4 for the shelf, in the support ribs, about 4 mm below the shelf,
    - 4 for the clamp frame, at the front pillars.
4. Test every nut with a screw. Fix loose nuts with a drop of glue.

Openings in the walls:

- **Front window** (top of the front wall): OSOYOO USB and power, UC2 USB, the galvo cables and the stepper motor cable.
- **Right side:** laser cables.
- **Left wall, upper slot:** spare.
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

## Step 3 — Mains cable and cable plate

![Cable plate at the rear](images/05_cable_plate.png)

1. **Pull the mains plug.** Connect L, N and PE according to the label on the PSU.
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

The X driver is drawn red, the Y driver blue. See [which mirror is which](../../firmware/PINOUT.md#which-mirror-is-which).

## Step 5 — Adapter plates on the shelf

Mount the boards on the shelf **outside the box**, where every screw is easy to reach.

![Hole map of the shelf](images/07_shelf_hole_map.png)

Each adapter is fastened with 4 × ISO 4762 M3×8 from above, through the raised rings, into the shelf's grid holes. The map above is a top view with the front at the bottom:

| Adapter | Holes (x, y) | How to find them |
|---|---|---|
| OSOYOO (purple) | O1 (20, 20), O2 (90, 20), O3 (30, 70), O4 (90, 70) | O1 and O2: second row from the front, 2nd and 9th hole from the left. O3 and O4: 5 rows further back. |
| ULN2003 (orange) | S1 (30, 140), S2 (40, 140), S3 (30, 150), S4 (40, 150) | Second and third row behind the left cable cutout, 3rd and 4th hole from the left. |
| UC2 (teal) | U1 (120, 10), U2 (160, 10), U3 (120, 100), U4 (150, 100) | U1 and U2: front row (y = 10). U3 and U4: 10th row from the front (y = 100). |

The red **P** holes are the four shelf screws (step 7). Keep them free.

An adapter is in the right place when all four rings sit centred over holes.

- **ULN2003:** also fits rotated. Turn it so the motor cable can run to the front.
- **UC2:** orient it so the SMA trigger sockets are at the front, under the lid window.

![Adapters on the shelf](images/08_shelf_adapters.png)

## Step 6 — Boards on the adapters

![Boards on the shelf](images/09_shelf_boards.png)

Screw each board onto the bosses of its adapter. The screws self-tap into the Ø2.8 holes.

| Board | Hole pattern | Screws |
|---|---|---|
| OSOYOO ESP32 | 71 × 67 mm, holes 5 mm from the short edges and 2.5 mm from the long edges. USB and the Vin barrel jack face the front. | 4 × M3×5 |
| ULN2003 | 4 bosses, checked on the board: it fits. | 4 × M3×5 |
| UC2 galvo board (50 × 99.2 mm, without its cube frames) | 4 bosses, taken from the old UC2 carrier. SMA trigger sockets at the front. | 4 × M3×5 to M3×8 |

The UC2 adapter's bosses are Ø10 mm. If a board hole does not line up, you can drill a new Ø2.5 hole in the same boss.

## Step 7 — Shelf into the enclosure

![Shelf installed](images/10_assembled_open.png)

1. Before the shelf goes in, connect everything that sits under it:
    - PSU outputs → galvo drivers (±24 V).
    - Signal cables from the UC2 board's `GALVO SIG` headers down to the drivers. **Check pin 1 first**, see [GALVO SIG headers](../../firmware/PINOUT.md#galvo-sig-headers).
2. Route these cables through the two cut-outs in the shelf.
3. Lower the shelf onto the support ribs and fix it with 4 × ISO 4762 M3×12 into the nut traps (the red **P** holes in step 5).

## Step 8 — Cable routing

| Cable | Exit |
|---|---|
| OSOYOO USB and Vin (DC jack) | Front, directly in front of the board |
| UC2 USB | Front, angled cable |
| Galvo cables | Front |
| Stepper motor (ULN2003 → 28BYJ-48) | Front |
| Laser cables | Right side |
| Mains | Rear cable plate |

## Step 9 — Lid

1. Put the lid on. The SMA window sits over the UC2 board's three trigger sockets, so you can plug and unplug them with the lid closed.
2. Fasten it with 4 × ISO 4762 M3×10 into the nut traps.

---

## Open points

- The snap fit and the strain relief of the cable plate have not been tested on a print yet.

## Earlier enclosure (Korpus v1)

The first printed body used M3 heat-set inserts and a 3 mm floor. With it:

- use M3×8 into the inserts for the lid and the outer clamp-frame screws;
- use self-adhesive feet at least 5 mm high, so the screw heads under the floor clear the table.

The shelf fits both bodies. Its v1 mounting holes are Ø4.2 (made for inserts), so fix it either with M5×10 self-tapping into them, or fill the holes with epoxy and redrill for M3. Every adapter and board step is the same for both versions.
