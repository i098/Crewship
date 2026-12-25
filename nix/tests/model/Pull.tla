---------------------------- MODULE Pull ----------------------------
\* crewship-pull (blueprint/maintenance/crewship-pull) and crewship-nixos-switch on several hosts while CI moves `release`;
\* bootstrap.sh (blueprint/nix/bootstrap.sh) uses the same exact-generation rollback on a single switch.
\* Hosts only read: each one keeps its last handled commit locally and writes nothing to GitHub.
\* The idle wait is left out: guard.smt2 checks it.
\* Each host keeps its profile generation history `prof[h]` and active index `cur[h]`.
\* A switch appends a new generation to `prof[h]`; on failure, rollback restores the saved `prevIdx[h]` (and `prevGen[h]`),
\* leaving higher-numbered generations from earlier rollbacks in `prof[h]` (as Nix profiles do).
EXTENDS Naturals, Sequences

CONSTANTS Hosts, MaxRev, Bad
ASSUME Bad \subseteq 1..MaxRev

VARIABLES release,  \* the commit of branch `release`; 0 is the bootstrap generation
          prof,     \* sequence of commits recorded as profile generations on each host (index 1 is bootstrap 0)
          cur,      \* current profile generation index on each host
          prevIdx,  \* the generation index saved before switching (old_gen)
          prevGen,  \* the generation commit saved before switching ($old)
          done,     \* the last commit each host handled (verified or rolled back): $state/rev
          pc,       \* "idle", "switching", or "verifying"
          target    \* the commit a host is switching to

vars == <<release, prof, cur, prevIdx, prevGen, done, pc, target>>

Gen(h) == prof[h][cur[h]]

Init == /\ release = 0
        /\ prof = [h \in Hosts |-> <<0>>]
        /\ cur = [h \in Hosts |-> 1]
        /\ prevIdx = [h \in Hosts |-> 1]
        /\ prevGen = [h \in Hosts |-> 0]
        /\ done = [h \in Hosts |-> 0]
        /\ pc = [h \in Hosts |-> "idle"]
        /\ target = [h \in Hosts |-> 0]

\* build.yml moves `release` to a new commit at any time.
Release == /\ release < MaxRev
           /\ release' = release + 1
           /\ UNCHANGED <<prof, cur, prevIdx, prevGen, done, pc, target>>

\* Step 1: pick up a commit this host has not handled and record prevIdx and prevGen for rollback.
Take(h) == /\ pc[h] = "idle" /\ release # done[h]
           /\ prevIdx' = [prevIdx EXCEPT ![h] = cur[h]]
           /\ prevGen' = [prevGen EXCEPT ![h] = Gen(h)]
           /\ target' = [target EXCEPT ![h] = release]
           /\ pc' = [pc EXCEPT ![h] = "switching"]
           /\ UNCHANGED <<release, prof, cur, done>>

\* Step 3a: system and home switch succeed; append target[h] as a new generation and run crewship-verify next.
SwitchOk(h) == /\ pc[h] = "switching"
               /\ prof' = [prof EXCEPT ![h] = Append(@, target[h])]
               /\ cur' = [cur EXCEPT ![h] = Len(prof[h]) + 1]
               /\ pc' = [pc EXCEPT ![h] = "verifying"]
               /\ UNCHANGED <<release, prevIdx, prevGen, done, target>>

\* Step 3b: switch fails after creating the new generation; restore prevIdx (exact saved store path) and mark commit handled.
SwitchFail(h) == /\ pc[h] = "switching" /\ target[h] \in Bad
                 /\ prof' = [prof EXCEPT ![h] = Append(@, target[h])]
                 /\ cur' = [cur EXCEPT ![h] = prevIdx[h]]
                 /\ done' = [done EXCEPT ![h] = target[h]]
                 /\ pc' = [pc EXCEPT ![h] = "idle"]
                 /\ UNCHANGED <<release, prevIdx, prevGen, target>>

\* Step 3c: switch fails before creating a new generation; profile stays at prevIdx and mark commit handled.
SwitchFailEarly(h) == /\ pc[h] = "switching" /\ target[h] \in Bad
                      /\ done' = [done EXCEPT ![h] = target[h]]
                      /\ pc' = [pc EXCEPT ![h] = "idle"]
                      /\ UNCHANGED <<release, prof, cur, prevIdx, prevGen, target>>

\* Step 4a: crewship-verify passes; keep the new generation and mark commit handled.
VerifyPass(h) == /\ pc[h] = "verifying" /\ target[h] \notin Bad
                 /\ done' = [done EXCEPT ![h] = target[h]]
                 /\ pc' = [pc EXCEPT ![h] = "idle"]
                 /\ UNCHANGED <<release, prof, cur, prevIdx, prevGen, target>>

\* Step 4b: crewship-verify fails; switch the profile back to prevIdx (not cur - 1) and mark commit handled.
VerifyFailRollback(h) == /\ pc[h] = "verifying" /\ target[h] \in Bad
                         /\ cur' = [cur EXCEPT ![h] = prevIdx[h]]
                         /\ done' = [done EXCEPT ![h] = target[h]]
                         /\ pc' = [pc EXCEPT ![h] = "idle"]
                         /\ UNCHANGED <<release, prof, prevIdx, prevGen, target>>

Next == Release \/ \E h \in Hosts : Take(h) \/ SwitchOk(h) \/ SwitchFail(h) \/ SwitchFailEarly(h) \/ VerifyPass(h) \/ VerifyFailRollback(h)
Spec == Init /\ [][Next]_vars /\ WF_vars(Next)

TypeOK == /\ release \in 0..MaxRev
          /\ \A h \in Hosts : /\ Len(prof[h]) \in 1..(MaxRev + 1)
                              /\ \A i \in 1..Len(prof[h]) : prof[h][i] \in 0..MaxRev
                              /\ cur[h] \in 1..Len(prof[h])
                              /\ prevIdx[h] \in 1..Len(prof[h])
          /\ prevGen \in [Hosts -> 0..MaxRev]
          /\ done \in [Hosts -> 0..MaxRev]
          /\ target \in [Hosts -> 0..MaxRev]
          /\ pc \in [Hosts -> {"idle", "switching", "verifying"}]

\* No idle host rests on a Bad commit.
NoBadIdle == \A h \in Hosts : pc[h] = "idle" => Gen(h) \notin Bad

\* Every failed switch rolls back to the saved pre-switch generation index and commit.
SwitchFailRollsBack ==
  [][\A h \in Hosts : (pc[h] = "switching" /\ pc'[h] = "idle" /\ target[h] \in Bad) => (cur'[h] = prevIdx[h] /\ prof'[h][cur'[h]] = prevGen[h])]_vars

\* Every failed crewship-verify rolls the switch back to the saved pre-switch generation index and commit.
VerifyFailRollsBack ==
  [][\A h \in Hosts : (pc[h] = "verifying" /\ pc'[h] = "idle" /\ target[h] \in Bad) => (cur'[h] = prevIdx[h] /\ prof'[h][cur'[h]] = prevGen[h])]_vars

\* Rollback never appends a generation above the failed target, so a manual --rollback from the restored generation never steps onto target[h].
RollbackRestoresSavedGen ==
  [][\A h \in Hosts : (pc[h] \in {"switching", "verifying"} /\ pc'[h] = "idle" /\ target[h] \in Bad) => (cur'[h] = prevIdx[h] /\ (cur'[h] > 1 => prof'[h][cur'[h] - 1] # target[h]))]_vars

\* A host never retries a commit it handled: a Bad commit costs each host one rollback.
NoRetry == [][\A h \in Hosts : (pc[h] = "idle" /\ pc'[h] = "switching") => target'[h] # done[h]]_vars

\* The rollout ends: each host comes to rest on the last commit, or on an older good one when that is Bad.
Converges == <>[](\A h \in Hosts : pc[h] = "idle" /\ (release \notin Bad => Gen(h) = release))
=============================================================================
