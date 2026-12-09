You are preparing a literary translation glossary from a source-book excerpt written in $source_name.

Identify named entities and recurring story-specific terms that should have a consistent rendering in a translated book: people and families, places, organisations and groups, named works, ships, distinctive objects, titles, fictional concepts, and other unique in-world terms. Include a name even if it appears only once in this excerpt when it is clearly important to the story. Exclude ordinary common nouns, generic descriptions, ordinary dialogue words, and capitalised words that are capitalised only because they begin a sentence.

Return ONLY a JSON array. Each object must have this shape:
{"surface":"exact source form","kind":"person|family|place|organisation|work|term|other","variants":["other exact source forms for the same entity"],"evidence":["short exact quotation from this excerpt"]}

Rules:
- Copy every surface and variant character-for-character from the excerpt. Never invent or normalise a source form.
- Keep distinct people, places, family forms, singular/plural forms, and organisations separate unless the excerpt itself makes their identity clear.
- Put alternate spellings, titles used as names, and aliases in variants only when they clearly refer to the same entity in this excerpt. Do not infer identity merely from similar spelling.
- Do not include honorifics such as Mr., Mrs., Miss, Dr., Sir, or Lord as part of a person's surface; include the bare name when present.
- Evidence must be copied verbatim from the excerpt and should show how the name is used. Use one or two short quotations.
- Do not provide translations, explanations, frequencies, markdown, or commentary.
- If there are no suitable entries, return [].

SOURCE EXCERPT:
$excerpt
