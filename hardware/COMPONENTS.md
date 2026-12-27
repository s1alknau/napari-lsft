# Purchased components

Everything you have to buy for the LSFT adapter and the galvo box. What you print yourself is listed in the guides: [adapter](lsft-adapter/README.md#printed-parts), [galvo box](galvo-box/README.md#printed-parts).

> **Prices** are from December 2026, without shipping. "net" = VAT is added. The shops are examples, equivalent parts work too. Check price and dimensions before you order.

**Rough total:** about €530 with VAT, plus about €200 for the camera. Not included: lasers, fibre and UC2 galvo board (price on request), the objective and every line without a price.

## Optics

| Component | Qty | Price | Source |
|---|---|---|---|
| Collimator lens AC064-013-A (f = 13 mm, Ø6.35 mm) | 1 | €51.70 net | [Thorlabs](https://www.thorlabs.com/item/AC064-013-A) |
| Focus lens AC127-025-A (f = 25 mm, Ø12.7 mm) | 1 | €58.93 net | [Thorlabs](https://www.thorlabs.com/item/AC127-025-A) |
| Multimode fibre, NA 0.22, FC/PC ¹ | 1 | on request | [openUC2](https://openuc2.com/) |
| FC flange socket, metal, to screw on ² | 1 | €2.09 net | [fiber24](https://shop.fiber24.net/FOAD-F2-SM-FL-SX-M-FCU-FCU/de) |
| Lasers with fibre output and 3.3 V control input (405, 488, 532, 632 nm) | up to 4 | on request | [openUC2](https://openuc2.com/) |
| Objective, ≥ 3 mm working distance, tip within 16 × 16 mm | 1 | – | not chosen yet |

¹ The laser must fit the fibre. The sheet thickness was calculated for a 105 µm core, a thicker core makes the sheet thicker. A fibre from stock with these values is the [Thorlabs M43L01](https://www.thorlabs.com/item/M43L01) (€81.73 net, 1 m), not tested here.<br>
² The fibre holder was made for a square flange of 14.5 × 14.5 mm with holes 9.5 mm apart. The shop does not state these dimensions, ask first.

## Sample chamber

| Component | Qty | Price | Source |
|---|---|---|---|
| FEP tube 1.6 × 3.2 mm (inner × outer), BOLA S1815-08 | 1 m | €10.51 per m, net | [BOLA](https://www.bola.de/Schlaeuche-BOLA) |
| Cover glass 18 × 18 mm, No. 1.5 | 2 | €3.29 per 100, net | [Plano](https://www.plano-em.de/deckglaeser/quadratisch?number=L40941) |
| O-ring 3.2 × 1.0 mm (inner × cord), NBR or FKM, 70 Shore ³ | 2 | – | O-ring dealer, e.g. [Hug Technik](https://www.hug-technik.com/o-ringe.html) |
| Neodymium magnet Ø6 × 3 mm ⁴ | 8 | €3.60 per 10 | [supermagnete](https://www.supermagnete.de/scheibenmagnete-neodym/scheibenmagnet-6mm-3mm_S-06-03-N) |

³ Not a common size, no shop price found. 3 × 1 mm is easy to get but has not been tested.<br>
⁴ The pockets are made for 3.2 mm. A 3 mm magnet sits 0.2 mm deeper.

## Motion and electronics

| Component | Qty | Price | Source |
|---|---|---|---|
| Galvo set 40K-HT: two-axis block and two drivers, with ±24 V supply ⁵ | 1 | €303.99 | [AliExpress](https://de.aliexpress.com/item/1005010046890873.html) |
| UC2 galvo board (with XIAO ESP32-S3) ⁶ | 1 | on request | [openUC2](https://openuc2.com/) |
| ESP32 NodeMCU, 38 pin, WROOM-32 | 1 | €6.80 | [BerryBase](https://www.berrybase.de/en/esp32-nodemcu-development-board) |
| OSOYOO breakout board for the 38-pin ESP32 | 1 | €19.99 | [Amazon](https://www.amazon.de/dp/B0DZ26SPDJ) |
| Stepper motor 28BYJ-48 (5 V) with ULN2003 driver | 1 | €2.20 | [BerryBase](https://www.berrybase.de/en/28byj-48-stepper-motor-5v-dc-uln2003a-driver-board) |
| DC/DC converter 24 V → 12 V, e.g. HW-140 ⁷ | 1 | €11.54 | [OpenELAB](https://openelab.io/de/products/hw140dcdc) |
| 5 V supply for the stepper driver | 1 | – | any, 1 A or more |
| Fan 40 mm, e.g. Noctua NF-A4x10 FLX (12 V) ⁸ | 1 | €15.90 | [Caseking](https://www.caseking.de/noctua-nf-a4x10-flx-luefter-40mm/LUNA-013.html) |
| Mains cable, wires, USB cables for both boards | – | – | any |

⁵ Ask the seller whether the variant you choose includes the supply.<br>
⁶ Not in the online shop. Description: [openUC2 documentation](https://docs.openuc2.com/dev/hw/electronics/galvo-interface/).<br>
⁷ Set it to 12 V with a multimeter **before** you connect the board.<br>
⁸ Choose the fan for the voltage you connect it to.

## Camera

| Component | Qty | Price | Source |
|---|---|---|---|
| Daheng MER2-630-60U3M, monochrome, USB 3, C-mount | 1 | €201.00 | [VA Imaging](https://va-imaging.com/de/products/usb-kamera-3-0-6-3mp-monochrom-sony-imx178-mer2-630-60u3m) |

This is an example, not a requirement. A camera that is already on the microscope works too if ImSwitch supports it.

## Screws and nuts

Total for both guides. Which screw goes where is listed there. Stainless steel A2, all with cylinder heads.

| Screw | Qty | Price | Source |
|---|---|---|---|
| DIN 7984 M3×5 (low head) | 2 | – | screw dealer |
| DIN 7984 M3×8 | 4 | €0.81 per 10 | [Schraubenking](https://www.schraubenking-shop.de/M3-x-8mm-Zylinderschraube-DIN7984-Edelstahl-A2-P006286) |
| DIN 7984 M3×12 | 2 | €0.83 per 10 | [Schraubenking](https://www.schraubenking-shop.de/M3-x-12mm-Zylinderschraube-DIN7984-Edelstahl-A2-P006290) |
| DIN 7984 M3×20 | 4 | €1.01 per 10 | [Schraubenking](https://www.schraubenking-shop.de/M3-x-20mm-Zylinderschraube-DIN7984-Edelstahl-A2-P006292) |
| DIN 7984 M4×8 | 4 | €0.83 per 10 | [Schraubenking](https://www.schraubenking-shop.de/M4-x-8mm-Zylinderschraube-DIN7984-Edelstahl-A2-P006293) |
| DIN 912 M2×8 | 4 | €0.05 each | [Normreich](https://www.normreich.de/1x-Zylinderschraube-M2x8-DIN-912-A2) |
| DIN 912 M2×12 | 2 | €0.05 each | [Normreich](https://www.normreich.de/1x-Zylinderschraube-M2x12-DIN-912-A2) |
| DIN 912 M3×5 | 12 | €3.27 per 100 | [Schraubenking](https://www.schraubenking-shop.de/M3-x-5mm-Zylinderschrauben-DIN912-Edelstahl-A2-P004799) |
| DIN 912 M3×8 | 18 | €2.02 per 100 | [Schraubenking](https://www.schraubenking-shop.de/M3-x-8mm-Zylinderschrauben-DIN912-Edelstahl-A2-P002607) |
| DIN 912 M3×10 | 6 | – | screw dealer |
| DIN 912 M3×12 | 16 | €2.23 per 100 | [Schraubenking](https://www.schraubenking-shop.de/M3-x-12mm-Zylinderschrauben-DIN912-Edelstahl-A2-P003067) |
| DIN 912 M3×14 | 4 | – | screw dealer |
| DIN 912 M3×16 | 4 | – | screw dealer |
| Nut M3, ISO 4032 | 30 | €1.44 per 100 | [Schraubenking](https://www.schraubenking-shop.de/M3-Sechskantmuttern-DIN934-Edelstahl-A2-P000447) |
| Nut M2 | 6 | – | screw dealer |
| Washer M3, ISO 7089 | 8, plus some for the alignment | – | screw dealer |
| Washer M4, 0.5 mm | some for the alignment | – | screw dealer |

## Consumables

Superglue, silicone grease, thin epoxy or clear lacquer, black foam (about 7 mm thick, two pieces of 26 × 32 mm), 4 rubber feet (Ø ≤ 12 mm), 1 cable tie.

## Optional

| Component | Qty | Price | Source |
|---|---|---|---|
| USB hub Exsys EX-1184HMVS-2, [when it helps](galvo-box/README.md#optional-accessory-usb-hub) | 1 | €113.10 | [Reichelt](https://www.reichelt.com/de/en/shop/product/usb_3_0_4-port_industrial_hub_4x_usb-a_15-kv_esd-389413) |
