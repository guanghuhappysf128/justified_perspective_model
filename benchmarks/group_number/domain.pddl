; SoCS group Number. The hidden actions can change the number even during a peek.
(define
    (domain group_number)
    (:types
        agent box
    )
    (:functions
        (peeking ?i - agent)
        (num ?c - box)
    )

    (:action single_peek
        :parameters (?i - agent)
        :precondition (
            (= (peeking a) 'f')
            (= (peeking b) 'f')
        )
        :effect ((assign (peeking ?i) 't'))
    )
    (:action return
        :parameters (?i - agent)
        :precondition ((= (peeking ?i) 't'))
        :effect ((assign (peeking ?i) 'f'))
    )
    (:action addition1
        :parameters (?c - box)
        :precondition ((< (num ?c) 4))
        :effect ((increase (num ?c) 1))
    )
    (:action subtraction1
        :parameters (?c - box)
        :precondition ((> (num ?c) 0))
        :effect ((decrease (num ?c) 1))
    )
)
