# Model feasibility probe for 2b169e4. One batch has 16 requests.
# P4 UART RX, P5 UART TX. P0 SCK, P1 MOSI, P2 MISO, P3 CS_N.
# 24 MHz. High idle. The first reply is 0x96, then one reply per SPI byte.
# 2.4 MHz SCK version. The 2 MHz reference uses D 3 for both D 2 waits.
.od 0
HI P3
HI P5
LO P0
LO P1
LY 16
LIT T 0x96
HIGH P4
listen: FALL P4
MARK
AT 59
GET P4
JB listen
LO P5
# After the accepted start, interleave prior reply and new RX data.
AT 270
OUTL P5
AT 311
INR P4
AT 479
OUTL P5
AT 519
INR P4
AT 687
OUTL P5
AT 727
INR P4
AT 895
OUTL P5
AT 936
INR P4
AT 1104
OUTL P5
AT 1144
INR P4
AT 1312
OUTL P5
AT 1352
INR P4
AT 1520
OUTL P5
AT 1561
INR P4
AT 1729
OUTL P5
AT 1769
INR P4
AT 1937
HI P5
AT 1942
GET P4
JNB framing
# Swap LSB-first UART input for MSB-first SPI output.
R2T
LX 8
LO P3
NOP
spi: OUTH P1
D 2
HI P0
D 1
INL P2
D 2
LO P0
DX spi
D 4
HI P3
R2T
DY next
# Send final result without requesting an extra SPI transfer.
D 156
LO P5
D 207
OUTL P5
D 208
OUTL P5
D 207
OUTL P5
D 207
OUTL P5
D 208
OUTL P5
D 207
OUTL P5
D 207
OUTL P5
D 208
OUTL P5
D 207
HI P5
D 208
HALT
# Signal a missing idle gap instead of starting SPI on an ambiguous frame.
next: GET P4
JNB overrun
J listen
overrun: TRAP 6
framing: TRAP 5
