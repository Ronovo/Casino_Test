import { vi } from 'vitest';
import { tableContext } from '../../casino/web/static/js/table.js';
import lobby from '../fixtures/lobby.json';
import sessions from '../fixtures/session.json';

export const CHIP_VALUES = sessions.visitor.chip_values;

/* The seated player as the server describes them, with anything given here in place of the server's. */
export function player(overrides = {}) {
  return { ...lobby.fresh.player, ...overrides };
}

/* A table screen's ctx with spies in place of its calls to the server. `visit` and `drawn` add to the state it
   starts with. */
export function makeCtx({ table = {}, betting = null, round = null, credits = 1000, chip = 5, visit = {}, drawn = {} } = {}) {
  const seat = { table: { title: 'Test Table', min_bet: 1, max_bet: 100, layout: {}, ...table }, betting, round,
    player: player({ credits }) };
  const ctx = tableContext(seat, CHIP_VALUES, { toast: vi.fn() });
  Object.assign(ctx.visit, { chip, ...visit });
  Object.assign(ctx.drawn, drawn);
  return Object.assign(ctx, { rerender: vi.fn(), start: vi.fn(), act: vi.fn(), repeat: vi.fn(), newRound: vi.fn() });
}

export function spot(key, overrides = {}) {
  return { key, name: key, pays: null, takes: 1, holds: 0, placed: true, ...overrides };
}

export function mount() {
  const el = document.createElement('div');
  document.body.append(el);
  return el;
}

/* Lets the requests and renders that are already under way finish. */
export async function settle() {
  for (let i = 0; i < 8; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
}

export function click(el) {
  el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
}

export function rightClick(el) {
  el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
}

export function byText(root, selector, text) {
  return [...root.querySelectorAll(selector)].find((el) => el.textContent.includes(text));
}

/* Requests the page makes with fetch are answered from `routes`, keyed by "METHOD path". */
export function fakeServer(routes = {}) {
  const calls = [];
  const fetch = vi.fn(async (url, options = {}) => {
    const method = options.method || 'GET';
    const path = String(url).replace(/^api\//, '');
    const body = options.body === undefined ? undefined : JSON.parse(options.body);
    calls.push({ method, path, body });
    const handler = routes[`${method} ${path}`];
    if (!handler) {
      return reply(404, { error: 'Not found.' });
    }
    const result = typeof handler === 'function' ? await handler(body) : handler;
    return typeof result?.json === 'function' ? result : reply(200, result);
  });
  vi.stubGlobal('fetch', fetch);
  return { fetch, calls, routes };
}

export function reply(status, body) {
  return { ok: status >= 200 && status < 300, status, json: async () => body };
}
