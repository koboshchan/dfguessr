"""Recapture the existing DFCS locations as native-resolution perspective faces."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import ctypes
from ctypes import wintypes
import json
import math
import re
import shutil
import threading
import time

import cv2
import numpy as np
from PIL import Image
from windows_capture import WindowsCapture

from capture import Console, FACES, MAPS, ROOT, UnstableCapture, stitch, store_manifest

FACE_NAMES = ("east", "north", "west", "south", "up", "down")
FACE_ANGLES = (*FACES[:4], (-90, 0), (90, 0))
FACE_SIZE = 3328
EXTENT = 1.06
FOV = 49
SWEEP = tuple((pitch, (index + offset) * 360 / count)
              for pitch, count, offset in ((-75, 3, 0), (-45, 6, 0), (-15, 7, 0),
                                           (15, 7, .5), (45, 6, .5), (75, 3, .5))
              for index in range(count))
EYE_POSE = re.compile(rb"setpos ([\d .-]+);setang ([\d .-]+)")
OUTPUT = ROOT / ".local/hq"


class GameFrames:
    """Read the game window surface on demand, independently of desktop size."""

    def __init__(self):
        user = ctypes.windll.user32
        user.SetProcessDPIAware()
        hwnd = user.FindWindowW(None, "Counter-Strike 2")
        client = wintypes.RECT()
        if not hwnd or not user.GetClientRect(hwnd, ctypes.byref(client)):
            raise RuntimeError("The private CS2 client window is unavailable.")
        self.shape = (client.bottom, client.right)
        self.ready = threading.Event()
        self.requested = threading.Event()
        self.frame = None
        self.closed = False
        self.capture = WindowsCapture(
            window_hwnd=hwnd, cursor_capture=False,
        )

        @self.capture.event
        def on_frame_arrived(frame, control):
            if self.requested.is_set():
                self.frame = cv2.cvtColor(frame.frame_buffer, cv2.COLOR_BGRA2RGB)
                self.requested.clear()
                self.ready.set()

        @self.capture.event
        def on_closed():
            self.closed = True
            self.ready.set()

    def __enter__(self):
        self.control = self.capture.start_free_threaded()
        return self

    def __exit__(self, *error):
        if not self.closed:
            self.control.stop()
        self.control.wait()

    def read(self):
        self.ready.clear()
        self.requested.set()
        if not self.ready.wait(8) or self.closed:
            raise RuntimeError("The private CS2 window stopped delivering frames.")
        frame = self.frame
        self.frame = None
        if frame.shape[:2] != self.shape:
            raise RuntimeError(f"Window surface {frame.shape[:2]} does not match the client {self.shape}.")
        return frame


def basis(pitch, yaw):
    pitch, yaw = np.radians((pitch, yaw))
    forward = np.array((np.cos(pitch) * np.cos(yaw), np.cos(pitch) * np.sin(yaw), -np.sin(pitch)))
    right = np.array((np.sin(yaw), -np.cos(yaw), 0))
    return forward, right, np.cross(right, forward)


def clipped(polygon, line):
    result = []
    for start, end in zip(polygon, polygon[1:] + polygon[:1]):
        a = line @ start
        b = line @ end
        if a >= 0:
            result.append(start)
        if (a >= 0) != (b >= 0):
            result.append(start + (end - start) * (a / (a - b)))
    return result


@lru_cache(maxsize=1)
def face_plan(shape):
    h, w = shape
    focal = h * (2 / 3) / math.tan(math.radians(FOV / 2))
    scale = 2 * EXTENT / FACE_SIZE
    if focal < 1 / scale:
        raise RuntimeError(f"Native render density {focal:.0f}px/rad is below the requested {1/scale:.0f}px/rad.")
    center = np.array(((w - 1) / 2, (h - 1) / 2))
    reach = (center - 1) / focal
    plans = []
    for angles in FACE_ANGLES:
        front, right, up = basis(*angles)
        plane = np.column_stack((right, -up, front))
        tiles = []
        for index, source_angles in enumerate(SWEEP):
            facing, rx, uy = basis(*source_angles)
            polygon = [np.array((x, y, 1.)) for x, y in
                       ((-EXTENT, -EXTENT), (EXTENT, -EXTENT), (EXTENT, EXTENT), (-EXTENT, EXTENT))]
            for axis, edge in ((rx, reach[0]), (uy, reach[1])):
                polygon = clipped(polygon, (edge * facing - axis) @ plane)
                polygon = clipped(polygon, (edge * facing + axis) @ plane)
            if not polygon:
                continue
            footprint = (np.array(polygon)[:, :2] + EXTENT) / scale
            x0, y0 = np.maximum(0, np.floor(footprint.min(axis=0)).astype(int))
            x1, y1 = np.minimum(FACE_SIZE, np.ceil(footprint.max(axis=0)).astype(int))
            if x0 >= x1 or y0 >= y1:
                continue
            origin = front + (scale * (x0 + .5) - EXTENT) * right - (scale * (y0 + .5) - EXTENT) * up
            rays = np.column_stack((scale * right, -scale * up, origin))
            projection = np.stack((focal * rx + center[0] * facing,
                                   -focal * uy + center[1] * facing, facing)) @ rays
            tiles.append((index, (slice(y0, y1), slice(x0, x1)), (x1 - x0, y1 - y0), projection))
        plans.append(tiles)
    return plans


@lru_cache(maxsize=1)
def source_weights(shape):
    h, w = shape
    x = np.minimum(np.arange(w), np.arange(w)[::-1])[None, :]
    y = np.minimum(np.arange(h), np.arange(h)[::-1])[:, None]
    return np.uint8(np.rint(255 * np.clip(np.minimum(x, y) / 72, 0, 1)))


def composite(frames, tiles):
    output = np.zeros((FACE_SIZE, FACE_SIZE, 3), dtype=np.float32)
    weight = np.zeros((FACE_SIZE, FACE_SIZE), dtype=np.float32)
    mask = source_weights(frames[0][0].shape[:2])
    flags = cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP
    for index, area, size, transform in tiles:
        alpha = cv2.warpPerspective(mask, transform, size, flags=flags)
        pixels = cv2.warpPerspective(frames[index][0], transform, size, flags=flags)
        output[area] += pixels * alpha[..., None].astype(np.float32)
        weight[area] += alpha
    if np.any(weight == 0):
        raise RuntimeError("The capture sweep leaves gaps in the high-resolution face.")
    output /= weight[..., None]
    np.rint(output, out=output)
    return Image.fromarray(output.astype(np.uint8))


def ready(folder, spot):
    marker = folder / "ready.json"
    if not marker.is_file():
        return False
    record = json.loads(marker.read_text(encoding="utf-8"))
    return (record["xyz"] == spot["xyz"] and record["floor"] == spot["floor"]
            and record["size"] == FACE_SIZE
            and all((folder / f"{name}.webp").is_file() for name in FACE_NAMES)
            and (folder / "preview.jpg").is_file())


def write_capture(directory, spot, frames):
    directory.mkdir(parents=True, exist_ok=True)
    for face, tiles in zip(FACE_NAMES, face_plan(frames[0][0].shape[:2]), strict=True):
        composite(frames, tiles).save(directory / f"{face}.webp", quality=85, method=2)
    stitch(frames, 1536, fov=FOV).save(directory / "preview.jpg", quality=83, optimize=True)
    receipt = {
        "xyz": spot["xyz"], "floor": spot["floor"], "size": FACE_SIZE,
        "native": list(frames[0][0].shape[:2][::-1]),
    }
    temp = directory / "ready.tmp"
    temp.write_text(json.dumps(receipt) + "\n", encoding="utf-8", newline="\n")
    temp.replace(directory / "ready.json")
    print(f"Completed {directory.parent.name}/{spot['id']} from {receipt['native']}", flush=True)


def capture_exact(console, reader, spot):
    eye = spot["xyz"]
    if b"noclip ON" not in console.run("noclip", linger=.15):
        if b"noclip ON" not in console.run("noclip", linger=.15):
            raise RuntimeError("Could not enable the private camera.")
    height = 64
    frames = []
    try:
        for pitch, yaw in SWEEP:
            expected = tuple(eye - height * basis(pitch, yaw)[2])
            command = f"setang_exact {pitch:.7f} {yaw:.7f} 0; setpos_exact " + " ".join(f"{x:.6f}" for x in expected)
            console.run(command)
            for attempt in range(3):
                time.sleep(.105)
                match = EYE_POSE.search(console.run("getpos"))
                if match:
                    pos, (p, y, _) = [tuple(map(float, part.split())) for part in match.groups()]
                    if math.dist(pos, eye) < .5 and abs(p - pitch) < .02 and abs(math.remainder(y - yaw, 360)) < .02:
                        break
                    if abs(p - pitch) < .02 and abs(math.remainder(y - yaw, 360)) < .02:
                        foot, _ = console.pose()
                        corrected = [x + target - seen for x, target, seen in zip(foot, eye, pos)]
                        console.run("setpos_exact " + " ".join(f"{x:.6f}" for x in corrected))
            else:
                raise UnstableCapture(f"Camera did not settle at {eye}, angle {(pitch, yaw)}.")
            frame = reader()
            if frames and np.mean(cv2.absdiff(frames[-1][0][::16, ::16], frame[::16, ::16])) < .45:
                time.sleep(.15)
                frame = reader()
                if np.mean(cv2.absdiff(frames[-1][0][::16, ::16], frame[::16, ::16])) < .45:
                    raise UnstableCapture(f"The renderer repeated a view at {(pitch, yaw)}.")
            frames.append((frame, (pitch, yaw, 0.0)))
    finally:
        console.run("noclip", linger=.15)
    return frames


def install_all(manifest_path, manifest):
    pending = []
    for map_id, entry in manifest.items():
        for spot in entry["spots"]:
            source = OUTPUT / map_id / spot["id"]
            if not ready(source, spot):
                raise RuntimeError(f"Missing a verified recapture for {map_id}/{spot['id']}.")
            for name in FACE_NAMES:
                with Image.open(source / f"{name}.webp") as image:
                    if image.size != (FACE_SIZE, FACE_SIZE):
                        raise RuntimeError(f"Invalid native face for {map_id}/{spot['id']}/{name}.")
                    image.verify()
            with Image.open(source / "preview.jpg") as image:
                if image.size != (1536, 768):
                    raise RuntimeError(f"Invalid preview for {map_id}/{spot['id']}.")
                image.verify()
            pending.append((map_id, source, spot))

    for map_id, source, spot in pending:
        dest = manifest_path.parent / map_id / spot["id"]
        dest.mkdir(exist_ok=True)
        for name in ["preview.jpg", *(f"{face}.webp" for face in FACE_NAMES)]:
            temp = dest / (name + ".tmp")
            shutil.copyfile(source / name, temp)
            temp.replace(dest / name)
        spot["detailSize"] = FACE_SIZE
    store_manifest(manifest_path, manifest)
    print(f"Installed {len(pending)} recaptures with their original coordinates.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("map", nargs="?", choices=MAPS)
    parser.add_argument("--install", action="store_true", help="Validate and install both complete maps")
    parser.add_argument("--only", metavar="ID")
    args = parser.parse_args()
    manifest_path = ROOT / "data/manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if args.install and not (args.map or args.only):
        install_all(manifest_path, manifest)
        return
    if not args.map or args.install:
        parser.error("Choose a map to capture or use --install after both maps are complete.")
    spots = manifest[args.map]["spots"]
    if args.only:
        spots = [spot for spot in spots if spot["id"] == args.only]
        if not spots:
            parser.error("Capture ID is absent from the map manifest.")

    cv2.setNumThreads(4)
    console = Console(28946, (ROOT / ".capture-pass").read_text(encoding="utf-8").strip())
    with console.socket, GameFrames() as reader, ThreadPoolExecutor(max_workers=1) as encoder:
        console.ensure_map(MAPS[args.map], local_port=28947)
        print(f"Window surface {reader.shape[::-1]}", flush=True)
        console.run(f"sv_cheats 1; cl_drawhud 0; r_drawviewmodel 0; r_drawpanorama 0; fov_cs_debug {FOV}; hideconsole")
        time.sleep(.5)
        pending = None
        failures = []
        for spot in spots:
            directory = OUTPUT / args.map / spot["id"]
            if ready(directory, spot):
                continue
            for _ in range(3):
                try:
                    frames = capture_exact(console, reader.read, spot)
                    break
                except UnstableCapture as error:
                    print(f"Retry {spot['id']}: {error}", flush=True)
            else:
                failures.append(spot["id"])
                continue
            if pending is not None:
                pending.result()
            pending = encoder.submit(write_capture, directory, spot, frames)
        if pending is not None:
            pending.result()
        if failures:
            raise RuntimeError("Recaptures still needed: " + ", ".join(failures))


if __name__ == "__main__":
    main()
