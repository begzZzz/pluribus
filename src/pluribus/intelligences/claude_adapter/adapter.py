from pluribus.intelligences.contracts import PlatformAdapter, PlatformConfig, WindowProvider


class ClaudeAdapter(PlatformAdapter):
    def __init__(self, window_provider: WindowProvider) -> None:
        super().__init__(PlatformConfig(
            "claude", "Claude", "https://claude.ai/",
            ("Claude.exe", "claude.exe", "chrome.exe", "msedge.exe", "firefox.exe"),
            ("claude",), "Abre a interface web; sem API, login, envio de mensagens ou leitura do conteúdo da página.",
            desktop_process_names=("Claude.exe",), desktop_title_markers=("claude",),
        ), window_provider)
