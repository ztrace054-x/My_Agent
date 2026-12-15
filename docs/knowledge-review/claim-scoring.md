# Retrieval precision and claim support

Label the facts needed for each question before evaluating the answer. Count retrieved chunks that support at least one required fact and divide by the number retrieved. Separately split the response into claims and check the support for each. Record empty retrieval separately so a missing answer cannot look like perfect precision.

Source — Ru et al., RAGChecker, 2024, section 3.2. https://arxiv.org/abs/2408.08067
