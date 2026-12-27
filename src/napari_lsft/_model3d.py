"""The volume's surface as a 3D model (GLB), which PowerPoint can turn freely."""

import io
import json
import os
import struct

import numpy as np
from scipy import ndimage

TRIANGLES = 250_000      # more makes slides slow
VOXELS = 40_000_000      # larger volumes are reduced first
SPECK = 8                # voxels; anything smaller is noise
DEPTH = 6                # voxels below the surface that give it its colour


def surface_level(volume, limits) -> float:
    """Brightness that separates sample from background (Otsu), within the
    contrast the volume is shown with: a few very bright spots do not count."""
    from skimage.filters import threshold_otsu
    black, white = map(float, limits)
    step = max(1, round((np.size(volume) / 4e6) ** (1 / 3)))
    sample = np.asarray(volume[::step, ::step, ::step], np.float32)
    sample = sample[sample > black]
    if sample.size < 2 or sample.min() >= min(sample.max(), white):
        return (black + white) / 2
    return float(threshold_otsu(np.minimum(sample, white)))


def _reduced(volume, n):
    """Means of n x n x n voxels."""
    if n == 1:
        return np.asarray(volume, np.float32)
    a, b, c = (size // n for size in volume.shape)
    out = np.empty((a, b, c), np.float32)
    for i in range(a):
        part = np.asarray(volume[i * n:(i + 1) * n, :b * n, :c * n], np.float32)
        out[i] = part.reshape(n, b, n, c, n).mean(axis=(0, 2, 4))
    return out


def surface(volume, level, triangles=TRIANGLES):
    """Corners (voxels), triangles, normals and brightness of the surface where
    the volume passes ``level``. The brightness is the highest one just below
    the surface; on it, it would be the same everywhere."""
    from skimage.measure import marching_cubes
    n = max(1, int(np.ceil((np.size(volume) / VOXELS) ** (1 / 3))))
    while True:
        small = _reduced(volume, n)
        small = ndimage.gaussian_filter(small, 0.7)
        # Closed at the rim as well.
        small = np.pad(small, 1, constant_values=min(float(small.min()), level - 1e-6))
        parts, count = ndimage.label(small > level)
        if count:
            sizes = np.bincount(parts.ravel())
            sizes[0] = SPECK
            small[(sizes < SPECK)[parts]] = small.min()
        del parts
        if not small.max() > level:
            raise ValueError("nothing is brighter than this level. Choose a lower one.")
        corners, faces, normals, _ = marching_cubes(small, level, allow_degenerate=False)
        if len(faces) <= triangles or min(small.shape) < 12:
            break
        n = max(n + 1, int(n * (len(faces) / triangles) ** 0.5))
    bright = np.zeros(len(corners), np.float32)
    for depth in range(1, DEPTH + 1):  # the normals point outwards
        at = (corners - depth * normals).T
        np.maximum(bright, ndimage.map_coordinates(small, at, order=1, mode="nearest"),
                   out=bright)
    return (corners - 1) * n + (n - 1) / 2, faces, normals, bright


def write_glb(path, corners, faces, normals, shade, colors):
    """``shade`` 0..1 picks one of ``colors`` (n x 3, 0..1). As a picture, not
    as colours of the corners, which not every program shows. The model is
    1 m large: PowerPoint fits it to the slide anyway."""
    from PIL import Image
    corners = np.asarray(corners, np.float64)
    low, high = corners.min(0), corners.max(0)
    corners = ((corners - (low + high) / 2) / (high - low).max()).astype("<f4")
    length = np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-9)
    normals = (normals / length).astype("<f4")
    faces = np.asarray(faces, "<u4")
    a, b, c = (corners[faces[:, i]] for i in range(3))
    if np.sum(np.cross(b - a, c - a) * normals[faces[:, 0]]) < 0:
        faces = faces[:, ::-1]  # seen from outside, corners go counterclockwise
    n = len(colors)
    u = (np.clip(shade, 0, 1) * (n - 1) + 0.5) / n
    where = np.stack([u, np.full_like(u, 0.5)], axis=1).astype("<f4")
    strip = np.round(np.clip(colors, 0, 1) * 255).astype(np.uint8)
    png = io.BytesIO()
    Image.fromarray(np.repeat(strip[None], 4, axis=0)).save(png, "PNG")

    blocks = [corners.tobytes(), normals.tobytes(), where.tobytes(), faces.tobytes(),
              png.getvalue()]
    views, body = [], b""
    for data, target in zip(blocks, (34962, 34962, 34962, 34963, None)):
        view = {"buffer": 0, "byteOffset": len(body), "byteLength": len(data)}
        views.append(view | ({"target": target} if target else {}))
        body += data + bytes(-len(data) % 4)
    head = {
        "asset": {"version": "2.0", "generator": "napari-lsft"},
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{
            "attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
            "indices": 3, "material": 0}]}],
        "materials": [{"doubleSided": True, "pbrMetallicRoughness": {
            "baseColorTexture": {"index": 0}, "metallicFactor": 0.0,
            "roughnessFactor": 0.6}}],
        "textures": [{"source": 0, "sampler": 0}],
        "samplers": [{"magFilter": 9729, "minFilter": 9729, "wrapS": 33071, "wrapT": 33071}],
        "images": [{"bufferView": 4, "mimeType": "image/png"}],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": len(corners), "type": "VEC3",
             "min": corners.min(0).tolist(), "max": corners.max(0).tolist()},
            {"bufferView": 1, "componentType": 5126, "count": len(corners), "type": "VEC3"},
            {"bufferView": 2, "componentType": 5126, "count": len(corners), "type": "VEC2"},
            {"bufferView": 3, "componentType": 5125, "count": faces.size, "type": "SCALAR"}],
        "bufferViews": views, "buffers": [{"byteLength": len(body)}]}
    head = json.dumps(head).encode()
    head += b" " * (-len(head) % 4)
    part = f"{path}.part"
    try:
        with open(part, "wb") as file:
            file.write(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(head) + 8 + len(body)))
            file.write(struct.pack("<I4s", len(head), b"JSON") + head)
            file.write(struct.pack("<I4s", len(body), b"BIN\0") + body)
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            os.remove(part)


def as_seen(points, view, up):
    """Points of the volume in the model's axes (right, up, to the viewer), so
    that it starts the way the camera sees it now."""
    view, up = np.asarray(view, float), np.asarray(up, float)
    right = np.cross(view, up)
    return np.asarray(points) @ np.stack([right, up, -view], axis=1)


def save_model(path, volume, level, limits, colors, view, up, scale=(1, 1, 1)) -> int:
    """The volume's surface as a GLB file; returns its number of triangles."""
    corners, faces, normals, bright = surface(volume, level)
    scale = np.asarray(scale, float)
    black, white = limits
    write_glb(path, as_seen(corners * scale, view, up), faces,
              as_seen(normals / scale, view, up),
              (bright - black) / max(white - black, 1e-9), colors)
    return len(faces)
