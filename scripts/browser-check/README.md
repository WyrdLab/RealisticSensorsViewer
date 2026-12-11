# browser-check — drive the running viewer from WSL

Written 2026-09-01, after a one-line `ReferenceError` shipped and broke the
inspector, playback and loading at once. `node --check` could not see it (a
ReferenceError is a runtime event) and every JS test here reads source text or
exercises pure modules, so nothing had ever evaluated a template. **A browser
had never run against this app.** This is the smallest thing that changes that.

## Why it looks like this

There is no Linux browser on this machine and no `websockets` package. Chrome
lives on the Windows side, and it binds its debugging port to **Windows**
loopback, which WSL cannot reach. So:

- Chrome runs on Windows (`chrome.exe --headless=new --remote-debugging-port`).
- It reaches the WSL server through WSL2's localhost forwarding — `http://localhost:PORT`
  from Windows hits a server bound to 127.0.0.1 inside WSL.
- The CDP **client** therefore has to run on Windows too. It is PowerShell using
  `System.Net.WebSockets.ClientWebSocket`, fed as `-EncodedCommand`: `-File` is
  blocked by the execution policy here, and multi-line script on stdin silently
  produced nothing.

## Use

```bash
# 1. serve some data (any port; the scripts look for a page whose url matches 8391)
~/.venvs/rsviewer/bin/python -m rsviewer.cli <CAPTURE> --port 8391 &

# 2. start headless Chrome on it
'/mnt/c/Program Files/Google/Chrome/Application/chrome.exe' --headless=new \
  --disable-gpu --no-sandbox --user-data-dir='C:\path\to\profile' \
  --remote-debugging-port=9222 --window-size=1600,1000 \
  'http://localhost:8391/' &

# 3. run JS in the page, get JSON back
echo 'document.querySelectorAll(".tile").length' > /tmp/q.js
./cdp.sh /tmp/q.js

# 4. screenshot
./cdpshot.sh /tmp/shot.png
```

Write the probe as an async IIFE returning a JSON string, and install
`window.addEventListener("error", ...)` at the top of it: an exception inside a
renderer is the failure mode this exists to catch, and it is invisible from the
DOM alone.

**Not wired into pytest.** It depends on a Windows Chrome, a Windows PowerShell
and a hardcoded port, so it would be a flaky, machine-specific test. It is a
tool for a person (or an agent) doing a verification pass, and the honest
statement in a report is "I ran this and saw X", never "the code should do X".

## Traps (met fixing the cut-in-half view bug)

- **Keep the viewer the active tab.** A background tab never resolves
  `Image.decode()`, so the focus well stays empty (natural size 0x0) while the
  filmstrip thumbs load fine. That reads exactly like a frontend bug.
- **Pass integer coordinates to a synthetic `MouseEvent`.** It truncates
  fractional `clientX/Y`, so an expectation computed from `rect.top +
  rect.height / 2` lands one pixel off what the page saw.
- **Stop Chrome with CDP `Browser.close`** (browser target from
  `/json/version`). Killing it by command line from WSL missed it silently and
  the old instance kept port 9222 — the next launch then attached to a page
  still running the OLD CSS.
