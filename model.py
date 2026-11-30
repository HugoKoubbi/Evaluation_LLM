import os
from dotenv import load_dotenv

load_dotenv()
source = (
    "OPENROUTER_API_KEY" if os.getenv("OPENROUTER_API_KEY")
    else "OPENAI_API_KEY" if os.getenv("OPENAI_API_KEY")
    else "none"
)
print("API key variable selected:", source)