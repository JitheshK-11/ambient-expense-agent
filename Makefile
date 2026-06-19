.PHONY: install playground run-server generate-traces grade

install:
	agents-cli install

playground:
	agents-cli playground

run-server:
	.venv\Scripts\python.exe expense_agent\agent_server.py

generate-traces:
	.venv\Scripts\python.exe tests\eval\generate_traces.py

grade:
	.venv\Scripts\python.exe tests\eval\grade_traces.py

