// What segue keeps with a conversation: the user's own messages, so that a compaction can put them back verbatim.

/** One message of the person. */
export type SegueEntry = {
  /** The message; when its middle is cut, only its beginning. */
  text: string;
  /** The end of a message whose middle is cut, and how long the whole was. */
  tail?: string;
  size?: number;
  /** The card that holds the whole of a cut message. */
  card?: string;
  /** What a very short reply answered: the end of the agent's message before it. */
  to?: string;
  /** The host does not say who sent it. */
  unverified?: true;
};

/** The record of a session, kept by the engine with the conversation (`$.state`, `lasts: "transcript"`). */
export type SegueLog = {
  own: SegueEntry[];
  /** Task notifications. One that reached a running turn is not in the transcript a compaction hook gets. */
  notices: string[];
  /** How many messages were ever recorded. */
  count: number;
  /** A compaction has put the log together once: nothing said before segue was loaded is missing from it. */
  isWhole: boolean;
  /** The last card written in this conversation. */
  card: string;
  /** The task tracker as it stood at the last compaction. */
  tracker: { text: string; status: string }[];
};

declare module "claude-code" {
  interface PluginState {
    segue: { log: SegueLog };
  }
}
