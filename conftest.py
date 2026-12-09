import os
import sys
from pathlib import Path

# boto3 needs a region even when every AWS call is faked.
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
# The Lambda runtime imports the reporter's modules from its own directory, as top-level modules.
sys.path.insert(0, str(Path(__file__).parent / "lambdas" / "reporter"))
