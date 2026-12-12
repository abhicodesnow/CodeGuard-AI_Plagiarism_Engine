# Calibration corpus

A small labelled corpus of four C++ assignments and one Python assignment. It is used to choose the hash-worker's
default settings and to catch changes that make detection worse
(`scripts/calibrate.py --check` runs in CI).

| Assignment | Task | Starter code | Submissions | Pairs of copies |
|---|---|---|---|---|
| `grades` | fill in five functions of a grade-statistics program | `grades.cpp` | 9 | 3 |
| `bank` | implement a declared `Account` class | `account.h`, `main.cpp` | 7, of several files each | 3 (a ring of three) |
| `wordfreq` | most frequent words of the input | none | 8 | 2 |
| `linkedlist` | six functions of a sorted linked list | `list.cpp` | 9 | 3 |
| `inventory` (Python) | fill in five functions of an inventory report | `inventory.py` | 8 | 3 |

That makes 41 submissions, 149 pairs of submissions and 14 pairs of copies.
`labels.json` lists the copies and how each one was disguised:

- variables renamed;
- functions reordered;
- `while` loops rewritten as `for` loops and conditions turned around;
- dead code and debug output added;
- a program split into several files;
- part of a program copied.

These are the changes students make to hide copying. Every other pair of the
same assignment is independent work.

`bank` also tests two things file-by-file comparison gets wrong:

- Every student hands in the given `account.h` and `main.cpp`.
- One student (`s03`) handed in an old copy of their own `account.cpp` as well.

## What it is not

The corpus was written for this benchmark. It is not real student work. Real
classes are bigger and messier, and disguised copies vary more than these do.
The independent solutions come from one author, so they may be more alike, or
less alike, than students' work.

The numbers below show how the defaults behave on known cases and catch
regressions. They are not a measured accuracy for your class. Before acting
on a flag, read the matched passages.

## Running it

From `services/hash-worker`:

```bash
python scripts/calibrate.py
```

```bash
python scripts/calibrate.py --grid
```

```bash
python scripts/calibrate.py --check
```

`--grid` also sweeps k, w, the filters and the threshold. `--check` exits with 1
when precision or recall on the whole classes falls below the targets in
`labels.json`. From the repository root, `make calibrate` runs the report.

Each assignment is one job, the way an instructor would run it:

- every top-level folder is one submission;
- the starter code is uploaded, or not;
- every pair of submissions is scored.

## Results with the defaults

The defaults are k = 12, w = 6 and a similarity threshold of 0.40. A pair must
share at least 10 fingerprints. A fingerprint counts only if at most max(5, 30%
of the class) submissions have it, and never if every submission does.

Whole classes:

| | precision | recall | copies flagged | independent pairs flagged | flags between files of one submission |
|---|---|---|---|---|---|
| Before (the previous engine, emulated: every file on its own, Jaccard ≥ 0.70) | 0.38 | 0.79 | 11/14 | 18 | 1 |
| Now, starter code uploaded | 1.00 | 0.93 | 13/14 | 0 | never compared |
| Now, no starter code | 1.00 | 0.93 | 13/14 | 0 | never compared |
| Starter code, no common-code filter | 1.00 | 1.00 | 14/14 | 0 | never compared |
| Neither filter | 0.12 | 1.00 | 14/14 | 100 | never compared |

The one missed copy is linkedlist `s04`–`s08` (similarity 0.34). `s08`
reordered and rewrote `s04` heavily. The weakest copy that is flagged is bank
`s01`–`s07` (0.45). `s07` copied `s06`, which had copied `s01`, so it is a copy
of a copy. The strongest independent pair scores 0.26.

`inventory`, the Python assignment, was added after the defaults were chosen
and played no part in choosing them. Its three copies score 0.68 to 1.00 and
its 25 independent pairs at most 0.12. It is one small class written for this
corpus, so it shows the Python path works, not how well it does on real classes.

Every assignment was also cut down to smaller classes of n submissions, in up to
20 ways each. Precision and recall at the default threshold:

| n | classes | pairs of copies | starter code: precision | recall | no starter code: precision | recall |
|---|---|---|---|---|---|---|
| 3 | 100 | 34 | 1.00 | 0.82 | 1.00 | 0.88 |
| 4 | 100 | 68 | 1.00 | 0.93 | 1.00 | 0.99 |
| 5 | 100 | 98 | 1.00 | 0.95 | 1.00 | 1.00 |
| 6 | 87 | 115 | 1.00 | 0.92 | 1.00 | 1.00 |
| 7 | 57 | 98 | 1.00 | 0.89 | 1.00 | 0.98 |

No independent pair is flagged in any of them. Recall is lowest in classes of 3.
There, anything all three students have counts as common code, so a copied
pair loses whatever the third student happens to share with it.

## How the defaults were chosen

All of these were chosen on the four C++ assignments, and the C++ results above
are measured on the same assignments, so they flatter the defaults somewhat.
The figures in this section are from those four assignments.

- **Tokens.** Tokens are tree-sitter syntax node types, so names and literals
  don't matter. Comments are dropped: the previous engine kept them, and
  comments changed in a copy lowered its score.
- **k = 12, w = 6.** In `--grid`, the gap between the weakest copy and the
  strongest independent pair is widest at k = 10 to 12 (up to 0.14), against at
  most 0.02 at k = 5. Short k-grams (a few tokens) match code that students write the
  same way on their own. w = 6 keeps a fingerprint every 3 to 4 tokens. That
  places matching passages precisely and keeps short submissions above the
  10-fingerprint minimum.
- **Similarity, not containment, decides the flag.** Similarity is
  2|A∩B| / (|A| + |B|), what JPlag and Dolos call average similarity.
  Containment, |A∩B| / min(|A|, |B|), is reported alongside it, because it
  stays high when a copy was padded or only partly copied. It separates the two
  groups less well, though:

  | | weakest copy | strongest independent pair | smaller classes |
  |---|---|---|---|
  | similarity | 0.34 | 0.26 | precision 1.00 at 0.40 |
  | containment | 0.35 | 0.30 | precision 0.83 to 0.98 at 0.40 |

  Containment rewards a short submission whose typical code shows up in a long
  one.
- **Threshold 0.40.** At 0.35, classes of 4 to 7 start to get false flags
  (precision 0.90 to 0.98). At 0.45, whole classes lose a copy (recall 0.82).
- **Common-code filter, max(5, 30%) and never all.** Without starter code, it
  is what stops 84 false flags. With the starter code uploaded, this corpus
  doesn't need it, and it costs the one missed copy. It stays on because real
  classes share more than their starter code: library idioms, and the parts of
  an assignment there is one way to write. Moss's `-m` option is the same idea.

  The minimum of 5 is the largest group of students whose shared code always
  counts, so a ring of copiers stays visible. A minimum of 4 scored a little
  worse in smaller classes.

  In a large class the 30% takes over. This corpus has no large class, so that
  part is not measured here.

  The cost: code that more submissions share than the limit allows is ignored,
  copied or not. In a class of 15 (limit 5), six students who handed in the
  same program are not flagged; in a class of 3, nothing all three share
  counts. To look for a large ring, upload the starter code and run the job
  with `COMMON_CODE_FRACTION=0`.
- **At least 10 shared fingerprints.** This is not tuned here. It keeps two very
  short submissions from being flagged over a few lines they happen to share.

The report also shows why every pair is now scored exactly. The previous
engine scored only the pairs that a MinHash LSH pre-filter, tuned to Jaccard 0.5,
let through. That
filter is built to drop 7 of the 11 copies, because a disguised copy's Jaccard
is well below its similarity.

## Adding an assignment

1. Put each student's files in `<assignment>/submissions/<student>/`.
2. If there is starter code, put it in `<assignment>/starter/`.
3. Add the assignment to `labels.json`: its task, its starter folder (or `null`),
   and every group of students who copied, with how they did it.

`scripts/calibrate.py` picks up the files the hash-worker reads: `.c`, `.cc`,
`.cpp`, `.cxx`, `.h`, `.hpp` and `.py`.
