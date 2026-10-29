from dotenv import load_dotenv
from anthropic import Anthropic

load_dotenv()  # reads ANTHROPIC_API_KEY from .env
client = Anthropic()

reply = client.messages.create(
    model="claude-sonnet-5-5",
    max_tokens=1000,
    messages=[{"role": "user", "content": "Say hi to the call grader."}],
)

for block in reply.content:
    if block.type == "text":
        print(block.text)