# Worked examples

Two finished project definitions from different fields, linked by the same act: putting ink on paper.

| | [better_pen_ink.json](better_pen_ink.json) | [better_notebook.json](better_notebook.json) |
|---|---|---|
| Field | Materials | Product design |
| Started as | "Make a better pen ink" | "Design a better notebook" |
| One experiment is | An ink, mixed and tested | A prototype, bound and tested |
| Targets | Survives soaking, line spread, ink transfer | Lies flat, show-through, writing comfort |
| Levers | Six ingredient amounts | Paper, page count, binding, cover, ruling |
| Main trade-off | Soaks in fast (no smears) or stays on top (sharp line) | Thick paper (no show-through) or a light book |
| Out of our control | **The paper** the user picks | **The pen** the user picks |
| Budget | 48 inks, 4 at a time | 48 prototypes, 6 at a time |

The numbers are illustrative, not measured data.

## Open one

Every change is saved at once, so work on a copy:

```bash
cp examples/better_pen_ink.json try_ink.json
python -m project_coach try_ink.json          # add --web for the browser
```

## What to look at

**The goal sharpening.** Each file keeps its first vague goal in `intent.history`, and every question and
answer in `refinements`.

**The same quantity in two roles.** Paper is a risk for the ink maker and a lever for the notebook designer;
ink is the reverse. What counts as a lever depends on whose project it is.

**A target becoming a limit (ink).** Fading began as a target. The MECE review showed that it depends mostly
on the pigment, which is fixed, so it became a pass/fail constraint and left three targets to trade off.

**Ways to win wrongly (both).** The Goodhart check asks how each number could be hit while missing the point,
and each answer led to a constraint:

| Number | How to cheat | What blocks it |
|---|---|---|
| Ink transfer | Dries so fast that it dries in the tip | Must still write after 30 min uncapped |
| Line spread | Hardly any ink comes out | Minimum line darkness |
| Lay-flat gap | A loose spine that sheds pages | Minimum page-pull strength |
| Show-through | Paper so thick the book is a brick | Maximum weight |

**Limits on inputs and on results.** The ink caps a *sum* of ingredients, which works as a parameter
constraint. A notebook's weight depends on paper weight *times* sheet count, which a linear expression can't
describe, so the limit is on the finished book.

**A quick measure standing in for the real one (notebook).** What matters is whether people keep using it.
That takes four weeks to find out, so prototypes are judged on quick tests and only the best two get the long one.

## Questions used

| | Ladder | 5W1H | MECE | Goodhart | Pre-mortem | Bounds | SMART |
|---|---|---|---|---|---|---|---|
| Ink | x | | x | x | | x | |
| Notebook | x | x | x | x | x | | x |
