"""The cashier: break chips into smaller ones or color up into bigger ones. Totals never change."""
from __future__ import annotations

from typing import Any, Mapping

from casino.engine.bets import BetError, is_whole
from casino.engine.chips import CHIP_VALUES, COLORS, Chips
from casino.engine.wallet import Wallet


def options(chips: Chips) -> dict[str, list[dict[str, Any]]]:
    """Every exchange a rack allows: each color it can break, with how many chips and the colors they break into,
    and each color its smaller chips can be colored up into, with how many."""
    breaks = [{"color": color, "count": chips[color],
               "into": [smaller for smaller in COLORS if CHIP_VALUES[smaller] < CHIP_VALUES[color]]}
              for color in COLORS[1:] if chips[color]]
    ups = [{"into": color, "count": smaller_than(chips, color).total // CHIP_VALUES[color]} for color in COLORS]
    return {"break": breaks, "color_up": [up for up in ups if up["count"]]}


def exchange(wallet: Wallet, data: Mapping[str, Any]) -> None:
    """Carry out one of the rack's options(). Anything else is refused."""
    action, color, into, count = data.get("action"), data.get("color"), data.get("into"), data.get("count")
    if action not in ("break", "color_up") or not is_whole(count) or count < 1:
        raise BetError("That exchange isn't possible.")
    offered = options(wallet.chips)
    if action == "break":
        if not any(o["color"] == color and into in o["into"] and count <= o["count"] for o in offered["break"]):
            raise BetError("You can only break chips you have into a smaller color.")
        wallet.exchange(break_chips(wallet.chips, color, count, into))
    else:
        if not any(o["into"] == into and count <= o["count"] for o in offered["color_up"]):
            raise BetError("You don't have enough smaller chips for that.")
        wallet.exchange(color_up(wallet.chips, into, count))


def break_chips(chips: Chips, color: str, count: int, into: str) -> Chips:
    """Swap `count` chips of `color` for smaller `into` chips, with any remainder in the fewest chips."""
    remaining = chips - Chips({color: count})
    target, rest = divmod(CHIP_VALUES[color] * count, CHIP_VALUES[into])
    return remaining + Chips({into: target}) + Chips.make_change(rest)


def smaller_than(chips: Chips, color: str) -> Chips:
    return Chips({c: chips[c] for c in COLORS if CHIP_VALUES[c] < CHIP_VALUES[color]})


def color_up(chips: Chips, into: str, count: int) -> Chips:
    """Combine smaller chips into `count` chips of `into`."""
    smaller = smaller_than(chips, into)
    larger = chips - smaller
    _, rest = smaller.split_off(CHIP_VALUES[into] * count)
    return larger + rest + Chips({into: count})
