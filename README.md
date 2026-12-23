# Project definition coach

Guides a user, step by step and in any order, to a project definition that an
optimisation campaign can run from. The result is one portable JSON file.

## Run it

```bash
conda env create -f environment.yml                # once; or: pip install -r requirements.txt
conda activate coach
python -m project_coach my_project.json            # terminal interface (creates the file if missing)
python -m project_coach my_project.json --web      # the same in the browser
python -m project_coach my_project.json --classic  # the plain question-and-answer menu
python -m project_coach my_project.json --check    # readiness report
python -m project_coach my_project.json --spec     # search space / objectives / constraints
python -m project_coach --schema schema.json       # JSON Schema (useful for LLMs)
```

Both interfaces save every change at once and can be open on the same file: each picks up
what the other saved. In the terminal, the footer lists the keys. The marks beside each section
mean: `✗` must be fixed, `!` worth fixing, `·` empty, `✓` clear.

In a guided session (Refine) nothing is written until the end. You can go back a step, stop early
and keep the answers so far, or discard them. Closing the browser tab mid-session loses it.

In Jupyter, the classic menu works through `input()` boxes: `Coach(path="my_project.json").run()`,
or call single steps from cells: `c.add_item("targets")`, `c.edit_item("parameters", "x")`,
`c.refine("ladder")`, `c.check()`. See `test_project_coach.ipynb`.

At any classic prompt: **Enter** keeps the `[value]`, `~` clears it, `?` shows help, `!` cancels.

## Examples

[`examples/`](examples/README.md) holds two finished projects: a better pen ink (materials) and a
better notebook (product design), with a walkthrough of how each one was refined. Open a copy, because every
change is saved at once.

## Layout

| File | What it holds |
|---|---|
| `models.py` | Pydantic models. `Variable` (name, unit, description, measured_by) is the base of `Target`, `Constraint`, `Parameter`, `Observable`, `Assumption`, `RiskFactor`. Plus `Intent`, `ExecutionSettings`, `RefinementRecord`, and `ProjectDefinition` (add / update / remove / save / load). |
| `validation.py` | Whole-project "ready to optimise?" checks (errors, warnings, hints). |
| `export.py` | `to_optimiser_spec()`: an Ax-style dict (search space, objectives, outcome/parameter constraints, context variables, budget). |
| `prompter.py` | All input/output. `Prompter` uses `print`/`input`; `ScriptedPrompter` replays answers (tests, demos). Subclass it for another front end. |
| `forms.py` | Builds the questions for any model from its fields, re-asks only what fails validation. |
| `frameworks.py` | Question frameworks: Intent ladder (wider/narrower whys), 5W1H, MECE, Goodhart check, pre-mortem, bounds & smoothness, SMART. Answers and resulting changes are stored in `project.refinements`. Add your own with `QuestionSet` + `register()`. |
| `coach.py` | The classic menu and the step-by-step API. Autosaves when it has a file path. |
| `tui.py`, `tui.tcss` | Terminal interface (Textual). |
| `streamlit_app.py` | Browser interface (Streamlit). |
| `formspec.py` | Describes any model as a form (used by both interfaces), including which fields are relevant when. |
| `guided.py` | Runs a framework one question at a time by replaying its answers, so custom frameworks work in both interfaces. A framework must therefore behave the same each time it gets the same answers. |
| `workspace.py` | The project bound to its file, section status, "next step", shared wording. |

Tests: `pip install pytest`, then `python -m pytest tests`.

## Pillars to JSON

| Pillar | JSON key |
|---|---|
| Intent (Why) | `intent`: `objective` (narrower: what exactly must be achieved), `impact` (wider: why it matters, to whom), stakeholders, success, anti-goals, history |
| Targets (What) | `targets`, `constraints` |
| Levers (How) | `parameters`, `observables` |
| Context (Where) | `environment` |
| Uncertainty (What if) | `uncertainties` |
| (experiment budget) | `execution` (budget, batch size, initial design, noise) |

## Licence

[MIT](LICENSE)
