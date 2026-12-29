"""
Everything the plugin talks to. No Qt here, so scripts can use it too.

- ``lsft_board``  ESP32 with lasers and rotation: :class:`ESP32Controller`
- ``galvo``       galvo board that sweeps the light sheet: :class:`GalvoScanner`
- ``camera``      image sources (ImSwitch, Daheng): :func:`make_frame_source`
- ``stage``       XY stage and focus (Zeiss, UC2, simulated), autofocus
- ``simulate``    a rig without hardware: :class:`SimulatedRig`
- ``scene``       a larger simulated sample to drive around in
"""
