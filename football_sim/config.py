"""Shared model constants and defaults.

These values are deliberately explicit so they can be tuned per league.
The defaults are calibrated to a typical men's top-division match:
roughly 2.6-2.9 goals per game and a modest home advantage.
"""

# Average goals scored by one team in one match (league baseline).
DEFAULT_BASE_GOALS = 1.35

# Multiplier applied to the home side's expected goals.
DEFAULT_HOME_ADVANTAGE = 1.12

# Dixon-Coles low-score dependency parameter.  Slightly negative values
# increase 0-0 and 1-1 and decrease 1-0 / 0-1, which is what real football
# scorelines tend to show.
DEFAULT_RHO = -0.05

# Highest scoreline considered when building a score matrix.  Ten goals is
# far beyond any realistic match, and the tail is negligible.
MAX_GOALS = 10

# Mean xG of a single chance in the play-by-play engine.  This is the mean
# of the Beta(1.2, 9.0) distribution used for shot quality:
# 1.2 / (1.2 + 9.0) = 0.117647...
AVG_XG = 1.2 / 10.2

# Chance quality distribution.  Most chances are low quality; a few are
# clear-cut.  Beta is a convenient bounded distribution on (0, 1).
XG_ALPHA = 1.2
XG_BETA = 9.0

# Stoppage time bounds (minutes).
MIN_STOPPAGE = 1
MAX_STOPPAGE = 5

# Game-state effects (a trailing team pushing, a leading team sitting
# deeper, late-game urgency) add a few percent to the raw chance rate.
# This factor keeps the play-by-play goal average aligned with the fast
# scoreline model.
PLAYBYPLAY_GOAL_CALIBRATION = 0.965
