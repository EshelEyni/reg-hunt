"""The mock world: a fake driver team that keeps changing the code and breaking it.

It adds commits on a side branch of the real kernel clone. Some commits plant bugs.
A mock CI catches each bug a few commits later, and a mock engineer files a report.
Every report becomes a normal case, so the agent and the eval run on it unchanged.
Unlike the real dataset, the world never runs out of fresh cases, and no model has
seen them in training.
"""
