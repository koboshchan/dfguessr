"""Exercise the game in Edge and save screenshots of both maps."""

import argparse
import base64
import json
from pathlib import Path
import subprocess
import tempfile
import time
from urllib.request import urlopen

import websocket


def wait_for(callback, timeout=25):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        outcome = callback()
        if outcome:
            return outcome
        time.sleep(.12)
    raise TimeoutError("Timed out waiting for browser or game state.")


class Browser:
    def __init__(self, address):
        self.ws = websocket.create_connection(address, timeout=20, suppress_origin=True)
        self.sequence = 0

    def call(self, method, **params):
        self.sequence += 1
        self.ws.send(json.dumps({"id": self.sequence, "method": method, "params": params}))
        while True:
            reply = json.loads(self.ws.recv())
            if reply.get("id") == self.sequence:
                if "error" in reply:
                    raise RuntimeError(reply["error"])
                return reply["result"]

    def js(self, expression):
        response = self.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in response:
            raise RuntimeError(response["exceptionDetails"])
        return response["result"].get("value")

    def mouse(self, event, x, y, button="none", buttons=0, clicks=0):
        self.call("Input.dispatchMouseEvent", type=event, x=x, y=y, button=button, buttons=buttons, clickCount=clicks)

    def click(self, selector, u=.5, v=.5):
        x, y = self.js(f"""(() => {{
            const el = document.querySelector({json.dumps(selector)});
            el.scrollIntoView({{block: 'nearest'}});
            const r = el.getBoundingClientRect();
            return [r.x + r.width * {u}, r.y + r.height * {v}];
        }})()""")
        self.mouse("mousePressed", x, y, "left", 1, 1)
        self.mouse("mouseReleased", x, y, "left", 0, 1)

    def screenshot(self, path):
        path.write_bytes(base64.b64decode(self.call("Page.captureScreenshot", format="png")["data"]))


def exercise(browser, output, retina=False):
    scale = 2 if retina else 1
    browser.call("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=scale, mobile=False)
    wait_for(lambda: browser.js("/^[0-9]+ locations$/.test(document.querySelector('#count-dam')?.textContent ?? '')"))
    wait_for(lambda: browser.js("[...document.images].filter(img => img.src.includes('cover.webp')).every(img => img.complete && img.naturalWidth)"))
    browser.screenshot(output / "map-select.png")
    started = time.monotonic()
    browser.click("#play-mixed")
    wait_for(lambda: browser.js("!document.querySelector('#game').hidden && document.querySelector('#feedback').textContent.startsWith('Click the map')"))
    wait_for(lambda: browser.js("window.innerWidth === 1440 && document.querySelector('#view').clientWidth === 1440"))
    preview_seen = time.monotonic()
    if retina:
        wait_for(lambda: browser.js("Number(document.querySelector('#view').dataset.detailFaces) > 0"))
        assert browser.js("document.querySelector('#view').width === 2880")
        initial_faces = browser.js("Number(document.querySelector('#view').dataset.detailFaces)")
        assert initial_faces < 6
        print(f"2x viewport: preview {preview_seen-started:.2f}s, sharp view {time.monotonic()-started:.2f}s")
    first_heading = browser.js("document.querySelector('#compass').textContent")
    browser.mouse("mousePressed", 500, 340, "left", 1, 1)
    browser.mouse("mouseMoved", 590, 385, buttons=1)
    browser.mouse("mouseReleased", 590, 385, "left", clicks=1)
    wait_for(lambda: browser.js("document.querySelector('#compass').textContent") != first_heading)
    if retina:
        wait_for(lambda: browser.js("Number(document.querySelector('#view').dataset.detailFaces)") > initial_faces)
    browser.click("#zoom-in")
    browser.click("#zoom-out")
    browser.click("#resize")
    assert browser.js("document.querySelector('#resize').getAttribute('aria-expanded')") == "true"
    browser.click("#resize")
    seen = set()
    score = 0
    count = int(browser.js("document.querySelector('#round').textContent.split('/')[1]"))
    assert count == 5
    for i in range(count):
        name = browser.js("document.querySelector('#map-name').textContent")
        assert name in {"Zero Dam", "Spaceport"}
        assert browser.js("document.querySelector('#actual').hidden")
        assert browser.js("document.querySelector('#action').disabled")
        browser.click("#map", .50, .52)
        assert not browser.js("document.querySelector('#guess').hidden")
        if name not in seen:
            if retina:
                wait_for(lambda: browser.js("Number(document.querySelector('#view').dataset.detailFaces) > 0"))
            browser.screenshot(output / (name.lower().replace(" ", "-") + "-guess.png"))
        browser.click("#action")
        wait_for(lambda: browser.js("document.querySelector('#game').classList.contains('revealed')"))
        assert not browser.js("document.querySelector('#actual').hidden")
        total = int(browser.js("document.querySelector('#score').textContent").replace(",", ""))
        assert 0 < total - score <= 5000
        score = total
        if name not in seen or i == count - 1:
            browser.screenshot(output / ("final-score.png" if i == count - 1 else name.lower().replace(" ", "-") + "-result.png"))
        seen.add(name)
        if i == count - 1:
            assert not browser.js("document.querySelector('#final-score').hidden")
        browser.click("#action")
        wait_for(lambda: browser.js("document.querySelector('#feedback').textContent.startsWith('Click the map')"))
        assert browser.js("document.querySelector('#round').textContent") == f"{(i + 1) % count + 1} / {count}"
    assert seen == {"Zero Dam", "Spaceport"}
    assert browser.js("document.querySelector('#score').textContent") == "0"
    wait_for(lambda: browser.js("!document.querySelector('#back').disabled"))
    browser.click(".map-link")
    wait_for(lambda: browser.js("/^[0-9]+ locations$/.test(document.querySelector('#count-dam')?.textContent ?? '') && !document.querySelector('#lobby').hidden"))
    browser.click('[data-mode="dam"]')
    wait_for(lambda: browser.js("document.querySelector('#map-name').textContent === 'Zero Dam' && document.querySelector('#feedback').textContent.startsWith('Click the map')"))
    wait_for(lambda: browser.js("!document.querySelector('#back').disabled"))
    browser.click(".map-link")
    wait_for(lambda: browser.js("/^[0-9]+ locations$/.test(document.querySelector('#count-dam')?.textContent ?? '') && !document.querySelector('#lobby').hidden"))
    browser.call("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=1, mobile=True)
    browser.click('[data-mode="spaceport"]')
    wait_for(lambda: browser.js("document.querySelector('#map-name').textContent === 'Spaceport' && document.querySelector('#feedback').textContent.startsWith('Click the map')"))
    browser.click("#map", .46, .58)
    assert not browser.js("document.querySelector('#guess').hidden")
    browser.screenshot(output / "spaceport-mobile.png")
    print("Mixed five-round game, replay, map selection, and small-screen guessing passed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", type=Path, default=Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"))
    parser.add_argument("--url", default="http://127.0.0.1:5176")
    parser.add_argument("--output", type=Path, default=Path(".local/screenshots"))
    parser.add_argument("--retina", action="store_true", help="Verify progressive detail at 2x pixel density")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent, ignore_cleanup_errors=True) as temp:
        profile = Path(temp)
        with subprocess.Popen([
            str(args.browser), "--headless=new", "--no-first-run", "--disable-background-networking",
            "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--remote-debugging-port=0",
            f"--user-data-dir={profile.resolve()}", args.url,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
            try:
                port_file = profile / "DevToolsActivePort"
                port = wait_for(lambda: port_file.read_text().splitlines()[0] if port_file.exists() else None)
                with urlopen(f"http://127.0.0.1:{port}/json/list") as response:
                    pages = json.load(response)
                page = next(page for page in pages if page["type"] == "page" and page["url"].rstrip("/") == args.url.rstrip("/"))
                browser = Browser(page["webSocketDebuggerUrl"])
                try:
                    exercise(browser, args.output, args.retina)
                finally:
                    browser.call("Browser.close")
                    browser.ws.close()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.terminate()
                        process.wait(timeout=5)
            finally:
                if process.poll() is None:
                    process.terminate()


if __name__ == "__main__":
    main()
