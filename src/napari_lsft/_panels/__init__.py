"""
The cards of the two napari panels, one file each.

A card is a ``QGroupBox`` that owns its controls and what they do. Cards of
the control panel get the panel itself as ``panel`` and find through it the
shared devices (``panel.controller``, ``panel.galvo``, ``panel.source``) and
each other (``panel.camera.stop_live()``). ``style`` and ``tooltips`` hold the
common look.
"""
