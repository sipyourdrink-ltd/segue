// What segue keeps with a conversation: the user's own messages, so that a compaction can put them back verbatim.

/** One message of the person. */
export type SegueEntry = {
  /**
   * What tells it from every other: the beginning of its row's id in the transcript, the id of the call for a question
   * dialog, `t…` for one that has no row, `#…` for one read back from a log.
   */
  id: string;
  /** A hash of the whole text, the same wherever only its spaces differ. */
  sum: string;
  /** The message, with secrets masked; when its middle is cut, only its beginning. */
  text: string;
  /** The end of a message whose middle is cut, and how long the whole was. */
  tail?: string;
  size?: number;
  /** The card that holds the whole of a cut message. */
  card?: string;
  /** What a very short reply answered: the end of the agent's message before it. */
  to?: string;
  /** The transcript has had it since the last compaction. */
  isShown?: true;
  /** The last compaction left it in the conversation: which message behind the log it is. */
  below?: number;
  /** Whether the transcript has it is not known: it was sent while a compaction ran, or its row was not seen. */
  isUnplaced?: true;
  /** Its text no longer fits here; the transcript has it. */
  isGone?: true;
  /** A secret in the text is masked: it is not word for word what was written. */
  isMasked?: true;
  /** A block that reads like the host's own is left out of it. */
  isPart?: true;
  /** Another hook gave the conversation other words: a hash of those. The text is what was typed. */
  given?: string;
  /** The host does not say who sent it. */
  unverified?: true;
};

/** A task notification: the task it closes, and what it says of it. */
export type SegueNotice = { id: string; text: string };

/** A call that started a subagent, a Workflow or a background command: as much of it as names the work and says how it began. */
export type SegueLaunch = { tool: string; tool_use_id: string; agentId?: string; input: Record<string, unknown>; text: string };

/** The record of a session, kept by the engine with the conversation (`$.state`, `lasts: "transcript"`). */
export type SegueLog = {
  /** The person's messages in the order they were said. */
  own: SegueEntry[];
  /**
   * Messages in the user's role that are somebody else's: the row's id, or `=…`, the hash of the text, where the row was
   * not seen or has a new id since a compaction.
   */
  others: string[];
  /** Task notifications. One that reached a running turn is not in the transcript a compaction hook gets. */
  notices: SegueNotice[];
  /** How many compactions have put the record together. */
  round: number;
  /** How many of the person's messages are in the cards only. */
  gone: number;
  /** The last card written in this conversation. */
  card: string;
  /** A hash of the log that the last compaction put into the conversation. */
  log: string;
  /** The task tracker as it stood at the last compaction, and those of its calls that stayed in the conversation. */
  tracker: { text: string; status: string }[];
  applied: string[];
  /** What was started before the last compaction and is not known to have ended. */
  running: SegueLaunch[];
};

declare module "claude-code" {
  interface PluginState {
    segue: { log: SegueLog };
  }
}
