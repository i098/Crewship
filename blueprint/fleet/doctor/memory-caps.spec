set systemMinMiB 1024
set sshMinMiB 256
set tailscaleMinMiB 512
set infinitaryMinMiB 512
set protectedOomScoreAdjust -900
set reservePct 8
set reserveFloorMiB 1024
set tmpfsPct 13
set tmpfsFloorMiB 512
set tmpfsCeilMiB 32768
set earlyoomMarginPct 2
set earlyoomMarginFloorMiB 512
set alertMarginPct 8
set alertMarginFloorMiB 1024
set tmpfsAlertPct 80
set alertRepeatMin 30
set guardIntervalSec 5
set earlyoomIgnore ^(sshd|sshd-session|ssh|tailmux|tailscaled|infinitary|systemd-journal)$
dropin system Slice user.slice MemoryMax=@userMaxMiB@M
dropin system Slice system.slice MemoryMin=@systemMinMiB@M
dropin system Service crew-recovery-ssh.service,ssh.service,sshd.service MemoryMin=@sshMinMiB@M OOMScoreAdjust=@protectedOomScoreAdjust@
dropin system Service tailmux.service,tailscaled.service,crewship-tailscaled.service MemoryMin=@tailscaleMinMiB@M OOMScoreAdjust=@protectedOomScoreAdjust@
dropin system Service infinitary.service MemoryMin=@infinitaryMinMiB@M OOMScoreAdjust=@protectedOomScoreAdjust@
dropin user Slice app.slice MemoryMin=@infinitaryMinMiB@M
dropin user Service infinitary.service,com.getinfinitary.infinitary.run.service MemoryMin=@infinitaryMinMiB@M OOMScoreAdjust=@protectedOomScoreAdjust@
