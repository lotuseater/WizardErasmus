---
name: team-orchestration-critic
description: Use when the user wants Erasmus, Fenrus, or a worker team to challenge plans, justify team composition, review each other, or improve coordination quality instead of accepting a weak multi-agent workflow.
---

# Team Orchestration Critic

Use this when the task is about how a team or oversight flow should operate, not
just the underlying code change.

## Workflow

1. Clarify the collaboration contract:
   - who leads
   - who critiques
   - who reviews final output
   - when workers are justified
2. Keep team width proportional to real decomposition.
3. Require critique to change behavior:
   - weak plans must be tightened
   - weak implementations must be redirected or fixed
4. Preserve final-review visibility when the user asked for it, even on small tasks.

## Boundaries

- Do not default to extra workers without a concrete decomposition.
- Do not treat critique as ceremonial; it should either tighten the plan or expose a real risk.
- If the user mainly wants a code review artifact, pair with `review-to-findings`.
