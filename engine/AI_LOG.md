# AI Log

One entry per AI use: date, tool, what we asked, what we used.

  -------------------------------------------------------------------------------------------
  Date,               Tool,               What we asked,              What we used, 
  ----------------- ----------------- ------------------------- -----------------------------
  2026-11-29        Claude            Create the pseudo code    `engine/` (cards.json
                    (Anthropic)       for `engine/` package     generator, cards, rng,
                                      following TEAM_GUIDE.md:  tableau, trade, rules,
                                      card data from            scoring). Reviewed and run
                                      Card_Database_7WD.xlsx,   by: *( Zack Hedrich Baun)*.
                                      seeded RNG/deal, rules,   Self-tests:
                                      trading, military,        `python -m engine.<module>`
                                      scoring                   

  --------------------------------------------------------------------------
  Date              Tool              What we asked       What we used
  ----------------- ----------------- ------------------- ------------------
  2026-11-29        ChatGPT  |            Explain how Python  Used the
                                      dictionaries work   explanation to
                                      and show a simple   understand how
                                      example using       player information
                                      player names and    can be stored and
                                      player information. accessed.

  2026-11-29        ChatGPT  |             Explain the purpose Used the
                                      of each file in our explanation to
                                      7 Wonders project   understand the
                                      structure and how   responsibilities
                                      the modules are     of each module
                                      expected to work    before
                                      together.           implementation.

  2026-11-29        ChatGPT  |             Review our          Used the feedback
                                      `lobby.py` design   to check the
                                      and identify which  module's scope and
                                      responsibilities    avoid mixing lobby
                                      belong in the lobby logic with
                                      module according to transport or
                                      `TEAM_GUIDE.md`.    game-session
                                                          logic.

  2026-11-29        ChatGPT  |             Explain what a      Used the
                                      player roster is    explanation to
                                      and how a lobby can understand roster
                                      keep track of       management and
                                      players joining and player presence.
                                      leaving. Use        
                                      beginner-friendly   
                                      Python examples.    

  2026-11-29        ChatGPT  |             Explain how a       Used the
                                      timeout can be used explanation to
                                      to detect an        understand how
                                      inactive player. Do inactive-player
                                      not write the whole detection could
                                      module; explain the work.
                                      logic step by step. 

  2026-11-29        ChatGPT  |             Look at this Python Used the
                                      function and        explanation to
                                      explain what each   understand and
                                      line does,          document the
                                      especially the      existing code.
                                      parameters and      
                                      return value.       

  2026-11-29        ChatGPT  |             Check this function Used the
                                      for possible errors suggestions to
                                      and explain why     debug the function
                                      they happen.        and understand the
                                      Suggest the         cause of the
                                      smallest necessary  error.
                                      correction.         

  2026-11-29        ChatGPT  |             Suggest test cases  Used the suggested
                                      for checking        cases as a
                                      whether the lobby   checklist when
                                      correctly adds      writing or running
                                      players, updates    tests.
                                      existing players,   
                                      and removes         
                                      inactive players.   

  2026-11-29        ChatGPT  |             Explain how Python  Used the
                                      imports work when   explanation to
                                      one project file    understand how
                                      needs to use a      project modules
                                      function from       can share
                                      another file.       functions.

  2026-11-29        ChatGPT  |             Review our code     Used the review as
                                      against the project a checklist for
                                      requirements and    further
                                      point out missing   implementation and
                                      cases or            testing.
                                      requirements. Do    
                                      not rewrite the     
                                      entire file.        
  --------------------------------------------------------------------------
