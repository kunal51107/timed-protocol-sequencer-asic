# Fixed-length SPI mode 0 target. See SPI_TARGET.md for controller limits.
# P0 SCK, P1 MOSI, P2 MISO (push-pull), P3 CS_N. Idle clock low.
.od 0
idle: HIGH P3
      LOW P3
      LY 1          # Use LY 2 for fixed two-byte frames
byte: BR 7 empty
      BR 8 full
      PULL          # Consume on selection, even if subsequently cancelled
      LX 8
      GET P3
      JB cancel
send: OUTH P2
rise: GET P3
      JB cancel
      GET P0
      JNB rise
      INL P1
fall: GET P3
      JB cancel
      GET P0
      JB fall
      DX send
      GET P3        # Qualify the eighth falling edge before committing
      JB cancel
      PUSH
      DY byte
      HIGH P3       # Completed. Hold the last bit until deselection
cancel: Z P2
      J idle
empty: TRAP 11
full: TRAP 12
