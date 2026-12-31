"""Run with Python and Playwright, optionally passing --proof-dir PATH.

Serve the repository bytes through a local Playwright route. Deny every network
request, including resources that would otherwise load from the same host.
"""
import argparse
import base64
import hashlib
import re
import runpy
import time
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
LESSON = runpy.run_path(str(Path(__file__).with_name("piano-study.py")))
PIANO, BEAT, XYLO = "piano-practice", "SimpleBeatTrainer", "SimpleXylophone"
SITES = (PIANO, BEAT, XYLO)
ORIGIN = "https://practice.test/learn-music-free-privacy/"
STORE = "https://play.google.com/store/apps/details?id=com.williamjiamin."
PACKAGES = {BEAT: "simplebeattrainer", XYLO: "SimpleXylophone"}
LABELS = {PIANO: "Piano Practice (Frère Jacques)", BEAT: "Simple Beat Trainer", XYLO: "Simple Xylophone"}
SIZES = [(1152, 800), (820, 1180), (412, 840), (390, 844)]
SHORTCUTS = "ASDFGHJKL;QWERTYU"
NAMES = "C4 D4 E4 F4 G4 A4 B4 C5 D5 E5 F5 G5 A5 B5 C6 D6 E6".split()


def check_file(site):
    path = ROOT / site / "index.html"
    text = path.read_text(encoding="utf-8")  # HTML normalizes CRLF before hashing.
    scripts = re.findall(r"<script>(.*?)</script>", text, re.S)
    assert len(scripts) == len(re.findall(r"<script\b", text, re.I)) == 1
    digest = base64.b64encode(hashlib.sha256(scripts[0].encode()).digest()).decode()
    extra = "media-src data:; img-src data:; " if site == PIANO else ""
    expected = ("default-src 'none'; style-src 'unsafe-inline'; "
                f"script-src 'sha256-{digest}'; {extra}base-uri 'none'; form-action 'none'")
    policies = re.findall(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)">', text)
    assert policies == [expected] and text.index(expected) < text.index("<script>"), site
    assert not re.search(r"speechSynthesis|setInterval\(|<link\b|<audio\b|\bfetch\(", text)
    if site == PIANO:
        assert digest == "Qj1tVH6lDfVLafDS9sYe2VeAw3aqVDFNCWq9m2tWpPY=", "lesson script changed"
    print(site, "CSP OK", digest, flush=True)
    return path.read_bytes()


# Observe actual WebAudio starts. Keep the real clock, buffers, mixer and scheduling.
PROBE = """
window.faults = [];
window.attacks = [];
window.lights = [];
document.addEventListener("securitypolicyviolation", e => faults.push(e.violatedDirective));
window.addEventListener("unhandledrejection", e => faults.push(String(e.reason)));
const originalStart = AudioBufferSourceNode.prototype.start;
AudioBufferSourceNode.prototype.start = function(...args) {
  const result = originalStart.apply(this, args);
  attacks.push({at: args[0] || 0, buf: this.buffer, now: this.context.currentTime});
  return result;
};
document.addEventListener("DOMContentLoaded", () => {
  const el = document.getElementById("strip");
  if (!el) return;
  new MutationObserver(() => {
    const active = el.querySelector(".now");
    if (active) lights.push([Number(active.textContent), audio.currentTime]);
  }).observe(el,{subtree:true,attributes:true,attributeFilter:["aria-current"]});
});
"""


def eventually(page, expression, seconds=4):
    # CSP disallows the string evaluation used by wait_for_function in some engines.
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if page.evaluate(expression):
            return
        page.wait_for_timeout(25)
    raise AssertionError((expression, page.locator("body").inner_text()[:450]))


def layout(page):
    errors = page.evaluate("""() => {
      const issues = [];
      const nodes = [...document.querySelectorAll("button, input, select, nav a, .store")];
      const box = el => el.getBoundingClientRect();
      const overlaps = (a,b) => Math.min(a.right,b.right)-Math.max(a.left,b.left) > 1 &&
                                Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top) > 1;
      if (document.documentElement.scrollWidth > innerWidth) issues.push("overflow");
      nodes.forEach((el,i) => {
        const b = box(el);
        if (b.width < 43.99 || b.height < 43.99 || b.left < 0 || b.right > innerWidth+.1 ||
            el.scrollWidth > el.clientWidth+1) issues.push(el.outerHTML.slice(0,100));
        for (const other of nodes.slice(i+1)) {
          if (overlaps(b,box(other))) issues.push([el.textContent,other.textContent]);
        }
      });
      for (const el of document.querySelectorAll(".bar")) {
        const label = box(el.firstElementChild), badge = box(el.lastElementChild);
        if (overlaps(label,badge) || getComputedStyle(el).backgroundImage === "none" ||
            label.top < box(el).top || badge.bottom > box(el).bottom) issues.push(el.textContent);
      }
      return issues;
    }""")
    assert not errors, (page.url, page.viewport_size, errors)


def links(page, site):
    nav = page.locator("nav a")
    assert nav.count() == 2
    for other in set(SITES) - {site}:
        link = page.locator(f'nav a[href="../{other}/"]')
        assert link.count() == 1 and link.inner_text().strip() == LABELS[other]
        assert link.evaluate("el => el.href") == ORIGIN + other + "/"
    if site in PACKAGES:
        assert page.locator("a.store").get_attribute("href") == STORE + PACKAGES[site]
        assert page.locator("#warning").inner_text() == ""


def hide(page):
    page.evaluate("""() => {
      Object.defineProperty(document, "hidden", {configurable:true, value:true});
      document.dispatchEvent(new Event("visibilitychange"));
      delete document.hidden;
    }""")


def piano(page, shot):
    stats = LESSON["check_lesson"](page)
    assert stats["wraps"] == 540 and stats["tests"] == 139990 and stats["worst"] < .0001, stats
    if page.viewport_size["width"] <= 560:
        # Every active key must have a readable cue even on the outermost keys.
        assert page.evaluate("""() => {
          const white = [0, 2, 4, 5, 7, 9, 11];
          for (const [start, end, pitch, part, finger] of notes) {
            seek(start);
            const cue = document.querySelector(part === "L" ? ".legend .left" : ".legend .right");
            const name = "CDEFGAB"[white.indexOf(pitch % 12)] + (Math.floor(pitch/12) - 1);
            const badge = cue.querySelector("b");
            if (cue.querySelector("strong").textContent !== name || badge.textContent !== String(finger)
                || badge.offsetWidth < 24 || getComputedStyle(badge).visibility !== "visible")
              throw Error("Missing fingering for " + name + " at " + start);
            // Sample the exposed center of each white key between the black keys.
            const lower = part === "L";
            const x = keys[pitch].x - (lower ? 0 : 12.5 * kw);
            const y = keyY + .32 * (height - keyY);
            const ratio = canvas.width / canvas.clientWidth;
            const [r,g,b] = canvas.getContext("2d").getImageData(
              Math.floor(x * ratio), Math.floor(y * ratio) + (lower ? Math.floor(canvas.height / 2) : 0),
              1,1).data;
            if ((lower ? b-r : r-b) < 40) throw Error("Wrong key or row for " + name + " at " + start);
          }
          return notes.length;
        }""") == 76
    page.evaluate("seek(10.375)")
    assert page.locator(".legend strong").all_text_contents() == ["E3", "A5"]
    assert page.locator(".legend b").all_text_contents() == ["3", "5"]
    shot("piano")
    if page.viewport_size["width"] <= 560:
        for expected in ("false", "true"):
            page.tap("#rows")
            assert page.locator("#rows").get_attribute("aria-pressed") == expected
            assert page.evaluate("position() === 10.375 && stacked === " + expected)
            layout(page)
    for button in ("#digits", "#hands"):
        page.click(button)
        assert page.locator(button).get_attribute("aria-pressed") == "false"
        if button == "#digits":
            assert page.locator(".legend b").all_text_contents() == ["", ""]
        page.click(button)
        assert page.locator(button).get_attribute("aria-pressed") == "true"
        assert page.locator(".legend b").all_text_contents() == ["3", "5"]
    page.select_option("#rate", ".75")
    page.click("#loop")
    page.click("#play")
    eventually(page, "playing && position() > 10.05")
    assert page.evaluate("source.loop && source.loopStart === 10 && source.loopEnd === 11.25")
    hide(page)
    assert page.evaluate("!playing && source === null")
    return "76 notes, 42 joints, 139990 samples, 540 wraps"


def beat(page, shot):
    page.click("#tap")
    assert page.evaluate("taps.length === 1")
    page.keyboard.press("t")
    assert page.evaluate("taps.length === 2")
    # Controlled event timestamps test the median and both input paths without host jitter.
    values = page.evaluate("""() => {
      const values = [];
      const send = (ms,i) => {
        const ev = i%2 ? new KeyboardEvent("keydown",{key:"T"}) : new MouseEvent("click");
        Object.defineProperty(ev, "timeStamp", {value:ms});
        (i%2 ? document : document.querySelector("#tap")).dispatchEvent(ev);
        values.push([Number(document.querySelector("#bpm").value),taps.length]);
      };
      const start = performance.now()+3000;
      [0,500,1000,1480,1980,2510,3010,3510,4010,6511,6512,9500,11500]
        .forEach((dt,i) => send(start+dt,i));
      return values;
    }""")
    assert values[1] == [120, 2] and values[8:] == [[120, 8], [120, 1], [240, 2], [240, 1], [40, 2]], values
    page.click("#faster")
    assert page.input_value("#bpm") == "45"
    page.click("#slower")
    assert page.input_value("#bpm") == "40"
    for meter in (2, 3, 4):
        page.click(f'[data-meter="{meter}"]')
        accents = page.locator(".pulse.strong").all_text_contents()
        assert accents == [str(n) for n in range(1, 9, meter)]
    page.click("#eighth")
    assert page.locator("#eighth").get_attribute("aria-pressed") == "true"
    page.fill("#bpm", "240")
    page.press("#bpm", "Enter")
    page.click("#play")
    eventually(page, "lights.length >= 8")
    probe = page.evaluate("""() => ({
      clicks:attacks.slice(0,15).map(x => [x.at,x.now,sounds.indexOf(x.buf)]),
      beats:lights.slice(0,8), levels:sounds.map(s=>Math.max(...s.getChannelData(0)))
    })""")
    assert [n for n, _ in probe["beats"]] == list(range(1,9)), probe
    assert len(probe["clicks"]) == 15 and 0 < min(probe["levels"]) <= max(probe["levels"]) < 1
    origin = probe["clicks"][0][0]
    for i, (at, queued, kind) in enumerate(probe["clicks"]):
        assert abs(at - origin - i * .125) < 1e-7 and at >= queued - .005, probe
        assert kind == (2 if i % 2 else 1 if i % 8 else 0), probe
    lag = [seen - origin - (n-1)*.25 for n, seen in probe["beats"]]
    assert min(lag) >= -.005 and max(lag) < .125, lag
    page.click("#play")
    assert page.evaluate('!running && !voices.size && !document.querySelector(".now")')
    count = page.evaluate("attacks.length")
    page.wait_for_timeout(160)
    assert page.evaluate("attacks.length") == count
    page.fill("#bpm", "96")
    page.press("#bpm", "Enter")
    page.click("#eighth")
    page.click("#play")
    eventually(page, 'document.querySelector(".now") !== null')
    shot("beat")
    page.click("#faster")
    assert page.evaluate("running && bpm === 101")
    hide(page)
    assert page.evaluate("!running && voices.size === 0")
    page.click("#play")
    eventually(page, "running && voices.size > 0")
    page.evaluate("dispatchEvent(new Event('pagehide'))")
    assert page.evaluate("!running && !voices.size")
    return f"8 beats, max light lag {max(lag)*1000:.1f} ms"

def xylophone(page, shot):
    bars = page.locator(".bar")
    assert bars.count() == 10 and bars.locator("span").all_text_contents() == NAMES[:10]
    assert bars.locator("kbd").all_text_contents() == list(SHORTCUTS[:10])
    shot("xylo")
    bars.nth(0).click()
    assert page.evaluate("attacks.length === 1 && voices.size === 1")
    assert "struck" in bars.first.get_attribute("class")
    page.click("#seventeen")
    layout(page)
    assert bars.count() == 17 and bars.locator("span").all_text_contents() == NAMES
    assert bars.locator("kbd").all_text_contents() == list(SHORTCUTS)
    heights = bars.evaluate_all("els => els.map(x=>x.getBoundingClientRect().height)")
    assert all(a > b for a, b in zip(heights, heights[1:]))
    page.keyboard.press("u")
    assert page.evaluate("attacks.at(-1).buf === buffers.get(16)")
    # Drag through three neighbours and verify each boundary triggered one strike.
    a, c = bars.first.bounding_box(), bars.nth(2).bounding_box()
    before = page.evaluate("attacks.length")
    page.mouse.move(a["x"]+a["width"]/2, a["y"]+a["height"]/2)
    page.mouse.down()
    page.mouse.move(c["x"]+c["width"]/2, c["y"]+c["height"]/2, steps=12)
    page.mouse.up()
    assert page.evaluate("attacks.length") == before+3
    page.mouse.down()
    page.mouse.move(a["x"]+a["width"]/2, a["y"]+a["height"]/2)
    page.mouse.up()
    assert page.evaluate("attacks.length") == before+6
    if page.context.browser.browser_type.name == "chromium":
        session = page.context.new_cdp_session(page)
        points = [dict(x=round(d["x"]+d["width"]/2), y=round(d["y"]+d["height"]/2), id=i+1)
                  for i, d in enumerate([a, c])]
        session.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": points})
        eventually(page, "pointers.size === 2")
        session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        eventually(page, "pointers.size === 0")
        assert page.evaluate("attacks.length") == before+8
        session.detach()

    # Real, cached audio samples, at maximum simultaneous voice count.
    facts = page.evaluate("""() => {
      for (const button of bars) button.click();
      const peaks = Array.from(buffers.values(), buf => {
        let peak = 0;
        for (const x of buf.getChannelData(0)) peak = Math.max(peak, Math.abs(x));
        return peak;
      });
      const first = buffers.get(0), samples = first.getChannelData(0);
      function energy(multiple) {
        let x = 0, y = 0;
        for(let n=0; n<first.sampleRate*.06; n++) {
          const angle = 2*Math.PI*261.625565*multiple*n/first.sampleRate;
          x += samples[n]*Math.cos(angle);
          y += samples[n]*Math.sin(angle);
        }
        return Math.hypot(x,y);
      }
      return [voices.size,peaks.length,Math.min(...peaks),Math.max(...peaks),
              [1,3.01,5.79].map(m=>energy(m)/energy(m+.45))];
    }""")
    assert facts[:2] == [10, 17] and .09 < facts[2] <= facts[3] < .1 and min(facts[4]) > 3, facts
    hide(page)
    assert page.evaluate("voices.size === 0 && pointers.size === 0")
    page.click("#coach")
    assert page.locator(".bar.near").count() == 3
    page.keyboard.press("s")
    assert "Try again" in page.inner_text("#feedback")
    for index in (0, 1, 2, 1):
        assert page.locator(".target span").inner_text() == NAMES[index]
        bars.nth(index).click()
    assert page.locator(".target span").inner_text() == "D4"
    assert re.search(r"Evenness \d+%", page.inner_text("#feedback"))
    # Score a uniform and a deliberately uneven phrase through the shortcut handler.
    def phrase(keys, times):
        return page.evaluate("""([keys,times]) => {
          for (let i=0; i<4; i++) {
            const e = new KeyboardEvent("keydown", {key:keys[i]});
            Object.defineProperty(e, "timeStamp", {value:times[i]});
            document.dispatchEvent(e);
          }
          return document.querySelector("#feedback").textContent;
        }""", [keys, times])
    assert "Evenness 100%" in phrase("sdfd", [0, 400, 800, 1200])
    assert page.locator(".target span").inner_text() == "E4"
    page.wait_for_timeout(340)
    layout(page)
    shot("advanced")
    assert "Evenness 100%" not in phrase("dfgf", [1500, 1700, 2500, 2800])
    assert page.locator(".target span").inner_text() == "F4"
    page.evaluate("dispatchEvent(new Event('pagehide'))")
    assert page.evaluate("voices.size === 0 && pointers.size === 0")
    page.click("#ten")
    assert bars.count() == 10 and page.locator(".target span").inner_text() == "C4"
    page.click("#coach")
    assert not page.locator(".near").count()
    return "10/17 bars, glissando, 10 voices, 3 modes, drill advanced"


def exercise(browser, pages, site, width, height, proof_dir, full=True):
    context = browser.new_context(viewport={"width": width, "height": height},
                                  has_touch=True, reduced_motion="reduce" if width == 320 else "no-preference")
    faults = []

    def serve(route):
        req = route.request
        if req.resource_type == "document" and req.url in pages:
            route.fulfill(body=pages[req.url], content_type="text/html; charset=utf-8")
        else:
            faults.append("Unexpected request " + urlsplit(req.url).path)
            route.abort()

    context.route("**/*", serve)
    page = context.new_page()
    page.set_default_timeout(5000)
    page.on("pageerror", lambda error: faults.append(str(error)))
    page.on("console", lambda msg: faults.append(msg.text[:180]) if msg.type == "error" else None)
    page.add_init_script(PROBE)
    page.goto(ORIGIN + site + "/")
    layout(page)
    links(page, site)

    def shot(name):
        if proof_dir and width in (1152, 390):
            page.screenshot(path=proof_dir / f"{name}-{width}.png", full_page=True)

    if full:
        message = {PIANO:piano, BEAT:beat, XYLO:xylophone}[site](page, shot)
        layout(page)
        links(page, site)
    else:
        if site == XYLO:
            page.click("#seventeen")
            page.click("#coach")
            layout(page)
        message = "layout + navigation"
    faults.extend(page.evaluate("window.faults"))
    if width == 1152:
        for other in sorted(set(SITES) - {site}):
            page.locator(f'nav a[href="../{other}/"]').click()
            assert page.url == ORIGIN + other + "/"
            links(page, other)
            faults.extend(page.evaluate("window.faults"))
            page.go_back()
            assert page.url == ORIGIN + site + "/"
    assert not faults, (width, site, faults)
    print(f"{width}x{height} {site} OK · {message} · 0 overflow / errors / CSP violations", flush=True)
    context.close()


def offline_navigation(browser):
    """A local folder has no web server to resolve directory links to index.html."""
    context = browser.new_context(offline=True, has_touch=True, viewport={"width": 390, "height": 844})
    page = context.new_page()
    page.set_default_timeout(4000)
    faults = []
    page.on("pageerror", lambda error: faults.append(str(error)))
    page.on("console", lambda msg: faults.append(msg.text[:180]) if msg.type == "error" else None)
    page.on("request", lambda req: faults.append(req.url) if not req.url.startswith("file:") else None)
    paths = {site: (ROOT / site / "index.html").as_uri() for site in SITES}
    ready = {PIANO: "#octaves span", BEAT: "#strip .pulse", XYLO: ".bar"}
    page.goto(paths[PIANO])
    # Follow all six directed links in one trip without resetting the browser.
    for target in (BEAT, XYLO, PIANO, XYLO, BEAT, PIANO):
        page.locator("nav a").filter(has_text=LABELS[target]).tap()
        page.wait_for_url(paths[target])
        page.locator(ready[target]).first.wait_for(state="visible")
        layout(page)
        assert not faults, faults
    context.close()
    print("Offline phone navigation OK · 6 links opened playable files", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proof-dir", type=Path)
    args = parser.parse_args()
    if args.proof_dir:
        args.proof_dir.mkdir(parents=True, exist_ok=True)
    pages = {ORIGIN + site + "/": check_file(site) for site in SITES}
    with sync_playwright() as pw:
        browser = LESSON["muted_browser"](pw)
        print("Muted", browser.browser_type.name, browser.version)
        offline_navigation(browser)
        for width, height in SIZES + [(320, 740), (1440, 900)]:
            for site in SITES:
                exercise(browser, pages, site, width, height, args.proof_dir, (width, height) in SIZES)
        browser.close()
    print("PASS · 12 interactive runs + 6 boundary layouts")


if __name__ == "__main__":
    main()
