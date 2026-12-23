# Single-drop 1-Wire Read ROM, standard speed, 24 MHz
# P0 has an external pull-up. RX is exactly 8 bytes, least significant bit first.
.od 1
    Z P0
    D 240
    GET P0
    JNB stuck
    LO P0
    D 4000
    D 4000
    D 3999
    Z P0            # reset low for 500 us
    D 1681
    GET P0          # pad captured 70 us after release
    JB absent
    D 4000
    D 4000
    D 2400
    GET P0
    JNB stuck

    LIT T 0x33      # Read ROM
    LX 8
    MARK
    NOP
write:
    LO P0
    AT 145
    OUTL P0         # release a one at 6 us, keep a zero low
    AT 1513
    Z P0            # zero low for 63 us
    AT 1650
    GET P0
    JNB stuck
    DX next_write
    LY 8
    LX 8
    J next_read
next_write:
    PER 1680
    J write

read:
    LO P0
    AT 73
    Z P0            # 3 us low
    AT 315
    INR P0          # pad captured at 13 us
    AT 1650
    GET P0
    JNB stuck
    DX next_read
    PUSH
    LX 8
    DY next_read
    HALT
next_read:
    PER 1680
    J read
absent:
    TRAP 3
stuck:
    TRAP 4
