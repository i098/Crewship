---------------------------- MODULE Pull ----------------------------
\* crewship-pull (blueprint/maintenance/crewship-pull) and bootstrap.sh on several hosts while CI moves `release`.
\* Hosts only read: each one keeps its last handled commit locally and writes nothing to GitHub.
\* The idle wait is left out: guard.smt2 checks it.
\* After every switch, crewship-verify.service runs; a failed check (target \in Bad) rolls the switch back to prevGen.
EXTENDS Naturals

CONSTANTS Hosts, MaxRev, Bad
ASSUME Bad \subseteq 1..MaxRev

VARIABLES release,  \* the commit of branch `release`; 0 is the bootstrap generation
          gen,      \* the commit each host currently has active
          prevGen,  \* the generation saved before switching, restored on rollback
          done,     \* the last commit each host handled (verified or rolled back): $state/rev
          pc,       \* "idle", "switching", or "verifying"
          target    \* the commit a host is switching to

vars == <<release, gen, prevGen, done, pc, target>>

Init == /\ release = 0
        /\ gen = [h \in Hosts |-> 0]
        /\ prevGen = [h \in Hosts |-> 0]
        /\ done = [h \in Hosts |-> 0]
        /\ pc = [h \in Hosts |-> "idle"]
        /\ target = [h \in Hosts |-> 0]

\* build.yml moves `release` to a new commit at any time.
Release == /\ release < MaxRev
           /\ release' = release + 1
           /\ UNCHANGED <<gen, prevGen, done, pc, target>>

\* Step 1: pick up a commit this host has not handled and record prevGen for rollback.
Take(h) == /\ pc[h] = "idle" /\ release # done[h]
           /\ prevGen' = [prevGen EXCEPT ![h] = gen[h]]
           /\ target' = [target EXCEPT ![h] = release]
           /\ pc' = [pc EXCEPT ![h] = "switching"]
           /\ UNCHANGED <<release, gen, done>>

\* Step 3a: system and home switch succeed; generation becomes target[h] and crewship-verify runs next.
SwitchOk(h) == /\ pc[h] = "switching"
               /\ gen' = [gen EXCEPT ![h] = target[h]]
               /\ pc' = [pc EXCEPT ![h] = "verifying"]
               /\ UNCHANGED <<release, prevGen, done, target>>

\* Step 3b: switch itself fails on a Bad commit; restore prevGen and mark commit handled.
SwitchFail(h) == /\ pc[h] = "switching" /\ target[h] \in Bad
                 /\ gen' = [gen EXCEPT ![h] = prevGen[h]]
                 /\ done' = [done EXCEPT ![h] = target[h]]
                 /\ pc' = [pc EXCEPT ![h] = "idle"]
                 /\ UNCHANGED <<release, prevGen, target>>

\* Step 4a: crewship-verify passes; keep the new generation and mark commit handled.
VerifyPass(h) == /\ pc[h] = "verifying" /\ target[h] \notin Bad
                 /\ done' = [done EXCEPT ![h] = target[h]]
                 /\ pc' = [pc EXCEPT ![h] = "idle"]
                 /\ UNCHANGED <<release, gen, prevGen, target>>

\* Step 4b: crewship-verify fails; roll back to prevGen and mark commit handled.
VerifyFailRollback(h) == /\ pc[h] = "verifying" /\ target[h] \in Bad
                         /\ gen' = [gen EXCEPT ![h] = prevGen[h]]
                         /\ done' = [done EXCEPT ![h] = target[h]]
                         /\ pc' = [pc EXCEPT ![h] = "idle"]
                         /\ UNCHANGED <<release, prevGen, target>>

Next == Release \/ \E h \in Hosts : Take(h) \/ SwitchOk(h) \/ SwitchFail(h) \/ VerifyPass(h) \/ VerifyFailRollback(h)
Spec == Init /\ [][Next]_vars /\ WF_vars(Next)

TypeOK == /\ release \in 0..MaxRev
          /\ gen \in [Hosts -> 0..MaxRev]
          /\ prevGen \in [Hosts -> 0..MaxRev]
          /\ done \in [Hosts -> 0..MaxRev]
          /\ target \in [Hosts -> 0..MaxRev]
          /\ pc \in [Hosts -> {"idle", "switching", "verifying"}]

\* No idle host rests on a Bad commit.
NoBadIdle == \A h \in Hosts : pc[h] = "idle" => gen[h] \notin Bad

\* Every failed crewship-verify rolls the switch back to the previous generation.
VerifyFailRollsBack ==
  [][\A h \in Hosts : (pc[h] = "verifying" /\ pc'[h] = "idle" /\ target[h] \in Bad) => gen'[h] = prevGen[h]]_vars

\* A host never retries a commit it handled: a Bad commit costs each host one rollback.
NoRetry == [][\A h \in Hosts : (pc[h] = "idle" /\ pc'[h] = "switching") => target'[h] # done[h]]_vars

\* The rollout ends: each host comes to rest on the last commit, or on an older good one when that is Bad.
Converges == <>[](\A h \in Hosts : pc[h] = "idle" /\ (release \notin Bad => gen[h] = release))
=============================================================================
