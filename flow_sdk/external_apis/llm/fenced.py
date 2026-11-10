"""Pull the JSON/markdown payload out of a fenced LLM reply."""

import re

import regex


def clean_fenced_completion(text: str):
    # First try to find JSON within complete code fences (with both opening and closing)
    # Handle closing fence with optional whitespace
    fenced_match = re.search(r"```(?:json|markdown)?\s*\n(.*?)\n\s*```", text, flags=re.DOTALL)
    if fenced_match:
        return fenced_match.group(1).strip()

    # Try to match incomplete fences (opening fence without closing)
    incomplete_match = re.search(r"```(?:json|markdown)?\s*\n(.*)", text, flags=re.DOTALL)
    if incomplete_match:
        content = incomplete_match.group(1)
        # Remove any trailing backticks that might be partial closures
        content = re.sub(r"```+\s*$", "", content)
        return content.strip()

    # If no fenced code, try to extract JSON object or array using regex module for recursive matching
    # This pattern matches balanced braces/brackets
    pattern = r"(\{(?:[^{}]*|(?1))*\}|\[(?:[^\[\]]*|(?1))*\])"
    json_match = regex.search(pattern, text)
    if json_match:
        return json_match.group(0).strip()

    # Fallback to original behavior - remove fences if they wrap the entire content
    cleaned_text = re.sub(r"^```.*?\n(.*?)(?:```)?$", r"\1", text.strip(), flags=re.DOTALL).strip()
    return cleaned_text.strip()
