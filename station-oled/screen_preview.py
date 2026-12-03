"""Exchange the current upright OLED frame between the renderer and the station UI."""
import os
from pathlib import Path
import tempfile
import time


def frame_path():
    default = Path("/dev/shm") / f"bird-atlas-{os.getuid()}" / "screen"
    return Path(os.environ.get("BIRD_ATLAS_SCREEN_FILE", default))


class FramePublisher:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.previous = None

    def present(self, frame):
        # An empty, fresh file is a sleeping panel. No file means no renderer.
        pixels = frame.tobytes() if frame is not None else b""
        if pixels == self.previous:
            try:
                os.utime(self.path, None)
                return
            except FileNotFoundError:
                pass
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as tmp:
            try:
                if frame is not None:
                    frame.save(tmp, format="PNG")
                tmp.flush()
                os.replace(tmp.name, self.path)
                self.previous = pixels
            finally:
                Path(tmp.name).unlink(missing_ok=True)


def current_frame(path):
    # Use the same inode for the age check and read during a concurrent update.
    with path.open("rb") as stream:
        if time.time() - os.fstat(stream.fileno()).st_mtime > 10:
            raise FileNotFoundError("Renderer stopped updating")
        return stream.read()
