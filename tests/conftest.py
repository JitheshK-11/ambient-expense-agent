import os
import unittest.mock
from google.auth.credentials import AnonymousCredentials
import google.auth
import google.cloud.logging

# Mock google.auth.default globally for testing
google.auth.default = lambda *args, **kwargs: (AnonymousCredentials(), "dummy-project")

# Mock google.cloud.logging.Client globally for testing
mock_logging_client = unittest.mock.MagicMock()
mock_logger = unittest.mock.MagicMock()
mock_logging_client.logger.return_value = mock_logger
google.cloud.logging.Client = lambda *args, **kwargs: mock_logging_client

# Set dummy environment variables so Vertex/GCP initializers don't fail
os.environ["GOOGLE_CLOUD_PROJECT"] = "dummy-project"
os.environ["GOOGLE_CLOUD_LOCATION"] = "us-east1"
