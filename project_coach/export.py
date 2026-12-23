"""Turn a ProjectDefinition into a tool-neutral optimisation spec.

The layout follows the Ax/BoTorch way of describing a problem (search space,
objectives, outcome constraints, parameter constraints). It is plain dicts and
strings, so it can feed Ax, BoTorch, scikit-optimize, or an LLM agent.
"""

from __future__ import annotations

from .models import ProjectDefinition


def to_optimiser_spec(p: ProjectDefinition) -> dict:
    search_space = []
    for prm in p.parameters:
        if prm.kind in ("continuous", "integer"):
            search_space.append(
                {
                    "name": prm.name,
                    "type": "range",
                    "bounds": list(prm.bounds),
                    "value_type": "int" if prm.kind == "integer" else "float",
                    "log_scale": prm.log_scale,
                    "unit": prm.unit,
                }
            )
        else:
            search_space.append(
                {
                    "name": prm.name,
                    "type": "choice",
                    "values": list(prm.choices or []),
                    "is_ordered": prm.kind == "ordinal",
                    "unit": prm.unit,
                }
            )

    objectives = []
    for t in p.targets:
        obj = {"name": t.name, "minimize": t.direction == "minimize", "threshold": t.threshold, "weight": t.weight}
        if t.direction == "target":
            # hitting a value = minimising the distance to it
            obj.update(minimize=True, transform=f"abs({t.name} - {t.target_value})")
        objectives.append(obj)

    outcome_constraints, parameter_constraints, soft = [], [], []
    for c in p.constraints:
        dest = parameter_constraints if c.applies_to == "parameter" else outcome_constraints
        (dest if c.hard else soft).extend(c.as_inequalities())

    return {
        "name": p.name,
        "intent": {"objective": p.intent.objective, "impact": p.intent.impact},
        "search_space": search_space,
        "objectives": objectives,
        "outcome_constraints": outcome_constraints,
        "parameter_constraints": parameter_constraints,
        "soft_constraints": soft,
        "context_variables": [
            {"name": u.name, "range": list(u.expected_range) if u.expected_range else None}
            for u in p.uncertainties
            if u.observable_at_evaluation
        ],
        "fixed_assumptions": {a.name: a.value if a.value is not None else a.statement for a in p.environment},
        "budget": {
            "evaluations": p.execution.evaluation_budget,
            "batch_size": p.execution.batch_size,
            "initial_design": p.execution.initial_design_size
            if p.execution.initial_design_size is not None
            else 2 * (len(p.parameters) + 1),
            "noise_level": p.execution.noise_level,
        },
    }
