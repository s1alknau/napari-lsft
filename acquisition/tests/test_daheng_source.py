"""
Daheng camera source without a camera: a stand-in for ``gxipy``.

Checks that the camera is listed, set up for software triggering, and that
every frame is exposed after it was asked for. Runnable with pytest or
directly:  python test_daheng_source.py
"""

import sys
import types

import numpy as np

SENSOR = (2064, 3088)  # MER2-630-60U3M


class FakeCamera:
    """Behaves like the MER2: limits, binning, triggering, frame buffer."""

    def __init__(self):
        self.values = dict(ExposureAuto="Continuous", GainAuto="Continuous",
                           BinningHorizontalMode="Sum", BinningVerticalMode="Sum",
                           BinningHorizontal=1, BinningVertical=1, OffsetX=8, OffsetY=8,
                           Width=640, Height=480, PixelFormat="Mono8",
                           AcquisitionMode="Continuous", TriggerSelector="FrameStart",
                           TriggerMode="Off", TriggerSource="Line0",
                           ExposureTime=10000.0, Gain=0.0)
        self.scene = 0          # what the sample looks like right now
        self.queue = [999]      # an old frame waiting in the buffer
        self.drop = 0           # incomplete frames still to come
        self.streaming = self.closed = False
        self.timeouts = []
        self.data_stream = [self]

    # feature control
    def get_remote_device_feature_control(self):
        return self

    def is_implemented(self, name):
        return name in self.values

    def is_writable(self, name):
        return not (self.streaming and name in ("Width", "Height", "PixelFormat"))

    def _feature(self, name):
        cam = self

        class Feature:
            def get(self):
                v = cam.values[name]
                return (0, v) if isinstance(v, str) else v

            def set(self, v):
                if name == "PixelFormat" and v not in ("Mono8", "Mono10"):
                    raise ValueError("not supported")
                lim = self.get_range() if not isinstance(v, str) else None
                if lim and not lim["min"] <= v <= lim["max"]:
                    raise ValueError(f"{name} out of range")
                cam.values[name] = v

            def get_range(self):
                full = dict(Width=SENSOR[1] // cam.values["BinningHorizontal"],
                            Height=SENSOR[0] // cam.values["BinningVertical"])
                hi = {"ExposureTime": 1e6, "Gain": 24.0, **full}.get(name, 4)
                return dict(min=8.0 if name == "ExposureTime" else 0, max=hi)

            def send_command(self):
                assert name == "TriggerSoftware" and cam.streaming
                cam.queue.append(cam.scene)
        return Feature()

    get_int_feature = get_float_feature = get_enum_feature = _feature
    get_bool_feature = get_command_feature = _feature

    # stream
    def stream_on(self):
        self.streaming = True

    def stream_off(self):
        self.streaming = False

    def close_device(self):
        self.closed = True

    def flush_queue(self):
        self.queue.clear()

    def get_image(self, timeout):
        self.timeouts.append(timeout)
        if not self.queue:
            return None
        value, shape = self.queue.pop(0), (self.values["Height"], self.values["Width"])
        bad = self.drop > 0
        self.drop -= bad
        img = np.full(shape, value, np.uint16)
        img.setflags(write=False)
        return types.SimpleNamespace(get_numpy_array=lambda: None if bad else img)


def install_fake(cameras):
    """Put a fake ``gxipy`` in place; ``cameras``: {serial: FakeCamera}."""
    class DeviceManager:
        def update_device_list(self):
            infos = [dict(model_name="MER2-630-60U3M", sn=sn, access_status=1)
                     for sn in cameras]
            return len(infos), infos

        def open_device_by_sn(self, sn):
            return cameras[sn]
    gx = types.ModuleType("gxipy")
    gx.DeviceManager = DeviceManager
    gx.GxAccessStatus = types.SimpleNamespace(NOACCESS=3)
    sys.modules["gxipy"] = gx


def test_daheng_source():
    from napari_lsft._camera import list_daheng_cameras, make_frame_source
    saved = sys.modules.pop("gxipy", None)
    try:
        cam = FakeCamera()
        install_fake({"ABC1": cam})
        assert list_daheng_cameras() == [dict(model="MER2-630-60U3M", sn="ABC1", free=True)]

        src = make_frame_source("gxipy", exposure_us=50000, gain_db=3, binning=4).open()
        v = cam.values
        assert (v["TriggerMode"], v["TriggerSource"]) == ("On", "Software")
        assert v["ExposureAuto"] == v["GainAuto"] == "Off"
        assert v["PixelFormat"] == "Mono10" and v["BinningHorizontalMode"] == "Average"
        assert src.frame_shape == (516, 772)
        assert "MER2-630-60U3M" in src.describe() and "Mono10" in src.describe()

        for scene in (1, 2, 3):  # each frame shows the sample as it is now
            cam.scene = scene
            frame = src.get_frame()
            assert frame.shape == (516, 772) and (frame == scene).all()
        frame[0, 0] = 7  # and is ours to change
        cam.drop, cam.scene = 2, 5
        assert src.get_frame()[0, 0] == 5  # incomplete frames are taken again
        cam.drop = 3
        try:
            src.get_frame()
            raise AssertionError("expected an error")
        except RuntimeError as e:
            assert "no complete image" in str(e)

        assert src.set_exposure(5e6) == 1e6 and src.set_gain(99) == 24.0
        cam.drop = 0
        src.get_frame()
        assert cam.timeouts[-1] == 3000  # long enough for a 1 s exposure
        src.close()
        assert cam.closed and not cam.streaming

        install_fake({})
        assert list_daheng_cameras() == []
        try:
            make_frame_source("gxipy").open()
            raise AssertionError("expected an error")
        except RuntimeError as e:
            assert "No Daheng camera found" in str(e)
    finally:
        sys.modules.pop("gxipy", None)
        if saved is not None:
            sys.modules["gxipy"] = saved


if __name__ == "__main__":
    test_daheng_source()
    print("ok")
