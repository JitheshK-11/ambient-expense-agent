import requests
import base64
import json

payload = {
    "amount": 150.0,
    "submitter": "alice@company.com",
    "category": "software",
    "description": "IDE License",
    "date": "2026-06-06"
}

# Base64 encode the payload
data_str = json.dumps(payload)
data_base64 = base64.b64encode(data_str.encode('utf-8')).decode('utf-8')

pubsub_request = {
    "message": {
        "data": data_base64,
        "messageId": "9876543210",
        "publishTime": "2026-06-19T12:00:00Z"
    },
    "subscription": "projects/my-project/subscriptions/my-expense-approval-subscription"
}

print("Sending simulated Pub/Sub Trigger POST to endpoint...")
url = "http://127.0.0.1:8080/apps/expense_agent/trigger/pubsub"
res = requests.post(url, json=pubsub_request)
print(f"Status Code: {res.status_code}")
print(f"Response Body: {json.dumps(res.json(), indent=2)}")
