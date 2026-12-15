; SoCS N0, from problem01.pddl.
(define
    (problem group_number_n0)
    (:domain group_number)
    (:agents
        a b - agent
    )
    (:objects
        c - box
    )
    (:init
        (assign (peeking a) 'f')
        (assign (peeking b) 'f')
        (assign (num c) 2)
    )
    (:goal (and
        (= (@ep ("+ eb [a,b]") (< (num c) 2)) ep.true)
    ))
    (:ranges
        (peeking enumerate ['t','f'])
        (num integer [0,4])
    )
    (:rules)
)
