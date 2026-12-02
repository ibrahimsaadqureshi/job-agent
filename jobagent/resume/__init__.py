"""Tailored resumes (ROADMAP session 3).

- master.py   the master resume schema: loading and validation of the YAML.
- draft.py    `python -m jobagent resume init`: a first draft of the master from the PDF.
- tailor.py   the tailoring prompt's JSON reply and its validation.
- checker.py  the code checker: what the LLM picked, turned into a resume that only says
              what the master says.

Tailoring changes emphasis, never claims.
"""
