"""The volume's surface as a 3D model for PowerPoint."""

import json
import struct

import numpy as np
import pytest

from napari_lsft._model3d import as_seen, save_model, surface, surface_level


def ball(radius=12.0, n=40, at=(20, 16, 22)):
    """A bright ball with a brighter core, on a weak background."""
    grid = np.indices((n,) * 3)
    r = np.sqrt(sum((g - c) ** 2 for g, c in zip(grid, at)))
    return (0.05 + 0.55 / (1 + np.exp(2 * (r - radius))) + 0.4 * (r < 8)).astype(np.float32)


def read_glb(path):
    data = path.read_bytes()
    magic, version, size, length, kind = struct.unpack("<4sIII4s", data[:20])
    assert (magic, version, size, kind) == (b"glTF", 2, len(data), b"JSON")
    head, body = json.loads(data[20:20 + length]), data[28 + length:]

    def array(i):
        about = head["accessors"][i]
        view = head["bufferViews"][about["bufferView"]]
        values = np.frombuffer(body[view["byteOffset"]:][:view["byteLength"]],
                               {5126: "<f4", 5125: "<u4"}[about["componentType"]])
        return values.reshape(-1, {"VEC3": 3, "VEC2": 2, "SCALAR": 3}[about["type"]])
    return head, [array(i) for i in range(4)]


def test_the_surface_of_a_ball():
    corners, faces, normals, bright = surface(ball(), 0.3)
    out = corners - (20, 16, 22)
    r = np.linalg.norm(out, axis=1)
    assert abs(r.mean() - 12) < 0.3 and r.std() < 0.2
    assert np.all(np.sum(out * normals, axis=1) > 0)  # outwards
    assert bright.min() > 0.55  # from below the surface, not the level itself
    # Too many triangles: coarser, at the same place and size.
    coarse, few, _, _ = surface(ball(), 0.3, triangles=len(faces) // 3)
    assert len(few) <= len(faces) // 3
    assert np.allclose(coarse.mean(0), (20, 16, 22), atol=0.3)
    assert abs(np.linalg.norm(coarse - (20, 16, 22), axis=1).mean() - 12) < 0.5


def test_noise_specks_are_left_out_and_the_rim_is_closed():
    volume = np.zeros((30, 30, 30), np.float32)
    volume[:, 10:20, 10:20] = 1.0  # runs out of the volume at both ends
    volume[5, 3, 3] = 9.0
    corners, faces, _, _ = surface(volume, 0.5)
    assert corners[:, 1:].min() > 8
    edges = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), 1)
    assert np.all(np.unique(edges, axis=0, return_counts=True)[1] == 2)
    with pytest.raises(ValueError, match="lower"):
        surface(volume, 20.0)


def test_level_lies_between_background_and_sample():
    volume = ball() + np.random.default_rng(0).normal(0, 0.01, (40,) * 3).astype(np.float32)
    assert 0.1 < surface_level(volume, (0.04, 1.0)) < 0.8
    assert surface_level(np.zeros((5, 5, 5)), (0.0, 1.0)) == 0.5


def test_the_file(tmp_path):
    path = tmp_path / "ball.glb"
    colors = np.linspace((0, 0, 0), (1, 0.5, 0), 256)
    n = save_model(path, ball(), 0.3, (0.0, 1.0), colors, (1, 0, 0), (0, -1, 0), (1, 1, 2))
    head, (corners, normals, where, faces) = read_glb(path)
    assert len(faces) == n and faces.max() == len(corners) - 1
    assert np.allclose(np.ptp(corners, axis=0), (1, 0.5, 0.5), atol=0.02)  # scale kept
    assert np.allclose(np.linalg.norm(normals, axis=1), 1, atol=1e-5)
    assert 0 <= where.min() and where.max() <= 1
    a, b, c = (corners[faces[:, i]] for i in range(3))
    assert np.sum(np.cross(b - a, c - a) * (a + b + c)) > 0  # front side outside
    assert list(tmp_path.iterdir()) == [path]


def test_starts_as_napari_shows_it(viewer):
    viewer.add_image(ball())
    viewer.dims.ndisplay = 3
    camera = viewer.camera  # checked against a picture of napari as well
    camera.angles = (0, 0, 0)  # like a slice: last axis right, middle one down
    seen = as_seen(np.eye(3), camera.view_direction, camera.up_direction)
    assert np.allclose(seen, [(0, 0, 1), (0, -1, 0), (1, 0, 0)], atol=1e-6)


def test_the_card(viewer, messages, until, monkeypatch, tmp_path):
    from napari_lsft._panels import recon_model
    card = recon_model.ModelCard(viewer)
    monkeypatch.setattr(recon_model.QFileDialog, "getSaveFileName",
                        lambda *_: (str(tmp_path / "ball"), ""))
    card.btn_save.click()
    assert "No reconstruction" in messages[-1]
    card.chk_show.setChecked(True)
    assert not card.chk_show.isChecked()

    layer = viewer.add_image(ball(), name="LSFT Reconstruction", rendering="mip")
    until(lambda: card.spin_level.value() > 0.05)
    found = card.spin_level.value()
    card.chk_show.setChecked(True)
    assert layer.rendering == "iso" and abs(layer.iso_threshold - found) < 1e-3
    card.spin_level.setValue(0.4)
    assert abs(layer.iso_threshold - 0.4) < 1e-6
    card.btn_save.click()
    assert messages[-1].startswith("Saved") and (tmp_path / "ball.glb").exists()

    other = viewer.add_image(ball(8), name="LSFT Reconstruction 2")
    until(lambda: card._layer is other)
    assert layer.rendering == "mip" and not card.chk_show.isChecked()
    viewer.layers.selection.active = layer
    until(lambda: card.spin_level.value() == 0.4)  # typed values are kept
    card.spin_level.setValue(50.0)
    card.btn_save.click()
    assert "lower" in messages[-1]
