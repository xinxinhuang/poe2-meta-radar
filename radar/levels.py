"""What a character of a given level can use, and whether waiting a few levels is worth it."""

from dataclasses import dataclass

from .finder import Base

WORTH_WAITING = 0.05   # a smaller gain than this is not worth waiting for
BIG_JUMP = 0.10
LOOK_PAST = 10         # how many levels past your reach to look for a big jump


@dataclass(frozen=True)
class Player:
    level: int
    ahead: int = 2     # also accept items this many levels above yours

    @property
    def reach(self) -> int:
        return self.level + self.ahead


@dataclass
class Advice:
    pick: Base | None       # what to look for: the best within reach
    lines: list[str]
    jump: int | None        # the level of a much better item that is still out of reach


def power(base: Base) -> float:
    """How good the plain base is: damage for a weapon, defences for armour."""
    return base.physical_dps or sum(base.properties.get(kind, {}).get("max", 0) for kind in ("armour", "evasion", "energy_shield"))


def best(bases: list[Base], level: int) -> Base | None:
    """The strongest base usable at this level; of equals, the one needing the higher level."""
    return max((base for base in bases if base.required <= level), key=lambda base: (power(base), base.required), default=None)


def advise(bases: list[Base], player: Player) -> Advice:
    now, pick = best(bases, player.level), best(bases, player.reach)
    if pick is None:
        first = min(base.required for base in bases)
        return Advice(None, [f"The first one you can use needs level {first}."], first)
    kind = "damage" if pick.physical_dps else "defence"
    if now is None:
        lines = [f"You can use your first one, {pick.name}, at level {pick.required}."]
    elif pick is now:
        lines = [f"Best for you now: {now.name} (level {now.required})."]
    else:
        gain = power(pick) / power(now) - 1 if power(now) else 0
        worth = "worth the wait" if gain >= WORTH_WAITING else "so no need to wait for it"
        lines = [f"Best for you now: {now.name} (level {now.required}). "
                 f"At level {pick.required}, {pick.name} has {gain:.0%} more base {kind}, {worth}."]
    later = best(bases, player.reach + LOOK_PAST)
    if power(pick) and (gain := power(later) / power(pick) - 1) >= BIG_JUMP:
        lines.append(f"Big jump at level {later.required}: {later.name} has {gain:.0%} more base {kind} than {pick.name}.")
        return Advice(pick, lines, later.required)
    return Advice(pick, lines, None)
