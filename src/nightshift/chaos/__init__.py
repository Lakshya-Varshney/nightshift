"""The chaos generator: injects failures and records the ground truth the agent never sees.

This package is excluded from the agent's Docker image (.dockerignore), and nothing the agent
runs imports it. Only the CLI (`python -m nightshift chaos`), the Trap Pack scorer and the tests do.
"""
