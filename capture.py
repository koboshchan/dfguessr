"""Capture an equirectangular panorama from each randomly selected, grounded CS2 spot."""

import argparse
import ctypes
from functools import lru_cache
from ctypes import wintypes
import json
import math
from pathlib import Path
import random
import re
import socket
import time
import uuid

import cv2
import numpy as np
from PIL import Image, ImageGrab


ROOT = Path(__file__).resolve().parent
MAPS = {"dam": "kobosh_dfcs_zerodam", "spaceport": "kobosh_dfcs_spaceport_dev_0293d40"}
POSE = re.compile(rb"setpos_exact ([\d .-]+);setang_exact ([\d .-]+)")
FACES = [(0, 0), (0, 90), (0, 180), (0, -90), (-89, 0), (89, 0)]
FOV = 112  # fov_cs_debug specifies horizontal FOV at a 4:3 aspect ratio.


class Console:
    def __init__(self, port, password):
        self.socket = socket.create_connection(("127.0.0.1", port), timeout=30)
        self.socket.sendall(f"PASS {password}\n".encode("ascii"))

    def run(self, command, linger=0):
        marker = uuid.uuid4().hex.encode("ascii")
        self.socket.sendall(command.encode("ascii") + b"\necho " + marker + b"\n")
        chunks = bytearray()
        while marker not in chunks:
            chunk = self.socket.recv(65536)
            if not chunk:
                raise RuntimeError("CS2 closed the console connection.")
            chunks.extend(chunk)
        if linger:
            self.socket.settimeout(linger)
            try:
                while chunk := self.socket.recv(65536):
                    chunks.extend(chunk)
            except TimeoutError:
                pass
            finally:
                self.socket.settimeout(30)
        return bytes(chunks).replace(marker, b"")

    def pose(self):
        match = POSE.search(self.run("getpos_exact"))
        if match is None:
            raise RuntimeError("CS2 did not return a player pose.")
        return tuple(tuple(map(float, part.split())) for part in match.groups())

    def eye(self):
        match = re.search(rb"setpos ([\d .-]+);setang ", self.run("getpos"))
        if match is None:
            raise RuntimeError("CS2 did not return a camera location.")
        return list(map(float, match[1].split()))

    def ensure_map(self, map_name, local_port=None):
        status = self.run("status", linger=.8).decode(errors="replace")
        port = str(local_port) if local_port is not None else r"\d+"
        local = re.search(rf"(?im)^Server:\s+Running \[127\.0\.0\.1:{port}\]", status)
        client = re.search(r"(?im)^Client:\s+Connected \[loopback:\d+\]", status)
        loaded = re.search(r"(?im)loaded spawngroup.*\[\d+: " + re.escape(map_name) + r" \| main lump", status)
        if not (local and client and loaded):
            raise RuntimeError(f"Load {map_name} in the local CS2 client first.\n{status}")



def window_image():
    user = ctypes.windll.user32
    window = user.FindWindowW("SDL_app", "Counter-Strike 2") or user.FindWindowW(None, "Counter-Strike 2")
    if not window:
        raise RuntimeError("The CS2 capture window is unavailable.")
    rect = wintypes.RECT()
    point = wintypes.POINT()
    if not user.GetClientRect(window, ctypes.byref(rect)) or not user.ClientToScreen(window, ctypes.byref(point)):
        raise RuntimeError("Could not read the CS2 window geometry.")
    if min(rect.right, rect.bottom) < 512:
        raise RuntimeError("CS2 capture window must be at least 512 by 512.")
    bbox = (point.x, point.y, point.x + rect.right, point.y + rect.bottom)
    user.WindowFromPoint.argtypes = [wintypes.POINT]
    user.WindowFromPoint.restype = wintypes.HWND
    samples = [wintypes.POINT(point.x + int(rect.right * u), point.y + int(rect.bottom * v))
               for u, v in ((.04, .04), (.96, .04), (.5, .5), (.04, .96), (.96, .96))]
    def visible():
        return all(hit == window or user.IsChild(window, hit)
                   for hit in map(user.WindowFromPoint, samples))
    if not visible():
        user.ShowWindow(window, 5)
        user.SetForegroundWindow(window)
        time.sleep(.25)
        if not visible():
            raise RuntimeError("Keep the entire local CS2 capture window visible.")
    return np.asarray(ImageGrab.grab(bbox, all_screens=True).convert("RGB"))


class UnstableCapture(RuntimeError):
    """A candidate failed a camera or image stability check."""


def capture_faces(console, eye):
    frames = []
    if b"noclip ON" not in console.run("noclip", linger=.3):
        raise RuntimeError("Cannot position the capture camera.")
    try:
        for pitch, yaw in FACES:
            console.run(f"setang_exact {pitch} {yaw} 0")
            time.sleep(.2)
            position, angles = console.pose()
            if abs(angles[0] - pitch) > 2 or abs(math.remainder(angles[1] - yaw, 360)) > 2:
                raise UnstableCapture(f"Requested angle {(pitch, yaw)}, got {angles}")
            current = console.eye()
            target = [xyz + desired - observed for xyz, desired, observed in zip(position, eye, current)]
            console.run("setpos_exact " + " ".join(f"{value:.6f}" for value in target))
            time.sleep(.4)
            if math.dist(console.eye(), eye) > 1:
                raise UnstableCapture(f"Camera moved while capturing {eye}.")
            frame = window_image()
            if frames and np.mean(cv2.absdiff(frames[-1][0][::8, ::8], frame[::8, ::8])) < .8:
                raise UnstableCapture("Two camera angles produced the same image. Check the CS2 window.")
            frames.append((frame, angles))
    finally:
        console.run("noclip", linger=.3)
    return frames


@lru_cache(maxsize=1)
def panorama_rays(width):
    height = width // 2
    yaw = ((np.arange(width, dtype=np.float32) + .5) / width - .5) * (-2 * np.pi)
    elevation = (.5 - (np.arange(height, dtype=np.float32) + .5) / height) * np.pi
    cosine = np.cos(elevation)[:, None]
    return np.stack((
        cosine * np.cos(yaw),
        cosine * np.sin(yaw),
        np.broadcast_to(np.sin(elevation)[:, None], (height, width)),
    ), axis=-1)

@lru_cache(maxsize=1)
def projection_plan(width, faces, fov):
    rays = panorama_rays(width)
    weights = np.zeros(rays.shape[:2], dtype=np.float32)
    plan = []
    for (h, w), (pitch_degrees, yaw_degrees, _) in faces:
        pitch, yaw = np.radians((pitch_degrees, yaw_degrees))
        forward = np.array([np.cos(pitch) * np.cos(yaw), np.cos(pitch) * np.sin(yaw), -np.sin(pitch)], dtype=np.float32)
        right = np.array([np.sin(yaw), -np.cos(yaw), 0], dtype=np.float32)
        up = np.cross(right, forward)
        focal = .5 * h * (4 / 3) / np.tan(np.radians(fov / 2))
        depth = rays @ forward
        denominator = np.maximum(depth, .0001)
        x = focal * (rays @ right) / denominator + (w - 1) * .5
        y = -focal * (rays @ up) / denominator + (h - 1) * .5
        edge = np.minimum(np.minimum(x, w - 1 - x), np.minimum(y, h - 1 - y))
        weight = np.clip(edge / (.06 * min(h, w)), 0, 1) * np.maximum(depth, 0) ** 14
        weights += weight

        # Side faces only cover a fraction of the panorama. A seam-crossing
        # face has two disjoint horizontal spans and can be remapped in pieces.
        active = np.flatnonzero(np.any(weight > 0, axis=0))
        spans = np.split(active, np.flatnonzero(np.diff(active) > 1) + 1)
        tiles = []
        for span in spans:
            if span.size == 0:
                continue
            columns = slice(span[0], span[-1] + 1)
            rows = np.flatnonzero(np.any(weight[:, columns] > 0, axis=1))
            area = (slice(rows[0], rows[-1] + 1), columns)
            map_x, map_y = cv2.convertMaps(x[area], y[area], cv2.CV_16SC2)
            tiles.append((area, map_x, map_y, weight[area].copy()))
        plan.append(tiles)
    if np.any(weights <= 0):
        raise RuntimeError("The screenshots leave holes in the sphere. Check the render FOV and aspect ratio.")
    return plan, weights


def stitch(frames, width, fov=FOV):
    faces = tuple((frame.shape[:2], angles) for frame, angles in frames)
    plan, weights = projection_plan(width, faces, fov)
    output = np.zeros((*weights.shape, 3), dtype=np.float32)
    for (frame, _), tiles in zip(frames, plan):
        for area, map_x, map_y, weight in tiles:
            projected = cv2.remap(frame, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            output[area] += projected * weight[..., None]
    return Image.fromarray(np.uint8(np.rint(output / weights[..., None])))


def grounded(console, x, y, z):
    if b"noclip ON" not in console.run("noclip", linger=.2):
        if b"noclip ON" not in console.run("noclip", linger=.2):
            raise RuntimeError("Cannot enter noclip to position the local player.")
    console.run(f"setpos_exact {x:.4f} {y:.4f} {z + 42:.4f}")
    if b"noclip OFF" not in console.run("noclip", linger=.2):
        raise RuntimeError("Cannot restore normal movement for the floor check.")
    time.sleep(.8)
    first, _ = console.pose()
    time.sleep(.25)
    second, _ = console.pose()
    if math.dist(first, second) > .25 or math.hypot(second[0] - x, second[1] - y) > 8:
        return None
    if not z - 140 <= second[2] <= z + 36:
        return None
    return second


def store_manifest(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    temp.replace(path)



def separated_candidates(candidates, accepted, minimum):
    """Choose the farthest remaining candidate from the verified locations."""
    if not minimum:
        yield from candidates
        return
    remaining = list(candidates)
    nearest = [min((math.dist(item["xyz"][:2], xy) for xy in accepted), default=math.inf)
               for item in remaining]
    while remaining:
        index = max(range(len(remaining)), key=nearest.__getitem__)
        if nearest[index] < minimum:
            return
        item = remaining.pop(index)
        nearest.pop(index)
        previous_count = len(accepted)
        yield item
        if len(accepted) != previous_count:
            xy = accepted[-1]
            nearest = [min(distance, math.dist(candidate["xyz"][:2], xy))
                       for candidate, distance in zip(remaining, nearest)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("map", choices=MAPS)
    parser.add_argument("--port", type=int, default=28946)
    parser.add_argument("--password-file", type=Path, default=ROOT / ".capture-pass")
    parser.add_argument("--candidates", type=Path, default=ROOT / "candidates.json")
    parser.add_argument("--count", type=int, default=6)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--min-spacing", type=float, default=0, help="Minimum separation in horizontal CS2 units")
    parser.add_argument("--replace", action="store_true", help="Allow recapturing existing IDs")
    parser.add_argument("--width", type=int, default=3072)
    args = parser.parse_args()
    if args.port in (27015, 27016) or not 1024 <= args.width <= 4096 or args.width % 2 or args.count < 1:
        parser.error("Use the private client console port and an even panorama width from 1024 to 4096.")

    if args.min_spacing < 0 or not math.isfinite(args.min_spacing) or (args.replace and args.min_spacing):
        parser.error("--min-spacing must be finite and nonnegative and requires append mode.")

    ctypes.windll.user32.SetProcessDPIAware()
    output = ROOT / "data"
    folder = output / args.map
    manifest = output / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    entry = data[args.map]
    bounds = entry["bounds"]
    candidates = json.loads(args.candidates.read_text(encoding="utf-8-sig"))[args.map]
    random.Random(args.seed).shuffle(candidates)
    console = Console(args.port, args.password_file.read_text(encoding="utf-8").strip())
    with console.socket:
        console.ensure_map(MAPS[args.map])
        console.run(f"sv_cheats 1; cl_drawhud 0; r_drawviewmodel 0; r_drawpanorama 0; fov_cs_debug {FOV}; hideconsole")
        time.sleep(.5)
        existing = {spot["id"] for spot in entry["spots"]}
        accepted = [spot["xyz"][:2] for spot in entry["spots"]]
        captured = 0
        for item in separated_candidates(candidates, accepted, args.min_spacing):
            key = item["id"]
            x, y, z = item["xyz"]
            if not re.fullmatch(r"[a-z0-9-]+", key):
                raise ValueError(f"Invalid capture ID {key!r}")
            if key in existing and not args.replace:
                continue
            if not (bounds["left"] < x < bounds["right"] and bounds["bottom"] < y < bounds["top"]):
                continue
            position = grounded(console, x, y, z)
            if position is None:
                print(f"Skipped ungrounded point {key}", flush=True)
                continue
            console.run("setang_exact 0 0 0")
            time.sleep(.2)
            eye = console.eye()
            if math.hypot(eye[0] - position[0], eye[1] - position[1]) > 1:
                print(f"Skipped unstable camera position {key}", flush=True)
                continue
            if args.min_spacing and any(math.dist(eye[:2], xy) < args.min_spacing for xy in accepted):
                continue
            try:
                pano = stitch(capture_faces(console, eye), args.width)
            except UnstableCapture as error:
                print(f"Skipped {key}: {error}", flush=True)
                continue
            final = folder / f"{key}.jpg"
            temp = final.with_suffix(".tmp")
            pano.save(temp, format="JPEG", quality=88, optimize=True)
            temp.replace(final)
            entry["spots"] = [spot for spot in entry["spots"] if spot["id"] != key]
            entry["spots"].append({"id": key, "xyz": eye, "floor": list(position)})
            accepted.append(eye[:2])
            store_manifest(manifest, data)
            existing.add(key)
            captured += 1
            print(f"Captured {args.map}/{key} at {position}", flush=True)
            if captured == args.count:
                break
        if captured < args.count:
            raise RuntimeError(f"Captured {captured}/{args.count}; add more candidates or inspect the rejected points.")


if __name__ == "__main__":
    main()
