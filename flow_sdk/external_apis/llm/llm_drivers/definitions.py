

from flow_sdk._compat import StrEnum


class LLMProvider(StrEnum):
    UNKNOWN = "Unknown"
    Anthropic = "Anthropic"
    Groq = "Groq"
    OpenAI = "OpenAI"
    VertexAI = "VertexAI"
    TestLLM = "TestLLM"
    Perplexity = "Perplexity"

