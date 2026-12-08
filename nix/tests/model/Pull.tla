---------------------------- MODULE Pull ----------------------------
\* crewship-pull (blueprint/maintenance/crewship-pull) on several hosts, while CI moves `release`.
\* The idle wait is left out: guard.smt2 checks it. A health check fails exactly on the Bad commits.
EXTENDS Naturals, FiniteSets

CONSTANTS Hosts, MaxRev, Bad, None
ASSUME Bad \subseteq 1..MaxRev /\ None \notin Hosts

VARIABLES release,  \* the commit of branch `release`; 0 is the bootstrap generation
          gen,      \* the commit each host runs
          pc,       \* "idle", "locked" (holds the lock, not yet switching) or "switching"
          target,   \* the commit a host read before it took the lock
          lock,     \* the holder of branch crewship-pull-lock, or None
          failed    \* the commits with a failure status

vars == <<release, gen, pc, target, lock, failed>>

Init == /\ release = 0 /\ gen = [h \in Hosts |-> 0] /\ pc = [h \in Hosts |-> "idle"]
        /\ target = [h \in Hosts |-> 0] /\ lock = None /\ failed = {}

\* build.yml moves `release` to a new commit at any time.
Release == release < MaxRev /\ release' = release + 1 /\ UNCHANGED <<gen, pc, target, lock, failed>>

\* Steps 1 and 3: a new commit with no failure, then create the lock ref (fails when it exists).
Take(h) == /\ pc[h] = "idle" /\ release # gen[h] /\ release \notin failed /\ lock = None
           /\ lock' = h /\ pc' = [pc EXCEPT ![h] = "locked"] /\ target' = [target EXCEPT ![h] = release]
           /\ UNCHANGED <<release, gen, failed>>

\* The read of the statuses after the lock: skip a failed commit, else switch.
Check(h) == /\ pc[h] = "locked"
            /\ IF target[h] \in failed
                 THEN pc' = [pc EXCEPT ![h] = "idle"] /\ lock' = None
                 ELSE pc' = [pc EXCEPT ![h] = "switching"] /\ UNCHANGED lock
            /\ UNCHANGED <<release, gen, target, failed>>

\* Steps 4 and 5: healthy, or roll back to the old generation and post failure; then drop the lock.
Finish(h) == /\ pc[h] = "switching"
             /\ IF target[h] \in Bad
                  THEN failed' = failed \cup {target[h]} /\ UNCHANGED gen
                  ELSE gen' = [gen EXCEPT ![h] = target[h]] /\ UNCHANGED failed
             /\ pc' = [pc EXCEPT ![h] = "idle"] /\ lock' = None
             /\ UNCHANGED <<release, target>>

Next == Release \/ \E h \in Hosts : Take(h) \/ Check(h) \/ Finish(h)
Spec == Init /\ [][Next]_vars /\ WF_vars(Next)

TypeOK == /\ release \in 0..MaxRev /\ gen \in [Hosts -> 0..MaxRev] /\ target \in [Hosts -> 0..MaxRev]
          /\ pc \in [Hosts -> {"idle", "locked", "switching"}] /\ lock \in Hosts \cup {None} /\ failed \subseteq Bad

\* Never 2 hosts in a switch.
OneSwitch == Cardinality({h \in Hosts : pc[h] = "switching"}) <= 1
\* No host on a failed commit.
NoFailedGen == \A h \in Hosts : gen[h] \notin failed /\ gen[h] \notin Bad
\* Each failed switch ends on the old generation.
FailEndsOld == [][\A h \in Hosts : (pc[h] = "switching" /\ pc'[h] = "idle" /\ target[h] \in Bad) => gen'[h] = gen[h]]_vars
\* The canary: once one host fails a commit, no host starts a switch to it.
CanaryStops == [][\A h \in Hosts : (pc'[h] = "switching" /\ pc[h] # "switching") => target[h] \notin failed]_vars
\* The rollout ends: each host comes to rest on the last good commit, or on an older one when that is Bad.
Converges == <>[](\A h \in Hosts : pc[h] = "idle" /\ (release \notin Bad => gen[h] = release))
=============================================================================
