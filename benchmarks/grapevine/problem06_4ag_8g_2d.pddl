(define 
        (problem grapevine06) 
        (:domain grapevine)

        (:agents
            a b c d - agent
        )
            
        (:objects
            as bs cs ds - secret
            r1 r2 - room
        )

        (:init
            (assign (agent_loc a) 1)
            (assign (agent_loc b) 1)
            (assign (agent_loc c) 1)
            (assign (agent_loc d) 1)

            (assign (in_room a r1) 1)
            (assign (in_room a r2) 0)
            (assign (in_room b r1) 1)
            (assign (in_room b r2) 0)
            (assign (in_room c r1) 1)
            (assign (in_room c r2) 0)
            (assign (in_room d r1) 1)
            (assign (in_room d r2) 0)

            (assign (channel as r1) 0)
            (assign (channel as r2) 0)
            (assign (channel bs r1) 0)
            (assign (channel bs r2) 0)
            (assign (channel cs r1) 0)
            (assign (channel cs r2) 0)
            (assign (channel ds r1) 0)
            (assign (channel ds r2) 0)

            (assign (shared_loc as) 0)
            (assign (shared_loc bs) 0)
            (assign (shared_loc cs) 0)
            (assign (shared_loc ds) 0)

            (assign (own a as) 1)
            (assign (own a bs) 0)
            (assign (own a cs) 0)
            (assign (own a ds) 0)

            (assign (own b as) 0)
            (assign (own b bs) 1)
            (assign (own b cs) 0)
            (assign (own b ds) 0)

            (assign (own c as) 0)
            (assign (own c bs) 0)
            (assign (own c cs) 1)
            (assign (own c ds) 0)

            (assign (own d as) 0)
            (assign (own d bs) 0)
            (assign (own d cs) 0)
            (assign (own d ds) 1)

            (assign (sharing) 0)

            (assign (secret_value as) 't')
            (assign (secret_value bs) 't')
            (assign (secret_value cs) 't')
            (assign (secret_value ds) 't')

            (assign (secret_lyging_value as) 'f')
            (assign (secret_lyging_value bs) 'f')
            (assign (secret_lyging_value cs) 'f')
            (assign (secret_lyging_value ds) 'f')

            (assign (shared_value as) 't')
            (assign (shared_value bs) 't')
            (assign (shared_value cs) 't')
            (assign (shared_value ds) 't')
        )

    
        (:goal (and 
                ; (= (@ep ("+ b [b] $ b [c]") (= (secret_value as) 't')) ep.true)
                ; (= (@jp ("b [b] b [a]") (secret_value as)) 't')
                ; (= (@ep ("! s [b] $ s [c]") (= (secret_value as) 't')) ep.true)
                (= (@ep ("+ b [a] + b [d]") (= (shared_value as) 'f')) ep.true)
                (= (@ep ("+ b [d]") (= (shared_value as) 't')) ep.true)

                (= (@ep ("+ b [b] + b [c]") (= (shared_value ds) 'f')) ep.true)
                (= (@ep ("+ b [c]") (= (shared_value ds) 't')) ep.true)

                (= (@ep ("+ b [c] + b [b]") (= (shared_value cs) 'f')) ep.true)
                (= (@ep ("+ b [b]") (= (shared_value cs) 't')) ep.true)

                (= (@ep ("+ b [d] + b [a]") (= (shared_value bs) 'f')) ep.true)
                (= (@ep ("+ b [a]") (= (shared_value bs) 't')) ep.true)
                ;seeing -> knowing whether
                ;K observer S action box1
            )
        )

        (:ranges
            (agent_loc integer [1,2])
            (in_room integer [0,1])
            (channel integer [0,1])
            (shared_loc integer [0,2])
            (own integer [0,1])
            (sharing integer [0,1])
            (secret_value enumerate ['t','f'])
            (secret_lyging_value enumerate ['t','f'])
            (shared_value enumerate ['t','f'])
        )

        (:rules

        )
    )
    