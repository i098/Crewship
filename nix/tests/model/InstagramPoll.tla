------------------------ MODULE InstagramPoll ------------------------
EXTENDS Naturals, Sequences, FiniteSets

CONSTANTS Pollers, Messages

VARIABLES inbox, lock, seen, pc, known, new, log, handled, answers

vars == <<inbox, lock, seen, pc, known, new, log, handled, answers>>

Free == "free"

Init == /\ inbox = {}
        /\ lock = Free
        /\ seen = {}
        /\ pc = [p \in Pollers |-> "idle"]
        /\ known = [p \in Pollers |-> {}]
        /\ new = [p \in Pollers |-> {}]
        /\ log = <<>>
        /\ handled = 0
        /\ answers = [m \in Messages |-> 0]

Arrive(m) == /\ m \notin inbox
             /\ inbox' = inbox \cup {m}
             /\ UNCHANGED <<lock, seen, pc, known, new, log, handled, answers>>

LockAndLoad(p) == /\ pc[p] = "idle"
                  /\ lock = Free
                  /\ lock' = p
                  /\ known' = [known EXCEPT ![p] = seen]
                  /\ pc' = [pc EXCEPT ![p] = "read"]
                  /\ UNCHANGED <<inbox, seen, new, log, handled, answers>>

Logged == {log[i] : i \in 1..Len(log)}

ReadInbox(p) == /\ pc[p] = "read"
                /\ new' = [new EXCEPT ![p] = (inbox \ known[p]) \ Logged]
                /\ known' = [known EXCEPT ![p] = @ \cup (inbox \cap Logged)]
                /\ pc' = [pc EXCEPT ![p] = "write"]
                /\ UNCHANGED <<inbox, lock, seen, log, handled, answers>>

RECURSIVE InOrder(_)
InOrder(set) == IF set = {} THEN <<>>
                ELSE LET m == CHOOSE x \in set : TRUE IN <<m>> \o InOrder(set \ {m})

WriteLog(p) == /\ pc[p] = "write"
               /\ log' = log \o InOrder(new[p])
               /\ pc' = [pc EXCEPT ![p] = "save"]
               /\ UNCHANGED <<inbox, lock, seen, known, new, handled, answers>>

SaveAndUnlock(p) == /\ pc[p] = "save"
                    /\ seen' = known[p] \cup new[p]
                    /\ lock' = Free
                    /\ pc' = [pc EXCEPT ![p] = "idle"]
                    /\ UNCHANGED <<inbox, known, new, log, handled, answers>>

Die(p) == /\ pc[p] \in {"read", "write", "save"}
          /\ lock' = Free
          /\ pc' = [pc EXCEPT ![p] = "idle"]
          /\ UNCHANGED <<inbox, seen, known, new, log, handled, answers>>

Answer == /\ handled < Len(log)
          /\ handled' = handled + 1
          /\ answers' = [answers EXCEPT ![log[handled + 1]] = @ + 1]
          /\ UNCHANGED <<inbox, lock, seen, pc, known, new, log>>

Next == \/ \E m \in Messages : Arrive(m)
        \/ \E p \in Pollers : LockAndLoad(p) \/ ReadInbox(p) \/ WriteLog(p) \/ SaveAndUnlock(p) \/ Die(p)
        \/ Answer

Spec == Init /\ [][Next]_vars

ReadOnce == \A m \in Messages : Cardinality({i \in 1..Len(log) : log[i] = m}) <= 1

AnsweredOnce == \A m \in Messages : answers[m] <= 1

SeenIsLogged == seen \subseteq Logged

NotAllAnswered == \E m \in Messages : answers[m] = 0

=============================================================================
