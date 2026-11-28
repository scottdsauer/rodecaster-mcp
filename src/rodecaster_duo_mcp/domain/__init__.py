"""Domain layer: friendly names <-> device paths, and mute polarity.

- :mod:`.mute`: the single place that maps "muted" to a wire bool
  (hardware-verified, true = muted; CLAUDE.md rule 4).
- :mod:`.channels`: channel strips ("Channel N" by strip position), mix cells
  and processing toggles, all discovered from the live tree. Source and bus
  labels are prior-art hints only (checklists H7, H8); channels are never
  looked up by them until the mapping is hardware-verified.
"""
