"""Web layer: status provider protocol, JSON form of the platform state and the HTTP API.

This package root and the modules `provider` and `serialize` import neither starlette
nor uvicorn, so loading them does not pull in the web stack.
"""
