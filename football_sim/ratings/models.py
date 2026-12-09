from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Iterable, Mapping, Sequence

from ..config import DEFAULT_BASE_GOALS, DEFAULT_HOME_ADVANTAGE, DEFAULT_RHO
from ..data.models import Match, Team
from .poisson import dixon_coles_tau


class StrengthModel:
    """Interface shared by the Poisson and Dixon-Coles models."""

    rho: float = DEFAULT_RHO

    def expected_goals(self, home: str, away: str) -> tuple[float, float]:
        raise NotImplementedError


@dataclass
class PoissonModel(StrengthModel):
    """A transparent attack/defense model driven by team ratings.

    Expected goals are:

        home = base * home.attack * away.defense * home_advantage
        away = base * away.attack * home.defense

    This is the model to use before you have historical match data.  Once
    you have results, fit :class:`DixonColesModel` instead.
    """

    teams: dict[str, Team]
    base_goals: float = DEFAULT_BASE_GOALS
    home_advantage: float = DEFAULT_HOME_ADVANTAGE
    rho: float = DEFAULT_RHO

    def expected_goals(self, home: str, away: str) -> tuple[float, float]:
        try:
            home_team = self.teams[home]
            away_team = self.teams[away]
        except KeyError as exc:
            raise KeyError(f"unknown team {exc.args[0]!r}") from exc

        lam_home = self.base_goals * home_team.attack * away_team.defense * self.home_advantage
        lam_away = self.base_goals * away_team.attack * home_team.defense
        return lam_home, lam_away


@dataclass
class DixonColesModel(StrengthModel):
    """Dixon-Coles style bivariate Poisson model fitted from results.

    Parameters are on a log scale:

        log(lambda_home) = mu + attack[home] + defense[away] + home_adv
        log(lambda_away) = mu + attack[away] + defense[home]

    ``attack`` and ``defense`` are centred on zero.  The low-score
    correction ``rho`` is estimated by a grid search after the main
    parameters have been fitted.
    """

    attack: dict[str, float]
    defense: dict[str, float]
    home_adv: float
    mu: float
    rho: float = DEFAULT_RHO
    teams: list[str] = field(default_factory=list)
    log_likelihood: float = 0.0
    n_matches: int = 0

    def expected_goals(self, home: str, away: str) -> tuple[float, float]:
        attack_home = self.attack.get(home, 0.0)
        attack_away = self.attack.get(away, 0.0)
        defense_home = self.defense.get(home, 0.0)
        defense_away = self.defense.get(away, 0.0)

        lam_home = math.exp(self.mu + attack_home + defense_away + self.home_adv)
        lam_away = math.exp(self.mu + attack_away + defense_home)
        return lam_home, lam_away

    def team_strengths(self) -> list[dict[str, float | str]]:
        """A handy, sorted view of the fitted parameters."""
        rows: list[dict[str, float | str]] = []
        for team in self.teams:
            rows.append(
                {
                    "team": team,
                    "attack": self.attack.get(team, 0.0),
                    "defense": self.defense.get(team, 0.0),
                    "attack_multiplier": math.exp(self.attack.get(team, 0.0)),
                    "defense_weakness": math.exp(self.defense.get(team, 0.0)),
                }
            )
        rows.sort(key=lambda row: float(row["attack"]) - float(row["defense"]), reverse=True)
        return rows

    def to_dict(self) -> dict:
        return {
            "type": "dixon_coles",
            "attack": dict(self.attack),
            "defense": dict(self.defense),
            "home_adv": self.home_adv,
            "mu": self.mu,
            "rho": self.rho,
            "teams": list(self.teams),
            "log_likelihood": self.log_likelihood,
            "n_matches": self.n_matches,
        }

    @classmethod
    def from_dict(cls, payload: dict) -> "DixonColesModel":
        return cls(
            attack=dict(payload["attack"]),
            defense=dict(payload["defense"]),
            home_adv=float(payload["home_adv"]),
            mu=float(payload["mu"]),
            rho=float(payload.get("rho", DEFAULT_RHO)),
            teams=list(payload.get("teams", payload["attack"].keys())),
            log_likelihood=float(payload.get("log_likelihood", 0.0)),
            n_matches=int(payload.get("n_matches", 0)),
        )

    @classmethod
    def fit(
        cls,
        matches: Sequence[Match],
        *,
        regularization: float = 0.01,
        iterations: int = 1000,
        learning_rate: float = 0.05,
        half_life_days: float | None = None,
        rho_min: float = -0.20,
        rho_max: float = 0.20,
        rho_step: float = 0.01,
        elo: Mapping[str, float] | None = None,
        elo_weight: float = 0.25,
        elo_scale: float = 0.0018,
    ) -> "DixonColesModel":
        """Fit the model to a sequence of historical results.

        ``half_life_days`` enables exponential time decay: a match that is
        one half-life old counts half as much as a match played today.
        This is important for real-world accuracy because team strength
        changes across seasons.

        ``elo`` optionally supplies a team rating (for example from
        ClubElo) that acts as a prior.  A short run of current-season
        results is very noisy, so blending the fitted goal difference
        towards the Elo difference stops one lucky fortnight from turning
        a mid-table side into a 50% title favourite.  ``elo_weight`` is the
        fraction of the way to move towards the Elo target (0 disables the
        prior, 1 ignores the fitted goal difference entirely).
        """
        if not matches:
            raise ValueError("at least one match is required to fit the model")

        teams = sorted({match.home for match in matches} | {match.away for match in matches})
        team_index = {team: index for index, team in enumerate(teams)}
        n_teams = len(teams)
        n = len(matches)

        # Flatten the match list into parallel arrays.  Integer indexing is
        # markedly faster than repeated dict lookups in the optimiser loop.
        home_index = [team_index[match.home] for match in matches]
        away_index = [team_index[match.away] for match in matches]
        home_goals = [match.home_goals for match in matches]
        away_goals = [match.away_goals for match in matches]
        weights = _match_weights(matches, half_life_days)

        total_goals = sum(home_goals) + sum(away_goals)
        average_team_goals = max(total_goals / (2.0 * n), 0.05)
        mu = math.log(average_team_goals)

        total_home = sum(home_goals)
        total_away = sum(away_goals)
        home_adv = math.log((total_home + 0.5) / (total_away + 0.5))
        home_adv = max(-0.5, min(0.5, home_adv))

        attack = [0.0] * n_teams
        defense = [0.0] * n_teams

        # Adam optimiser state.
        beta1, beta2, epsilon = 0.9, 0.999, 1e-8
        m_mu = v_mu = 0.0
        m_home = v_home = 0.0
        m_attack = [0.0] * n_teams
        v_attack = [0.0] * n_teams
        m_defense = [0.0] * n_teams
        v_defense = [0.0] * n_teams

        l2 = regularization * n

        for step in range(1, iterations + 1):
            g_mu = 0.0
            g_home = 0.0
            g_attack = [-2.0 * l2 * attack[i] for i in range(n_teams)]
            g_defense = [-2.0 * l2 * defense[i] for i in range(n_teams)]

            for h, a, x, y, weight in zip(
                home_index, away_index, home_goals, away_goals, weights
            ):
                lam_home = math.exp(mu + attack[h] + defense[a] + home_adv)
                lam_away = math.exp(mu + attack[a] + defense[h])

                residual_home = (x - lam_home) * weight
                residual_away = (y - lam_away) * weight

                g_mu += residual_home + residual_away
                g_attack[h] += residual_home
                g_attack[a] += residual_away
                g_defense[a] += residual_home
                g_defense[h] += residual_away
                g_home += residual_home

            # Adam updates.
            m_mu = beta1 * m_mu + (1 - beta1) * g_mu
            v_mu = beta2 * v_mu + (1 - beta2) * g_mu * g_mu
            mu += learning_rate * _adam_step(m_mu, v_mu, step, beta1, beta2, epsilon)
            mu = max(-2.0, min(2.0, mu))

            m_home = beta1 * m_home + (1 - beta1) * g_home
            v_home = beta2 * v_home + (1 - beta2) * g_home * g_home
            home_adv += learning_rate * _adam_step(m_home, v_home, step, beta1, beta2, epsilon)
            home_adv = max(-1.0, min(1.0, home_adv))

            for i in range(n_teams):
                ga = g_attack[i]
                m_attack[i] = beta1 * m_attack[i] + (1 - beta1) * ga
                v_attack[i] = beta2 * v_attack[i] + (1 - beta2) * ga * ga
                attack[i] += learning_rate * _adam_step(
                    m_attack[i], v_attack[i], step, beta1, beta2, epsilon
                )
                attack[i] = max(-2.5, min(2.5, attack[i]))

                gd = g_defense[i]
                m_defense[i] = beta1 * m_defense[i] + (1 - beta1) * gd
                v_defense[i] = beta2 * v_defense[i] + (1 - beta2) * gd * gd
                defense[i] += learning_rate * _adam_step(
                    m_defense[i], v_defense[i], step, beta1, beta2, epsilon
                )
                defense[i] = max(-2.5, min(2.5, defense[i]))

            # Fix the additive identifiability problem: adding a constant to
            # every attack and subtracting it from every defense leaves the
            # expected goals unchanged.  Centring both and moving the shift
            # into mu keeps the fitted model identical while making the
            # parameters interpretable.
            mean_attack = sum(attack) / n_teams
            mean_defense = sum(defense) / n_teams
            if mean_attack or mean_defense:
                attack = [value - mean_attack for value in attack]
                defense = [value - mean_defense for value in defense]
                mu += mean_attack + mean_defense
                mu = max(-2.0, min(2.0, mu))

        attack_dict = {teams[i]: attack[i] for i in range(n_teams)}
        defense_dict = {teams[i]: defense[i] for i in range(n_teams)}

        model = cls(
            attack=attack_dict,
            defense=defense_dict,
            home_adv=home_adv,
            mu=mu,
            rho=0.0,
            teams=teams,
            n_matches=n,
        )
        if elo and elo_weight > 0:
            _apply_elo_prior(
                model,
                matches,
                weights,
                elo=elo,
                weight=elo_weight,
                scale=elo_scale,
            )
        model.rho = _fit_rho(
            model,
            matches,
            weights,
            rho_min=rho_min,
            rho_max=rho_max,
            rho_step=rho_step,
        )
        model.log_likelihood = _log_likelihood(model, matches, weights)
        return model


def _adam_step(
    m: float,
    v: float,
    step: int,
    beta1: float,
    beta2: float,
    epsilon: float,
) -> float:
    m_hat = m / (1.0 - beta1**step)
    v_hat = v / (1.0 - beta2**step)
    return m_hat / (math.sqrt(v_hat) + epsilon)


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _match_weights(matches: Sequence[Match], half_life_days: float | None) -> list[float]:
    if not half_life_days or half_life_days <= 0:
        return [1.0] * len(matches)

    dates = [_parse_date(match.date) for match in matches]
    known = [d for d in dates if d is not None]
    if not known:
        return [1.0] * len(matches)

    latest = max(known)
    weights: list[float] = []
    for match_date in dates:
        if match_date is None:
            weights.append(1.0)
        else:
            age = max((latest - match_date).days, 0)
            weights.append(0.5 ** (age / half_life_days))
    return weights


def _apply_elo_prior(
    model: DixonColesModel,
    matches: Sequence[Match],
    weights: Sequence[float],
    *,
    elo: Mapping[str, float],
    weight: float,
    scale: float,
) -> None:
    """Blend the fitted goal difference towards an Elo-based target.

    Elo ratings are a stable summary of long-run strength.  The fitted
    attack/defence parameters only see the matches in the CSV, which may be
    a dozen games into a season.  Moving part of the way towards Elo keeps
    the model responsive to current results without letting a small sample
    swing the ratings wildly.
    """
    ratings = [float(elo[team]) for team in model.teams if team in elo]
    if len(ratings) < 2 or max(ratings) - min(ratings) < 1e-9:
        return
    weight = max(0.0, min(1.0, float(weight)))
    if weight <= 0.0:
        return
    mean_elo = sum(ratings) / len(ratings)

    total_weight = sum(weights) or 1.0
    before = sum(
        w * sum(model.expected_goals(match.home, match.away))
        for match, w in zip(matches, weights)
    ) / total_weight

    for team in model.teams:
        if team not in elo:
            continue
        fitted = model.attack[team] - model.defense[team]
        target = scale * (float(elo[team]) - mean_elo)
        delta = weight * (target - fitted)
        model.attack[team] += delta / 2.0
        model.defense[team] -= delta / 2.0

    # Re-centre attack/defence so the additive parameterisation stays
    # identifiable.  Moving the means into mu leaves every prediction
    # unchanged.
    count = len(model.teams)
    mean_attack = sum(model.attack[team] for team in model.teams) / count
    mean_defense = sum(model.defense[team] for team in model.teams) / count
    for team in model.teams:
        model.attack[team] -= mean_attack
        model.defense[team] -= mean_defense
    model.mu += mean_attack + mean_defense

    # A convex blend in log space changes the average goal level slightly.
    # Put it back on the training-data average so season totals stay realistic.
    after = sum(
        w * sum(model.expected_goals(match.home, match.away))
        for match, w in zip(matches, weights)
    ) / total_weight
    if before > 0 and after > 0:
        model.mu += math.log(before / after)
    model.mu = max(-2.0, min(2.0, model.mu))


def _fit_rho(
    model: DixonColesModel,
    matches: Sequence[Match],
    weights: Sequence[float],
    *,
    rho_min: float,
    rho_max: float,
    rho_step: float,
) -> float:
    best_rho = 0.0
    best_score = -math.inf
    steps = int(round((rho_max - rho_min) / rho_step))
    for index in range(steps + 1):
        rho = rho_min + index * rho_step
        score = 0.0
        valid = True
        for match, weight in zip(matches, weights):
            lam_home, lam_away = model.expected_goals(match.home, match.away)
            tau = dixon_coles_tau(
                match.home_goals, match.away_goals, lam_home, lam_away, rho
            )
            if tau <= 1e-9:
                valid = False
                break
            score += weight * math.log(tau)
        if valid and score > best_score:
            best_score = score
            best_rho = rho
    return best_rho


def _log_likelihood(
    model: DixonColesModel,
    matches: Sequence[Match],
    weights: Sequence[float],
) -> float:
    total = 0.0
    for match, weight in zip(matches, weights):
        lam_home, lam_away = model.expected_goals(match.home, match.away)
        total += weight * (
            -lam_home
            + match.home_goals * math.log(max(lam_home, 1e-12))
            - math.lgamma(match.home_goals + 1)
            - lam_away
            + match.away_goals * math.log(max(lam_away, 1e-12))
            - math.lgamma(match.away_goals + 1)
            + math.log(
                max(
                    dixon_coles_tau(
                        match.home_goals,
                        match.away_goals,
                        lam_home,
                        lam_away,
                        model.rho,
                    ),
                    1e-12,
                )
            )
        )
    return total
