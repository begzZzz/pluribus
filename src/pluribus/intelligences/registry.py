"""Explicit registry of supported platform adapter packages."""

from pluribus.intelligences.chatgpt_adapter import ChatGPTAdapter
from pluribus.intelligences.claude_adapter import ClaudeAdapter
from pluribus.intelligences.gemini_adapter import GeminiAdapter
from pluribus.intelligences.muse_adapter import MuseAdapter
from pluribus.intelligences.windows import WindowsWindowProvider


def build_adapters(window_provider=None):
    provider = window_provider or WindowsWindowProvider()
    return (
        ChatGPTAdapter(provider),
        GeminiAdapter(provider),
        ClaudeAdapter(provider),
        MuseAdapter(provider),
    )
