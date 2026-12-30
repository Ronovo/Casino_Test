import { api } from './api.js';
import { add, clear, h, limits } from './dom.js';
import { render as baccarat } from './games/baccarat.js';
import { render as blackjack } from './games/blackjack.js';
import { render as gtn } from './games/gtn.js';
import { render as poker } from './games/poker.js';
import { render as racing } from './games/racing.js';
import { render as roulette } from './games/roulette.js';

// By game key: draws that game's table for a ctx and returns how long its reveal takes, in ms.
export const GAMES = { blackjack, poker, baccarat, gtn, roulette, racing };

// Set while a table is on screen: tells the server the player got up from it.
let getUp = null;

export function leaveTable() {
  const leaving = getUp;
  getUp = null;
  if (leaving) {
    leaving();
  }
}

const freshFelt = () => ({ cards: {}, shown: false });

/* What a game draws from, and the state the table screen keeps between renders. That state has two lifetimes:
   `visit` lasts while the player sits at the table, and `drawn` only as long as one round is on the felt.
   `request(verb, data)` posts a bet or a move and resolves with the reply, or with null if the player has left
   the table by then. `draw(ctx)` renders the table and returns how long its reveal takes. */
export function tableContext(seat, chipValues, { toast, absorb, fail, request, draw }) {
  const smallest = Object.values(chipValues).find((value) => value >= seat.table.min_bet) || 1;

  async function send(verb, data, before) {
    if (ctx.busy) {
      return;
    }
    ctx.busy = true;
    try {
      const reply = await request(verb, data);
      if (!reply) {
        return;
      }
      if (before) {
        before();
      }
      ctx.round = reply.round;
      ctx.betting = reply.betting;
      ctx.player = reply.player;
      ctx.busy = false;
      absorb(reply, ctx.rerender());
    } catch (error) {
      fail(error);
    } finally {
      ctx.busy = false;
    }
  }

  const ctx = {
    table: seat.table,
    betting: seat.betting,
    round: seat.round,
    player: seat.player,
    chipValues,
    visit: { stakes: {}, chip: smallest, lastBets: null },
    drawn: freshFelt(),
    busy: false,
    toast,
    rerender: () => draw(ctx),
    start: (bets) => send('start', { bets }, () => {
      ctx.visit.lastBets = bets;
      ctx.drawn = freshFelt();
    }),
    act: (action) => send('act', { action }),
    repeat: () => ctx.start(ctx.visit.lastBets),
    newRound() {
      ctx.round = null;
      ctx.drawn = freshFelt();
      ctx.rerender();
    },
  };
  return ctx;
}

function rulesEl(table) {
  return [
    h('h2', null, table.title),
    h('p', { class: 'muted' }, `Table limits ${limits(table)}`),
    table.rules.map((page) => h('div', { class: 'rules-page' }, page.map((line) => h('p', null, line)))),
    h('h3', { style: { marginTop: '18px' } }, 'Payouts'),
    h('div', { class: 'paytable' }, table.paytable.map((section) => h('div', null,
      section.title && h('strong', null, section.title),
      section.rows.map((row) => h('div', { class: 'pay-row' }, h('span', null, row[0]), h('span', null, row[1])))))),
  ];
}

/* `app` is what the screen needs from the page around it: the `screen` element to draw in, the `chipValues`,
   `current()` (false once the player has moved to another screen), `leave()` (back to the lobby), and the page's
   `toast`, `absorb`, `fail` and `showModal`. */
export async function tableScreen(key, app) {
  const path = `tables/${encodeURIComponent(key)}`;
  const body = await api.get(path);
  if (!app.current()) {
    return;
  }
  app.absorb(body);
  const mount = h('div', { class: 'stage' });
  const ctx = tableContext(body, app.chipValues, {
    toast: app.toast,
    absorb: app.absorb,
    fail: app.fail,
    request: async (verb, data) => {
      const reply = await api.post(`${path}/${verb}`, data);
      return app.current() ? reply : null;
    },
    draw: () => GAMES[body.table.game](ctx, clear(mount)),
  });

  getUp = () => {
    if (!ctx.round || ctx.round.finished) {
      api.post(`${path}/leave`).then((reply) => app.absorb(reply), app.fail);
    }
  };

  add(clear(app.screen),
    h('div', { class: 'table-head' },
      h('button', { onclick: app.leave }, '← Tables'),
      h('h2', null, body.table.title),
      h('span', { class: 'muted' }, `Limits ${limits(body.table)}`),
      h('span', { class: 'spacer' }),
      h('button', { onclick: () => app.showModal(rulesEl(body.table)) }, 'Rules & payouts')),
    mount);
  ctx.rerender();
}
