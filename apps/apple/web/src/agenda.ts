// The session's task list (KYO-771), as the composer draws it above its prompts: what the
// bubble shows for each frame the app hands the page, and the list a change by the person
// saves. It holds no state and touches no element, so that it can be tested without a page.
//
// The list is kept by `kyo serve`. The person and the orchestrator both write it, and the
// server refuses a device's change to an item of the orchestrator's, so nothing here offers
// one: an orchestrator's item is drawn with its state and takes no press.
//
// KYO-996: an item of the person's may be anchored to one place to go back to, in the shape
// the composer gives the anchor of an unsent prompt's paragraph, so that the page draws and
// opens it as it does that one.

import type { FilePlace, RecordPlace } from "./marks";

/**
 * A range of a prompt (`key` `t:<uuid>`) or a reply (`r:<message id>`) of a session, counted
 * in code points, as the composer anchors a paragraph to it. `words` is what its chip shows.
 */
export interface ChatAnchor {
  kind: "anchor"; key: string; session: string; start: number; end: number; words: string; exact?: boolean;
}

/** The place an item is anchored to. */
export type ItemAnchor = ChatAnchor | RecordPlace | FilePlace;

export interface AgendaItem {
  id: string;
  text: string;
  author: "person" | "orchestrator";
  checked: boolean;
  /** KYO-996: the place the item is anchored to; absent or null when it is anchored to none. */
  anchor?: ItemAnchor | null;
}

/** What the app says of the followed session's list. */
export type AgendaFrame =
  /** No live session is followed, so there is no list to show. */
  | { state: "absent" }
  /** The list could not be read, for a reason the person can act on. */
  | { state: "unavailable"; why: string }
  /** The list as the server holds it. `saved` says this is the answer to a save. */
  | { state: "shown"; session_id: string; items: AgendaItem[]; etag: string | null; saved?: boolean };

/** One change the person makes from the bubble. */
export type Change =
  | { kind: "add"; text: string }
  | { kind: "edit"; id: string; text: string }
  | { kind: "check"; id: string; checked: boolean }
  | { kind: "remove"; id: string }
  /** KYO-996: anchors the item to a place, or with null takes its anchor away. */
  | { kind: "anchor"; id: string; anchor: ItemAnchor | null };

/**
 * An item as a save sends it: the server reads `id`, `text`, `checked` and `anchor` and nothing
 * else. An item sent without `anchor` keeps the anchor the server holds; null removes it.
 */
export interface SentItem {
  id?: string;
  text: string;
  checked?: boolean;
  anchor?: ItemAnchor | null;
}

export interface Row {
  id: string;
  text: string;
  checked: boolean;
  /** Whether the person wrote it, and so may edit, check and remove it here. */
  mine: boolean;
  /** Whose it is, as the bubble says it. */
  whose: string;
  /** The place it is anchored to, which its row shows and opens (KYO-996); null for none. */
  anchor: ItemAnchor | null;
}

export interface AgendaView {
  /** Whether the bubble is drawn at all. */
  shown: boolean;
  /** Why the list is not shown, in the bubble's one line; null when it is. */
  why: string | null;
  /**
   * The rows to draw, the person's first and then the orchestrator's, each group in the
   * list's own order. A checked item is left out unless completed items are being shown, and
   * then follows the unchecked ones of its group.
   */
  rows: Row[];
  /**
   * The index in `rows` the divider is drawn before: where the orchestrator's rows begin, when
   * there are any. The person's field for adding an item stands just above it, at the end of
   * the person's group, since it is theirs (KYO-781.c3); null when the orchestrator has no rows.
   */
  dividerAt: number | null;
  /** How many checked items the list holds, of whoever's; the control states it. */
  completed: number;
  /** Whether the checked items are drawn. */
  showCompleted: boolean;
  /** Whether the person can add an item. */
  canAdd: boolean;
}

/** The longest text the server takes for one item. */
export const MAX_TEXT = 500;

/** The bubble for the last frame the app sent; null before any has arrived. */
export function agendaView(frame: AgendaFrame | null, showCompleted = false): AgendaView {
  const none = { rows: [], dividerAt: null, completed: 0, showCompleted: false, canAdd: false };
  if (!frame || frame.state === "absent") return { shown: false, why: null, ...none };
  if (frame.state === "unavailable") return { shown: true, why: frame.why, ...none };
  const row = (item: AgendaItem): Row => ({
    id: item.id,
    text: item.text,
    checked: item.checked,
    mine: item.author === "person",
    // The label matches the list's summary, "N of Claude's" (KYO-925, 2026-11-13).
    whose: item.author === "person" ? "you" : "Claude",
    anchor: item.anchor ?? null,
  });
  const completed = frame.items.filter((item) => item.checked).length;
  // Within a group the list's own order holds: the unchecked items, then, when they are
  // shown, the checked ones.
  const group = (author: AgendaItem["author"]): Row[] => {
    const own = frame.items.filter((item) => item.author === author);
    return [...own.filter((item) => !item.checked), ...(showCompleted ? own.filter((item) => item.checked) : [])].map(row);
  };
  const mine = group("person");
  const theirs = group("orchestrator");
  return {
    shown: true,
    why: null,
    rows: [...mine, ...theirs],
    dividerAt: theirs.length > 0 ? mine.length : null,
    completed,
    showCompleted,
    canAdd: true,
  };
}

/** How many of the person's items the collapsed list draws. */
export const PEEK_ITEMS = 3;

/**
 * The list as it is drawn while another section of the composer is in use (KYO-925, KYO-931):
 * the first three of the person's unchecked items in the list's order, then one line naming
 * what is not shown, as "2 more of yours, 4 of Claude's…". A group with nothing left unshown
 * is not named, and the line is empty when nothing is left to name after the items. With none
 * of the person's items left, the line is the whole of it: "2 of Claude's…", "Every reminder
 * is done…" or "No reminders…". The line of a list that cannot be read is why; with no list,
 * both are empty.
 */
export function agendaPeek(frame: AgendaFrame | null): { items: AgendaItem[]; line: string } {
  if (!frame || frame.state === "absent") return { items: [], line: "" };
  if (frame.state === "unavailable") return { items: [], line: frame.why };
  const left = (author: AgendaItem["author"]) => frame.items.filter((item) => item.author === author && !item.checked);
  const mine = left("person");
  const theirs = left("orchestrator").length;
  const items = mine.slice(0, PEEK_ITEMS);
  const more = mine.length - items.length;
  const parts = [
    ...(more ? [`${more} more of yours`] : []),
    ...(theirs ? [`${theirs} of Claude's`] : []),
  ];
  if (parts.length) return { items, line: `${parts.join(", ")}…` };
  if (items.length) return { items, line: "" };
  return { items, line: frame.items.length ? "Every reminder is done…" : "No reminders…" };
}

/** One line of typed text as an item holds it, or null when it holds nothing. */
export function itemText(typed: string): string | null {
  const text = typed.split(/\s+/).filter(Boolean).join(" ").slice(0, MAX_TEXT);
  return text || null;
}

/**
 * The whole list to save after `change`, or null when the change is not the person's to make
 * or changes nothing. Every other item is sent as it was read, which is what the server asks
 * of an item of the orchestrator's.
 */
export function listAfter(items: AgendaItem[], change: Change): SentItem[] | null {
  // An item's anchor is sent as it was read, so an edit or a check keeps it (KYO-996).
  const sent: SentItem[] = items.map((item) => ({
    id: item.id, text: item.text, checked: item.checked, ...(item.anchor ? { anchor: item.anchor } : {}),
  }));
  if (change.kind === "add") {
    const text = itemText(change.text);
    return text === null ? null : [...sent, { text }];
  }
  const index = items.findIndex((item) => item.id === change.id);
  if (index < 0 || items[index].author !== "person") return null;
  if (change.kind === "remove") return sent.filter((_, at) => at !== index);
  if (change.kind === "anchor") {
    if (JSON.stringify(items[index].anchor ?? null) === JSON.stringify(change.anchor)) return null;
    sent[index].anchor = change.anchor;
    return sent;
  }
  if (change.kind === "check") {
    if (items[index].checked === change.checked) return null;
    sent[index].checked = change.checked;
    return sent;
  }
  const text = itemText(change.text);
  if (text === null || text === items[index].text) return null;
  sent[index].text = text;
  return sent;
}

/** What the server answered to a save it refused, as the app hands it to the page. */
export interface Refusal {
  status: number;
  /** The server's sentence, when it sent one. */
  error?: string | null;
}

/**
 * What the bubble says of a refused save. A stale save is the common one: the orchestrator or
 * another device saved first, the list on the screen is now the newer one, and what the
 * person typed is still in its field.
 */
export function refusalText(refusal: Refusal): string {
  if (refusal.status === 412) {
    return "The list changed before this was saved. It is shown as it is now, and your change was not made; press Return to make it again.";
  }
  if (refusal.status === 0) return "The server was not reached, so the list was not saved.";
  return refusal.error ?? `The list was not saved (HTTP ${refusal.status}).`;
}

/**
 * The anchor an item takes for a place the chat, the History reader, a record or the Files
 * view offers (KYO-996): the place's own fields. A file's lines as the view showed them, which
 * a sent prompt keeps to say later whether the file still holds them (KYO-977), are left out,
 * since an item is followed and never sent.
 */
export function itemAnchor(place: ItemAnchor): ItemAnchor {
  if (place.kind === "anchor") {
    const { kind, key, session, start, end, words, exact } = place;
    return { kind, key, session, start, end, words, ...(exact === undefined ? {} : { exact }) };
  }
  if (place.kind === "record") return { kind: "record", id: place.id, words: place.words };
  const { root, path, session, lines, chars, words } = place;
  return {
    kind: "path", root, path, lines, words,
    ...(chars ? { chars } : {}), ...(session ? { session } : {}),
  };
}

/** The person's unchecked items in the list's order: those a place can be anchored to from a menu. */
export function anchorableItems(frame: AgendaFrame | null): AgendaItem[] {
  if (frame?.state !== "shown") return [];
  return frame.items.filter((item) => item.author === "person" && !item.checked);
}

/** What an anchor's chip says: its words, or what it names where it has none. */
export function anchorWords(anchor: ItemAnchor): string {
  if (anchor.words.trim()) return anchor.words;
  if (anchor.kind === "record") return anchor.id;
  if (anchor.kind === "path") return `${anchor.path}:${anchor.lines[0]}`;
  return anchor.key.startsWith("r:") ? "a reply" : "a prompt";
}
