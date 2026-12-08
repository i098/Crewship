; The idle guard of crewship-pull (blueprint/maintenance/crewship-pull, step 2), as the script writes it:
;   busy   = a container runs, or an agent is in a turn, or io full avg60 > 40
;   switch = not busy, or waited >= max_wait (21600 s, the 6 hour rule)
; The timer runs once each 300 s, and each run adds the time since the first run to `waited`.
; Expected output: unsat, unsat, sat.
(declare-const container Bool)
(declare-const agent Bool)
(declare-const io Int)
(declare-const waited Int)
(declare-const ticks Int)
(define-const max_wait Int 21600)
(define-fun busy () Bool (or container agent (> io 40)))
(define-fun switch () Bool (or (not busy) (>= waited max_wait)))
(assert (>= io 0))
(assert (>= ticks 0))
(assert (= waited (* 300 ticks)))

; 1. No state is both "switch" and "busy" inside the wait window.
(push)
(assert (and switch busy (< waited max_wait)))
(check-sat)
(pop)

; 2. The 6 hour rule always ends the wait: from tick 72 on, every state is "switch", busy or not.
(push)
(assert (and (>= ticks 72) (not switch)))
(check-sat)
(pop)

; 3. The guard is not empty: a busy host inside the window waits.
(push)
(assert (and busy (not switch)))
(check-sat)
(pop)
