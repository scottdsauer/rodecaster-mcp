"""Wire protocol: JUCE ValueTreeSynchroniser codec and HID framing.

Modules:

- :mod:`.constants`: safety-pinned IDs, report sizes, session-open (report 1 is never sent).
- :mod:`.juce_var`: compressed ints, C strings, ``juce::var`` values (lossless).
- :mod:`.valuetree`: ``ValueTree`` node streams.
- :mod:`.change`: the six change-frame types (one per HID message).
- :mod:`.hid_framing`: report-3 fragmentation, report-4 reassembly, outbound guard.
- :mod:`.tcp_frame`: the TCP-bridge container used by the third-party fixture.

Nothing here touches hardware or imports ``hid``.
"""
