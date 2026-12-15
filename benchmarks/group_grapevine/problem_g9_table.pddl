; Printed G9 goal with ternary negation requiring FALSE.
(define
    (problem group_grapevine_g9_table)
    (:domain group_grapevine)
    (:agents
        a - topic
        b c d - agent
    )
    (:objects)
    (:init
        (assign (agent_at a) 1)
        (assign (agent_at b) 1)
        (assign (agent_at c) 1)
        (assign (agent_at d) 1)
        (assign (shared a) 0)
        (assign (shared b) 0)
        (assign (shared c) 0)
        (assign (shared d) 0)
        (assign (secret a) 't')
        (assign (secret b) 't')
        (assign (secret c) 't')
        (assign (secret d) 't')
    )
    (:goal (and
        (= (@ep ("+ db [a,b,c,d] + eb [a,b,c,d]") (= (secret a) 't')) ep.true)
        (= (@ep ("+ b [a] + eb [a,b,c,d]") (= (secret a) 't')) ep.false)
    ))
    (:ranges
        (agent_at integer [1,2])
        (shared integer [0,2])
        (secret enumerate ['t','f'])
    )
    (:rules)
)
