"""The running app: three small HTTP services.

- world (port 8001): the mock world. Tick it, plant bugs, read its cases.
- knowledge (port 8002): search over past bugs, for the agent (RAG).
- hunter (port 8003): a job queue that runs the agent on cases, with retries and a
  daily spending limit.

Each service is a FastAPI app. Settings come from environment variables, so the same
code runs on a laptop, in Docker Compose, and in Kubernetes.
"""
