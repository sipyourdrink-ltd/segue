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
  /**
   * Of one that has no row: the last row there was when it was sent, or `#…`, how many there were, on a host that does
   * not name them.
   */
  after?: string;
  /** Whether the transcript has it is not known: it was sent while a compaction ran, or its row was not seen. */
  isUnplaced?: true;
  /** No card has it yet. */
  isUnsaved?: true;
  /** What it answers is settled, `to` or nothing: it has been through a compaction with those words. */
  isDecided?: true;
  /** How many of the messages that the record no longer has stood right before this one, where that is known. */
  skip?: number;
  /** In a file of messages: the number that the message had when the file was written. */
  at?: number;
  /** One of the record's files has it whole. */
  isFiled?: true;
  /** Its text no longer fits here; the transcript has it. */
  isGone?: true;
  /** A secret in the text is masked: it is not word for word what was written. */
  isMasked?: true;
  /** A block that reads like the host's own is left out of it. */
  isPart?: true;
  /**
   * The conversation has it otherwise than it was typed: a hash of the words there, the same as `sum` where only spaces
   * differ. The text is what was typed.
   */
  given?: string;
  /** The host does not say who sent it. */
  unverified?: true;
};

/** A task notification: the task it closes, and what it says of it. */
export type SegueNotice = { id: string; text: string };

/** A call that started a subagent, a Workflow or a background command: as much of it as names the work and says how it began. */
export type SegueLaunch = { tool: string; tool_use_id: string; agentId?: string; input: Record<string, unknown>; text: string };

/**
 * A call of which the record has only the tool and the id it was answered with, for want of room. `end` is the file that
 * a Workflow run writes when it ends.
 */
export type SegueUnlisted = { tool: string; id: string; end?: string };

/** The record of a session, kept by the engine with the conversation (`$.state`, `lasts: "transcript"`). */
export type SegueLog = {
  /** The person's messages in the order they were said. */
  own: SegueEntry[];
  /**
   * Messages in the user's role that are somebody else's: the row's id, or `=…`, the hash of the text, where the row was
   * not seen. A compaction gives the rows it leaves new ids: `2=…` is the third message behind the log.
   */
  others: string[];
  /** Task notifications. One that reached a running turn is not in the transcript a compaction hook gets. */
  notices: SegueNotice[];
  /** The tasks that older notices closed, of which `notices` has no more, until a compaction has used them. */
  ended: string[];
  /** Of those that can still run, the ones that `running` has no room for. */
  unlisted: SegueUnlisted[];
  /** How many compactions have put the record together. */
  round: number;
  /** How many of the person's messages no longer fit here, and how many of those are in no card either. */
  gone: number;
  lost: number;
  /**
   * Files with messages that did not fit here whole, each with a hash of what is in it to the letter. A compaction puts
   * them into its card; a file that it could not read stays here for the next one.
   */
  files: { path: string; sum: string }[];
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
