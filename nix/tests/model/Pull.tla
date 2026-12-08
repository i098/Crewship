---------------------------- MODULE Pull ----------------------------
\* crewship-pull (blueprint/maintenance/crewship-pull) on several hosts, while CI moves `release`.
\* Hosts only read: each one keeps its last handled commit locally and writes nothing to GitHub.
\* The idle wait is left out: guard.smt2 checks it. A health check fails exactly on the Bad commits.
EXTENDS Naturals

CONSTANTS Hosts, MaxRev, Bad
ASSUME Bad \subseteq 1..MaxRev

VARIABLES release,  \* the commit of branch `release`; 0 is the bootstrap generation
          gen,      \* the commit each host runs
          done,     \* the last commit each host handled (switched to, or rolled back from): $state/rev
          pc,       \* "idle" or "switching"
          target    \* the commit a host switches to

vars == <<release, gen, done, pc, target>>

Init == /\ release = 0 /\ gen = [h \in Hosts |-> 0] /\ done = [h \in Hosts |-> 0]
        /\ pc = [h \in Hosts |-> "idle"] /\ target = [h \in Hosts |-> 0]

\* build.yml moves `release` to a new commit at any time.
Release == release < MaxRev /\ release' = release + 1 /\ UNCHANGED <<gen, done, pc, target>>

\* Step 1: a commit this host has not handled.
Take(h) == /\ pc[h] = "idle" /\ release # done[h]
           /\ pc' = [pc EXCEPT ![h] = "switching"] /\ target' = [target EXCEPT ![h] = release]
           /\ UNCHANGED <<release, gen, done>>

\* Steps 3 and 4: healthy, or roll back to the old generation; either way the commit is handled.
Finish(h) == /\ pc[h] = "switching"
             /\ IF target[h] \in Bad THEN UNCHANGED gen ELSE gen' = [gen EXCEPT ![h] = target[h]]
             /\ done' = [done EXCEPT ![h] = target[h]] /\ pc' = [pc EXCEPT ![h] = "idle"]
             /\ UNCHANGED <<release, target>>

Next == Release \/ \E h \in Hosts : Take(h) \/ Finish(h)
Spec == Init /\ [][Next]_vars /\ WF_vars(Next)

TypeOK == /\ release \in 0..MaxRev /\ gen \in [Hosts -> 0..MaxRev] /\ done \in [Hosts -> 0..MaxRev]
          /\ target \in [Hosts -> 0..MaxRev] /\ pc \in [Hosts -> {"idle", "switching"}]
\* No host rests on a Bad commit.
NoBadGen == \A h \in Hosts : gen[h] \notin Bad
\* Each failed switch ends on the old generation.
FailEndsOld == [][\A h \in Hosts : (pc[h] = "switching" /\ pc'[h] = "idle" /\ target[h] \in Bad) => gen'[h] = gen[h]]_vars
\* A host never retries a commit it handled: a Bad commit costs each host one rollback.
NoRetry == [][\A h \in Hosts : (pc[h] = "idle" /\ pc'[h] = "switching") => target'[h] # done[h]]_vars
\* The rollout ends: each host comes to rest on the last commit, or on an older one when that is Bad.
Converges == <>[](\A h \in Hosts : pc[h] = "idle" /\ (release \notin Bad => gen[h] = release))
=============================================================================
