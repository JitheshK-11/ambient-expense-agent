import subprocess
import json

payload = {
    "amount": 150.0,
    "submitter": "alice@company.com",
    "category": "software",
    "description": "IDE License",
    "date": "2026-06-06"
}

cmd = [
    "agents-cli", "run",
    "--url", "http://127.0.0.1:8080",
    "--mode", "adk",
    "--app-name", "expense_agent",
    json.dumps(payload)
]

print("Running command:", " ".join(cmd))
subprocess.run(cmd, shell=True)
