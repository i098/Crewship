The Blaze RAM cache helper now enters the checked cache directory before mounting `.` so `util-linux` 2.42+ `move_mount` no longer fails on `/proc/self/fd/3` with exit 32.
