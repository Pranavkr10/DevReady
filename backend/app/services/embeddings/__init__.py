"""Text embeddings for semantic job matching (Phase 5.4.3b).

Importing this package is cheap: ONNX Runtime and the tokenizer are imported
only when a model is loaded (step 2), never by ``import app.main``.
"""
