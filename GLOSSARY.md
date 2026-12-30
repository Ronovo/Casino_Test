# Ronovo's Casino

The words this project uses for a casino played in the browser: where a character sits, what they put on the felt
and what it becomes.

## Language

**Floor**:
The tables of the casino and the **Seats** of the characters playing at them.
_Avoid_: Lobby, which is the screen that lists the tables

**Seat**:
One character's place on the **Floor**: their **Rack**, their rounds in progress and the notices waiting for them.
_Avoid_: Session, player state

**Login**:
An account signed in from one browser, which says who is asking and which character they have chosen.
_Avoid_: Session

**Spot**:
A place on the felt that takes chips, such as the Ante, a roulette number or a horse's Win.
_Avoid_: Bet type, box, field

**Stake**:
The chips a player puts on a **Spot**.
_Avoid_: Wager

**Bet**:
A **Stake** on a **Spot** once the round has taken it, settled as a win, a loss or a push.
_Avoid_: Wager, slip

**Rack**:
The chips a character holds.
_Avoid_: Balance, bankroll

**Season**:
One racing championship, from its first race to its champion.
_Avoid_: Campaign, league
