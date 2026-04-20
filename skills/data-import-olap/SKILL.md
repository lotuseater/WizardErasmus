---
name: data-import-olap
description: Use when checking data import shape, ontology or semantic binding, projections, cube queries, grouped breakdowns, or OLAP correctness for imported datasets.
---

# Data Import OLAP

## Workflow

1. Establish the dataset grain first.
2. Identify:
   - dimensions
   - measures
   - hierarchies
   - comparison-capable fields
3. Check the canonical representation separately from the analytical projection.
4. Verify grouped queries on real imported data, not only fixtures.
5. Treat temporal breakdowns as only one example; validate non-temporal
   comparison axes too.

## Token rules

- Do not accept a chart as proof of correctness without checking the query and
  the imported structure behind it.
- Prefer targeted query and metadata inspection over broad schema dumping.

## Pairings

- Use `repo-triage` to find the importer, ontology metadata, and query path.
- Use `visual-e2e-operator` when validating UI representation of analytical data.
