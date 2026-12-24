from pluribus.intelligences.contracts import PlatformAdapter, PlatformConfig, WindowProvider


class ChatGPTAdapter(PlatformAdapter):
    def __init__(self, window_provider: WindowProvider) -> None:
        super().__init__(PlatformConfig(
            "chatgpt", "ChatGPT", "https://chatgpt.com/",
            ("ChatGPT.exe", "chrome.exe", "msedge.exe", "firefox.exe"),
            ("chatgpt",), "Abre a interface web; sem API, login, envio de mensagens ou leitura do conteúdo da página.",
            desktop_process_names=("ChatGPT.exe",), desktop_title_markers=("chatgpt",),
        ), window_provider)
