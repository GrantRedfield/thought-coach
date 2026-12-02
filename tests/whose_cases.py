# (sentence, sentence before, player's colour, expected: hard on yourself?)
CASES = [
    # about the opponent, every common shape of "he is something"
    ("so he's kinda fucking stupid here", "", "white", False), ("he is terrible", "", "white", False), ("she's an idiot", "", "black", False),
    ("they are so bad", "", "white", False), ("he's just dumb", "", "white", False), ("his move is awful", "", "white", False),
    ("this guy is an idiot", "", "white", False), ("what is this guy doing, so dumb", "", "white", False), ("my opponent is terrible", "", "white", False),
    ("that's a stupid move by him", "", "white", False), ("what a stupid move from him", "", "white", False), ("how stupid is he", "", "white", False),
    ("he played so badly there", "", "white", False), ("black is just terrible here", "", "white", False), ("white is playing like an idiot", "", "black", False),
    ("the engine is stupid", "", "white", False), ("lichess is ridiculous", "", "white", False), ("this bot is so dumb", "", "white", False),
    ("I think he's an idiot", "", "white", False), ("I can't believe how dumb he is", "", "white", False), ("I am not sure he is stupid", "", "white", False),
    ("I mean his plan is just stupid", "", "white", False), ("he's terrible but I'm fine", "", "white", False),
    # about the position, a piece or a thing
    ("this position is awful", "", "white", False), ("my position is horrible", "", "white", False), ("my king is terrible", "", "white", False),
    ("I have a horrible position", "", "white", False), ("I think the bishop is awful", "", "white", False), ("terrible bishop on c8", "", "white", False),
    ("that was a ridiculous sacrifice", "", "white", False), ("my pawns are garbage", "", "white", False), ("the clock is ridiculous", "", "white", False),
    ("that looks terrible for black", "", "white", False), ("this is so bad for him", "", "white", False),
    # denied, or not a judgement at all
    ("it's not horrible", "", "white", False), ("I'm not stupid", "", "white", False), ("I don't think that's dumb", "", "white", False),
    ("come on", "", "white", False), ("unbelievable", "", "white", False), ("what a stupid move", "", "white", False),
    # a bare exclamation takes its meaning from the sentence before
    ("so dumb", "he just hung his knight", "white", False), ("idiot", "what is this guy doing", "white", False),
    ("so stupid", "he took on e5", "white", False), ("so stupid", "black just blundered", "white", False),
    ("so dumb", "I just hung my knight", "white", True), ("idiot", "I missed the fork", "white", True), ("so stupid", "", "white", True),
    ("so stupid", "white just blundered", "white", True),
    # about yourself
    ("I'm so stupid", "", "white", True), ("I'm such an idiot", "", "white", True), ("why did i do that", "", "white", True),
    ("what am I doing", "", "white", True), ("that was stupid of me", "", "white", True), ("how dumb am I", "", "white", True),
    ("my move was terrible", "", "white", True), ("I played horribly there", "", "white", True), ("I played so bad", "", "white", True),
    ("I am being ridiculous", "", "white", True), ("oh god idiot", "", "white", True), ("I suck at endgames", "", "white", True),
    ("that's a terrible move by me", "", "white", True), ("I'm an idiot, he's fine", "", "white", True), ("he's fine but I'm an idiot", "", "white", True),
    ("that was a dumb mistake of mine", "", "white", True), ("my calculation is garbage", "", "white", True), ("I'm playing terribly", "", "black", True),
    ("white is playing like an idiot", "", "white", True), ("I was so stupid there", "", "white", True),
]
