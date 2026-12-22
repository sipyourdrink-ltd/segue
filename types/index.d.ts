// What segue keeps with a conversation: the user's own messages, so that a compaction can put them back verbatim.

/** One submission. Somebody else's leaves only its `id` and `by`. */
export type SegueEntry = {
  /** A hash of the whole text, by which the message is found in the transcript again. */
  id: string;
  /** The message, with secrets masked; when its middle is cut, only its beginning. Empty for somebody else's. */
  text: string;
  /** The end of a message whose middle is cut, and how long the whole was. */
  tail?: string;
  size?: number;
  /** The card that holds the whole of a cut message. */
  card?: string;
  /** A secret in the text is masked: it is not word for word what was written. */
  isMasked?: true;
  /** What a very short reply answered: the end of the agent's message before it. */
  to?: string;
  /** Typed while a turn was running: the transcript that a compaction hook gets leaves it out. */
  isMidTurn?: true;
  /** The host does not say who sent it. */
  unverified?: true;
  /** Who sent it, when it was not the person: the engine's name for the origin. */
  by?: string;
  /** The person's, but its text no longer fits here: the transcript has it until the next compaction, then a card. */
  isGone?: true;
};

/** A task notification: the task it closes, and what it says of it. */
export type SegueNotice = { id: string; text: string };

/** The record of a session, kept by the engine with the conversation (`$.state`, `lasts: "transcript"`). */
export type SegueLog = {
  own: SegueEntry[];
  /** Task notifications. One that reached a running turn is not in the transcript a compaction hook gets. */
  notices: SegueNotice[];
  /** How many compactions have put the record together. */
  round: number;
  /** How many of the person's messages are in the cards only. */
  gone: number;
  /** The last card written in this conversation. */
  card: string;
  /** The task tracker as it stood at the last compaction, and those of its calls that stayed in the conversation. */
  tracker: { text: string; status: string }[];
  applied: string[];
};

declare module "claude-code" {
  interface PluginState {
    segue: { log: SegueLog };
  }
}
