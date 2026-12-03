# Chrome Web Store submission: Thought Coach

Everything to paste into the Chrome Web Store developer dashboard
(https://chrome.google.com/webstore/devconsole). Upload `thoughtcoach-<version>.zip` from this folder.

## Store listing tab

**Name** (from the manifest): Thought Coach

**Summary** (from the manifest, 121 characters):
Records your arrows, piece pickups and (optional) voice in your lichess games, then reviews your thinking after the game.

**Description:**

Thought Coach reviews how you think in your lichess games, not how you played.

While you play on lichess, draw arrows for the moves you consider (yours and your opponent's) and, if you like, think out loud. Nothing is shown during the game. After it ends, Thought Coach compares your recorded thinking with the Stockfish engine.

UNDERSTAND YOUR DECISIONS
• Game Story: a short walk through your game, the moment it turned, who struck first, and one thing to focus on next
• A board-first review: every move with the arrows you drew, what you said, and what the engine found
• Evidence, not guesses: it reports what was and wasn't in your recorded thinking, and says so when there is too little to judge

DISCOVER YOUR THINKING TENDENCIES
• Your Thinking Profile: how widely you look and whose idea you check first, next to where recorded masters sit
• Patterns across your rapid and classical games, each with how much evidence it rests on
• Progress game by game on the four questions strong players ask

TRAIN WHAT MATTERS
• Personalized training: positions from your own games, chosen by the habit that is costing you
• Master Moments: real decisions from recorded master games. Think, decide, compare with what the master considered, learn
• Whether it is working: the same habit measured again in the games you play next

How to start: sign in with lichess at thoughtcoach.org/start, install the extension, and play a 10+0 or slower game. The setup page connects the extension to your account for you. Voice is optional: arrows alone give a full review.

Fair play: strictly post-game. During a game the extension only records what you do; it shows nothing on the page, gives no evaluations, moves or hints, and never touches your moves. A game is reviewed only after lichess says it is over, and only if you played in it.

Privacy: your reviews are not shown to other players unless you share one. Thought Coach may read them to check and study reviews, which you can switch off. Signing in only tells us your lichess username. Voice audio is deleted once it has been transcribed. No ads and no third-party tracking or analytics; the site keeps simple counts of its own (pages opened, and for signed-in accounts which kinds of page are used, which you can switch off). You can delete your data at any time. Details: thoughtcoach.org/privacy

Currently free and open source. Works with lichess.org in Chrome, Edge and Brave on a computer.

Source code: https://github.com/GrantRedfield/thought-coach

Not affiliated with lichess.org.

**Category:** Productivity → Education (or "Education" if offered at the top level)

**Language:** English

**Graphic assets:**
- Store icon 128×128: `extension/icon128.png`
- Screenshots 1280×800: `1-story.png`, `2-review.png`, `4-setup.png`
- Small promo tile 440×280: `promo-440x280.png`

**Official URL / homepage:** https://thoughtcoach.org
**Support URL:** https://thoughtcoach.org/start

## Privacy practices tab

**Single purpose:**
Record the thinking a player shows during their own lichess games (arrows drawn, pieces picked up and, optionally, their voice) and send it to Thought Coach after the game ends, so the game can be reviewed against a chess engine.

**Permission justifications:**
- `storage`: keeps the recording of the game in progress, the user's settings (voice on/off) and their Thought Coach account key.
- `unlimitedStorage`: a game's voice recording can exceed the default storage quota; it is kept only until the finished game has been sent.
- `alarms`: retries sending a finished game if the server could not be reached, and checks when its review is ready.
- `notifications`: tells the user when their game's review is ready.
- Host permission `https://thoughtcoach.org/*`: sends finished games to the Thought Coach service for review, and lets the setup page connect the extension to the user's account.
- Host permissions `http://127.0.0.1/*`, `http://localhost/*`: lets users who run the open-source Thought Coach server on their own computer send games to it instead.
- Content script on `https://lichess.org/*`: reads the board on lichess game pages to record the arrows the user draws and the pieces they pick up. It does not change the page.

**Remote code:** No, I am not using remote code.

**Data usage (tick these):**
- Personally identifiable information: **No** (the lichess username comes from signing in on the website, not from the extension).
- Authentication information: **Yes**: an account key that links the extension to the user's Thought Coach account.
- Website content: **Yes**: the board positions and the arrows the user draws in their own lichess games.
- User activity: **Yes**: when pieces are picked up and arrows drawn during the user's games.
- Personal communications: **Yes**: the user's voice while playing (optional), sent with the finished game for transcription; the audio is deleted once transcribed.
- Everything else: **No**.

Certify all three:
- I do not sell or transfer user data to third parties, outside of the approved use cases.
- I do not use or transfer user data for purposes that are unrelated to my item's single purpose.
- I do not use or transfer user data to determine creditworthiness or for lending purposes.

**Privacy policy URL:** https://thoughtcoach.org/privacy

## Distribution tab

- Visibility: **Public** (or **Unlisted** to test with friends first: only people with the link can find it).
- Regions: all regions.

## Test instructions (Access → Test instructions)

```text
1. Install the extension. It opens https://thoughtcoach.org/start
2. Click "Sign in with lichess" and sign in with any lichess.org account (free to create at lichess.org/signup). The setup page then connects the extension to that account by itself (step 3 turns green).
3. Play a game on lichess.org, e.g. against the computer: lichess.org/setup/ai -> Time control "Real time" (e.g. 5 minutes), then Play. During the game, right-click and drag on the board to draw arrows; the extension records them silently and shows nothing on the page. Resigning after a few moves is fine.
4. When the game ends, the review appears about 5 minutes later: a notification opens it, or click the extension icon -> "Your games".

The microphone is optional: Chrome asks for permission when a game starts; it can be declined or switched off in the extension popup.
```

## Account settings (dashboard → Account)

Contact email: required, and must be verified (Google emails a link) before submitting.
