"""Import overview textures and capture candidates from the existing DFCS workspace."""

import argparse
import json
import math
from pathlib import Path
import re

from PIL import Image

ROOT = Path(__file__).resolve().parent


def import_overview(destination, image, calibration):
    text = calibration.read_text(encoding="utf-8-sig")
    left, top, scale = (float(re.search(rf'"{field}"\s*"([^"]+)"', text)[1])
                        for field in ("pos_x", "pos_y", "scale"))
    destination.mkdir(parents=True, exist_ok=True)
    with Image.open(image) as source:
        w, h = source.size
        source.convert("RGB").save(destination / "overview.webp", quality=92)
    return {
        "bounds": {"left": left, "right": left + scale * w, "bottom": top - scale * h, "top": top},
        "aspect": w / h,
        "spots": [],
    }


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))



def spaceport_spawns(source):
    entities = source.read_text(encoding="utf-8", errors="replace")
    for block in re.split(r"====\d+====", entities):
        if not re.search(r'(?m)^\s*classname\s+"?info_player_(?:terrorist|counterterrorist)\b', block):
            continue
        origin = re.search(r'(?m)^[ \t]*origin[ \t]+([^\r\n]+)', block)
        if origin:
            xyz = re.findall(r'[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?', origin[1])
            if len(xyz) == 3:
                yield list(map(float, xyz))


def gameplay_candidates(source, map_name):
    for suffix, source_kind in (("containers", "loot"), ("keycard_doors", "door"), ("extractions", "exit")):
        for index, entry in enumerate(read_json(source / f"{map_name}_{suffix}.json"), 1):
            if suffix == "containers":
                # Offset prop origins in opposing directions to reach adjacent floor.
                x, y, z = entry.get("pos") or [entry[axis] for axis in "xyz"]
                angle = index * math.pi * (3 - math.sqrt(5))
                for variant, sign in (("a", 1), ("b", -1)):
                    yield {
                        "id": f"loot-{index:03}-{variant}",
                        "xyz": [round(x + sign * 96 * math.cos(angle), 3),
                                round(y + sign * 96 * math.sin(angle), 3), z],
                    }
            else:
                yield {"id": f"{source_kind}-{index:02}", "xyz": entry["pos"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path, help="Path to F:/dfcs")
    args = parser.parse_args()
    workspace = args.workspace
    dest = ROOT / "data"
    manifest_path = dest / "manifest.json"
    previous = read_json(manifest_path) if manifest_path.exists() else {}
    dam = workspace / "df-zerodam-20261208"
    dam_radar = dam / "game/zerodam/resource/overviews/kobosh_dfcs_zerodam.txt"
    dam_image = dam / "content/zerodam/panorama/images/overheadmaps/kobosh_dfcs_zerodam_radar.png"
    spaceport = workspace / "df-spaceport-single-20261201"
    spaceport_radar = spaceport / "radar_work/game/radar/resource/overviews/df_spaceport_release28_0.txt"
    manifest = {
        "dam": import_overview(dest / "dam", dam_image, dam_radar),
        "spaceport": import_overview(dest / "spaceport", spaceport / "spaceport_radar_1024.png", spaceport_radar),
    }
    for name, map_data in previous.items():
        if name in manifest:
            manifest[name]["spots"] = map_data["spots"]
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")

    probes = read_json(workspace / "extract_audit_20261216/before_physics_probes.json")
    # The probe export records standing eye height, while spawn and candidate positions use floor height.
    candidates = {}
    for name, source in (("dam", "zerodam"), ("spaceport", "spaceport")):
        candidates[name] = [
            {"id": f"floor-{index:02}", "xyz": [*probe["settled_center"][:2], probe["settled_center"][2] - 64]}
            for index, probe in enumerate(probes[source], 1) if probe.get("settled_center")
        ]
    spawns = read_json(dam / "gameplay/zerodam_spawns.json")
    candidates["dam"].extend(
        {"id": f"spawn-{index:02}", "xyz": spawn["pos"]} for index, spawn in enumerate(spawns, 1)
    )
    spaceport_entities = spaceport / "water_diag/default_ents.vents_c.txt"
    candidates["spaceport"].extend(
        {"id": f"spawn-{index:02}", "xyz": xyz}
        for index, xyz in enumerate(spaceport_spawns(spaceport_entities), 1)
    )
    sources = workspace / "cs2-raid-repo/plugins/ItemSpawner"
    for name, source in (("dam", "zerodam"), ("spaceport", "spaceport")):
        candidates[name].extend(gameplay_candidates(sources, source))
        bounds = manifest[name]["bounds"]
        candidates[name] = [
            item for item in candidates[name]
            if len(item["xyz"]) == 3
            and bounds["left"] < item["xyz"][0] < bounds["right"]
            and bounds["bottom"] < item["xyz"][1] < bounds["top"]
        ]
    sections = []
    for name, items in candidates.items():
        lines = ",\n".join("    " + json.dumps(item) for item in items)
        sections.append(f'  "{name}": [\n{lines}\n  ]')
    (ROOT / "candidates.json").write_bytes(("{\n" + ",\n".join(sections) + "\n}\n").encode())


if __name__ == "__main__":
    main()
