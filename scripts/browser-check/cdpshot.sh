#!/bin/bash
# cdpshot.sh <out.png> — Page.captureScreenshot on the rsviewer target.
OUTWIN=$(wslpath -w "$1.b64")
PS1F=$(mktemp --suffix=.ps1)
trap 'rm -f "$PS1F"' EXIT
cat > "$PS1F" <<PS1
\$ErrorActionPreference = "Stop"
try {
  # Windows PowerShell 5 writes a JSON array out of Invoke-RestMethod as ONE
  # object, so piping it straight into Where-Object filtered nothing and [0]
  # was whatever target Chrome listed first — an extension page, on a Chrome
  # that has extensions (the cut-in-half view bug). Piping a VARIABLE enumerates it.
  \$all = Invoke-RestMethod "http://127.0.0.1:9222/json"
  \$t = @(\$all | Where-Object { \$_.type -eq "page" -and \$_.url -like "*8391*" })[0]
  if (-not \$t) { throw "no page target on :8391" }
  \$ws = New-Object System.Net.WebSockets.ClientWebSocket
  \$ct = [System.Threading.CancellationToken]::None
  \$ws.ConnectAsync([Uri]\$t.webSocketDebuggerUrl, \$ct).Wait()
  \$msg = '{"id":1,"method":"Page.captureScreenshot","params":{"format":"png"}}'
  \$b = [Text.Encoding]::UTF8.GetBytes(\$msg)
  \$seg = New-Object 'ArraySegment[byte]' -ArgumentList @(,\$b)
  \$ws.SendAsync(\$seg, [System.Net.WebSockets.WebSocketMessageType]::Text, \$true, \$ct).Wait()
  \$buf = New-Object byte[] 8388608
  while (\$true) {
    \$sb = New-Object Text.StringBuilder
    do {
      \$s2 = New-Object 'ArraySegment[byte]' -ArgumentList @(,\$buf)
      \$r = \$ws.ReceiveAsync(\$s2, \$ct); \$r.Wait()
      [void]\$sb.Append([Text.Encoding]::UTF8.GetString(\$buf, 0, \$r.Result.Count))
    } while (-not \$r.Result.EndOfMessage)
    \$m = \$sb.ToString()
    if (\$m -match '"id":1[,}]') {
      \$o = \$m | ConvertFrom-Json
      [IO.File]::WriteAllText("$OUTWIN", \$o.result.data); break
    }
  }
  \$ws.Dispose(); Write-Output "OK"
} catch { Write-Output ("ERR: " + \$_.Exception.Message) }
PS1
ENC=$(~/.venvs/rsviewer/bin/python -c "
import base64
print(base64.b64encode(open('$PS1F',encoding='utf-8').read().encode('utf-16-le')).decode())")
/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile -EncodedCommand "$ENC" 2>/dev/null | grep -v CLIXML | grep -v '^<Objs'
~/.venvs/rsviewer/bin/python -c "
import base64,sys
open('$1','wb').write(base64.b64decode(open('$1.b64').read()))
print('wrote', '$1')"
