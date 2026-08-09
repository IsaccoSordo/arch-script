# Writing style

Rules for prose you write: README, docs, anything a person reads rather than runs.
Comments and docstrings: [python-style.md](python-style.md) rule 7.

**This file is compressed for agent reading.**
Apply its rules; never imitate its style.
Prose you produce follows rule 3 below, not the clipped register used here.

Generated prose has a house style, easy to spot and unpleasant to read.
A paragraph that could have come from any project is not doing its job.

## 1. One sentence per line

New sentence, new line.
Never wrap at 80 columns.
Never join two short sentences onto one line.

Markdown renders consecutive lines as one paragraph, so the reader sees no difference.
The diff does: editing one sentence touches one line, instead of reflowing the paragraph and burying the change.

Long sentence, long line.
Fine.

## 2. Kill the generated-prose tells

Structural patterns, not vocabulary.
Swapping words does not help.

| Pattern | Example | Instead |
| :--- | :--- | :--- |
| Concepts in threes | "Opinionated, interactive, developer focused" | Say the one thing that matters |
| Negative parallelism | "This is not a summary. It is the plan." | State it once |
| Title Case Headings | "What Gets Installed" | Sentence case |
| Bold lead-in on every bullet | "**Fast**: it is quick" | Prose, or plain bullets |
| Copula avoidance | "serves as", "functions as" | "is" |
| Marketing verbs | "boasts", "features", "leverages" | "has", "uses" |
| Significance padding | "underscores the importance of" | Delete the sentence |

Words far more common in generated text than in anything written before 2023: delve, tapestry, realm, robust, seamless, comprehensive, multifaceted, streamlined, underscore, showcase, elevate, pivotal, intricate.
Not banned.
Worth a second look.

Em-dashes not banned either, but three in a page reads as a tic.
README has none.

## 3. Vary the sentence length

Generated prose sits at 15 to 20 words a sentence and stays there.
Human prose does not.

Target, as the check below scores the README: median 17, spread 3 to 53, one sentence in four under 8 words.
Short sentences do most of the work.
Use them.

## 4. Say the thing, then stop

Commonest failure in these docs is not inaccuracy.
It is self-congratulation.

Cut the sentence explaining how clever the design is.
Cut the aside telling the reader what to conclude.
Cut the second instruction to do what you already told them to do.

Three cut from the README, and why:

> Nobody wrote that list out by hand, so it cannot drift from what actually happens.

Boasting about a property.
Next sentence already said what the list is.

> It is safe to run twice, which is not decoration.

Author admiring their own work.

> Worth doing before every install, and definitely worth doing before the first one.

Reader was told one paragraph earlier.

Facts persuade alone.
"Hyprland dropped `.conf` support in 0.57 and HyDE moved everything to Lua" beats insisting the version check matters.

## 5. Write what is wrong with it

Every substantial doc gets a section on what does not work, what is untested, what will bite someone.
Generated prose is relentlessly positive and will not volunteer this.

README's version, three short paragraphs: end-to-end test has never passed, no rollback, HyDE breaks first.
Most useful section on the page for anyone deciding whether to run the thing.

Claim weaker than it sounds?
Say how much weaker.
"Everything else checks what the installer would do, which is a weaker claim than the disk booting afterwards" beats a paragraph of hedging.

## 6. Count things instead of estimating them

Every number comes from running something.

    51 commands in a default plan     python3 -m arch_installer --dry-run | grep -c '^[^#]'
    70 package names                  from data/packages.toml
    231 tests                         pytest

"Dozens of tests" and "a handful of commands" are what someone writes who has not looked.

## 7. Do not invent the author's life

Opinions visible in the code are fair in first person.
Timezone default `Europe/Zurich`, mirrors Swiss, so "the defaults are mine rather than neutral ones" is supportable.

Experiences are not.
"Took me an evening to work out" went into a README draft and came back out: nobody knows whether that evening happened.
Move the specificity into the fact instead.
G923 PlayStation edition has no in-tree driver, and nothing on screen tells you.

In doubt: third person, author left out.

## 8. Write for the person in front of the machine

Live ISO, no browser, halfway through something destructive, wanting one answer.

That decides placement.
Disk-wiping warning before the install command.
How to preview a plan inside that warning, not three sections later.
Errors end with the command that fixes them ([python-style.md](python-style.md) rule 6, applies to prose too).

## Checking yourself

Run before calling anything finished.

```bash
# Em-dashes and the usual vocabulary
grep -c '—' README.md
grep -icE "seamless|robust|comprehensive|delve|underscore|leverage|streamlined" README.md

# Headings in Title Case, bolded bullet lead-ins
grep -E '^#+ ' README.md | grep -cE '^#+ ([A-Z][a-z]+ ){2,}'
grep -c '^- \*\*' README.md

# Two sentences sharing a line. Headings and tables are skipped; "e.g." and
# version numbers still slip through, so read the hits rather than counting them.
grep -nE '[.!?] +[A-Z`]' README.md | grep -vE '^[0-9]+:(#|\|)'

# Sentence length spread
python3 - <<'EOF'
import re, statistics
t = open("README.md").read()
t = re.sub(r"```.*?```", "", t, flags=re.S); t = re.sub(r"^[|#>].*$", "", t, flags=re.M)
n = [len(s.split()) for s in re.split(r"(?<=[.!?])\s+", t) if len(s.split()) > 2]
print(min(n), max(n), statistics.median(n), "| under 8:", sum(x < 8 for x in n), "of", len(n))
EOF
```

All should come back empty or zero.

After a rewrite, check words survived and only line breaks moved:

```bash
diff <(tr -s '[:space:]' ' ' < old.md) <(tr -s '[:space:]' ' ' < README.md)
```
