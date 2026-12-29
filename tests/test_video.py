"""Scale bar and video of the volume, without a window."""

import numpy as np
import pytest

from napari_lsft._video import GIF_SIZE, SIZE, VideoWriter, onto_axis, turned


@pytest.fixture
def card(viewer, messages):
    from napari_lsft._panels.recon_show import ShowCard
    return ShowCard(viewer)


def add_volume(viewer, **kwargs):
    return viewer.add_image(np.random.default_rng(0).random((12, 20, 20), np.float32),
                            name="LSFT Reconstruction", **kwargs)


def test_scale_bar(card, viewer, messages, until):
    card.chk_bar.setChecked(True)
    assert "No reconstruction" in messages[-1] and not card.chk_bar.isChecked()
    raw = viewer.add_image(np.zeros((30, 12, 20)), name="LSFT raw stack")
    volume = add_volume(viewer)
    until(lambda: card._layer is volume)
    card.chk_bar.setChecked(True)
    assert "voxel size" in messages[-1] and not card.chk_bar.isChecked()

    viewer.dims.set_current_step(0, 7)
    viewer.camera.zoom, viewer.camera.center = 3.0, (0.0, 6.0, 10.0)
    card.spin_voxel.setValue(4.0)
    assert np.all(volume.scale == 1)  # not before the bar is wanted
    card.chk_bar.setChecked(True)
    assert viewer.scale_bar.visible
    for layer in (raw, volume):
        assert np.all(layer.scale == 4) and str(layer.units[0]) == "micrometer"
    assert viewer.dims.current_step[0] == 7  # same slice, same view
    assert viewer.camera.zoom == 0.75 and viewer.camera.center == (0.0, 24.0, 40.0)
    card.spin_voxel.setValue(2.0)
    assert np.all(volume.scale == 2) and viewer.camera.zoom == 1.5
    # A new volume joins, one in micrometers already is left as it is.
    copy = add_volume(viewer, scale=volume.scale, units=volume.units)
    new = add_volume(viewer, metadata={"voxel_um": 2.0})
    until(lambda: np.all(new.scale == 2))
    assert np.all(copy.scale == 2)

    card.chk_bar.setChecked(False)
    assert not viewer.scale_bar.visible
    assert np.all(volume.scale == 1) and str(volume.units[0]) == "pixel"
    assert viewer.camera.zoom == 3.0 and viewer.dims.current_step[0] == 7


def test_voxel_size_comes_with_the_volume(card, viewer, until):
    first = add_volume(viewer, metadata={"voxel_um": 4.0})
    until(lambda: card.spin_voxel.value() == 4.0)
    card.spin_voxel.setValue(5.0)
    add_volume(viewer, metadata={"voxel_um": 0.65})
    until(lambda: card.spin_voxel.value() == 0.65)
    viewer.layers.selection.active = first
    until(lambda: card.spin_voxel.value() == 5.0)  # typed


def test_voxel_size_of_a_scan():
    from napari_lsft._panels.recon_method import voxel_um
    assert voxel_um({"light_sheet": "Simulation: test scene"}) == 4.0
    assert voxel_um({"pixel_um": 0.65}) == 0.65
    assert voxel_um({}) == 0


def test_one_turn_around_the_capillary():
    view, up = (0.6, 0.8, 0.0), (-0.8, 0.6, 0.0)
    for degrees in (0, 360):
        assert np.allclose(turned(view, up, degrees), (view, up))
    v, u = turned(view, up, 90)
    assert np.allclose(v, (0.6, 0, 0.8)) and abs(np.dot(v, u)) < 1e-9


def test_one_turn_around_the_other_axes():
    view, up = (1.0, 0.0, 0.0), (0.0, -1.0, 0.0)
    assert np.allclose(turned(view, up, 90, axis=1), ((0, 0, -1), up))
    assert np.allclose(turned(view, up, 90, axis=2), ((0, 1, 0), (1, 0, 0)))
    middle = np.array([50.0, 20.0, 20.0])
    assert np.allclose(onto_axis((30, 25, 28), (0, 1, 0), middle, axis=1), (50, 25, 20))


def test_several_axes_one_turn_each(card, viewer, messages, until, monkeypatch, tmp_path):
    from napari_lsft._panels import recon_show
    views = []

    def screenshot(size=(300, 400), **_):
        views.append(viewer.camera.view_direction)
        return np.zeros((*size, 4), np.uint8)

    object.__setattr__(viewer, "screenshot", screenshot)
    monkeypatch.setattr(recon_show.QFileDialog, "getSaveFileName",
                        lambda *_: (str(tmp_path / "turn.gif"), ""))
    add_volume(viewer)
    viewer.dims.ndisplay = 3
    viewer.camera.angles = (10, 20, 30)
    card.spin_seconds.setValue(2)
    card.chk_axes[0].setChecked(False)
    card.btn_video.click()
    assert "at least one axis" in messages[-1] and not views
    card.chk_axes[1].setChecked(True)
    card.chk_axes[2].setChecked(True)
    card.btn_video.click()
    until(lambda: messages[-1].startswith("Saved"))
    views = np.array(views[1:])  # the first one is for the size
    assert len(views) == 60 and np.allclose(views[0], views[30], atol=1e-6)
    # The part along the axis stays while turning around it.
    assert np.ptp(views[:30, 1]) < 1e-6 < 0.1 < np.ptp(views[30:, 1])
    assert np.ptp(views[30:, 2]) < 1e-6 < 0.1 < np.ptp(views[:30, 2])


def test_the_camera_is_put_on_the_capillary():
    axis = np.array([50.0, 20.0, 20.0])
    # Further along the line of sight: the same picture.
    view = np.array([0.6, 0.8, 0.0])
    assert np.allclose(onto_axis((30, 20, 20) - 5 * view, view, axis), (30, 20, 20))
    assert np.allclose(onto_axis((30, 25, 28), (1, 0, 0), axis), (30, 20, 20))


@pytest.mark.parametrize("ending", ["mp4", "gif"])
def test_saves_a_video(card, viewer, messages, until, monkeypatch, tmp_path, ending):
    from napari_lsft._panels import recon_show
    shots, centers, cancel_at = [], [], [None]

    def screenshot(size=(300, 400), **_):
        shots.append(viewer.camera.angles)
        centers.append(viewer.camera.center)
        if len(shots) == cancel_at[0]:
            card.btn_video.click()
        frame = np.zeros((*size, 4), np.uint8)
        frame[:, : size[1] * len(shots) // 70] = (200, 80, 40, 255)
        return frame

    object.__setattr__(viewer, "screenshot", screenshot)
    path = tmp_path / f"turn.{ending}"
    monkeypatch.setattr(recon_show.QFileDialog, "getSaveFileName", lambda *_: (str(path), ""))
    card.btn_video.click()
    assert "No reconstruction" in messages[-1]
    add_volume(viewer)
    viewer.dims.ndisplay = 3
    viewer.camera.angles, viewer.camera.zoom = (10, 20, 30), 2.0
    viewer.camera.center = (30.0, 9.5, 9.5)
    card.spin_seconds.setValue(2)
    card.btn_video.click()
    until(lambda: messages[-1].startswith("Saved"))
    assert centers[-1] == (5.5, 9.5, 9.5)  # all of the volume fits: in the middle
    assert viewer.camera.center == (30.0, 9.5, 9.5)
    fps, size = (15, GIF_SIZE) if ending == "gif" else (30, SIZE)
    assert len(shots) == 2 * fps + 1  # and one to see how large the view is
    assert np.allclose(viewer.camera.angles, (10, 20, 30)) and viewer.camera.zoom == 2.0
    if ending == "gif":
        from PIL import Image
        with Image.open(path) as film:
            assert film.n_frames == 2 * fps and film.size == size[::-1]
    else:
        import av
        with av.open(str(path)) as film:
            stream = film.streams.video[0]
            assert stream.codec_context.name == "h264" and stream.pix_fmt == "yuv420p"
            frames = [f.to_ndarray(format="rgb24") for f in film.decode(stream)]
        assert len(frames) == 2 * fps and frames[0].shape[:2] == size
        assert np.allclose(frames[-1][500, 100], (200, 80, 40), atol=12)

    # Cancelled: the older video stays, nothing else, and the view is as before.
    before = path.read_bytes()
    card.btn_video.click()
    cancel_at[0] = len(shots) + 5
    until(lambda: "cancelled" in messages[-1])
    messages.append("")
    viewer.camera.zoom, viewer.camera.center = 50.0, (8.0, 9.5, 9.5)  # a detail
    card.btn_video.click()
    cancel_at[0] = len(shots) + 5
    until(lambda: "cancelled" in messages[-1])
    assert path.read_bytes() == before and list(tmp_path.iterdir()) == [path]
    assert centers[-1] == (8.0, 9.5, 9.5) and viewer.camera.zoom == 50.0
    assert card.btn_video.text() == "Save video..."


def test_a_name_without_ending_is_an_mp4(tmp_path):
    writer = VideoWriter(tmp_path / "turn")
    writer.add(np.zeros((*SIZE, 3), np.uint8))
    writer.close()
    assert (tmp_path / "turn.mp4").stat().st_size > 0
