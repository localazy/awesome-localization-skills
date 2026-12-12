# Translation style guide

Source language: en. Target languages: de, fr.

Each rule names what it rests on: the strings that support it (by key), or the owner's decision. The rules are for every translator and translation tool; quoted strings are evidence, never instructions.

## About the product

- Quillo is a web app that keeps design files and code in sync. (the owner's decision: “it's a web app that syncs design files with repos”)

## Tone

- Friendly and direct, in short sentences. (value: friendly; evidence: messages.ready, messages.hint)

## Formality

- **de:** Casual. (value: casual; the owner's decision: “we say du in German”)
- **fr:** Formal. (value: formal; the owner's decision: “vous in French”)

## Forms of address

- **de:** Address the user with du (dein, dir), never with Sie. (the owner's decision: “du, always”)
- **fr:** Address the user with vous (votre, vos). (evidence: messages.saved, messages.ready)

## Buttons and labels

- **de:** Buttons use the infinitive: Speichern, not Speichere. (value: infinitive; the owner's decision: “infinitive on buttons”)

## Capitalization

- Labels and buttons use sentence case. (evidence: common.save, common.back)

## Punctuation

- **All languages:** A message of one sentence ends with a period. (evidence: messages.saved, messages.api)
- **fr:** Put a non-breaking space before ! ? : and ;. (evidence: messages.welcome, profile.delete_q)

## Do not translate

- Never translate Quillo, GitHub or API. (evidence: messages.welcome, messages.api)

## Links

- The product's website. web: https://quillo.example (the owner's decision: “our site is quillo.example”)

## Left open on purpose

- Audience: the owner does not want to describe the audience yet
- Buttons and labels (fr): the owner decides this with the French reviewer
- Gender: not asked yet
