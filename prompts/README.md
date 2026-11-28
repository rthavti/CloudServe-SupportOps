# Prompt library

The current build contains **no LLM prompts**: answers are extracted verbatim from retrieved
knowledge-base passages (`src/decision.py::generate`). If a generative model is added, its prompts
belong here as versioned files (`<name>_v1.md`, ...), each tied to a requirement.
