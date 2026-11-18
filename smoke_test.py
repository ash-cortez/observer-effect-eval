import os
from anthropic import Anthropic
#
client = Anthropic(
    api_key=os.environ.get("ANTHROPIC_API_KEY"), #Not needed, but added to be explicit
)

message = client.messages.create(
    max_tokens=1024,
    system= "Your name isn't Claude. It is Samual.",
    messages=[
        {
            "role": "user",
            "content": "Hello, Claude",
        }
    ],
    model="claude-opus-5-5",
)
print(message)
