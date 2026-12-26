;Header and description
(define 
    (domain grapevine)

    (:types
        secret agent room

    )

    (:functions
        (agent_loc ?a - agent)
        ; Binary room membership lets all three speech actions copy the speaker's location.
        (in_room ?a - agent ?r - room)
        (channel ?s - secret ?r - room)
        (secret_value ?s - secret)
        (secret_lyging_value ?s - secret)
        (shared_value ?s - secret)
        (shared_loc ?s - secret)
        (own ?a - agent ?s - secret)
        (sharing)
    )

    ;define actions here
    (:action move_right
        :parameters (?a - agent)
        :precondition (
            (= (agent_loc ?a) 1)
            (= (sharing) 0)
        )
        :effect ( 
            (assign (agent_loc ?a) 2)
            (assign (in_room ?a r1) 0)
            (assign (in_room ?a r2) 1)
        )
    )
    
    (:action move_left
        :parameters (?a - agent)
        :precondition (
             (= (agent_loc ?a) 2)
             (= (sharing) 0)
        )
        :effect (
            (assign (agent_loc ?a) 1)
            (assign (in_room ?a r1) 1)
            (assign (in_room ?a r2) 0)
        )
    )

    (:action quiet
        :parameters (?s - secret)
        :precondition (
            (= (sharing) 1)
            (!= (shared_loc ?s) 0)
        )
        :effect (
            (assign (sharing) 0)
            (assign (shared_loc ?s) 0)
            (assign (channel ?s r1) 0)
            (assign (channel ?s r2) 0)
            (assign (shared_value ?s) (secret_value ?s))
        )
    )
    

    (:action sharing_own_secret
        :parameters (?a - agent, ?s - secret)
        :precondition (
            (= (own ?a ?s) 1)
            (= (sharing) 0)
        )
        :effect (
            (assign (shared_loc ?s) (agent_loc ?a))
            (assign (channel ?s r1) (in_room ?a r1))
            (assign (channel ?s r2) (in_room ?a r2))
            (assign (shared_value ?s) (secret_value ?s))
            (assign (sharing) 1)
        )
    )

    (:action lying_own_secret
        :parameters (?a - agent, ?s - secret)
        :precondition (
            (= (own ?a ?s) 1)
            (= (sharing) 0)
        )
        :effect (
            (assign (shared_loc ?s) (agent_loc ?a))
            (assign (channel ?s r1) (in_room ?a r1))
            (assign (channel ?s r2) (in_room ?a r2))
            (assign (shared_value ?s) (secret_lyging_value ?s))
            (assign (sharing) 1)
        )
    )

    (:action sharing_others_secret
        :parameters (?a - agent, ?s - secret)
        :precondition (
            (= (own ?a ?s) 0)
            (= (sharing) 0)
            (!= (@jp ("b [?a]") (shared_value ?s)) jp.none)
        )
        :effect (
            (assign (shared_loc ?s) (agent_loc ?a))
            (assign (channel ?s r1) (in_room ?a r1))
            (assign (channel ?s r2) (in_room ?a r2))
            (assign (shared_value ?s) (@jp ("b [?a]") (shared_value ?s)))
            (assign (sharing) 1)
        )
    )
    

)