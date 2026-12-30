import { afterEach, describe, expect, it, vi } from 'vitest';
import { GAMES, leaveTable, tableContext, tableScreen } from '../../casino/web/static/js/table.js';
import blackjack from '../fixtures/blackjack.json';
import lobby from '../fixtures/lobby.json';
import poker from '../fixtures/poker.json';
import { CHIP_VALUES, byText, click, fakeServer, player, reply, settle } from './helpers.js';

const TABLE = blackjack.seat.table;
const ROUND = blackjack.finished.round;

afterEach(() => {
  leaveTable();
  vi.unstubAllGlobals();
});

/* A ctx whose requests are answered by `answer`, and that records what it drew. */
function context(answer, seat = {}) {
  const page = { toast: vi.fn(), absorb: vi.fn(), fail: vi.fn(), request: vi.fn(answer), draw: vi.fn(() => 700) };
  const ctx = tableContext({ table: TABLE, betting: {}, round: null, player: player(), ...seat }, CHIP_VALUES, page);
  return { ctx, page };
}

describe('the state a table keeps', () => {
  it('starts with the smallest chip the table takes and nothing on the felt', () => {
    const { ctx } = context();
    expect(ctx.visit).toEqual({ stakes: {}, chip: 1, lastBets: null });
    expect(ctx.drawn).toEqual({ cards: {}, shown: false });
    expect(context(null, { table: { ...TABLE, min_bet: 10 } }).ctx.visit.chip).toBe(25);
    expect(context(null, { table: { ...TABLE, min_bet: 5000 } }).ctx.visit.chip).toBe(1);
  });

  it('keeps what belongs to the visit when a round starts, and wipes what the last round drew', async () => {
    const { ctx, page } = context(async () => ({ ...blackjack.finished, betting: { race: 2 }, player: player({ credits: 990 }) }));
    Object.assign(ctx.visit, { stakes: { bet: 10 }, chip: 100, tab: 'standings' });
    Object.assign(ctx.drawn, { cards: { dealer: ['9C', null] }, shown: true });
    await ctx.start({ bet: 10 });
    expect(page.request).toHaveBeenCalledWith('start', { bets: { bet: 10 } });
    expect(ctx.visit).toEqual({ stakes: { bet: 10 }, chip: 100, tab: 'standings', lastBets: { bet: 10 } });
    expect(ctx.drawn).toEqual({ cards: {}, shown: false });
    expect([ctx.round, ctx.betting, ctx.player.credits, ctx.busy]).toEqual([ROUND, { race: 2 }, 990, false]);
    expect(page.absorb).toHaveBeenCalledWith(expect.objectContaining({ round: ROUND }), 700);

    ctx.drawn.shown = true;
    await ctx.repeat();
    expect(page.request).toHaveBeenLastCalledWith('start', { bets: { bet: 10 } });
    expect(ctx.drawn.shown).toBe(false);
  });

  it('keeps what a round has drawn through its moves, and wipes it when the round is cleared away', async () => {
    const { ctx, page } = context(async () => blackjack.finished, { round: blackjack.playing.round });
    ctx.drawn.cards.dealer = ['9C', null];
    ctx.visit.lastBets = { bet: 10 };
    await ctx.act('stand');
    expect(page.request).toHaveBeenCalledWith('act', { action: 'stand' });
    expect(ctx.drawn.cards).toEqual({ dealer: ['9C', null] });
    ctx.newRound();
    expect([ctx.round, ctx.drawn, ctx.visit.lastBets]).toEqual([null, { cards: {}, shown: false }, { bet: 10 }]);
    expect(page.draw).toHaveBeenCalledTimes(2);
  });

  it('sends one request at a time, and reports one that fails', async () => {
    let answer;
    const { ctx, page } = context(() => new Promise((resolve, reject) => { answer = { resolve, reject }; }));
    const first = ctx.act('hit');
    await ctx.act('hit');
    expect(page.request).toHaveBeenCalledOnce();
    const refused = new Error('That move is not available right now.');
    answer.reject(refused);
    await first;
    expect(page.fail).toHaveBeenCalledWith(refused);
    expect(ctx.busy).toBe(false);
    expect(page.draw).not.toHaveBeenCalled();
  });

  it('leaves everything alone when the answer comes back after the player has left', async () => {
    const { ctx, page } = context(async () => null);
    ctx.drawn.shown = true;
    await ctx.start({ bet: 10 });
    expect([ctx.round, ctx.visit.lastBets, ctx.drawn.shown, ctx.busy]).toEqual([null, null, true, false]);
    expect(page.absorb).not.toHaveBeenCalled();
  });
});

describe('the table screen', () => {
  function page(overrides = {}) {
    document.body.innerHTML = '<main id="screen"></main>';
    return { screen: document.getElementById('screen'), chipValues: CHIP_VALUES, current: () => true, leave: vi.fn(),
      toast: vi.fn(), absorb: vi.fn(), fail: vi.fn(), showModal: vi.fn(), ...overrides };
  }

  function seat(round = null) {
    return { ...blackjack.seat, round };
  }

  /* What the rules button puts in the dialog. */
  function openRules(app) {
    click(byText(app.screen, 'button', 'Rules & payouts'));
    const rules = document.createElement('div');
    rules.append(...app.showModal.mock.calls[0][0].flat(Infinity).filter((node) => node?.nodeType));
    return rules;
  }

  it('has a renderer for every game', () => {
    expect(Object.keys(GAMES)).toEqual(['blackjack', 'poker', 'baccarat', 'gtn', 'roulette', 'racing']);
    expect(Object.values(GAMES).every((render) => typeof render === 'function')).toBe(true);
  });

  it('draws the table, its limits and its rules', async () => {
    fakeServer({ 'GET tables/blackjack': seat() });
    const app = page();
    await tableScreen('blackjack', app);
    expect(app.absorb).toHaveBeenCalledWith(seat());
    expect(app.screen.querySelector('.table-head').textContent).toContain('BlackjackLimits 1 cr to 10,000 cr');
    expect(app.screen.querySelector('.stage .chip.on').textContent).toBe('1');
    const rules = openRules(app);
    expect(rules.textContent).toContain('Table limits 1 cr to 10,000 cr');
    expect(rules.querySelectorAll('.rules-page')).toHaveLength(TABLE.rules.length);
    expect(rules.querySelector('.rules-page p').textContent).toBe(TABLE.rules[0][0]);
    expect(rules.querySelector('.pay-row').textContent).toBe('Win1:1');
    expect(rules.querySelector('.paytable strong')).toBeNull();
    click(byText(app.screen, 'button', '← Tables'));
    expect(app.leave).toHaveBeenCalledOnce();
  });

  it('heads each part of a paytable that has several', async () => {
    fakeServer({ 'GET tables/ultimate_holdem': poker.seat });
    const app = page();
    await tableScreen('ultimate_holdem', app);
    expect([...openRules(app).querySelectorAll('.paytable strong')].map((title) => title.textContent))
      .toEqual(['Ante and Play', 'Blind (when you win)', 'Trips', 'Pairs Bonus (starting hand)']);
  });

  it('draws nothing when the player has moved on before the table arrives', async () => {
    fakeServer({ 'GET tables/blackjack': seat() });
    const app = page({ current: () => false });
    await tableScreen('blackjack', app);
    expect(app.screen.children).toHaveLength(0);
    expect(app.absorb).not.toHaveBeenCalled();
  });

  it('plays a bet through the server and drops an answer that arrives after the player left', async () => {
    let here = true;
    const server = fakeServer({ 'GET tables/blackjack': seat(),
      'POST tables/blackjack/start': reply(400, { error: 'The maximum stake is 100 cr.' }) });
    const app = page({ current: () => here });
    await tableScreen('blackjack', app);
    click(app.screen.querySelector('.spot'));
    click(byText(app.screen, 'button', 'Deal'));
    await settle();
    expect(server.calls.at(-1)).toEqual({ method: 'POST', path: 'tables/blackjack/start', body: { bets: { bet: 1 } } });
    expect(app.fail.mock.calls[0][0].message).toBe('The maximum stake is 100 cr.');

    server.routes['POST tables/blackjack/start'] = blackjack.finished;
    here = false;
    click(byText(app.screen, 'button', 'Deal'));
    await settle();
    expect(app.absorb).toHaveBeenCalledOnce();
    expect(byText(app.screen, 'button', 'Deal')).toBeTruthy();
  });

  it('tells the server the player got up, once, unless a round is still in play', async () => {
    const server = fakeServer({ 'GET tables/blackjack': seat(), 'POST tables/blackjack/leave': lobby.interrupted });
    const left = () => server.calls.filter((call) => call.path === 'tables/blackjack/leave').length;
    const app = page();
    await tableScreen('blackjack', app);
    leaveTable();
    leaveTable();
    await settle();
    expect(left()).toBe(1);
    expect(app.absorb).toHaveBeenLastCalledWith(lobby.interrupted);

    server.routes['GET tables/blackjack'] = seat(blackjack.playing.round);
    await tableScreen('blackjack', page());
    leaveTable();
    await settle();
    expect(left()).toBe(1);

    server.routes['GET tables/blackjack'] = seat();
    server.routes['POST tables/blackjack/leave'] = reply(500, {});
    const unlucky = page();
    await tableScreen('blackjack', unlucky);
    leaveTable();
    await settle();
    expect(unlucky.fail.mock.calls[0][0].message).toBe('Something went wrong.');
  });
});
