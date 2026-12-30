"""Check the loop editor in a real browser. Run by check_editor.sh, inside the Playwright container.

    check_editor.py [chromium|firefox]...

It uses the server, users and tracks made by setup.py, and removes the loops it creates. Settings: WEB_DIR, to serve the
web files of this folder instead of those of the installed plugin, and SCREENSHOTS, a folder for pictures.
"""

import json
import os
import sys
import traceback
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

E2E = os.environ.get("E2E_DIR", "/e2e")
URL = "http://localhost:8096"
WEB_DIR = os.environ.get("WEB_DIR")
SCREENSHOTS = os.environ.get("SCREENSHOTS")
ENV = dict(line.strip().split("=", 1) for line in open(f"{E2E}/e2e.env", encoding="utf-8") if "=" in line)
RATE = 44100
M4A = ("SUGGESTED", "NOTHING")

failures = []


def check(what, ok, detail=""):
    print(("  ok    " if ok else "  FAIL  ") + what + ("" if ok else f"   {detail}"), flush=True)
    if not ok:
        failures.append(what)


def equal(what, value, expected):
    check(what, value == expected, f"got {value!r}, expected {expected!r}")


# ---------------------------------------------------------------- server

def call(method, path, body=None, token=None):
    authorization = 'MediaBrowser Client="e2e", Device="e2e", DeviceId="e2e-check-editor", Version="1"'
    if token:
        authorization += f', Token="{token}"'
    request = urllib.request.Request(URL + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": authorization, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        content = response.read()
        return json.loads(content) if content else None


def token_of(user):
    return call("POST", "/Users/AuthenticateByName", {"Username": ENV[f"E2E_{user}"], "Pw": ENV[f"E2E_{user}_PASSWORD"]})["AccessToken"]


def loops_of(track):
    return call("GET", f"/MusicExtender/Items/{ENV['ITEM_' + track]}/Loops", token=ADMIN)["Loops"]


def clean():
    """Removes everything saved in Jellyfin on the test tracks."""
    for key, item in ENV.items():
        if key.startswith("ITEM_"):
            for loop in call("GET", f"/MusicExtender/Items/{item}/Loops", token=ADMIN)["Loops"]:
                if loop["Origin"] == "database":
                    call("DELETE", f"/MusicExtender/Items/{item}/Loops/{loop['Id']}", token=ADMIN)


# ---------------------------------------------------------------- browser

# Gives access to the editor, and records the sound it sends to the speakers.
PROBE = """
(() => {
  let value;
  Object.defineProperty(window, 'MusicExtenderEditor', { configurable: true, get: () => value, set: (v) => {
    const open = v.open;
    v.open = (host) => (window.editor = open(host));
    value = v;
  } });
  const connect = AudioNode.prototype.connect;
  AudioNode.prototype.connect = function (to, ...rest) {
    const context = this.context;
    if (window.recording && to === context.destination && context instanceof AudioContext) {
      const tap = context.createScriptProcessor(4096, 2, 2);
      tap.onaudioprocess = (e) => window.recording && window.recording.push(e.inputBuffer.getChannelData(0).slice());
      connect.call(this, tap);
      connect.call(tap, context.destination);
    }
    return connect.call(this, to, ...rest);
  };
})();
"""


class Page:
    def __init__(self, browser, user, **options):
        settings = {"viewport": {"width": 1440, "height": 900}, "locale": "en-US", "accept_downloads": True, **options}
        self.context = browser.new_context(**settings)
        self.context.add_init_script(PROBE)
        self.errors = []
        self.browser_name = browser.browser_type.name
        if WEB_DIR:
            self.context.route("**/MusicExtender/client.js*", self.serve)
            self.context.route("**/MusicExtender/Assets/**", self.serve)
        self.page = self.context.new_page()
        # An error in a blob: script is one of the HLS player of Jellyfin.
        self.page.on("pageerror", lambda e: None if "blob:" in str(e) else self.errors.append(str(e)))
        self.page.on("console", lambda m: self.errors.append(m.text) if "[MusicExtender]" in m.text else None)
        self.sign_in(user)

    @staticmethod
    def serve(route):
        name = route.request.url.split("?")[0].split("/MusicExtender/")[1].replace("Assets/", "")
        route.fulfill(path=f"{WEB_DIR}/{name}", content_type="text/css" if name.endswith(".css") else "application/javascript")

    def sign_in(self, user):
        page = self.page
        page.goto(URL + "/web/")
        page.wait_for_selector("#txtManualName, .btnManual", timeout=60000)
        if not page.locator("#txtManualName").is_visible():
            page.locator(".btnManual").click()
        page.fill("#txtManualName", ENV[f"E2E_{user}"])
        page.fill("#txtManualPassword", ENV[f"E2E_{user}_PASSWORD"])
        page.press("#txtManualPassword", "Enter")
        page.wait_for_function("() => window.ApiClient && ApiClient.accessToken && ApiClient.accessToken() && location.hash.includes('home')", timeout=60000)
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(1200)

    def play(self, track):
        item = ENV["ITEM_" + track]
        if track in M4A and self.browser_name == "chromium":
            # Jellyfin sends ALAC as AAC, which this build of Chromium cannot play (Chrome can): play the same
            # track in FLAC in the same player, and report it as Jellyfin would.
            self.run("""async id => {
              const audio = document.querySelector('audio.mediaPlayerAudio');
              const url = ApiClient.getUrl(`Audio/${id}/stream.flac`, { audioCodec: 'flac', playSessionId: 'check-' + Date.now() });
              const headers = {};
              ApiClient.setRequestHeaders(headers);
              audio.src = URL.createObjectURL(await (await fetch(url, { headers })).blob());
              await audio.play();
              ApiClient.reportPlaybackStart({ ItemId: id });
              ApiClient.reportPlaybackProgress = () => Promise.resolve();
            }""", item)
            self.page.wait_for_function("id => MusicExtender.state().itemId === id", arg=item)
            self.page.wait_for_timeout(1000)
            return

        self.page.goto(f"{URL}/web/#/details?id={item}")
        self.page.wait_for_timeout(1500)
        self.page.locator(".page:not(.hide) .mainDetailButtons .btnPlay:visible").first.click(timeout=15000)
        self.page.wait_for_function(
            "id => { const a = document.querySelector('audio.mediaPlayerAudio'); return a && a.currentTime > .2 && MusicExtender.state().itemId === id; }",
            arg=item, timeout=30000)

    def open_list(self):
        self.page.locator(".musicExtenderButton:visible").first.click()
        self.page.locator(".musicExtenderCustomize").click()
        self.page.wait_for_selector(".mxeRow, .mxeEmpty h4", timeout=15000)

    def open_loop(self, name):
        self.page.locator(".mxeOpen", has_text=name).first.click()
        self.wait_ready()

    def wait_ready(self):
        self.page.wait_for_function("() => editor.view === 'edit' && editor.sound && editor.sound.state === 'ready'", timeout=60000)
        self.page.wait_for_timeout(150)

    def run(self, script, arg=None):
        return self.page.evaluate(script, arg)

    def draft(self):
        return tuple(self.run("() => [editor.draft.start, editor.draft.end]"))

    def marker(self, which):
        box = self.page.locator(f".mxeLane-{which} .mxeMarker").bounding_box()
        return box["x"] + box["width"] / 2, box["y"] + box["height"] * 0.6

    def drag(self, which, dx, hold=0):
        """Drags a marker by a number of pixels, and keeps it there for some milliseconds."""
        x, y = self.marker(which)
        mouse = self.page.mouse
        mouse.move(x, y)
        mouse.down()
        mouse.move(x + dx / 2, y, steps=4)
        mouse.move(x + dx, y, steps=4)
        self.page.wait_for_timeout(hold)
        mouse.up()
        self.page.wait_for_timeout(350)

    def double_click(self, locator, gap):
        """Presses twice at the same place, with some milliseconds between, whatever takes the place of the element."""
        box = locator.bounding_box()
        mouse = self.page.mouse
        mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        for count in (1, 2):
            mouse.down(click_count=count)
            mouse.up(click_count=count)
            self.page.wait_for_timeout(gap)

    def undo_all(self):
        self.run("() => { while (editor.moves.length) editor.undo(); }")

    def say_is(self, message):
        """Waits for a message, then removes it, since the next one can be the same."""
        self.page.wait_for_function("text => document.querySelector('.mxeMessage').textContent === text", arg=message)
        self.run("() => editor.say('')")

    def choose_file(self, content):
        with self.page.expect_file_chooser() as chooser:
            self.page.get_by_role("button", name="Import").click()
        chooser.value.set_files({"name": "x.json", "mimeType": "application/json", "buffer": content.encode()})
        self.page.wait_for_timeout(250)

    def reopen(self):
        """Closes the dialog, forgets what was saved, and opens the list again."""
        self.page.locator(".mxeHeader").get_by_label("Close").click()
        self.page.wait_for_selector(".mxeDialog", state="detached")
        self.page.wait_for_timeout(300)
        clean()
        self.open_list()

    def shot(self, name):
        if SCREENSHOTS:
            self.page.screenshot(path=f"{SCREENSHOTS}/{self.browser_name}/{name}.png")

    def message(self):
        return self.page.locator(".mxeMessage").inner_text()

    def media(self, what):
        return self.run("what => document.querySelector('audio.mediaPlayerAudio')[what]", what)

    def close(self):
        equal("no error in the page", self.errors, [])
        self.context.close()


# ---------------------------------------------------------------- the sound

def check_decoding(p):
    print("- the FLAC sent by Jellyfin has the samples decoded by ffmpeg")
    p.page.route("**/reference/*", lambda route: route.fulfill(path=f"{E2E}/reference/" + route.request.url.split("/reference/")[1]))
    script = """async ([track, url]) => {
      const context = new AudioContext({ sampleRate: track.SampleRate });
      const { buffer, exact } = await MusicExtenderEditorAudio.load({ client: ApiClient, itemId: track.ItemId, samples: track.TotalSamples,
        context, signal: new AbortController().signal, onProgress: () => {} });
      const reference = new Float32Array(await (await fetch(url)).arrayBuffer());
      const count = buffer.numberOfChannels;
      let far = 0;
      for (let c = 0; c < count; c++) {
        const samples = buffer.getChannelData(c);
        for (let i = 0; i < buffer.length; i++) {
          // MP3 can go past the maximum level, where FLAC stops.
          far += Math.abs(samples[i] - Math.max(-1, Math.min(1, reference[i * count + c]))) > 1 / 32000;
        }
      }
      context.close();
      return { exact, length: buffer.length, expected: reference.length / count, far };
    }"""
    for name in ("CLICK", "STATUSES", "SUGGESTED", "TAGS"):
        track = call("GET", f"/MusicExtender/Items/{ENV['ITEM_' + name]}/Loops", token=ADMIN)
        result = p.run(script, [track, f"{URL}/reference/{name}.f32"])
        check(f"{name}: {result['length']} samples", result["exact"] and result["length"] == result["expected"] and result["far"] == 0, result)


def check_jump(p):
    print("- the jump is exact to the sample, for any position")
    result = p.run("""async () => {
      const core = MusicExtenderEditorCore;
      const out = { cases: 0, unevenTimes: 0, wrong: 0 };
      for (const rate of [44100, 48000]) {
        const total = rate * 20;
        const buffer = new AudioBuffer({ length: total, numberOfChannels: 1, sampleRate: rate });
        const noise = buffer.getChannelData(0);
        for (let i = 0; i < total; i++) noise[i] = Math.random() - .5;
        for (let k = 0; k < 30; k++) {
          const start = Math.floor(Math.random() * rate * 8);
          const end = start + rate + Math.floor(Math.random() * rate * 10);
          out.unevenTimes += end / rate * rate !== end;
          const plan = core.previewPlan('transition', { start, end }, { total, before: rate / 2, after: rate / 2 });
          const context = new OfflineAudioContext(1, plan.length + 2000, rate);
          const playing = MusicExtenderEditorAudio.Player.schedule(context, buffer, plan, .0137, 1);
          const heard = (await context.startRendering()).getChannelData(0);
          const first = Math.round(playing.when * rate);
          for (let i = 500; i < plan.length - 500; i++) out.wrong += Math.abs(heard[first + i] - noise[core.planPosition(plan, i)]) > 1e-6;
          out.cases++;
        }
      }
      return out;
    }""")
    check(f"{result['cases']} random loops, {result['unevenTimes']} of them at times without an exact value", result["wrong"] == 0, result)


def check_heard(p):
    """What the button really sends to the speakers, on the loop of click.flac."""
    print("- what is heard when pressing Transition")
    drawn = p.run("() => document.querySelector('.mxeLane-start canvas').toDataURL()")
    p.run("() => { window.recording = []; }")
    p.page.get_by_role("button", name="Transition").click()
    p.page.wait_for_function("() => editor.sound.player.playing")
    equal("the player is paused", p.media("paused"), True)
    p.page.wait_for_timeout(1000)
    check("the playhead moves in the lane of B", p.page.locator(".mxeLane-end .mxePlayhead").is_visible())
    p.shot("playing")
    p.page.wait_for_function("() => !editor.playing", timeout=15000)
    result = p.run("""() => {
      const parts = window.recording;
      window.recording = null;
      const heard = new Float32Array(parts.length * 4096);
      parts.forEach((part, i) => heard.set(part, i * 4096));
      const track = editor.sound.buffer.getChannelData(0);
      const { start, end } = editor.draft;
      const rate = editor.sound.buffer.sampleRate;
      // Finds the end of the loop in the recording, then compares one second on each side of the jump.
      const n = rate;
      for (let at = n; at < heard.length - n; at++) {
        if (Math.abs(heard[at - 1] - track[end - 1]) > 1e-4 || Math.abs(heard[at - 500] - track[end - 500]) > 1e-4) continue;
        let wrong = 0;
        for (let i = 1; i <= n && wrong < 5; i++) wrong += Math.abs(heard[at - i] - track[end - i]) > 1e-4;
        for (let i = 0; i < n && wrong < 5; i++) wrong += Math.abs(heard[at + i] - track[start + i]) > 1e-4;
        if (wrong === 0) return { found: true, recorded: heard.length / rate };
      }
      return { found: false, recorded: heard.length / rate, peak: heard.reduce((m, v) => Math.max(m, Math.abs(v)), 0) };
    }""")
    check("the second before B is followed by the second after A, without a missing sample", result["found"], result)
    equal("the player stays paused after the test", p.media("paused"), True)
    # Firefox empties the arrays of a buffer once played.
    p.run("() => editor.setSpan(editor.span * 2)")
    p.run("() => editor.setSpan(editor.span / 2)")
    check("the waveform is still drawn", p.run("() => document.querySelector('.mxeLane-start canvas').toDataURL()") == drawn)


def check_volume(p):
    print("- the volume of the player")
    page = p.page
    # How loud the preview is, compared with the track: what is recorded holds exact copies of its samples, but for the volume.
    level = """async () => {
      window.recording = [];
      editor.listen('from', editor.draft, editor.draft.id, 10 * 44100);
      while (window.recording.length < 12) await new Promise(done => setTimeout(done, 20));
      const peak = samples => samples.reduce((most, v) => Math.max(most, Math.abs(v)), 0);
      return peak(window.recording.slice(4, 12).flatMap(part => Array.from(part))) / editor.sound.summary.peak;
    }"""
    p.run("() => { const a = document.querySelector('audio.mediaPlayerAudio'); window.volume = a.volume; a.volume = .2; }")
    heard = p.run(level)
    check("a preview is as loud as the player", abs(heard - 0.2) < 0.01, heard)
    p.run("() => { document.querySelector('audio.mediaPlayerAudio').volume = .05; }")
    page.wait_for_timeout(200)
    gain = p.run("() => editor.sound.player.current.output.gain.value")
    check("and follows it", abs(gain - 0.05) < 0.001, gain)
    p.run("() => { editor.stop(); document.querySelector('audio.mediaPlayerAudio').muted = true; }")
    equal("a muted player gives a muted preview", p.run(level), 0)
    p.run("() => { window.recording = null; editor.stop(); const a = document.querySelector('audio.mediaPlayerAudio'); a.muted = false; a.volume = window.volume; }")


# ---------------------------------------------------------------- the editor

def check_list(p):
    print("- the list")
    p.play("STATUSES")
    p.open_list()
    page = p.page
    equal("loops are grouped by status", page.locator(".mxeGroup h4").all_inner_texts(), ["Suggestions", "Rejected"])
    equal("the tick is on the default loop", page.locator(".mxeTicked").count(), 1)
    active = next(l for l in loops_of("STATUSES") if l["IsDefault"])
    equal("which is the one the player uses", p.run("() => MusicExtender.state().loop.id"), active["Id"])
    check("in the row marked as active", page.locator(".mxeRow.mxeActive .mxeScore").inner_text() == "98%")
    check("a rejected loop cannot be ticked", page.locator(".mxe-rejected .mxeTick").is_disabled())
    equal("the track goes on meanwhile", p.media("paused"), False)
    p.shot("list")

    page.locator(".mxe-suggested .mxePlay").click()
    page.wait_for_function("() => editor.sound && editor.sound.player && editor.sound.player.playing", timeout=60000)
    check("a transition can be heard from the list", page.locator(".mxePlayingRow .mxePlayhead").is_visible())
    page.locator(".mxe-suggested .mxePlay").click()
    equal("and stopped", p.run("() => editor.sound.player.playing"), False)

    page.locator(".mxeRow", has_text="By hand").locator(".mxeTick").click()
    page.wait_for_function("() => document.querySelector('.mxeActive .mxeName').textContent === 'By hand'")
    equal("ticking another loop changes the one the player uses", p.run("() => MusicExtender.state().loop.id"), "by-hand")
    equal("and tells it", p.message(), "By hand is now the one used")
    page.keyboard.press("Escape")
    page.wait_for_selector(".mxeDialog", state="detached")
    page.wait_for_timeout(300)
    equal("closing resumes the player, which the editor had paused", p.media("paused"), False)
    clean()


def check_moving(p):
    print("- moving the markers")
    page = p.page
    p.play("CLICK")
    p.open_list()
    p.open_loop("Loop 1")
    start, end = p.draft()
    equal("the loop of the file", (start, end), (8 * RATE, 40 * RATE))
    equal("its length in beats", page.locator(".mxeInfo").inner_text().replace("\n", " "), "Length 0:32.000 64 beats")
    p.shot("editor")
    width = page.locator(".mxeLane-start .mxeLaneView").bounding_box()["width"]
    per_pixel = 6 * RATE / width
    centre = page.locator(".mxeLane-start .mxeLaneView").bounding_box()
    check("the marker is in the middle of its lane", abs(p.marker("start")[0] - centre["x"] - width / 2) < 2)

    p.drag("start", 100)
    moved = p.draft()
    check("dragging A by 100 pixels", abs(moved[0] - start - 100 * per_pixel) < per_pixel * 2 and moved[1] == end, moved)
    check("then its lane follows it", abs(p.marker("start")[0] - centre["x"] - width / 2) < 2)
    page.keyboard.press("Control+z")
    equal("undone with Ctrl+Z", p.draft(), (start, end))

    page.get_by_role("button", name="Magnet").click()
    p.drag("start", 130)
    equal("with the magnet, on a beat", p.draft(), (start + RATE // 2 * 2 if 130 * per_pixel > 0.75 * RATE else start + RATE // 2, end))
    p.run("() => editor.undo()")
    page.get_by_role("button", name="Lock").click()
    p.drag("end", -90)
    moved = p.draft()
    equal("with the lock, both move and the length stays", (moved[1] - moved[0], moved[1] % (RATE // 2), moved != (start, end)), (32 * RATE, 0, True))
    p.shot("magnet-lock")
    p.run("() => editor.undo()")

    field = page.get_by_label("Time of A")
    field.fill("0:08,1234")
    field.press("Enter")
    equal("a typed time is not snapped, and moves both when locked", p.draft(), (round(8.1234 * RATE), round(8.1234 * RATE) + 32 * RATE))
    equal("the field shows it to the millisecond", field.input_value(), "0:08.123")
    page.get_by_label("Time of B").focus()
    equal("leaving a field untouched changes nothing", p.draft()[0], round(8.1234 * RATE))
    p.run("() => editor.undo()")
    page.get_by_role("button", name="Lock").click()
    page.get_by_role("button", name="Magnet").click()

    for text, error in (("abc", "Write a time such as 1:23.456"), ("0:39.5", "Between 0:00.000 and 0:39.000")):
        field.fill(text)
        field.press("Enter")
        equal(f"'{text}' is refused", (page.locator("#mxeDetail-start").inner_text(), p.draft()), (error, (start, end)))
    p.shot("bad-time")
    field.press("Escape")
    equal("Escape in a field forgets what was typed", (field.input_value(), page.locator(".mxeDialog").count()), ("0:08.000", 1))
    field.fill("0:09.5")
    page.get_by_role("button", name="1 ms later").first.click()
    equal("a button takes the typed time first", p.draft()[0], round(9.5 * RATE) + 44)
    p.run("() => { while (editor.moves.length) editor.undo(); }")

    page.locator(".mxeLane-start .mxeMarker").focus()
    for keys, expected in ((["ArrowRight"], 44), (["Shift+ArrowLeft"], 44 - 441), (["Alt+ArrowRight"], 44 - 441 + 1), (["PageUp"], RATE // 2)):
        for key in keys:
            page.keyboard.press(key)
        equal(f"key {keys[0]}", p.draft()[0] - start, expected if keys[0] != "PageUp" else 0)
    page.keyboard.press("PageDown")
    equal("key PageDown goes to the previous beat", p.draft()[0], start - RATE // 2)
    p.run("() => { while (editor.moves.length) editor.undo(); }")
    equal("everything can be undone", (p.draft(), p.run("() => editor.changed()")), ((start, end), False))

    page.get_by_role("button", name="Magnet").click()
    p.drag("start", 8)
    p.drag("start", -9)
    equal("a drag that ends on the same beat leaves nothing to undo", (p.draft(), page.locator(".mxeUndo").is_disabled()), ((start, end), True))
    page.get_by_role("button", name="Magnet").click()
    p.run("() => editor.moveTo('end', 9.2 * 44100)")
    page.get_by_role("button", name="Next beat").first.click()
    equal("a beat too close to B is out of reach", p.draft()[0], start)
    p.run("() => { editor.moveTo('end', 59.7 * 44100); editor.locked = true; }")
    page.get_by_role("button", name="Next beat").first.click()
    equal("and one that would push B out of the track", p.draft()[0], start)
    p.run("() => { editor.locked = false; }")
    p.undo_all()


def check_typing(p):
    print("- typing both positions")
    page = p.page
    first, last = page.get_by_label("Time of A"), page.get_by_label("Time of B")
    first.fill("0:45")
    first.press("Tab")
    equal("A after B is refused", (page.locator("#mxeDetail-start").inner_text(), p.draft()[0]), ("Between 0:00.000 and 0:39.000", 8 * RATE))
    last.fill("0:55")
    last.press("Enter")
    equal("then taken once B allows it", (p.draft(), first.input_value()), ((45 * RATE, 55 * RATE), "0:45.000"))
    p.run("() => { while (editor.moves.length) editor.undo(); }")

    p.run("() => editor.moveTo('end', 1764030)")
    first.fill("0:39.001")
    first.press("Enter")
    equal("a limit is accepted as it is shown", p.draft()[0], 1764030 - RATE)
    p.run("() => { while (editor.moves.length) editor.undo(); }")

    page.get_by_label("Name of the loop").fill("Named")
    last.fill("abc")
    page.get_by_role("button", name="Update").click()
    page.wait_for_timeout(300)
    equal("nothing is saved while a time is wrong", (loops_of("CLICK")[0].get("Name"), p.run("() => document.activeElement === editor.fields.end.time")),
          (None, True))
    last.press("Escape")
    page.get_by_label("Name of the loop").fill("")
    equal("back to the loop of the file", (p.draft(), p.run("() => editor.changed()")), ((8 * RATE, 40 * RATE), False))
    page.locator(".mxeLane-start .mxeMarker").focus()

    # The decoded track can be longer than what Jellyfin knows, up to which the server accepts a loop.
    p.run("() => { editor.track.TotalSamples -= 44100; }")
    last.fill("0:59.9")
    last.press("Enter")
    equal("B stays where the server accepts it", page.locator("#mxeDetail-end").inner_text(), "Between 0:09.000 and 0:59.100")
    last.fill("0:59.1")
    last.press("Enter")
    equal("up to its limit", p.draft()[1], round(59.1 * RATE))
    p.run("() => { editor.track.TotalSamples += 44100; }")
    p.undo_all()


def check_layout(p):
    print("- smaller windows")
    for width, height in ((1366, 768), (1366, 740), (1280, 720), (1366, 650), (900, 600), (1366, 540), (860, 700), (780, 360)):
        p.page.set_viewport_size({"width": width, "height": height})
        p.page.wait_for_timeout(150)
        cut = p.run("""() => [...document.querySelectorAll('.mxeLane')].flatMap(lane => {
          const outer = lane.getBoundingClientRect();
          return [...lane.querySelectorAll('.mxeLaneHead > *, .mxeLaneView')].filter(e => {
            const r = e.getBoundingClientRect(); return r.height > 0 && (r.top < outer.top - 1 || r.bottom > outer.bottom + 1); });
        }).map(e => e.className)""")
        equal(f"{width}x{height}: nothing of the lanes is cut", cut, [])
        p.shot(f"window-{width}x{height}")
    p.page.set_viewport_size({"width": 1440, "height": 900})
    p.page.wait_for_timeout(150)


def check_clicked_buttons(p):
    print("- the space bar after a click on a button")
    page = p.page
    for name, change in (("1 ms later", 44), ("Next beat", RATE // 2 - 44), ("Magnet", 0), ("Zoom in", 0)):
        before = p.draft()[0]
        button = page.get_by_role("button", name=name).first
        button.click()
        state = p.run("() => [editor.draft.start, editor.magnet, editor.span]")
        page.keyboard.press(" ")
        page.wait_for_function("() => editor.sound.player.playing")
        equal(f"'{name}' is not pressed again, the transition plays", (p.run("() => [editor.draft.start, editor.magnet, editor.span, editor.playing.kind]"), state[0]),
              (state + ["transition"], before + change))
        page.keyboard.press(" ")
        equal("then stops", p.run("() => [editor.playing, editor.draft.start, editor.magnet, editor.span]"), [None] + state)
    page.get_by_role("button", name="Undo").click()
    page.keyboard.press(" ")
    equal("'Undo' neither", (p.run("() => editor.moves.length"), p.run("() => editor.playing.kind")), (1, "transition"))
    page.keyboard.press(" ")
    page.get_by_role("button", name="Magnet").click()
    page.locator(".mxeZoom").click()
    p.undo_all()


def check_double_clicks(p):
    print("- double clicks")
    page = p.page
    p.reopen()
    for gap in (120, 200):
        p.double_click(page.locator(".mxeOpen").nth(1), gap)
        p.wait_ready()
        equal(f"{gap} ms: a row opens the editor, and nothing more", p.run("() => [editor.view, editor.playing]"), ["edit", None])
        page.get_by_label("Back to the list").click()
        page.wait_for_selector(".mxeListing")

        p.open_loop("Loop 1")
        p.double_click(page.get_by_role("button", name="Save as a copy"), gap)
        page.wait_for_timeout(500)
        equal(f"{gap} ms: one copy", [l.get("Name") for l in loops_of("CLICK")], [None, None, "Loop 1 (copy)"])
        p.reopen()

        p.open_loop("Loop 1")
        page.get_by_role("button", name="Reject").click()
        page.wait_for_selector(".mxe-rejected")
        p.open_loop("Loop 1")
        p.double_click(page.get_by_role("button", name="Restore"), gap)
        page.wait_for_timeout(500)
        equal(f"{gap} ms: a loop restored stays so", (p.message(), loops_of("CLICK")[0]["Status"]), ("Loop restored", "accepted"))
        p.reopen()
    page.keyboard.press("Escape")
    page.wait_for_selector(".mxeDialog", state="detached")
    page.wait_for_timeout(300)
    page.locator(".musicExtenderButton:visible").first.click()
    p.double_click(page.locator(".musicExtenderCustomize"), 150)
    page.wait_for_timeout(500)
    equal("on 'Customize…', the dialog opens and stays", p.run("() => !editor.closed && editor.view"), "list")
    p.open_loop("Loop 1")
    start = p.draft()[0]
    p.double_click(page.get_by_role("button", name="1 ms later").first, 80)
    equal("both clicks count on the buttons that move a marker", p.draft()[0], start + 88)
    p.undo_all()


def check_view(p):
    print("- zoom and scrolling")
    page = p.page
    zoom = page.locator(".mxeZoom")
    page.keyboard.press("+")
    equal("key +", zoom.inner_text(), "3 s")
    page.get_by_role("button", name="Zoom in").click()
    equal("button", zoom.inner_text(), "1.5 s")
    x, y = p.marker("end")
    page.mouse.move(x - 200, y)
    page.keyboard.down("Control")
    for _ in range(12):
        page.mouse.wheel(0, -120)
    page.keyboard.up("Control")
    page.wait_for_timeout(100)
    span = p.run("() => editor.span / 44100")
    check("Ctrl + wheel, to the samples", 0.009 < span < 0.03, span)
    p.shot("samples")
    zoom.click()
    equal("back to the default zoom", zoom.inner_text(), "6 s")

    before = p.run("() => editor.centre.start")
    page.mouse.move(*p.marker("start"))
    page.mouse.wheel(150, 0)
    page.wait_for_timeout(100)
    check("a horizontal wheel scrolls one lane", p.run("() => editor.centre.start") > before and p.run("() => editor.centre.end") == 40 * RATE)
    check("a button brings the marker back", page.locator(".mxeLane-start .mxeCentre").is_visible())
    page.locator(".mxeLane-start .mxeCentre").click()
    page.wait_for_timeout(400)
    equal("to the middle", p.run("() => editor.centre.start"), before)

    box = page.locator(".mxeLane-end .mxeLaneView").bounding_box()
    p.drag("end", box["width"] / 2 - 10, hold=1500)
    end = p.draft()[1]
    check("a marker held at the edge scrolls the lane", end > 43.5 * RATE, end / RATE)
    p.drag("end", box["width"] / 2 + 100, hold=9000)
    equal("up to the end of the track, not further", p.draft()[1], 60 * RATE)
    check("where the marker is still in the middle", abs(p.marker("end")[0] - box["x"] - box["width"] / 2) < 2)
    p.shot("end-of-track")
    p.run("() => { while (editor.moves.length) editor.undo(); }")


def check_listening(p):
    print("- listening")
    page = p.page
    for name, first in (("Around A", 5), ("Around B", 37)):
        page.get_by_role("button", name=name).click()
        page.wait_for_function("() => editor.sound.player.playing")
        plan = p.run("() => { const c = editor.sound.player.current.plan; return [c.from / 44100, c.length / 44100, c.loopEnd]; }")
        equal(name, plan, [first, 6, None])
        page.get_by_role("button", name=name).click()
        equal("pressed again, it stops", p.run("() => editor.sound.player.playing"), False)

    page.get_by_role("button", name="Loop", exact=True).click()
    page.wait_for_timeout(3900)
    position = p.run("() => editor.sound.player.position() / 44100")
    check("the loop goes back to A and goes on", 8 < position < 10, position)
    page.locator(".mxeLane-start .mxeMarker").focus()
    page.keyboard.press("Shift+ArrowRight")
    page.wait_for_timeout(450)
    position = p.run("() => editor.sound.player.position() / 44100")
    check("moving a marker starts again before the jump", 36.9 < position < 38, position)
    page.keyboard.press(" ")
    equal("the space bar stops", p.run("() => editor.sound.player.playing"), False)

    page.locator(".mxeLane-end .mxeLaneView").click(position={"x": 40, "y": 60})
    page.wait_for_function("() => editor.sound.player.playing")
    start = p.run("() => editor.sound.player.current.plan.from / 44100")
    check("a click on the waveform plays from there", 37 < start < 37.6, start)
    page.keyboard.press(" ")
    equal("the space bar stops, without pressing the last button", (p.run("() => editor.playing"), p.media("paused")), (None, True))
    page.keyboard.press(" ")
    page.wait_for_function("() => editor.sound.player.playing")
    equal("then plays the transition", p.run("() => editor.playing.kind"), "transition")
    p.run("() => document.querySelector('audio.mediaPlayerAudio').play()")
    page.wait_for_timeout(200)
    equal("starting the player from elsewhere stops the editor", p.run("() => editor.playing"), None)
    p.run("() => { document.querySelector('audio.mediaPlayerAudio').pause(); while (editor.moves.length) editor.undo(); }")


def check_saving(p):
    print("- saving")
    page = p.page
    save = page.get_by_role("button", name="Update")
    equal("nothing to update at first", save.is_disabled(), True)
    p.run("() => MusicExtender.setTarget(5)")
    played = p.run("() => MusicExtender.state().played")
    page.get_by_label("Time of B").fill("0:32")
    page.get_by_label("Time of B").press("Enter")
    page.keyboard.press("Escape")
    equal("leaving asks first", page.locator(".mxeQuestion h3").inner_text(), "Leave without saving?")
    page.wait_for_timeout(400)
    p.shot("unsaved")
    page.keyboard.press("Escape")
    equal("Escape goes on editing", (page.locator(".mxeQuestion").count(), p.draft()[1]), (0, 32 * RATE))
    save.click()
    p.say_is("Loop updated")
    loop = next(l for l in loops_of("CLICK") if l["IsDefault"])
    equal("saved on the server, under the same id", (loop["End"], loop["Origin"], loop["OverridesFile"], loop["Source"]), (32 * RATE, "database", True, "manual"))
    state = p.run("() => MusicExtender.state()")
    check("the player uses it at once, and goes on counting", state["loop"]["end"] == 32 and state["played"] >= played > 0, state)
    equal("nothing left to save", (save.is_disabled(), p.run("() => editor.changed()")), (True, False))

    page.get_by_label("Name of the loop").fill("Mine")
    page.get_by_label("Time of B").fill("24")
    page.get_by_role("button", name="Save as a copy").click()
    p.say_is("Copy saved. You are now editing the copy.")
    loops = loops_of("CLICK")
    copy = next(l for l in loops if l.get("Name") == "Mine")
    equal("a copy leaves the original as it was", (len(loops), copy["End"], copy["IsDefault"], loop in loops), (3, 24 * RATE, False, True))
    equal("the editor shows the copy", p.run("() => editor.draft.id"), copy["Id"])
    p.shot("copy")

    page.get_by_label("Use when extending").check()
    save.click()
    p.say_is("Loop updated")
    equal("it can be made the one in use", p.run("() => MusicExtender.state().loop.end"), 24)
    page.get_by_role("button", name="Delete").click()
    page.locator(".mxeQuestion").get_by_role("button", name="Delete").click()
    page.wait_for_selector(".mxeListing")
    equal("deleted", len(loops_of("CLICK")), 2)

    # The edited loop, rejected by mistake.
    p.open_loop("Loop 1")
    page.get_by_role("button", name="Reject").click()
    page.wait_for_selector(".mxe-rejected")
    p.open_loop("Loop 1")
    page.get_by_role("button", name="Restore").click()
    p.say_is("Loop restored")
    equal("restoring a rejected loop keeps its edits", (p.draft()[1], p.run("() => MusicExtender.state().loop.end")), (32 * RATE, 32))

    page.get_by_role("button", name="Undo the edits").click()
    equal("undoing the edits asks first", page.locator(".mxeQuestion h3").inner_text(), "Undo the edits of this loop?")
    p.shot("undo-edits")
    page.locator(".mxeQuestion").get_by_role("button", name="Cancel").click()
    equal("and can be cancelled", (p.draft()[1], len([l for l in loops_of("CLICK") if l["Origin"] == "database"])), (32 * RATE, 1))
    page.get_by_role("button", name="Undo the edits").click()
    page.locator(".mxeQuestion").get_by_role("button", name="Undo the edits").click()
    p.say_is("Loop restored")
    equal("the loop of the file is back", (p.draft()[1], p.run("() => MusicExtender.state().loop.end")), (40 * RATE, 40))

    page.get_by_role("button", name="Reject").click()
    page.wait_for_selector(".mxe-rejected")
    equal("a rejected loop is no longer played", p.run("() => MusicExtender.state().loop"), None)
    p.open_loop("Loop 1")
    page.get_by_role("button", name="Restore").click()
    p.say_is("Loop restored")
    equal("then restored", (p.run("() => MusicExtender.state().loop.end"), next(l for l in loops_of("CLICK") if l["IsDefault"])["Origin"]), (40, "file"))

    page.get_by_label("Back to the list").click()
    p.open_loop("Loop 2")
    page.get_by_role("button", name="Approve").click()
    p.say_is("Loop approved")
    equal("a suggestion is approved under its own id",
          sorted((l["Status"], l["IsDefault"]) for l in loops_of("CLICK")), [("accepted", False), ("accepted", True)])

    page.get_by_role("button", name="Reject").click()
    page.wait_for_selector(".mxe-rejected")
    p.open_loop("Loop 2")
    equal("saving a rejected loop tells that it will be played", save.count(), 0)
    page.get_by_role("button", name="Approve").click()
    p.say_is("Loop approved")
    equal("and approves it", [l["Status"] for l in loops_of("CLICK")], ["accepted", "accepted"])

    p.reopen()
    p.open_loop("Loop 2")
    page.get_by_role("button", name="Reject").click()
    page.wait_for_selector(".mxe-rejected")
    p.open_loop("Loop 2")
    page.get_by_role("button", name="Restore").click()
    p.say_is("Loop restored")
    equal("a rejected suggestion is a suggestion again", [l["Status"] for l in loops_of("CLICK")], ["accepted", "suggested"])
    clean()


def check_names(p):
    print("- names")
    page = p.page
    p.reopen()
    p.open_loop("Loop 1")
    name = page.get_by_label("Name of the loop")
    name.fill("Main theme")
    page.get_by_role("button", name="Update").click()
    p.say_is("Loop updated")
    name.fill("")
    page.locator(".mxeLane-start .mxeMarker").focus()
    equal("an erased name does not come back", (name.input_value(), name.get_attribute("placeholder")), ("", "Loop 1"))
    page.wait_for_timeout(500)  # not a double click
    page.get_by_role("button", name="Update").click()
    p.say_is("Loop updated")
    equal("and is erased", loops_of("CLICK")[0].get("Name"), None)

    # As read from a file: the server does not take such a name.
    p.reopen()
    long = "🎵" + "x" * 130
    p.run("name => { editor.track.Loops[1].Name = name; editor.showList(); }", long)
    page.locator(".mxe-suggested .mxeTick").click()
    page.wait_for_function("() => editor.track.Loops[1].Status === 'accepted'")
    equal("a loop with a long name can be approved", loops_of("CLICK")[1]["Name"], long[:99])
    reason = p.run("name => editor.request('PUT', 'Items/' + editor.host.itemId + '/Loops/x', { Name: name, Start: 0, End: 99999, XfadeMs: 0 }).catch(e => e.message)", long)
    check("a value refused by the server is explained", "Name" in reason and "100" in reason, reason)
    clean()


def check_short_loop(p):
    print("- a loop too short to be played")
    page = p.page
    call("PUT", f"/MusicExtender/Items/{ENV['ITEM_CLICK']}/Loops/short", {"Start": RATE, "End": RATE * 3 // 2, "IsDefault": True}, ADMIN)
    page.locator(".mxeHeader").get_by_label("Close").click()
    page.wait_for_selector(".mxeDialog", state="detached")
    page.wait_for_timeout(300)
    p.open_list()
    equal("the list tells it", (page.locator(".mxeShort").all_inner_texts(), p.run("() => MusicExtender.state().loop")),
          (["Shorter than one second: never played"], None))
    p.shot("too-short")
    p.open_loop("Loop 3")
    equal("and the editor", page.locator(".mxeChip").inner_text(), "Too short")
    p.reopen()
    p.open_loop("Loop 1")


def check_slow_server(p):
    print("- a slow server")
    page = p.page
    p.run("""() => {
      const send = window.fetch;
      window.restore = () => { window.fetch = send; };
      window.fetch = async (url, options) => {
        if (options && options.method === 'PUT') await new Promise(done => setTimeout(done, 1200));
        return send(url, options);
      };
    }""")

    def update():
        page.get_by_label("Time of B").fill("0:32")
        page.get_by_label("Time of B").press("Enter")
        page.get_by_role("button", name="Update").click()

    p.reopen()
    p.open_loop("Loop 1")
    update()
    page.locator(".mxeLane-end .mxeMarker").focus()
    page.keyboard.press("ArrowRight")
    p.say_is("Loop updated")
    equal("a move made while saving is kept, to be saved", (p.draft()[1], p.run("() => [editor.saved.end, editor.changed()]")), (32 * RATE + 44, [32 * RATE, True]))
    p.run("() => editor.undo()")

    p.reopen()
    p.open_loop("Loop 1")
    update()
    page.keyboard.press("Escape")
    page.get_by_role("button", name="Do not save").click()
    page.wait_for_function("() => !editor.busy")
    equal("leaving without waiting: the list shows what was saved", page.locator(".mxeActive .mxeTimes").inner_text(), "0:08.000 → 0:32.000")

    p.reopen()
    page.locator(".mxe-suggested .mxeTick").click()
    page.locator(".mxe-suggested .mxeOpen").click()
    equal("a loop does not open while another change is made", p.run("() => [editor.busy, editor.view]"), [True, "list"])
    page.wait_for_function("() => !editor.busy")
    equal("the change is made", (p.message(), page.locator(".mxe-suggested").count()), ("Loop 2 is now the one used", 0))
    p.run("() => window.restore()")

    p.reopen()
    p.open_loop("Loop 1")
    update()
    p.say_is("Loop updated")
    # The connection is lost just after the loop is deleted.
    p.run("""() => {
      const send = window.fetch;
      let deleted = false;
      window.fetch = async (url, options) => {
        const method = options && options.method || 'GET';
        if (deleted && method === 'GET') { window.fetch = send; throw new TypeError('lost'); }
        const answer = await send(url, options);
        deleted = deleted || method === 'DELETE';
        return answer;
      };
    }""")
    errors = len(p.errors)
    for message, end in (("The server does not answer.", 32), ("Loop restored", 40)):
        page.get_by_role("button", name="Undo the edits").click()
        page.locator(".mxeQuestion").get_by_role("button", name="Undo the edits").click()
        p.say_is(message)
        equal(f"connection lost after deleting: '{message}'", (p.draft()[1], p.run("() => MusicExtender.state().loop.end")), (end * RATE, end))
    equal("told in the console too, once", len(p.errors) - errors, 1)
    p.errors.pop()


def check_copy_while_playing(p):
    print("- saving a copy while listening")
    page = p.page
    page.get_by_role("button", name="Loop", exact=True).click()
    page.wait_for_function("() => editor.sound.player.playing")
    page.get_by_role("button", name="Save as a copy").click()
    p.say_is("Copy saved. You are now editing the copy.")
    page.get_by_role("button", name="Loop", exact=True).click()
    equal("the button still stops the sound", p.run("() => [editor.playing, editor.sound.player.playing]"), [None, False])
    clean()


def check_files(p):
    print("- export and import")
    page = p.page
    p.reopen()
    p.open_loop("Loop 1")
    with page.expect_download() as download:
        page.get_by_role("button", name="Export").click()
    equal("the name of the file", download.value.suggested_filename, "Click 120 BPM.loops.json")
    document = json.load(open(download.value.path(), encoding="utf-8"))
    equal("the document", (document["version"], document["sampleRate"], [(l["start"], l["end"]) for l in document["loops"]]),
          (1, RATE, [p.draft()]))

    choose = p.choose_file
    before = p.draft()
    choose(json.dumps({"loops": [{"name": "Other", "start": RATE, "end": RATE * 10, "xfadeMs": 800}]}))
    equal("everything is taken from the file", p.run("() => [editor.draft.start, editor.draft.name, editor.draft.xfadeMs]"), [RATE, "Other", 800])
    page.locator(".mxeLane-start .mxeMarker").focus()
    page.keyboard.press("Control+z")
    equal("and undone at once", (p.draft(), p.run("() => [editor.draft.name, editor.draft.xfadeMs, editor.changed()]"), page.get_by_label("Name of the loop").input_value()),
          (before, ["", 0, False], ""))
    choose(json.dumps({"loops": [{"start": RATE, "end": RATE * 3 // 2}]}))
    equal("a loop too short is refused", (p.message(), p.draft()), ("The loops of this file are shorter than one second: they would never be played.", before))

    choose(json.dumps({"version": 1, "sampleRate": 48000, "loops": [{"start": 48000 * 10, "end": 48000 * 20}]}))
    equal("another sample rate is converted", p.draft(), (10 * RATE, 20 * RATE))
    equal("and nothing is saved yet", (p.message(), p.run("() => editor.changed()")),
          ("Loop imported and converted from 48000 to 44100 Hz, not saved yet", True))
    choose("{}")
    equal("a wrong file is refused", (p.message(), p.draft()), ("There is no loop in this file.", (10 * RATE, 20 * RATE)))
    choose(json.dumps({"loops": [{"name": "One", "start": 0, "end": RATE * 5}, {"name": "Two", "start": RATE, "end": RATE * 9}]}))
    p.shot("import-choice")
    page.locator(".mxeQuestion").get_by_role("button", name="Two").click()
    equal("one is chosen among several", p.draft(), (RATE, 9 * RATE))

    page.get_by_label("Back to the list").click()
    page.get_by_role("button", name="Do not save").click()
    page.wait_for_selector(".mxeListing")
    choose(json.dumps(document))
    p.wait_ready()
    equal("from the list, it starts a new loop", (p.run("() => [editor.loop, editor.changed()]"), p.draft()[0]), ([None, True], document["loops"][0]["start"]))
    page.get_by_role("button", name="Save", exact=True).click()
    p.say_is("Loop saved")
    equal("which can be saved", len(loops_of("CLICK")), 3)
    clean()


def check_closing(p):
    print("- closing")
    page = p.page
    p.run("""() => {
      window.last = { context: editor.sound.context, canvases: Array.from(document.querySelectorAll('.mxeDialog canvas')), editor };
      const audio = document.querySelector('audio.mediaPlayerAudio');
      return audio.play();
    }""")
    address = p.run("() => location.href")
    page.get_by_role("button", name="Transition").click()
    page.wait_for_function("() => editor.sound.player.playing")
    equal("the player is paused by the preview", p.media("paused"), True)
    page.locator(".mxeHeader").get_by_label("Close").click()
    page.wait_for_selector(".mxeDialog", state="detached")
    page.wait_for_timeout(500)
    equal("then goes on", p.media("paused"), False)
    equal("the memory is freed", p.run("() => [last.context.state, last.canvases.every(c => c.width === 0), last.editor.sound]"), ["closed", True, None])
    equal("Jellyfin is where it was", (p.run("() => location.href"), p.run("() => !!(history.state && history.state.musicExtender)")), (address, False))
    equal("the button has the focus back", p.run("() => document.activeElement.classList.contains('musicExtenderButton')"), True)

    p.open_list()
    page.go_back()
    page.wait_for_selector(".mxeDialog", state="detached")
    equal("the back button of the browser closes the dialog, not the page", p.run("() => location.href"), address)
    p.open_list()
    p.open_loop("Loop 1")
    page.go_back()
    page.wait_for_selector(".mxeListing")
    page.keyboard.press("Escape")
    page.wait_for_selector(".mxeDialog", state="detached")
    equal("and goes from the editor to the list", p.run("() => location.href"), address)


def check_keyboard(p):
    print("- keyboard and focus")
    page = p.page
    p.open_list()
    page.keyboard.press("Enter")
    p.wait_ready()
    equal("Enter opens the first loop", p.run("() => editor.view"), "edit")
    p.run("""() => { window.leaked = []; ['keydown', 'keyup'].forEach(n => { document.addEventListener(n, e => leaked.push(e.key)); window.addEventListener(n, e => leaked.push(e.key)); }); }""")
    for key in (" ", "ArrowLeft", "ArrowUp", "PageDown", "a", "m", "f"):
        page.keyboard.press(key)
    p.run("() => document.activeElement.blur()")
    page.keyboard.press("ArrowRight")
    leaked = [k for k in p.run("() => leaked") if k != "ArrowRight"]
    equal("no key reaches jellyfin-web", leaked, [])
    seen = set()
    for _ in range(60):
        page.keyboard.press("Tab")
        seen.add(p.run("() => [document.activeElement.closest('.mxeDialog') !== null, document.activeElement.getAttribute('aria-label') || document.activeElement.textContent].join()"))
    check("Tab stays in the dialog and reaches the markers", all(s.startswith("true") for s in seen) and any("A, start" in s for s in seen), seen)
    p.run("() => { while (editor.moves.length) editor.undo(); editor.stop(); }")
    page.get_by_role("button", name="Loop", exact=True).focus()
    page.keyboard.press("Tab")
    page.keyboard.press("Shift+Tab")
    page.keyboard.press(" ")
    page.wait_for_function("() => editor.playing")
    equal("the space bar presses a button reached with Tab", p.run("() => editor.playing.kind"), "loop")
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    page.wait_for_selector(".mxeDialog", state="detached")


def check_track_change(p):
    print("- the track changes meanwhile")
    page = p.page
    p.open_list()
    p.open_loop("Loop 1")
    page.get_by_label("Time of B").fill("30")
    page.get_by_label("Time of B").press("Enter")
    # Another track starts, as asked from a phone.
    p.run("id => { window.other = id; editor.host.client.reportPlaybackStart({ ItemId: id }); }", ENV["ITEM_TAGS"])
    page.wait_for_timeout(300)
    equal("the editor stays on its track", (page.locator(".mxeTrack").inner_text(), p.draft()[1]), ("Click 120 BPM", 30 * RATE))
    page.get_by_role("button", name="Update").click()
    p.say_is("Loop updated")
    equal("and saves on it", next(l for l in loops_of("CLICK") if l["IsDefault"])["End"], 30 * RATE)
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    page.wait_for_selector(".mxeDialog", state="detached")
    clean()


def check_other_tracks(p):
    print("- other tracks")
    page = p.page
    p.play("NOTHING")
    p.open_list()
    check("a track without loop offers to create one", page.get_by_role("button", name="Create a loop").is_visible())
    p.shot("no-loop")
    page.get_by_role("button", name="Create a loop").click()
    p.wait_ready()
    check("without beats, no magnet", page.get_by_role("button", name="Magnet").is_disabled())
    start = p.draft()[0]
    page.get_by_role("button", name="100 ms later").first.click()
    equal("the outer buttons move by 100 ms", p.draft()[0] - start, p.run("() => editor.track.SampleRate") // 10)
    page.get_by_role("button", name="Save", exact=True).click()
    p.say_is("Loop saved")
    equal("the new loop is used", p.run("() => MusicExtender.state().loop.id"), loops_of("NOTHING")[0]["Id"])
    clean()
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    page.wait_for_selector(".mxeDialog", state="detached")

    p.play("SUGGESTED")
    equal("suggestions are not played", p.run("() => MusicExtender.state().loop"), None)
    p.open_list()
    page.locator(".mxeRow").first.click(position={"x": 300, "y": 20})
    p.wait_ready()
    equal("ALAC is decoded by the server", p.run("() => [editor.sound.exact, editor.sound.buffer.length === editor.track.TotalSamples]"), [True, True])
    p.shot("suggestion")
    box = page.get_by_label("Use when extending")
    equal("the only loop to be playable is the one used, and the box tells it", (box.is_checked(), box.is_disabled(), p.run("() => editor.changed()")), (True, True, False))
    page.get_by_role("button", name="Approve").click()
    p.say_is("Loop approved")
    equal("which is what happens", (page.locator(".mxeChip").inner_text()[:6], p.run("() => MusicExtender.state().loop.id === editor.loop.Id")), ("Active", True))
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    page.wait_for_selector(".mxeDialog", state="detached")
    clean()


def check_late_answer(p):
    print("- the first answer of the server comes after a change")
    page = p.page
    p.run("""() => {
      const ask = ApiClient.getJSON;
      const late = new Promise(done => { window.answer = done; });
      ApiClient.getJSON = function (url) {
        const result = ask.apply(this, arguments);
        return /\\/Loops$/.test(url) ? result.then(value => late.then(() => value)) : result;
      };
      window.restoreAsk = () => { ApiClient.getJSON = ask; };
    }""")
    p.play("RESCALED")
    equal("the loops are not known yet", p.run("() => MusicExtender.state().loop"), None)
    p.open_list()
    p.open_loop("Loop 1")
    page.get_by_label("Time of B").fill("30")
    page.get_by_role("button", name="Update").click()
    p.say_is("Loop updated")
    p.run("() => { window.answer(); window.restoreAsk(); }")
    page.wait_for_timeout(200)
    equal("the player keeps the new loop", p.run("() => MusicExtender.state().loop.end"), 30)
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    page.wait_for_selector(".mxeDialog", state="detached")
    clean()


def check_listener(browser):
    print("- a user who may not edit")
    p = Page(browser, "LISTENER")
    page = p.page
    p.play("CLICK")
    page.route("**/Assets/editor-wave.js*", lambda route: route.abort())
    page.locator(".musicExtenderButton:visible").first.click()
    page.locator(".musicExtenderCustomize").click()
    page.get_by_text("The editor could not be loaded. Try again.").wait_for(timeout=5000)
    p.shot("editor-failed")
    page.unroute("**/Assets/editor-wave.js*")
    p.errors.clear()
    page.locator(".musicExtenderCustomize").click()
    page.wait_for_selector(".mxeRow")
    check("an editor that cannot be loaded is told in the menu, then opens at the next try", True)
    equal("no way to create", page.get_by_role("button", name="Create a loop").count(), 0)
    check("nor to choose", page.locator(".mxeTick").nth(1).is_disabled())
    p.open_loop("Loop 1")
    page.get_by_role("button", name="Transition").click()
    page.wait_for_function("() => editor.sound.player.playing")
    p.drag("start", 60)
    check("can listen and try", p.draft()[0] > 8 * RATE)
    p.shot("read-only")
    p.run("() => { window.frames = 0; const ask = requestAnimationFrame; window.requestAnimationFrame = f => { window.frames++; return ask(f); }; editor.stop(); }")
    x, y = p.marker("start")
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 60, y, steps=4)
    page.keyboard.press("Escape")
    page.wait_for_selector(".mxeListing")
    page.mouse.up()
    page.wait_for_timeout(300)
    frames = p.run("() => window.frames")
    page.wait_for_timeout(500)
    check("nothing goes on after leaving with a marker held", p.run("() => window.frames") - frames < 5)
    p.open_loop("Loop 1")
    p.drag("start", 60)
    p.run("() => editor.follow('start')")
    page.keyboard.press("Escape")
    p.open_loop("Loop 1")
    p.run("() => { editor.centre.start += 3 * 44100; editor.refreshLanes(); }")
    check("leaving during the return of a marker does not hide the button of the next one", page.locator(".mxeLane-start .mxeCentre").is_visible())
    names = [n.strip() for n in page.locator(".mxeFooter button").all_inner_texts()]
    check("but not save", len(names) == 1 and "Export" in names[0], names)
    page.keyboard.press("Escape")
    page.wait_for_selector(".mxeListing")
    equal("and leaves without a question", page.locator(".mxeQuestion").count(), 0)
    p.close()


def check_phone(browser, name):
    print("- a phone")
    options = {"viewport": {"width": 390, "height": 780}, "has_touch": True, "device_scale_factor": 2}
    if name == "chromium":
        options.update(is_mobile=True, user_agent="Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36")
    p = Page(browser, "EDITOR", **options)
    page = p.page
    p.play("STATUSES")
    page.goto(URL + "/web/#/queue")
    page.wait_for_selector(".nowPlayingPage .musicExtenderButton", timeout=10000)
    page.wait_for_timeout(800)
    p.shot("phone-player")
    p.open_list()
    p.shot("phone-list")
    page.locator(".mxeOpen").first.tap()
    p.wait_ready()
    p.shot("phone-editor")
    overflow = p.run("() => { const d = document.querySelector('.mxeDialog'); return [d.scrollWidth <= innerWidth, d.getBoundingClientRect().height <= innerHeight]; }")
    equal("everything fits in the width and the height", overflow, [True, True])
    visible = p.run("""() => [...document.querySelectorAll('.mxeDialog button, .mxeDialog input')].filter(e => e.offsetParent && !e.closest('.mxeQuestion')).filter(e => {
      const r = e.getBoundingClientRect(); return r.left < 0 || r.right > innerWidth + 1; }).map(e => e.textContent)""")
    equal("no button is cut", visible, [])
    if name == "chromium":
        start = p.draft()[0]
        x, y = p.marker("start")
        touch = p.context.new_cdp_session(page)
        touch.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        for i in range(1, 9):
            touch.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x + i * 5, "y": y}]})
        touch.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        page.wait_for_timeout(400)
        check("a finger moves a marker", p.draft()[0] > start + 0.4 * RATE, (p.draft()[0] - start) / RATE)
        span = p.run("() => editor.span")
        box = page.locator(".mxeLane-end .mxeLaneView").bounding_box()
        y, left, right = box["y"] + box["height"] / 2, box["x"] + 40, box["x"] + 100
        touch.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": left, "y": y, "id": 1}, {"x": right, "y": y, "id": 2}]})
        for i in range(1, 7):
            touch.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": left, "y": y, "id": 1}, {"x": right + i * 10, "y": y, "id": 2}]})
        touch.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        check("two fingers zoom", p.run("() => editor.span") < span * 0.7, p.run("() => editor.span") / span)

        # Held sideways, the dialog has to scroll.
        page.set_viewport_size({"width": 780, "height": 360})
        page.wait_for_timeout(200)
        p.run("() => document.querySelector('.mxeLane-start').scrollIntoView({ block: 'end' })")
        button = page.locator(".mxeLane-start .mxeNudge button").first
        box = button.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        start, scroll = p.draft()[0], p.run("() => document.querySelector('.mxeBody').scrollTop")
        touch.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        for i in range(1, 9):
            touch.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x, "y": y - i * 10}]})
        touch.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        page.wait_for_timeout(400)
        scrolled = p.run("() => document.querySelector('.mxeBody').scrollTop") - scroll
        check("scrolling with a finger on a button does not press it", scrolled > 30 and p.draft()[0] == start, (scrolled, p.draft()[0] - start))
        page.set_viewport_size({"width": 390, "height": 780})
        page.wait_for_timeout(200)
    later = page.locator(".mxeLane-start .mxeNudge button").nth(2)
    start = p.draft()[0]
    later.tap()
    later.tap()
    equal("each tap on it moves the marker once", p.draft()[0] - start, 2 * round(p.run("() => editor.track.SampleRate") / 1000))
    if name == "chromium":
        box = later.bounding_box()
        start = p.draft()[0]
        touch.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": box["x"] + 10, "y": box["y"] + 10}]})
        page.wait_for_timeout(900)
        touch.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        moved = p.draft()[0] - start
        page.wait_for_timeout(300)
        check("a finger that stays on it repeats the move, until it leaves", moved > 100 and p.draft()[0] - start == moved, moved)
    page.get_by_label("Back to the list").tap()
    page.get_by_role("button", name="Do not save").tap()
    page.wait_for_selector(".mxeListing")
    page.locator(".mxeHeader").get_by_label("Close").tap()
    page.wait_for_selector(".mxeDialog", state="detached")

    p.play("NOTHING")
    page.goto(URL + "/web/#/queue")
    page.wait_for_selector(".nowPlayingPage .musicExtenderButton", timeout=10000)
    page.wait_for_timeout(800)
    p.open_list()
    page.wait_for_timeout(600)
    create = page.get_by_role("button", name="Create a loop").bounding_box()
    x, y = create["x"] + create["width"] / 2, create["y"] + create["height"] / 2
    page.touchscreen.tap(x, y)
    page.wait_for_timeout(120)
    page.touchscreen.tap(x, y)
    page.wait_for_timeout(600)
    equal("a double tap on 'Create a loop' saves nothing", (p.run("() => editor.view"), loops_of("NOTHING")), ("edit", []))
    p.close()


def main():
    global ADMIN
    ADMIN = token_of("ADMIN")
    clean()
    with sync_playwright() as playwright:
        for name in sys.argv[1:] or ["chromium", "firefox"]:
            print(f"== {name}")
            if name == "chromium":
                browser = playwright.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            else:
                browser = playwright.firefox.launch(firefox_user_prefs={"media.autoplay.default": 0, "media.autoplay.blocking_policy": 0})
            print(browser.version)
            steps = [check_list, check_moving, check_typing, check_layout, check_clicked_buttons, check_view, check_listening, check_heard,
                     check_volume, check_saving, check_names, check_short_loop, check_double_clicks, check_slow_server, check_copy_while_playing,
                     check_files, check_closing, check_keyboard, check_track_change, check_other_tracks, check_late_answer, check_jump, check_decoding]
            try:
                p = Page(browser, "EDITOR")
                for step in steps:
                    step(p)
                p.close()
                check_listener(browser)
                check_phone(browser, name)
            except Exception:  # what follows depends on what failed
                traceback.print_exc()
                failures.append(f"{name} stopped")
                if SCREENSHOTS:
                    browser.contexts[-1].pages[-1].screenshot(path=f"{SCREENSHOTS}/{name}/failure.png")
            finally:
                clean()
                browser.close()
    print(f"\n{len(failures)} failure(s)" + "".join("\n  " + f for f in failures))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
