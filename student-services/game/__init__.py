"""Client-side game domain adapters.

The question-bank service owns balances, assets, draws, answers and run
settlement.  Modules in this package only normalize those public projections
for the game UI and validate requests before the HTTP adapter forwards them.
"""

