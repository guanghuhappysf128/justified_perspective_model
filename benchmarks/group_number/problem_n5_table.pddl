; Printed N5 goal with threshold 2.
(define
    (problem group_number_n5_table)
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
        (= (@ep ("+ cb [a,b]") (< (num c) 2)) ep.true)
        (= (@ep ("+ eb [a,b]") (= (num c) 2)) ep.false)
        (= (@ep ("+ eb [a,b]") (= (num c) 1)) ep.false)
    ))
    (:ranges
        (peeking enumerate ['t','f'])
        (num integer [0,4])
    )
    (:rules)
)
