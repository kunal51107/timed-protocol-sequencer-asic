# Deliberate negative control. No cancellation while waiting for a clock.
.od 0
idle: HIGH P3
      LOW P3
      BR 7 empty
      BR 8 full
      PULL
      LX 8
bit:  OUTH P2
      RISE P0
      INL P1
      FALL P0
      DX bit
      PUSH
      HIGH P3
      Z P2
      J idle
empty: TRAP 11
full: TRAP 12
