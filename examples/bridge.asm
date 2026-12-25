# 24 MHz bridge, 16 requests, 0x96 marker then 16 answers.
# UART RX P4 / TX P5. P0 clock, P1 MOSI, P2 MISO, P3 active-low CS.
# Keep incoming starts at least 2083 captured clocks apart, including idle.
# The first nine symbol widths total 1874, leaving at least 209 high clocks.
# TX boundaries relative to start: 208 416 625 833 1041 1250 1458 1666 1874.
# RX deadlines, stop validation, 2.4 MHz mode 0 SPI and drain stay unchanged.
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
AT 269
OUTL P5
AT 311
INR P4
AT 477
OUTL P5
AT 519
INR P4
AT 686
OUTL P5
AT 727
INR P4
AT 894
OUTL P5
AT 936
INR P4
AT 1102
OUTL P5
AT 1144
INR P4
AT 1311
OUTL P5
AT 1352
INR P4
AT 1519
OUTL P5
AT 1561
INR P4
AT 1727
OUTL P5
AT 1769
INR P4
AT 1935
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
