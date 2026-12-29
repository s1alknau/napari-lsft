"""
Stage and focus without hardware: stand-ins for Micro-Manager's core and for
the firmware of a UC2 board (behind the real UC2-REST motor class).

Runnable with pytest or directly:  python test_stage.py
"""

import threading
import time
import types

import numpy as np

from napari_lsft._devices.stage import (MicroManagerStage, SimulatedStage, StageError,
                                StageStopped, UC2Stage, autofocus)


def fails(error, fn, *args, text="", **kwargs):
    try:
        fn(*args, **kwargs)
    except error as e:
        assert text in str(e), e
        return
    raise AssertionError(f"expected {error.__name__}")


class FakeAxis:
    """Moves at a constant speed, like the firmware's step counter."""

    def __init__(self, speed):
        self.a = self.b = 0.0
        self.t0, self.speed = 0.0, speed

    def pos(self):
        way = (time.monotonic() - self.t0) * self.speed
        return self.a + float(np.clip(self.b - self.a, -way, way))

    def go(self, target, speed=None):
        self.a, self.b, self.t0 = self.pos(), float(target), time.monotonic()
        self.speed = speed or self.speed

    def halt(self):
        self.a = self.b = self.pos()


class FakeCore:
    """Micro-Manager's core with an XY stage and a focus drive."""

    def __init__(self, xy="ZeissXYStage", z="ZeissFocusAxis", blocked=False):
        self.xy, self.z, self.blocked = xy, z, blocked
        self.ax = [FakeAxis(2000) for _ in range(3)]
        self.moves, self.stopped, self.unloaded = [], [], False

    def loadSystemConfiguration(self, path):
        if path == "bad.cfg":
            raise RuntimeError("port in use")

    def getAPIVersionInfo(self):
        return "Device API version 75"

    def getXYStageDevice(self):
        return self.xy

    def getFocusDevice(self):
        return self.z

    def getXYPosition(self, label):
        assert label == self.xy
        return (self.ax[0].pos(), self.ax[1].pos())

    def getPosition(self, label):
        assert label == self.z
        return self.ax[2].pos()

    def setXYPosition(self, label, x, y):
        self.moves.append((label, x, y))
        if not self.blocked:
            self.ax[0].go(x)
            self.ax[1].go(y)

    def setPosition(self, label, z):
        self.moves.append((label, z))
        if not self.blocked:
            self.ax[2].go(z)

    def deviceBusy(self, label):
        axes = self.ax[:2] if label == self.xy else self.ax[2:]
        return any(a.pos() != a.b for a in axes)

    def stop(self, label):
        self.stopped.append(label)
        for a in (self.ax[:2] if label == self.xy else self.ax[2:]):
            a.halt()

    def unloadAllDevices(self):
        self.unloaded = True


def fake_board(enabled=(0, 1, 2, 3), is_done=True):
    """An ESP32Controller whose client talks to a simulated firmware."""
    from uc2rest.motor import Motor

    client = types.SimpleNamespace(sent=[], silent=False, is_wifi=False)
    axes = [FakeAxis(1) for _ in range(4)]
    client.axes = axes

    def post_json(path, payload, getReturn=True, nResponses=1, timeout=1):
        client.sent.append(payload)
        if path == "/motor_get":
            if client.silent:
                return "communication interrupted by timeout or reset"
            out = []
            for i, a in enumerate(axes):
                s = {"stepperid": i, "position": int(round(a.pos()))}
                if is_done:
                    s["isDone"] = int(a.pos() == a.b)
                out.append(s)
            return [{"qid": 1, "motor": {"steppers": out}}]
        for s in payload["motor"]["steppers"]:
            a = axes[s["stepperid"]]
            if s.get("isstop"):
                a.halt()
            elif s["stepperid"] in enabled:
                a.go(s["position"] + (0 if s["isabs"] else a.pos()), s["speed"])
        return 1
    client.post_json = post_json
    client.motor = Motor(client)
    client.serial = types.SimpleNamespace(is_connected=True, DEBUG=False,
                                          breakCurrentCommunication=lambda: None)
    return types.SimpleNamespace(client=client, is_connected=True,
                                 actual_port="COM4", close=lambda: fails)


def test_micro_manager():
    core = FakeCore()
    core.ax[2].a = core.ax[2].b = 3000.0  # a focus drive is never at zero
    st = MicroManagerStage("scope.cfg", core=core).connect()
    assert st.axes == ("X", "Y", "Z") and core.moves == []  # connecting is still
    assert st.limits("Z") == (2900.0, 3100.0)
    seen = []
    assert abs(st.move_by(seen.append, X=150)["X"] - 150) < 1 and len(seen) > 1
    assert core.moves == [("ZeissXYStage", 150.0, 0.0)]  # Z was left alone
    st.move_to(Z=3050.0)
    assert core.moves[-1] == ("ZeissFocusAxis", 3050.0)
    n = len(core.moves)
    fails(StageError, st.move_to, Z=3101.0, text="outside")
    fails(StageError, st.move_to, X=0.0, Z=2000.0, text="outside")
    fails(StageError, st.move_to, Z=float("nan"), text="outside")
    assert len(core.moves) == n  # refused as a whole
    st.close()
    assert core.unloaded

    st = MicroManagerStage("scope.cfg", core=FakeCore(xy="")).connect()
    assert st.axes == ("Z",)
    fails(StageError, st.move_by, X=10, text="no X")
    fails(StageError, MicroManagerStage("scope.cfg", core=FakeCore("", "")).connect)
    fails(StageError, MicroManagerStage("bad.cfg", core=FakeCore()).connect, text="ZEN")
    st = MicroManagerStage("scope.cfg", core=FakeCore(blocked=True)).connect()
    fails(StageError, st.move_by, Z=20, text="did not arrive")


def test_stop():
    core = FakeCore()
    st = MicroManagerStage("scope.cfg", core=core).connect()
    threading.Timer(0.2, st.stop).start()
    fails(StageStopped, st.move_by, X=1900)
    assert set(core.stopped) == {"ZeissXYStage", "ZeissFocusAxis"}
    assert 100 < core.ax[0].pos() < 1500
    fails(StageStopped, st.move_by, X=10)  # until the next user action
    st.arm()
    st.move_by(X=10)


def test_uc2():
    scale = {"X": 0.3125, "Y": 0.3125, "Z": -0.5}
    for is_done in (True, False):  # our firmware tells, others may not
        board = fake_board(is_done=is_done)
        st = UC2Stage(scale, controller=board, speed=2000).connect()
        assert not any("motor" in p for p in board.client.sent)
        pos = st.move_by(X=100, Z=20)
        steps = [int(a.pos()) for a in board.client.axes]
        assert steps == [0, 320, 0, -40], steps  # A (capillary) stays put
        assert abs(pos["X"] - 100) < 0.2 and abs(pos["Z"] - 20) < 0.3
        for _ in range(3):  # small steps do not add up errors
            st.move_by(X=0.3125)
        assert int(board.client.axes[1].pos()) == 323
        n = len(board.client.sent)
        fails(StageError, st.move_by, Z=200, text="outside")
        assert not any("motor" in p for p in board.client.sent[n:])
        st.stop()
        ids = [s["stepperid"] for p in board.client.sent if "motor" in p
               for s in p["motor"]["steppers"] if s.get("isstop")]
        assert sorted(ids) == [1, 2, 3]  # not the capillary
        st.arm()

    # An axis that is switched off in the firmware only claims to be done.
    st = UC2Stage(scale, controller=fake_board(enabled=(0,))).connect()
    fails(StageError, st.move_by, X=50, text="firmware")
    # No answer must not be taken for position 0.
    board = fake_board()
    st = UC2Stage(scale, controller=board).connect()
    st.move_by(X=50)
    board.client.silent = True
    fails(StageError, st.position, text="does not report")
    # Restarted far from the start point: the count is not to be trusted.
    board.client.silent = False
    st.range_um["X"] = 20
    st.set_start()
    board.client.axes[1] .a = board.client.axes[1].b = 0
    fails(StageError, st.move_to, X=50, text="outside")
    fails(StageError, UC2Stage({"X": 0}, controller=board).connect, text="per step")


def test_controller_move_xyz():
    from napari_lsft._devices.lsft_board import ESP32Controller
    c = ESP32Controller()
    c._client = fake_board().client
    c.move_xyz(x=100, blocking=False)
    sent = [s for p in c._client.sent for s in p["motor"]["steppers"]]
    assert [(s["stepperid"], s["position"]) for s in sent] == [(1, 100)]


def test_autofocus():
    from napari_lsft._devices.simulate import SimulatedRig
    rig = SimulatedRig()
    rig.laser_on(255)
    st = SimulatedStage(speed_um_s=5000).connect()
    rig.stage = st
    best, zs, _ = autofocus(st, rig.get_frame, 50, 5, settle=0)
    assert abs(best - st.focus_um) < 3 and abs(st.position()["Z"] - best) < 0.1, best
    assert len(zs) == 21

    st.move_to(Z=-50)  # the focus lies outside the search range: go back
    fails(StageError, autofocus, st, rig.get_frame, 20, 5, settle=0, text="end of")
    assert abs(st.position()["Z"] + 50) < 0.1
    fails(StageError, autofocus, st, rig.get_frame, 60, 5, text="outside")
    st.move_to(Z=20)
    rig.laser_off()  # nothing but noise
    fails(StageError, autofocus, st, rig.get_frame, 30, 5, settle=0, text="Autofocus")
    assert abs(st.position()["Z"] - 20) < 0.1

    def grab():
        st.stop()
        return np.zeros((9, 9))
    fails(StageStopped, autofocus, st, grab, 30, 5, settle=0)
    assert abs(st.position()["Z"] + 10) < 0.1  # stays where it was stopped


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
