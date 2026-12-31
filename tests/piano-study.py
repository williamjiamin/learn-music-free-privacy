"""Exercise the standalone web lesson or compare both native bundles byte for byte."""
import argparse
import hashlib
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parents[1] / "piano-practice/index.html"
SIZES = [(1152, 800), (390, 844), (412, 840), (820, 1180)]


def muted_browser(pw):
    # Support a shared Playwright headless shell without starting installed Chrome.
    shell = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH")
    if not shell and Path(pw.firefox.executable_path).is_file():
        return pw.firefox.launch(headless=True, firefox_user_prefs={
            "media.volume_scale": "0.0", "media.cubeb.backend": "dummy",
            "media.autoplay.default": 0,
        })
    if not shell and os.name == "nt":
        # Shared machines can have a standalone shell but no full browser for
        # this Playwright version. Prefer the matching build when installed.
        cache = Path(pw.chromium.executable_path).parents[2]
        shells = list(cache.glob("chromium_headless_shell-*/chrome-headless-shell-win*/chrome-headless-shell.exe"))
        revision = Path(pw.chromium.executable_path).parents[1].name.split("-")[-1]
        if shells:
            shell = max(shells, key=lambda p: (p.parents[1].name.endswith("-" + revision), p.parents[1].name))
    return pw.chromium.launch(headless=True, executable_path=shell, args=["--mute-audio"])


def check_lesson(page):
    """Exercise the actual interpolator, notes, wrist and finger positions and loop clock."""
    return page.evaluate("""() => {
  if (!(notes.length===76 && poses.byteLength===3001*42*3*2)) throw Error("incomplete score");
  let tests=0,wraps=0,worst=0,endpoints=0;
  const check=(c,m)=>{if(!c)throw Error(m)};
  const white=[0,2,4,5,7,9,11],unit=p=>7*Math.floor(p/12)+white.indexOf(p%12);
  function sample(t){
    for(let side=0;side<2;side++){
      const h=handAt(t,side),part=side?"R":"L";
      check(Number.isFinite(h.wrist.x+h.wrist.y+h.wrist.lift),"bad wrist");
      for(let i=0;i<5;i++){
        const {active,pts}=h.fingers[i],tip=pts[3];
        const evt=notes.find(e=>e[3]===part&&e[4]===i+1&&e[0]<=t&&t<e[1]);
        check(active===evt,"false finger "+t);
        check(pts.every(p=>isFinite(p.x+p.y+p.lift)),"bad joint");
        if(evt){
          const x=(unit(evt[2])-unit(43)+.5)*kw;
          check(Math.abs(tip.x-x)<.0001 && tip.y>keyY+.48*(height-keyY)&&tip.y<height,"miss at "+t+" "+evt);
          if(t===evt[0])endpoints++;
          worst=Math.max(worst,Math.abs(tip.x-x));
        }
        tests++
      }
    }
  }
  check(document.documentElement.scrollWidth<=innerWidth+1,"overflow");
  const old=ac;ac={currentTime:0};playing=true;start=0;
  for(speed of [.5,.75,1]){
    loop=-1;offset=0;
    for(let i=0;i<=25*120/speed;i++){
      ac.currentTime=i/120;sample(position())
    }
    for(let n of notes){ac.currentTime=n[0]/speed;sample(position()); ac.currentTime=n[1]/speed;sample(position())}
    for(loop=0;loop<20;loop++){
      offset=loop*bar;
      for(let k of [1,2,10]){
        for(let delta of [-1/120,0,1/120]){
          ac.currentTime=(k*bar+delta)/speed;
          const expected=offset+(delta<0?bar+delta:delta);
          check(Math.abs(position()-expected)<1e-8,"wrap "+[speed,loop,k,delta,position()]);
          sample(position());wraps++
        }
      }
    }
  }
  playing=false;loop=-1;offset=0;speed=1;ac=old;draw();return {tests,wraps,worst,endpoints}
  }""")


def run(browser, paths, proof):
    proof.mkdir(parents=True, exist_ok=True)
    for i, (width, height) in enumerate(SIZES):
        page = browser.new_page(viewport={"width": width, "height": height})
        faults = []
        page.on("pageerror", lambda error: faults.append(str(error)))
        page.goto(paths[i % len(paths)].as_uri())
        assert page.evaluate("typeof handAt === 'function' && kw > 0")
        assert not faults, faults
        page.evaluate("seek(10.375)")
        canvas = page.locator("canvas")
        canvas.screenshot(path=proof / f"after{i}.png")
        page.locator("#hands").click()
        canvas.screenshot(path=proof / f"without{i}.png")
        page.locator("#hands").click()
        page.locator("#digits").click()
        page.locator("#digits").click()
        result = check_lesson(page)
        page.locator("#rate").select_option(".75")
        page.locator("#next").click()
        page.locator("#loop").click()
        page.locator("#play").click()
        for _ in range(60):
            page.wait_for_timeout(100)
            if page.evaluate("playing && position() > 1.27"):
                break
        assert page.evaluate("playing && position() > 1.25"), page.locator("#message").inner_text()
        page.locator("#play").click()
        assert not page.evaluate("playing")
        assert not faults, faults
        print(width, height, result, flush=True)
        page.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web-only", action="store_true")
    parser.add_argument("proof_dir", type=Path)
    parser.add_argument("ios", nargs="?", type=Path)
    parser.add_argument("android", nargs="?", type=Path)
    args = parser.parse_args()
    paths = [WEB]
    if args.ios and args.android:
        paths.extend([args.ios.resolve() / "Simple MIDI Learner/Resources/PianoStudy.html",
                      args.android.resolve() / "app/src/main/assets/PianoStudy.html"])
    elif args.ios or args.android or not args.web_only:
        parser.error("use --web-only PROOF_DIR or PROOF_DIR IOS_ROOT ANDROID_ROOT")
    canonical = WEB.read_bytes()
    print(f"piano-practice/index.html SHA-256 {hashlib.sha256(canonical).hexdigest()}", flush=True)
    for path in paths[1:]:
        if path.read_bytes() != canonical:
            raise AssertionError(f"Lesson differs from the web page at {path}")
    with sync_playwright() as pw:
        browser = muted_browser(pw)
        run(browser, paths, args.proof_dir)
        browser.close()


if __name__ == "__main__":
    main()
