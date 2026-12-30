import { add, h } from '../dom.js';
import { actionBar, betBar, betSlip, byKey, handEl, lockedSpot, seatEl, settleRound, spotEl } from '../ui.js';

/* A spot printed on the felt with nothing on it yet. */
function ghostSpot(name) {
  return h('div', { class: 'spot ghost' }, h('span', { class: 'spot-name' }, name));
}

/* The printed UTH layout: Trips on the left, Ante, Blind and Play in the middle, Pairs Bonus on the right. */
function spotsEl(trips, core, pairs) {
  return h('div', { class: 'spots uth-spots' },
    h('div', { class: 'uth-side' }, trips), h('div', { class: 'uth-core' }, core), h('div', { class: 'uth-side' }, pairs));
}

function boardEl(body) {
  return h('div', { class: 'uth-board' }, body,
    h('div', { class: 'uth-strip' }, h('span', { class: 'flop' }, 'Flop'), h('span', null, 'Turn'), h('span', null, 'River')));
}

/* The dealer's hand lies beside the community cards. */
function topEl(dealerSeat, board) {
  return h('div', { class: 'hands uth-top' }, dealerSeat, boardEl(board));
}

const HOLD_MS = 2500;

export function render(ctx, mount) {
  const { round, table } = ctx;
  const spots = byKey(table.layout.spots);
  const felt = h('div', { class: 'felt blue cardfelt uth' });

  if (!round) {
    const slip = betSlip(ctx);
    const side = (key) => spotEl(ctx, slip, key, spots[key].name, 'side bet');
    add(mount,
      betBar(ctx, slip, { label: 'Deal', ready: slip.get('ante') > 0, onDeal: () => ctx.start({ ...slip.stakes }) }),
      felt,
      h('p', { class: 'hint' }, 'The Ante places a matching Blind, and you need one more Ante in your rack for a Play bet. Trips and Pairs Bonus are optional.'));
    add(felt,
      spotsEl(
        side('trips'),
        [spotEl(ctx, slip, 'ante', spots.ante.name, `pays ${spots.ante.pays}`),
          lockedSpot(ctx, spots.blind.name, slip.get('ante'), `matches ${spots.ante.name}`), ghostSpot(spots.play.name)],
        side('pairs')),
      topEl(seatEl('Dealer', null, h('div', { class: 'hand' }), 'dealer'),
        h('div', { class: 'hand spread uth-slots' }, Array.from({ length: 5 }, () => h('div', { class: 'uth-slot' })))),
      table.layout.felt.map((line) => h('div', { class: 'felt-legend' }, line)));
    return 0;
  }

  const opening = !ctx.drawn.cards.player;
  const player = handEl(ctx, 'player', round.player, { step: 300 });
  const board = handEl(ctx, 'board', round.board, { start: opening ? 750 : 0, step: opening ? 110 : 260, spread: true });
  const dealer = handEl(ctx, 'dealer', round.dealer, { start: opening ? 150 : board.until, step: opening ? 300 : 350 });
  const reveal = round.finished ? dealer.until + 300 : 0;
  const placed = (key) => (round.bets[key] ? lockedSpot(ctx, spots[key].name, round.bets[key]) : ghostSpot(spots[key].name));

  if (!round.finished) {
    add(mount, actionBar(ctx, round));
  }
  add(mount, felt);
  add(felt,
    spotsEl(placed('trips'), ['ante', 'blind', 'play'].map(placed), placed('pairs')),
    seatEl('You', { label: round.player_hand }, player.el),
    topEl(seatEl('Dealer', round.dealer_hand && { label: round.dealer_hand }, dealer.el, 'dealer'),
      seatEl(round.street, null, board.el)));
  if (round.finished) {
    settleRound(ctx, felt, round, { delay: reveal, hold: HOLD_MS });
  }
  return reveal;
}
