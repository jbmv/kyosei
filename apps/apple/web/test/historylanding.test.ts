// Run with `npm test`. The History landing page lists the project's sessions below the search
// field (KYO-995): the drawer's rows in the drawer's order, hidden while the drawer is docked
// open, and a note for a project with no session. A machine with no Chrome skips these.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { META, SHIFT, openPage, type Page } from "./chrome.ts";

let page: Page | null = null;
before(async () => { page = await openPage(); });
after(async () => { await page?.close(); });

async function open(sessions: unknown[]): Promise<Page> {
  const opened = page!;
  await opened.reload();
  await opened.run(`(() => {
    window.kyo.project({ project: "p", scope: "server/p" });
    window.kyo.menu({ project: "p", current: "S1", changes: null, sessions: { sessions: ${JSON.stringify(sessions)} } });
  })()`);
  await opened.press("f", META | SHIFT);
  return opened;
}

const sessions = [
  { session_id: "S0", title: "Earlier", live: false, first_seen: "2025-12-31T00:00:00Z", remote_control_url: null, prompts: 1 },
  { session_id: "S1", title: "Today", live: true, first_seen: "2026-01-01T00:00:00Z", remote_control_url: null, prompts: 3 },
];

const rows = (id: string) => `[...document.querySelectorAll("#${id} .mention-row")].map((e) => e.dataset.session + ":" + e.querySelector(".mention-name").textContent)`;

test("the landing lists the drawer's sessions in its order, and a press opens one", async (t) => {
  if (!page) return t.skip("no Chrome on this machine");
  const opened = await open(sessions);
  const lists = await opened.run<{ landing: string[]; drawer: string[]; shown: boolean }>(`({
    landing: ${rows("history-landing-sessions")},
    drawer: ${rows("history-sessions")},
    shown: getComputedStyle(document.getElementById("history-landing")).display !== "none",
  })`);
  assert.deepEqual(lists.landing, ["S1:Today", "S0:Earlier"]);
  assert.deepEqual(lists.landing, lists.drawer);
  assert.equal(lists.shown, true);
  await opened.run(`window.posted.length = 0; document.querySelector('#history-landing-sessions [data-session="S0"]').click()`);
  const view = await opened.run<boolean>(`!document.getElementById("history-reader").hidden`);
  assert.equal(view, true, "the press opens the session in the reader");
});

test("with the drawer docked open the landing does not repeat the list", async (t) => {
  if (!page) return t.skip("no Chrome on this machine");
  const opened = await open(sessions);
  const shown = await opened.run<{ docked: boolean; shown: boolean }>(`(() => {
    document.getElementById("menu-icon").click();
    return {
      docked: document.body.classList.contains("dock-left"),
      shown: getComputedStyle(document.getElementById("history-landing")).display !== "none",
    };
  })()`);
  assert.deepEqual(shown, { docked: true, shown: false });
});

test("a project with no session says so on the landing", async (t) => {
  if (!page) return t.skip("no Chrome on this machine");
  const opened = await open([]);
  const text = await opened.run<string>(`document.getElementById("history-landing-sessions").textContent`);
  assert.equal(text, "No session yet.");
});

test("a search puts the list away, and clearing it brings the list back", async (t) => {
  if (!page) return t.skip("no Chrome on this machine");
  const opened = await open(sessions);
  const shown = `getComputedStyle(document.getElementById("history-landing")).display !== "none"`;
  await opened.type("anchor");
  assert.equal(await opened.run<boolean>(shown), false);
  await opened.run(`(() => {
    const field = document.querySelector(".history-search");
    field.value = "";
    field.dispatchEvent(new Event("input", { bubbles: true }));
  })()`);
  assert.equal(await opened.run<boolean>(shown), true);
});
