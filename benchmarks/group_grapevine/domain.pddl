; The SoCS action filter allows announcements about goal-relevant secrets.
; All ten cases concern a. The topic subtype preserves the filter at grounding.
(define
    (domain group_grapevine)
    (:types
        agent
        topic - agent
    )
    (:functions
        (agent_at ?i - agent)
        (shared ?i - agent)
        (secret ?i - agent)
    )

    (:action move_right
        :parameters (?i - agent)
        :precondition ((= (agent_at ?i) 1))
        :effect (
            (assign (agent_at ?i) 2)
            (assign (shared a) 0)
            (assign (shared b) 0)
            (assign (shared c) 0)
            (assign (shared d) 0)
        )
    )
    (:action move_left
        :parameters (?i - agent)
        :precondition ((= (agent_at ?i) 2))
        :effect (
            (assign (agent_at ?i) 1)
            (assign (shared a) 0)
            (assign (shared b) 0)
            (assign (shared c) 0)
            (assign (shared d) 0)
        )
    )

    ; Each utterance replaces the last announcement in the same time step.
    ; The overwritten secret value persists through subsequent moves.
    (:action sharing_truth
        :parameters (?i - agent, ?s - topic)
        :precondition ((= (@ep ("+ b [?i]") (= (secret ?s) 't')) ep.true))
        :effect (
            (assign (shared ?s) (agent_at ?i))
            (assign (shared b) 0)
            (assign (shared c) 0)
            (assign (shared d) 0)
            (assign (secret ?s) 't')
        )
    )
    (:action sharing_false
        :parameters (?i - agent, ?s - topic)
        :precondition ((= (@ep ("+ b [?i]") (= (secret ?s) 'f')) ep.true))
        :effect (
            (assign (shared ?s) (agent_at ?i))
            (assign (shared b) 0)
            (assign (shared c) 0)
            (assign (shared d) 0)
            (assign (secret ?s) 'f')
        )
    )
    (:action sharing
        :parameters (?i - topic)
        :precondition ()
        :effect (
            (assign (shared ?i) (agent_at ?i))
            (assign (shared b) 0)
            (assign (shared c) 0)
            (assign (shared d) 0)
            (assign (secret ?i) 't')
        )
    )
    (:action lying
        :parameters (?i - topic)
        :precondition ()
        :effect (
            (assign (shared ?i) (agent_at ?i))
            (assign (shared b) 0)
            (assign (shared c) 0)
            (assign (shared d) 0)
            (assign (secret ?i) 'f')
        )
    )
)
