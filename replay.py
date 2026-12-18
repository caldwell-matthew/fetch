"""Run a Datadog browser test LOCALLY in Playwright - 0 Datadog runs.

A PRE-CHECK, NOT A VERDICT. It replays the same step JSON Datadog runs (downloaded by fetch.py into
`dd_tests/`) in a local Chromium, so a broken locator or a wrong assertion shows up before a billed run
does. Datadog stays the final word: its browser, network location and timing differ.

USAGE
    python replay.py MyTest                     # headless
    python replay.py MyTest --headed --slow-mo 400
    python replay.py MyTest --device mobile_small
    python replay.py MyTest --login "My Login"  # play another test's steps first
    python replay.py MyTest --trace             # then: playwright show-trace replay_runs/<test>/trace.zip

WHAT IT REPLAYS, WITH DATADOG'S RULES
    goToUrl, wait, click, typeText, pressKey, assertPageContains, assertPageLacks, assertElementPresent,
    assertElementContent (contains), assertFromJavascript, playSubTest, uploadFiles
    - every step POLLS until its `timeout` (Datadog's default 60s when unset)
    - a locator matching MORE THAN ONE VISIBLE element fails ("Multiple elements found")
    - `allowFailure` + not critical -> the test still passes
      `allowFailure` + `isCritical` -> the test fails, later steps still run
      neither -> the test fails and later steps are SKIPPED, except `alwaysExecute`
    - only steps with an xpath user locator can be located
    - `{{ GLOBAL }}` values come from the environment / .env, else from Datadog's API;
      `{{ numeric(8) }}`-style local variables are generated from their pattern

UPLOADS USE A STAND-IN FILE
    Datadog never hands back a test's uploaded bytes, so a file of the same name is sent instead:
    `replay_files/<name>` when present, else a generated one. It really uploads to the site under test.

Failure screenshots go to replay_runs/<test>/. Replays run one at a time (a lock file), so two of them
do not race on the same test data.
"""
import argparse
import fcntl
import glob
import json
import os
import random
import re
import string
import sys
import time

from dotenv import load_dotenv

HERE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(HERE, ".env"))
TESTS = os.environ.get("REPLAY_TESTS") or os.path.join(HERE, "dd_tests")
OUT = os.path.join(HERE, "replay_runs")

# Datadog's browser-test devices.
DEVICES = {"tablet": (768, 1020), "mobile_small": (320, 550), "laptop_large": (1440, 1100)}
# Keeps Datadog RUM out, so a replay is not recorded, or billed, as a real user. US1 hosts, as in
# e2e/playwright.config.ts: add your own site's intake host if it differs.
NO_RUM = "--host-resolver-rules=" + ", ".join(
    f"MAP {h} ~NOTFOUND, MAP *.{h} ~NOTFOUND" for h in ("datadoghq-browser-agent.com", "browser-intake-datadoghq.com"))
DEFAULT_TIMEOUT = 60      # seconds - Datadog's default for an untimed step
POLL = 0.5
ACTION_MS = 2000          # one click/type attempt; scaled up under --slow-mo (every action is delayed)


class StepError(Exception):
    pass


# ------------------------------------------------------------------------------------ loading
def find_test(ref):
    """A full test name, or a prefix only one test has -> its JSON."""
    ref = ref.replace("/", "_")      # as fetch.py names the files
    files = glob.glob(os.path.join(TESTS, "*.json"))
    hits = ([f for f in files if os.path.basename(f)[:-5] == ref]
            or [f for f in files if os.path.basename(f).startswith(ref)])
    if len(hits) != 1:
        raise SystemExit(f"{ref!r} matches {len(hits)} tests in {TESTS}")
    return json.load(open(hits[0]))["details"]


def find_subtest(step):
    """By ID, never by a similar name: the step may be renamed, or its test not downloaded."""
    wanted = step["params"]["subtestPublicId"]
    likely = step.get("name", "").replace("/", "_") + ".json"
    for path in sorted(glob.glob(os.path.join(TESTS, "*.json")), key=lambda f: os.path.basename(f) != likely):
        details = json.load(open(path))["details"]
        if details.get("public_id") == wanted:
            return details
    raise SystemExit(f"subtest {step.get('name')!r} ({wanted}) is not in {TESTS} - fetch it first")


def global_values(names):
    """The values for `{{ NAME }}` globals: the environment / .env first, else Datadog's API (0 runs)."""
    from fetch import ApiClient, SyntheticsApi, configuration
    vals = {n: os.environ[n] for n in names if os.environ.get(n)}
    if names - vals.keys():
        try:
            with ApiClient(configuration) as client:
                for v in SyntheticsApi(client).list_global_variables().to_dict().get("variables", []):
                    if v.get("name") in names - vals.keys() and (v.get("value") or {}).get("value"):
                        vals[v["name"]] = v["value"]["value"]
        except Exception as err:
            print(f"  (Datadog globals unavailable: {str(err)[:80]})")
    if names - vals.keys():      # Datadog never returns a secure global's value
        raise SystemExit(f"no value for {', '.join(sorted(names - vals.keys()))} - set it in .env")
    return vals


def local_value(var):
    """A per-run local variable from its pattern, e.g. `qa+{{ numeric(8) }}@example.com`."""
    pools = {"numeric": string.digits, "alphabetic": string.ascii_letters,
             "alphanumeric": string.ascii_letters + string.digits}
    value = re.sub(r"\{\{\s*(numeric|alphanumeric|alphabetic)\((\d+)\)\s*\}\}",
                   lambda m: "".join(random.choices(pools[m.group(1)], k=int(m.group(2)))), var.get("pattern") or "")
    if not value or "{{" in value:       # another kind of pattern, e.g. a date
        return var.get("example") or ""
    return value


def collect_variables(details, seen=None):
    """Globals and locals named by a test and every subtest it plays."""
    seen = seen if seen is not None else set()
    names, locals_ = set(), {}
    for v in details.get("config", {}).get("variables", []):
        if v.get("type") == "global":
            names.add(v["name"])
        elif v.get("type") == "text":
            locals_[v["name"]] = local_value(v)
    for s in details["steps"]:
        if s["type"] == "playSubTest" and s["params"]["subtestPublicId"] not in seen:
            seen.add(s["params"]["subtestPublicId"])
            n2, l2 = collect_variables(find_subtest(s), seen)
            names |= n2
            locals_ = {**l2, **locals_}
    return names, locals_


def sub(value, variables):
    if not isinstance(value, str):
        return value
    return re.sub(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}", lambda m: str(variables.get(m.group(1), m.group(0))), value)


# ------------------------------------------------------------------------------------ steps
def xpath_of(params):
    values = (params.get("element") or {}).get("userLocator", {}).get("values") or []
    if not values or values[0].get("type") != "xpath":
        raise StepError("no xpath locator on this step")
    return values[0]["value"]


def poll(check, timeout, what):
    """Call `check` until it returns True or raises nothing; the last error names the failure."""
    deadline = time.time() + timeout
    last = f"{what}: timed out"
    last_full = None
    while True:
        try:
            if check():
                return
        except StepError as e:
            last = str(e)
            last_full = getattr(e, "full", None)
        except Exception as e:                       # a detached node, a navigation mid-evaluate
            last = f"{what}: {str(e).splitlines()[0][:160]}"
        if time.time() >= deadline:
            err = StepError(last)
            err.full = last_full
            raise err
        time.sleep(POLL)


def one_element(page, xp, must_be_visible):
    loc = page.locator(f"xpath={xp}")
    n = loc.count()
    if n == 0:
        raise StepError(f"No element found using locator: {xp}")
    if n > 1:                # closed menus and modals can leave hidden copies in the page
        visible = [i for i in range(n) if loc.nth(i).is_visible()]
        if len(visible) != 1:
            raise StepError(f"Multiple elements found using locator: {xp} ({n} matched, {len(visible)} visible)")
        loc = loc.nth(visible[0])
    if must_be_visible and not loc.is_visible():
        raise StepError(f"Element located but it's invisible: {xp}")
    return loc


def pw_reason(err):
    """Playwright's own reason from its call log (covered, moving, outside the viewport...)."""
    lines = [l.strip() for l in str(err).splitlines()]
    for l in lines:
        if any(k in l for k in ("intercepts pointer events", "not stable", "outside of the viewport",
                                "not visible", "not enabled", "detached")):
            return l[:140]
    return lines[0][:140] if lines else "click failed"


FORCE_AFTER = 3           # strict attempts before a forced click (a moving element usually settles)


def click(loc, forced_steps, attempts):
    """Datadog's click is less strict than Playwright's actionability checks (a covered or
    partly scrolled element still gets clicked there). Try the strict click first; on an
    actionability refusal send the event to the element itself, and record that the step needed it,
    so the gap stays visible in the report. Not `click(force=True)`: that is a real mouse event at
    those coordinates, so whatever covers the element gets it and the step passes anyway."""
    try:
        loc.click(timeout=ACTION_MS)
    except Exception as strict:
        attempts.append(1)
        if len(attempts) < FORCE_AFTER:
            raise StepError(pw_reason(strict))       # poll() retries the strict click
        try:
            loc.dispatch_event("click", timeout=ACTION_MS)
            forced_steps.append(pw_reason(strict))
        except Exception as forced:
            err = StepError(f"{pw_reason(strict)} (forced retry: {pw_reason(forced)})")
            err.full = f"STRICT:\n{strict}\n\nFORCED:\n{forced}"
            raise err
    return True


FIXTURES = os.path.join(HERE, "replay_files")


def stand_in(name):
    """A local file for an uploadFiles step - Datadog's own bytes are not downloadable."""
    import mimetypes, struct, zlib
    path = os.path.join(FIXTURES, name)
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    if os.path.exists(path):
        return {"name": name, "mimeType": mime, "buffer": open(path, "rb").read()}
    ext = name.rsplit(".", 1)[-1].lower()
    if ext in ("png", "jpg", "jpeg", "heic", "gif", "webp"):
        w = h = 64
        raw = b"".join(b"\x00" + b"".join(bytes((x * 4 % 256, y * 4 % 256, 160)) for x in range(w)) for y in range(h))

        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        buf = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
        return {"name": name.rsplit(".", 1)[0] + ".png", "mimeType": "image/png", "buffer": buf}
    if ext == "pdf":
        body = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
                b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")
        return {"name": name, "mimeType": "application/pdf", "buffer": body}
    return {"name": name, "mimeType": mime, "buffer": b"stand-in file\n"}


def replay_lock():
    """Hold replay_runs/.replay.lock for the browser session, so replays never share test data."""
    os.makedirs(OUT, exist_ok=True)
    fh = open(os.path.join(OUT, ".replay.lock"), "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("waiting for another local replay to finish (replay_runs/.replay.lock) ...", flush=True)
        fcntl.flock(fh, fcntl.LOCK_EX)
    return fh


def page_text(page):
    return page.evaluate("() => document.body ? document.body.innerText : ''")


def run_step(page, step, variables, timeout, forced_steps):
    t, p = step["type"], step.get("params", {})
    if t == "wait":
        end = time.time() + float(p["value"])
        while time.time() < end:
            time.sleep(min(1.0, max(0.0, end - time.time())))
    elif t == "goToUrl":
        page.goto(sub(p["value"], variables), wait_until="load", timeout=timeout * 1000)
    elif t == "pressKey":
        # Datadog's runners are Linux, where `Control+a` selects all. On macOS that is Meta+a, so a
        # local `Control` would append instead of replace.
        mods = ["ControlOrMeta" if m == "Control" else m for m in (p.get("modifiers") or [])]
        page.keyboard.press("+".join(mods + [p["value"]]))
    elif t == "click":
        xp = sub(xpath_of(p), variables)
        attempts = []
        poll(lambda: click(one_element(page, xp, True), forced_steps, attempts), timeout, "click")
    elif t == "typeText":
        xp, text = sub(xpath_of(p), variables), sub(p["value"], variables)

        def type_text():
            loc = one_element(page, xp, True)
            loc.focus(timeout=ACTION_MS)
            loc.press_sequentially(text)
            return True
        poll(type_text, timeout, "typeText")
    elif t == "assertElementPresent":
        xp = sub(xpath_of(p), variables)
        poll(lambda: bool(one_element(page, xp, False)), timeout, "assertElementPresent")
    elif t == "assertElementContent":
        xp, want = sub(xpath_of(p), variables), sub(p["value"], variables)
        if p.get("check") != "contains":
            raise NotImplementedError(f"assertElementContent check {p.get('check')!r}")

        def contains():
            el = one_element(page, xp, False)
            got = el.evaluate("e => (e.matches('input, textarea, select') ? e.value : e.textContent) || ''")
            if " ".join(want.split()) not in " ".join(got.split()):
                raise StepError(f"Element content {got[:80]!r} does not contain {want!r}")
            return True
        poll(contains, timeout, "assertElementContent")
    elif t == "assertPageContains":
        want = sub(p["value"], variables)

        def has():
            if want not in page_text(page):
                raise StepError("Page does not contain given text.")
            return True
        poll(has, timeout, "assertPageContains")
    elif t == "assertPageLacks":
        unwanted = sub(p["value"], variables)

        def lacks():
            if unwanted in page_text(page):
                raise StepError("Page contains the given text.")
            return True
        poll(lacks, timeout, "assertPageLacks")
    elif t == "assertFromJavascript":
        code = sub(p["code"], variables)

        def truthy():
            if not page.evaluate("code => { try { return !!(new Function(code))(); } catch (e) { return false; } }",
                                 code):
                raise StepError("Custom assertion returned a falsy value.")
            return True
        poll(truthy, timeout, "assertFromJavascript")
    elif t == "uploadFiles":
        xp = sub(xpath_of(p), variables)
        files = [stand_in(f["name"]) for f in p.get("files", [])]
        poll(lambda: one_element(page, xp, False).set_input_files(files) is None, timeout, "uploadFiles")
        forced_steps.append("local stand-in file")
    else:
        raise NotImplementedError(f"step type {t!r}")


# ------------------------------------------------------------------------------------ running
class Run:
    def __init__(self, page, variables, max_timeout, shots, keep_going=False):
        self.page, self.variables, self.max_timeout, self.shots = page, variables, max_timeout, shots
        self.keep_going = keep_going      # --continue: TIMING ONLY - a red step does not stop the rest
        self.incomplete = False
        self.forced = 0
        self.n = 0

    def steps(self, steps, depth=0):
        """Datadog's rules for one list of steps. Returns True if this list passed."""
        passed, stopped = True, False
        pad = "    " * depth
        for step in steps:
            name = step.get("name", step["type"])
            if stopped and not step.get("alwaysExecute"):
                print(f"{pad}SKIP        {name}")
                continue
            self.n += 1
            t0 = time.time()
            timeout = step.get("timeout") or DEFAULT_TIMEOUT
            if self.max_timeout:
                timeout = min(timeout, self.max_timeout)
            error = None
            try:
                if step["type"] == "playSubTest":
                    print(f"{pad}##   {name}")
                    # Subtests share local variables BY NAME, as on Datadog: the first definition wins.
                    if not self.steps(find_subtest(step)["steps"], depth + 1):
                        error = "Sub-test failed"
                else:
                    forced = []
                    run_step(self.page, step, self.variables, timeout, forced)
                    if forced == ["local stand-in file"]:
                        name = f"{name}   (local stand-in)"
                    elif forced:
                        self.forced += 1
                        name = f"{name}   (forced: {forced[0]})"
            except NotImplementedError as e:
                self.incomplete = True
                print(f"{pad}SKIP  {time.time() - t0:5.1f}s {name}   <-- not replayable locally: {e}")
                continue
            except Exception as e:
                self.last_full = getattr(e, "full", None) or str(e)
                error = str(e).splitlines()[0][:220]
            took = time.time() - t0
            if error is None:
                print(f"{pad}ok    {took:5.1f}s {name}")
                continue
            shot = os.path.join(self.shots, f"{self.n:03d}.png")
            try:
                with open(shot[:-4] + ".txt", "w") as fh:
                    fh.write(f"{name}\n\n{getattr(self, 'last_full', error)}\n")
            except Exception:
                pass
            try:
                self.page.screenshot(path=shot)
            except Exception:
                shot = "(no screenshot)"
            allowed = step.get("allowFailure")
            critical = step.get("isCritical", True)
            tag = "ERR" if not allowed else ("ERR soft" if critical else "ERR opt")
            print(f"{pad}{tag:<5} {took:5.1f}s {name}   <-- {error}  [{os.path.relpath(shot, HERE)}]")
            if not allowed:
                passed, stopped = False, not self.keep_going
            elif critical:
                passed = False
        return passed


def main():
    ap = argparse.ArgumentParser(description="Replay a Datadog browser test locally in Playwright (0 runs)")
    ap.add_argument("test", help="a test name, or a prefix only one test has")
    ap.add_argument("--device", choices=sorted(DEVICES), default=None,
                    help="default: the test's own device_ids, else tablet")
    ap.add_argument("--headed", action="store_true", help="show the browser")
    ap.add_argument("--login", default=os.environ.get("REPLAY_LOGIN_TEST", ""),
                    help="a test whose steps run first (default: REPLAY_LOGIN_TEST; '' for none)")
    ap.add_argument("--max-timeout", type=float, default=None, help="cap every step timeout (seconds)")
    ap.add_argument("--slow-mo", type=int, default=0, help="pause N ms between browser actions (use with --headed)")
    ap.add_argument("--continue", dest="keep_going", action="store_true",
                    help="keep running after a red step (Datadog would stop) - to see every red, or to time every child")
    ap.add_argument("--trace", action="store_true",
                    help="record a Playwright trace to replay_runs/<test>/trace.zip")
    args = ap.parse_args()

    details = find_test(args.test)
    steps = list(details["steps"])
    if args.login and details["name"] != args.login:
        login = find_test(args.login)
        steps = login["steps"] + steps
        details = {**details, "config": {"variables": details.get("config", {}).get("variables", [])
                                          + login.get("config", {}).get("variables", [])}}
    names, locals_ = collect_variables({**details, "steps": steps})
    variables = {**global_values(names), **locals_}

    device = args.device or (details.get("options", {}).get("device_ids") or ["chrome.tablet"])[0].split(".")[-1]
    w, h = DEVICES.get(device, DEVICES["tablet"])
    shots = os.path.join(OUT, details["name"])
    os.makedirs(shots, exist_ok=True)

    global ACTION_MS
    ACTION_MS = 2000 + 40 * args.slow_mo
    from playwright.sync_api import sync_playwright
    print(f"{details['name']}  ·  local Chromium  ·  {device} {w}x{h}  ·  {len(steps)} top-level steps")
    lock = replay_lock()
    t0 = time.time()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not args.headed, slow_mo=args.slow_mo, args=[NO_RUM])
        context = browser.new_context(viewport={"width": w, "height": h}, screen={"width": w, "height": h})
        if args.trace:
            context.tracing.start(screenshots=True, snapshots=True, sources=False)
        page = context.new_page()
        run = Run(page, variables, args.max_timeout, shots, keep_going=args.keep_going)
        try:
            passed = run.steps(steps)
        finally:
            if args.trace:
                trace = os.path.join(shots, "trace.zip")
                context.tracing.stop(path=trace)
                print(f"\ntrace: playwright show-trace {os.path.relpath(trace, HERE)}")
            browser.close()
    verdict = "PASS" if passed else "FAIL"
    if run.incomplete:
        verdict += " (INCOMPLETE - some steps are Datadog-only)"
    if args.keep_going:
        verdict += " · --continue (timing run: steps after a red one still ran)"
    if run.forced:
        verdict += f" · {run.forced} step(s) needed a forced click Datadog would not flag"
    print(f"\n{verdict}  {details['name']}  {time.time() - t0:.0f}s locally  ·  0 Datadog runs")
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
