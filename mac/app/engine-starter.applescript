-- colourMatik Engine.app - starts the local colourMatik engine.
-- The panels open it from "Start engine" when the engine does not answer:
-- Premiere's panel cannot run commands itself. build-app.sh compiles it into
-- the program (mac/colourMatik Engine.app), signed with the installer.
--
-- The engine is a launchd job (com.colourmatik.engine, KeepAlive). When launchd
-- holds it, a kickstart is all it needs; when it does not (an install older
-- than 1.8.5, or a login item switched off), the job is registered again.

set label to "com.colourmatik.engine"
set uid to do shell script "id -u"
set plist to (POSIX path of (path to home folder)) & "Library/LaunchAgents/" & label & ".plist"
set svc to "gui/" & uid & "/" & label

if (do shell script "test -f " & quoted form of plist & " && echo yes || echo no") is "no" then
	display dialog "colourMatik's engine is not installed on this Mac. Run the colourMatik installer again." buttons {"OK"} default button "OK" with title "colourMatik" with icon caution
	return
end if

if (do shell script "launchctl print " & svc & " >/dev/null 2>&1 && echo yes || echo no") is "yes" then
	-- An engine that has run for over three minutes and answers nothing for ten
	-- seconds is stuck: end it (-k) and start a new one. A slow first start is not.
	do shell script "k=''; p=$(launchctl print " & svc & " 2>/dev/null | awk '$1 == \"pid\" {print $3; exit}'); if [ -n \"$p\" ] && ! curl -s -m 10 -o /dev/null http://127.0.0.1:8765/version && [ -z \"$(ps -o etime= -p $p | grep -E '^ *0[0-2]:[0-9][0-9]$')\" ]; then k=-k; fi; launchctl kickstart $k " & svc & " >/dev/null 2>&1 || true"
else
	do shell script "launchctl bootstrap gui/" & uid & " " & quoted form of plist & " >/dev/null 2>&1 || true"
	if (do shell script "launchctl print " & svc & " >/dev/null 2>&1 && echo yes || echo no") is "no" then
		display dialog "macOS did not let colourMatik's engine start. Open System Settings > General > Login Items & Extensions, allow colourMatik (it may be listed as python) to run in the background, then click Start engine again." buttons {"OK"} default button "OK" with title "colourMatik" with icon caution
	end if
end if
