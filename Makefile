.PHONY: install playground generate-traces grade

install:
	agents-cli install

playground:
	uv run python -m expense_agent.fast_api_app

generate-traces:
	uv run python tests/eval/generate_traces.py

grade:
	uv run python tests/eval/grade_traces.py
