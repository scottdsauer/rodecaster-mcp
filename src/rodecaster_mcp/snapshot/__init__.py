"""Configuration snapshots (#102): capture the console's settings, store them
locally, and diff them against the live console.

Read-only towards the console. Restoring a snapshot (a real write) is a later
step and will go through the normal SafeWriter.
"""
