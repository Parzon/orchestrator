# 0004. What counts as the owner's yes

Date: 2026-12-29

**Situation.** Agents can unlock a door or publish a post. Whoever is heard may be a visitor or a television, and a language model believes what a text says.

**Choice.** An agent asks and ends. Code keeps the question with an id that cannot be guessed and is used once. For anything serious only the button counts (`tap`), and words such as unlock, delete or send in the question force it. A spoken yes counts for small things only, and only when the question was played to its end on the same device before the owner began to speak, with nothing said in between. One to three words that are neither yes nor no ("Je.") are asked about once more in short; the second time they count as no. Words close to a no are a no; nothing close to a yes is a yes. The model never sees an id and its words confirm nothing.

**Rejected.** Asking the model whether the owner agreed: TapQ measured 6 wrong addressees in 450 calls. Recognising the owner's voice: a recording is enough to fool it.

**Cost.** The app has to report when a sound started and ended. An app that does not can only confirm with the button.
