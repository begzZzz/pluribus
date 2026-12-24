from pluribus.intelligences.contracts import PlatformAdapter, PlatformConfig, WindowProvider


class MuseAdapter(PlatformAdapter):
    def __init__(self, window_provider: WindowProvider) -> None:
        super().__init__(PlatformConfig(
            "muse", "Muse (Meta)", "https://muse.ai/",
            ("Muse.Root.exe",),
            ("muse",), "Meta Muse web/app launcher; availability means a matching window only, not authenticated or connected.",
            desktop_process_names=("Muse.Root.exe",), desktop_title_markers=("muse",),
        ), window_provider)
