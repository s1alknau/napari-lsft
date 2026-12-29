"""A turning 3D view as a video file, for slides."""

import os

import numpy as np

MP4_FPS = 30
GIF_FPS = 15  # GIFs get large
SIZE = (1080, 1920)      # height, width: fills a slide
GIF_SIZE = (540, 960)


def turned(view, up, degrees, axis=0):
    """View and up direction of the camera after going around an axis of the
    volume; 0 is the capillary."""
    from scipy.spatial.transform import Rotation
    turn = Rotation.from_euler("xyz"[axis], degrees, degrees=True)
    return tuple(turn.apply(view)), tuple(turn.apply(up))


def onto_axis(center, view, point, axis=0):
    """The camera's centre moved onto the axis through ``point``, or it would
    swing about instead of turning. Along the line of sight first, which does
    not change the picture."""
    center, view, point = (np.array(v, float) for v in (center, view, point))
    rest = [i for i in range(3) if i != axis]
    across = view[rest] @ view[rest]
    along = (point - center)[rest] @ view[rest] / across if across > 1e-6 else 0.0
    point[axis] = center[axis] + along * view[axis]
    return tuple(map(float, point))


class VideoWriter:
    """Takes RGB frames of one size; the ending decides: ``.gif`` or MP4
    (H.264, which PowerPoint plays). A file of that name is only replaced by a
    finished video."""

    def __init__(self, path: str):
        self.path = str(path)
        self.gif = self.path.lower().endswith(".gif")
        if not self.gif and not self.path.lower().endswith(".mp4"):
            self.path += ".mp4"
        if os.path.exists(self.path):
            open(self.path, "ab").close()  # say now if PowerPoint has it open
        self.fps = GIF_FPS if self.gif else MP4_FPS
        self.size = GIF_SIZE if self.gif else SIZE
        self._frames = []
        self._file = self._stream = None
        if not self.gif:
            import av
            self._av = av
            self._part = self.path[:-4] + ".part.mp4"
            self._file = av.open(self._part, "w", options={"movflags": "faststart"})
            self._stream = self._file.add_stream("libx264", rate=self.fps)
            self._stream.height, self._stream.width = self.size
            self._stream.pix_fmt = "yuv420p"  # the only one PowerPoint takes
            # Few pictures in memory at a time: napari may hold large volumes.
            self._stream.options = {"crf": "18", "x264-params": "rc-lookahead=10"}
            self._stream.thread_count = 4

    def add(self, frame):
        from PIL import Image
        height, width = self.size
        image = Image.fromarray(np.ascontiguousarray(frame[..., :3]))
        if image.size != (width, height):  # screens with a zoom factor
            image = image.resize((width, height), Image.LANCZOS)
        if self.gif:
            # All frames share the colours of the first, or they flicker.
            self._frames.append(
                image.quantize(palette=self._frames[0], dither=Image.Dither.NONE)
                if self._frames else image.quantize(255))
        else:
            frame = self._av.VideoFrame.from_ndarray(np.asarray(image), format="rgb24")
            self._file.mux(self._stream.encode(frame))

    def discard(self):
        """Cancelled or failed: leave no half video behind."""
        self._frames = []
        if self._file is not None:
            self._file.close()
            self._file = None
            if os.path.exists(self._part):
                os.remove(self._part)

    def close(self):
        if self.gif:
            if self._frames:
                self._frames[0].save(self.path, save_all=True, loop=0, optimize=False,
                                     append_images=self._frames[1:],
                                     duration=round(1000 / self.fps))
            self._frames = []
        elif self._file is not None:
            self._file.mux(self._stream.encode())
            self._file.close()
            self._file = None
            os.replace(self._part, self.path)
