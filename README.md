# DFCS Field Recon

Read the terrain, plant a pin on the overhead map, and see how close you were. Play Zero Dam, Spaceport, or a mixed game with both maps. Each game draws up to five different locations. Drag the panorama or focus it and use the arrow keys. Click the overhead map, then submit to reveal the answer. The overhead map also supports keyboard placement.

## Play locally

From this directory, run `node server.mjs` with Node.js 22 or newer. Open **http://127.0.0.1:5176**. Set `DFCS_GUESSR_PORT` to change the loopback port.

The game includes 53 verified panoramas per map. Each round starts with a compact preview and fetches the 3,328 ? 3,328 WebP faces as they enter the view. Scoring measures horizontal distance in CS2 world units, displayed in meters at 0.0254 meters per unit. The decay uses the map's overview diagonal. A perfect guess earns 5,000 points. The capture manifest retains the camera's three-dimensional world position.

## Capture more locations

Use a Windows desktop with Steam and the two local VPKs in the CS2 client's `game/csgo/maps` directory. Captures render in a private, in-process map session with the existing DFCS assets.

1. Install the Python packages `numpy`, `opencv-python` and `Pillow`. Run `python prepare.py F:/dfcs` to rebuild the calibrated overviews and candidate list from existing workspace assets. This preserves the existing capture entries.
2. Launch a fresh local client with a temporary console password.

   ```powershell
   $captureExe = 'F:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\cs2.exe'
   $capturePassword = [guid]::NewGuid().ToString('N')
   [IO.File]::WriteAllText((Join-Path (Get-Location) '.capture-pass'), $capturePassword)
   Start-Process $captureExe -WorkingDirectory (Split-Path $captureExe) -WindowStyle Hidden -ArgumentList "-steam -insecure -windowed -noborder -w 960 -h 960 -x 0 -y 0 -ip 127.0.0.1 -port 28947 -netconport 28946 -netconpassword $capturePassword +sv_lan 1"
   ```

3. Load `map kobosh_dfcs_spaceport_dev_0293d40` or `map kobosh_dfcs_zerodam` in the local console. Loading can take several minutes. Join a team and keep the entire CS2 window visible. For a quiet round, run `sv_cheats 1; bot_quota 0; bot_kick; mp_ignore_round_win_conditions 1; mp_freezetime 0; mp_warmup_end; mp_restartgame 1` in the private client. Close the console.
4. Choose a map and number of new captures. The examples add up to ten per map and prioritize candidates farthest from existing captures.

   ```powershell
   python capture.py spaceport --count 10 --min-spacing 1050 --seed 223
   python capture.py dam --count 10 --min-spacing 1050 --seed 163
   ```

   The script checks the loopback session and map, verifies that the player settles onto a floor, and keeps the camera at the same world position for all six views. It records the floor and eye positions and checkpoints the manifest after each panorama. Repeating a capture run skips the IDs already saved. The spacing threshold is in horizontal CS2 units.
5. Close the capture client and delete the temporary `.capture-pass` file. Restart the web game to include any new locations.

The candidate pool uses existing DFCS spawn, floor-probe, extraction, door, and loot coordinates. The loot candidates are offset from the props to sample adjacent floors. Add other known walkable locations to `candidates.json` using unique lowercase IDs and ground-level XYZ coordinates. The calibrated overviews put +X to the right and +Y up.

## Refresh the high-resolution imagery

Install `windows-capture==2.0.1` in addition to the capture dependencies above. Launch the private windowed client on 28947 with its local console on 28946, at a native 1920 ? 1080 render resolution or higher. Disable in-game resolution upscaling. Place the game in the corresponding map and start a local round as above.

```powershell
python capture_hq.py spaceport
# Load Zero Dam in the same private client.
python capture_hq.py dam
python capture_hq.py --install
```

The recapture uses the eye and floor coordinates already recorded in the manifest. It verifies the camera pose for each of 32 overlapping, zoomed views, reads the game window through Windows Graphics Capture, and projects the views onto six cube faces. It writes finished locations to `.local/hq` and resumes from the completed entries. Use `--only ID` to retry or inspect a specific location. The install step checks that all captures exist before publishing the previews and faces into the local game data. Restart the web server after installation.

## Browser test

Start the web server, install the Python `websocket-client` package and run `python smoke.py --retina`. This checks the 1440 ? 900 viewer at 2x pixel density and verifies that detail loads progressively. The test uses an isolated Edge profile and exercises both maps, panorama rotation, guessing, scoring, and replay. Screenshots go under `.local/screenshots`.
