# Cognos Technical Documentation

## Architecture Overview
Cognos operates on a **System 1 / System 2** loop:
1. **System 1 (The Neural Proposer)**: A 2-layer MLP using hashing-based embeddings to classify user intent and generate candidate responses.
2. **System 2 (The Symbolic Validator)**: A Logic Solver Bridge that checks proposals against the Knowledge Base.
3. **Refinement**: If System 2 rejects a proposal, the Precise Error is fed back to System 1 for immediate refinement.

## Memory System
The `KnowledgeBase` class implements a graph-based memory:
- **Hebbian Plasticity**: Connection weights between nodes increase with co-activation.
- **Spreading Activation**: Queries prime the graph, activating related concepts before the LLM generates a response.
- **Epistemic Tracking**: Nodes are marked as `is_known` once they achieve a Jaynesian confidence threshold (>30dB).

## Vision Module
The `ScreenAnalyzer` performs pixel-level scans without heavy external libraries:
- **Zoning**: Divides the 1920x1080 buffer into meaningful UI regions.
- **Heuristics**: Uses color intensity and edge density to distinguish between informational windows and destructive buttons.
