"""
Pluggable camera frame sources for LSFT acquisition.

The acquisition talks only to the :class:`FrameSource` interface, so the actual
image origin is swappable:

- :class:`ImSwitchHTTPSource`  - pull frames from a running ImSwitch over its
  REST API (``/RecordingController/snapImage``), full bit depth. Best fit for
  the step-and-shoot LSFT loop (rotate -> grab).
- :class:`GxipySource`         - grab directly from a Daheng camera via the
  ``gxipy`` SDK, without ImSwitch.
- :class:`ImSwitchStreamSource` - subscribe to ImSwitch's Socket.IO frame
  stream for a live preview (experimental; see class docstring).

Use :func:`make_frame_source` to pick one by name.

Only numpy is always required; ``requests`` (HTTP), ``gxipy`` (Daheng, taken
from the installed Galaxy SDK) and
``python-socketio`` + ``msgpack`` (stream) are imported lazily.
"""

from __future__ import annotations

import io
import threading
from abc import ABC, abstractmethod
from typing import Callable, Optional

import numpy as np


class FrameSource(ABC):
    """Abstract source of camera frames."""

    #: Pixels averaged in both directions; None = the source cannot tell.
    binning: Optional[int] = None

    #: Every frame is exposed after :meth:`get_frame` was called. Otherwise it may
    #: be older, e.g. from before a laser was switched.
    exposes_on_request = False

    @property
    def camera_id(self) -> str:
        """Tells cameras apart: a measured pixel size holds for one of them."""
        return type(self).__name__

    @abstractmethod
    def open(self) -> "FrameSource":
        """Prepare the source (connect / start acquisition). Returns self."""

    @abstractmethod
    def get_frame(self) -> np.ndarray:
        """Return the most recent frame as a 2D numpy array."""

    def close(self) -> None:
        """Release the source."""

    def __enter__(self):
        return self.open()

    def __exit__(self, *exc):
        self.close()


# --------------------------------------------------------------------------- #
# ImSwitch over HTTP (snap polling) - full bit depth
# --------------------------------------------------------------------------- #

class ImSwitchHTTPSource(FrameSource):
    """Pull frames from a running ImSwitch via its REST API.

    ``/RecordingController/snapImage?output=true&toList=true`` returns the frame
    as a full-bit-depth JSON array. ``full_bit_depth=False`` uses the faster but
    8-bit ``snapNumpyToFastAPI`` PNG endpoint instead.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 8001,
                 detector: Optional[str] = None, full_bit_depth: bool = True,
                 secure: Optional[bool] = None, verify: bool = False,
                 timeout: float = 30.0):
        # secure=None -> auto-detect (ImSwitch defaults to SSL/https, often with
        # a self-signed cert, hence verify defaults to False).
        self.host = host
        self.port = port
        self.detector = detector
        self.full_bit_depth = full_bit_depth
        self.secure = secure
        self.verify = verify
        self.timeout = timeout
        self._requests = None
        self.base = None

    @property
    def camera_id(self) -> str:
        return f"ImSwitch {self.detector or ''}".strip()

    def _url(self, scheme: str) -> str:
        return f"{scheme}://{self.host}:{self.port}"

    def open(self):
        import requests  # lazy
        try:  # quiet the self-signed-cert warning
            import urllib3
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        except Exception:
            pass
        self._requests = requests
        schemes = (["https"] if self.secure else ["http"]) if self.secure is not None \
            else ["https", "http"]
        last = None
        for scheme in schemes:
            try:
                r = requests.get(self._url(scheme) + "/SettingsController/getDetectorNames",
                                 timeout=self.timeout, verify=self.verify)
                r.raise_for_status()
                self.base = self._url(scheme)
                names = r.json()
                if self.detector is None and names:
                    self.detector = names[0]
                return self
            except Exception as e:
                last = e
        raise ConnectionError(
            f"Could not reach ImSwitch at {self.host}:{self.port} "
            f"(is it running with the HTTP server?). {last}")

    def get_frame(self) -> np.ndarray:
        req = self._requests
        if self.full_bit_depth:
            r = req.get(f"{self.base}/RecordingController/snapImage",
                        params={"output": "true", "toList": "true"},
                        timeout=self.timeout, verify=self.verify)
            r.raise_for_status()
            return np.asarray(r.json())
        # 8-bit PNG path
        from PIL import Image  # lazy
        params = {"detectorName": self.detector} if self.detector else {}
        r = req.get(f"{self.base}/RecordingController/snapNumpyToFastAPI",
                    params=params, timeout=self.timeout, verify=self.verify)
        r.raise_for_status()
        return np.asarray(Image.open(io.BytesIO(r.content)))


# --------------------------------------------------------------------------- #
# Daheng camera directly (gxipy) - no ImSwitch needed
# --------------------------------------------------------------------------- #

def _import_gxipy():
    """Daheng's ``gxipy``, from the environment or the installed Galaxy SDK.

    ``gxipy`` is not on PyPI: it comes as a folder in the SDK's Python samples,
    so it is loaded from there. It also imports ``numpy.compat``, which newer
    numpy versions no longer have; a stand-in is offered during the import.
    """
    import importlib.util
    import os
    import sys
    import types

    if "gxipy" in sys.modules:
        return sys.modules["gxipy"]
    if importlib.util.find_spec("gxipy") is None:
        roots = [os.environ.get("GALAXY_SDK_DEVELOPMENT"),
                 r"C:\Program Files\Daheng Imaging\GalaxySDK\Development"]
        for root in filter(None, roots):
            path = os.path.join(root, "Samples", "Python")
            if os.path.isdir(os.path.join(path, "gxipy")):
                sys.path.append(path)
                break
        else:
            raise RuntimeError(
                "The Daheng Galaxy SDK is not installed. Get 'Galaxy Windows "
                "SDK' from daheng-imaging.com, install it and restart napari.")
    shim = None
    try:
        import numpy.compat  # noqa: F401
    except ImportError:
        shim = types.ModuleType("numpy.compat")
        shim.long = int
        sys.modules["numpy.compat"] = shim
    try:
        import gxipy
    finally:
        if shim is not None:
            sys.modules.pop("numpy.compat", None)
    return gxipy


def list_daheng_cameras() -> list:
    """Daheng cameras connected right now.

    One dict each: ``model``, ``sn`` and ``free`` (False while another
    program, such as ImSwitch or Galaxy Viewer, has it open).
    """
    gx = _import_gxipy()
    _num, infos = gx.DeviceManager().update_device_list()
    return [dict(model=d["model_name"], sn=d["sn"],
                 free=d["access_status"] != gx.GxAccessStatus.NOACCESS)
            for d in infos or []]


class GxipySource(FrameSource):
    """Grab frames straight from a Daheng camera (Galaxy SDK, no ImSwitch).

    Every frame is triggered, by software unless :meth:`use_trigger` says
    otherwise: exposure starts after :meth:`get_frame` is called. A free-running camera would hand out a
    buffered frame instead, possibly exposed before the capillary had turned
    to the current angle.

    Parameters
    ----------
    sn : str, optional
        Serial number; default is the first camera found.
    exposure_us, gain_db : float, optional
        None keeps the camera's own value.
    binning : int
        1, 2 or 4: pixels averaged in both directions.
    """

    exposes_on_request = True

    def __init__(self, sn: Optional[str] = None,
                 exposure_us: Optional[float] = None,
                 gain_db: Optional[float] = None, binning: int = 1):
        self.sn = sn
        self.exposure_us = exposure_us
        self.gain_db = gain_db
        self.binning = int(binning)
        self.model = ""
        self._mgr = None  # must outlive the camera: it closes the library
        self._cam = None
        self._features = None
        self._lock = threading.RLock()
        self._fire = None  # asks for an external pulse; None = by software

    @property
    def camera_id(self) -> str:
        return f"Daheng {self.sn}"

    # ---- features ----
    def _set(self, kind: str, name: str, value, required: bool = False) -> bool:
        """Set a camera feature; optional ones may be missing on a model."""
        f = self._features
        try:
            if not (f.is_implemented(name) and f.is_writable(name)):
                raise RuntimeError("not available")
            getattr(f, f"get_{kind}_feature")(name).set(value)
            return True
        except Exception as e:  # noqa: BLE001 - the SDK has many own types
            if required:
                raise RuntimeError(f"{self.model}: cannot set {name}: {e}") from e
            return False

    def _get(self, kind: str, name: str, default=None):
        try:
            return getattr(self._features, f"get_{kind}_feature")(name).get()
        except Exception:  # noqa: BLE001
            return default

    def _range(self, name: str):
        r = self._features.get_float_feature(name).get_range()
        return float(r["min"]), float(r["max"])

    def set_exposure(self, us: float) -> float:
        """Exposure in microseconds, kept within the camera's range."""
        with self._lock:
            lo, hi = self._range("ExposureTime")
            self.exposure_us = min(max(float(us), lo), hi)
            self._set("float", "ExposureTime", self.exposure_us, required=True)
        return self.exposure_us

    def set_gain(self, db: float) -> float:
        with self._lock:
            lo, hi = self._range("Gain")
            self.gain_db = min(max(float(db), lo), hi)
            self._set("float", "Gain", self.gain_db, required=True)
        return self.gain_db

    def use_trigger(self, fire=None, line: str = "Line2") -> None:
        """Choose what starts the exposure.

        ``fire`` is called for every frame and must lead to one rising edge on
        the camera input ``line``; None goes back to the software trigger.
        Line2 (pin 5, ground on pin 2) takes the galvo board's 3.3 V. Line0
        does not: it needs at least 5 V.
        """
        with self._lock:
            if self._cam is None:
                raise RuntimeError("The Daheng camera is not connected.")
            self._cam.stream_off()
            try:
                if fire is not None:
                    self._set("enum", "LineSelector", line, required=True)
                    self._set("enum", "LineMode", "Input")
                    self._set("bool", "LineInverter", False)
                    self._set("enum", "TriggerSource", line, required=True)
                    self._set("enum", "TriggerActivation", "RisingEdge")
                    self._set("float", "TriggerDelay", 0.0)
                else:
                    self._set("enum", "TriggerSource", "Software", required=True)
                self._fire = fire
            finally:
                self._cam.stream_on()

    # ---- life cycle ----
    def open(self):
        gx = _import_gxipy()
        self._mgr = gx.DeviceManager()
        num, infos = self._mgr.update_device_list()
        if not num:
            self._mgr = None
            raise RuntimeError(
                "No Daheng camera found. Check the USB 3 cable and close "
                "other programs that use the camera.")
        info = next((d for d in infos if self.sn in (None, d["sn"])), None)
        if info is None:
            self._mgr = None
            raise RuntimeError(f"Daheng camera {self.sn} is not connected.")
        self.sn, self.model = info["sn"], info["model_name"]
        try:
            self._cam = self._mgr.open_device_by_sn(self.sn)
            self._features = self._cam.get_remote_device_feature_control()
            self._configure()
            self._cam.stream_on()
        except Exception:
            self.close()
            raise
        return self

    def _configure(self):
        # Same brightness for the same light in every frame.
        for name in ("ExposureAuto", "GainAuto"):
            self._set("enum", name, "Off")
        self._set("bool", "GammaEnable", False)
        # Binning first, then the full field: the largest width depends on it.
        for name in ("BinningHorizontalMode", "BinningVerticalMode"):
            self._set("enum", name, "Average")
        for name in ("BinningHorizontal", "BinningVertical"):
            self._set("int", name, self.binning, required=self.binning > 1)
        for off, size in (("OffsetX", "Width"), ("OffsetY", "Height")):
            self._set("int", off, 0)
            try:
                top = self._features.get_int_feature(size).get_range()["max"]
                self._set("int", size, int(top))
            except Exception:  # noqa: BLE001 - keep the size it has
                pass
        for fmt in ("Mono16", "Mono12", "Mono10", "Mono8"):
            if self._set("enum", "PixelFormat", fmt):
                break
        self._set("enum", "AcquisitionMode", "Continuous")
        self._set("enum", "TriggerSelector", "FrameStart")
        self._set("enum", "TriggerMode", "On", required=True)
        self._set("enum", "TriggerSource", "Software", required=True)
        if self.exposure_us is not None:
            self.set_exposure(self.exposure_us)
        else:
            self.exposure_us = self._get("float", "ExposureTime")
        if self.gain_db is not None:
            self.set_gain(self.gain_db)

    @property
    def frame_shape(self):
        """``(height, width)`` in pixels, binning included."""
        return (int(self._get("int", "Height", 0)), int(self._get("int", "Width", 0)))

    def describe(self) -> str:
        h, w = self.frame_shape
        fmt = self._get("enum", "PixelFormat", "")
        if isinstance(fmt, (tuple, list)):
            fmt = next((x for x in fmt if isinstance(x, str)), "")
        return f"{self.model}, SN {self.sn}, {w} x {h} px {fmt}".rstrip()

    def get_frame(self) -> np.ndarray:
        with self._lock:
            if self._cam is None:
                raise RuntimeError("The Daheng camera is not connected.")
            stream = self._cam.data_stream[0]
            timeout = int((self.exposure_us or 0) / 1000 + 2000)
            for _ in range(3):  # a frame can arrive incomplete over USB
                stream.flush_queue()
                if self._fire is not None:
                    self._fire()
                else:
                    self._features.get_command_feature("TriggerSoftware").send_command()
                raw = stream.get_image(timeout)
                arr = None if raw is None else raw.get_numpy_array()
                if arr is not None:
                    return np.array(arr)  # the SDK's own array is read-only
                if raw is None and self._fire is not None:
                    raise RuntimeError(
                        f"{self.model}: no image after the galvo trigger. Check "
                        "the cable from the galvo board's Frame socket to camera "
                        "pin 5 (Line2) and pin 2 (GND).")
            raise RuntimeError(
                f"{self.model}: no complete image after 3 tries. Check that it "
                "is on a USB 3 port, with a good cable.")

    def close(self):
        with self._lock:
            cam, self._cam = self._cam, None
            self._features = None
            self._fire = None
            if cam is not None:
                for step in (cam.stream_off, cam.close_device):
                    try:
                        step()
                    except Exception:  # noqa: BLE001 - e.g. cable pulled
                        pass
            self._mgr = None


# --------------------------------------------------------------------------- #
# ImSwitch Socket.IO live stream (experimental)
# --------------------------------------------------------------------------- #

class ImSwitchStreamSource(FrameSource):
    """Subscribe to ImSwitch's Socket.IO frame stream (live preview).

    ImSwitch emits frames as MessagePack payloads on the ``frame`` event
    (``{'metadata': {...}, 'data': <raw>}`` for binary or ``{'image': <jpeg>}``
    for JPEG). This source keeps the latest decoded frame; :meth:`get_frame`
    returns it, and :meth:`start_stream` pushes each new frame to a callback
    (e.g. to update a napari layer).

    Experimental: ImSwitch's exact per-client frame handshake/event name can
    vary by version, so verify against your ImSwitch build. For the LSFT
    step-and-shoot acquisition prefer :class:`ImSwitchHTTPSource`; use this for
    a live view only.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 8001,
                 event: str = "frame", secure: bool = False):
        scheme = "https" if secure else "http"
        self.url = f"{scheme}://{host}:{port}"
        self.event = event
        self._sio = None
        self._latest: Optional[np.ndarray] = None
        self._callback: Optional[Callable[[np.ndarray], None]] = None

    def _decode(self, payload) -> Optional[np.ndarray]:
        import msgpack  # lazy
        try:
            msg = msgpack.unpackb(payload, raw=False)
        except Exception:
            return None
        if not isinstance(msg, dict):
            return None
        if "image" in msg:  # JPEG
            from PIL import Image
            return np.asarray(Image.open(io.BytesIO(msg["image"])))
        if "data" in msg:  # raw binary
            meta = msg.get("metadata", {})
            shape = meta.get("shape")
            dtype = meta.get("dtype", "uint8")
            buf = np.frombuffer(msg["data"], dtype=dtype)
            return buf.reshape(shape) if shape else buf
        return None

    def open(self):
        import socketio  # lazy
        self._sio = socketio.Client(reconnection=True)

        @self._sio.on(self.event)
        def _on_frame(payload):  # noqa: unused
            frame = self._decode(payload)
            if frame is not None:
                self._latest = frame
                if self._callback is not None:
                    self._callback(frame)

        self._sio.connect(self.url, socketio_path="/socket.io")
        return self

    def start_stream(self, callback: Callable[[np.ndarray], None]):
        """Call ``callback(frame)`` for every incoming frame."""
        self._callback = callback

    def get_frame(self) -> np.ndarray:
        if self._latest is None:
            raise RuntimeError("No frame received yet from the stream.")
        return self._latest

    def close(self):
        try:
            if self._sio is not None:
                self._sio.disconnect()
        finally:
            self._sio = None


# --------------------------------------------------------------------------- #
# Factory
# --------------------------------------------------------------------------- #

def _simulated_source(scene=False, **kwargs):
    if scene:  # a larger world to drive around in with the simulated stage
        from .scene import SceneRig
        return SceneRig(**kwargs)
    from .simulate import SimulatedRig  # local: pulls in scipy
    return SimulatedRig(**kwargs)


_SOURCES = {
    "imswitch-http": ImSwitchHTTPSource,
    "imswitch-stream": ImSwitchStreamSource,
    "gxipy": GxipySource,
    "simulated": _simulated_source,
}


def make_frame_source(kind: str = "imswitch-http", **kwargs) -> FrameSource:
    """Create a frame source by name.

    kind : "imswitch-http" (default) | "imswitch-stream" | "gxipy" | "simulated"

    "simulated" needs no hardware at all and doubles as the rotation
    controller; see :class:`napari_lsft._devices.simulate.SimulatedRig` and, with
    ``scene=True``, :class:`napari_lsft._devices.scene.SceneRig`.
    """
    try:
        cls = _SOURCES[kind]
    except KeyError:
        raise ValueError(
            f"Unknown frame source {kind!r}. Options: {sorted(_SOURCES)}"
        )
    return cls(**kwargs)
