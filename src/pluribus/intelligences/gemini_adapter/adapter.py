from pluribus.intelligences.contracts import PlatformAdapter, PlatformConfig, WindowProvider


class GeminiAdapter(PlatformAdapter):
    def __init__(self, window_provider: WindowProvider) -> None:
        super().__init__(PlatformConfig(
            "gemini", "Gemini", "https://gemini.google.com/",
            ("Gemini.exe", "chrome.exe", "msedge.exe", "firefox.exe"),
            ("gemini",), "Abre a interface web; sem API, login, envio de mensagens ou leitura do conteúdo da página.",
            desktop_process_names=("Gemini.exe",), desktop_title_markers=("gemini",),
        ), window_provider)
