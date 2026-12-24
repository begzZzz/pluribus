# Muse (Meta) adapter

- Abrir: `https://muse.ai/` no navegador padrão, somente após ação do usuário.
- Disponibilidade do aplicativo Windows: exige simultaneamente processo `Muse.Root.exe` e janela visível com título contendo `Muse`. O caminho do executável não é fixado, para tolerar atualizações do pacote.
- Processos `msedgewebview2.exe` não são usados como critério de identificação, pois o runtime é compartilhado por outros aplicativos.
- Limites: não verifica elegibilidade regional, autenticação, plano, conectividade, conteúdo ou envio; a correspondência processo+título é apenas uma detecção local. O botão ainda abre `https://muse.ai/` no navegador padrão e essa janela web não é confundida com o aplicativo Windows.
- Credenciais: não solicitadas nem armazenadas. Sem API.
