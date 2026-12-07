"""Configuration snapshots (#102): capture the console's settings, store them
locally, and diff them against the live console.

Restoring writes through the normal SafeWriter (``restore.py`` plans it;
``handlers.restore_snapshot`` runs it), and real writes save an automatic
snapshot first (``auto.py``).
"""
