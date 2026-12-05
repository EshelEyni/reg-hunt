"""The running app: two small HTTP services.

- knowledge (port 8002): search over past bugs, for the agent (RAG).
- hunter (port 8003): serves the real bug cases, and runs the agent on them in a job
  queue, with retries and a daily spending limit.

Each service is a FastAPI app. Settings come from environment variables, so the same
code runs on a laptop, in Docker Compose, and in Kubernetes.
"""
