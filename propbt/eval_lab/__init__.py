"""The Eval Lab (#38): does a strategy pass a Topstep $50K Combine more often than random entries at the same
sizing? E2's machinery (`propbt/research/pass_lab`, frozen as the record of a closed experiment) with the
session-open weld removed: any registered strategy, data version 1 or 2, in-sample only.

  strategies.py  what a strategy is: how its signals are recorded from the REAL engine, sized and replayed
  grid.py        the sweep spec and its configs
  market.py      one instrument's bars and engine flags as arrays
  sim.py         the fast simulator (numba); trusted only through parity.py
  run.py         one config over every start date
"""
