# Cognos: Neuro-Symbolic Cognitive Engine (C++23)

Cognos is a high-performance, resource-efficient AI engine built entirely in native C++23. It implements a hybrid **Neuro-Symbolic** architecture, blending the intuitive pattern matching of Neural Networks (System 1) with the rigorous, deterministic validation of Formal Logic (System 2).

## ?? Core Features

- **Native C++23 Autograd Engine**: A from-scratch differentiable tensor library inspired by `llama.cpp` and `GGML`. Supports forward/backward passes, topological sorting, and Stochastic Gradient Descent (SGD) entirely in RAM.
- **Jaynesian Probability Bridge**: Uses E.T. Jaynes' "Probability Theory: The Logic of Science" to convert LLM logits into decibels (dB) of evidence, allowing for additive logical overrides.
- **Advanced Tri-partite Memory**:
  - **Episodic**: Chronological transcripts of interactions and visual observations.
  - **Semantic**: Enduring facts, math theorems, and logic rules.
  - **Procedural**: Actionable "how-to" plans (HTN-inspired).
- **High-Speed Vision (VLM)**: Native 1080p screen analysis using SIMD-ready zoning and edge-density heuristics to identify UI elements and destructive actions.
- **Impasse-Driven Learning (SOAR)**: Automatically detects logical contradictions and generates "Lessons" to prevent repeating past mistakes.
- **Unified Consciousness**: A multi-agent "subconscious" (Planner, Validator, Executor) hidden behind a singular, polished interface.

## ?? Research Foundations

This project ports and evolves concepts from the `Wizard_Erasmus` research repository:
- **ACT-R / SOAR**: Production compilation and impasse resolution.
- **Hebbian Learning**: "Nodes that fire together, wire together" graph memory.
- **Spreading Activation**: Associative retrieval across the knowledge graph.
- **RAG (Retrieval-Augmented Generation)**: High-speed C++ implementation of context injection.

## ??? Build & Run

### Prerequisites
- C++23 Compatible Compiler (MSVC 19.38+, GCC 13+, Clang 17+)
- CMake 3.15+

### Build
```bash
mkdir build && cd build
cmake ..
cmake --build .
```

### Interactive Terminal
```bash
./CognosTerminal.exe
```

### Run Trainer
```bash
./CognosTrainer.exe
```

## ?? Training Results
Latest session results are stored in `data/training_log.txt`.
Current Neural Accuracy: ~70% (Base Classifier)
Symbolic Accuracy: 100% (Logic-Guided)
