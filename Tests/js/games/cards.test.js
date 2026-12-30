import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';
import { render as baccarat } from '../../../casino/web/static/js/games/baccarat.js';
import { render as blackjack } from '../../../casino/web/static/js/games/blackjack.js';
import { render as poker } from '../../../casino/web/static/js/games/poker.js';
import baccaratReplies from '../../fixtures/baccarat.json';
import blackjackReplies from '../../fixtures/blackjack.json';
import pokerReplies from '../../fixtures/poker.json';
import { byText, click, makeCtx, mount } from '../helpers.js';

// How long the finished table stays up after the reveal before the result takes its place.
const HOLD = 2500;
const BACCARAT_HOLD = 5000;

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

function redraw(render, ctx, el) {
  el.replaceChildren();
  return render(ctx, el);
}

/* The order things sit in on the screen: the bar above the felt, the hint below it. */
function order(el) {
  return [...el.children].map((child) => child.className.split(' ')[0]);
}

/* Lets the reveal pass, then checks the result has taken the felt's place. */
function settled(el, reveal) {
  vi.advanceTimersByTime(reveal);
  expect(el.querySelector('.felt')).toBeNull();
  return el.querySelector('.result');
}

describe('baccarat', () => {
  const { table } = baccaratReplies.seat;

  it('takes bets and deals', () => {
    const ctx = makeCtx({ table });
    const el = mount();
    expect(baccarat(ctx, el)).toBe(0);
    expect(order(el)).toEqual(['bet-bar', 'felt']);
    expect(el.querySelector('.felt').lastChild.className).toBe('hint');
    expect(el.querySelector('.bac-player .spot').textContent).toContain('Playerpays 1:1');
    expect([...el.querySelectorAll('.bac-strip .spot .spot-name')].map((s) => s.textContent)).toEqual(['Dragon 7 bonus', 'Tie', 'Panda 8 bonus']);
    click(byText(el, '.spot', 'Player'));
    redraw(baccarat, ctx, el);
    click(byText(el, 'button', 'Deal'));
    expect(ctx.start).toHaveBeenCalledWith({ player: 5 });
  });

  it('deals Player and Banker alternately and names the winner once the cards are down', () => {
    const { round } = baccaratReplies.tie;
    const el = mount();
    expect(baccarat(makeCtx({ table, round }), el)).toBe(3000);
    expect(order(el)).toEqual(['felt']);
    expect(el.querySelector('.bac-winner').textContent).toBe('Tie');
    expect([...el.querySelectorAll('.spot.locked .spot-name')].map((s) => s.textContent)).toEqual(['Banker', 'Tie']);
    expect(el.querySelector('.bac-tie .bac-win').style.animationDelay).toBe('3000ms');
    expect(el.querySelector('.bac-boxes .bac-win')).toBeNull();
    vi.advanceTimersByTime(3000 + BACCARAT_HOLD - 1);
    expect(el.querySelector('.bac-winner')).toBeTruthy();
    expect(settled(el, 1).querySelector('.banner').textContent).toContain('YOU WIN');
  });

  it('outlines the winning box once the cards are down', () => {
    const el = mount();
    baccarat(makeCtx({ table, round: baccaratReplies.banker.round }), el);
    expect(el.querySelector('.bac-banker .bac-win.late')).toBeTruthy();
    expect(el.querySelector('.bac-player .bac-win')).toBeNull();
    expect(el.querySelector('.bac-tie .bac-win')).toBeNull();
    expect(el.querySelectorAll('.spot.locked')).toHaveLength(1);
  });
});

describe('blackjack', () => {
  const { table } = blackjackReplies.seat;

  it('takes a bet and deals', () => {
    const ctx = makeCtx({ table });
    const el = mount();
    expect(blackjack(ctx, el)).toBe(0);
    expect(order(el)).toEqual(['bet-bar', 'felt', 'hint']);
    expect(order(el.querySelector('.felt'))).toEqual(['spots', 'seat', 'bj-legend']);
    expect(el.querySelector('.bj-arc').textContent).toBe('Blackjack pays 3 to 2');
    expect(el.querySelector('.bj-rule').textContent).toBe('Dealer must hit soft 17 · Insurance pays 2 to 1');
    expect(el.querySelector('.bj-arc').style.getPropertyValue('--mid')).toBe('10');
    expect(el.querySelectorAll('.bj-arc span')[4].style.getPropertyValue('--i')).toBe('4');
    click(el.querySelector('.spot'));
    redraw(blackjack, ctx, el);
    click(byText(el, 'button', 'Deal'));
    expect(ctx.start).toHaveBeenCalledWith({ bet: 5 });
  });

  it('shows one hand waiting for a move', () => {
    const el = mount();
    expect(blackjack(makeCtx({ table, round: blackjackReplies.playing.round }), el)).toBe(0);
    expect(order(el)).toEqual(['actions', 'felt']);
    expect(order(el.querySelector('.felt'))).toEqual(['hands', 'seat', 'bj-legend']);
    expect(el.querySelector('.seat.active .seat-label').textContent).toContain('You');
    expect(byText(el, 'button', 'Hit')).toBeTruthy();
  });

  it('shows the insurance stake under the dealer once it is taken', () => {
    const el = mount();
    blackjack(makeCtx({ table, round: blackjackReplies.insured.round }), el);
    expect([...el.querySelectorAll('.spot.locked .spot-name')].map((s) => s.textContent)).toEqual(['Bet', 'Insurance']);
    expect(byText(el, '.spot.locked', 'Insurance').textContent).toContain('5 cr');
  });

  it('shows split hands, the one in play and the one waiting', () => {
    const el = mount();
    blackjack(makeCtx({ table, round: blackjackReplies.split.round, drawn: { cards: { dealer: ['9C', null] } } }), el);
    expect(el.querySelector('.seat.active').textContent).toContain('Hand 1');
    expect(el.querySelector('.seat.waiting').textContent).toContain('Hand 2');
    expect([...el.querySelectorAll('.hands .seat')].map((s) => s.style.getPropertyValue('--fan'))).toEqual(['-0.5', '0.5']);
  });

  it('reveals the dealer and the result after the last card', () => {
    const { round } = blackjackReplies.split_finished;
    const ctx = makeCtx({ table, round, visit: { lastBets: { bet: 10 } }, drawn: { cards: { dealer: ['9C', null] } } });
    const el = mount();
    const reveal = blackjack(ctx, el);
    expect(reveal).toBeGreaterThan(0);
    expect(order(el)).toEqual(['felt']);
    expect(el.querySelector('.seat.waiting')).toBeNull();
    expect(el.textContent).toContain('Doubled');
    expect(el.querySelector('.seat.dealer .pill.bust').textContent).toBe('26 BUST');
    expect(byText(el, 'button', 'Deal again')).toBeUndefined();
    vi.advanceTimersByTime(reveal);
    expect(el.querySelector('.felt')).toBeTruthy();
    expect(byText(settled(el, HOLD), 'button', 'Deal again').textContent).toBe('Deal again (10 cr)');
    ctx.visit.lastBets = null;
    settled(el, redraw(blackjack, ctx, el) + HOLD);
    expect(byText(el, 'button', 'Deal again').textContent).toBe('Deal again (0 cr)');
  });
});

describe('poker', () => {
  const { table } = pokerReplies.seat;

  it('needs an Ante, places the Blind and takes optional side bets', () => {
    const ctx = makeCtx({ table });
    const el = mount();
    expect(poker(ctx, el)).toBe(0);
    expect(order(el)).toEqual(['bet-bar', 'felt', 'hint']);
    expect(order(el.querySelector('.felt'))).toEqual(['spots', 'hands', 'felt-legend', 'felt-legend']);
    expect(order(el.querySelector('.uth-top'))).toEqual(['seat', 'uth-board']);
    expect(byText(el, 'button', 'Deal').disabled).toBe(true);
    for (const name of ['Trips', 'Ante', 'Pairs Bonus']) {
      redraw(poker, ctx, el);
      click(byText(el, '.spot', name));
    }
    redraw(poker, ctx, el);
    expect(byText(el, '.spot', 'Blind').textContent).toContain('matches Ante');
    expect(byText(el, '.spot', 'Blind').textContent).toContain('5 cr');
    expect(byText(el, '.spot', 'Ante').textContent).toContain('pays 1:1');
    expect([...el.querySelectorAll('.felt > .felt-legend')].map((line) => line.textContent)).toEqual(table.layout.felt);
    expect(el.querySelector('.uth-core .spot.ghost').textContent).toBe('Play');
    expect(el.querySelectorAll('.uth-slot')).toHaveLength(5);
    expect(el.querySelector('.bet-total').textContent).toBe('Bet 20 cr');
    click(byText(el, 'button', 'Deal'));
    expect(ctx.start).toHaveBeenCalledWith({ ante: 5, trips: 5, pairs: 5 });
  });

  it('keeps the dealer and the rest of the board face down mid-hand', () => {
    const el = mount();
    expect(poker(makeCtx({ table, round: pokerReplies.playing.round }), el)).toBe(0);
    expect(order(el)).toEqual(['actions', 'felt']);
    expect(order(el.querySelector('.felt'))).toEqual(['spots', 'seat', 'hands']);
    expect(order(el.querySelector('.uth-top'))).toEqual(['seat', 'uth-board']);
    expect(el.querySelectorAll('.card.back')).toHaveLength(7);
    expect([...el.querySelectorAll('.spot.ghost .spot-name')].map((s) => s.textContent)).toEqual(['Trips', 'Play', 'Pairs Bonus']);
    expect([...el.querySelectorAll('.uth-core .spot .spot-name')].map((s) => s.textContent)).toEqual(['Ante', 'Blind', 'Play']);
    expect(byText(el, 'button', 'Check')).toBeTruthy();
  });

  it('turns the rest of the cards at the showdown', () => {
    const el = mount();
    const ctx = makeCtx({ table, round: pokerReplies.flop.round });
    poker(ctx, el);
    expect(el.querySelectorAll('.card.back')).toHaveLength(4);
    ctx.round = pokerReplies.finished.round;
    const reveal = redraw(poker, ctx, el);
    expect(reveal).toBeGreaterThan(0);
    expect(el.querySelector('.card.back')).toBeNull();
    expect(el.textContent).toContain('High Card, King');
    expect(el.querySelectorAll('.spot.locked')).toHaveLength(5);
    expect(el.querySelector('.spot.ghost')).toBeNull();
    expect(settled(el, reveal + HOLD).querySelector('.banner').textContent).toContain('YOU WIN');
  });
});
