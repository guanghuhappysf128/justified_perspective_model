; SoCS N6, from problem07.pddl.
(define
    (problem group_number_n6)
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
        (= (@ep ("+ b [b] + cb [a,b]") (= (num c) 2)) ep.true)
        (= (@ep ("+ b [a] + cb [a,b]") (= (num c) 1)) ep.true)
    ))
    (:ranges
        (peeking enumerate ['t','f'])
        (num integer [0,4])
    )
    (:rules)
)
