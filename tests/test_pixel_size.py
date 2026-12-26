"""Finding evenly spaced lines in an image of a reference object."""

import numpy as np
import pytest

from napari_lsft._pixel_size import draw_lines, find_lines


def reference(shape, spacing, angle=0.0, width=0.15, kind="lines", dark=False, noise=0.1):
    """Lines, a grid or a stage micrometer with longer strokes at 5 and 10."""
    y, x = np.mgrid[:shape[0], :shape[1]].astype(float)
    a = np.radians(angle)
    u, v = x * np.cos(a) + y * np.sin(a) - 3, -x * np.sin(a) + y * np.cos(a)

    def strokes(q):
        return np.clip((width * spacing / 2 - np.abs((q / spacing + 0.5) % 1 - 0.5) * spacing)
                       + 0.5, 0, 1)
    img = strokes(u)
    if kind == "grid":
        img = np.maximum(img, strokes(v))
    elif kind == "micrometer":
        n, middle = np.round(u / spacing), (v.min() + v.max()) / 2
        length = np.where(n % 10 == 0, 0.22, np.where(n % 5 == 0, 0.16, 0.1)) * shape[0]
        img = img * (v > middle) * (v < middle + length) + (np.abs(v - middle) < 1.5)
    img = np.clip(img, 0, 1) * (1 + 0.5 * x / shape[1])  # uneven light
    return (1 - img if dark else img) + np.random.default_rng(0).normal(0, noise, shape)


@pytest.mark.parametrize("case", [
    dict(spacing=9.6), dict(spacing=9.6, angle=7.3, dark=True),
    dict(spacing=41.7, angle=90, width=0.08), dict(spacing=41.7, angle=33, kind="grid"),
    dict(spacing=9.63, angle=2, kind="micrometer", dark=True),
    dict(spacing=38.5, angle=-3, kind="micrometer", width=0.05),
    dict(spacing=5.2, angle=91, kind="micrometer", width=0.3)])
def test_spacing(case):
    lines = find_lines(reference((516, 772), **case))
    assert lines.spacing == pytest.approx(case["spacing"], rel=2e-3)


def stage_micrometer(shape, spacing, angle=0.0, blur=1.5, start=0.0):
    """Short dark strokes, 100 of them, longer at 5 and 10: a small part of the
    image, beginning at ``start`` of its width."""
    from scipy.ndimage import gaussian_filter
    y, x = np.mgrid[:shape[0], :shape[1]].astype(float)
    a = np.radians(angle)
    y, x = y - shape[0] / 2, x - start * shape[1]
    u, v = x * np.cos(a) + y * np.sin(a), -x * np.sin(a) + y * np.cos(a)
    n = np.round(u / spacing)
    length = np.where(n % 10 == 0, 10, np.where(n % 5 == 0, 7, 5)) * spacing
    img = (np.abs(u - n * spacing) < 0.1 * spacing) & (np.abs(v) < length / 2)
    img = 1 - 0.85 * (img & (n >= 0) & (n <= 100))
    img = gaussian_filter(img, blur) * (1 - 0.3 * (x / shape[1]) ** 2)
    return img + np.random.default_rng(0).normal(0, 0.03, shape)


@pytest.mark.parametrize("case", [
    dict(spacing=8.3, start=0.05), dict(spacing=8.3, start=0.5, angle=2),
    dict(spacing=20.8, start=0.5, angle=-4), dict(spacing=20.8, blur=4.2),
    dict(spacing=41.7, start=0.5), dict(spacing=20.8, angle=20, start=0.1)])
def test_lines_in_a_part_of_the_image(case):
    img = stage_micrometer((1032, 1544), **case)
    lines = find_lines(img)
    assert lines.spacing == pytest.approx(case["spacing"], rel=2e-3)
    if case.get("blur", 1.5) < 2:  # and in the right place, on the strokes
        a, d = np.radians(case.get("angle", 0)), np.array(lines.direction)
        stroke = np.array([516, case["start"] * 1544]) + 10 * case["spacing"] * np.array(
            [np.sin(a), np.cos(a)])
        off = (stroke @ d - lines.offset) / lines.spacing
        assert abs(off - round(off)) < 0.1


def test_the_drawn_lines_lie_on_the_lines():
    img = reference((300, 400), 30, angle=12, dark=True, noise=0.02)
    drawn = draw_lines(find_lines(img), img.shape)
    assert 13 <= len(drawn) <= 17
    for ends in drawn:
        assert (ends >= -1e-6).all() and (ends <= [299, 399]).all()
        r, c = np.round(np.linspace(*ends, 50)).astype(int).T
        assert img[r, c].mean() < 0.4 < np.median(img)


def test_no_lines_no_answer():
    rng = np.random.default_rng(1)
    assert find_lines(rng.normal(size=(300, 400))) is None
    assert find_lines(np.zeros((300, 400))) is None
    assert find_lines(reference((300, 400), 150)) is None  # too few
    y, x = np.mgrid[:300, :400]
    blobs = sum(np.exp(-((y - rng.uniform(0, 300)) ** 2 + (x - rng.uniform(0, 400)) ** 2) / 200)
                for _ in range(25))
    assert find_lines(blobs) is None
    # Edges in all directions: each looks a little like a line pattern.
    for seed in range(6):
        rng = np.random.default_rng(seed)
        edges = rng.normal(0, 0.03, (300, 400))
        for _ in range(40):
            a = rng.uniform(0, np.pi)
            edges += np.abs((y - rng.uniform(0, 300)) * np.cos(a)
                            + (x - rng.uniform(0, 400)) * np.sin(a)) < rng.uniform(1, 6)
        assert find_lines(edges) is None
