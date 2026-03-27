# Bridge Migration Parity Check

Before any C++ migration step, verify output parity between Python and C++ implementations.

This addresses **Anti-Pattern #1: Large Rewrite** — replacing >50 lines without incremental verification caused MAE 1.923m vs 0.387m in Serial_to_Google_Doc.

## Steps

1. **Identify the function/module being migrated** from the user's request or recent edits
2. **Find the Python reference implementation** — search for the original Python function
3. **Find the C++ replacement** — search for the corresponding C++ implementation
4. **Compare interfaces**: Do they accept the same inputs and return the same output types?
5. **Check for test data**: Look for existing test fixtures, sample inputs, or snapshot files
6. **Run both implementations** on the same input if possible:
   - Python: run via pytest or direct invocation
   - C++: run via the built executable or test binary
7. **Compare outputs numerically**:
   - For floating-point: compute MAE, max absolute error, relative error
   - For strings/structured data: diff the outputs
   - Acceptable threshold: MAE < 0.001 or exact match for discrete values
8. **Report parity status**:
   - PASS: outputs match within tolerance
   - FAIL: show divergence with specific values and line numbers
   - SKIP: no test data available (warn user to create some before proceeding)

## Key Rules
- Never skip this check when migrating computation code
- If parity fails, do NOT proceed — investigate the divergence first
- Use the bridge methodology: replace one piece at a time, verify after each
- Save the comparison results so future runs can detect regressions
